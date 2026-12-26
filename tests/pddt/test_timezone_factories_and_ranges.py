"""Timezone staging, positional factory inputs and generated frequency provenance."""
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from importlib.resources import files
from pathlib import Path
from zoneinfo import TZPATH, ZoneInfo

import numpy as np
import pandas as pd
import pytest

from rstimes import Pddt, _native
from rstimes_test_support.subproc import run_isolated_python

pytestmark = pytest.mark.pandas


MIN = -(1 << 63)


@pytest.mark.parametrize("ticks,offset,error", [
    ([None, 0], timedelta(milliseconds=500), ValueError),
    ([0, MIN + 1], timedelta(seconds=1), OverflowError),
])
def test_switch_validates_entire_utc_column_before_target(ticks, offset, error):
    calls = []

    class Target(tzinfo):
        def fromutc(self, value):
            calls.append(value)
            raise AssertionError("target was reached before UTC packing")

    base = timezone(offset)
    source = Pddt(ticks, unit="s")
    before = source.asi8.copy()
    for target in (base, Target()):
        with pytest.raises(error, match=r"Pddt\.tz_switch.*result\[1\]"):
            source.tz_switch(target, base_tz=base, naive=True)
        assert not calls
        np.testing.assert_array_equal(source.asi8, before)


def test_immutable_slice_and_zone_identity():
    data = np.frombuffer(np.arange(40, dtype="i8").tobytes(), dtype="datetime64[ns]")
    source = Pddt(data[7:33])
    result = source.tz_localize(timezone.utc)
    assert np.shares_memory(source.asi8, result.asi8)
    assert result.asi8.tolist() == list(range(7, 33))
    path = next((Path(root, "UTC") for root in TZPATH if Path(root, "UTC").is_file()), None)
    if path is None:
        path = files("tzdata.zoneinfo").joinpath("UTC")
    with path.open("rb") as stream:
        zone = ZoneInfo.from_file(stream)
    for target in (zone, timezone(timedelta(0), "named-zero")):
        localized = source.tz_localize(target)
        assert localized.tz is target and localized.unit == "ns"
        assert result.tz_convert(target).tz is target
        assert source.tz_switch(target, base_tz="UTC").tz is target
        assert localized.asi8.tolist() == list(range(7, 33))


def test_calendar_role_order_and_deferred_lengths():
    events = []

    class Column:
        def __init__(self, name, values):
            self.name = name
            self.values = values

        def __len__(self):
            raise AssertionError("use prepared column length")

        def __iter__(self):
            events.append(self.name)
            yield from self.values

    years = Column("year", [2023, 2024])
    weeks = Column("week", [1])
    days = Column("weekday", [4, 5])
    with pytest.raises(ValueError, match="unit"):
        Pddt.fromisocalendar(years, weeks, days, unit="bad", size=-1)
    with pytest.raises(ValueError, match="ambiguous") as caught:
        Pddt.fromisocalendar(years, weeks, days, size=-1, ambiguous="bad")
    assert type(caught.value) is ValueError
    with pytest.raises(ValueError, match="ambiguous"):
        Pddt.fromisocalendar(years, weeks, days, ambiguous="bad", tz=1)
    with pytest.raises(TypeError, match="tz"):
        Pddt.fromisocalendar(years, weeks, days, tz=1)
    assert events == []
    with pytest.raises(ValueError, match="length"):
        Pddt.fromisocalendar(years, weeks, days)
    assert events == ["year", "week", "weekday"]
    result = Pddt.fromdayofyear((year for year in [2023, 2024]), 60)
    assert result.date.tolist() == [date(2023, 3, 1), date(2024, 2, 29)]


@pytest.mark.parametrize("kind", [LookupError, MemoryError])
def test_index_failure_preserves_cause_and_notes_before_later_outer(kind):
    cause = RuntimeError("original cause")
    failure = kind("field unavailable")
    failure.add_note("history")

    class BadYear:
        def __index__(self):
            raise failure from cause

    with pytest.raises(kind) as caught:
        Pddt.fromdayofyear([BadYear()], np.zeros((1, 2)))
    assert caught.value is failure and failure.__cause__ is cause
    assert failure.__notes__[0] == "history"
    if kind is MemoryError:
        assert failure.__notes__ == ["history"]
    else:
        assert "year[0]" in failure.__notes__[-1]


def test_array_subclass_outer_and_direct_snapshot_have_distinct_protocols():
    calls = []

    class Values(np.ndarray):
        def tobytes(self, *args, **kwargs):
            calls.append("snapshot")
            return np.array([3, 4], dtype="i8").tobytes()

    values = np.array([2023, 2024], dtype="i8").view(Values)
    assert Pddt.fromdayofyear(values, 60).day.tolist() == [1, 29]
    assert Pddt.fromseconds(values, unit="s").asi8.tolist() == [2023, 2024]
    assert not calls
    packed = _native._pddt_timezone(values, "s", _native._pddt_policies("raise", "raise"),
                                    timezone.utc, None, "Pddt.tz_localize")
    assert np.frombuffer(packed, dtype="i8").tolist() == [3, 4]
    assert calls == ["snapshot"]


def test_outer_validation_stays_owned():
    pl = pytest.importorskip("polars")
    for data, error in ((np.zeros((2, 2)), ValueError), (pl.Series([1]).cast(pl.Time), TypeError)):
        with pytest.raises(error, match=r"^Pddt\.fromdayofyear\(\): year") as caught:
            Pddt.fromdayofyear(data, 60)
        assert not getattr(caught.value, "__notes__", None)


def test_native_calendar_snapshots_and_named_fallback():
    years = np.array([2023, 2024], dtype="i8")

    def days():
        years[:] = 2000
        yield 60
        yield 60

    assert Pddt.fromdayofyear(years, days()).year.tolist() == [2023, 2024]
    result = Pddt.fromisocalendar(np.array([2024]), pd.Series([9], name="weeks"), 4)
    assert result.name == "weeks" and result.date.tolist() == [date(2024, 2, 29)]


def test_combine_and_formatted_fixed_offset():
    zone = timezone(timedelta(hours=2))
    combined = Pddt.combine([date(1970, 1, 1), None], time(3), tz=zone, unit="s")
    parsed = Pddt.strptime(["1970-01-01 03", None], "%Y-%m-%d %H", tz=zone, unit="s")
    for result in (combined, parsed):
        assert result.tz is zone and result.asi8.tolist() == [3600, MIN]


def test_elapsed_range_provenance_and_explicit_frequency(monkeypatch):
    from rstimes import pddt

    finish = pddt._range_attach_frequency
    origins = []

    def record(array, metadata, *, generated):
        origins.append(generated)
        return finish(array, metadata, generated=generated)

    monkeypatch.setattr(pddt, "_range_attach_frequency", record)
    zone = timezone(timedelta(hours=5, minutes=30))
    result = Pddt.date_range("1970-01-01", periods=16_385, freq="2s", unit="s", tz=zone)
    assert result.tz is zone and result.freq == pd.offsets.Second(2)
    assert result.asi8.tolist() == list(range(-19_800, -19_800 + 2 * 16_385, 2))
    assert origins == [True]
    with pytest.raises(ValueError):
        Pddt([0, 2, 5], unit="s", tz=zone, freq=pd.offsets.Second(2))
    assert origins == [True]


def test_pldt_lazy_pandas_interop(tmp_path):
    pytest.importorskip("polars")
    code = """
import sys
from rstimes import Pldt
assert 'pandas' not in sys.modules and 'rstimes.pddt' not in sys.modules
assert Pldt.date_range(0, periods=2, freq='1s', unit='ms').to_physical().to_list() == [0, 1000]
assert 'pandas' not in sys.modules
import pandas as pd
from rstimes._pldt.pandas_interop import pandas_types
adapter = pandas_types()
plan, offset, delegate = adapter.frequency('2s')
assert plan.tick == 2_000_000_000 and offset == pd.offsets.Second(2) and not delegate
rule = pd.DateOffset(microseconds=1)
assert adapter.mature_units(rule, 'ms') == ('us', 'us')
result = Pldt.date_range('1970-01-01', periods=3, freq=rule)
assert result.to_physical().to_list() == [0, 1, 2]
assert 'rstimes.pddt' not in sys.modules
"""
    run_isolated_python("-c", code, cwd=tmp_path, check=True)


def test_switch_target_error_keeps_provider_history_and_position():
    failure = RuntimeError("regional provider")
    cause = LookupError("clock")
    failure.add_note("history")

    class Target(tzinfo):
        def fromutc(self, value):
            raise failure from cause

    with pytest.raises(RuntimeError) as caught:
        Pddt([None, 0], unit="s").tz_switch(Target(), base_tz=timezone.utc, naive=True)
    assert caught.value is failure and failure.__cause__ is cause
    assert failure.__notes__[0] == "history"
    assert "Pddt.tz_switch" in failure.__notes__[-1]
    assert "data[1]" in failure.__notes__[-1]


def test_calendar_callback_sees_live_list_and_named_column_snapshot():
    years = []

    class Year:
        def __index__(self):
            years.append(2024)
            return 2023

    years.append(Year())
    assert Pddt.fromdayofyear(years, 60).day.tolist() == [1, 29]


def test_custom_offset_delegates_to_pandas_without_generated_shortcut(monkeypatch):
    from rstimes import pddt

    calls = []
    date_range = pd.date_range

    class Custom(pd.DateOffset):
        pass

    def record(*args, **kwargs):
        calls.append(kwargs["freq"])
        return date_range(*args, **kwargs)

    def forbidden(*args, **kwargs):
        pytest.fail("custom offsets require the host executor")

    monkeypatch.setattr(pd, "date_range", record)
    monkeypatch.setattr(pddt, "_range_prepared_array", forbidden)
    rule = Custom(days=2)
    result = Pddt.date_range("1970-01-01", periods=3, freq=rule, tz=timezone.utc, unit="s")
    assert calls == [rule] and calls[0] is rule
    assert result.asi8.tolist() == [0, 172800, 345600]


def _business_index(array_type, ticks, unit, zone=None):
    values = ticks.view(f"datetime64[{unit}]")
    dtype = values.dtype if zone is None else pd.DatetimeTZDtype(unit=unit, tz=zone)
    array = array_type._simple_new(values, dtype=dtype)
    source = pd.DatetimeIndex.__new__(Pddt, array, name="market", copy=False)
    assert type(source._data) is array_type
    return source


@pytest.mark.parametrize("method,target", [
    ("tz_localize", None),
    ("tz_switch", None),
    ("tz_switch", timezone(timedelta(hours=1))),
    ("tz_convert", timezone(timedelta(hours=1))),
    ("astimezone", timezone(timedelta(hours=1))),
])
@pytest.mark.parametrize("refresh", ["unit", "tz"])
def test_timezone_snapshot_order(method, target, refresh):
    ticks = np.array([0, 17], dtype="i8")
    armed = False
    calls = []

    class Live(pd.arrays.DatetimeArray):
        @property
        def asi8(self):
            if armed:
                calls.append("asi8")
            return super().asi8

        @property
        def unit(self):
            if armed:
                calls.append("unit")
                if refresh == "unit":
                    ticks[:] = 999
            return super().unit

        @property
        def tz(self):
            if armed:
                calls.append("tz")
                if refresh == "tz":
                    ticks[:] = 999
            return super().tz

    source = _business_index(Live, ticks, "ns", timezone.utc)
    armed = True
    result = getattr(source, method)(target)
    if method == "tz_switch" and target is not None:
        assert calls == ["asi8", "unit", "tz"]
        assert result.asi8.tolist() == [0, 17]
    else:
        assert calls == ["tz", "asi8", "unit"]
        assert result.asi8.tolist() == ([0, 17] if refresh == "unit" else [999, 999])
    assert ticks.tolist() == [999, 999]
    assert result.unit == "ns" and result.tz is target and result.name == "market"


@pytest.mark.parametrize("offline", [False, True])
@pytest.mark.parametrize("zone,method,target,error,message", [
    (None, "tz_localize", 5, TypeError, ('tz=5:', 'IANA', 'tzinfo', 'None')),
    (None, "astimezone", 5, TypeError, ('tz=5:', 'IANA', 'tzinfo', 'None')),
    (None, "tz_switch", "Not/AZone", ValueError,
     ("targ_tz='Not/AZone':", 'invalid', 'timezone data', 'unavailable')),
    (None, "tz_convert", "UTC", ValueError, ('naive', 'tz_localize')),
    (None, "tz_convert", 5, ValueError, ('naive', 'tz_localize')),
    (timezone.utc, "tz_convert", 5, TypeError, ('tz=5:', 'IANA', 'tzinfo', 'None')),
    (timezone.utc, "tz_localize", "UTC", ValueError,
     ('already', 'timezone', 'tz_convert', 'instants')),
    (None, "tz_localize", None, None, None),
    (None, "tz_switch", None, None, None),
    (timezone.utc, "tz_convert", timezone.utc, None, None),
    (timezone.utc, "astimezone", timezone.utc, None, None),
])
def test_timezone_errors_and_identity_skip_storage(offline, zone, method, target, error, message):
    armed = False
    calls = []

    class Live(pd.arrays.DatetimeArray):
        @property
        def asi8(self):
            if armed:
                calls.append("asi8")
                if offline:
                    raise LookupError("storage unavailable")
            return super().asi8

    source = _business_index(Live, np.array([0, 17], dtype="i8"), "ns", zone)
    armed = True
    if error is None:
        assert getattr(source, method)(target) is source
    else:
        with pytest.raises(error) as caught:
            getattr(source, method)(target)
        assert type(caught.value) is error
        assert len(caught.value.args) == 1
        assert str(caught.value).startswith(f"Pddt.{method}():")
        assert all(term in str(caught.value) for term in message)
        assert getattr(caught.value, "__notes__", None) is None
    assert calls == []


@pytest.mark.parametrize("method,options", [
    ("tz_localize", {}),
    ("astimezone", {}),
    ("tz_switch", {"base_tz": timezone.utc, "naive": False}),
    ("tz_switch", {"base_tz": timezone.utc, "naive": True}),
])
@pytest.mark.parametrize("fail_first", [False, True])
def test_naive_timezone_reads_array_unit_once(method, options, fail_first):
    calls = []
    failure = RuntimeError("provider unit unavailable")
    ticks = np.array([0, 1], dtype="i8")
    armed = False

    class BusinessArray(pd.arrays.DatetimeArray):
        @property
        def unit(self):
            if armed:
                calls.append("unit")
                ticks[:] = 999
                if fail_first or len(calls) > 1:
                    raise failure
            return super().unit

    source = _business_index(BusinessArray, ticks, "us")
    target = timezone(timedelta(hours=1))
    expected_zone = None if options.get("naive") else target
    if method == "astimezone":
        from rstimes._core.localization import local_timezone

        offset = datetime(1970, 1, 1, tzinfo=local_timezone()).utcoffset()
        assert offset is not None
        first = -(offset // timedelta(microseconds=1))
    elif method == "tz_localize":
        first = -3_600_000_000
    else:
        first = 3_600_000_000 if options["naive"] else 0
    armed = True
    if fail_first:
        with pytest.raises(RuntimeError) as caught:
            getattr(source, method)(target, **options)
        assert caught.value is failure
        assert f"Pddt.{method}" in failure.__notes__[-1]
    else:
        result = getattr(source, method)(target, **options)
        assert result.unit == "us" and result.tz is expected_zone
        assert result.asi8.tolist() == [first, first + 1]
    assert calls == ["unit"]
    assert ticks.tolist() == [999, 999]


def test_constructor_drops_numpy_dtype_metadata():
    dtype = np.dtype("datetime64[us]", metadata={"source": "custom"})
    source = np.array([0, 123], dtype=dtype)
    result = Pddt(source)
    assert result.dtype.metadata is None
    assert source.dtype.metadata == {"source": "custom"}
    assert result.asi8.tolist() == [0, 123]


@pytest.mark.parametrize("factory,unit", [
    (lambda size, tz: Pddt.fromseconds(1704067200, size=size, tz=tz), "us"),
    (lambda size, tz: Pddt.strptime("2024-01-01", "%Y-%m-%d", size=size, tz=tz), "us"),
    (lambda size, tz: Pddt.fromdate(date(2024, 1, 1), size=size, tz=tz), "s"),
    (lambda size, tz: Pddt.fromordinal(738886, size=size, tz=tz), "us"),
    (lambda size, tz: Pddt.combine(date(2024, 1, 1), time(), size=size, tz=tz), "us"),
])
def test_localized_scalar_broadcast_preserves_custom_zone_callbacks(factory, unit):
    events = []

    class Observed(ZoneInfo):
        def utcoffset(self, value):
            if value is not None:
                events.append(value.fold)
            return super().utcoffset(value)

    key = "America/New_York"
    scale = 1 if unit == "s" else 1_000_000
    expected = 1704085200 * scale
    single = factory(1, ZoneInfo(key))
    repeated = factory(257, ZoneInfo(key))
    assert single.unit == repeated.unit == unit
    assert single.asi8.tolist() == [expected]
    assert repeated.asi8.tolist() == [expected] * 257
    observed = factory(3, Observed.no_cache(key))
    assert events == [0, 1] * 3
    assert observed.asi8.tolist() == [expected] * 3


def test_combine_many_distinct_clock_zones_with_explicit_target():
    zones = [timezone(timedelta(seconds=i)) for i in range(50_000)]
    clocks = [time(12, tzinfo=zone) for zone in zones] * 2
    result = Pddt.combine(date(1970, 1, 1), clocks, tz="UTC", unit="s")
    assert result.asi8.tolist() == [43200] * len(clocks)


def test_is_local_preserves_external_array_timezone_error():
    failure = ValueError("market timezone", 17)
    failure.add_note("history")
    armed = False

    class BusinessArray(pd.arrays.DatetimeArray):
        @property
        def tz(self):
            if armed:
                raise failure
            return super().tz

    source = _business_index(BusinessArray, np.array([0], dtype="i8"), "ns", timezone.utc)
    armed = True
    with pytest.raises(ValueError) as caught:
        source.is_local()
    assert caught.value is failure
    assert failure.args == ("market timezone", 17)
    assert len(failure.__notes__) == 2 and failure.__notes__[0] == "history"
    assert failure.__notes__[1].startswith("Pddt.is_local():")
    assert "arguments" in failure.__notes__[1]


def test_unavailable_local_zone_has_the_callers_entry_and_position():
    run_isolated_python("-c", r"""
import os
import re
from zoneinfo import ZoneInfoNotFoundError
os.environ["TZ"] = "rsTimes/NeverAvailable"
from rstimes import Pddt

source = Pddt([None, 1], unit="s")
aware = Pddt([None, 1], unit="s", tz="UTC")
assert source.is_local() is False
for entry, position, operation in (
    ("fromtimestamp", "ts[1]", lambda: Pddt.fromtimestamp([None, 0])),
    ("combine", "result[1]", lambda: Pddt.combine(None, [None, "01:00"])),
    ("timestamp", "result[1]", source.timestamp),
    ("is_local", None, aware.is_local),
    ("is_past", "result[1]", source.is_past),
    ("is_future", "result[1]", source.is_future),
):
    try:
        operation()
    except ValueError as error:
        assert type(error) is ValueError and type(error.__cause__) is ZoneInfoNotFoundError
        assert str(error).startswith(f"Pddt.{entry}():")
        if position is None:
            assert not re.search(r"\[\d+\]", str(error))
        else:
            assert position in str(error)
        assert "NeverAvailable" in str(error)
    else:
        raise AssertionError(entry)
os.environ["TZ"] = "UTC"
assert source.timestamp()[1] == 1
""", check=True)
