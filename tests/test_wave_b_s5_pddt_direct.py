"""S5 direct Pddt outputs, immutable inputs and independent duration validity."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone, tzinfo
from pathlib import Path
from rstimes_test_support.subproc import run_isolated_python

import numpy as np
import pytest

pd = pytest.importorskip("pandas")
from rstimes import Pddt, _native
from rstimes._pddt import buffer, input as inputs, range as grids
from zoneinfo import ZoneInfo

MIN = -(1 << 63)


def test_snapshot_consumers_and_owner_lifetime(monkeypatch):
    import rstimes.pddt as public

    root = Path(__file__).resolve().parents[1]
    for folder, pattern in (("src", "*.py*"), ("rust", "*.rs")):
        for path in (root / folder).rglob(pattern):
            if path.suffix in (".py", ".pyi", ".rs"):
                assert "pack_ticks" not in path.read_text(encoding="utf-8"), path
    captured = []

    def capture(values):
        result = buffer.snapshot_ticks(values)
        captured.append(result)
        return result

    monkeypatch.setattr(public, "_snapshot_ticks", capture)
    monkeypatch.setattr(inputs, "_snapshot_ticks", capture)
    x = Pddt(np.arange(80), unit="us")[10:-10]
    # The direct formatter captures the same immutable span inside Rust.
    captured.clear()
    assert x.strftime("%Y").tolist() == ["1970"] * 60
    assert not captured
    span = capture(x.asi8)
    assert isinstance(span, _native._PddtTicks)
    values, surrogate = _native._pddt_strftime_index(x, "%Y")
    assert values == ["1970"] * 60 and not surrogate
    for call in (lambda: Pddt.combine(x, x), lambda: Pddt.frommicroseconds(x.asi8)):
        captured.clear()
        assert len(call()) == 60
        assert captured and all(isinstance(v, _native._PddtTicks) for v in captured)
    span = captured[-1]
    del x
    result = _native._pddt_rescale(span, "us", "ns", False, "Pddt.as_unit")
    np.testing.assert_array_equal(np.frombuffer(result, "i8"), np.arange(10, 70) * 1000)


def test_non_contiguous_mutable_empty_mask_and_threads():
    raw = np.arange(100, dtype="i8")
    readonly = raw.view()
    readonly.flags.writeable = False
    for view in (readonly, readonly[::2], readonly[:0], readonly.astype(">i8")):
        assert buffer.snapshot_ticks(view) == view.tobytes()
    frozen = buffer.snapshot_ticks(readonly)
    raw[:] = 0
    assert np.frombuffer(frozen, "i8")[-1] == 99
    assert Pddt.frommicroseconds(pd.array([1, None], dtype="Int64")).asi8.tolist() == [1, MIN]
    x = Pddt(np.arange(17020), unit="us")[10:-10]

    def check(_):
        assert Pddt.combine(x, x).asi8.tolist() == list(range(10, 17010))
        assert Pddt.frommicroseconds(x.asi8).asi8.tolist() == x.asi8.tolist()
        assert x.strftime("%Y").tolist() == ["1970"] * len(x)

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(check, range(8)))


@pytest.mark.parametrize("factory,parameter", [
    ("fromseconds", "seconds"), ("frommicroseconds", "us"),
    ("fromtimestamp", "ts"), ("utcfromtimestamp", "ts"),
])
@pytest.mark.parametrize("bad", [np.inf, -np.inf, 1e300])
def test_numeric_locations(factory, parameter, bad):
    call = getattr(Pddt, factory)
    values = [np.nan, bad]
    error = TypeError if parameter == "us" else OverflowError
    for data in (values, np.array(values)):
        with pytest.raises(error, match=rf"{parameter}\[1\]"):
            call(data)
    assert call(np.array([np.nan])).asi8.tolist() == [MIN]


@pytest.mark.parametrize("method", ["timedf", "utctimedf"])
@pytest.mark.parametrize("values", [[], [None, None], ["2024-02-29 23:59:59", "2024-03-01", None]])
def test_narrow_columns(method, values):
    x = Pddt(values, unit="us")
    frame = getattr(x, method)()
    assert list(frame) == "tm_year tm_mon tm_mday tm_hour tm_min tm_sec tm_wday tm_yday tm_isdst".split()
    assert list(map(str, frame.dtypes)) == ["Int64", *(["Int8"] * 6), "Int16", "Int8"]
    assert isinstance(frame.index, pd.RangeIndex)
    assert frame.index.equals(pd.RangeIndex(len(x)))
    columns = _native._pddt_time_table(x, method == "utctimedf", f"Pddt.{method}")
    assert len(columns) == 9
    assert sum(len(data) for data, _ in columns) == len(x) * 17
    assert all(mask == bytes(v is None for v in values) for _, mask in columns)
    if values:
        assert frame.iloc[-1].isna().all()
        others = frame.iloc[:, 1:].copy()
        frame.iloc[-1, 0] = 42
        pd.testing.assert_frame_equal(frame.iloc[:, 1:], others)
    if len(values) == 3:
        assert frame.iloc[0].tolist() == [2024, 2, 29, 23, 59, 59, 3, 60, -1 if method == "timedf" else 0]
        assert frame.iloc[1].tolist()[:8] == [2024, 3, 1, 0, 0, 0, 4, 61]


@pytest.mark.parametrize("zone,marker", [(timezone.utc, -1), (ZoneInfo("UTC"), 0),
                                        (timezone(timedelta(hours=8)), -1)])
def test_table_zone_identity(zone, marker):
    x = Pddt(["2024-01-01"], tz=zone)
    assert x.timedf().tm_isdst.tolist() == [marker]
    assert x.utctimedf().tm_isdst.tolist() == [0]


def test_fold_and_dense_days():
    x = Pddt(["2024-11-03 01:30"] * 2, tz="America/New_York", ambiguous=[True, False])
    assert x.timedf().tm_isdst.tolist() == [1, 0]
    assert x.utctimedf().tm_hour.tolist() == [5, 6]
    x = Pddt(np.arange(86400), unit="s")
    table = x.timedf()
    assert (table.tm_mday == 1).all()
    np.testing.assert_array_equal(table.tm_sec.to_numpy(), np.arange(86400) % 60)


def test_dynamic_names_and_daylight():
    class Zone(tzinfo):
        calls = 0

        def utcoffset(self, dt):
            return timedelta(0)

        def dst(self, dt):
            return timedelta(hours=-1)

        def fromutc(self, dt):
            self.calls += 1
            return dt

        def tzname(self, dt):
            return "dynamic"

    zone = Zone()
    x = Pddt([datetime(2024, 1, 1, tzinfo=zone)] * 2 + [None], name="t")
    for call, expected in ((x.month_name, "janvier"), (x.weekday_name, "lundi")):
        zone.calls = 0
        result = call("fr_FR")
        assert zone.calls == 2 and result.name == "t"
        assert result[:2].tolist() == [expected] * 2 and pd.isna(result[-1])
    assert x.timedf().tm_isdst[:2].tolist() == [1, 1]


def test_wide_dates_and_names():
    raw = np.array(["-0001-12-31", "0000-01-01", "3000000000-01-01"], dtype="datetime64[s]")
    x = Pddt(raw, name="stamp")
    assert x.timedf().tm_year.tolist() == x.year.tolist() == [-1, 0, 3000000000]
    assert str(x.year.dtype) == "int64"
    assert x.month_name().tolist() == ["December", "January", "January"]
    assert x.weekday_name().tolist() == ["Friday", "Saturday", "Saturday"]
    y = Pddt([0], unit="us", tz=timezone(timedelta(hours=-1)))
    assert (y.year[0], y.month_name()[0], y.weekday_name()[0]) == (1969, "December", "Wednesday")
    for name in ("month_name", "weekday_name"):
        with pytest.raises(ValueError):
            getattr(Pddt([]), name)("no_such_locale")


@pytest.mark.parametrize("method", ["floor", "ceil", "round"])
def test_fixed_steps_without_offset_metadata(method, monkeypatch):
    class Duration(timedelta):
        pass

    x = Pddt([1_234_567], unit="us")
    assert Pddt.date_range("2024-01-01", periods=2, freq="15min").freq == pd.offsets.Minute(15)

    def forbidden(*args):
        pytest.fail("unexpected offset construction")

    monkeypatch.setattr(grids, "_metadata_fixed", forbidden)
    for freq, seconds in (("15min", 900), ("1h30min", 5400), ("0.1s", 0.1),
                          ("D", 86400), ("24h", 86400), (timedelta(seconds=2), 2),
                          (Duration(seconds=2), 2), (pd.offsets.Day(), 86400)):
        step = int(seconds * 1_000_000)
        whole, rem = divmod(1_234_567, step)
        up = method == "ceil" or (method == "round" and rem * 2 > step)
        assert getattr(x, method)(freq).asi8[0] == (whole + up) * step
    for freq in ("-1s", "２h", " 3s", "0h", pd.DateOffset(months=1)):
        with pytest.raises(ValueError):
            getattr(x, method)(freq)
    with pytest.raises(OverflowError):
        getattr(x, method)("9" * 45 + "h")
    with pytest.raises(ValueError):
        x.snap("1h30min")
    assert x.snap("D").asi8[0] == 0


@pytest.mark.parametrize("unit", ["ms", "us", "ns"])
def test_duration_direct(unit, monkeypatch):
    pl = pytest.importorskip("polars")
    dtype = pl.Duration(unit)
    spans = pl.concat([pl.Series("a\0b", [8, MIN], dtype=dtype),
                       pl.Series("a\0b", [None, 2, 9], dtype=dtype)], rechunk=False).slice(1, 3)
    x = Pddt([1, 1, 0], unit=unit)
    external = np.array([2, 3, 4], dtype="i8")
    alias = pl.Series(external).cast(dtype)

    def forbidden(*args, **kwargs):
        pytest.fail("unexpected host export")

    monkeypatch.setattr(pl.Series, "to_numpy", forbidden)
    monkeypatch.setattr(pl.Series, "is_null", forbidden)
    assert (x + spans).asi8.tolist() == [MIN + 1, MIN, 2]
    assert (Pddt([-1], unit=unit) - spans[:1]).asi8.tolist() == [2**63 - 1]
    with pytest.raises(ValueError, match="length"):
        x + spans[:1]
    with pytest.raises(OverflowError, match=r"result\[0\]"):
        Pddt([0], unit=unit) + spans[:1]
    result = x + alias
    external[:] = 0
    assert result.asi8.tolist() == [3, 4, 4]


@pytest.mark.parametrize("missing", [None, 0, 1, 2])
def test_year_prefix(missing):
    raw = np.array(["1969-12-31", "1970-01-02", "2000-01-01"], dtype="datetime64[us]")
    expected = [1969, 1970, 2000]
    if missing is not None:
        raw[missing] = np.datetime64("NaT", "us")
        expected[missing] = np.nan
    result = Pddt(raw, name="stamp").year
    assert result.name == "stamp"
    assert str(result.dtype) == ("int32" if missing is None else "float64")
    np.testing.assert_equal(result.to_numpy(), np.asarray(expected))
    assert str(Pddt([], unit="us").year.dtype) == "int32"


def test_pddt_without_polars(tmp_path):
    code = """
import sys
sys.modules['polars'] = None
from datetime import timedelta
from rstimes import Pddt
assert (Pddt([0], unit='us') + timedelta(seconds=1)).asi8.tolist() == [1000000]
assert sys.modules['polars'] is None
"""
    run_isolated_python("-c", code, cwd=tmp_path, check=True)


def test_duration_snapshot_precedes_reentrant_length():
    pl = pytest.importorskip("polars")
    raw = np.arange(3, dtype="i8") + 1
    spans = pl.Series(raw).cast(pl.Duration("us"))

    class Dates(Pddt):
        armed = False

        def __len__(self):
            if self.armed:
                raw[:] = 10
            return super().__len__()

    dates = Dates([1, 1, 1], unit="us")
    dates.armed = True
    assert (dates + spans).asi8.tolist() == [2, 3, 4]
    assert raw.tolist() == [10, 10, 10]


@pytest.mark.parametrize("dtype", ["f8", "u8", "i8"])
def test_numeric_immutable_subspan(dtype):
    values = np.frombuffer(np.arange(64, dtype=dtype).tobytes(), dtype=dtype)[10:-10]
    assert isinstance(buffer.snapshot_ticks(values), _native._PddtTicks)
    assert Pddt.fromseconds(values, unit="s").asi8.tolist() == list(range(10, 54))


def test_duration_override_only_on_explicit_export():
    pl = pytest.importorskip("polars")

    class External(pl.Series):
        def to_numpy(self, *args, **kwargs):
            return np.array([19], dtype="timedelta64[us]")

        def cast(self, *args, **kwargs):
            pytest.fail("implicit cast")

    spans = External("d", [7], dtype=pl.Duration("us"))
    dates = Pddt([2], unit="us")
    assert (dates + spans).asi8.tolist() == [9]
    assert (dates + spans.to_numpy()).asi8.tolist() == [21]


def test_duration_mixed_units_pack_only_final_sum():
    pl = pytest.importorskip("polars")
    source = Pddt([-10**18, None, 1], unit="ns", name="time")
    spans = pl.Series([10**16, 1, 0], dtype=pl.Duration("us"))
    result = source + spans
    assert result.asi8.tolist() == [9 * 10**18, MIN, 1]
    assert result.unit == "ns" and result.name == "time"
    with pytest.raises(ValueError, match=r"result\[1\]"):
        Pddt([0, 0], unit="us") + pl.Series([1000, 1], dtype=pl.Duration("ns"))
    assert source.asi8.tolist() == [-10**18, MIN, 1]
