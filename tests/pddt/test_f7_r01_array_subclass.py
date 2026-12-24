"""DatetimeArray subclass boundaries for Pddt construction and timezone changes."""
from datetime import timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from rstimes import Pddt
import rstimes.pddt as pddt_module

pytestmark = pytest.mark.pandas


NY = ZoneInfo("America/New_York")
TOKYO = ZoneInfo("Asia/Tokyo")
TICKS = [0, 17]


def _source(array_type, index_type=pd.DatetimeIndex):
    raw = np.array(TICKS, dtype="datetime64[ns]")
    dtype = pd.DatetimeTZDtype(tz=NY, unit="ns")
    if pd.__version__.split(".")[0] == "2":
        array = array_type(raw, dtype=dtype, copy=False)
    else:
        # pandas 3 uses an abstract __init__ for subclasses. This one fixture
        # explicitly allocates a real subclass; calls under test stay public.
        array = array_type._simple_new(raw, dtype=dtype)
    source = pd.DatetimeIndex.__new__(index_type, array, name="market", copy=False)
    assert type(source) is index_type and type(source._data) is array_type
    return source


def _assert_result(result, zone, ticks):
    assert type(result) is Pddt and type(result._data) is pd.arrays.DatetimeArray
    assert type(result.array) is pd.arrays.DatetimeArray
    assert result.tz is zone and result.unit == "ns"
    assert result.name == "market" and result.freq is None
    assert result.asi8.tolist() == ticks
    print({"ticks": result.asi8.tolist(), "unit": result.unit, "name": result.name,
           "tz": str(result.tz), "array": type(result.array).__name__, "freq": result.freq})


@pytest.mark.parametrize("reject_view", [False, True], ids=["records-view", "rejects-view"])
def test_native_index_constructor_avoids_array_view_override(reject_view):
    callbacks = []

    class BusinessArray(pd.arrays.DatetimeArray):
        def view(self, dtype=None):
            callbacks.append("view")
            if reject_view:
                raise LookupError("business view override")
            return super().view(dtype)

    source = _source(BusinessArray)
    callbacks.clear()
    try:
        result = Pddt(source, copy=False)
        _assert_result(result, NY, TICKS)
        assert callbacks == []
    finally:
        print({"surface": "Pddt", "callback": callbacks, "source_ticks": source.asi8.tolist()})


@pytest.mark.parametrize("method", ["tz_convert", "astimezone", "tz_switch"])
def test_aware_conversion_avoids_array_tz_convert_override(method):
    callbacks = []

    class BusinessArray(pd.arrays.DatetimeArray):
        def tz_convert(self, tz):
            callbacks.append("tz_convert")
            raise LookupError("business tz_convert override")

    source = _source(BusinessArray, Pddt)
    callbacks.clear()
    try:
        result = getattr(source, method)(TOKYO)
        _assert_result(result, TOKYO, TICKS)
        assert callbacks == []
    finally:
        print({"surface": method, "callback": callbacks, "source_ticks": source.asi8.tolist()})


def test_array_subclass_zone_switch_can_return_local_clock():
    class BusinessArray(pd.arrays.DatetimeArray):
        def tz_convert(self, tz):
            raise AssertionError("local clock output does not call the array override")

    source = _source(BusinessArray, Pddt)
    local_ticks = [time + timedelta(hours=9) // timedelta(microseconds=1) * 1000 for time in TICKS]
    _assert_result(source.tz_switch(TOKYO, naive=True), None, local_ticks)


def test_standard_arrays_keep_constructor_and_conversion_shortcuts(monkeypatch):
    source = _source(pd.arrays.DatetimeArray)

    def unexpected_fallback(*args, **kwargs):
        pytest.fail("exact arrays should use the existing fast path")

    monkeypatch.setattr(pddt_module, "_prepare", unexpected_fallback)
    value = Pddt(source, copy=False)
    _assert_result(value, NY, TICKS)
    assert np.shares_memory(source.asi8, value.asi8)
    monkeypatch.setattr(pddt_module, "_utc_values", unexpected_fallback)
    for method in ("tz_convert", "astimezone", "tz_switch"):
        _assert_result(getattr(value, method)(TOKYO), TOKYO, TICKS)


def test_native_index_constructor_and_values_naive_avoid_index_array_view_hop(monkeypatch):
    callbacks = []

    class BusinessArray(pd.arrays.DatetimeArray):
        def view(self, dtype=None):
            callbacks.append("view")
            raise LookupError("business view override")

    # Newer pandas implements Index.array via self._data.view(); Pddt fast
    # paths must inspect _data directly before calling view().
    monkeypatch.setattr(pd.DatetimeIndex, "array", property(lambda self: self._data.view()))
    source = _source(BusinessArray)
    result = Pddt(source, copy=False)
    _assert_result(result, NY, TICKS)
    pddt_source = _source(BusinessArray, Pddt)
    expected_naive = [tick - 5 * 3600 * 10**9 for tick in TICKS]
    actual_naive = pddt_source.values_naive
    assert actual_naive.dtype == np.dtype("datetime64[ns]")
    assert actual_naive.view("int64").tolist() == expected_naive
    assert callbacks == []
