"""Prepare pandas date input roles."""

from __future__ import annotations

import numpy as np
from typing import Literal, cast, overload, TYPE_CHECKING
from .._core.localization import resolve_timezone as _timezone
from .._core.optional import loaded_polars
from .._core.polars_interop import null_bytes as _polars_null_bytes, plain_series as _plain_series
from .._core.types import is_text
from .._native import (
    _integer_arg,
    _pddt_check_native_dates,
    _pddt_check_policies,
    _pddt_component,
    _pddt_dates,
    _pddt_integers,
    _pddt_parts,
    _pddt_policies,
    _pddt_prepare,
    _pddt_strings,
)
from ..errors import _external_error, _own_error
from .buffer import date_ticks as _date_ticks, pack_ticks as _pack_ticks, pack_validity as _pack_validity, snapshot_ticks as _snapshot_ticks
from .compat import index_array as _index_array, pd, _Unit

if TYPE_CHECKING:
    from polars import Datetime as _PolarsDatetime


_UNITS = ("s", "ms", "us", "ns")

_NAIVE_DATETIME_UNITS = {np.dtype(f"datetime64[{unit}]"): unit for unit in _UNITS}

_NumericLayout = tuple[bytes, str, bytes | None]

_MIN_TICK = np.iinfo("int64").min
_KEEP = _pddt_component(None, False, 0, "Pddt", "field", True)
_ZERO = _pddt_component(0, False, 0, "Pddt", "offset")

@overload
def _unit(value: object, *, optional: Literal[False] = False) -> _Unit: ...

@overload
def _unit(value: object, *, optional: Literal[True]) -> _Unit | None: ...

def _unit(value, *, optional=False):
    if value is None and optional:
        return None
    if type(value) is not str:
        if not is_text(value):
            raise _own_error(TypeError("must be a string unit"), "unit", value)
        value = str.__str__(value)
    valid = value in _UNITS
    if not valid:
        raise _own_error(ValueError("must be 's', 'ms', 'us' or 'ns'"), "unit", value)
    return value

def _outer(data, parameter="data"):
    """Recognize actual one-dimensional column types and retain their owners."""
    kind = type(data)
    if kind is list or kind is tuple:
        return data, None, None, None, None
    if issubclass(kind, (str, bytes, bytearray)) or data is None:
        raise _own_error(TypeError("must be a one-dimensional collection; use [value] for one date"), parameter, data)
    if issubclass(kind, (pd.DataFrame, pd.MultiIndex)):
        raise _own_error(TypeError("must contain one-dimensional date values, not table or tuple records"), parameter, data)
    source_name = None
    source_zone = None
    hint = None
    values = data
    if issubclass(kind, (pd.Series, pd.Index)):
        try:
            source_name = data.name
            values = _index_array(data) if issubclass(kind, pd.DatetimeIndex) else data.array
        except Exception as error:
            raise _external_error(error)
    pl = loaded_polars()
    if pl is not None and issubclass(type(values), pl.Series):
        try:
            source_name = values.name
            dtype = values.dtype
            kind = dtype.base_type()
        except Exception as error:
            raise _external_error(error)
        if kind in (pl.Time, pl.List, pl.Array, pl.Struct):
            raise _own_error(TypeError("this Polars dtype is not date data"), parameter, data)
        if kind in (pl.Date, pl.Datetime):
            try:
                values = _plain_series(values)
                source_name = values.name
                zone = cast("_PolarsDatetime", values.dtype).time_zone if kind == pl.Datetime else None
                # NumPy carries the physical bits; validity stays separate
                # until native processing checks the actual target role.
                ticks, validity = values.to_numpy(), _polars_null_bytes(values)
            except Exception as error:
                raise _external_error(error)
            source_zone = _timezone(zone) if zone is not None else None
            return ticks, source_zone, source_name, None, validity
        if dtype.is_numeric():
            hint = "ns"
    elif pl is not None and issubclass(type(values), (pl.DataFrame, pl.LazyFrame)):
        raise _own_error(TypeError("must be a one-dimensional collection, not a Polars table"), parameter, data)
    if issubclass(type(values), pd.arrays.DatetimeArray):
        try:
            zone = values.tz
            values = values.asi8.view(f"datetime64[{values.unit}]")
        except Exception as error:
            raise _external_error(error)
        source_zone = _timezone(zone) if zone is not None else None
    elif issubclass(type(values), (np.ndarray, pd.api.extensions.ExtensionArray)):
        if issubclass(type(values), np.ndarray):
            values = np.asarray(values)
        try:
            ndim = values.ndim
            kind = getattr(values.dtype, "kind", None)
        except Exception as error:
            raise _external_error(error)
        if ndim != 1:
            raise _own_error(ValueError("must be one-dimensional"), parameter, data)
        if kind in ("i", "u", "f"):
            hint = "ns"
    return values, source_zone, source_name, hint, None

def _policies(ambiguous, nonexistent):
    kind = type(ambiguous)
    if kind is str or kind is bool:
        return _pddt_policies(ambiguous, nonexistent)
    pl = loaded_polars()
    if issubclass(kind, (pd.DataFrame, pd.MultiIndex)):
        raise _own_error(TypeError("must be a boolean scalar, policy string or one-dimensional boolean collection"), "ambiguous", ambiguous)
    if issubclass(kind, (np.ndarray, pd.api.extensions.ExtensionArray)) and ambiguous.ndim != 1:
        raise _own_error(ValueError("must be a one-dimensional boolean collection"), "ambiguous", ambiguous)
    if pl is not None and issubclass(kind, (pl.DataFrame, pl.LazyFrame)):
        raise _own_error(TypeError("must be one-dimensional, not a Polars table"), "ambiguous", ambiguous)
    return _pddt_policies(ambiguous, nonexistent)

def _prepare(data, unit, target, copy, default, yearfirst, dayfirst,
             isoformat, strict, cfg, policy, entry):
    kind = type(data)
    if kind is list or kind is tuple:
        packed, selected, zone = _pddt_prepare(data, policy, unit, None, default,
            yearfirst, dayfirst, isoformat, strict, cfg, target, entry)
        return _date_ticks(packed, selected), zone, None
    if kind is np.ndarray and data.dtype.kind == "M" and data.ndim == 1:
        # An exact one-dimensional datetime ndarray already has the shape
        # and owner that _outer would return from np.asarray.
        values, source_zone, name, hint, validity = data, None, None, None, None
    else:
        values, source_zone, name, hint, validity = _outer(data)
    if issubclass(type(values), (np.ndarray, pd.api.extensions.ExtensionArray)):
        kind = getattr(values.dtype, "kind", None)
        if kind not in ("i", "u", "f", "M", "O", "U"):
            raise _own_error(TypeError("this column dtype is not supported date data"), "data", data)
        if kind == "f" and values.dtype.type not in (float, np.float16, np.float32, np.float64):
            raise _own_error(TypeError("date ticks support float16, float32 and float64, not extended floats"), "data", data)
    if issubclass(type(values), np.ndarray) and values.dtype.kind == "M":
        if values.ndim != 1:
            raise _own_error(ValueError("data must be one-dimensional"), "data", data)
        source, multiplier = np.datetime_data(values.dtype)
        if not values.dtype.isnative:
            values = values.astype(values.dtype.newbyteorder("="))
        selected = unit or source
        # Correct native-unit views with known instants or no timezone need no
        # row conversion. copy=False permits sharing a safe source owner.
        if source in _UNITS and multiplier == 1 and selected == source:
            if source_zone is not None or target is None:
                _pddt_check_policies(policy, len(values))
                if validity is not None:
                    _pddt_check_native_dates(values.view("int64"), validity, entry)
                return values.copy() if copy else values, target if target is not None else source_zone, name
        packed, selected, zone = _pddt_dates(_snapshot_ticks(values), policy, source, multiplier,
            unit, source_zone, target, entry, validity)
    else:
        native = None
        values_type = type(values)
        if values_type is not list and values_type is not tuple:
            pl = loaded_polars()
            if pl is not None and values_type is pl.Series and values.dtype == pl.String:
                native = _pddt_strings(values, policy, unit, default,
                    yearfirst, dayfirst, isoformat, strict, cfg, target, entry)
        if native is None:
            packed, selected, zone = _pddt_prepare(values, policy, unit, hint, default,
                yearfirst, dayfirst, isoformat, strict, cfg, target, entry)
        else:
            packed, selected, zone = native
    return _date_ticks(packed, selected), zone, name

def _size(value, entry):
    value = _integer_arg(value, entry, "size")
    if value < 0:
        raise _own_error(ValueError("must be nonnegative"), "size", value)
    return value

def _numeric_source(value, parameter="data", integer=False) -> tuple[object, bool, object, _NumericLayout | None]:
    pl = loaded_polars()
    known = issubclass(type(value), (list, tuple, dict, set, frozenset, np.ndarray,
                               pd.Series, pd.Index, pd.api.extensions.ExtensionArray))
    if pl is not None:
        known = known or issubclass(type(value), (pl.Series, pl.DataFrame, pl.LazyFrame))
    if not known:
        return value, False, None, None
    return _numeric_values(_outer(value, parameter), value, parameter, integer)

def _numeric_values(prepared, value, parameter="data", integer=False) -> tuple[object, bool, object, _NumericLayout | None]:
    """Consume an existing outer snapshot without rerunning source adaptation."""
    pl = loaded_polars()
    values, _, name, _, validity = prepared
    kind = getattr(getattr(values, "dtype", None), "kind", None)
    if validity is not None and kind == "M":
        raise _own_error(TypeError("native date columns do not supply numeric fields or epoch seconds"), parameter, value)
    mask = None
    if kind in ("b", "c", "m", "S", "V"):
        raise _own_error(TypeError("this dtype is not numeric date input"), parameter, value)
    try:
        if pl is not None and issubclass(type(values), pl.Series) and values.dtype.is_numeric():
            mask = _pack_validity(values.is_null().to_numpy())
            values = values.fill_null(0).to_numpy()
            kind = values.dtype.kind
        elif issubclass(type(values), pd.api.extensions.ExtensionArray) and kind in ("i", "u", "f"):
            mask = _pack_validity(values.isna())
            dtype = {"i":"int64", "u":"uint64", "f":"float64"}[kind]
            values = values.to_numpy(dtype=dtype, na_value=0)
        if issubclass(type(values), np.ndarray) and kind in ("i", "u", "f"):
            if integer and kind == "f" and values.dtype.type not in (float, np.float16, np.float32, np.float64):
                raise _own_error(TypeError("integer fields do not accept extended floating types, including their NaN values"), parameter, value)
            dtype = {"i":"int64", "u":"uint64", "f":"float64"}[kind]
            values = np.asarray(values, dtype=dtype)
            return values, True, name, (_pack_ticks(values), kind, mask)
    except Exception as error:
        raise _external_error(error)
    return values, True, name, None

def _integer_component(value, entry, parameter):
    if type(value) is int:
        return _pddt_integers(value, False, entry, parameter), None
    source, column, name, native = _numeric_source(value, parameter, True)
    if native is None:
        return _pddt_integers(source, column, entry, parameter), name
    data, kind, mask = native
    return _pddt_integers(None, True, entry, parameter, data, kind, mask), name

def _combine_part(value, clock):
    pl = loaded_polars()
    entry = "Pddt.combine"
    if pl is not None and issubclass(type(value), pl.Series) and value.dtype.base_type() == pl.Time:
        if not clock:
            raise _own_error(TypeError("a Polars Time column supplies time, not date fields"), "date", value)
        ticks = value.cast(pl.Int64).fill_null(_MIN_TICK).to_numpy()
        return _pddt_parts(None, _timezone, True, True, entry,
            _pack_ticks(ticks), "ns", 1, None, True), value.name
    known = issubclass(type(value), (list, tuple, dict, set, frozenset, np.ndarray,
                              pd.Series, pd.Index, pd.api.extensions.ExtensionArray))
    if pl is not None:
        known = known or issubclass(type(value), (pl.Series, pl.DataFrame, pl.LazyFrame))
    if not known:
        return _pddt_parts(value, _timezone, clock, False, entry), None
    values, zone, name, _, validity = _outer(value, "time" if clock else "date")
    if issubclass(type(values), np.ndarray) and values.dtype.kind == "M":
        source, multiplier = np.datetime_data(values.dtype)
        if not values.dtype.isnative:
            values = values.astype(values.dtype.newbyteorder("="))
        return _pddt_parts(None, _timezone, clock, True, entry,
            _pack_ticks(values), source, multiplier, zone, False, validity), name
    kind = getattr(getattr(values, "dtype", None), "kind", None)
    if kind in ("b", "c", "m", "S", "V"):
        raise _own_error(TypeError("this dtype does not supply date or clock fields"), "time" if clock else "date", value)
    return _pddt_parts(values, _timezone, clock, True, entry), name

def _component(value, length, entry, parameter, optional=False, names=0, low=None, high=None):
    if value is None and optional:
        return _KEEP
    if type(value) is int:
        if value == 0 and (low is None or low <= 0) and (high is None or high >= 0):
            return _ZERO
        return _pddt_component(value, False, length, entry, parameter, optional, names, low, high)
    data, column, _, native = _numeric_source(value, parameter, True)
    dtype = getattr(data, "dtype", None)
    if column and getattr(dtype, "kind", None) in ("M", "m", "b", "c", "f", "S", "V"):
        raise _own_error(TypeError("requires integer fields or explicitly supported stored names, not this dtype"), parameter, value)
    if native is not None:
        buffer, kind, mask = native
        return _pddt_component(data, column, length, entry, parameter, optional,
            names, low, high, buffer, kind, mask)
    return _pddt_component(data, column, length, entry, parameter, optional, names, low, high)
