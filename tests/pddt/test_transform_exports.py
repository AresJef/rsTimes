"""Pddt direct boundaries, independent nullable storage and callback ordering."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from datetime import timedelta, timezone
import pickle
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from rstimes import Pddt, _native
from rstimes._pddt import compat, ops

pytestmark = pytest.mark.pandas


@pytest.mark.parametrize("method", ["isoyear", "isocalendar", "timedf", "utctimedf"])
@pytest.mark.parametrize("missing", [False, True])
def test_private_column_owners_survive_pandas_assembly(monkeypatch, method, missing):
    captured = []
    assembled = []
    source = Pddt([0, None if missing else 1], unit="s", name="stamp")

    def capture(data, mask, dtype):
        captured.append((data, mask, dtype))
        array = original(data, mask, dtype)
        assembled.append(array)
        return array

    def capture_copy(values, dtype, missing):
        array = original_copy(values, dtype, missing)
        captured.append((array._data, array._mask, dtype))
        return array

    original_copy = ops._native_integer_array
    monkeypatch.setattr(ops, "_native_integer_array", capture_copy)
    original = compat._integer_array
    monkeypatch.setattr(ops, "_integer_array", capture)
    monkeypatch.setattr(compat, "_integer_array", capture)
    cow = pd.option_context("mode.copy_on_write", True) if pd.__version__.startswith("2.") else nullcontext()
    with cow:
        result = getattr(source, method)()
        if method == "isoyear":
            assert result.name == method and str(result.dtype) == "Int64"
            arrays = [result.array]
        else:
            arrays = [column.array for _, column in result.items()]
            if method == "isocalendar":
                assert result.index is source and result.index.name == "stamp"
                assert list(map(str, result.dtypes)) == ["Int64", "UInt32", "UInt32"]
            else:
                assert isinstance(result.index, pd.RangeIndex)
                assert list(map(str, result.dtypes)) == ["Int64", *(["Int8"] * 6), "Int16", "Int8"]
        owners = [owner for data, mask, _ in captured for owner in (data, mask)]
        assert len({id(owner) for owner in owners}) == len(arrays) * 2
        for array, (data, mask, dtype) in zip(arrays, captured, strict=True):
            if method == "isocalendar":
                assert data.flags.owndata and mask.flags.owndata
            else:
                assert type(data) is type(mask) is bytearray
            assert bytes(mask) == bytes([0, missing])
            assert np.shares_memory(array._data, np.frombuffer(data, dtype=dtype))
            assert np.shares_memory(array._mask, np.frombuffer(mask, dtype="?"))
            assert array._data.flags.writeable and array._mask.flags.writeable
        restored = pickle.loads(pickle.dumps(result))
        if method == "isoyear":
            assembled[0][1] = 17
            assert result[1] == 17 and captured[0][1][1] == 0
            pd.testing.assert_index_equal(restored, source.isoyear())
        else:
            view = result[:]
            result.iloc[1, 0] = 17
            assert result.iloc[1, 0] == 17
            pd.testing.assert_frame_equal(view, restored)
            pd.testing.assert_frame_equal(result.iloc[:, 1:], restored.iloc[:, 1:])
            pd.testing.assert_frame_equal(restored, getattr(source, method)())


@pytest.mark.parametrize("zone,marker", [
    (None, -1), (timezone.utc, -1), (timezone(timedelta(0), "named"), -1),
    (ZoneInfo("UTC"), 0),
])
def test_first_valid_dst_and_large_fixed_table(zone, marker):
    source = Pddt([None] + [0] * 16384, unit="s", tz=zone)
    for frame, expected in [(source.timedf(), marker), (source.utctimedf(), 0)]:
        assert frame.iloc[0].isna().all()
        assert frame.iloc[1].tolist() == [1970, 1, 1, 0, 0, 0, 3, 1, expected]
        assert frame.iloc[-1].tolist() == frame.iloc[1].tolist()


class Counted(Pddt):
    calls = 0

    def __len__(self):
        self.calls += 1
        return super().__len__()

    def get_book(self):
        return self.book


def test_year_carriers_and_no_length_without_target():
    for values, dtype in [([0], "int32"), ([10**17], "int64"), ([0, None], "float64")]:
        source = Counted(values, unit="s", name="stamp")
        source.calls = 0
        with pytest.raises(ValueError, match="ambiguous"):
            source.pddt.replace(day=1, ambiguous="invalid")
        assert source.calls == 0
        year = source.year
        assert year.name == "stamp" and str(year.dtype) == dtype
        if len(values) == 2:
            assert np.isnan(year[1])
        assert str(source.isoyear().dtype) == "Int64"
        assert str(source.days_in_year().dtype) == "Int64"
        assert source.calls == 0
        source.is_month(1)
        assert source.calls == 1


@pytest.mark.parametrize("values, zone, freq", [
    ([], None, None),
    ([0, None, 86400], None, None),
    ([0, None, 86400], ZoneInfo("UTC"), None),
    ([0, 86400, 172800], None, "D"),
])
def test_isocalendar_preserves_subclass_and_only_host_reads_length(monkeypatch, values, zone, freq):
    source = Counted(values, unit="s", name="stamp", tz=zone, freq=freq)
    source.book = "book"
    ticks = source.asi8.copy()
    expected = pd.DatetimeIndex(source).isocalendar().astype({"year": "Int64"})
    host_calls = []

    original_frame = pd.DataFrame

    def assemble(columns, *, index, copy):
        # The native query and Python adaptation must finish without len(source).
        assert index is source and source.calls == 0
        frame = original_frame(columns, index=index, copy=copy)
        host_calls.append(source.calls)
        return frame

    with monkeypatch.context() as patch:
        patch.setattr(ops.pd, "DataFrame", assemble)
        source.calls = 0
        frame = source.isocalendar()
    assert host_calls == [source.calls]
    assert frame.index is source and type(frame.index) is Counted
    assert frame.index.get_book() == "book" and frame.index.name == "stamp"
    assert frame.index.tz is zone
    if freq:
        assert frame.index.freq == pd.offsets.Day()
    np.testing.assert_array_equal(frame.index.asi8, ticks)
    pd.testing.assert_frame_equal(frame.reset_index(drop=True), expected.reset_index(drop=True))


def test_replace_date_before_mask_and_ordered_component_consumption():
    events = []

    class Source(Pddt):
        def __len__(self):
            events.append("length")
            return super().__len__()

    class Field:
        def __init__(self, name, value):
            self.name = name
            self.value = value

        def __index__(self):
            events.append(self.name)
            return self.value

    source = Source(["2024-01-31"])
    events.clear()
    with pytest.raises(ValueError, match="day"):
        source.pddt.replace(year=Field("year", 2024), month=Field("month", 2),
                            ambiguous=[True, False])
    assert events == ["length", "year", "month"]


@pytest.mark.parametrize("method", ["isoyear", "timedf", "strftime", "add", "to_start_of", "diff"])
def test_snapshot_precedes_unit_callback(method):
    ticks = np.array([0, 1], dtype="i8")
    armed = False

    class Source(Pddt):
        @property
        def asi8(self):
            return ticks

        @property
        def unit(self):
            nonlocal armed
            if armed:
                armed = False
                ticks[:] = 1_893_456_000
            return "s"

    source = Source([0, 1], unit="s")
    armed = True
    if method == "isoyear":
        assert source.isoyear().tolist() == [1970, 1970]
    elif method == "timedf":
        assert source.timedf().tm_year.tolist() == [1970, 1970]
    elif method == "strftime":
        assert source.strftime("%Y").tolist() == ["1970", "1970"]
    elif method == "diff":
        assert source.diff(np.datetime64(0, "s"), "s").tolist() == [0, 1]
    else:
        result = source.add(days=1) if method == "add" else source.to_start_of("M")
        expected = [86400, 86401] if method == "add" else [0, 0]
        assert result._data.asi8.tolist() == expected
    assert not armed and ticks.tolist() == [1_893_456_000] * 2


def test_boundary_cache_overflow_and_attached_fallback():
    source = Pddt([None, 2**63 - 1], unit="ns", tz=timezone.utc)
    with pytest.raises(OverflowError, match=r"result\[1\]"):
        source.to_end_of("Y")
    assert source.is_end_of("Y").tolist() == [False, False]
    assert source.asi8.tolist() == [-2**63, 2**63 - 1]
    regional = Pddt(["2024-03-31 12:00"], tz="Europe/Paris", unit="s")
    assert regional.to_start_of("M")[0].isoformat() == "2024-03-01T00:00:00+01:00"
    assert regional.to_end_of("D")[0].isoformat() == "2024-03-31T23:59:59+02:00"


@pytest.mark.parametrize("unit", ["s", "ms", "us", "ns"])
@pytest.mark.parametrize("bucket,expected", [("Y", 1), ("Q", 5), ("M", 15)])
def test_diff_calendar_targets_with_nat(unit, bucket, expected):
    source = Pddt(["2024-04-01", None, "1970-01-01"], unit=unit)
    target = np.array(["2023-01-31", "1900-01-01", "NaT"], dtype=f"datetime64[{unit}]")
    result = source.diff(target, bucket)
    assert result.tolist() == [expected, pd.NA, pd.NA]
    assert result.name == "diff" and str(result.dtype) == "Int64"
    with pytest.raises(TypeError, match="naive and aware"):
        source.tz_localize(timezone.utc).diff(target, bucket)


def test_format_cache_eviction_threads_and_frozen_expression():
    pl = pytest.importorskip("polars")
    from rstimes import Pldt

    source = Pddt([0, 1, None, 2], unit="ns")
    empty = source.strftime("")
    assert empty[:2].tolist() == ["", ""] and pd.isna(empty[2]) and empty[3] == ""
    fmt = "%Y|%.9f"
    context = _native._strftime_prepare(fmt)
    snapshot = context.plugin_data()
    expr = pl.col("stamp").pldt.strftime(fmt)
    frame = pl.DataFrame({"stamp": Pldt([0, None, 1], unit="ns")})
    lazy = frame.lazy().select(expr)
    assert lazy.collect_schema()["stamp"] == pl.String

    def render(i):
        prefix = "🌏" * (300 if i % 7 == 0 else 1) + str(i)
        rendered = source.strftime(prefix + "%Y")
        assert rendered[:2].tolist() == [prefix + "1970"] * 2
        assert pd.isna(rendered[2]) and rendered[3] == prefix + "1970"
        assert source.strftime(fmt)[1] == "1970|.000000001"

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(render, range(96)))
    assert context.plugin_data() == snapshot
    for result in (frame.select(expr), lazy.collect()):
        assert result.columns == ["stamp"] and result.dtypes == [pl.String]
        assert result["stamp"].to_list() == ["1970|.000000000", None, "1970|.000000001"]
