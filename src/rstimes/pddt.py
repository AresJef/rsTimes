"""Build and adjust a date index for pandas with explicit time units and shared calendar rules."""

from __future__ import annotations

from ._core import opcodes as _op
import datetime as _dt
from datetime import timezone
from types import NotImplementedType
from typing import (
    TYPE_CHECKING, Generic, Literal, Self, SupportsIndex, TypeVar,
    cast,
)

from zoneinfo import ZoneInfo, available_timezones

import numpy as np
from ._core.optional import require_pandas, loaded_polars, configure_pandas, warn_pandas_version
from .errors import _own_error, _external_error, _raise_argument_context

if TYPE_CHECKING:
    from collections.abc import Hashable, Iterable
    import pandas as pd
else:
    from collections import abc as _abc

    Hashable = _abc.Hashable
    Iterable = _abc.Iterable
    pd = require_pandas()
warn_pandas_version(pd)
configure_pandas(pd)

from ._native import (
    _DATE_RANGE_INCLUSIVE,
    _pddt_result_type,
    _pddt_rescale,
    _pddt_register,
    _pddt_timezone,
    _integer_arg,
    _pddt_combine,
    _pddt_strptime,
    _pddt_fsp,
    _pddt_snap,
    _pddt_range,
    _pddt_range_endpoints,
    _pddt_range_external,
)
from ._core.types import boolean as _boolean, is_text, known_length as _size
from ._core.formatting import prepare_format as _prepare_format
from ._pddt.range import (
    frequency as _range_frequency,
    attach_frequency as _range_attach_frequency,
    mature_units as _range_mature_units,
)
from ._pddt.buffer import (
    snapshot_ticks as _snapshot_ticks,
    restore_ticks as _restore_ticks,
    date_ticks as _date_ticks,
)
from ._pddt.compat import (
    _ARRAY_HAS_FREQ,
    _PREPARED_RANGE_ARRAY,
    index_array as _index_array,
    array_storage as _array_storage,
    register_index as _register_index,
)
from ._pddt.range import prepared_range_array as _range_prepared_array
from .parser import Configs
from ._pddt.state import capture as _capture_state, apply as _apply_state, recipe as _pickle_recipe, copy_value as _copy_value, reduce as _state_reduce, register as _register_state
from ._core.localization import resolve_timezone as _timezone, local_timezone as _local_timezone

from ._pddt.buffer import _wall_values
from ._pddt.compat import _convert_aware_index, _date_array, _finish, _finish_ticks, _wrap
from ._pddt.input import (
    _NAIVE_DATETIME_UNITS, _UNITS, _calendar_factory, _check_policies,
    _combine_part, _option, _outer, _policies, _prepare, _unit,
    _timezone_snapshot, _timezone_values as _utc_values,
)
from ._pddt.ops import (
    _strftime,
    _UNSET,
    _binary,
    _NUMERIC_SECONDS,
    _NUMERIC_MICROSECONDS,
    _NUMERIC_ORDINAL,
    _NUMERIC_TIMESTAMP,
    _NUMERIC_TIMEDF,
    _NUMERIC_UTC_TIMEDF,
    _OBJECT_DATETIME,
    _OBJECT_DATE,
    _OBJECT_TIME,
    _OBJECT_TIMETZ,
    _OBJECT_TZNAME,
    _OBJECT_ISOFORMAT,
    _OBJECT_CTIME,
    _OBJECT_MONTH_NAME,
    _OBJECT_WEEKDAY_NAME,
    _calendar_query,
    _difference,
    _fields,
    _finish_period_values,
    _from_dates,
    _from_numeric,
    _incremented,
    _moved,
    _new_factory_index,
    _now,
    _numeric_export,
    _object_export,
    _period,
    _rounded,
)

if TYPE_CHECKING:
    from numpy.typing import NDArray
    from polars import Series as _PolarsSeries
    from pandas._libs.missing import NAType as _NAType
    from pandas._libs.tslibs.nattype import NaTType as _NaTType

type _Unit = Literal["s", "ms", "us", "ns"]
type _DiffUnit = Literal["Y", "Q", "M", "W", "D", "h", "m", "min", "s", "ms", "us", "ns"]
type _Timespec = Literal[
    "auto", "hours", "h", "minutes", "m", "min", "seconds", "s",
    "milliseconds", "ms", "microseconds", "us", "nanoseconds", "ns",
]
type _BinaryNumber = SupportsIndex | float | np.float16 | np.float32 | np.float64
type _DateTickScalar = str | _dt.date | np.datetime64 | SupportsIndex | _Missing
type _RangeEndpoint = str | _dt.date | np.datetime64 | SupportsIndex | None
type _DateCollection = Iterable[_DateTickScalar] | _Column
type _EpochDateScalar = str | _dt.date | np.datetime64 | _BinaryNumber
type _DiffScalar = _EpochDateScalar | _Missing
type _DiffInput = _DiffScalar | Iterable[_DiffScalar] | _Column
type _Boolean = bool | np.bool_
type _BoolCollection = Iterable[_Boolean] | _Column
type _Ambiguous = Literal["raise", "NaT", "infer"] | _Boolean | _BoolCollection
type _Nonexistent = Literal["raise", "NaT", "shift_forward", "shift_backward"] | _dt.timedelta
type _Missing = None | _NAType | _NaTType
type _Column = np.ndarray | pd.Series | pd.Index | pd.api.extensions.ExtensionArray | _PolarsSeries
type _IntegerInput = SupportsIndex | _Missing | Iterable[SupportsIndex | _Missing] | _Column
type _NumericInput = _BinaryNumber | _Missing | Iterable[_BinaryNumber | _Missing] | _Column
type _ActualDateInput = _dt.date | _Missing | Iterable[_dt.date | _Missing] | _Column
type _DatetimeInput = _dt.datetime | _Missing | Iterable[_dt.datetime | _Missing] | _Column
type _NumpyInput = np.datetime64 | _Missing | Iterable[np.datetime64 | _Missing] | _Column
type _IsoInput = str | _Missing | Iterable[str | _Missing] | _Column
type _CombineDate = _EpochDateScalar | _Missing | Iterable[_EpochDateScalar | _Missing] | _Column
type _TimeScalar = _dt.time | _EpochDateScalar | _Missing
type _CombineTime = _TimeScalar | Iterable[_TimeScalar] | _Column
type _IntegerArgument = SupportsIndex | Iterable[SupportsIndex] | _Column
type _OptionalField = SupportsIndex | None | Iterable[SupportsIndex | None] | _Column
type _StoredSelection = SupportsIndex | str | None | Iterable[SupportsIndex | str | None] | _Column


_STORAGE_FRACTION_DIGITS = {"s": 0, "ms": 3, "us": 6, "ns": 9}

if TYPE_CHECKING:
    from ._backend_types import _PandasDateTicks


_pddt_register(pd.NA, pd.NaT, _timezone)


def _restore_pddt_copy(cls,array,name,freq):
    if not isinstance(cls,type) or not issubclass(cls,Pddt):
        raise _own_error(TypeError("class must be Pddt or its subclass"),"state.class",cls)
    if not isinstance(array,pd.arrays.DatetimeArray):
        raise _own_error(TypeError("must be a DatetimeArray"),"state.data",array)
    # Base construction deliberately bypasses business __new__/__init__ during restore.
    if _ARRAY_HAS_FREQ:
        # Retain the original direct restore on pandas2/3.0. The array already
        # has the correct dtype/tz; no conversion or extra wrapper is needed.
        try:
            return pd.DatetimeIndex.__new__(cls,array,name=name,freq=freq,copy=False)
        except Exception as error:
            raise _external_error(error)
    return _wrap(cls,array,name=name,freq=freq)


def _restore_pddt(cls,marker,version,data,unit,tz,name,freq):
    entry="Pddt restore"
    try:
        if type(marker) is not str or marker!="rstimes.pddt":
            raise _own_error(ValueError("unsupported state marker; only the new Pddt format is accepted"),"state.marker",marker)
        if type(version) is not int:
            raise _own_error(TypeError("must be an exact int"),"state.version",version)
        if version!=1:
            raise _own_error(ValueError("unsupported Pddt state version"),"state.version",version)
        if not isinstance(cls,type) or not issubclass(cls,Pddt):
            raise _own_error(TypeError("class must be Pddt or its subclass"),"state.class",cls)
        if type(data) is not bytes:
            raise _own_error(TypeError("must be immutable date bytes"),"state.data",data)
        if len(data)%8:
            raise _own_error(ValueError("date bytes must contain complete int64 ticks"),"state.data",data)
        unit=_unit(unit)
        zone=None if tz is None else _timezone(tz,"state.tz")
        values=_restore_ticks(data, unit)
        return _wrap(cls,values,zone=zone,name=name,freq=freq)
    except Exception as error:
        _raise_argument_context(error,entry,"state",None)


class Pddt(pd.DatetimeIndex):
    """A pandas DatetimeIndex subclass with explicit s/ms/us/ns units and shared calendar rules."""

    if TYPE_CHECKING:
        # Actual inherited pandas storage, intentionally omitted by pandas-stubs.
        # These declarations create no runtime descriptors or replacement data.
        _data: _PandasDateTicks

        @property
        def asi8(self) -> NDArray[np.int64]:
            """Read integer ticks in the index's current unit."""
            ...

    def __new__(
        cls,
        data: _DateCollection,
        *,
        unit: _Unit | None=None,
        name: Hashable | None=None,
        copy: _Boolean=False,
        freq: object=None,
        tz: _dt.tzinfo | str | None=None,
        default: _EpochDateScalar | None=None,
        yearfirst: _Boolean | None=None,
        dayfirst: _Boolean | None=None,
        isoformat: _Boolean=True,
        strict: _Boolean=False,
        cfg: Configs | None=None,
        ambiguous: _Ambiguous='raise',
        nonexistent: _Nonexistent='raise',
    ) -> Self:
        """Build a Pddt date index with locked s/ms/us/ns unit and shared Rust calendar rules."""
        try:
            unit = _unit(unit, optional=True)
            copy = _boolean(copy, "Pddt", "copy")
            strict = _boolean(strict, "Pddt", "strict")
            isoformat = _boolean(isoformat, "Pddt", "isoformat")
            if yearfirst is not None:
                yearfirst = _boolean(yearfirst, "Pddt", "yearfirst")
            if dayfirst is not None:
                dayfirst = _boolean(dayfirst, "Pddt", "dayfirst")
            if cfg is not None and not issubclass(type(cfg), Configs):
                raise _own_error(TypeError("must be a Configs instance or None"), "cfg", cfg)
            policy = _policies(ambiguous, nonexistent)
            target = None if tz is None else _timezone(tz, "tz")
            input_type = type(data)
            if (input_type is np.ndarray and _PREPARED_RANGE_ARRAY is not None
                    and cls is Pddt and target is None and freq is None):
                native = cast(np.ndarray, data)
                dtype = native.dtype
                source_unit = _NAIVE_DATETIME_UNITS.get(dtype) if native.ndim == 1 else None
                if (source_unit is not None and dtype.metadata is None
                        and (unit is None or unit == source_unit)):
                    _check_policies(policy, len(native))
                    # The source is already in its final unit. Keep a separate
                    # ndarray header, with private ticks only for copy=True.
                    values = native.copy() if copy else native.view()
                    return _finish_ticks(cls, values, name=name)
            if input_type is pd.DatetimeIndex and cls is Pddt and target is None and freq is None and not copy:
                index = cast(pd.DatetimeIndex, data)
                array = _index_array(index)
                if (
                    type(array) is pd.arrays.DatetimeArray
                    and (
                        type(array_zone := array.tz) is ZoneInfo
                        or (array_zone is None and type(_array_storage(array)) is np.ndarray
                            and array.dtype in _NAIVE_DATETIME_UNITS)
                    )
                    and index.freq is None
                    and (unit is None or unit == array.unit)
                ):
                    source_name = index.name
                    selected_name = source_name if name is None else name
                    if ((source_name is None or type(source_name) is str)
                            and (selected_name is None or type(selected_name) is str)):
                        _check_policies(policy, len(array))
                        # Match the no-frequency ndarray exit's omitted freq.
                        # Passing None explicitly mutates the fresh array metadata.
                        try:
                            return cast("Self", pd.DatetimeIndex.__new__(cls, array.view(), name=selected_name, copy=False))
                        except Exception as error:
                            raise _external_error(error)
            values, zone, source_name = _prepare(data, unit, target, copy, default,
                yearfirst, dayfirst, isoformat, strict, cfg, policy, "Pddt")
            if name is None:
                name = source_name
            # Subclasses are already inside their constructor. The pandas
            # constructor also normalizes NumPy dtype metadata on this path.
            if cls is not Pddt or values.dtype.metadata is not None:
                return _wrap(cls, values, zone=zone, name=name, freq=freq)
            if freq is None:
                return cast("Self", _finish_ticks(cls, values, zone=zone, name=name))
            return cast("Self", _finish_ticks(cls, values, zone=zone, name=name, freq=freq))
        except Exception as error:
            _raise_argument_context(error, "Pddt", "arguments", None)

    @classmethod
    def parse(
        cls,
        data: _DateCollection,
        *,
        unit: _Unit | None=None,
        name: Hashable | None=None,
        copy: _Boolean=False,
        freq: object=None,
        tz: _dt.tzinfo | str | None=None,
        default: _EpochDateScalar | None=None,
        yearfirst: _Boolean | None=None,
        dayfirst: _Boolean | None=None,
        isoformat: _Boolean=True,
        strict: _Boolean=False,
        cfg: Configs | None=None,
        ambiguous: _Ambiguous='raise',
        nonexistent: _Nonexistent='raise',
    ) -> Self:
        """Parse a date collection using the same unit, NaT, and timezone rules as Pddt."""
        try:
            try:
                result = cls(data, unit=unit, name=name, copy=copy, freq=freq, tz=tz,
                    default=default, yearfirst=yearfirst, dayfirst=dayfirst,
                    isoformat=isoformat, strict=strict, cfg=cfg,
                    ambiguous=ambiguous, nonexistent=nonexistent)
            except Exception as error:
                if cls is not Pddt:
                    raise _external_error(error)
                raise
            if not _pddt_result_type(result, cls, Pddt):
                raise _own_error(TypeError("subclass construction must return the corresponding Pddt subclass"))
            return result
        except Exception as error:
            _raise_argument_context(error, "Pddt.parse", "arguments", None)


    def as_unit(self, unit: _Unit, round_ok: _Boolean=True) -> Self:
        """Convert an existing Pddt to another locked unit without reinterpreting raw ticks."""
        try:
            if type(unit) is not str or unit not in _UNITS:
                unit = _unit(unit)
            if type(round_ok) is not bool:
                round_ok = _boolean(round_ok, "Pddt.as_unit", "round_ok")
            array = _index_array(self)
            source_unit = array.unit
            if unit == source_unit:
                return self
            packed = _pddt_rescale(_snapshot_ticks(array.asi8, native_fallback=True), source_unit, unit,
                                  round_ok, "Pddt.as_unit")
            values = _date_ticks(packed, unit)
            return _finish_ticks(type(self), values, zone=array.tz, name=self.name)
        except Exception as error:
            _raise_argument_context(error, "Pddt.as_unit", "arguments", None)


    @property
    def tzinfo(self) -> _dt.tzinfo | None:
        """The timezone shared by this column, or None for naive dates."""
        return _index_array(self).tz

    @property
    def tz_available(self) -> set[str]:
        """The region names available to ZoneInfo on this system."""
        try:
            return available_timezones()
        except Exception as error:
            _raise_argument_context(_external_error(error), "Pddt.tz_available", "arguments", None)

    def is_utc(self) -> bool:
        """Return whether this column uses datetime.timezone.utc."""
        return _index_array(self).tz is timezone.utc

    def is_local(self) -> bool:
        """Return whether the column uses the cached process-local timezone."""
        try:
            zone = _index_array(self).tz
        except Exception as error:
            _raise_argument_context(_external_error(error), "Pddt.is_local", "arguments", None)
        try:
            return zone is not None and zone is _local_timezone()
        except Exception as error:
            _raise_argument_context(error, "Pddt.is_local", "arguments", None)

    def tz_convert(self, tz: _dt.tzinfo | str | None) -> Self:  # pyright: ignore[reportIncompatibleMethodOverride] -- TY011; see tests/typing/pyright_exceptions.json.
        """Convert aware dates to another timezone, preserving actual instants."""
        try:
            array = _index_array(self)
            source = array.tz
            if source is None:
                raise _own_error(ValueError("source is naive; attach its timezone with tz_localize first"))
            target = None if tz is None else _timezone(tz, "tz")
            if target is source:
                return self
            converted = _convert_aware_index(self, array, target)
            if converted is not None:
                return cast("Self", converted)
            snapshot = _timezone_snapshot(array)
            return _finish_ticks(type(self), _utc_values(array, snapshot), zone=target, name=self.name)
        except Exception as error:
            _raise_argument_context(error, "Pddt.tz_convert", "arguments", None)

    def tz_localize(  # pyright: ignore[reportIncompatibleMethodOverride] -- TY012; see tests/typing/pyright_exceptions.json.
        self,
        tz: _dt.tzinfo | str | None,
        ambiguous: _Ambiguous='raise',
        nonexistent: _Nonexistent='raise',
    ) -> Self:
        """Interpret naive clocks in a region, or remove a zone without moving them."""
        try:
            policy = _policies(ambiguous, nonexistent)
            array = _index_array(self)
            _check_policies(policy, len(array))
            target = None if tz is None else _timezone(tz, "tz")
            source = array.tz
            if source is not None and target is not None:
                raise _own_error(ValueError("source already has a timezone; use tz_convert to preserve its instants"))
            if source is None and target is None:
                return self
            snapshot = _timezone_snapshot(array)
            values = _utc_values(array, snapshot)
            unit = np.datetime_data(values.dtype)[0]
            if target is timezone.utc:
                if snapshot is None:
                    from ._native import _PddtTicks

                    # Only a native TickSpan proves the original slice is safe.
                    captured = _snapshot_ticks(values)
                    if type(captured) is not _PddtTicks:
                        values = _date_ticks(captured, unit)
            else:
                packed = _pddt_timezone(values, unit, policy, target, source, "Pddt.tz_localize")
                values = _date_ticks(packed, unit)
            return _finish_ticks(type(self), values, zone=target, name=self.name)
        except Exception as error:
            _raise_argument_context(error, "Pddt.tz_localize", "arguments", None)

    def astimezone(
        self,
        tz: _dt.tzinfo | str | None=None,
        *,
        ambiguous: _Ambiguous='raise',
        nonexistent: _Nonexistent='raise',
    ) -> Self:
        """Convert to a zone; a naive source is first interpreted in local time."""
        try:
            policy = _policies(ambiguous, nonexistent)
            array = _index_array(self)
            _check_policies(policy, len(array))
            target = _local_timezone() if tz is None else _timezone(tz, "tz")
            source = array.tz
            if source is target:
                return self
            converted = _convert_aware_index(self, array, target)
            if converted is not None:
                return cast("Self", converted)
            snapshot = _timezone_snapshot(array)
            values = _utc_values(array, snapshot)
            if source is None:
                unit = np.datetime_data(values.dtype)[0]
                packed = _pddt_timezone(values, unit, policy, _local_timezone(), None, "Pddt.astimezone")
                values = _date_ticks(packed, unit)
            return _finish_ticks(type(self), values, zone=target, name=self.name)
        except Exception as error:
            _raise_argument_context(error, "Pddt.astimezone", "arguments", None)

    def tz_switch(
        self,
        targ_tz: _dt.tzinfo | str | None,
        base_tz: _dt.tzinfo | str | None=None,
        naive: _Boolean=False,
        *,
        ambiguous: _Ambiguous='raise',
        nonexistent: _Nonexistent='raise',
    ) -> Self:
        """Convert between zones, optionally keeping the final clock without a zone."""
        try:
            naive = _boolean(naive, "Pddt.tz_switch", "naive")
            policy = _policies(ambiguous, nonexistent)
            array = _index_array(self)
            _check_policies(policy, len(array))
            if targ_tz is None:
                source = array.tz
                if source is None:
                    return self
                snapshot = _timezone_snapshot(array)
                values = _utc_values(array, snapshot)
                unit = np.datetime_data(values.dtype)[0]
                packed = _pddt_timezone(values, unit, policy, None, source, "Pddt.tz_switch")
                values = _date_ticks(packed, unit)
                return _finish_ticks(type(self), values, name=self.name)
            target = _timezone(targ_tz, "targ_tz")
            if not naive:
                converted = _convert_aware_index(self, array, target)
                if converted is not None:
                    return cast("Self", converted)
            # For an explicit target, storage errors precede base_tz validation.
            snapshot = _timezone_snapshot(array)
            values = _utc_values(array, snapshot)
            base = None
            source = array.tz
            if source is None:
                if base_tz is None:
                    raise _own_error(ValueError("naive dates need base_tz, for example tz_switch('UTC', base_tz='Asia/Shanghai')"), "base_tz", base_tz)
                base = _timezone(base_tz, "base_tz")
            if base is not None or naive:
                unit = np.datetime_data(values.dtype)[0]
                packed = _pddt_timezone(values, unit, policy, base,
                    target if naive else None, "Pddt.tz_switch")
                values = _date_ticks(packed, unit)
            return _finish_ticks(type(self), values, zone=None if naive else target, name=self.name)
        except Exception as error:
            _raise_argument_context(error, "Pddt.tz_switch", "arguments", None)


    @classmethod
    def now(
        cls,
        size: SupportsIndex,
        *,
        tz: _dt.tzinfo | str | None=None,
        unit: _Unit | None=None,
        name: Hashable | None=None,
    ) -> Self:
        """Repeat one current system time in this column's chosen resolution."""
        try:
            return _now(cls, size, tz, unit, name, "now")
        except Exception as error:
            _raise_argument_context(error, "Pddt.now", "arguments", None)

    @classmethod
    def today(cls, size: SupportsIndex, *, unit: _Unit | None=None, name: Hashable | None=None) -> Self:
        """Repeat the complete current local time, as datetime.today does."""
        try:
            return _now(cls, size, None, unit, name, "today")
        except Exception as error:
            _raise_argument_context(error, "Pddt.today", "arguments", None)

    @classmethod
    def utcnow(cls, size: SupportsIndex, *, unit: _Unit | None=None, name: Hashable | None=None) -> Self:
        """Repeat one current actual time with datetime.timezone.utc."""
        try:
            return _now(cls, size, timezone.utc, unit, name, "utcnow")
        except Exception as error:
            _raise_argument_context(error, "Pddt.utcnow", "arguments", None)


    @classmethod
    def fromseconds(
        cls,
        seconds: _NumericInput,
        *,
        size: SupportsIndex | None=None,
        tz: _dt.tzinfo | str | None=None,
        unit: _Unit | None=None,
        name: Hashable | None=None,
        ambiguous: _Ambiguous='raise',
        nonexistent: _Nonexistent='raise',
    ) -> Self:
        """Build dates from seconds on the naive epoch clock, optionally attaching tz."""
        try:
            return _from_numeric(cls, seconds, size, tz, unit, name, ambiguous,
                nonexistent, "seconds", "Pddt.fromseconds", "seconds")
        except Exception as error:
            _raise_argument_context(error, "Pddt.fromseconds", "arguments", None)

    @classmethod
    def frommicroseconds(
        cls,
        us: _IntegerInput,
        *,
        size: SupportsIndex | None=None,
        tz: _dt.tzinfo | str | None=None,
        unit: _Unit | None=None,
        name: Hashable | None=None,
        ambiguous: _Ambiguous='raise',
        nonexistent: _Nonexistent='raise',
    ) -> Self:
        """Build dates from integer microseconds on the naive epoch clock."""
        try:
            return _from_numeric(cls, us, size, tz, unit, name, ambiguous,
                nonexistent, "us", "Pddt.frommicroseconds", "us")
        except Exception as error:
            _raise_argument_context(error, "Pddt.frommicroseconds", "arguments", None)

    @classmethod
    def fromtimestamp(
        cls,
        ts: _NumericInput,
        *,
        size: SupportsIndex | None=None,
        tz: _dt.tzinfo | str | None=None,
        unit: _Unit | None=None,
        name: Hashable | None=None,
    ) -> Self:
        """Build from real UTC epoch seconds, converting to a zone or local naive time."""
        try:
            return _from_numeric(cls, ts, size, tz, unit, name, "raise",
                "raise", "timestamp", "Pddt.fromtimestamp", "ts")
        except Exception as error:
            _raise_argument_context(error, "Pddt.fromtimestamp", "arguments", None)

    @classmethod
    def utcfromtimestamp(
        cls,
        ts: _NumericInput,
        *,
        size: SupportsIndex | None=None,
        unit: _Unit | None=None,
        name: Hashable | None=None,
    ) -> Self:
        """Build aware UTC dates from real POSIX seconds."""
        try:
            return _from_numeric(cls, ts, size, timezone.utc, unit, name, "raise",
                "raise", "timestamp", "Pddt.utcfromtimestamp", "ts")
        except Exception as error:
            _raise_argument_context(error, "Pddt.utcfromtimestamp", "arguments", None)

    @classmethod
    def fromdate(
        cls,
        dt: _ActualDateInput,
        *,
        size: SupportsIndex | None=None,
        tz: _dt.tzinfo | str | None=None,
        unit: _Unit | None=None,
        name: Hashable | None=None,
        ambiguous: _Ambiguous='raise',
        nonexistent: _Nonexistent='raise',
    ) -> Self:
        """Take the year, month and day from real date values."""
        try:
            return _from_dates(cls, dt, size, tz, unit, name, ambiguous,
                nonexistent, "date", "Pddt.fromdate")
        except Exception as error:
            _raise_argument_context(error, "Pddt.fromdate", "arguments", None)

    @classmethod
    def fromdatetime(
        cls,
        dt: _DatetimeInput,
        *,
        size: SupportsIndex | None=None,
        tz: _dt.tzinfo | str | None=None,
        unit: _Unit | None=None,
        name: Hashable | None=None,
        ambiguous: _Ambiguous='raise',
        nonexistent: _Nonexistent='raise',
    ) -> Self:
        """Keep local fields from real datetime values."""
        try:
            return _from_dates(cls, dt, size, tz, unit, name, ambiguous,
                nonexistent, "datetime", "Pddt.fromdatetime")
        except Exception as error:
            _raise_argument_context(error, "Pddt.fromdatetime", "arguments", None)

    @classmethod
    def fromdatetime64(
        cls,
        dt64: _NumpyInput,
        *,
        size: SupportsIndex | None=None,
        tz: _dt.tzinfo | str | None=None,
        unit: _Unit | None=None,
        name: Hashable | None=None,
        ambiguous: _Ambiguous='raise',
        nonexistent: _Nonexistent='raise',
    ) -> Self:
        """Decode real NumPy datetime64 values and their native units."""
        try:
            return _from_dates(cls, dt64, size, tz, unit, name, ambiguous,
                nonexistent, "numpy", "Pddt.fromdatetime64")
        except Exception as error:
            _raise_argument_context(error, "Pddt.fromdatetime64", "arguments", None)

    @classmethod
    def fromordinal(
        cls,
        ordinal: _IntegerInput,
        *,
        size: SupportsIndex | None=None,
        tz: _dt.tzinfo | str | None=None,
        unit: _Unit | None=None,
        name: Hashable | None=None,
        ambiguous: _Ambiguous='raise',
        nonexistent: _Nonexistent='raise',
    ) -> Self:
        """Build midnights from continuous Gregorian day numbers."""
        try:
            return _calendar_factory(cls, (ordinal,), "ordinal", size, tz, unit,
                name, ambiguous, nonexistent, "Pddt.fromordinal")
        except Exception as error:
            _raise_argument_context(error, "Pddt.fromordinal", "arguments", None)

    @classmethod
    def fromisocalendar(
        cls,
        year: _IntegerInput,
        week: _IntegerInput,
        weekday: _IntegerInput,
        *,
        size: SupportsIndex | None=None,
        tz: _dt.tzinfo | str | None=None,
        unit: _Unit | None=None,
        name: Hashable | None=None,
        ambiguous: _Ambiguous='raise',
        nonexistent: _Nonexistent='raise',
    ) -> Self:
        """Build midnights from ISO year, week and weekday."""
        try:
            return _calendar_factory(cls, (year, week, weekday), "iso", size, tz, unit,
                name, ambiguous, nonexistent, "Pddt.fromisocalendar")
        except Exception as error:
            _raise_argument_context(error, "Pddt.fromisocalendar", "arguments", None)

    @classmethod
    def fromdayofyear(
        cls,
        year: _IntegerInput,
        doy: _IntegerInput,
        *,
        size: SupportsIndex | None=None,
        tz: _dt.tzinfo | str | None=None,
        unit: _Unit | None=None,
        name: Hashable | None=None,
        ambiguous: _Ambiguous='raise',
        nonexistent: _Nonexistent='raise',
    ) -> Self:
        """Build midnights from year and day of year."""
        try:
            return _calendar_factory(cls, (year, doy), "doy", size, tz, unit,
                name, ambiguous, nonexistent, "Pddt.fromdayofyear")
        except Exception as error:
            _raise_argument_context(error, "Pddt.fromdayofyear", "arguments", None)

    @classmethod
    def fromisoformat(
        cls,
        dtstr: _IsoInput,
        *,
        size: SupportsIndex | None=None,
        tz: _dt.tzinfo | str | None=None,
        unit: _Unit | None=None,
        name: Hashable | None=None,
        ambiguous: _Ambiguous='raise',
        nonexistent: _Nonexistent='raise',
    ) -> Self:
        """Build from complete ISO text, without ordinary-text fallback."""
        try:
            return _from_dates(cls, dtstr, size, tz, unit, name, ambiguous,
                nonexistent, "iso", "Pddt.fromisoformat")
        except Exception as error:
            _raise_argument_context(error, "Pddt.fromisoformat", "arguments", None)

    @classmethod
    def combine(
        cls,
        date: _CombineDate=None,
        time: _CombineTime=None,
        *,
        size: SupportsIndex | None=None,
        tz: _dt.tzinfo | str | None=None,
        unit: _Unit | None=None,
        name: Hashable | None=None,
        ambiguous: _Ambiguous='raise',
        nonexistent: _Nonexistent='raise',
    ) -> Self:
        """Combine date fields with clocks, preserving real clock precision."""
        try:
            selected = _unit(unit, optional=True)
            policy = _policies(ambiguous, nonexistent)
            count = None if size is None else _size(size, "Pddt.combine")
            target = None if tz is None else _timezone(tz, "tz")
            dates, date_name = _combine_part(date, False)
            clocks, time_name = _combine_part(time, True)
            packed, selected, zone = _pddt_combine(dates, clocks, policy,
                _local_timezone, count, selected, target)
            if name is None:
                name = date_name if date_name is not None else time_name
            return _new_factory_index(cls, packed, selected, zone, name)
        except Exception as error:
            _raise_argument_context(error, "Pddt.combine", "arguments", None)

    @classmethod
    def strptime(
        cls,
        dtstr: _IsoInput,
        fmt: str,
        *,
        size: SupportsIndex | None=None,
        tz: _dt.tzinfo | str | None=None,
        unit: _Unit | None=None,
        name: Hashable | None=None,
        cfg: Configs | None=None,
        ambiguous: _Ambiguous='raise',
        nonexistent: _Nonexistent='raise',
    ) -> Self:
        """Read dates from a format using current Configs words and native fields."""
        try:
            selected = _unit(unit, optional=True)
            if cfg is not None and not issubclass(type(cfg), Configs):
                raise _own_error(TypeError("must be Configs or None"), "cfg", cfg)
            compiled = _prepare_format(fmt)
            policy = _policies(ambiguous, nonexistent)
            count = None if size is None else _size(size, "Pddt.strptime")
            target = None if tz is None else _timezone(tz, "tz")
            known = issubclass(type(dtstr), (list, tuple, dict, set, frozenset, np.ndarray,
                pd.Series, pd.Index, pd.api.extensions.ExtensionArray))
            pl = loaded_polars()
            if pl is not None:
                known = known or issubclass(type(dtstr), (pl.Series, pl.DataFrame, pl.LazyFrame))
            source_name = None
            if known:
                values, _, source_name, _, _ = _outer(dtstr, "dtstr")
                if issubclass(type(values), (np.ndarray, pd.api.extensions.ExtensionArray)) and values.dtype.kind not in ("O", "U"):
                    raise _own_error(TypeError("requires text values for the supplied format"), "dtstr", dtstr)
            else:
                values = dtstr
            packed, selected, zone = _pddt_strptime(values, compiled, policy, cfg,
                count, known, selected, target=target)
            return _finish_ticks(cls, _date_ticks(packed, selected),
                zone=zone, name=source_name if name is None else name)
        except Exception as error:
            _raise_argument_context(error, "Pddt.strptime", "arguments", None)


    @classmethod
    def date_range(
        cls,
        start: _RangeEndpoint=None,
        *,
        end: _RangeEndpoint=None,
        periods: SupportsIndex | None=None,
        freq: str | _dt.timedelta | pd.DateOffset | None=None,
        tz: _dt.tzinfo | str | None=None,
        normalize: _Boolean=False,
        inclusive: Literal['both', 'left', 'right', 'neither']='both',
        unit: _Unit | None=None,
        name: Hashable | None=None,
        default: _EpochDateScalar | None=None,
        yearfirst: _Boolean | None=None,
        dayfirst: _Boolean | None=None,
        isoformat: _Boolean=True,
        strict: _Boolean=False,
        cfg: Configs | None=None,
        ambiguous: _Ambiguous='raise',
        nonexistent: _Nonexistent='raise',
    ) -> Self:
        """Generate dates at a fixed duration or calendar frequency."""
        try:
            entry = "Pddt.date_range"
            unit = _unit(unit, optional=True)
            checked_inclusive = _option(inclusive, "inclusive", _DATE_RANGE_INCLUSIVE)
            normalize = _boolean(normalize, entry, "normalize")
            isoformat = _boolean(isoformat, entry, "isoformat")
            strict = _boolean(strict, entry, "strict")
            yearfirst = None if yearfirst is None else _boolean(yearfirst, entry, "yearfirst")
            dayfirst = None if dayfirst is None else _boolean(dayfirst, entry, "dayfirst")
            if cfg is not None and not issubclass(type(cfg), Configs):
                raise _own_error(TypeError("must be Configs or None"), "cfg", cfg)
            policy = _policies(ambiguous, nonexistent)
            if periods is not None:
                periods = _integer_arg(periods, entry, "periods")
                if periods < 0:
                    raise _own_error(ValueError("must be nonnegative"), "periods", periods)
            target = None if tz is None else _timezone(tz, "tz")
            if freq is None and (start is None or end is None or periods is None):
                freq = "D"
            plan, metadata, delegate = _range_frequency(freq)
            month_end_proved = False
            if delegate:
                if sum(x is not None for x in (start, end, periods)) != 2:
                    raise _own_error(ValueError("exactly two of start, end and periods are required with a frequency"))
                inputs = _pddt_range_endpoints(start, end, policy, unit, target,
                    normalize, default, yearfirst, dayfirst, isoformat, strict, cfg)
                # The mature executor receives already-decoded local coordinates.
                # Regional candidate choice remains in the shared Rust finalizer.
                start_tick, end_tick, carrier_unit = inputs.carrier()
                start_value = None if start_tick is None else pd.Timestamp(np.datetime64(start_tick, carrier_unit))
                end_value = None if end_tick is None else pd.Timestamp(np.datetime64(end_tick, carrier_unit))
                generation_unit,minimum_unit=_range_mature_units(metadata,inputs.unit,carrier_unit)
                try:
                    external = pd.date_range(start=start_value, end=end_value,  # pyright: ignore[reportCallIssue] -- TY004; see tests/typing/pyright_exceptions.json.
                        periods=periods, freq=metadata, unit=generation_unit, inclusive="both")
                except Exception as error:
                    raise _external_error(error)
                packed, selected, zone, left, right = _pddt_range_external(inputs,
                    _snapshot_ticks(external.asi8), external.unit, policy, checked_inclusive,
                    unit or minimum_unit, unit is None and minimum_unit is not None)
            else:
                packed, selected, zone, left, right, month_end_proved = _pddt_range(start, end, periods,
                    plan, policy, unit, target, checked_inclusive, normalize, default,
                    yearfirst, dayfirst, isoformat, strict, cfg)
            values = _date_ticks(packed, selected)
            if left or right:
                values = values[left:len(values)-right]
            if cls is Pddt and zone is None:
                if metadata is None:
                    return _finish_ticks(cls, values, name=name)
                if not delegate and start is not None and end is None and periods is not None:
                    prepared = _range_prepared_array(
                        values, metadata, freq, plan, selected,
                        normalize=normalize, trimmed=bool(left or right),
                        month_end_buffer=packed if month_end_proved else None,
                    )
                    if prepared is not None:
                        try:
                            return cast("Self", pd.DatetimeIndex.__new__(cls, prepared, name=name, copy=False))
                        except Exception as error:
                            raise _external_error(error)
            array = _date_array(values, zone)
            validated_freq = _range_attach_frequency(array, metadata, generated=True)
            if cls is Pddt and _ARRAY_HAS_FREQ and validated_freq is not None:
                # The same DatetimeArray holds the frequency validated above.
                try:
                    return cast("Self", pd.DatetimeIndex.__new__(cls, array, name=name, copy=False))
                except Exception as error:
                    raise _external_error(error)
            return cast("Self", _finish(cls, array, name=name, freq=validated_freq))
        except Exception as error:
            _raise_argument_context(error, "Pddt.date_range", "arguments", None)


    @property
    def pddt(self) -> _PddtNamespace[Self]:
        """Return the Pddt-only date-field accessor whose replace() preserves the Pddt subclass."""
        return _PddtNamespace(self)

    def to_datetime(
        self,
        year: _OptionalField=None,
        month: _OptionalField=None,
        day: _OptionalField=None,
        hour: _OptionalField=None,
        minute: _OptionalField=None,
        second: _OptionalField=None,
        microsecond: _OptionalField=None,
        nanosecond: _OptionalField=None,
    ) -> Self:
        """Select date and clock fields, fitting a legal day intent to month end."""
        try:
            return _fields(self, (year,month,day,hour,minute,second,microsecond,nanosecond), "Pddt.to_datetime")
        except Exception as error:
            _raise_argument_context(error, "Pddt.to_datetime", "arguments", None)

    def to_date(self, year: _OptionalField=None, month: _OptionalField=None, day: _OptionalField=None) -> Self:
        """Select calendar fields while keeping the clock and subsecond tail when that local time exists."""
        try:
            return _fields(self, (year,month,day,None,None,None,None,None), "Pddt.to_date")
        except Exception as error:
            _raise_argument_context(error, "Pddt.to_date", "arguments", None)

    def to_time(
        self,
        hour: _OptionalField=None,
        minute: _OptionalField=None,
        second: _OptionalField=None,
        microsecond: _OptionalField=None,
        nanosecond: _OptionalField=None,
    ) -> Self:
        """Select clock fields while retaining each calendar date."""
        try:
            return _fields(self, (None,None,None,hour,minute,second,microsecond,nanosecond), "Pddt.to_time")
        except Exception as error:
            _raise_argument_context(error, "Pddt.to_time", "arguments", None)

    def add(
        self,
        years: _IntegerArgument=0,
        quarters: _IntegerArgument=0,
        months: _IntegerArgument=0,
        weeks: _IntegerArgument=0,
        days: _IntegerArgument=0,
        hours: _IntegerArgument=0,
        minutes: _IntegerArgument=0,
        seconds: _IntegerArgument=0,
        milliseconds: _IntegerArgument=0,
        microseconds: _IntegerArgument=0,
        nanoseconds: _IntegerArgument=0,
    ) -> Self:
        """Add calendar and clock increments in one operation."""
        try:
            return _incremented(self, (years,quarters,months,weeks,days,hours,minutes,seconds,milliseconds,microseconds,nanoseconds), "Pddt.add", False)
        except Exception as error:
            _raise_argument_context(error, "Pddt.add", "arguments", None)

    def sub(
        self,
        years: _IntegerArgument=0,
        quarters: _IntegerArgument=0,
        months: _IntegerArgument=0,
        weeks: _IntegerArgument=0,
        days: _IntegerArgument=0,
        hours: _IntegerArgument=0,
        minutes: _IntegerArgument=0,
        seconds: _IntegerArgument=0,
        milliseconds: _IntegerArgument=0,
        microseconds: _IntegerArgument=0,
        nanoseconds: _IntegerArgument=0,
    ) -> Self:
        """Subtract calendar and clock increments in one operation."""
        try:
            return _incremented(self, (years,quarters,months,weeks,days,hours,minutes,seconds,milliseconds,microseconds,nanoseconds), "Pddt.sub", True)
        except Exception as error:
            _raise_argument_context(error, "Pddt.sub", "arguments", None)

    def to_year(self, offset: _IntegerArgument, month: _StoredSelection=None, day: _OptionalField=None) -> Self:
        """Move by calendar year periods and apply the optional field choice."""
        return _moved(self, 'year', offset, month, day, 'Pddt.to_year')

    def to_quarter(self, offset: _IntegerArgument, month: _OptionalField=None, day: _OptionalField=None) -> Self:
        """Move by calendar quarter periods and apply the optional field choice."""
        return _moved(self, 'quarter', offset, month, day, 'Pddt.to_quarter')

    def to_month(self, offset: _IntegerArgument, day: _OptionalField=None) -> Self:
        """Move by calendar month periods and apply the optional field choice."""
        return _moved(self, 'month', offset, None, day, 'Pddt.to_month')

    def to_weekday(self, offset: _IntegerArgument, weekday: _StoredSelection=None) -> Self:
        """Move by whole calendar weeks and optionally choose a weekday, keeping the time of day when it exists."""
        return _moved(self, 'weekday', offset, weekday, None, 'Pddt.to_weekday')

    def to_day(self, offset: _IntegerArgument) -> Self:
        """Move by whole calendar days, keeping the time of day when it exists."""
        return _moved(self, 'day', offset, None, None, 'Pddt.to_day')

    def to_curr_year(self, month: _StoredSelection=None, day: _OptionalField=None) -> Self:
        """Select fields in the current calendar year."""
        return _moved(self, 'year', 0, month, day, 'Pddt.to_curr_year')

    def to_prev_year(self, month: _StoredSelection=None, day: _OptionalField=None) -> Self:
        """Select fields in the previous calendar year."""
        return _moved(self, 'year', -1, month, day, 'Pddt.to_prev_year')

    def to_next_year(self, month: _StoredSelection=None, day: _OptionalField=None) -> Self:
        """Select fields in the next calendar year."""
        return _moved(self, 'year', 1, month, day, 'Pddt.to_next_year')

    def to_curr_quarter(self, month: _OptionalField=None, day: _OptionalField=None) -> Self:
        """Select fields in the current calendar quarter."""
        return _moved(self, 'quarter', 0, month, day, 'Pddt.to_curr_quarter')

    def to_prev_quarter(self, month: _OptionalField=None, day: _OptionalField=None) -> Self:
        """Select fields in the previous calendar quarter."""
        return _moved(self, 'quarter', -1, month, day, 'Pddt.to_prev_quarter')

    def to_next_quarter(self, month: _OptionalField=None, day: _OptionalField=None) -> Self:
        """Select fields in the next calendar quarter."""
        return _moved(self, 'quarter', 1, month, day, 'Pddt.to_next_quarter')

    def to_curr_month(self, day: _OptionalField=None) -> Self:
        """Select fields in the current calendar month."""
        return _moved(self, 'month', 0, None, day, 'Pddt.to_curr_month')

    def to_prev_month(self, day: _OptionalField=None) -> Self:
        """Select fields in the previous calendar month."""
        return _moved(self, 'month', -1, None, day, 'Pddt.to_prev_month')

    def to_next_month(self, day: _OptionalField=None) -> Self:
        """Select fields in the next calendar month."""
        return _moved(self, 'month', 1, None, day, 'Pddt.to_next_month')

    def to_curr_weekday(self, weekday: _StoredSelection=None) -> Self:
        """Select a weekday in the current calendar week and keep the time of day when it exists."""
        return _moved(self, 'weekday', 0, weekday, None, 'Pddt.to_curr_weekday')

    def to_prev_weekday(self, weekday: _StoredSelection=None) -> Self:
        """Select a weekday in the previous calendar week and keep the time of day when it exists."""
        return _moved(self, 'weekday', -1, weekday, None, 'Pddt.to_prev_weekday')

    def to_next_weekday(self, weekday: _StoredSelection=None) -> Self:
        """Select a weekday in the next calendar week and keep the time of day when it exists."""
        return _moved(self, 'weekday', 1, weekday, None, 'Pddt.to_next_weekday')

    def to_monday(self) -> Self:
        """Move to Monday of the current calendar week, keeping the time of day when it exists on the target day."""
        return _moved(self, 'weekday', 0, 0, None, 'Pddt.to_monday')

    def to_tuesday(self) -> Self:
        """Move to Tuesday of the current calendar week, keeping the time of day when it exists on the target day."""
        return _moved(self, 'weekday', 0, 1, None, 'Pddt.to_tuesday')

    def to_wednesday(self) -> Self:
        """Move to Wednesday of the current calendar week, keeping the time of day when it exists on the target day."""
        return _moved(self, 'weekday', 0, 2, None, 'Pddt.to_wednesday')

    def to_thursday(self) -> Self:
        """Move to Thursday of the current calendar week, keeping the time of day when it exists on the target day."""
        return _moved(self, 'weekday', 0, 3, None, 'Pddt.to_thursday')

    def to_friday(self) -> Self:
        """Move to Friday of the current calendar week, keeping the time of day when it exists on the target day."""
        return _moved(self, 'weekday', 0, 4, None, 'Pddt.to_friday')

    def to_saturday(self) -> Self:
        """Move to Saturday of the current calendar week, keeping the time of day when it exists on the target day."""
        return _moved(self, 'weekday', 0, 5, None, 'Pddt.to_saturday')

    def to_sunday(self) -> Self:
        """Move to Sunday of the current calendar week, keeping the time of day when it exists on the target day."""
        return _moved(self, 'weekday', 0, 6, None, 'Pddt.to_sunday')

    def to_yesterday(self) -> Self:
        """Move one calendar day backward, keeping the clock when it exists on the target day."""
        return _moved(self, 'day', -1, None, None, 'Pddt.to_yesterday')

    def to_tomorrow(self) -> Self:
        """Move one calendar day forward, keeping the clock when it exists on the target day."""
        return _moved(self, 'day', 1, None, None, 'Pddt.to_tomorrow')


    def __add__(self, other: object) -> Self | pd.DatetimeIndex | NotImplementedType:
        """Add a fixed elapsed duration, calendar Delta, or pandas-delegated operand."""
        try:
            return _binary(self, other)
        except Exception as error:
            _raise_argument_context(error, "Pddt.__add__", "other", other)

    def __radd__(self, other: object) -> Self | pd.DatetimeIndex | NotImplementedType:
        """Add a duration, Delta, or pandas-delegated operand on the left."""
        try:
            return _binary(self, other, reflected=True)
        except Exception as error:
            _raise_argument_context(error, "Pddt.__radd__", "other", other)

    def __sub__(self, other: object) -> Self | pd.TimedeltaIndex | pd.DatetimeIndex | NotImplementedType:
        """Subtract a duration, calendar Delta, matching date values, or pandas-delegated operand."""
        try:
            return _binary(self, other, subtract=True)
        except Exception as error:
            _raise_argument_context(error, "Pddt.__sub__", "other", other)

    def to_first_of(self, unit: str) -> Self:
        """Select a period's first day."""
        return _period(self, unit, _op.BOUNDARY_FIRST, False, 'Pddt.to_first_of')

    def is_first_of(self, unit: str) -> pd.Index:
        """Test for a period's first day."""
        return _period(self, unit, _op.BOUNDARY_FIRST, True, 'Pddt.is_first_of')

    def to_last_of(self, unit: str) -> Self:
        """Select a period's last day."""
        return _period(self, unit, _op.BOUNDARY_LAST, False, 'Pddt.to_last_of')

    def is_last_of(self, unit: str) -> pd.Index:
        """Test for a period's last day."""
        return _period(self, unit, _op.BOUNDARY_LAST, True, 'Pddt.is_last_of')

    def to_start_of(self, unit: str) -> Self:
        """Select a period's start representable instant."""
        return _period(self, unit, _op.BOUNDARY_START, False, 'Pddt.to_start_of')

    def is_start_of(self, unit: str) -> pd.Index:
        """Test for a period's start representable instant."""
        return _period(self, unit, _op.BOUNDARY_START, True, 'Pddt.is_start_of')

    def to_end_of(self, unit: str) -> Self:
        """Select a period's end representable instant."""
        return _period(self, unit, _op.BOUNDARY_END, False, 'Pddt.to_end_of')

    def is_end_of(self, unit: str) -> pd.Index:
        """Test for a period's end representable instant."""
        return _period(self, unit, _op.BOUNDARY_END, True, 'Pddt.is_end_of')


    def normalize(self) -> Self:
        """Select the first valid representable local instant of each day."""
        return _period(self, 'D', _op.BOUNDARY_START, False, 'Pddt.normalize', error_parameter="arguments")

    def fsp(self, precision: SupportsIndex) -> Self:
        """Truncate fractional second digits without rounding or changing unit."""
        try:
            precision=_integer_arg(precision,"Pddt.fsp","precision")
            if precision<0:
                raise _own_error(ValueError("must be nonnegative"),"precision",precision)
            if precision>=9:
                return self
            if type(self) is Pddt and self.tz is None and precision>=_STORAGE_FRACTION_DIGITS[self.unit]:
                return self
            packed,changed=_pddt_fsp(_snapshot_ticks(self.asi8),self.unit,self.tz,precision,"Pddt.fsp")
            return _finish_period_values(self, packed) if changed else self
        except Exception as error:
            _raise_argument_context(error,"Pddt.fsp","precision",precision)

    def round(self, freq: str | _dt.timedelta | pd.DateOffset='s') -> Self:  # pyright: ignore[reportIncompatibleMethodOverride] -- TY005; see tests/typing/pyright_exceptions.json.
        """Round to the nearest grid, with ties to even."""
        try:
            return _rounded(self,freq,_op.ROUNDING_NEAREST,"Pddt.round")
        except Exception as error:
            _raise_argument_context(error,"Pddt.round","freq",freq)

    def ceil(self, freq: str | _dt.timedelta | pd.DateOffset='s') -> Self:  # pyright: ignore[reportIncompatibleMethodOverride] -- TY006; see tests/typing/pyright_exceptions.json.
        """Round upward without moving earlier."""
        try:
            return _rounded(self,freq,_op.ROUNDING_CEIL,"Pddt.ceil")
        except Exception as error:
            _raise_argument_context(error,"Pddt.ceil","freq",freq)

    def floor(self, freq: str | _dt.timedelta | pd.DateOffset='s') -> Self:  # pyright: ignore[reportIncompatibleMethodOverride] -- TY007; see tests/typing/pyright_exceptions.json.
        """Round downward without moving later."""
        try:
            return _rounded(self,freq,_op.ROUNDING_FLOOR,"Pddt.floor")
        except Exception as error:
            _raise_argument_context(error,"Pddt.floor","freq",freq)


    def snap(self, unit: str='s') -> Self:  # pyright: ignore[reportIncompatibleMethodOverride] -- TY008; see tests/typing/pyright_exceptions.json.
        """Select the nearest valid period start; an equal distance goes later."""
        try:
            if not is_text(unit):
                raise _own_error(TypeError("must be a unit or stored month/weekday name"),"unit",unit)
            packed,changed=_pddt_snap(_snapshot_ticks(self.asi8),self.unit,self.tz,unit,"Pddt.snap")
            if not changed:
                return self
            return _finish_period_values(self, packed)
        except Exception as error:
            _raise_argument_context(error,"Pddt.snap","unit",unit)

    def isoyear(self) -> pd.Index:
        """Return the signed ISO week year."""
        return _calendar_query(self, _op.QUERY_ISO_YEAR, 'Pddt.isoyear')

    def isoweek(self) -> pd.Index:
        """Return the ISO week number, starting at one."""
        return _calendar_query(self, _op.QUERY_ISO_WEEK, 'Pddt.isoweek')

    def isoweekday(self) -> pd.Index:
        """Return the ISO weekday, Monday one through Sunday seven."""
        return _calendar_query(self, _op.QUERY_ISO_WEEKDAY, 'Pddt.isoweekday')

    def days_in_year(self) -> pd.Index:
        """Return the number of days in the calendar year."""
        return _calendar_query(self, _op.QUERY_DAYS_IN_YEAR, 'Pddt.days_in_year')

    def days_bf_year(self) -> pd.Index:
        """Count days before this year, relative to 0001-01-01."""
        return _calendar_query(self, _op.QUERY_DAYS_BEFORE_YEAR, 'Pddt.days_bf_year')

    def days_in_quarter(self) -> pd.Index:
        """Return the number of days in the calendar quarter."""
        return _calendar_query(self, _op.QUERY_DAYS_IN_QUARTER, 'Pddt.days_in_quarter')

    def days_bf_quarter(self) -> pd.Index:
        """Count calendar-year days preceding this quarter."""
        return _calendar_query(self, _op.QUERY_DAYS_BEFORE_QUARTER, 'Pddt.days_bf_quarter')

    def day_of_quarter(self) -> pd.Index:
        """Return the one-based day position within the quarter."""
        return _calendar_query(self, _op.QUERY_DAY_OF_QUARTER, 'Pddt.day_of_quarter')

    def days_bf_month(self) -> pd.Index:
        """Count calendar-year days preceding this month."""
        return _calendar_query(self, _op.QUERY_DAYS_BEFORE_MONTH, 'Pddt.days_bf_month')

    def day_of_month(self) -> pd.Index:
        """Return the one-based day position within the month."""
        return _calendar_query(self, _op.QUERY_DAY_OF_MONTH, 'Pddt.day_of_month')

    @property
    def millisecond(self) -> pd.Index:
        """Return the 0–999 millisecond part within each second."""
        return _calendar_query(self, _op.QUERY_MILLISECOND, 'Pddt.millisecond')

    def is_long_year(self) -> pd.Index:
        """Test whether the calendar year has 53 ISO weeks."""
        return _calendar_query(self, _op.QUERY_IS_LONG_YEAR, 'Pddt.is_long_year')

    def is_year(self, year: _IntegerArgument) -> pd.Index:
        """Test whether each local year equals the supplied year."""
        return _calendar_query(self, _op.QUERY_IS_YEAR, 'Pddt.is_year', year, 'year')

    def is_quarter(self, quarter: _IntegerArgument) -> pd.Index:
        """Test whether each date lies in the supplied quarter of its year."""
        return _calendar_query(self, _op.QUERY_IS_QUARTER, 'Pddt.is_quarter', quarter, 'quarter')

    def is_month(self, month: SupportsIndex | str | Iterable[SupportsIndex | str] | _Column) -> pd.Index:
        """Test whether each local month equals the supplied number or registered month name."""
        return _calendar_query(self, _op.QUERY_IS_MONTH, 'Pddt.is_month', month, 'month')

    def is_weekday(self, weekday: SupportsIndex | str | Iterable[SupportsIndex | str] | _Column) -> pd.Index:
        """Test for a local weekday by name or by number, with Monday as 0."""
        return _calendar_query(self, _op.QUERY_IS_WEEKDAY, 'Pddt.is_weekday', weekday, 'weekday')

    def is_day(self, day: _IntegerArgument) -> pd.Index:
        """Test whether each local day of the month equals the supplied day."""
        return _calendar_query(self, _op.QUERY_IS_DAY, 'Pddt.is_day', day, 'day')

    def leap_bt_year(self, year: _IntegerArgument) -> pd.Index:
        """Count leap years between two years, including the smaller only."""
        return _calendar_query(self, _op.QUERY_LEAP_BETWEEN, 'Pddt.leap_bt_year', year, 'year')


    @property
    def year(self) -> pd.Index:
        """Calendar years, preserving signed wide years and pandas missing values."""
        return _calendar_query(self, _op.QUERY_INDEX_YEAR, 'Pddt.year')

    def isocalendar(self) -> pd.DataFrame:
        """Get the ISO week year, week number, and weekday for each date."""
        return _calendar_query(self, _op.QUERY_ISO_CALENDAR, 'Pddt.isocalendar', error_parameter="data")

    def is_dst(self) -> pd.Index:
        """Test whether each local date has a nonzero daylight-saving offset."""
        return _calendar_query(self, _op.QUERY_IS_DST, 'Pddt.is_dst', error_parameter="data")

    def utcoffset_seconds(self) -> pd.Index:
        """Return each actual UTC offset, rounded down to whole seconds."""
        return _calendar_query(self, _op.QUERY_UTC_OFFSET, 'Pddt.utcoffset_seconds', error_parameter="data")

    def is_past(self) -> pd.Index:
        """Test whether dates precede one current clock reading."""
        return _calendar_query(self, _op.QUERY_IS_PAST, 'Pddt.is_past', error_parameter="data")

    def is_future(self) -> pd.Index:
        """Test whether dates follow one current clock reading."""
        return _calendar_query(self, _op.QUERY_IS_FUTURE, 'Pddt.is_future', error_parameter="data")

    def diff(self, dtobj: _DiffInput, unit: _DiffUnit, absolute: _Boolean=False, inclusive: Literal['one', 'both', 'neither']='one') -> pd.Index:  # pyright: ignore[reportIncompatibleMethodOverride] -- TY009; see tests/typing/pyright_exceptions.json.
        """Count unit boundaries between dates and scalar or positional targets."""
        try:
            return _difference(self,dtobj,unit,absolute,inclusive)
        except Exception as error:
            _raise_argument_context(error,"Pddt.diff","arguments",None)

    @property
    def values_naive(self) -> np.ndarray:
        """Return a datetime64 array containing local wall-clock values."""
        try:
            array = _index_array(self)
            if (
                type(self) is Pddt and type(array) is pd.arrays.DatetimeArray
                and array.tz is None and type(data := _array_storage(array)) is np.ndarray
                and data.dtype in _NAIVE_DATETIME_UNITS
            ):
                # Return a separate NumPy header over the same native ticks.
                return data.view()
            return _wall_values(array,"Pddt.values_naive")
        except Exception as error:
            _raise_argument_context(error,"Pddt.values_naive","data",self)


    def toseconds(self, utc: _Boolean=False) -> pd.Index:
        """Return floating seconds from the epoch in wall-clock or UTC coordinates."""
        return _numeric_export(self, _NUMERIC_SECONDS, 'Pddt.toseconds', utc)

    def tomicroseconds(self, utc: _Boolean=False) -> pd.Index:
        """Return integer epoch microseconds from local or UTC coordinates."""
        return _numeric_export(self, _NUMERIC_MICROSECONDS, 'Pddt.tomicroseconds', utc)

    def toordinal(self) -> pd.Index:
        """Return local Gregorian day numbers, with 0001-01-01 as day one."""
        return _numeric_export(self, _NUMERIC_ORDINAL, 'Pddt.toordinal')

    def timestamp(self) -> pd.Index:
        """Return actual UTC epoch seconds, interpreting naive dates locally."""
        return _numeric_export(self, _NUMERIC_TIMESTAMP, 'Pddt.timestamp')

    def timedf(self) -> pd.DataFrame:
        """Return nine local calendar/clock fields in struct_time order."""
        return _numeric_export(self, _NUMERIC_TIMEDF, 'Pddt.timedf')

    def utctimedf(self) -> pd.DataFrame:
        """Return nine UTC calendar/clock fields, with tm_isdst equal to zero."""
        return _numeric_export(self, _NUMERIC_UTC_TIMEDF, 'Pddt.utctimedf')

    def isoformat(self, sep: str='T', timespec: _Timespec='auto') -> pd.Index:
        """Return ISO date strings with chosen display precision."""
        try:
            for name,value in (("sep",sep),("timespec",timespec)):
                if not is_text(value):
                    raise _own_error(TypeError("must be a string"),name,value)
            return _object_export(self,_OBJECT_ISOFORMAT,"Pddt.isoformat",sep,timespec)
        except Exception as error:
            _raise_argument_context(error, "Pddt.isoformat", "arguments", None)

    def strftime(self, format: str) -> pd.Index:  # pyright: ignore[reportIncompatibleMethodOverride] -- TY010; see tests/typing/pyright_exceptions.json.
        """Format with shared native directives, exact fractional seconds, and platform locale rules."""
        return _strftime(self, format)

    def datetime(self) -> np.ndarray:
        """Return an object array of Pydt dates."""
        return _object_export(self, _OBJECT_DATETIME, 'Pddt.datetime')

    @property

    def date(self) -> np.ndarray:
        """Return an object array of Python dates."""
        return _object_export(self, _OBJECT_DATE, 'Pddt.date')

    @property

    def time(self) -> np.ndarray:
        """Return local Python times without attached timezone."""
        return _object_export(self, _OBJECT_TIME, 'Pddt.time')

    @property

    def timetz(self) -> np.ndarray:
        """Return local Python times retaining timezone and fold."""
        return _object_export(self, _OBJECT_TIMETZ, 'Pddt.timetz')

    def tzname(self) -> pd.Index:
        """Return actual timezone names for each represented date."""
        return _object_export(self, _OBJECT_TZNAME, 'Pddt.tzname')

    def ctime(self) -> pd.Index:
        """Return standard English ctime strings."""
        return _object_export(self, _OBJECT_CTIME, 'Pddt.ctime')

    def month_name(self, locale: str | None=None) -> pd.Index:
        """Return localized full month names from the shared CLDR rules."""
        return _object_export(self, _OBJECT_MONTH_NAME, 'Pddt.month_name', locale)

    def weekday_name(self, locale: str | None=None) -> pd.Index:
        """Return localized full weekday names from the shared CLDR rules."""
        return _object_export(self, _OBJECT_WEEKDAY_NAME, 'Pddt.weekday_name', locale)

    def copy(self, name: Hashable | None=None, deep: _Boolean=False) -> Self:
        """Copy dates and subclass attributes without rerunning subclass initialization."""
        try:
            deep=_boolean(deep,"Pddt.copy","deep")
            return _copy_value(self,_restore_pddt_copy,deep,{} if deep else None,name,True)
        except Exception as error:
            _raise_argument_context(error, "Pddt.copy", "arguments", None)

    def __copy__(self) -> Self:
        """Make a shallow copy using Python's state and reduction hooks."""
        return _copy_value(self,_restore_pddt_copy,False)

    def __deepcopy__(self, memo: dict[int, object]) -> Self:
        """Deep-copy dates and subclass attributes with Python's existing memo."""
        return _copy_value(self,_restore_pddt_copy,True,memo)

    def __getstate__(self) -> object:
        """Return an independent snapshot of subclass attributes and slots."""
        return _capture_state(self)

    def __setstate__(self, state: object) -> None:
        """Restore ordinary subclass attributes without replacing date internals."""
        try:
            _apply_state(self, state)
        except Exception as error:
            _raise_argument_context(error, "Pddt.__setstate__", "arguments", None)

    def __reduce__(self) -> tuple[object, ...]:
        """Return the versioned Pddt pickle recipe and subclass state."""
        return _pickle_recipe(self,_restore_pddt)

    def __reduce_ex__(self, protocol: SupportsIndex) -> str | tuple[object, ...]:
        """Return the pickle recipe, respecting a live custom reduce hook."""
        return _state_reduce(self, protocol)




_register_index(Pddt)
_register_state(Pddt)


_PddtT = TypeVar("_PddtT", bound=Pddt)


class _PddtNamespace(Generic[_PddtT]):
    """Pddt-only date-field namespace returning the owning Pddt subclass."""
    __slots__ = ("_index",)

    def __init__(self, index: _PddtT) -> None:
        """Retain the owning Pddt without constructing another date index."""
        self._index = index

    def replace(
        self,
        year: _OptionalField=None,
        month: _OptionalField=None,
        day: _OptionalField=None,
        hour: _OptionalField=None,
        minute: _OptionalField=None,
        second: _OptionalField=None,
        microsecond: _OptionalField=None,
        nanosecond: _OptionalField=None,
        tzinfo: _dt.tzinfo | str | None = cast("_dt.tzinfo | str | None", _UNSET),
        *,
        ambiguous: _Ambiguous='raise',
        nonexistent: _Nonexistent='raise',
    ) -> _PddtT:
        """Replace selected fields exactly; every resulting date must be valid."""
        try:
            return _fields(self._index, (year,month,day,hour,minute,second,microsecond,nanosecond),
                "Pddt.pddt.replace", True, tzinfo, ambiguous, nonexistent)
        except Exception as error:
            _raise_argument_context(error, "Pddt.pddt.replace", "arguments", None)

