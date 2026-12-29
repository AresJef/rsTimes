"""Polars date columns and registered Series/Expr date namespaces."""
# Column calculations share a Rust kernel. Loading this module explicitly enables
# the Series.pldt and Expr.pldt namespaces; importing rstimes alone does not
# require Polars.

from __future__ import annotations

from datetime import timezone

import numpy as np

from ._core.optional import require_pandas

from ._pldt import _construct_series, pl


from ._native import _bool_option
from .parser import Configs
from ._native import _pldt_restore_core
from ._pldt.state import _class as _state_class, _shell as _state_shell, _mark_sorted as _state_mark_sorted
from ._pldt.state import (register as _state_register, capture as _capture_state,
                          apply as _apply_state, recipe as _state_recipe, copy_value as _state_copy,
                          reduce as _state_reduce, _named_result)
from ._core.polars_interop import plain_series as _plain_series, register as _register_polars_base
from ._native import _pldt_check_numpy, _pldt_check_temporal
from ._pldt.tz import prepare_timezone as _prepare_zone
from .errors import _external_error, _preview, _own_error, _raise_argument_context
from ._core.types import is_text, public_method_names

from typing import Any, SupportsIndex, Self, cast
from types import MethodType, NotImplementedType

from ._pldt import (
    _ActualDateInput,
    _BaseSeries,
    _Ambiguous,
    _Boolean,
    _CalendarInput,
    _CombineTime,
    _DateCollection,
    _CombineDate,
    _RangeEndpoint,
    _RangeFrequency,
    _RangeInclusive,
    _EpochDateScalar,
    _DatetimeInput,
    _IsoInput,
    _Nonexistent,
    _NumericInput,
    _NumpyDateInput,
    _bindings,
    _Unit,
    _unit,
    _Zone,
)
from ._pldt.input import (
    _arrow_input,
    _NUMPY_DATE_CODES,
    _NUMPY_FLOAT_TYPES,
    _calendar_factory,
    _clock_factory,
    _combine_factory,
    _construct,
    _date_factory,
    _encoded_name,
    _iso_factory,
    _name,
    _numeric_eager,
    _range_factory,
    _strptime_eager,
)
from ._pldt.output import _NUMPY_EXPORT_SUBNS, _OutputMethods, _PythonOutputMethods, _numpy_export
from ._pldt.period import _PeriodMethods
from ._pldt.query import _QueryMethods
from ._pldt.transform import _TransformMethods, _binary_eager
from ._pldt.tz import _TimezoneMetadata, _as_unit, _check_policy, _timezone_policy, _tz_eager


def _restore_pldt(cls, marker, version, data, validity, unit, zone, name, sorted):
    """Validate the explicit core, without running subclass __new__ or __init__."""
    try:
        _state_class(cls)
        if type(marker) is not str or marker != 'rstimes.pldt':
            raise _own_error(ValueError('unsupported state marker; only the current Pldt core is accepted'), 'state.marker', marker)
        if type(version) is not int:
            raise _own_error(TypeError('must be an exact integer'), 'state.version', version)
        if version != 1:
            raise _own_error(ValueError('unsupported core version; only version 1 is supported'), 'state.version', version)
        for key, value in (('values', data), ('validity', validity)):
            if type(value) is not bytes:
                raise _own_error(TypeError('must be immutable bytes'), 'state.' + key, value)
        if type(sorted) is not int:
            raise _own_error(TypeError('must be an exact integer'), 'state.sorted', sorted)
        if sorted not in (0, 1, 2):
            raise _own_error(ValueError('must be zero, one or two'), 'state.sorted', sorted)
        if not is_text(unit) or not is_text(name) or zone is not None and not is_text(zone):
            raise _own_error(TypeError('unit/name must be strings and timezone a string or None'), 'state.metadata', None)
        carrier, flag = _pldt_restore_core(data, validity, unit, zone, name, sorted, pl.Series)
        return _state_shell(cls, _state_mark_sorted(carrier, flag))
    except Exception as error:
        _raise_argument_context(error, "Pldt.__setstate__", "arguments", None)


class Pldt(_TransformMethods, _PeriodMethods, _QueryMethods, _OutputMethods, _PythonOutputMethods, _TimezoneMetadata, _BaseSeries):
    """A Polars Series of dates with calendar operations and nanosecond support."""

    def __init__(self, data: _DateCollection, *, unit: _Unit | None=None, name: str | None=None, copy: _Boolean=False, default: _EpochDateScalar | None=None, yearfirst: _Boolean | None=None, dayfirst: _Boolean | None=None, isoformat: _Boolean=True, strict: _Boolean=False, cfg: Configs | None=None, tz: _Zone=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> None:
        """Initialize this Pldt datetime Series from a one-dimensional collection."""
        try:
            unit = _unit(unit, optional=True)
            name = _name(name)
            copy = _bool_option(copy, "Pldt", "copy")
            isoformat = _bool_option(isoformat, "Pldt", "isoformat")
            strict = _bool_option(strict, "Pldt", "strict")
            yearfirst = None if yearfirst is None else _bool_option(yearfirst, "Pldt", "yearfirst")
            dayfirst = None if dayfirst is None else _bool_option(dayfirst, "Pldt", "dayfirst")
            if cfg is not None and not issubclass(type(cfg), Configs):
                raise _own_error(TypeError("must be a Configs instance or None"), "cfg", cfg)
            _check_policy(ambiguous, nonexistent)
            target = _prepare_zone(tz)
            policy, _, _ = _timezone_policy(ambiguous, nonexistent, expression=False)
            carrier = _construct(data, unit=unit, name=name, copy=copy, default=default,
                                 yearfirst=yearfirst, dayfirst=dayfirst, isoformat=isoformat,
                                 strict=strict, cfg=cfg, tz=target, policy=policy)
            if type(self) is Pldt:
                # _construct returns a fresh base shell after any requested copy.
                self._s = carrier._s
            else:
                super().__init__(carrier)

        except Exception as error:
            _raise_argument_context(error, "Pldt", "arguments", None)

    @classmethod
    def _from_pyseries(cls, pyseries):
        # One mature result boundary: only Datetime columns remain Pldt.
        # Integer/String/Date/etc. outputs keep ordinary Series protocols.
        if pyseries.dtype().base_type() is not pl.Datetime:
            return _BaseSeries._from_pyseries(pyseries)
        return super()._from_pyseries(pyseries)

    @classmethod
    def parse(cls, data: _DateCollection, *, unit: _Unit | None=None, name: str | None=None, copy: _Boolean=False, tz: _Zone=None, default: _EpochDateScalar | None=None, yearfirst: _Boolean | None=None, dayfirst: _Boolean | None=None, isoformat: _Boolean=True, strict: _Boolean=False, cfg: Configs | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Self:
        """Construct a date column through the same shared native input rules."""
        try:
            return _construct_series(cls, data, unit=unit, name=name, copy=copy, tz=tz, default=default,
                       yearfirst=yearfirst, dayfirst=dayfirst, isoformat=isoformat,
                       strict=strict, cfg=cfg, ambiguous=ambiguous, nonexistent=nonexistent)

        except Exception as error:
            _raise_argument_context(error, "Pldt.parse", "arguments", None)

    @classmethod
    def strptime(cls, dtstr: _IsoInput, fmt: str, *, size: SupportsIndex | None=None, tz: _Zone=None, unit: _Unit | None=None, name: str | None=None, cfg: Configs | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Self:
        """Match a shared explicit format; scalar text requires size."""
        return _strptime_eager(cls, dtstr, fmt, size=size, tz=tz, unit=unit, name=name,
                              cfg=cfg, ambiguous=ambiguous, nonexistent=nonexistent)

    @classmethod
    def now(cls, size: SupportsIndex, *, tz: _Zone=None, unit: _Unit | None=None, name: str | None=None) -> Self:
        """Repeat one current instant, or its local naive clock when tz is None."""
        return _clock_factory(cls, size, tz, unit, name, "Pldt.now", tz is None)

    @classmethod
    def today(cls, size: SupportsIndex, *, unit: _Unit | None=None, name: str | None=None) -> Self:
        """Repeat the current full local clock; this does not normalize midnight."""
        return _clock_factory(cls, size, None, unit, name, "Pldt.today", True)

    @classmethod
    def utcnow(cls, size: SupportsIndex, *, unit: _Unit | None=None, name: str | None=None) -> Self:
        """Repeat one current true instant with UTC metadata and real precision."""
        return _clock_factory(cls, size, timezone.utc, unit, name, "Pldt.utcnow", False)

    @classmethod
    def fromseconds(cls, seconds: _NumericInput, *, size: SupportsIndex | None=None, tz: _Zone=None, unit: _Unit | None=None, name: str | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Self:
        """Build dates from numeric seconds measured on a local clock."""
        return _numeric_eager(cls, seconds, 'seconds', size=size, tz=tz, unit=unit,
                              name=name, ambiguous=ambiguous, nonexistent=nonexistent, entry="Pldt.fromseconds")

    @classmethod
    def frommicroseconds(cls, us: _CalendarInput, *, size: SupportsIndex | None=None, tz: _Zone=None, unit: _Unit | None=None, name: str | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Self:
        """Build dates from integer microseconds measured on a local clock."""
        return _numeric_eager(cls, us, 'micros', size=size, tz=tz, unit=unit,
                              name=name, ambiguous=ambiguous, nonexistent=nonexistent, entry="Pldt.frommicroseconds")

    @classmethod
    def fromtimestamp(cls, ts: _NumericInput, *, size: SupportsIndex | None=None, tz: _Zone=None, unit: _Unit | None=None, name: str | None=None) -> Self:
        """Convert POSIX seconds to clock fields in the target timezone."""
        return _numeric_eager(cls, ts, ("local_timestamp" if tz is None else "timestamp"), size=size, tz=tz, unit=unit,
                              name=name, entry="Pldt.fromtimestamp")

    @classmethod
    def utcfromtimestamp(cls, ts: _NumericInput, *, size: SupportsIndex | None=None, unit: _Unit | None=None, name: str | None=None) -> Self:
        """Convert POSIX seconds to timezone-aware UTC dates."""
        return _numeric_eager(cls, ts, 'utc_timestamp', size=size, tz=timezone.utc, unit=unit,
                              name=name, entry="Pldt.utcfromtimestamp")

    @classmethod
    def fromdate(cls, dt: _ActualDateInput, *, size: SupportsIndex | None=None, tz: _Zone=None, unit: _Unit | None=None, name: str | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Self:
        """Take each source's local calendar date at midnight."""
        return _date_factory(cls, dt, "date", size=size, tz=tz, unit=unit, name=name,
                             ambiguous=ambiguous, nonexistent=nonexistent)

    @classmethod
    def fromdatetime(cls, dt: _DatetimeInput, *, size: SupportsIndex | None=None, tz: _Zone=None, unit: _Unit | None=None, name: str | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Self:
        """Read the complete source clock fields and keep the source zone by default."""
        return _date_factory(cls, dt, "datetime", size=size, tz=tz, unit=unit, name=name,
                             ambiguous=ambiguous, nonexistent=nonexistent)

    @classmethod
    def fromdatetime64(cls, dt64: _NumpyDateInput, *, size: SupportsIndex | None=None, tz: _Zone=None, unit: _Unit | None=None, name: str | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Self:
        """Decode dates from the unit and multiplier of NumPy datetime64 values."""
        return _date_factory(cls, dt64, "numpy", size=size, tz=tz, unit=unit, name=name,
                             ambiguous=ambiguous, nonexistent=nonexistent)

    @classmethod
    def fromordinal(cls, ordinal: _CalendarInput, *, size: SupportsIndex | None=None, tz: _Zone=None, unit: _Unit='us', name: str | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Self:
        """Build dates from Gregorian day numbers, with 1 for January 1 of year 1."""
        return _calendar_factory(cls, "ordinal", (ordinal,), size=size, tz=tz, unit=unit,
                                  name=name, ambiguous=ambiguous, nonexistent=nonexistent)

    @classmethod
    def fromisocalendar(cls, year: _CalendarInput, week: _CalendarInput, weekday: _CalendarInput, *, size: SupportsIndex | None=None, tz: _Zone=None, unit: _Unit='us', name: str | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Self:
        """Build dates from ISO week-years, week numbers and weekdays."""
        return _calendar_factory(cls, "iso", (year, week, weekday), size=size, tz=tz, unit=unit,
                                  name=name, ambiguous=ambiguous, nonexistent=nonexistent)

    @classmethod
    def fromdayofyear(cls, year: _CalendarInput, doy: _CalendarInput, *, size: SupportsIndex | None=None, tz: _Zone=None, unit: _Unit='us', name: str | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Self:
        """Build dates from years and their one-based day numbers."""
        return _calendar_factory(cls, "doy", (year, doy), size=size, tz=tz, unit=unit,
                                  name=name, ambiguous=ambiguous, nonexistent=nonexistent)

    @classmethod
    def combine(cls, date: _CombineDate=None, time: _CombineTime=None, *, size: SupportsIndex | None=None, tz: _Zone=None, unit: _Unit | None=None, name: str | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Self:
        """Combine local YMD and clock fields; only the final result is a Pldt."""
        return _combine_factory(cls, date, time, size=size, tz=tz, unit=unit, name=name,
                                 ambiguous=ambiguous, nonexistent=nonexistent)

    @classmethod
    def fromisoformat(cls, dtstr: _IsoInput, *, size: SupportsIndex | None=None, tz: _Zone=None, unit: _Unit | None=None, name: str | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Self:
        """Read complete strict ISO dates, retaining source fraction width."""
        return _iso_factory(cls, dtstr, size=size, tz=tz, unit=unit, name=name,
                             ambiguous=ambiguous, nonexistent=nonexistent)

    @classmethod
    def date_range(cls, start: _RangeEndpoint=None, *, end: _RangeEndpoint=None, periods: SupportsIndex | None=None, freq: _RangeFrequency=None, tz: _Zone=None, normalize: _Boolean=False, inclusive: _RangeInclusive='both', unit: _Unit | None=None, name: str | None=None, default: _EpochDateScalar | None=None, yearfirst: _Boolean | None=None, dayfirst: _Boolean | None=None, isoformat: _Boolean=True, strict: _Boolean=False, cfg: Configs | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Self:
        """Generate native calendar/elapsed dates; only special rules use optional pandas."""
        return _range_factory(cls, start, end=end, periods=periods, freq=freq, tz=tz,
                              normalize=normalize, inclusive=inclusive, unit=unit, name=name,
                              default=default, yearfirst=yearfirst, dayfirst=dayfirst,
                              isoformat=isoformat, strict=strict, cfg=cfg,
                              ambiguous=ambiguous, nonexistent=nonexistent)

    def as_unit(self, unit: _Unit, round_ok: _Boolean=True) -> Self:
        """Return the chosen ms/us/ns resolution; round_ok=True floors precision loss."""
        return _as_unit(self, unit, round_ok, entry="Pldt.as_unit")

    def tz_localize(self, tz: _Zone, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Self:
        """Interpret naive clocks, or remove a timezone while keeping clocks."""
        return _tz_eager(self, "localize", tz, ambiguous=ambiguous, nonexistent=nonexistent)

    def tz_convert(self, tz: _Zone) -> Self:
        """Preserve actual instants; None removes the UTC timezone metadata."""
        return _tz_eager(self, "convert", tz)

    def astimezone(self, tz: _Zone=None, *, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Self:
        """Convert to the target; naive input uses the process-local timezone."""
        return _tz_eager(self, "astimezone", tz, ambiguous=ambiguous, nonexistent=nonexistent)

    def tz_switch(self, targ_tz: _Zone, base_tz: _Zone=None, naive: _Boolean=False, *, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Self:
        """Convert with an explicit naive source zone, optionally removing target metadata."""
        return _tz_eager(self, "switch", targ_tz, base_tz, naive, ambiguous, nonexistent)

    def __copy__(self) -> Self:
        """Return a shallow copy with shared date buffers and subclass attributes."""
        return _state_copy(self, False)  # pyright: ignore[reportReturnType] -- TY026; see tests/typing/pyright_exceptions.json.

    def copy(self, name: str | None=None, deep: _Boolean=False) -> Self:
        """Copy dates and subclass attributes without rerunning subclass initialization."""
        try:
            if name is None:
                return _state_copy(self, _bool_option(deep, 'Pldt.copy', 'deep'),  # pyright: ignore[reportReturnType] -- TY027; see tests/typing/pyright_exceptions.json.
                                   honor_copy=True)
            deep = _bool_option(deep, 'Pldt.copy', 'deep')
            name = cast(str, _name(name))
            result = _state_copy(self, deep, honor_copy=True)
            if isinstance(result, pl.Series):
                name = _encoded_name(name)
            return cast(Self, _named_result(self, result, name))
        except Exception as error:
            _raise_argument_context(error, 'Pldt.copy', 'arguments', None)

    def __deepcopy__(self, memo: dict[int, Any] | None=None) -> Self:
        """Deep-copy date buffers physically and subclass attributes with one shared memo."""
        return _state_copy(self, True, memo)  # pyright: ignore[reportReturnType] -- TY028; see tests/typing/pyright_exceptions.json.

    def __getstate__(self) -> object:  # pyright: ignore[reportIncompatibleMethodOverride] -- TY029; see tests/typing/pyright_exceptions.json.
        """Return subclass attribute dictionary and initialized slots, excluding native caches."""
        return _capture_state(self)

    def __setstate__(self, state: object) -> None:
        """Restore subclass attributes without replacing the validated date core."""
        try:
            _apply_state(self, state)
        except Exception as error:
            _raise_argument_context(error, "Pldt.__setstate__", "arguments", None)

    def __reduce__(self) -> str | tuple[object, ...]:
        """Return the versioned native core and separate subclass state recipe."""
        return _state_recipe(self, _restore_pldt)

    def __reduce_ex__(self, protocol: SupportsIndex) -> str | tuple[object, ...]:
        """Respect a genuine custom reduce hook, otherwise save the current core."""
        return _state_reduce(self, protocol)

    def to_numpy(self, *, writable: _Boolean=False, allow_copy: _Boolean=True, allow_nat_collision: _Boolean=False) -> np.ndarray:  # pyright: ignore[reportIncompatibleMethodOverride] -- TY030; see tests/typing/pyright_exceptions.json.
        """Use Polars' NumPy export, rejecting valid ticks that collide with NaT."""
        try:
            allow = _bool_option(allow_nat_collision, "Pldt.to_numpy", "allow_nat_collision")
            source = _plain_series(self)
            return _numpy_export(source, writable, allow_copy, allow)
        except Exception as error:
            _raise_argument_context(error, "Pldt.to_numpy", "arguments", None)

    def to_pandas(self, *, use_pyarrow_extension_array: _Boolean=False, allow_nat_collision: _Boolean=False, **kwargs: Any) -> object:  # pyright: ignore[reportIncompatibleMethodOverride] -- TY032; see tests/typing/pyright_exceptions.json.
        """Use Polars' pandas export and verify that values and validity round-trip."""
        try:
            allow = _bool_option(allow_nat_collision, "Pldt.to_pandas", "allow_nat_collision")
            source = _plain_series(self)
            require_pandas("Pldt.to_pandas")
            # Polars calls to_arrow before creating the pandas Series. Keep the
            # original receiver on the ordinary path, including subclass hooks.
            carrier = _arrow_input(source)
            receiver = self if carrier is source else carrier
            result = pl.Series.to_pandas(receiver, use_pyarrow_extension_array=use_pyarrow_extension_array, **kwargs)  # pyright: ignore[reportArgumentType] -- TY033; see tests/typing/pyright_exceptions.json.
            if carrier is not source and type(result.name) is str and result.name == "":
                result.name = source.name
            # This is the actual returned representation, including user callbacks;
            # selecting an Arrow keyword alone is not evidence of preserved validity.
            target = pl.from_pandas(result)
            _pldt_check_temporal(carrier, _arrow_input(target), allow)
            return result
        except Exception as error:
            _raise_argument_context(error, "Pldt.to_pandas", "arguments", None)

    def __array__(self, dtype: Any=None, copy: bool | None=None) -> np.ndarray:
        """Convert to a NumPy array while preserving values, precision, and validity."""
        try:
            # Preserve Polars' dtype/copy protocol, but bind the real exporter once:
            # a neutral attribute wrapper does not transfer ownership of this exit.
            try:
                if dtype is None and not self.has_nulls() and self.dtype == pl.String:
                    dtype = np.dtype("U")
            except Exception as error:
                raise _external_error(error)
            if copy is None:
                writable, allow_copy = False, True
            elif copy is True:
                writable, allow_copy = True, True
            elif copy is False:
                writable, allow_copy = False, False
            else:
                raise _own_error(TypeError("invalid input for copy"), "copy", copy)
            try:
                exporter = self.to_numpy
            except Exception as error:
                raise _external_error(error)
            base_exporter = (type(exporter) is MethodType and exporter.__self__ is self
                             and exporter.__func__ is _BASE_NUMPY_EXPORT)
            protected = dtype is not None and base_exporter
            source = _plain_series(self) if base_exporter else None
            if base_exporter:
                result = _numpy_export(cast(pl.Series, source), writable, allow_copy, False)
            else:
                try:
                    result = exporter(writable=writable, allow_copy=allow_copy)
                except Exception as error:
                    raise _external_error(error)
            converted = False
            try:
                source_dtype = result.dtype if dtype is not None else None
                needs_cast = dtype is not None and bool(dtype != source_dtype)
            except Exception as error:
                raise _external_error(error)
            if needs_cast:
                if copy is False:
                    raise _own_error(RuntimeError(f"copy not allowed: cast from {_preview(source_dtype)} to {_preview(dtype)} prohibited"))
                try:
                    result = result.__array__(dtype)
                except Exception as error:
                    raise _external_error(error)
                converted = True
            # A genuine business override owns its returned representation. Do not
            # invoke its descriptor again or impose this base exit on that protocol.
            if not protected:
                return result
            # The actual base exporter already checked NaT collisions. Without a
            # date dtype change its native representation needs no second scan.
            if not converted and result.dtype.kind == "M":
                return result
            # The original protected flag proves the already-captured owner exists.
            source = _arrow_input(cast(pl.Series, source))
            if result.dtype.kind == "M":
                unit, multiplier = np.datetime_data(result.dtype)
                code = _NUMPY_DATE_CODES.get(unit, _NUMPY_EXPORT_SUBNS.get(unit))
                if code is None:
                    raise _own_error(ValueError("NumPy output needs a concrete date unit"))
                _pldt_check_numpy(source, _plain_series(result.view(np.int64)), (code, multiplier))
            elif result.dtype.kind == "f" and result.dtype.type not in _NUMPY_FLOAT_TYPES:
                if np.finfo(result.dtype).nmant < 63:
                    _pldt_check_numpy(source, _plain_series(result.astype(np.float64)), None)
                elif source.has_nulls() or not np.array_equal(result, source.to_physical().to_numpy()):
                    raise _own_error(ValueError("requested NumPy dtype cannot preserve the date tick or missing positions"))
            elif result.dtype.kind in "iuf":
                _pldt_check_numpy(source, _plain_series(result), None)
            else:
                # Explicit object/text requests still must round-trip each value
                # and missing position. No implicit fallback or replacement dtype.
                original = cast(pl.Datetime, source.dtype).time_unit
                restored = np.asarray(result, dtype=f"datetime64[{original}]")
                _pldt_check_numpy(source, _plain_series(restored.view(np.int64)), (_NUMPY_DATE_CODES[original], 1))
            return result
        except Exception as error:
            _raise_argument_context(error, "Pldt.__array__", "arguments", None)

    def __array_ufunc__(self, ufunc: Any, method: Any, *inputs: Any, **kwargs: Any) -> Any:
        """Route NumPy add and subtract ufuncs with temporal operands through Pldt arithmetic."""
        if method == "__call__" and len(inputs) == 2 and not kwargs and ufunc in (np.add, np.subtract):
            left, right = inputs
            other = right if left is self else left
            temporal = isinstance(other, (np.datetime64, np.timedelta64)) or issubclass(type(other), np.ndarray) and other.dtype.kind in "Mm"
            if temporal:
                if ufunc is np.subtract and left is not self:
                    return NotImplemented
                return _binary_eager(self, other, subtract=ufunc is np.subtract, reflected=left is not self)
        return super().__array_ufunc__(ufunc, method, *inputs, **kwargs)

    def __add__(self, other: Any) -> Self | pl.Series | NotImplementedType:
        """Apply a calendar Delta or fixed elapsed duration at the current unit."""
        return _binary_eager(self, other)

    def __radd__(self, other: Any) -> Self | pl.Series | NotImplementedType:
        """Apply reflected Delta or duration addition through normal Python negotiation."""
        return _binary_eager(self, other, reflected=True)

    def __sub__(self, other: Any) -> Self | pl.Series | NotImplementedType:
        """Subtract a Delta or duration, or subtract dates to return a native Duration Series."""
        return _binary_eager(self, other, subtract=True)


from ._pldt import namespaces as _namespaces, period as _period, transform as _transform
from ._pldt.namespaces import _ExprNamespace, _SeriesNamespace

_bindings.bind(Pldt, _SeriesNamespace, _ExprNamespace)
_namespaces._bind_annotations()
_period._bind_annotations()
_transform._bind_annotations()


# Keep ordinary Python binding errors on public names without call wrappers.
public_method_names(__name__, "Pldt", _TransformMethods, _PeriodMethods, _QueryMethods,
                    _OutputMethods, _PythonOutputMethods, _TimezoneMetadata)
public_method_names(__name__, "Pldt.pldt", _SeriesNamespace)
# Keep the registered Expr namespace reachable by its qualified pickle name.
Expr = pl.Expr
public_method_names(__name__, "Expr.pldt", _ExprNamespace)

if hasattr(pl.Series, "pldt") or hasattr(pl.Expr, "pldt"):
    raise RuntimeError("Cannot register rstimes.pldt: the Polars 'pldt' namespace is already occupied")

_BASE_NUMPY_EXPORT = Pldt.to_numpy
_state_register(Pldt)
_register_polars_base(Pldt)
pl.api.register_series_namespace("pldt")(_SeriesNamespace)
pl.api.register_expr_namespace("pldt")(_ExprNamespace)

__all__ = ["Pldt"]
