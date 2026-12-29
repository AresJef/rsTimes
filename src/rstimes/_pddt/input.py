"""Prepare pandas date input roles."""

from __future__ import annotations

from datetime import timedelta

import numpy as np
from typing import Literal, cast, overload, TYPE_CHECKING
from .._core.localization import resolve_timezone as _timezone
from .._core.optional import loaded_polars
from .._core.polars_interop import null_bytes as _polars_null_bytes, plain_series as _plain_series
from .._core.types import is_known_collection, known_length, validate_ambiguous_mask, validate_unit
from .._native import (
    _NONEXISTENT_STRATEGIES,
    _pddt_calendar_inputs,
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
from .buffer import _utc_values, date_ticks as _date_ticks, pack_validity as _pack_validity, snapshot_ticks as _snapshot_ticks
from .compat import _finish_ticks, index_array as _index_array, pd, _Unit

if TYPE_CHECKING:
    from polars import Datetime as _PolarsDatetime
    from .._native import _InputBytes

    _NumericLayout = tuple[_InputBytes, str, bytes | None]


_UNITS: tuple[_Unit, ...] = ("s", "ms", "us", "ns")

_NAIVE_DATETIME_UNITS = {np.dtype(f"datetime64[{unit}]"): unit for unit in _UNITS}

_MIN_TICK = np.iinfo("int64").min

@overload
def _unit(value: object, *, optional: Literal[False] = False) -> _Unit: ...

@overload
def _unit(value: object, *, optional: Literal[True]) -> _Unit | None: ...

def _unit(value, *, optional=False):
    if value is None and optional:
        return None
    return validate_unit(value, _UNITS, "must be a string unit", "must be 's', 'ms', 'us' or 'ns'")

def _outer(data, parameter="data"):
    """Recognize actual one-dimensional column types and retain their owners."""
    kind = type(data)
    if kind is list or kind is tuple:
        return data, None, None, None, None
    if issubclass(kind, (str, bytes, bytearray, memoryview)) or data is None:
        raise _own_error(TypeError("must be a one-dimensional collection; use [value] for one date"), parameter, data)
    if issubclass(kind, (pd.DataFrame, pd.MultiIndex)):
        raise _own_error(TypeError("must contain one-dimensional date values, not table or tuple records"), parameter, data)
    source_name = None
    source_zone = None
    storage_kind = None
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
            if dtype.is_integer():
                storage_kind = "i"
            elif dtype.is_float():
                storage_kind = "f"
        except Exception as error:
            raise _external_error(error)
        if kind in (pl.Time, pl.List, pl.Array, pl.Struct, pl.Decimal):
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
            return ticks, source_zone, source_name, "M", validity
    elif pl is not None and issubclass(type(values), (pl.DataFrame, pl.LazyFrame)):
        raise _own_error(TypeError("must be a one-dimensional collection, not a Polars table"), parameter, data)
    if issubclass(type(values), pd.arrays.DatetimeArray):
        try:
            zone = values.tz
            values = values.asi8.view(f"datetime64[{values.unit}]")
        except Exception as error:
            raise _external_error(error)
        source_zone = _timezone(zone) if zone is not None else None
        storage_kind = "M"
    elif issubclass(type(values), (np.ndarray, pd.api.extensions.ExtensionArray)):
        if issubclass(type(values), np.ndarray):
            values = np.asarray(values)
        try:
            ndim = values.ndim
            dtype = values.dtype
            kind = getattr(dtype, "kind", None)
            physical = dtype.type if kind == "f" else None
        except Exception as error:
            raise _external_error(error)
        if ndim != 1:
            raise _own_error(ValueError("must be one-dimensional"), parameter, data)
        if kind == "f" and not any(physical is allowed for allowed in (float, np.float16, np.float32, np.float64)):
            raise _own_error(TypeError("date inputs support float16, float32 and float64, not extended floats"), parameter, data)
        storage_kind = kind
    return values, source_zone, source_name, storage_kind, None

# The frozen scalar policy has no mask or per-call localization state.
_DEFAULT_POLICY = _pddt_policies("raise", "raise")


def _timezone_snapshot(array):
    # Freeze subclass storage before reading unit, which can refresh the array.
    # Exact pandas arrays keep their existing view and native snapshot paths.
    if type(array) is pd.arrays.DatetimeArray:
        return None
    return array.asi8.tobytes()


def _timezone_values(array, snapshot):
    if snapshot is None:
        return _utc_values(array)
    return _date_ticks(snapshot, array.unit)


def _check_policies(policy, length):
    if policy is not _DEFAULT_POLICY:
        _pddt_check_policies(policy, length)


def _policies(ambiguous, nonexistent):
    kind = type(ambiguous)
    if kind is str:
        if ambiguous == "raise" and type(nonexistent) is str and nonexistent == "raise":
            return _DEFAULT_POLICY
        return _pddt_policies(ambiguous, nonexistent)
    if kind is bool:
        return _pddt_policies(ambiguous, nonexistent)
    if not issubclass(kind, (str, np.bool_)):
        # Decode invalid static policies before touching user mask metadata.
        if not issubclass(type(nonexistent), timedelta):
            nonexistent = _option(nonexistent, "nonexistent", _NONEXISTENT_STRATEGIES)
        validate_ambiguous_mask(ambiguous)
    return _pddt_policies(ambiguous, nonexistent)


def _option(value, parameter, choices):
    """Compare stored text without copying a potentially large str subclass."""
    if not issubclass(type(value), str):
        raise _own_error(TypeError("must be a string"), parameter, value)
    if type(value) is str and value in choices:
        return value
    for choice in choices:
        if str.__eq__(value, choice):
            return choice
    labels = choices if parameter == "unit" else tuple(map(repr, choices))
    message = f"{parameter} must be {', '.join(labels[:-1])} or {labels[-1]}"
    raise _own_error(ValueError(message), parameter, value)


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
        values, source_zone, name, kind, validity = data, None, None, "M", None
    else:
        values, source_zone, name, kind, validity = _outer(data)
    if issubclass(type(values), (np.ndarray, pd.api.extensions.ExtensionArray)):
        if kind not in ("i", "u", "f", "M", "O", "U"):
            raise _own_error(TypeError("this column dtype is not supported date data"), "data", data)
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
                _check_policies(policy, len(values))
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
            hint = "ns" if kind in ("i", "u", "f") else None
            packed, selected, zone = _pddt_prepare(values, policy, unit, hint, default,
                yearfirst, dayfirst, isoformat, strict, cfg, target, entry, kind == "f")
        else:
            packed, selected, zone = native
    return _date_ticks(packed, selected), zone, name

def _numeric_source(value, parameter="data") -> tuple[object, bool, object, _NumericLayout | None, bool]:
    if type(value) is list or type(value) is tuple:
        return value, True, None, None, False
    if (type(value) is np.ndarray and value.ndim == 1 and value.dtype.type in (np.int64, np.uint64, np.float64)
            and value.dtype.isnative):
        return value, True, None, (_snapshot_ticks(value), value.dtype.kind, None), False
    known = is_known_collection(value)
    if not known:
        return value, False, None, None, False
    return _numeric_values(_outer(value, parameter), value, parameter)

def _numeric_values(prepared, value, parameter="data") -> tuple[object, bool, object, _NumericLayout | None, bool]:
    """Consume an existing outer snapshot without rerunning source adaptation."""
    pl = loaded_polars()
    values, _, name, kind, validity = prepared
    # Sparse fill values can be Python ints even for a floating source.
    # Preserve its dtype on the object bridge without materializing a mask.
    if kind == "f" and issubclass(type(values), pd.arrays.SparseArray):
        return values, True, name, None, True
    if validity is not None and kind == "M":
        raise _own_error(TypeError("native date columns do not supply numeric fields or epoch seconds"), parameter, value)
    mask = None
    if kind in ("b", "c", "m", "S", "V"):
        raise _own_error(TypeError("this dtype is not numeric date input"), parameter, value)
    try:
        if pl is not None and issubclass(type(values), pl.Series) and kind in ("i", "f"):
            mask = _pack_validity(values.is_null().to_numpy())
            values = values.fill_null(0).to_numpy()
            kind = values.dtype.kind
        elif issubclass(type(values), pd.api.extensions.ExtensionArray) and kind in ("i", "u", "f"):
            mask = _pack_validity(values.isna())
            dtype = {"i":"int64", "u":"uint64", "f":"float64"}[kind]
            values = values.to_numpy(dtype=dtype, na_value=0)
        if issubclass(type(values), np.ndarray) and kind in ("i", "u", "f"):
            dtype = {"i":"int64", "u":"uint64", "f":"float64"}[kind]
            values = np.asarray(values, dtype=dtype)
            return values, True, name, (_snapshot_ticks(values), kind, mask), False
    except Exception as error:
        raise _external_error(error)
    return values, True, name, None, False

def _calendar_field(value, entry, parameter):
    if type(value) is np.ndarray and value.ndim == 1 and value.dtype == np.int64:
        return value, None
    return _integer_component(value, entry, parameter)


def _calendar_factory(cls, components, kind, size, tz, unit, name, ambiguous, nonexistent, entry):
    selected = _unit(unit, optional=True)
    policy = _policies(ambiguous, nonexistent)
    count = None if size is None else known_length(size, entry)
    target = None if tz is None else _timezone(tz, "tz")
    packed, selected, zone, source_name = _pddt_calendar_inputs(
        components, _calendar_field, policy, kind, count, selected, target, entry
    )
    return _finish_ticks(cls, _date_ticks(packed, selected), zone=zone,
                         name=source_name if name is None else name)


def _integer_component(value, entry, parameter):
    if type(value) is int:
        return _pddt_integers(value, False, entry, parameter), None
    source, column, name, native, floating = _numeric_source(value, parameter)
    if native is None:
        return _pddt_integers(source, column, entry, parameter, kind="f" if floating else None), name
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
            _snapshot_ticks(ticks), "ns", 1, None, True), value.name
    known = is_known_collection(value)
    if not known:
        return _pddt_parts(value, _timezone, clock, False, entry), None
    values, zone, name, kind, validity = _outer(value, "time" if clock else "date")
    if issubclass(type(values), np.ndarray) and values.dtype.kind == "M":
        source, multiplier = np.datetime_data(values.dtype)
        if not values.dtype.isnative:
            values = values.astype(values.dtype.newbyteorder("="))
        return _pddt_parts(None, _timezone, clock, True, entry,
            _snapshot_ticks(values), source, multiplier, zone, False, validity), name
    if kind in ("b", "c", "m", "S", "V"):
        raise _own_error(TypeError("this dtype does not supply date or clock fields"), "time" if clock else "date", value)
    return _pddt_parts(values, _timezone, clock, True, entry), name

def _component(value, length, entry, kind, field, parameter):
    if value is None or type(value) is int:
        return _pddt_component(value, False, length, entry, kind, field)
    data, column, _, native, floating = _numeric_source(value, parameter)
    if column:
        dtype = getattr(data, "dtype", None)
        if floating or getattr(dtype, "kind", None) in ("M", "m", "b", "c", "f", "S", "V"):
            raise _own_error(TypeError("requires integer fields or explicitly supported stored names, not this dtype"), parameter, value)
    if native is not None:
        buffer, dtype, mask = native
        return _pddt_component(data, column, length, entry, kind, field, buffer, dtype, mask)
    return _pddt_component(data, column, length, entry, kind, field)
