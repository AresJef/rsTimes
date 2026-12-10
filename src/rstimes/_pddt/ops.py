"""Run native date operations and assemble pandas results."""

from __future__ import annotations

import numpy as np
from datetime import timedelta, timezone
from typing import Literal, TYPE_CHECKING, TypeVar, TypedDict, cast, overload
from .. import pddt as _public
from .._core.localization import local_timezone as _local_timezone, resolve_timezone as _timezone
from .._core.optional import loaded_polars
from .._core.polars_interop import null_bytes as _polars_null_bytes, plain_series as _plain_series
from .._core.types import boolean as _boolean, is_text
from .._native import (
    _pddt_binary,
    _pddt_calendar,
    _pddt_data,
    _pddt_date_buffer,
    _pddt_date_objects,
    _pddt_diff,
    _pddt_export,
    _pddt_now,
    _pddt_number_buffer,
    _pddt_numbers,
    _pddt_objects,
    _pddt_operand,
    _pddt_period,
    _pddt_query,
    _pddt_round,
    _pddt_transform,
)
from ..delta import Delta
from ..errors import _external_error, _own_error, _raise_argument_context
from ..pydt import Pydt
from .buffer import (
    boolean_ticks as _boolean_ticks, date_ticks as _date_ticks,
    duration_ticks as _duration_ticks, int_ticks as _int_ticks,
    pack_ticks as _pack_ticks, read_ticks as _read_ticks,
)
from .compat import pd, array_storage as _array_storage, _ARRAY_HAS_FREQ, _date_array, _finish, _wrap, index_array as _index_array
from .input import (
    _component,
    _integer_component,
    _numeric_source,
    _numeric_values,
    _outer,
    _policies,
    _size,
    _unit,
)
from .range import (
    attach_frequency as _range_attach_frequency,
    prepared_utc_array as _factory_utc_array,
    rounding_step as _rounding_step,
)

if TYPE_CHECKING:
    from .._backend_types import _PandasTicks, _PandasDateTicks


_PddtT = TypeVar("_PddtT", bound=pd.DatetimeIndex)

class _DiffLayout(TypedDict, total=False):
    """Exact optional metadata passed to the native difference boundary."""

    buffer: bytes
    storage: str
    date_unit: str
    multiplier: int
    target_zone: object
    target_mask: bytes | None

def _new_factory_index(cls, packed, unit, zone, name):
    values = _date_ticks(packed, unit)
    if cls is _public.Pddt:
        data = _factory_utc_array(values, unit) if zone is timezone.utc else None
        if data is None:
            data = values if zone is None else _date_array(values, zone)
        try:
            return pd.DatetimeIndex.__new__(_public.Pddt, data, copy=False, name=name)
        except Exception as error:
            raise _external_error(error)
    return _finish(cls, values, zone=zone, name=name)

def _now(cls, size, tz, unit, name, kind):
    count = _size(size, "Pddt." + kind)
    unit = _unit(unit, optional=True) or "us"
    if kind == "utcnow":
        zone, naive = timezone.utc, False
    elif tz is not None:
        zone, naive = _timezone(tz, "tz"), False
    else:
        zone, naive = (_local_timezone() if count else None), True
    packed = _pddt_now(count, unit, zone, naive)
    return _new_factory_index(cls, packed, unit, None if naive else zone, name)

def _from_numeric(cls, value, size, tz, unit, name, ambiguous, nonexistent, kind, entry, parameter):
    unit = _unit(unit, optional=True)
    count = None if size is None else _size(size, entry)
    policy = _policies(ambiguous, nonexistent)
    if type(value) is int or type(value) is float:
        source, column, source_name, native = value, False, None, None
    else:
        source, column, source_name, native = _numeric_source(value, parameter, kind == "us")
    if column and count is not None:
        raise _own_error(ValueError("omit size for a collection; it is used only with a scalar"), "size", size)
    local = None
    if kind == "timestamp" and tz is None:
        kind, local, target = "local_timestamp", _local_timezone, None
    else:
        target = None if tz is None else _timezone(tz, "tz")
    if native is not None:
        packed, selected, zone = _pddt_number_buffer(*native, policy, kind,
            unit, target, local, entry)
    else:
        packed, selected, zone = _pddt_numbers(source, policy, kind, count,
            column, unit, target, local, entry, parameter)
    return _new_factory_index(cls, packed, selected, zone, source_name if name is None else name)

def _from_dates(cls, data, size, tz, unit, name, ambiguous, nonexistent, kind, entry):
    pl = loaded_polars()
    unit = _unit(unit, optional=True)
    count = None if size is None else _size(size, entry)
    policy = _policies(ambiguous, nonexistent)
    target = None if tz is None else _timezone(tz, "tz")
    known = issubclass(type(data), (list, tuple, dict, set, frozenset, np.ndarray,
                             pd.Series, pd.Index, pd.api.extensions.ExtensionArray))
    if pl is not None:
        known = known or issubclass(type(data), (pl.Series, pl.DataFrame, pl.LazyFrame))
    parameter = "dtstr" if kind == "iso" else "dt64" if kind == "numpy" else "dt"
    source_name = None
    if known:
        values, source_zone, source_name, _, validity = _outer(data, parameter)
        if count is not None:
            raise _own_error(ValueError("omit size for a collection"), "size", size)
        if issubclass(type(values), np.ndarray) and values.dtype.kind == "M":
            if kind == "iso":
                raise _own_error(TypeError("fromisoformat requires ISO text, not native dates"), parameter, data)
            native_column = issubclass(type(data), (pd.Series, pd.Index, pd.arrays.DatetimeArray))
            if pl is not None:
                native_column = native_column or issubclass(type(data), pl.Series)
                if kind == "datetime" and issubclass(type(data), pl.Series) and data.dtype.base_type() == pl.Date:
                    raise _own_error(TypeError("requires Datetime data; use fromdate for a Polars Date column"), parameter, data)
            if kind != "numpy" and not native_column:
                raise _own_error(TypeError("use fromdatetime64 for a NumPy datetime64 column"), parameter, data)
            if kind == "numpy" and not issubclass(type(data), np.ndarray):
                raise _own_error(TypeError("requires a NumPy datetime64 column"), parameter, data)
            source, multiplier = np.datetime_data(values.dtype)
            if not values.dtype.isnative:
                values = values.astype(values.dtype.newbyteorder("="))
            packed, selected, zone = _pddt_date_buffer(_pack_ticks(values), policy, kind,
                source, multiplier, unit, source_zone, target, entry, validity)
        else:
            if issubclass(type(values), (np.ndarray, pd.api.extensions.ExtensionArray)) and values.dtype.kind not in (("O", "U") if kind == "iso" else ("O",)):
                raise _own_error(TypeError("requires actual date values, not this column dtype"), parameter, data)
            packed, selected, zone = _pddt_date_objects(values, policy, kind, None, True, unit, target, entry)
    else:
        packed, selected, zone = _pddt_date_objects(data, policy, kind, count, False, unit, target, entry)
    values = _date_ticks(packed, selected)
    return _finish(cls, values, zone=zone, name=source_name if name is None else name)

def _from_calendar(cls, components, kind, size, tz, unit, name, ambiguous, nonexistent, entry):
    unit = _unit(unit, optional=True)
    count = None if size is None else _size(size, entry)
    policy = _policies(ambiguous, nonexistent)
    target = None if tz is None else _timezone(tz, "tz")
    prepared, source_name = [], None
    for parameter, value in components:
        column, candidate_name = _integer_component(value, entry, parameter)
        prepared.append(column)
        if source_name is None:
            source_name = candidate_name
    first, *remaining = prepared
    second = remaining[0] if remaining else None
    third = remaining[1] if len(remaining) > 1 else None
    packed, selected, zone = _pddt_calendar(first, policy, kind, second, third,
        count, unit, target, entry)
    return _new_factory_index(cls, packed, selected, zone, source_name if name is None else name)

_UNSET = object()

def _transformed(self, kind, specifications, entry, policy=None, target=None, replace_zone=False):
    length = len(self)
    components = [_component(value, length, entry, name, optional, names, low, high)
        for value, name, optional, names, low, high in specifications]
    packed, selected, zone, changed = _pddt_transform(_pack_ticks(self.asi8),
        self.unit, self.tz, kind, components, entry, policy, target, replace_zone)
    if not changed:
        return self
    values = _date_ticks(packed, selected)
    cls = type(self)
    if _ARRAY_HAS_FREQ and cls is _public.Pddt and zone is None:
        freq = self.freq
        if freq is None:
            # The immutable Rust buffer already contains the final naive ticks.
            try:
                return pd.DatetimeIndex.__new__(_public.Pddt, values, name=self.name, copy=False)
            except Exception as error:
                raise _external_error(error)
        array = _date_array(values, None)
    else:
        array = _date_array(values, zone)
        freq = self.freq
    validated_freq = _range_attach_frequency(array, freq)
    return _finish(cls, array, name=self.name, freq=validated_freq)

def _fields(self, values, entry, strict=False, tzinfo=_UNSET, ambiguous="raise", nonexistent="raise"):
    names = ("year", "month", "day", "hour", "minute", "second", "microsecond", "nanosecond")
    lows = (None, 1, 1, 0, 0, 0, 0, 0)
    highs = (None, 12, 31, 23, 59, 59, 999999, 999)
    specifications = [(v, n, True, 0, low, high) for v, n, low, high in zip(values, names, lows, highs)]
    policy = _policies(ambiguous, nonexistent) if strict else None
    target = _timezone(tzinfo, "tzinfo") if tzinfo is not _UNSET and tzinfo is not None else None
    return _transformed(self, "replace" if strict else "adjust", specifications,
        entry, policy, target, tzinfo is not _UNSET)

def _moved(self, kind, offset, selection, day, entry):
    specifications: list[tuple[object, str, bool, int, int | None, int | None]] = [(offset, "offset", False, 0, None, None)]
    if kind in ("year", "quarter"):
        specifications.extend(((selection, "month", True, 1 if kind == "year" else 0, 1, 12 if kind == "year" else 3),
            (day, "day", True, 0, 1, 31)))
    elif kind == "month":
        specifications.append((day, "day", True, 0, 1, 31))
    elif kind == "weekday":
        specifications.append((selection, "weekday", True, 2, 0, 6))
    return _transformed(self, kind, specifications, entry)

def _incremented(self, values, entry, subtract):
    names = ("years", "quarters", "months", "weeks", "days", "hours", "minutes", "seconds", "milliseconds", "microseconds", "nanoseconds")
    specifications = [(v, n, False, 0, None, None) for v, n in zip(values, names)]
    return _transformed(self, "sub" if subtract else "add", specifications, entry)

def _binary(self, other, subtract=False, reflected=False):
    # pandas Series/DataFrame own their full alignment/column dispatch.
    pl = loaded_polars()
    if issubclass(type(other), (pd.Series, pd.DataFrame)):
        return NotImplemented
    source, source_zone, _, _, validity = (other, None, None, None, None)
    column = issubclass(type(other), (list, tuple, dict, set, frozenset, np.ndarray,
        pd.Index, pd.api.extensions.ExtensionArray))
    if pl is not None:
        column = column or issubclass(type(other), (pl.Series, pl.DataFrame, pl.LazyFrame))
    native = None
    if column:
        if pl is not None and issubclass(type(other), pl.Series) and other.dtype.base_type()==pl.Duration:
            # Snapshot one native owner before reading either its physical
            # duration bits or its independent missing mask. MIN is a valid
            # Polars span; only the eventual date target reserves that value.
            duration = _plain_series(other)
            validity = _polars_null_bytes(duration)
            source = duration.to_numpy()
        else:
            source, source_zone, _, _, validity = _outer(other, "other")
        if issubclass(type(source), pd.arrays.TimedeltaArray):
            spans = cast("_PandasTicks", source)
            source = spans.asi8.view(f"timedelta64[{spans.unit}]")
        if issubclass(type(source), np.ndarray) and source.dtype.kind in ("M", "m"):
            unit, multiplier = np.datetime_data(source.dtype)
            if not source.dtype.isnative:
                source = source.astype(source.dtype.newbyteorder("="))
            native = (_pack_ticks(source), source.dtype.kind, unit, multiplier, source_zone, validity)
        elif issubclass(type(source), (np.ndarray, pd.api.extensions.ExtensionArray)) and source.dtype.kind not in ("O",):
            parent = pd.DatetimeIndex.__sub__ if subtract else pd.DatetimeIndex.__radd__ if reflected else pd.DatetimeIndex.__add__
            try:
                return parent(self, other)
            except Exception as error:
                raise _external_error(error)
    entry = "Pddt.__sub__" if subtract else "Pddt.__radd__" if reflected else "Pddt.__add__"
    if native is None:
        operand = _pddt_operand(source, column, len(self), entry, subtract, reflected)
    else:
        operand = _pddt_operand(source, column, len(self), entry, subtract, reflected, *native)
    if operand is None:
        if issubclass(type(other), (Delta, timedelta)):
            return NotImplemented
        parent = pd.DatetimeIndex.__sub__ if subtract else pd.DatetimeIndex.__radd__ if reflected else pd.DatetimeIndex.__add__
        try:
            return parent(self, other)
        except Exception as error:
            raise _external_error(error)
    if operand.date and not subtract:
        return NotImplemented
    packed, unit, duration, changed = _pddt_binary(_pack_ticks(self.asi8),
        self.unit, self.tz, operand, subtract, entry)
    if duration:
        return pd.TimedeltaIndex(_duration_ticks(packed, unit), name=self.name)
    if not changed:
        return self
    values = _date_ticks(packed, unit)
    zone = self.tz
    if (type(self) is _public.Pddt and type(other) is Delta and zone is None
            and type(_index_array(self)) is pd.arrays.DatetimeArray and self.freq is None):
        return _finish(_public.Pddt, values, name=self.name)
    array = _date_array(values, zone)
    validated_freq = _range_attach_frequency(array, self.freq)
    return _finish(type(self), array, name=self.name, freq=validated_freq)

@overload
def _period(self: _PddtT, unit: str, mode: int, query: Literal[False], entry: str) -> _PddtT: ...

@overload
def _period(self: object, unit: str, mode: int, query: Literal[True], entry: str) -> pd.Index: ...

def _period(self, unit, mode, query, entry):
    if not is_text(unit):
        raise _own_error(TypeError("must be a period string or a supported stored name"), "unit", unit)
    packed, changed = _pddt_period(_pack_ticks(self.asi8), self.unit, self.tz,
        unit, mode, query, entry)
    if query:
        return pd.Index(_boolean_ticks(packed),name=entry.rsplit(".",1)[-1])
    return _finish_period_values(self, packed) if changed else self

def _finish_period_values(self, packed):
    values = _date_ticks(packed, self.unit)
    zone = self.tz
    cls = type(self)
    if cls is _public.Pddt and zone is None:
        freq = self.freq
        if freq is None:
            return _wrap(_public.Pddt, values, name=self.name)
        array = _date_array(values, zone)
    else:
        array = _date_array(values, zone)
        freq = self.freq
    validated_freq = _range_attach_frequency(array, freq)
    return _finish(cls, array, name=self.name, freq=validated_freq)

def _rounded(self, freq, mode, entry):
    step=_rounding_step(freq)
    packed,changed=_pddt_round(_pack_ticks(self.asi8),self.unit,self.tz,step,mode,entry)
    return _finish_period_values(self, packed) if changed else self

@overload
def _calendar_query(self: object, code: Literal[200], entry: str, target: object = _UNSET, parameter: str | None = None, names: int = 0) -> pd.Index: ...

@overload
def _calendar_query(self: object, code: Literal[201], entry: str, target: object = _UNSET, parameter: str | None = None, names: int = 0) -> pd.DataFrame: ...

@overload
def _calendar_query(self: object, code: int, entry: str, target: object = _UNSET, parameter: str | None = None, names: int = 0) -> pd.Index | pd.DataFrame: ...

def _calendar_query(self, code, entry, target=_UNSET, parameter=None, names=0):
    prepared=None if target is _UNSET else _component(target,len(self),entry,parameter,False,names)
    # Copy at most one cache line for an exact tiny ndarray; its complete
    # immutable-buffer proof costs more than this snapshot. Read the actual
    # source once; ndarray subclasses and larger columns keep the old protocol.
    data=self.asi8
    source=_pack_ticks(data) if type(data) is np.ndarray and data.size<=8 else _pddt_data(data)
    unit=self.unit
    packed,mask=_pddt_query(source,unit,self.tz,code,entry,prepared)
    if type(packed) is bytearray:
        return pd.Index(_read_ticks(packed, "int32"),name=self.name)
    if 100<=code<200:
        return pd.Index(_boolean_ticks(packed),name=entry.rsplit(".",1)[-1])
    values=_int_ticks(packed)
    missing=None if mask is None else _boolean_ticks(mask)
    if code==201:
        values=values.reshape((-1,3))
        columns={}
        for i,name in enumerate(("year","week","day")):
            columns[name] = _native_integer_array(values[:, i], "int64" if i == 0 else "uint32", missing)
        return pd.DataFrame(columns, index=self, copy=False)
    if code==200:
        if missing is not None:
            values=values.astype("float64");values[missing]=np.nan
        elif (unit!="s" if type(unit) is str else str.__eq__(unit,"s") is False) or len(values)==0 or (values.min()>=-2**31 and values.max()<2**31):
            # All signed64 ms/us/ns dates have years inside int32; only second
            # storage needs actual range reductions. The missing branch above
            # still chooses standard float64/NaN results.
            values=values.astype("int32")
        return pd.Index(values,name=self.name)
    array = _native_integer_array(values, "int64", missing)
    return pd.Index(array,name=entry.rsplit(".",1)[-1])

def _difference(self,dtobj,unit,absolute,inclusive):
    pl = loaded_polars()
    entry="Pddt.diff"
    absolute=_boolean(absolute,entry,"absolute")
    for name,value in (("unit",unit),("inclusive",inclusive)):
        if not issubclass(type(value), str):
            raise _own_error(TypeError("must be a string"),name,value)
    source=_pack_ticks(self.asi8)
    known=issubclass(type(dtobj), (list,tuple,dict,set,frozenset,np.ndarray,pd.Series,pd.Index,pd.api.extensions.ExtensionArray))
    if pl is not None:
        known=known or issubclass(type(dtobj), (pl.Series,pl.DataFrame,pl.LazyFrame))
    values,zone=(dtobj,None)
    metadata: _DiffLayout = {}
    if (
        type(dtobj) is _public.Pddt
        and type(other := _index_array(dtobj)) is pd.arrays.DatetimeArray
        and other.tz is None
        and type(_array_storage(other)) is np.ndarray
    ):
        # The original role is a same-unit NumPy view of these exact ticks.
        metadata = {"buffer":_pack_ticks(cast("_PandasDateTicks", other).asi8), "storage":"M", "date_unit":other.unit, "multiplier":1}
    elif known:
        try:
            prepared=_outer(dtobj,"dtobj")
            values,zone,_,_,validity=prepared
        except Exception as error:
            _raise_argument_context(error,entry,"dtobj",dtobj)
        if issubclass(type(values), np.ndarray) and values.dtype.kind=="M":
            date_unit,multiplier=np.datetime_data(values.dtype)
            if not values.dtype.isnative:
                values=values.astype(values.dtype.newbyteorder("="))
            metadata={"buffer":_pack_ticks(values),"storage":"M","date_unit":date_unit,"multiplier":multiplier,"target_zone":zone,"target_mask":validity}
        else:
            values,_,_,native=_numeric_values(prepared,dtobj,"dtobj",True)
            if native is not None:
                buffer,storage,mask=native
                metadata={"buffer":buffer,"storage":storage,"target_mask":mask}
    packed,mask=_pddt_diff(source,self.unit,self.tz is not None,values,known,unit,absolute,inclusive,**metadata)
    values=_int_ticks(packed)
    if mask is not None:
        values = _native_integer_array(values, "int64", _boolean_ticks(mask))
    return pd.Index(values,name="diff")

_TM_KEYS=("tm_year","tm_mon","tm_mday","tm_hour","tm_min","tm_sec","tm_wday","tm_yday","tm_isdst")

_TM_DTYPES=("int64","int8","int8","int8","int8","int8","int8","int16","int8")

def _native_integer_array(values, dtype, missing):
    """Use the final dtype and one writable, private mask for each output."""
    data = np.array(values, dtype=dtype, copy=True, order="C")
    validity = np.zeros(data.size, dtype="bool") if missing is None else missing.copy()
    return pd.arrays.IntegerArray(data, validity, copy=False)

def _numeric_export(self,kind,entry,utc=False):
    packed,mask=_pddt_export(_pack_ticks(self.asi8),self.unit,self.tz,kind,entry,utc)
    values=_read_ticks(packed, "float64" if kind in (0,3) else "int64")
    missing=None if mask is None else _boolean_ticks(mask)
    if kind>=4:
        values=values.reshape((-1,9))
        columns={}
        for i,(name,dtype) in enumerate(zip(_TM_KEYS,_TM_DTYPES)):
            columns[name] = _native_integer_array(values[:, i], dtype, missing)
        return pd.DataFrame(columns, index=pd.RangeIndex(len(self)), copy=False)
    name=("seconds","microseconds","ordinal","timestamp")[kind]
    if kind not in (0,3):
        values = _native_integer_array(values, "int64", missing)
    return pd.Index(values,name=name)

@overload
def _object_export(self: object, kind: Literal[0, 1, 2, 3], entry: str, option: object = None, timespec: object = None) -> np.ndarray: ...

@overload
def _object_export(self: object, kind: Literal[4, 5, 6, 7, 8], entry: str, option: object = None, timespec: object = None) -> pd.Index: ...

def _object_export(self,kind,entry,option=None,timespec=None):
    values=_pddt_objects(_pack_ticks(self.asi8),self.unit,self.tz,kind,entry,Pydt if kind==0 else None,option,timespec)
    if kind<=3:
        return np.asarray(values,dtype=object)
    return pd.Index(values,dtype=object if kind==4 else None,name="tzname" if kind==4 else self.name)
