"""Native RHS ownership, arithmetic phase order and pandas dispatch."""

from datetime import timedelta, timezone
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from rstimes import Delta, Pddt, _native
from rstimes._pddt import ops

MIN = -(1 << 63)


@pytest.fixture(params=[ops._binary, _native._pddt_binary_direct], ids=["two-stage", "direct"])
def binary(request):
    return request.param


@pytest.mark.parametrize("kind", ["numpy", "index", "array", "polars"])
def test_duration_columns(binary, kind):
    dates = Pddt([5, 10, None, -4], unit="us", name="stamp")
    spans = np.array([1, "NaT", 100, -2], dtype="timedelta64[ms]")
    if kind == "index":
        spans = pd.TimedeltaIndex(spans)
    elif kind == "array":
        spans = pd.TimedeltaIndex(spans).array
    elif kind == "polars":
        pl = pytest.importorskip("polars")
        spans = pl.Series("a\0b", [1, None, 100, -2], dtype=pl.Duration("ms"))
    for subtract, reflected in [(False, False), (False, True), (True, False)]:
        result = binary(dates, spans, subtract, reflected)
        assert type(result) is Pddt and result.unit == "us" and result.name == "stamp"
        sign = -1 if subtract else 1
        assert result.asi8.tolist() == [5 + sign * 1000, MIN, MIN, -4 - sign * 2000]


@pytest.mark.parametrize("kind", ["numpy", "index", "pddt", "polars"])
def test_date_columns(binary, kind):
    dates = Pddt([1, 2, None, 4], unit="s", name="stamp")
    rhs = np.array([1, "NaT", 2, -4], dtype="datetime64[ns]")
    if kind == "index":
        rhs = pd.DatetimeIndex(rhs)
    elif kind == "pddt":
        rhs = Pddt(rhs)
    elif kind == "polars":
        pl = pytest.importorskip("polars")
        rhs = pl.Series([1, None, 2, -4], dtype=pl.Datetime("ns"))
    assert binary(dates, rhs) is NotImplemented
    result = binary(dates, rhs, subtract=True)
    assert type(result) is pd.TimedeltaIndex and result.unit == "ns" and result.name == "stamp"
    assert result.asi8.tolist() == [999_999_999, MIN, MIN, 4_000_000_004]
    with pytest.raises(TypeError, match="timezone-aware"):
        binary(Pddt([None] * 4, unit="s", tz="UTC"), rhs, subtract=True)


@pytest.mark.parametrize("tail", [[], [None]])
def test_polars_valid_minimum_with_and_without_nulls(binary, tail):
    pl = pytest.importorskip("polars")
    dates = Pddt([1] * (1 + len(tail)), unit="ns")
    spans = pl.Series([MIN, *tail], dtype=pl.Duration("ns"))
    assert binary(dates, spans).asi8.tolist() == [MIN + 1] + [MIN] * len(tail)
    rhs = pl.Series([MIN, *tail], dtype=pl.Datetime("ns"))
    negative = Pddt([-1] * len(dates), unit="ns")
    assert binary(negative, rhs, True).asi8.tolist() == [-MIN - 1] + [MIN] * len(tail)


def test_decode_errors_precede_nat_and_projection(binary):
    dates = Pddt([0, None], unit="s")
    with pytest.raises(TypeError, match="fixed durations"):
        binary(dates, np.array(["NaT", 1], dtype="timedelta64[M]"))
    with pytest.raises(OverflowError, match=r"other\[1\]"):
        binary(dates, np.array([10**10, 2**63 - 1], dtype="timedelta64[1000000W]"))
    with pytest.raises(ValueError, match="length"):
        binary(dates, np.array([1], dtype="timedelta64[M]"))
    assert dates.asi8.tolist() == [0, MIN]


@pytest.mark.parametrize("base", [pd.Series, pd.DataFrame])
def test_pandas_alignment_guard_before_any_read(binary, base):
    class Trap(base):
        def __getattribute__(self, name):
            raise AssertionError(name)

        def __len__(self):
            raise AssertionError("right length")

    class Left(Pddt):
        def __len__(self):
            raise AssertionError("left length")

    other = object.__new__(Trap)
    left = Left([0], unit="s")
    for subtract, reflected in [(False, False), (False, True), (True, False)]:
        assert binary(left, other, subtract, reflected) is NotImplemented


def test_series_alignment_and_parent_delegation(binary):
    dates = Pddt([0, 1], unit="s")
    spans = pd.Series(pd.to_timedelta([1, 2], unit="s"), index=["b", "a"])
    assert binary(dates, spans) is NotImplemented
    result = dates + spans
    assert type(result) is pd.Series and list(result.index) == ["b", "a"]
    assert result.dt.second.tolist() == [1, 3]
    offset = pd.DateOffset(days=1)
    expected = pd.DatetimeIndex.__add__(dates, offset)
    pd.testing.assert_index_equal(binary(dates, offset), expected)


@pytest.mark.parametrize("kind", ["numpy", "polars", "objects"])
def test_length_reentry_and_iteration_order(binary, kind):
    raw = np.array([1, 2, 3], dtype="i8")
    events = []

    class Dates(Pddt):
        armed = False

        def __len__(self):
            if self.armed:
                events.append("length")
                raw[:] = 10
            return super().__len__()

    class Items(list):
        def __iter__(self):
            events.append("iteration")
            return super().__iter__()

    dates = Dates([1, 1, 1], unit="us")
    rhs = raw.view("timedelta64[us]")
    if kind == "polars":
        pl = pytest.importorskip("polars")
        rhs = pl.Series(raw).cast(pl.Duration("us"))
    elif kind == "objects":
        rhs = Items(timedelta(microseconds=i) for i in [1, 2, 3])
    dates.armed = True
    assert binary(dates, rhs).asi8.tolist() == [2, 3, 4]
    assert raw.tolist() == [10, 10, 10]
    if kind == "objects":
        assert events[:2] == ["length", "iteration"] and events.count("iteration") == 1


def test_owned_subspan_and_mask_outlive_preparation():
    def prepare():
        rhs = np.frombuffer(np.arange(24, dtype="i8").tobytes(), dtype="timedelta64[us]")[2:-2]
        return _native._pddt_operand(rhs, True, 20, "Pddt.__add__", False, False,
                                     _native._pddt_data(rhs), "m", "us", 1, None, bytes([1] + [0] * 19))

    operand = prepare()
    for _ in range(2):
        packed, unit, duration, changed = _native._pddt_binary(
            bytes(160), "us", None, operand, False, "Pddt.__add__")
        assert (unit, duration, changed) == ("us", False, True)
        assert np.frombuffer(packed, "i8").tolist() == [MIN, *range(3, 22)]


@pytest.mark.parametrize("zone", [None, timezone(timedelta(hours=5, minutes=45)), ZoneInfo("America/New_York")])
def test_zero_clock_calendar_and_subsecond_replacement(binary, zone):
    dates = Pddt(["2024-01-31 12:00:00.000000789", None], unit="ns", tz=zone)
    assert binary(dates, Delta()) is dates
    assert binary(dates, Delta(months=1)).asi8.tolist() == [
        pd.Timestamp("2024-02-29 12:00:00.000000789", tz=zone).value, MIN]
    assert binary(dates, Delta(microsecond=1)).asi8.tolist() == [
        pd.Timestamp("2024-01-31 12:00:00.000001", tz=zone).value, MIN]
    spring = Pddt(["2024-03-09 12:00"], unit="ns", tz=zone)
    moved = binary(spring, Delta(days=1))
    assert moved.asi8.tolist() == [pd.Timestamp("2024-03-10 12:00", tz=zone).value]
    assert binary(moved, Delta(days=1), subtract=True).equals(spring)


def test_zero_clock_errors_and_missing_rows(binary):
    dates = Pddt([0], unit="s")
    huge = Delta(years=2**63 - 1)
    with pytest.raises(OverflowError, match="outside the requested unit"):
        binary(dates, huge)
    with pytest.raises(ValueError, match="cannot preserve"):
        binary(dates, Delta(microsecond=1))
    missing = Pddt([None], unit="s")
    assert binary(missing, huge) is missing
    assert dates.asi8.tolist() == [0]


@pytest.mark.parametrize("unit", ["s", "ms", "us", "ns"])
def test_scaled_endian_and_noncontiguous_storage(binary, unit):
    dates = Pddt([10, None, 30], unit=unit)
    values = np.array([1, 0, 2, 0, -3, 0], dtype=f"timedelta64[2{unit}]")
    for spans in (values[::2], values[::2].astype(values.dtype.newbyteorder(">"))):
        assert binary(dates, spans).asi8.tolist() == [12, MIN, 24]
    assert binary(dates, np.zeros(3, dtype=f"timedelta64[{unit}]")) is dates


def test_real_callbacks_once_and_exception_identity(binary):
    calls = []
    failure = RuntimeError("callback failed")

    class Span(timedelta):
        def __radd__(self, value):
            calls.append(value)
            raise failure

    dates = Pddt([None, 0], unit="s")
    assert binary(dates, Span()) is NotImplemented
    with pytest.raises(RuntimeError) as caught:
        binary(dates, [Span(), Span()])
    assert caught.value is failure
    assert calls == [pd.Timestamp(0)]
    assert dates.asi8.tolist() == [MIN, 0]


def test_lhs_snapshot_before_unit_property(binary):
    raw = np.array([1, 2], dtype="i8")

    class Dates(Pddt):
        armed = False

        @property
        def asi8(self):
            return raw if self.armed else super().asi8

        @property
        def unit(self):
            if self.armed:
                raw[:] = 77
            return super().unit

    dates = Dates([1, 2], unit="us")
    dates.armed = True
    result = binary(dates, np.array([2, 3], dtype="timedelta64[us]"))
    assert result.asi8.tolist() == [3, 5]
    assert raw.tolist() == [77, 77]
