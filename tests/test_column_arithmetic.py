"""Independent end-to-end checks for the shared civil arithmetic boundaries."""

from datetime import date, datetime, timedelta, timezone, tzinfo
import sys
import subprocess
import sysconfig
from time import monotonic
from threading import Event, Lock, Thread
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import polars as pl
from polars.plugins import register_plugin_function
import pytest

from rstimes import Delta, Pddt, Pldt, Pydt, _native, parse_to_epoch
from rstimes._pldt import query

pytestmark = [pytest.mark.pandas, pytest.mark.polars]


MIN = -(2**63)
HOUR = 3_600_000_000_000


def check_expression(column, expr, dtype, expected):
    frame = pl.DataFrame({"stamp": column})
    lazy = frame.lazy().select(expr)
    assert lazy.collect_schema() == {"stamp": dtype}
    for result in (frame.select(expr), lazy.collect(), lazy.collect(engine="streaming")):
        assert result.columns == ["stamp"]
        assert result["stamp"].dtype == dtype
        assert result["stamp"].to_physical().to_list() == expected


def test_text_precision_day_bounds_and_default_order():
    texts = ["1969-12-31T23:59:59.999999999", "1970-01-01T00:00:00.000000000", None]
    assert Pldt.parse(texts[1:]).dtype == pl.Datetime("ns")
    check_expression(texts, pl.col("stamp").pldt.parse(unit="ns"), pl.Datetime("ns"), [-1, 0, None])
    dates = ["0000-01-01", "9999-12-31", "10000-01-01"]
    ticks = np.array(dates, dtype="datetime64[us]").astype("i8").tolist()
    assert Pddt.parse(dates, unit="us").asi8.tolist() == ticks
    check_expression(dates, pl.col("stamp").pldt.parse(unit="us"), pl.Datetime("us"), ticks)
    default = pd.Timestamp("2000-01-31")
    assert Pldt.parse(["2024-02"], default=default).item() == datetime(2024, 2, 29)
    with pytest.raises(ValueError, match=r"data\[0\]"):
        Pldt.parse(["bad"], default="also bad")
    for us in (MIN, 2**63 - 1):
        assert Pldt.frommicroseconds([us], unit="us").to_physical().item() == us
        with pytest.raises(OverflowError):
            Pydt.frommicroseconds(us)
    for fold in (0, 1):
        local = datetime(2024, 11, 3, 1, 30, fold=fold, tzinfo=ZoneInfo("America/New_York"))
        assert parse_to_epoch(local, unit="us") == (1730611800 + fold * 3600) * 10**6


def test_pandas_reserved_tick_vs_polars_valid_minimum():
    source = Pddt([MIN + 1, None], unit="us")
    for operand in (timedelta(microseconds=1), Pddt([1, None], unit="us")):
        with pytest.raises(OverflowError, match=r"result\[0\]"):
            source - operand
    with pytest.raises(OverflowError):
        source + timedelta(microseconds=-1)
    assert source.asi8.tolist() == [MIN + 1, MIN]
    values = Pldt([MIN + 3 * HOUR, None], unit="ns", name="stamp")
    delta = Delta(hours=3)
    assert (values - delta).to_physical().to_list() == [MIN, None]
    assert (values - timedelta(hours=3)).to_physical().to_list() == [MIN, None]
    check_expression(values, pl.col("stamp").pldt.sub_delta(delta), values.dtype, [MIN, None])


@pytest.mark.heavy
@pytest.mark.parametrize("operation", ["add", "subtract"])
def test_long_native_write_allows_another_python_thread(operation):
    run_observer(operation)


def run_observer(operation):
    previous = sys.getswitchinterval()
    subprocess.run([sys.executable, "-I", "-B", __file__, operation], check=True, timeout=60)
    assert sys.getswitchinterval() == previous


@pytest.mark.heavy
def observe_native_compute(operation):
    # Only the isolated interpreter changes scheduling. Give the observer
    # multiple native calls but no Python timeslice between the calls.
    column = operation == "column"
    subtract = operation == "subtract"
    count = 1 << (20 if column else 19)
    entry = "Pddt.__sub__" if subtract else "Pddt.__add__"
    if column:
        assert sys._is_gil_enabled()
        rhs = np.ones(count, dtype="timedelta64[us]")
        operand = _native._pddt_operand(rhs, True, count, entry, False, False,
                                        rhs.tobytes(), "m", "us")
        expected = 1
    else:
        other = datetime(1970, 1, 2) if subtract else timedelta(days=1)
        operand = _native._pddt_operand(other, False, count, entry, subtract)
        expected = (-1 if subtract else 1) * 86_400_000_000
    data = bytes(8 * count)
    compute = _native._pddt_binary
    ready = Event()
    start = Lock()
    progressed = False

    def observe():
        nonlocal progressed
        ready.set()
        with start:
            progressed = True

    sys.setswitchinterval(120)
    observer = Thread(target=observe)
    with start:
        observer.start()
        assert ready.wait(timeout=10)
        # Fast kernels may finish many calls before a runnable observer gets
        # its first CPU slice. Never sleep or yield the GIL to make it pass.
        deadline = monotonic() + 5
    try:
        while True:
            packed, unit, duration, changed = compute(data, "us", None, operand, subtract, entry)
            if progressed:
                break
            if monotonic() >= deadline:
                pytest.fail("no observer progress during native column computation")
    finally:
        observer.join(timeout=10)
        assert not observer.is_alive()
    assert (unit, duration, changed) == ("us", subtract, True)
    assert np.all(np.frombuffer(packed, dtype="i8") == expected)


@pytest.mark.parametrize("zone", [None, "Asia/Kathmandu", "America/New_York"])
def test_calendar_month_and_hour_keep_lower_ticks_across_zones(zone):
    for delta, start, end in [
        (Delta(months=1), "2024-01-31T23:55", "2024-02-29T23:55"),
        (Delta(hours=3), "2024-03-10T00:30", "2024-03-10T03:30"),
        (Delta(years=400 * 10**12, days=-146097 * 10**12, hours=3),
         "2024-01-01T23:30", "2024-01-02T02:30"),
    ]:
        def ticks(text):
            value = datetime.fromisoformat(text)
            if zone:
                value = value.replace(tzinfo=ZoneInfo(zone)).astimezone(timezone.utc).replace(tzinfo=None)
            return int(np.datetime64(value, "ns").astype("i8")) + 789

        source = Pldt([start + ":00.000000789", None], unit="ns", tz=zone, name="stamp")
        assert source.to_physical().to_list() == [ticks(start), None]
        expected = [ticks(end), None]
        assert (source + delta).to_physical().to_list() == expected
        check_expression(source, pl.col("stamp").pldt.add_delta(delta), source.dtype, expected)


@pytest.mark.parametrize("ns,us", [(499, 0), (500, 0), (501, 1), (1500, 2)])
@pytest.mark.parametrize("sign", [-1, 1])
def test_even_projection_at_midnight(ns, us, sign):
    midnight = datetime(2024, 3, 1)
    delta = Delta(nanoseconds=sign * ns)
    expected = timedelta(microseconds=sign * us)
    assert delta.to_timedelta() == expected
    assert midnight + delta == midnight + expected


def test_final_duration_capacity_after_carry():
    assert Delta(days=-1_000_000_000, nanoseconds=86_400_000_000_000 - 500).to_timedelta() == timedelta.min
    assert Delta(days=999_999_999, nanoseconds=86_400_000_000_000 - 501).to_timedelta() == timedelta.max
    with pytest.raises(OverflowError):
        Delta(days=999_999_999, nanoseconds=86_400_000_000_000 - 500).to_timedelta()


def test_scalar_adapters_and_callbacks():
    calls = []

    class Child(Pydt):
        def utcoffset(self):
            raise AssertionError("datetime subtraction uses the stored zone")

    class Zone(tzinfo):
        def utcoffset(self, dt):
            calls.append(type(dt))
            return timedelta(0)

        def dst(self, dt):
            return timedelta(0)

    value = Pydt(2024, 1, 2)
    for cls in (Pydt, datetime, pd.Timestamp, Child):
        assert value.diff(cls(2024, 1, 1), "D") == 1
    with pytest.raises(ValueError, match="NaT"):
        value.diff(pd.NaT, "D")
    zone = Zone()
    child = Child(2024, 1, 2, tzinfo=zone)
    for other in ("2024-01-01 00:00:00", np.datetime64("2024-01-01", "us"), date(2024, 1, 1)):
        assert value - other == timedelta(days=1)
        calls.clear()
        with pytest.raises(TypeError):
            child - other
        assert calls == [Child]
    with pytest.raises(TypeError):
        value.diff(child, "D")
    with pytest.raises(TypeError):
        value - "2024-01-01T00:00:00Z"


def test_movement_roles_and_creation_time_options():
    value = Pydt(2024, 1, 31)
    assert value.to_quarter(0, 2) == datetime(2024, 2, 29)
    assert value.to_weekday(0, "Mon") == datetime(2024, 1, 29)
    with pytest.raises(OverflowError):
        Pydt(1, 1, 1).to_quarter(-1)
    with pytest.raises(ValueError):
        value.to_quarter(0, 4)
    assert query._DIFF_UNITS is _native._DIFF_UNITS
    assert query._DIFF_INCLUSIVE is _native._DIFF_INCLUSIVE
    assert isinstance(query._DIFF_UNITS, tuple) and isinstance(query._DIFF_INCLUSIVE, tuple)
    with pytest.raises(ValueError, match="unit"):
        value.diff(value, "ns")

    class BadTarget:
        def __iter__(self):
            raise AssertionError("invalid options must precede target callbacks")

    owner = pl.col("stamp").pldt
    with pytest.raises(ValueError, match="unit"):
        owner.diff(BadTarget(), "bad")
    with pytest.raises(ValueError, match="inclusive"):
        owner.diff(BadTarget(), "D", inclusive="bad")
    source = Pldt([60_000_000, None], unit="us", name="stamp")
    for unit in ("m", "min"):
        check_expression(source, owner.diff(datetime(1970, 1, 1), unit), pl.Int64, [1, None])


@pytest.mark.parametrize("key", ["unit", "inclusive"])
def test_plugin_revalidates_diff_spellings(key):
    kwargs = dict(version=query._WIRE_VERSION, unit="D", absolute=False,
                  inclusive="one", prepared=bytes(17))
    kwargs[key] = "bad"
    expr = register_plugin_function(plugin_path=query._PLUGIN_PATH, function_name="pldt_diff",
                                    args=[pl.col("stamp")], kwargs=kwargs, is_elementwise=False)
    frame = pl.DataFrame({"stamp": [datetime(2024, 1, 1)]})
    with pytest.raises(pl.exceptions.PolarsError, match=key):
        frame.lazy().select(expr).collect_schema()


@pytest.mark.parametrize("sign", [1, -1])
@pytest.mark.parametrize("column", [False, True])
@pytest.mark.parametrize("ticks, row, arithmetic", [
    ([-86400], 0, True),
    ([0, -86400], 1, True),
    ([0, None, 0, -86400, -86400], 3, True),
    ([0, 86400], 0, False),
    ([None, 0, None], 1, False),
])
def test_date_difference_computes_before_packing(sign, column, ticks, row, arithmetic):
    # The scaled date is less than a day from the signed i128 boundary.
    # Epoch minus this value fits i128 but cannot be packed into seconds.
    y = np.datetime64(sign * 1587293649720097459, "1240619D")
    other = np.full(len(ticks), y, dtype=y.dtype) if column else y
    source = Pddt([None if t is None else sign * t for t in ticks], unit="s")
    before = source.asi8.copy()
    terms = ("date difference", "overflow") if arithmetic else ("outside", "coarser unit")
    with pytest.raises(OverflowError) as caught:
        source - other
    assert str(caught.value).startswith(f"Pddt.__sub__(): result[{row}]:")
    assert all(term in str(caught.value) for term in terms)
    np.testing.assert_array_equal(source.asi8, before)


def test_date_difference_missing_operand_cannot_mask_later_overflow():
    y = np.datetime64(1587293649720097459, "1240619D")
    other = np.array([y, "NaT", y], dtype=y.dtype)
    source = Pddt([0, -86400, -86400], unit="s")
    with pytest.raises(OverflowError) as caught:
        source - other
    message = str(caught.value)
    assert message.startswith("Pddt.__sub__(): result[2]:")
    assert all(term in message for term in ("date difference", "overflow"))
    assert source.asi8.tolist() == [0, -86400, -86400]
    assert np.isnat(other[1])


def test_whole_hour_sentinel_precedes_later_tick_capacity_failure():
    # Both failures belong to projection, even when only the second one
    # exceeds the signed integer range inside the shared hour kernel.
    source = Pddt([MIN + 3600, None, MIN + 1], unit="s")
    with pytest.raises(OverflowError) as caught:
        source - Delta(hours=1)
    message = str(caught.value)
    assert message.startswith("Pddt.__sub__(): result[0]:")
    assert all(term in message for term in ("outside", "coarser unit"))
    assert source.asi8.tolist() == [MIN + 3600, MIN, MIN + 1]


def test_date_difference_mixed_domain_precedes_packing():
    source = Pddt([2**63 - 1, 0], unit="s")
    other = [datetime(1970, 1, 1), datetime(1970, 1, 1, tzinfo=timezone.utc)]
    with pytest.raises(TypeError) as caught:
        source - other
    message = str(caught.value)
    assert message.startswith("Pddt.__sub__(): other[1]:")
    assert all(term in message for term in ("subtract", "timezone-aware", "timezone-naive"))
    assert source.asi8.tolist() == [2**63 - 1, 0]


def assert_first_hour_capacity(source, delta, *, subtract=False):
    before = source.asi8.copy()
    entry = "__sub__" if subtract else "__add__"
    with pytest.raises(OverflowError) as caught:
        if subtract:
            source - delta
        else:
            source + delta
    message = str(caught.value)
    assert message.startswith(f"Pddt.{entry}(): result[0]:")
    assert all(term in message for term in ("outside", "coarser unit"))
    np.testing.assert_array_equal(source.asi8, before)


@pytest.mark.parametrize("unit", ["s", "ms", "us"])
@pytest.mark.parametrize("zone", [None, timezone.utc, timezone(timedelta(hours=8))])
@pytest.mark.parametrize("subtract", [False, True])
def test_fixed_hour_first_error_across_year_zero(unit, zone, subtract):
    # The first year still fits i64 after movement, but its tick does not.
    # A later year overflow must not replace the first row's capacity error.
    second = "0000-01-02" if subtract else "0001-01-01"
    source = Pddt(["0000-01-01", second], unit=unit, tz=zone)
    delta = Delta(years=MIN if subtract else 2**63 - 1, hours=1)
    assert_first_hour_capacity(source, delta, subtract=subtract)


def test_fixed_hour_first_error_fractional_offset():
    zone = timezone(timedelta(seconds=1, microseconds=500_000))
    source = Pddt(["0000-01-01", "0001-01-01"], unit="us", tz=zone)
    assert_first_hour_capacity(source, Delta(years=2**63 - 1, hours=1))


def test_fixed_hour_first_error_negative_year():
    source = Pddt([0, -62_167_305_600], unit="s")
    assert_first_hour_capacity(source, Delta(years=MIN, hours=1))


def test_fixed_hour_first_error_detached_with_nat():
    ticks = np.full(20_000, MIN, dtype="i8")
    ticks[0], ticks[-1] = -62_167_219_200, 0
    source = Pddt(ticks, unit="s")
    assert_first_hour_capacity(source, Delta(years=2**63 - 1, hours=1))
    np.testing.assert_array_equal(source.asi8, ticks)


@pytest.mark.parametrize("days", [106751, 106752])
def test_date_scale_on_both_sides_of_signed_nanosecond_limit(days):
    # The second multiplier needs the wide decoder even for a one-tick date.
    dates = np.array([1, -1, MIN], dtype="i8").view(f"datetime64[{days}D]")
    source = Pddt([0, 1, 2], unit="s")
    result = source - dates
    assert result.asi8.tolist() == [-days * 86400, 1 + days * 86400, MIN]
    assert source.asi8.tolist() == [0, 1, 2]


@pytest.mark.heavy
@pytest.mark.skipif(sys.version_info[:2] != (3, 15) or bool(sysconfig.get_config_var("Py_GIL_DISABLED")),
                    reason="requires the ordinary CPython 3.15 build")
def test_cp315_native_column_compute_releases_gil():
    run_observer("column")


if __name__ == "__main__":
    observe_native_compute(sys.argv[1])
