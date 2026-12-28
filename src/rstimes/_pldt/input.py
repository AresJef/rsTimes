"""Prepare Pldt factory and construction inputs."""

from __future__ import annotations

import datetime as _dt
import numpy as np
from collections import abc as _abc
from datetime import date, timedelta, timezone
from polars.plugins import register_plugin_function
from sys import modules as _SYS_MODULES
from typing import TYPE_CHECKING, cast
from zoneinfo import ZoneInfo
from . import (
    _Ambiguous, _Boolean, _ExprAmbiguous, _Nonexistent, _PLUGIN_PATH,
    _SeriesT, _WIRE_VERSION, _bindings, _construct_series, _unit as validate_unit, pl,
)
from .._core.formatting import prepare_format as _prepare_format
from .._core.localization import fixed_offset_to_iana, local_timezone as _local_zone, resolve_timezone as _resolve_zone
from .._core.polars_interop import plain_series as _plain_series
from .._core.types import I64_MIN, is_text, known_length as _size
from .._native import (
    _bool_option,
    _integer_arg,
    _numpy_date_codes,
    _pldt_calendar,
    _pldt_combine,
    _pldt_date_buffer,
    _pldt_date_column,
    _pldt_date_objects,
    _pldt_format_objects,
    _pldt_frequency,
    _pldt_integer_column,
    _pldt_integer_objects,
    _pldt_iso_column,
    _pldt_iso_objects,
    _pldt_input_eager,
    _pldt_native,
    _pldt_now,
    _pldt_number_column,
    _pldt_number_objects,
    _pldt_objects,
    _pldt_parts_buffer,
    _pldt_parts_column,
    _pldt_parts_objects,
    _pldt_parts_time,
    _pldt_prepare_format,
    _pldt_prepare_text,
    _pldt_range,
    _pldt_range_endpoints,
    _pldt_range_external,
    _pldt_text,
    _pldt_text_source,
)
from ..errors import _external_error, _location_error, _own_error, _raise_argument_context
from ..parser import Configs
from . import pandas_interop
from .pandas_interop import pandas_types as _pandas_types
from .state import _arrow_input as _arrow_input
from .tz import (
    _check_policy,
    _timedelta_us,
    _timezone_policy,
    prepare_source_timezone as _prepare_source_zone,
    prepare_timezone as _prepare_zone,
)


if TYPE_CHECKING:
    from .._native import _PldtInteger, _PldtZoneContext


_NUMPY_FLOAT_TYPES = (np.float16, np.float32, np.float64)

_NUMPY_DATE_CODES = _numpy_date_codes()

def _name(value):
    """Prepare stored name text before fallback, comparison or native output."""
    if value is None or type(value) is str:
        return value
    if not issubclass(type(value), str):
        raise _own_error(TypeError("must be a string or None"), "name", value)
    return str.__str__(value)

def _encoded_name(name: str) -> str:
    try:
        name.encode("utf-8")
    except UnicodeEncodeError as error:
        raise _own_error(ValueError("contains an unpaired surrogate"), "name", name) from error
    return name


def _rename(result: pl.Series, name: str) -> pl.Series:
    return result.rename(_encoded_name(name))


def _factory_result(cls: type[_SeriesT], result: pl.Series, name: str) -> _SeriesT:
    """Restore the selected name before a subclass sees its constructor input."""
    if result.name != name:
        result = _rename(result, name)
    return cast(_SeriesT, result) if cls is _bindings.public else _construct_series(cls, result)

def _base_array(value, *, own=False, parameter="data"):
    """Normalize only layout/byte order; keep date unit and numeric roles."""
    value = np.asarray(value)
    if value.ndim != 1:
        raise _own_error(ValueError("must be one-dimensional; zero/two-dimensional arrays are not flattened"), "data", value)
    original = value
    if not value.dtype.isnative:
        _validated_numeric_kind(value, parameter)
        value = value.astype(value.dtype.newbyteorder("="))
    value = np.ascontiguousarray(value)
    return value.copy() if own and value is original else value

def _pandas_timestamp_column(value, dtype=None) -> pl.Series | None:
    """Borrow a real Arrow timestamp through its public, validity-aware export."""
    pandas = _pandas_types()
    if not issubclass(type(value), pandas.arrow_array):
        return None
    try:
        if dtype is None:
            dtype = value.dtype
        timestamp = (issubclass(type(dtype), pandas.arrow_dtype) and dtype.kind == "M"
                     and dtype.type in pandas.timestamp_scalars)
    except Exception as error:
        raise _external_error(error)
    if timestamp:
        # Arrow date32/date64 are also kind M; their scalar role is date,
        # not datetime. Do not route unrelated extension dtypes here.
        try:
            arrow_type = dtype.pyarrow_dtype
            exported = value.__arrow_array__()
        except Exception as error:
            raise _external_error(error)
        if exported.type != arrow_type:
            raise _own_error(TypeError("a pandas timestamp export must preserve its declared dtype"), "data", value)
        if arrow_type.unit == "s":
            # Polars has no Datetime(s); its Arrow import can wrap s -> ms.
            # Let Arrow check each conversion, before Polars receives it.
            try:
                exported = exported.cast("timestamp[ms]", safe=True)
            except ValueError as error:
                raise _own_error(OverflowError("timestamp seconds exceed Datetime(ms) capacity; Polars has no Datetime(s)"), "data", value) from error
            result = pl.from_arrow(exported, rechunk=False)
            if arrow_type.tz is not None:
                result = result.cast(pl.Datetime("ms", arrow_type.tz))
        else:
            result = pl.from_arrow(exported, rechunk=False)
        if not isinstance(result, pl.Series) or result.dtype.base_type() is not pl.Datetime:
            raise _own_error(TypeError("a pandas timestamp export must return a timestamp column"), "data", value)
        return result
    return None

def _column_name(value):
    try:
        return getattr(value, "name", None)
    except Exception as error:
        raise _external_error(error)


def _column_array(value, source_type, pandas):
    if issubclass(source_type, pandas.indexed):
        try:
            value = value.array
        except Exception as error:
            raise _external_error(error)
        return value, type(value)
    return value, source_type


def _datetime_zone(value):
    try:
        return value.tz
    except Exception as error:
        raise _external_error(error)


def _pandas_ticks(value):
    try:
        return value.asi8, value.unit
    except Exception as error:
        raise _external_error(error)


def _pandas_datetime_timezone(
    value, dtype,
) -> tuple[timezone | ZoneInfo | None, _PldtZoneContext | None, int | None] | None:
    # pandas boxes other tzinfo implementations through its own iterator.
    # Let that iterator own the array's tz and asi8 reads on this path.
    try:
        declared = getattr(dtype, "tz", None)
    except Exception as error:
        raise _external_error(error)
    source = _resolve_zone(declared)
    if source is not None and not isinstance(source, (timezone, ZoneInfo)):
        return None
    actual = _datetime_zone(value)
    if actual is not declared:
        source = _resolve_zone(actual)
    if isinstance(source, timezone):
        return source, None, _timedelta_us(source.utcoffset(None))
    if isinstance(source, ZoneInfo):
        return source, _prepare_source_zone(source), None
    if source is None:
        return None, None, None
    return None


def _zone_key(zone):
    if zone is None:
        return None
    if isinstance(zone, ZoneInfo):
        return _prepare_zone(zone, "data").key
    if isinstance(zone, timezone):
        offset_us = _timedelta_us(zone.utcoffset(None))
        key = fixed_offset_to_iana(offset_us)
        if key is not None:
            return key
    raise _own_error(ValueError("this source timezone cannot be represented by Polars; select a supported target tz"), "data", zone)

def _construct(data, *, unit, name, copy: _Boolean, default, yearfirst: _Boolean | None, dayfirst: _Boolean | None, isoformat: _Boolean, strict: _Boolean, cfg, tz, policy):
    """Read source roles once, then produce one native result carrier."""
    original = data
    source_type = type(data)
    if issubclass(source_type, (bytes, bytearray, memoryview)):
        raise _own_error(TypeError("byte buffers are not date inputs"), "data", data)
    # Built-in sequences can also be registered as virtual Mapping subclasses.
    if (source_type is list or source_type is tuple) and not issubclass(source_type, _abc.Mapping):
        # A sequence can carry pandas missing markers before the first column
        # conversion. After publication, its native reader has the real markers.
        cached = pandas_interop._pandas
        if _SYS_MODULES.get("pandas") is not (None if cached is None else cached.module):
            _pandas_types()
        return _pldt_objects(
            data, pl.Series, unit, None, "" if name is None else name,
            default, yearfirst, dayfirst, isoformat, strict, cfg, tz, policy,
        )
    pandas = _pandas_types()
    if issubclass(source_type, pandas.rejected_constructor) or data is None:
        raise _own_error(TypeError("data must be a one-dimensional date collection; use [value] for one date"), "data", data)
    source_name = None
    base_unit = None
    floating = False
    if issubclass(source_type, pandas.column):
        source_name = _column_name(data)
        selected_name = name if name is not None else _name(source_name) or ""
        if issubclass(source_type, pandas.indexed):
            floating = _validated_numeric_kind(data) == "f"
        data, source_type = _column_array(data, source_type, pandas)
        if issubclass(source_type, pandas.datetime_array):
            source_tz = _datetime_zone(data)
            source_zone = ("UTC" if tz is not None else _zone_key(source_tz)) if source_tz is not None else None
            ticks, source_unit = _pandas_ticks(data)
            array = _base_array(ticks)
            code = _NUMPY_DATE_CODES[source_unit]
            carrier = _arrow_input(pl.Series("", array))
            result = _pldt_native(carrier, pl.Series, unit, copy, False, (code, 1), source_zone, tz, policy)
            return result if selected_name == carrier.name else _rename(result, selected_name)
        try:
            dtype = data.dtype
        except Exception as error:
            raise _external_error(error)
        arrow = _pandas_timestamp_column(data, dtype)
        if arrow is not None:
            data = arrow
            name = selected_name
        elif (kind := _validated_numeric_kind(data, dtype=dtype)) in ("i", "u", "f"):
            base_unit = "ns"
            floating = floating or kind == "f"
        elif kind in ("b", "m", "V", "c", "S"):
            raise _own_error(TypeError("this declared pandas dtype does not contain dates or supported numeric ticks"), "data", original)
        source_type = type(data)
    if issubclass(source_type, np.ndarray):
        data = _base_array(data, own=True)
        if data.dtype.kind in "bmVcS":
            raise _own_error(TypeError("Boolean, Duration, structured and complex arrays are not date inputs"), "data", original)
        if data.dtype.kind == "M":
            source_unit, multiplier = np.datetime_data(data.dtype)
            if source_unit not in _NUMPY_DATE_CODES:
                raise _own_error(ValueError("NumPy date unit must be years through nanoseconds"), "data", original)
            carrier = pl.Series("", data.view(np.int64))
            result = _pldt_native(carrier, pl.Series, unit, copy, False, (_NUMPY_DATE_CODES[source_unit], multiplier), None, tz, policy)
            return _rename(result, name or "")
        if data.dtype.kind in "iuf":
            if data.dtype.kind == "f" and data.dtype.type not in _NUMPY_FLOAT_TYPES:
                raise _own_error(TypeError("extended NumPy floating values are not supported date ticks"), "data", original)
            data = pl.Series("", data.astype(np.float32) if data.dtype == np.dtype("float16") else data)
            # Polars may borrow the private NumPy snapshot across detached reads.
            # Its Int64 buffer can also back the result without another copy.
            copy = False
        source_type = type(data)
    if issubclass(source_type, pl.Series):
        if original is data and (source_type is pl.Series or source_type is _bindings.public):
            data = cast(pl.Series, data)
            dtype = data.dtype
            if dtype.base_type() in (pl.Date, pl.Datetime, pl.Null) or dtype.is_integer() or dtype.is_float():
                result = _pldt_input_eager(data, unit, copy, tz, policy)
                # Let Polars encode explicit names only after conversion and export.
                return result if name is None or name == result.name else _rename(result, name)
        data = _plain_series(data)  # Independent shell; retain typed native owner/chunks.
        source_name = data.name
        kind = data.dtype.base_type()
        if kind in (pl.Date, pl.Datetime, pl.Null) or data.dtype.is_integer() or data.dtype.is_float():
            source = _arrow_input(data)
            result = _pldt_native(source, pl.Series, unit, copy, tz=tz, policy=policy)
            selected_name = source_name if name is None else name
            return result if selected_name == source.name else _rename(result, selected_name)
        if kind is pl.String:
            result = _text_eager(data, unit, tz, policy, default, yearfirst, dayfirst, isoformat, strict, cfg)
            return _rename(result, name if name is not None else source_name)
        if kind is not pl.Object:
            raise _own_error(TypeError("unsupported date dtype; Time/Duration/List/Struct/Boolean are not dates"), "data", original)
    # Rust obtains the iterator exactly once and preserves user protocol failures.
    return _pldt_objects(data, pl.Series, unit, base_unit, name if name is not None else _name(source_name) or "", default, yearfirst, dayfirst, isoformat, strict, cfg, tz, policy, floating)

def _text_eager(source, unit, tz, policy, default=None, yearfirst: _Boolean | None=None,
                dayfirst: _Boolean | None=None, isoformat: _Boolean=True, strict: _Boolean=False, cfg=None):
    """Prepare live host data once, then parse typed String chunks in Rust."""
    source = _arrow_input(source)
    effective_default = default
    if default is not None:
        source = _pldt_text_source(source)
        if not source.needed:
            effective_default = None
    prepared = _pldt_prepare_text(cfg=cfg, default=effective_default,
                                 yearfirst=yearfirst, dayfirst=dayfirst,
                                 isoformat=isoformat, strict=strict, expression=False)
    return _pldt_text(source, pl.Series, prepared, None, unit, tz, policy)

_NO_FORMAT = object()

def _check_config(cfg):
    if cfg is not None and not issubclass(type(cfg), Configs):
        raise _own_error(TypeError("must be Configs or None"), "cfg", cfg)


def _boolean_error(parameter, value):
    return _own_error(TypeError("must be a boolean"), parameter, value)


def _text_expression(source, *, unit=None, tz=None, default=None, yearfirst: _Boolean | None=None,
                     dayfirst: _Boolean | None=None, isoformat: _Boolean=True, strict: _Boolean=False, cfg=None,
                     ambiguous: _ExprAmbiguous="raise", nonexistent: _Nonexistent="raise", fmt=_NO_FORMAT):
    entry = "Expr.pldt.parse" if fmt is _NO_FORMAT else "Expr.pldt.strptime"
    try:
        unit = validate_unit(unit, optional=True)
        _check_policy(ambiguous, nonexistent)
        _check_config(cfg)
        if fmt is _NO_FORMAT:
            if type(isoformat) is not bool and type(isoformat) is not np.bool_:
                raise _boolean_error("isoformat", isoformat)
            if type(strict) is not bool and type(strict) is not np.bool_:
                raise _boolean_error("strict", strict)
            if yearfirst is not None and type(yearfirst) is not bool and type(yearfirst) is not np.bool_:
                raise _boolean_error("yearfirst", yearfirst)
            if dayfirst is not None and type(dayfirst) is not bool and type(dayfirst) is not np.bool_:
                raise _boolean_error("dayfirst", dayfirst)
        compiled = None if fmt is _NO_FORMAT else _prepare_format(fmt)
        target = _prepare_zone(tz)
        if compiled is None:
            context = _pldt_prepare_text(cfg=cfg, default=default, yearfirst=yearfirst,
                                         dayfirst=dayfirst, isoformat=isoformat,
                                         strict=strict, expression=True)
            options = {"prepared": context.plugin_kwargs(), "format": None}
        else:
            context = _pldt_prepare_format(compiled, cfg)
            if unit is None and context.has_fraction:
                raise _own_error(ValueError("a format containing %f requires an explicit unit for Expr output"), "unit", unit)
            unit = "us" if unit is None else unit
            if target is None and context.has_timezone:
                raise _own_error(ValueError("a format containing a timezone directive requires an explicit tz for Expr output"), "tz", tz)
            options = context.plugin_kwargs()
        policy, mask, scalar = _timezone_policy(ambiguous, nonexistent, expression=True)
        policy_data = policy.plugin_kwargs()
        kwargs = {"version": _WIRE_VERSION, "unit": unit, **options,
                  "target": None if target is None else target.plugin_kwargs(),
                  "policy": policy_data, "mask_scalar": scalar}
        ordered = policy_data["ambiguous"] in ("infer", "mask")
        return register_plugin_function(plugin_path=_PLUGIN_PATH, function_name="pldt_parse",
                                        args=[source] if mask is None else [source, mask],
                                        kwargs=kwargs, is_elementwise=not ordered and mask is None)
    except Exception as error:
        _raise_argument_context(error, entry, "arguments", None)

def _strptime_eager(cls: type[_SeriesT], data, fmt, *, size=None, tz=None, unit=None, name=None,
                    cfg=None, ambiguous: _Ambiguous="raise", nonexistent: _Nonexistent="raise", entry="Pldt.strptime") -> _SeriesT:
    pandas = _pandas_types()
    try:
        unit = validate_unit(unit, optional=True)
        _check_policy(ambiguous, nonexistent)
        _check_config(cfg)
        name = _name(name)
        compiled = _prepare_format(fmt)
        source_type = type(data)
        if name is None and issubclass(source_type, pandas.named_column):
            name = _name(_column_name(data))
        target = _prepare_zone(tz)
        policy, _, _ = _timezone_policy(ambiguous, nonexistent, expression=False)
        output = _bindings.public if cls is _bindings.public else pl.Series
        if issubclass(source_type, (bytes, bytearray, memoryview)):
            raise _own_error(TypeError("byte buffers are not text inputs"), "dtstr", data)
        scalar = issubclass(source_type, (str, date, int, float, np.generic)) or data is None or (pandas.module is not None and (data is pandas.module.NA or data is pandas.module.NaT))
        if scalar:
            if size is None:
                raise _own_error(ValueError("a scalar strptime input requires size"), "size", size)
            size = _integer_arg(size, entry, "size")
            if size < 0:
                raise _own_error(ValueError("size must be nonnegative"), "size", size)
        elif size is not None:
            raise _own_error(ValueError("omit size for a collection"), "size", size)
        source = _plain_series(data) if issubclass(source_type, pl.Series) else None
        if source is not None and source.dtype.base_type() in (pl.String, pl.Null):
            context = _pldt_prepare_format(compiled, cfg)
            carrier = _arrow_input(source)
            if carrier is not source and name is None:
                name = source.name
            result = _pldt_text(carrier, output, None, context, unit, target, policy, name,
                                entry == "Series.pldt.strptime")
            return cast(_SeriesT, result) if cls is _bindings.public else _construct_series(cls, result)
        if issubclass(source_type, pandas.rejected_collection):
            raise _own_error(TypeError("strptime requires text or a one-dimensional text collection"), "dtstr", data)
        if source is not None:
            if source.dtype.base_type() is not pl.Object:
                raise _own_error(TypeError("strptime requires a String or text Object column"), "dtstr", data)
            if name is None:
                name = source.name
        if issubclass(source_type, pandas.column) and _validated_numeric_kind(data, "dtstr") not in ("O", "U"):
            raise _own_error(TypeError("strptime requires text values, not a numeric/date dtype"), "dtstr", data)
        if issubclass(source_type, np.ndarray):
            data = _base_array(data)
            if data.dtype.kind not in ("O", "U"):
                raise _own_error(TypeError("strptime requires text values, not a numeric/date dtype"), "dtstr", data)
        result = _pldt_format_objects(data, output, compiled, unit, target, policy,
                                       cfg, size, name or "")
        return cast(_SeriesT, result) if cls is _bindings.public else _construct_series(cls, result)
    except Exception as error:
        _raise_argument_context(error, entry, "arguments", None)

def _clock_factory(cls: type[_SeriesT], size, tz, unit, name, entry, naive: bool) -> _SeriesT:
    try:
        unit = "us" if unit is None else validate_unit(unit)
        name = _name(name)
        zone = _prepare_zone(tz)
        size = _size(size, entry)
        if naive and size:
            zone = _prepare_zone(_local_zone())
        target = _bindings.public if cls is _bindings.public else pl.Series
        result = _pldt_now(target, size, unit, name or "", zone, naive)
        return cast(_SeriesT, result) if cls is _bindings.public else _construct_series(cls, result)
    except Exception as error:
        _raise_argument_context(error, entry, "arguments", None)

def _validated_numeric_kind(data, parameter="data", *, dtype=None):
    try:
        if dtype is None:
            dtype = np.asarray(data).dtype if issubclass(type(data), np.ndarray) else data.dtype
        kind = getattr(dtype, "kind", None)
        scalar = dtype.type if kind == "f" else None
    except Exception as error:
        raise _external_error(error)
    if kind == "f" and scalar is not float and all(scalar is not allowed for allowed in _NUMPY_FLOAT_TYPES):
        raise _own_error(TypeError("extended floating types are not supported"), parameter, data)
    return kind


def _validated_column_array(value, source_type, pandas, parameter):
    if issubclass(source_type, pandas.indexed):
        _validated_numeric_kind(value, parameter)
    array, array_type = _column_array(value, source_type, pandas)
    try:
        dtype = array.dtype
    except Exception as error:
        raise _external_error(error)
    _validated_numeric_kind(array, parameter, dtype=dtype)
    return array, array_type, dtype


def _numeric_eager(cls: type[_SeriesT], data, kind, *, size=None, tz=None, unit=None, name=None,
                   ambiguous: _Ambiguous="raise", nonexistent: _Nonexistent="raise", entry) -> _SeriesT:
    pandas = _pandas_types()
    try:
        unit = validate_unit(unit, optional=True)
        _check_policy(ambiguous, nonexistent)
        name = _name(name)
        size = None if size is None else _size(size, entry)
        target_zone = _prepare_zone(tz)
        policy, _, _ = _timezone_policy(ambiguous, nonexistent, expression=False)
        source_type = type(data)
        if issubclass(source_type, pandas.rejected_collection):
            raise _own_error(TypeError("requires a numeric scalar or one-dimensional numeric collection"), "data", data)
        column = False
        source_name = None
        floating = False
        if issubclass(source_type, pandas.column):
            source_name = _column_name(data)
            column = True
            declared = _validated_numeric_kind(data)
            floating = declared == "f"
            if declared in ("M", "m", "b", "c", "S", "V"):
                raise _own_error(TypeError("this declared dtype is not numeric epoch input"), "data", data)
            if issubclass(source_type, pandas.indexed):
                data, source_type = _column_array(data, source_type, pandas)
                floating = _validated_numeric_kind(data) == "f" or floating
        if issubclass(source_type, np.ndarray):
            _validated_numeric_kind(data)
            data = _base_array(data, own=True)
            column = True
            if data.dtype.kind in "MmbcSV":
                raise _own_error(TypeError("this declared dtype is not numeric epoch input"), "data", data)
            if data.dtype.kind in "iufU":
                if data.dtype.kind == "f":
                    data = data.astype(np.float64) if data.dtype.type not in (np.float32, np.float64) else data
                data = pl.Series("", data)
            source_type = type(data)
        target = _bindings.public if cls is _bindings.public else pl.Series
        local = _local_zone if kind == "local_timestamp" else None
        if issubclass(source_type, pl.Series):
            if size is not None:
                raise _own_error(ValueError("omit size for a collection"), "size", size)
            source = _plain_series(data)
            source_name = source.name
            if source.dtype.base_type() is not pl.Object:
                if source.dtype.is_nested():
                    raise _own_error(TypeError("numeric factories require numeric values, not dates, durations or booleans"))
                result = _pldt_number_column(_arrow_input(source), target, kind, unit, target_zone, policy, local)
                return _factory_result(cls, result, source.name if name is None else name)
            data = source
            column = True
        name = _name(source_name) if name is None else name
        result = _pldt_number_objects(data, target, kind, unit, target_zone, policy,
                                       size, name or "", local, column, floating)
        return cast(_SeriesT, result) if cls is _bindings.public else _construct_series(cls, result)
    except Exception as error:
        _raise_argument_context(error, entry, "arguments", None)

def _numeric_expression(source, kind, *, unit=None, tz=None,
                        ambiguous: _ExprAmbiguous="raise", nonexistent: _Nonexistent="raise", entry):
    try:
        unit = validate_unit(unit, optional=True)
        _check_policy(ambiguous, nonexistent)
        target = _prepare_zone(tz)
        local = _prepare_zone(_local_zone()) if kind == "local_timestamp" else None
        policy, mask, scalar = _timezone_policy(ambiguous, nonexistent, expression=True)
        data = policy.plugin_kwargs()
        kwargs = {"version": _WIRE_VERSION, "operation": kind, "unit": unit,
                  "target": None if target is None else target.plugin_kwargs(),
                  "local": None if local is None else local.plugin_kwargs(),
                  "policy": data, "mask_scalar": scalar}
        return register_plugin_function(plugin_path=_PLUGIN_PATH, function_name="pldt_numbers",
                                        args=[source] if mask is None else [source, mask],
                                        kwargs=kwargs, is_elementwise=data["ambiguous"] not in ("infer", "mask") and mask is None)
    except Exception as error:
        _raise_argument_context(error, entry, "arguments", None)

def _range_factory(cls: type[_SeriesT], start=None, *, end=None, periods=None, freq=None, tz=None,
                   normalize: _Boolean=False, inclusive: str="both", unit=None, name=None, default=None,
                   yearfirst: _Boolean | None=None, dayfirst: _Boolean | None=None, isoformat: _Boolean=True, strict: _Boolean=False, cfg=None,
                   ambiguous: _Ambiguous="raise", nonexistent: _Nonexistent="raise") -> _SeriesT:
    pandas = _pandas_types()
    pd = pandas.module
    entry = "Pldt.date_range"
    try:
        unit = validate_unit(unit, optional=True)
        _check_policy(ambiguous, nonexistent)
        name = _name(name)
        normalize = _bool_option(normalize, entry, "normalize")
        isoformat = _bool_option(isoformat, entry, "isoformat")
        strict = _bool_option(strict, entry, "strict")
        yearfirst = None if yearfirst is None else _bool_option(yearfirst, entry, "yearfirst")
        dayfirst = None if dayfirst is None else _bool_option(dayfirst, entry, "dayfirst")
        _check_config(cfg)
        if not is_text(inclusive):
            raise _own_error(TypeError("must be both/left/right/neither"), "inclusive", inclusive)
        if type(inclusive) is not str:
            inclusive = str.__str__(inclusive)
        if inclusive not in ("both", "left", "right", "neither"):
            raise _own_error(ValueError("must be both/left/right/neither"), "inclusive", inclusive)
        if periods is not None:
            periods = _integer_arg(periods, entry, "periods")
            if periods < 0:
                raise _own_error(ValueError("must be nonnegative"), "periods", periods)
        policy, _, _ = _timezone_policy(ambiguous, nonexistent, expression=False)
        target = _prepare_zone(tz)
        if freq is None and (start is None or end is None or periods is None):
            freq = "D"
        metadata = None
        delegated = False
        frequency_type = type(freq)
        if freq is None:
            plan = None
        elif pd is not None and issubclass(frequency_type, pd.DateOffset) and not issubclass(frequency_type, timedelta):
            plan, metadata, delegated = pandas.frequency(freq)
        else:
            plan = _pldt_frequency(freq)
            delegated = plan is None
            if delegated:
                if pd is None:
                    raise _own_error(ImportError("this special date_range rule requires optional pandas; install rstimes[pandas]")) from None
                plan, metadata, delegated = pandas.frequency(freq)
        if delegated and sum(value is not None for value in (start, end, periods)) != 2:
            raise _own_error(ValueError("exactly two of start, end and periods are required with a frequency"), "arguments", None)
        inputs = _pldt_range_endpoints(start, end, policy, plan, unit, target, normalize, default,
                                      yearfirst, dayfirst, isoformat, strict, cfg, delegated)
        output = _bindings.public if cls is _bindings.public else pl.Series
        if not delegated:
            result = _pldt_range(output, inputs, periods, plan, policy, inclusive, name or "")
        else:
            if pd is None:
                raise _own_error(ImportError("this special date_range rule requires optional pandas; install rstimes[pandas]")) from None
            first, last, carrier_unit = inputs.carrier()
            first = None if first is None else pd.Timestamp(np.datetime64(first, carrier_unit))
            last = None if last is None else pd.Timestamp(np.datetime64(last, carrier_unit))
            generation_unit, minimum_unit = pandas.mature_units(metadata, inputs.unit, carrier_unit)
            try:
                external = pd.date_range(start=first, end=last, periods=periods, freq=metadata,
                                         unit=generation_unit, inclusive="both")
            except Exception as error:
                raise _external_error(error)
            ticks, external_unit = _pandas_ticks(external)
            carrier = pl.Series("", _base_array(ticks))
            result = _pldt_range_external(output, inputs, carrier, external_unit, policy, inclusive,
                                         unit or minimum_unit, unit is None and minimum_unit is not None, name or "")
        return cast(_SeriesT, result) if cls is _bindings.public else _construct_series(cls, result)
    except Exception as error:
        _raise_argument_context(error, entry, "arguments", None)

def _iso_factory(cls: type[_SeriesT], data, *, size=None, tz=None, unit=None, name=None,
                 ambiguous: _Ambiguous="raise", nonexistent: _Nonexistent="raise", entry="Pldt.fromisoformat") -> _SeriesT:
    pandas = _pandas_types()
    try:
        unit = validate_unit(unit, optional=True)
        _check_policy(ambiguous, nonexistent)
        name = _name(name)
        size = None if size is None else _size(size, entry)
        target = _prepare_zone(tz)
        policy, _, _ = _timezone_policy(ambiguous, nonexistent, expression=False)
        source_type = type(data)
        if issubclass(source_type, pandas.rejected_collection):
            raise _own_error(TypeError("requires ISO text or a one-dimensional text collection"), "dtstr", data)
        output = _bindings.public if cls is _bindings.public else pl.Series
        column = issubclass(source_type, pandas.column)
        source_name = _name(_column_name(data)) if column else None
        if column:
            _validated_column_array(data, source_type, pandas, "dtstr")
        if issubclass(source_type, np.ndarray):
            _validated_numeric_kind(data, "dtstr")
            data = _base_array(data, parameter="dtstr")
            column = True
            source_type = type(data)
        if issubclass(source_type, pl.Series):
            if size is not None:
                raise _own_error(ValueError("omit size for a collection"), "size", size)
            data = _plain_series(data)
            source_name = data.name
            column = True
            if data.dtype.base_type() is not pl.Object:
                if data.dtype.base_type() not in (pl.String, pl.Null):
                    raise _own_error(TypeError(
                        "fromisoformat requires ISO String or Null input; it does not convert dates or numbers to text"
                    ))
                result = _pldt_iso_column(_arrow_input(data), output, unit, target, policy,
                                          entry == "Series.pldt.fromisoformat")
                return _factory_result(cls, result, data.name if name is None else name)
        result = _pldt_iso_objects(data, output, unit, target, policy, size,
                                   name if name is not None else source_name or "", column)
        return cast(_SeriesT, result) if cls is _bindings.public else _construct_series(cls, result)
    except Exception as error:
        _raise_argument_context(error, entry, "arguments", None)

def _iso_expression(source, *, tz=None, unit=None, ambiguous: _ExprAmbiguous="raise", nonexistent: _Nonexistent="raise"):
    try:
        unit = validate_unit(unit, optional=True)
        _check_policy(ambiguous, nonexistent)
        target = _prepare_zone(tz)
        policy, mask, scalar = _timezone_policy(ambiguous, nonexistent, expression=True)
        data = policy.plugin_kwargs()
        kwargs = {"version": _WIRE_VERSION, "unit": unit, "target": None if target is None else target.plugin_kwargs(),
                  "policy": data, "mask_scalar": scalar}
        return register_plugin_function(plugin_path=_PLUGIN_PATH, function_name="pldt_iso",
                                        args=[source] if mask is None else [source, mask], kwargs=kwargs,
                                        is_elementwise=data["ambiguous"] not in ("mask", "infer") and mask is None)
    except Exception as error:
        _raise_argument_context(error, "Expr.pldt.fromisoformat", "arguments", None)

def _date_factory(cls: type[_SeriesT], data, kind, *, size=None, tz=None, unit=None, name=None,
                  ambiguous: _Ambiguous="raise", nonexistent: _Nonexistent="raise", prefix="Pldt.") -> _SeriesT:
    pandas = _pandas_types()
    entry = prefix + {"date": "fromdate", "datetime": "fromdatetime", "numpy": "fromdatetime64"}[kind]
    try:
        unit = validate_unit(unit, optional=True)
        _check_policy(ambiguous, nonexistent)
        name = _name(name)
        size = None if size is None else _size(size, entry)
        zone = _prepare_zone(tz)
        policy, _, _ = _timezone_policy(ambiguous, nonexistent, expression=False)
        source_type = type(data)
        if issubclass(source_type, pandas.rejected_collection):
            raise _own_error(TypeError("requires a real date source or one-dimensional date collection"), "data", data)
        target = _bindings.public if cls is _bindings.public else pl.Series
        column = False
        source_name = None
        if issubclass(source_type, pandas.column):
            if kind == "numpy":
                raise _own_error(TypeError("fromdatetime64 requires real NumPy datetime64 sources"), "dt64", data)
            source_name = _column_name(data)
            column = True
            data, source_type, dtype = _validated_column_array(data, source_type, pandas, "data")
            if issubclass(source_type, pandas.datetime_array):
                if size is not None:
                    raise _own_error(ValueError("omit size for a collection"), "size", size)
                prepared = _pandas_datetime_timezone(data, dtype)
                if prepared is not None:
                    source_zone, rule, offset = prepared
                    if source_zone is None or offset is not None or rule is not None:
                        selected_name = _encoded_name(name if name is not None else _name(source_name) or "")
                        ticks, source_unit = _pandas_ticks(data)
                        carrier = pl.Series(selected_name, _base_array(ticks))
                        result = _pldt_date_buffer(_arrow_input(carrier), target, kind, _NUMPY_DATE_CODES[source_unit], rule,
                                                   offset, unit, zone, policy)
                        return _factory_result(cls, result, carrier.name)
                    if kind == "datetime" and zone is None:
                        _prepare_zone(source_zone, "data")
                    ticks, source_unit = _pandas_ticks(data)
                    if unit is None:
                        unit = validate_unit("ms" if source_unit == "s" else source_unit)
                    data = _real_pandas_source(ticks, source_unit, source_zone)
            arrow = _pandas_timestamp_column(data, dtype)
            if arrow is not None:
                data = _rename(arrow, name if name is not None else _name(source_name) or "")
            source_type = type(data)
        if issubclass(source_type, np.ndarray):
            if kind != "numpy":
                _validated_numeric_kind(data)
            data = _base_array(data)
            column = True
            if data.dtype.kind == "M":
                if kind != "numpy":
                    raise _own_error(TypeError("use fromdatetime64 for NumPy date sources"), "data", data)
                if size is not None:
                    raise _own_error(ValueError("omit size for a collection"), "size", size)
                source_unit, multiplier = np.datetime_data(data.dtype)
                if source_unit not in _NUMPY_DATE_CODES:
                    raise _own_error(ValueError("NumPy date unit must be years through nanoseconds"), "dt64", data)
                carrier = pl.Series(_encoded_name(name or ""), data.view(np.int64))
                result = _pldt_native(_arrow_input(carrier), target, unit, False, False,
                                      (_NUMPY_DATE_CODES[source_unit], multiplier), None, zone, policy)
                return _factory_result(cls, result, carrier.name)
            source_type = type(data)
        if issubclass(source_type, pl.Series):
            if kind == "numpy":
                raise _own_error(TypeError("fromdatetime64 requires a real NumPy source, not Polars"), "dt64", data)
            if size is not None:
                raise _own_error(ValueError("omit size for a collection"), "size", size)
            source = _plain_series(data)
            source_name = source.name
            if source.dtype.base_type() is not pl.Object:
                if source.dtype.is_nested():
                    detail = ("fromdate requires Date/Datetime input" if kind == "date" else
                              "fromdatetime requires Datetime input, not Date/text/numbers")
                    raise _own_error(TypeError(detail))
                source = _rename(source, name) if name is not None else source
                result = _pldt_date_column(_arrow_input(source), target, kind, unit, zone, policy)
                return _factory_result(cls, result, source.name if name is None else name)
            data = source
            column = True
        name = _name(source_name) if name is None else name
        result = _pldt_date_objects(data, target, kind, unit, zone, policy, size, name or "", column)
        return cast(_SeriesT, result) if cls is _bindings.public else _construct_series(cls, result)
    except Exception as error:
        _raise_argument_context(error, entry, "arguments", None)

def _date_expression(source, kind, *, tz=None, unit=None, ambiguous: _ExprAmbiguous="raise", nonexistent: _Nonexistent="raise"):
    entry = "Expr.pldt.fromdate" if kind == "date" else "Expr.pldt.fromdatetime"
    try:
        unit = validate_unit(unit, optional=True)
        _check_policy(ambiguous, nonexistent)
        target = _prepare_zone(tz)
        policy, mask, scalar = _timezone_policy(ambiguous, nonexistent, expression=True)
        data = policy.plugin_kwargs()
        ordered = data["ambiguous"] == "mask" or (data["ambiguous"] == "infer" and target is not None and target.fixed_seconds is None)
        kwargs = {"version": _WIRE_VERSION, "operation": kind, "unit": unit,
                  "target": None if target is None else target.plugin_kwargs(),
                  "policy": data, "mask_scalar": scalar}
        return register_plugin_function(plugin_path=_PLUGIN_PATH, function_name="pldt_dates",
                                        args=[source] if mask is None else [source, mask],
                                        kwargs=kwargs, is_elementwise=not ordered and mask is None)
    except Exception as error:
        _raise_argument_context(error, entry, "arguments", None)

def _real_pandas_source(ticks, unit, zone):
    """Read special aware columns without pandas' key-based scalar rebuilding."""
    # Ordinary native columns never enter this path. Actual timezone.fromutc
    # remains the source authority; nanoseconds and missing positions survive.
    pandas = _pandas_types()
    pd = pandas.module
    factor = {"s": 1_000_000_000, "ms": 1_000_000, "us": 1_000, "ns": 1}[unit]
    ticks = _base_array(ticks)
    if ticks.dtype != np.dtype("int64"):
        raise _own_error(TypeError("a pandas datetime source must expose signed int64 ticks"))
    epoch = None
    for tick in ticks:
        if tick == I64_MIN:
            yield None
            continue
        seconds, fraction = divmod(int(tick) * factor, 1_000_000_000)
        microsecond, nano = divmod(fraction, 1000)
        # Give the real source protocol the complete datetime precision before
        # converting. Restoring UTC fractions afterward loses fractional-offset
        # carries and can select the wrong local day near midnight.
        if epoch is None:
            epoch = _dt.datetime(1970, 1, 1, tzinfo=_dt.timezone.utc)
        utc = epoch + _dt.timedelta(seconds=seconds, microseconds=microsecond)
        local = utc.astimezone(zone)
        yield pd.Timestamp(year=local.year, month=local.month, day=local.day,
                           hour=local.hour, minute=local.minute, second=local.second,
                           microsecond=local.microsecond, nanosecond=nano, tzinfo=zone,
                           fold=1 if local.fold else 0)

def _part_source(value, clock, keep_zone):
    """Own one date/clock role without constructing an intermediate Pldt."""
    pandas = _pandas_types()
    parameter = "time" if clock else "date"
    source_type = type(value)
    if issubclass(source_type, pandas.rejected_collection):
        raise _own_error(TypeError("requires a scalar or one-dimensional date/clock collection"), parameter, value)
    column = False
    name = None
    if issubclass(source_type, pandas.column):
        name = _column_name(value)
        column = True
        value, source_type, dtype = _validated_column_array(value, source_type, pandas, parameter)
        if issubclass(source_type, pandas.datetime_array):
            prepared = _pandas_datetime_timezone(value, dtype)
            if prepared is not None:
                source_zone, rule, offset = prepared
                if source_zone is not None and rule is None and offset is None and keep_zone:
                    # A real standard ZoneInfo can itself prove a constant
                    # source offset. Preserve it without trusting its key,
                    # including the metadata of empty/all-missing clocks.
                    fixed = source_zone.utcoffset(None) if type(source_zone) is ZoneInfo else None
                    if fixed is None:
                        _prepare_zone(source_zone, parameter)
                    else:
                        offset = _timedelta_us(fixed)
                        if not -86_400_000_000 < offset < 86_400_000_000:
                            raise _own_error(ValueError("source UTC offset must be strictly within 24 hours"), parameter, value)
                ticks, source_unit = _pandas_ticks(value)
                if source_zone is None or offset is not None or rule is not None:
                    carrier = pl.Series("", _base_array(ticks))
                    return _pldt_parts_buffer(carrier, clock, _NUMPY_DATE_CODES[source_unit], 1,
                                              rule, offset, keep_zone), _name(name)
                value = _real_pandas_source(ticks, source_unit, source_zone)
        arrow = _pandas_timestamp_column(value, dtype)
        if arrow is not None:
            value = _rename(arrow, _name(name) or "")
        source_type = type(value)
    if issubclass(source_type, np.ndarray):
        value = _base_array(value, own=True, parameter=parameter)
        column = True
        if value.dtype.kind == "M":
            source, multiplier = np.datetime_data(value.dtype)
            if source not in _NUMPY_DATE_CODES:
                raise _own_error(ValueError("NumPy date unit must be years through nanoseconds"), parameter, value)
            carrier = pl.Series("", value.view(np.int64))
            return _pldt_parts_buffer(carrier, clock, _NUMPY_DATE_CODES[source], multiplier,
                                      None, None, keep_zone), None
        if value.dtype.kind in "iufb":
            if value.dtype.kind == "f" and value.dtype.type not in _NUMPY_FLOAT_TYPES:
                raise _own_error(TypeError("extended floating dtypes are not supported date/clock values"), parameter, value)
            value = pl.Series("", value.astype(np.float32) if value.dtype == np.dtype("float16") else value)
        source_type = type(value)
    if issubclass(source_type, pl.Series):
        value = _plain_series(value)
        name = value.name
        column = True
        if value.dtype.base_type() is pl.Time and clock:
            return _pldt_parts_time(_arrow_input(value.to_physical())), _name(name)
        if value.dtype.base_type() is not pl.Object:
            if value.dtype.is_nested():
                raise _own_error(TypeError(
                    "unsupported date/clock dtype; Time is only a clock, Boolean/Duration are not dates"
                ))
            return _pldt_parts_column(_arrow_input(value), clock, keep_zone), _name(name)
    return _pldt_parts_objects(value, _resolve_zone, clock, column, keep_zone), _name(name)

def _combine_factory(cls: type[_SeriesT], date, time, *, size=None, tz=None, unit=None, name=None,
                     ambiguous: _Ambiguous="raise", nonexistent: _Nonexistent="raise", entry="Pldt.combine") -> _SeriesT:
    try:
        unit = validate_unit(unit, optional=True)
        _check_policy(ambiguous, nonexistent)
        name = _name(name)
        size = None if size is None else _size(size, entry)
        target = _prepare_zone(tz)
        policy, _, _ = _timezone_policy(ambiguous, nonexistent, expression=False)
        days, date_name = _part_source(date, False, False)
        clocks, clock_name = _part_source(time, True, target is None)
        name = name if name is not None else date_name if date_name is not None else clock_name or ""
        result = _pldt_combine(days, clocks, _bindings.public if cls is _bindings.public else pl.Series, _local_zone,
                                size, unit, target, policy, name)
        return cast(_SeriesT, result) if cls is _bindings.public else _construct_series(cls, result)
    except Exception as error:
        _raise_argument_context(error, entry, "arguments", None)

def _combine_expression(source, time=None, *, tz=None, unit=None, ambiguous: _ExprAmbiguous="raise", nonexistent: _Nonexistent="raise"):
    try:
        unit = validate_unit(unit, optional=True)
        _check_policy(ambiguous, nonexistent)
        target = _prepare_zone(tz)
        policy, mask, mask_scalar = _timezone_policy(ambiguous, nonexistent, expression=True)
        args = [source]
        prepared = None
        if issubclass(type(time), pl.Series):
            time = _plain_series(time)
            if time.dtype == pl.Null:
                time = pl.lit(time)
        if isinstance(time, pl.Expr):
            args.extend([time, time.to_physical()])
            clock_scalar = time.meta.is_scalar()
        else:
            clocks, _ = _part_source(time, True, target is None)
            values, zones, prepared = clocks.expression()
            clock_scalar = prepared["scalar"]
            args.append(pl.lit(values[0], dtype=pl.Int64) if clock_scalar else pl.lit(values))
            args.append(pl.lit(zones[0], dtype=pl.UInt32) if clock_scalar else pl.lit(zones))
        if mask is not None:
            args.append(mask)
        kwargs = {"version": _WIRE_VERSION, "unit": unit,
                  "target": None if target is None else target.plugin_kwargs(),
                  "policy": policy.plugin_kwargs(), "date_scalar": source.meta.is_scalar(),
                  "clock_scalar": clock_scalar, "mask_scalar": mask_scalar, "prepared": prepared}
        return register_plugin_function(plugin_path=_PLUGIN_PATH, function_name="pldt_combine",
                                        args=args, kwargs=kwargs, is_elementwise=False)
    except Exception as error:
        _raise_argument_context(error, "Expr.pldt.combine", "arguments", None)

def _integer_operand(value, entry, parameter, *, eager=False):
    """Prepare one scalar/positional integer role and own any literal buffer."""
    pandas = _pandas_types()
    source_type = type(value)
    if issubclass(source_type, pandas.rejected_collection):
        raise _own_error(TypeError("requires an integer scalar or one-dimensional integer collection"), parameter, value)
    column = False
    source_name = None
    floating = False
    if issubclass(source_type, pandas.column):
        source_name = _name(_column_name(value))
        column = True
        if issubclass(source_type, pandas.indexed):
            floating = _validated_numeric_kind(value, parameter) == "f"
            value, source_type = _column_array(value, source_type, pandas)
        floating = _validated_numeric_kind(value, parameter) == "f" or floating
    if issubclass(source_type, np.ndarray):
        value = _base_array(value, parameter=parameter)
        column = True
        if value.dtype.kind in "iufb":
            if value.dtype.kind == "f" and value.dtype.type not in _NUMPY_FLOAT_TYPES:
                raise _own_error(TypeError("extended floating dtypes are not integer components"), parameter, value)
            value = pl.Series("", value.astype(np.float32) if value.dtype == np.dtype("float16") else value)
        source_type = type(value)
    if issubclass(source_type, pl.Series):
        column = True
        value = _plain_series(value)
        if value.dtype.base_type() is not pl.Object:
            if value.dtype.is_nested():
                error = _own_error(TypeError("calendar components require integers, not Boolean/date/duration values"))
                raise _location_error(error, entry, parameter)
            carrier = _arrow_input(value)
            source = _pldt_integer_column(carrier, entry, parameter, eager)
            return source, False, value.name
    source, scalar = _pldt_integer_objects(value, column, entry, parameter, eager, floating)
    return source, scalar, source_name or ""

def _calendar_factory(cls: type[_SeriesT], kind, components, *, size=None, tz=None, unit: object="us", name=None,
                      ambiguous: _Ambiguous="raise", nonexistent: _Nonexistent="raise", prefix="Pldt.") -> _SeriesT:
    entry = prefix + {"ordinal": "fromordinal", "iso": "fromisocalendar", "doy": "fromdayofyear"}[kind]
    try:
        unit = validate_unit(unit)
        _check_policy(ambiguous, nonexistent)
        name = _name(name)
        size = None if size is None else _size(size, entry)
        target = _prepare_zone(tz)
        policy, _, _ = _timezone_policy(ambiguous, nonexistent, expression=False)
        labels = {"ordinal": ("ordinal",), "iso": ("year", "week", "weekday"), "doy": ("year", "doy")}[kind]
        prepared = [_integer_operand(value, entry, label, eager=True) for value, label in zip(components, labels, strict=True)]
        sources = cast("list[_PldtInteger]", [source for source, _, _ in prepared])
        selected_name = name if name is not None else prepared[0][2]
        carrier_name = "" if "\0" in selected_name else selected_name
        output = _bindings.public if cls is _bindings.public else pl.Series
        result = _pldt_calendar(sources, carrier_name, output, kind, unit, target, policy, size)
        return _factory_result(cls, result, selected_name)
    except Exception as error:
        _raise_argument_context(error, entry, "arguments", None)

def _calendar_expression(kind, components, *, tz=None, unit: object="us", ambiguous: _ExprAmbiguous="raise", nonexistent: _Nonexistent="raise"):
    entry = "Expr.pldt." + {"ordinal": "fromordinal", "iso": "fromisocalendar", "doy": "fromdayofyear"}[kind]
    try:
        unit = validate_unit(unit)
        _check_policy(ambiguous, nonexistent)
        target = _prepare_zone(tz)
        policy, mask, mask_scalar = _timezone_policy(ambiguous, nonexistent, expression=True)
        labels = {"ordinal": ("ordinal",), "iso": ("year", "week", "weekday"), "doy": ("year", "doy")}[kind]
        args, scalars = [], []
        for value, label in zip(components, labels, strict=True):
            if issubclass(type(value), pl.Expr):
                args.append(value)
                scalars.append(value.meta.is_scalar())
            else:
                source, scalar, name = _integer_operand(value, entry, label)
                args.append(pl.lit(source, dtype=pl.Int64) if scalar else pl.lit(_rename(cast(pl.Series, source), name)))
                scalars.append(scalar)
        options = policy.plugin_kwargs()
        kwargs = {"version": _WIRE_VERSION, "operation": kind, "unit": unit,
                  "target": None if target is None else target.plugin_kwargs(),
                  "policy": options, "scalars": scalars, "mask_scalar": mask_scalar}
        if mask is not None:
            args.append(mask)
        return register_plugin_function(plugin_path=_PLUGIN_PATH, function_name="pldt_calendar",
                                        args=args, kwargs=kwargs, is_elementwise=False)
    except Exception as error:
        _raise_argument_context(error, entry, "arguments", None)
