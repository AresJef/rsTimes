"""Pandas storage and version-specific construction capabilities."""

from __future__ import annotations

import numpy as np
from datetime import timezone
from typing import Literal, TYPE_CHECKING, cast
from zoneinfo import ZoneInfo
from .._core.localization import resolve_timezone as _timezone
from .._native import _pddt_result_type
from ..errors import _external_error, _own_error

from .._core.optional import loaded_pandas

if TYPE_CHECKING:
    import pandas as pd

else:
    pd = loaded_pandas()
    if pd is None:
        raise RuntimeError("pandas adapter used before pandas was loaded")

_Unit = Literal["s", "ms", "us", "ns"]
_PDDT_BASE: type[pd.DatetimeIndex]


def register_index(cls: type[pd.DatetimeIndex]):
    global _PDDT_BASE
    _PDDT_BASE = cls


_ARRAY_HAS_FREQ = hasattr(pd.arrays.DatetimeArray, "freq")
def _prepared_array_factory():
    # Only the older pandas layout stores validated frequency on the array.
    # Verify the factory can carry that metadata while sharing exact ticks.
    factory = getattr(pd.arrays.DatetimeArray, "_simple_new", None)
    if not _ARRAY_HAS_FREQ or factory is None:
        return None
    values = np.arange(2, dtype="int64").view("datetime64[us]")
    freq = pd.offsets.Micro()
    try:
        result = factory(values, freq=freq, dtype=values.dtype)
        utc_dtype = pd.DatetimeTZDtype(unit="us", tz=timezone.utc)
        utc = factory(values, freq=None, dtype=utc_dtype)
    except (TypeError, ValueError, AttributeError, AssertionError):
        return None
    if (type(result) is pd.arrays.DatetimeArray and result.dtype == values.dtype
            and getattr(result, "freq", None) is freq
            and np.shares_memory(getattr(result, "asi8", None), values)
            and type(utc) is pd.arrays.DatetimeArray and utc.dtype == utc_dtype
            and getattr(utc, "freq", freq) is None
            and np.shares_memory(getattr(utc, "asi8", None), values)):
        return factory
    return None


_PREPARED_RANGE_ARRAY = _prepared_array_factory()


def _supports_month_end(factory):
    if factory is None:
        return False
    values = np.array(["2024-01-31", "2024-02-29", "2024-03-31"], dtype="datetime64[us]")
    try:
        metadata = pd.offsets.MonthEnd()
        reference = pd.array(values.copy(), copy=False)
        if type(reference) is not pd.arrays.DatetimeArray or reference.freq is not None:
            return False
        reference.freq = metadata
        result = factory(values, freq=metadata, dtype=values.dtype)
        return (type(result) is type(reference) is pd.arrays.DatetimeArray
                and result.dtype == reference.dtype == values.dtype
                and result.freq is metadata and reference.freq == metadata
                and result.freqstr == reference.freqstr
                and np.shares_memory(result.asi8, values)
                and np.array_equal(result.asi8, reference.asi8))
    except (TypeError, ValueError, AttributeError, AssertionError):
        return False


_MONTH_END_SUPPORTED = _supports_month_end(_PREPARED_RANGE_ARRAY)


def index_array(index):
    """Read DatetimeIndex storage without an overridden array property."""
    return index._data


def array_storage(array):
    """Read the pandas-owned datetime ndarray for checked fast paths."""
    return array._ndarray


def _date_array(values, zone):
    """Create the final date array through the public pandas container API."""
    try:
        if zone is not None:
            zone = _timezone(zone, "tzinfo")
        if zone is None:
            return pd.array(values, copy=False)
        unit = cast(_Unit, np.datetime_data(values.dtype)[0])
        return pd.array(values.view("int64"),
            dtype=pd.DatetimeTZDtype(unit=unit, tz=zone), copy=False)
    except Exception as error:
        raise _external_error(error)

def _wrap(cls, values, *, zone=None, name=None, freq=None):
    """Build only the final pandas container from verified ticks and metadata."""
    try:
        if type(freq) is not str and issubclass(type(freq), str):
            freq = str.__str__(cast(str, freq))
        if freq is None and cls is _PDDT_BASE and type(values) is np.ndarray:
            # Pandas can construct the naive array directly. An aware array
            # already represents UTC ticks; its view drops preparation caches.
            prepared = values if zone is None else _date_array(values, zone).view()
            return pd.DatetimeIndex.__new__(cls, prepared, name=name, copy=False)
        if _ARRAY_HAS_FREQ and zone is None and type(values) is pd.arrays.DatetimeArray:
            array = values
        else:
            array = _date_array(values, zone)
        if not _ARRAY_HAS_FREQ and freq is not None:
            # pandas3.1 validates on the Index and invokes its tz_localize.
            # Validate using the standard Index, then inherit that metadata so
            # validation cannot call Pddt's intentionally fixed-unit operation.
            prepared = pd.DatetimeIndex(array, freq=freq, copy=False)
            return pd.DatetimeIndex.__new__(cls, prepared, name=name, copy=False)
        return pd.DatetimeIndex.__new__(cls, array,
            name=name, freq=freq, copy=False)  # pyright: ignore[reportArgumentType] -- TY003; see tests/typing/pyright_exceptions.json.
    except Exception as error:
        raise _external_error(error)

def _finish(cls, values, *, zone=None, name=None, freq=None):
    """A new subclass date goes through one normal whole-column constructor."""
    if cls is _PDDT_BASE:
        return _wrap(cls, values, zone=zone, name=name, freq=freq)
    # An aware date array conveys known instants without a temporary Pddt.
    if zone is not None:
        values = _date_array(values, zone)
    try:
        result = cls(values, name=name, freq=freq, copy=False)
    except Exception as error:
        raise _external_error(error)
    if not _pddt_result_type(result, cls, _PDDT_BASE):
        raise _own_error(TypeError("subclass construction must return the corresponding Pddt subclass"))
    return result

def _convert_aware_index(index, array, target):
    """Reuse prepared UTC ticks for a standard timezone-only conversion."""
    target_type = type(target)
    if type(index) is not _PDDT_BASE or (target_type is not ZoneInfo and target_type is not timezone):
        return None
    if type(array) is not pd.arrays.DatetimeArray:
        return None
    source_type = type(array.tz)
    if (source_type is not ZoneInfo and source_type is not timezone) or index.freq is not None:
        return None
    name = index.name
    if name is not None and type(name) is not str:
        return None
    try:
        return pd.DatetimeIndex.__new__(_PDDT_BASE, array.tz_convert(target), name=name, copy=False)
    except Exception as error:
        raise _external_error(error)
