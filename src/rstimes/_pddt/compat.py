"""Pandas storage and version-specific construction capabilities."""

from __future__ import annotations

import numpy as np
from datetime import timedelta, timezone
from functools import cache
import sys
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
        raise _own_error(RuntimeError("pandas adapter used before pandas was loaded"))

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
        zone = timezone(timedelta(hours=5, minutes=30))
        aware = factory(values, freq=freq, dtype=pd.DatetimeTZDtype(unit="us", tz=zone))
        index = getattr(pd.DatetimeIndex, "_simple_new")(aware, name="probe")
    except (TypeError, ValueError, AttributeError, AssertionError):
        return None
    if (type(result) is pd.arrays.DatetimeArray and result.dtype == values.dtype
            and getattr(result, "freq", None) is freq
            and np.shares_memory(getattr(result, "asi8", None), values)
            and type(utc) is pd.arrays.DatetimeArray and utc.dtype == utc_dtype
            and getattr(utc, "freq", freq) is None
            and np.shares_memory(getattr(utc, "asi8", None), values)
            and type(aware) is pd.arrays.DatetimeArray and index._data is aware
            and index.name == "probe" and index.tz is zone and index.freq is freq
            and index.unit == "us" and np.shares_memory(index.asi8, values)
            and np.array_equal(index.asi8, values.view("int64"))):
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


def _finish_derived[T: pd.DatetimeIndex](source: T, values, *, zone) -> T:
    """Validate derived frequency before reading a possibly refreshed name."""
    cls = type(source)
    if cls is _PDDT_BASE and (zone is None or type(zone) in (timezone, ZoneInfo)):
        freq = source.freq
        if freq is None:
            return _finish_ticks(cls, values, zone=zone, name=source.name)
        array = _date_array(values, zone)
    else:
        array = _date_array(values, zone)
        freq = source.freq

    from .range import attach_frequency

    validated = attach_frequency(array, freq, generated=False)
    return _finish(cls, array, name=source.name, freq=validated)


_OMITTED = object()


def _finish_ticks[T: pd.DatetimeIndex](cls: type[T], values, *, zone=None, name=None, freq=_OMITTED,
                  frequency: Literal["explicit", "generated", "derived"] = "explicit") -> T:
    """Finish prepared date ticks. Only callers proving a sequence may use generated."""
    omitted = freq is _OMITTED
    if omitted:
        freq = None
    if frequency == "explicit" and not omitted:
        # Even an existing array may carry metadata that explicit None must clear.
        return _finish(cls, values, zone=zone, name=name, freq=freq)
    if (cls is _PDDT_BASE and type(values) is np.ndarray and _ARRAY_HAS_FREQ
            and values.dtype.metadata is None
            and _PREPARED_RANGE_ARRAY is not None and (name is None or type(name) is str)
            and (zone is None or type(zone) in (timezone, ZoneInfo))
            and (freq is None or frequency == "generated")):
        try:
            dtype = values.dtype
            if zone is not None:
                unit = cast(_Unit, np.datetime_data(dtype)[0])
                dtype = pd.DatetimeTZDtype(unit=unit, tz=zone)
            array = _PREPARED_RANGE_ARRAY(values, dtype=dtype, freq=freq)
            return getattr(cls, "_simple_new")(array, name=name)
        except Exception as error:
            raise _external_error(error)
    if omitted and cls is _PDDT_BASE and type(values) is pd.arrays.DatetimeArray and zone is None:
        try:
            return cast(T, pd.DatetimeIndex.__new__(cls, values, name=name, copy=False))
        except Exception as error:
            raise _external_error(error)
    if frequency != "explicit":
        from .range import attach_frequency

        array = _date_array(values, zone)
        validated = attach_frequency(array, freq, generated=frequency == "generated")
        return _finish(cls, array, name=name, freq=validated)
    return _finish(cls, values, zone=zone, name=name)


def _supports_integer_buffers():
    """Check both nullable storage and DataFrame assembly without a Pddt import."""
    columns = {}
    buffers = {}
    try:
        # String labels would make pandas infer the optional string backend at import.
        for key, dtype in enumerate(("int64", "uint32", "int16", "int8")):
            data = np.frombuffer(bytearray(2 * np.dtype(dtype).itemsize), dtype=dtype)
            mask = np.frombuffer(bytearray([0, 1]), dtype=np.bool_)
            buffers[key] = data, mask
            columns[key] = pd.arrays.IntegerArray(data, mask, copy=False)
        frame = pd.DataFrame(columns, copy=False)
        for key, (data, mask) in buffers.items():
            for array in (columns[key], frame[key].array):
                if not (np.shares_memory(array._data, data) and np.shares_memory(array._mask, mask)
                        and array._data.flags.writeable and array._mask.flags.writeable):
                    return False
    except (TypeError, ValueError, AttributeError, AssertionError):
        return False
    return True


_INTEGER_BUFFERS = _supports_integer_buffers()


def _integer_array(data, mask, physical_dtype: str):
    """Adopt a private native column pair. Immutable inputs always get writable copies."""
    values = np.frombuffer(data, dtype=physical_dtype)
    missing = np.frombuffer(mask, dtype=np.bool_)
    if not _INTEGER_BUFFERS or type(data) is not bytearray or type(mask) is not bytearray:
        values = values.copy()
        missing = missing.copy()
    return pd.arrays.IntegerArray(values, missing, copy=False)


def _integer_frame(columns, index):
    """Consume (name, data, mask, physical dtype) records with independent owners."""
    arrays = {name: _integer_array(data, mask, dtype) for name, data, mask, dtype in columns}
    return pd.DataFrame(arrays, index=index, copy=False)


@cache
def _string_dtype(storage: Literal["python", "pyarrow"]):
    return pd.StringDtype(storage=storage, na_value=np.nan)


def _strftime_dtype(surrogate):
    """Never associate a second global option read with an earlier option key."""
    if surrogate:
        return object
    infer = pd.get_option("future.infer_string")
    storage = pd.get_option("mode.string_storage")
    if infer is False:
        return object
    if infer is True:
        if storage == "auto":
            # Use the backend capability already resolved by this pandas installation.
            available = getattr(sys.modules.get("pandas.core.arrays.string_"), "HAS_PYARROW", None)
            if type(available) is bool:
                storage = "pyarrow" if available else "python"
        if storage in ("python", "pyarrow"):
            return _string_dtype(storage)
        if storage == "pyarrow_numpy":
            # pandas 2 emits a FutureWarning on every construction.
            return getattr(pd, "StringDtype")(storage=storage, na_value=np.nan)
    return pd.DatetimeIndex([]).strftime("%Y").dtype
