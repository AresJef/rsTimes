"""Cross-version storage, frequency and formatting invariants for Pddt."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from copy import copy, deepcopy
from datetime import timedelta, timezone
from importlib.resources import files
from importlib.util import find_spec
import pickle
from pathlib import Path
from threading import Barrier, local
from zoneinfo import TZPATH, ZoneInfo

import numpy as np
import pandas as pd
import pytest

from rstimes import Pddt, _native
from rstimes._pddt import compat, ops
from rstimes_test_support.subproc import run_isolated_python

pytestmark = pytest.mark.pandas


@pytest.mark.skipif(find_spec("pyarrow") is not None, reason="requires an absent PyArrow backend")
def test_cold_import_defers_string_backend_until_formatting():
    script = """
import sys
import pandas as pd

assert "rstimes" not in sys.modules
pd.options.future.infer_string = True
pd.options.mode.string_storage = "pyarrow"

from rstimes import Pddt
from rstimes._pddt import compat

assert compat._INTEGER_BUFFERS
assert pd.options.future.infer_string is True
assert pd.options.mode.string_storage == "pyarrow"
source = Pddt([0], unit="s")
assert source.year.tolist() == [1970]
assert source.strftime(chr(0xd800)).dtype == object
for index in (pd.DatetimeIndex([0]), source):
    try:
        index.strftime("%Y")
    except ImportError as error:
        assert "pyarrow" in str(error).lower()
    else:
        raise AssertionError("ordinary formatting must require the selected backend")
"""
    run_isolated_python("-c", script, check=True)


@pytest.mark.parametrize("mask", [[], [0], [1, 1], [0, 1, 0]])
def test_private_integer_columns(mask):
    assert compat._INTEGER_BUFFERS
    columns = []
    for dtype in ("int64", "uint32", "int16", "int8"):
        data = bytearray(np.arange(len(mask), dtype=dtype).tobytes())
        columns.append((dtype, data, bytearray(mask), dtype))
    with (pd.option_context("mode.copy_on_write", True) if pd.__version__.startswith("2.")
          else nullcontext()):
        frame = compat._integer_frame(columns, pd.RangeIndex(len(mask)))
        for name, data, missing, dtype in columns:
            array = frame[name].array
            assert array._data.dtype == np.dtype(dtype)
            assert array._data.flags.writeable and array._mask.flags.writeable
            assert array.isna().tolist() == list(map(bool, mask))
            if mask:
                assert np.shares_memory(array._data, np.frombuffer(data, dtype=dtype))
                assert np.shares_memory(array._mask, np.frombuffer(missing, dtype=np.bool_))
        pd.testing.assert_frame_equal(frame, pickle.loads(pickle.dumps(frame)))
        if mask:
            before = frame.copy()
            view = frame[:]
            frame.iloc[0, 0] = 9
            assert frame.iloc[0, 0] == 9
            pd.testing.assert_frame_equal(view, before)
            pd.testing.assert_frame_equal(frame.iloc[:, 1:], before.iloc[:, 1:])
            array = compat._integer_array(columns[0][1], columns[0][2], "int64")
            array[0] = 7
            assert np.frombuffer(columns[0][1], dtype="int64")[0] == 7
            assert columns[0][2][0] == 0


def test_readonly_and_failed_probe_copy(monkeypatch):
    for raw in (bytes, bytearray):
        if raw is bytearray:
            monkeypatch.setattr(compat, "_INTEGER_BUFFERS", False)
        data, mask = raw(8), raw([1])
        result = compat._integer_array(data, mask, "int64")
        result[0] = 3
        assert data == bytes(8) and mask == bytes([1])
        copied = ops._native_integer_array(np.frombuffer(data, dtype="int64"), "int64",
                                           np.frombuffer(mask, dtype=np.bool_))
        copied[0] = 4
        assert data == bytes(8) and mask == bytes([1])


@pytest.mark.parametrize("unit", ["s", "ms", "us", "ns"])
@pytest.mark.parametrize("zone", [None, timezone.utc, timezone(timedelta(hours=3)),
                                  timezone(timedelta(0), "named"), ZoneInfo("Asia/Tokyo"), "file"])
def test_prepared_ticks(unit, zone):
    if zone == "file":
        path = next((path for root in TZPATH if (path := Path(root) / "Asia/Tokyo").is_file()), None)
        if path is None:
            path = files("tzdata.zoneinfo").joinpath("Asia", "Tokyo")
        with path.open("rb") as stream:
            zone = ZoneInfo.from_file(stream)
    if compat._ARRAY_HAS_FREQ:
        assert compat._PREPARED_RANGE_ARRAY is not None
    values = np.arange(3).view(f"datetime64[{unit}]")
    freq = {"s": pd.offsets.Second, "ms": pd.offsets.Milli,
            "us": pd.offsets.Micro, "ns": pd.offsets.Nano}[unit]()
    for options in ({}, {"freq": None}, {"freq": freq, "frequency": "generated"}):
        result = compat._finish_ticks(Pddt, values, zone=zone, name="dates", **options)
        assert result.unit == unit and result.name == "dates" and result.tz is zone
        assert result.freq == options.get("freq")
        np.testing.assert_array_equal(result.asi8, [0, 1, 2])
        if compat._ARRAY_HAS_FREQ and "frequency" in options:
            assert np.shares_memory(result.asi8, values)


def test_frequency_provenance(monkeypatch):
    regular = pd.date_range("2000-01-01", periods=3, freq="D").array
    if compat._ARRAY_HAS_FREQ:
        assert compat._finish_ticks(Pddt, regular).freq == pd.offsets.Day()
        assert compat._finish_ticks(Pddt, regular, freq=None).freq is None
    values = np.array([0, 1, 3], dtype="datetime64[s]")
    freq = pd.offsets.Second()
    for flag in (compat._ARRAY_HAS_FREQ, False):
        monkeypatch.setattr(compat, "_ARRAY_HAS_FREQ", flag)
        with pytest.raises(ValueError):
            compat._finish_ticks(Pddt, values, freq=freq)
        assert compat._finish_ticks(Pddt, values, freq=freq, frequency="derived").freq is None
        result = compat._finish_ticks(Pddt, np.arange(3).view("datetime64[s]"),
                                      freq=freq, frequency="derived")
        assert result.freq == freq


def test_timedelta_reuses_prepared_array(monkeypatch):
    source = Pddt([0, 1], unit="s", name="a")
    if compat._ARRAY_HAS_FREQ:
        monkeypatch.setattr(compat, "_date_array", lambda *args: pytest.fail("extra array"))
    result = source + timedelta(seconds=1)
    assert result.asi8.tolist() == [1, 2] and result.name == "a" and result.freq is None


class CountingIndex(Pddt):
    calls = 0

    def __new__(cls, data, **kwargs):
        cls.calls += 1
        return super().__new__(cls, data, **kwargs)


def test_subclass_constructor_and_recovery():
    CountingIndex.calls = 0
    result = compat._finish_ticks(CountingIndex, np.arange(3).view("datetime64[us]"),
                                  zone=timezone.utc, name="dates")
    for restored in (copy(result), deepcopy(result), pickle.loads(pickle.dumps(result))):
        assert type(restored) is CountingIndex and restored.equals(result)
    assert CountingIndex.calls == 1

    class BusinessArray(pd.arrays.DatetimeArray):
        def view(self, dtype=None):
            pytest.fail("business view")

    array = BusinessArray._simple_new(np.arange(3).view("datetime64[us]"),
                                      dtype=np.dtype("datetime64[us]"))
    source = pd.DatetimeIndex.__new__(Pddt, array, copy=False)
    assert type(source._data) is BusinessArray
    result = source + timedelta(microseconds=1)
    assert type(result._data) is pd.arrays.DatetimeArray and result.asi8.tolist() == [1, 2, 3]


@pytest.mark.parametrize("infer", [False, True])
@pytest.mark.parametrize("storage", ["auto", "python", "pyarrow"])
def test_strftime_options(infer, storage):
    sources = [Pddt(values, unit="s", name="date") for values in ([], [None], [0, None])]
    with pd.option_context("future.infer_string", infer, "mode.string_storage", storage):
        try:
            expected = pd.DatetimeIndex([]).strftime("%Y").dtype
        except ImportError:
            with pytest.raises(ImportError, match="pyarrow"):
                sources[-1].strftime("%Y")
        else:
            for source in sources:
                result = source.strftime("%Y")
                assert result.name == "date" and result.dtype == expected
                assert result.isna().tolist() == source.isna().tolist()
        assert sources[-1].strftime("\ud800").dtype == object


def test_legacy_storage_warning(monkeypatch):
    if pd.__version__.startswith("2."):
        # 2.3.3 rejects this spelling in option_context but StringDtype warns.
        source = Pddt([0], unit="s")
        options = {"future.infer_string": True, "mode.string_storage": "pyarrow_numpy"}
        monkeypatch.setattr(pd, "get_option", options.__getitem__)
        for _ in range(2):
            with pytest.warns(FutureWarning, match="pyarrow_numpy"):
                try:
                    source.strftime("%Y")
                except ImportError as error:
                    assert "pyarrow" in str(error)


def test_concurrent_strftime_uses_observed_options(monkeypatch):
    source = Pddt([0, None], unit="s")
    barrier = Barrier(4)
    observed = local()
    read = pd.get_option

    def record(key):
        value = read(key)
        if key == "future.infer_string":
            observed.infer = value
        return value

    def run(worker):
        barrier.wait(timeout=15)
        for _ in range(100):
            if worker == 0:
                with pd.option_context("future.infer_string", True, "mode.string_storage", "python"):
                    source.strftime("%Y")
            else:
                result = source.strftime("%Y")
                assert (result.dtype == object) == (not observed.infer)
                assert result[0] == "1970" and pd.isna(result[1])

    monkeypatch.setattr(pd, "get_option", record)
    with pd.option_context("future.infer_string", False, "mode.string_storage", "auto"):
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(run, range(4)))


def test_query_carriers(monkeypatch):
    source = Pddt([0, None], unit="s", name="source")
    assert source.year.dtype == "float64" and np.isnan(source.year[1])
    assert source.year.name == "source"
    assert Pddt([0], unit="s").year.dtype == "int32"
    assert Pddt([2**62], unit="s").year.dtype == "int64"
    iso = source.isocalendar()
    assert iso.index.equals(source) and iso.index.name == source.name
    assert list(map(str, iso.dtypes)) == ["Int64", "UInt32", "UInt32"]
    assert iso.iloc[0].tolist() == [1970, 1, 4] and iso.iloc[1].isna().all()
    assert source.is_year(1970).tolist() == [True, False]
    for frame in (source.timedf(), source.utctimedf()):
        assert isinstance(frame.index, pd.RangeIndex)
        assert list(map(str, frame.dtypes)) == ["Int64"] + ["Int8"] * 6 + ["Int16", "Int8"]
        assert frame.iloc[1].isna().all()
    assert source.timedf().tm_isdst.iloc[0] == -1
    assert source.isoyear().name == "isoyear" and str(source.isoyear().dtype) == "Int64"
    monkeypatch.setattr(ops, "_pddt_query", lambda *args: (
        bytearray(np.array([1970, 0], dtype="int64").tobytes()), bytearray([0, 1])))
    assert source.isoyear().tolist() == [1970, pd.NA]


@pytest.mark.parametrize("dtype", ["datetime64[ns]", "timedelta64[s]", "uint64", "float64"])
def test_native_snapshot_view_and_alias(dtype):
    owner = np.arange(25, dtype="int64").tobytes()
    source = np.frombuffer(owner, dtype=dtype)
    assert _native._pddt_data(source) is owner
    span = _native._pddt_data(source[4:14])
    assert isinstance(span, _native._PddtTicks)
    assert _native._pddt_rescale(span, "s", "s", False, "Pddt.as_unit") == owner[32:112]
    alias = bytearray(owner)
    readonly = np.frombuffer(alias, dtype=dtype)
    readonly.flags.writeable = False
    snapshot = _native._pddt_data(readonly)
    alias[0] = 1
    assert snapshot == owner
