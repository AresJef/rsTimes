"""Registered Polars Series and Expr namespaces."""

from __future__ import annotations

from datetime import timezone
from polars.plugins import register_plugin_function
from . import (
    _Ambiguous,
    _Boolean,
    _CalendarInput,
    _CombineTime,
    _EpochDateScalar,
    _DeltaInput,
    _DiffInput,
    _DiffUnit,
    _DiffInclusive,
    _ExprAmbiguous,
    _ExprCalendarInput,
    _ExprOptionalField,
    _FixedFrequency,
    _unit,
    _Nonexistent,
    _OptionalField,
    _PLUGIN_PATH,
    _Unit,
    _Zone,
    _WIRE_VERSION,
    _bindings,
    _construct_series,
    pl,
)
from typing import TYPE_CHECKING, cast
from .._native import _bool_option
from ..errors import _raise_argument_context
from ..parser import Configs
from .input import (
    _calendar_expression,
    _calendar_factory,
    _combine_expression,
    _combine_factory,
    _date_expression,
    _date_factory,
    _iso_expression,
    _iso_factory,
    _numeric_eager,
    _numeric_expression,
    _strptime_eager,
    _text_expression,
)
from .output import _OutputMethods, _PythonOutputMethods
from .period import _PeriodMethods, _period_operation
from .query import _QueryMethods, _boundary_difference
from .transform import _TransformMethods, _UNCHANGED_ZONE as _ZONE_SENTINEL, _binary_eager, _date_operation, _delta_expression
from .tz import _TimezoneMetadata, _as_unit, _tz_eager, _tz_expr

if TYPE_CHECKING:
    from ..pldt import Pldt


def _bind_annotations() -> None:
    if not TYPE_CHECKING:
        global Pldt
        Pldt = _bindings.public


# Keep the same omitted-zone object and default expression on both accessors.
_UNCHANGED_ZONE = cast("_Zone", _ZONE_SENTINEL)


class _SeriesNamespace(_TransformMethods, _PeriodMethods, _QueryMethods, _OutputMethods, _PythonOutputMethods, _TimezoneMetadata):
    """Run rsTimes date operations on a native Polars Series."""

    def diff(self, dtobj: _DiffInput, unit: _DiffUnit, absolute: _Boolean=False, inclusive: _DiffInclusive='one') -> pl.Series | pl.Expr:
        """Count date-unit boundaries; numeric targets are seconds, not ticks."""
        return _boundary_difference(self, dtobj, unit, absolute, inclusive)

    def round(self, freq: _FixedFrequency='s') -> Pldt:
        """Round to the nearest point on a fixed time grid, breaking ties toward an even tick."""
        return _period_operation(self, "round", None, freq, 0, False, "round")

    def ceil(self, freq: _FixedFrequency='s') -> Pldt:
        """Round up to the first point on a fixed time grid at or after each date."""
        return _period_operation(self, "round", None, freq, 1, False, "ceil")

    def floor(self, freq: _FixedFrequency='s') -> Pldt:
        """Round down to the last point on a fixed time grid at or before each date."""
        return _period_operation(self, "round", None, freq, 2, False, "floor")

    def add_delta(self, delta: _DeltaInput) -> Pldt:
        """Apply actual Delta rules and return one final Pldt column."""
        return _binary_eager(self, delta, named=True)

    def sub_delta(self, delta: _DeltaInput) -> Pldt:
        """Reverse relative Delta quantities while retaining absolute fields."""
        return _binary_eager(self, delta, subtract=True, named=True)

    def replace(self, year: _OptionalField=None, month: _OptionalField=None, day: _OptionalField=None, hour: _OptionalField=None, minute: _OptionalField=None, second: _OptionalField=None, microsecond: _OptionalField=None, nanosecond: _OptionalField=None, tzinfo: _Zone=_UNCHANGED_ZONE, *, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Pldt:
        """Strictly merge date fields; omitted tzinfo retains, None removes the zone."""
        return _date_operation(self, "replace", (year, month, day, hour, minute, second, microsecond, nanosecond),
                               "replace", tzinfo=tzinfo, ambiguous=ambiguous, nonexistent=nonexistent)

    def __init__(self, series: pl.Series) -> None:
        """Initialize the registered Series.pldt namespace."""
        self._series = series

    def fromisoformat(self, *, tz: _Zone=None, unit: _Unit | None=None, name: str | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Pldt:
        """Parse complete ISO text into one native date column."""
        cls = type(self._series) if isinstance(self._series, _bindings.public) else _bindings.public
        return _iso_factory(cls, self._series, tz=tz, entry="Series.pldt.fromisoformat", unit=unit, name=name,
                             ambiguous=ambiguous, nonexistent=nonexistent)

    def combine(self, time: _CombineTime=None, *, tz: _Zone=None, unit: _Unit | None=None, name: str | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Pldt:
        """Use this Series for dates and compose one final native Pldt."""
        cls = type(self._series) if isinstance(self._series, _bindings.public) else _bindings.public
        return _combine_factory(cls, self._series, time, tz=tz, entry="Series.pldt.combine", unit=unit, name=name,
                                 ambiguous=ambiguous, nonexistent=nonexistent)

    def fromordinal(self, *, tz: _Zone=None, unit: _Unit='us', name: str | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Pldt:
        """Build dates from Gregorian day numbers, with 1 for January 1 of year 1."""
        cls = type(self._series) if isinstance(self._series, _bindings.public) else _bindings.public
        return _calendar_factory(cls, "ordinal", (self._series,), tz=tz, prefix="Series.pldt.", unit=unit, name=name,
                                 ambiguous=ambiguous, nonexistent=nonexistent)

    def fromisocalendar(self, week: _CalendarInput, weekday: _CalendarInput, *, tz: _Zone=None, unit: _Unit='us', name: str | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Pldt:
        """Build dates from ISO week-years, week numbers and weekdays."""
        cls = type(self._series) if isinstance(self._series, _bindings.public) else _bindings.public
        return _calendar_factory(cls, "iso", (self._series, week, weekday), tz=tz, prefix="Series.pldt.", unit=unit, name=name,
                                 ambiguous=ambiguous, nonexistent=nonexistent)

    def fromdayofyear(self, doy: _CalendarInput, *, tz: _Zone=None, unit: _Unit='us', name: str | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Pldt:
        """Build dates from years and their one-based day numbers."""
        cls = type(self._series) if isinstance(self._series, _bindings.public) else _bindings.public
        return _calendar_factory(cls, "doy", (self._series, doy), tz=tz, prefix="Series.pldt.", unit=unit, name=name,
                                 ambiguous=ambiguous, nonexistent=nonexistent)

    def parse(self, *, unit: _Unit | None=None, name: str | None=None, copy: _Boolean=False, tz: _Zone=None, default: _EpochDateScalar | None=None, yearfirst: _Boolean | None=None, dayfirst: _Boolean | None=None, isoformat: _Boolean=True, strict: _Boolean=False, cfg: Configs | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Pldt:
        """Parse supported native data into a Pldt without a Python row UDF."""
        cls = type(self._series) if isinstance(self._series, _bindings.public) else _bindings.public
        try:
            return _construct_series(cls, self._series, unit=unit, name=name, copy=copy, tz=tz,
                              default=default, yearfirst=yearfirst, dayfirst=dayfirst,
                              isoformat=isoformat, strict=strict, cfg=cfg,
                              ambiguous=ambiguous, nonexistent=nonexistent)

        except Exception as error:
            _raise_argument_context(error, "Series.pldt.parse", "arguments", None)

    def strptime(self, fmt: str, *, tz: _Zone=None, unit: _Unit | None=None, name: str | None=None, cfg: Configs | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Pldt:
        """Match text using the shared format language and final output unit."""
        return _strptime_eager(_bindings.public, self._series, fmt, entry="Series.pldt.strptime", tz=tz, unit=unit, name=name, cfg=cfg,
                             ambiguous=ambiguous, nonexistent=nonexistent)

    def fromseconds(self, *, tz: _Zone=None, unit: _Unit | None=None, name: str | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Pldt:
        """Build dates from a Series of seconds measured on a local clock."""
        return _numeric_eager((type(self._series) if isinstance(self._series, _bindings.public) else _bindings.public), self._series, 'seconds', tz=tz, unit=unit, name=name, ambiguous=ambiguous, nonexistent=nonexistent, entry="Series.pldt.fromseconds")

    def frommicroseconds(self, *, tz: _Zone=None, unit: _Unit | None=None, name: str | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Pldt:
        """Build dates from integer microseconds measured on a local clock."""
        return _numeric_eager((type(self._series) if isinstance(self._series, _bindings.public) else _bindings.public), self._series, 'micros', tz=tz, unit=unit, name=name, ambiguous=ambiguous, nonexistent=nonexistent, entry="Series.pldt.frommicroseconds")

    def fromtimestamp(self, *, tz: _Zone=None, unit: _Unit | None=None, name: str | None=None) -> Pldt:
        """Convert POSIX seconds to clock fields in the target timezone."""
        return _numeric_eager((type(self._series) if isinstance(self._series, _bindings.public) else _bindings.public), self._series, ("local_timestamp" if tz is None else "timestamp"), tz=tz, unit=unit, name=name, entry="Series.pldt.fromtimestamp")

    def utcfromtimestamp(self, *, unit: _Unit | None=None, name: str | None=None) -> Pldt:
        """Convert POSIX seconds to timezone-aware UTC dates."""
        return _numeric_eager((type(self._series) if isinstance(self._series, _bindings.public) else _bindings.public), self._series, 'utc_timestamp', tz=timezone.utc, unit=unit, name=name, entry="Series.pldt.utcfromtimestamp")

    def fromdate(self, *, tz: _Zone=None, unit: _Unit | None=None, name: str | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Pldt:
        """Take each source's local calendar date at midnight."""
        return _date_factory((type(self._series) if isinstance(self._series, _bindings.public) else _bindings.public), self._series, "date", tz=tz, prefix="Series.pldt.", unit=unit, name=name,
                                  ambiguous=ambiguous, nonexistent=nonexistent)

    def fromdatetime(self, *, tz: _Zone=None, unit: _Unit | None=None, name: str | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Pldt:
        """Read the complete source clock fields and keep the source zone by default."""
        return _date_factory((type(self._series) if isinstance(self._series, _bindings.public) else _bindings.public), self._series, "datetime", tz=tz, prefix="Series.pldt.", unit=unit, name=name,
                                  ambiguous=ambiguous, nonexistent=nonexistent)

    def as_unit(self, unit: _Unit, round_ok: _Boolean=True) -> Pldt:
        """Convert Date/Datetime storage with explicit loss permission."""
        return cast(Pldt, _as_unit(self._series, unit, round_ok, entry="Series.pldt.as_unit"))

    def tz_localize(self, tz: _Zone, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Pldt:
        """Interpret naive clocks, or remove a timezone while keeping clocks."""
        return cast(Pldt, _tz_eager(self._series, "localize", tz, ambiguous=ambiguous, nonexistent=nonexistent, prefix="Series.pldt."))

    def tz_convert(self, tz: _Zone) -> Pldt:
        """Preserve actual instants; None removes the UTC timezone metadata."""
        return cast(Pldt, _tz_eager(self._series, "convert", tz, prefix="Series.pldt."))

    def astimezone(self, tz: _Zone=None, *, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Pldt:
        """Convert to the target; naive input uses the process-local timezone."""
        return cast(Pldt, _tz_eager(self._series, "astimezone", tz, ambiguous=ambiguous, nonexistent=nonexistent, prefix="Series.pldt."))

    def tz_switch(self, targ_tz: _Zone, base_tz: _Zone=None, naive: _Boolean=False, *, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Pldt:
        """Convert with an explicit naive source zone, optionally removing target metadata."""
        return cast(Pldt, _tz_eager(self._series, "switch", targ_tz, base_tz, naive, ambiguous, nonexistent, prefix="Series.pldt."))

class _ExprNamespace(_TransformMethods, _PeriodMethods, _QueryMethods, _OutputMethods):
    """Build native Polars expressions for rsTimes date operations."""

    def diff(self, dtobj: _DiffInput | pl.Expr, unit: _DiffUnit, absolute: _Boolean=False, inclusive: _DiffInclusive='one') -> pl.Series | pl.Expr:
        """Return native Int64 boundary counts in the logical row domain."""
        return _boundary_difference(self, dtobj, unit, absolute, inclusive)

    def round(self, freq: _FixedFrequency='s') -> pl.Expr:
        """Round to the nearest point on a fixed time grid, breaking ties toward an even tick."""
        return _period_operation(self, "round", None, freq, 0, False, "round")

    def ceil(self, freq: _FixedFrequency='s') -> pl.Expr:
        """Round up to the first point on a fixed time grid at or after each date."""
        return _period_operation(self, "round", None, freq, 1, False, "ceil")

    def floor(self, freq: _FixedFrequency='s') -> pl.Expr:
        """Round down to the last point on a fixed time grid at or before each date."""
        return _period_operation(self, "round", None, freq, 2, False, "floor")

    def add_delta(self, delta: _DeltaInput) -> pl.Expr:
        """Build a native Expr from concrete ordinary Delta snapshots."""
        return _delta_expression(self._expr, delta, False)

    def sub_delta(self, delta: _DeltaInput) -> pl.Expr:
        """Build a native Expr reversing only relative Delta quantities."""
        return _delta_expression(self._expr, delta, True)

    def replace(self, year: _ExprOptionalField=None, month: _ExprOptionalField=None, day: _ExprOptionalField=None, hour: _ExprOptionalField=None, minute: _ExprOptionalField=None, second: _ExprOptionalField=None, microsecond: _ExprOptionalField=None, nanosecond: _ExprOptionalField=None, tzinfo: _Zone=_UNCHANGED_ZONE, *, ambiguous: _ExprAmbiguous='raise', nonexistent: _Nonexistent='raise') -> pl.Expr:
        """Strictly merge date fields; omitted tzinfo retains, None removes the zone."""
        return _date_operation(self, "replace", (year, month, day, hour, minute, second, microsecond, nanosecond),
                               "replace", tzinfo=tzinfo, ambiguous=ambiguous, nonexistent=nonexistent)

    def __init__(self, expr: pl.Expr) -> None:
        """Initialize the registered Expr.pldt namespace without collecting data."""
        self._expr = expr

    def fromisoformat(self, *, tz: _Zone=None, unit: _Unit | None=None, ambiguous: _ExprAmbiguous='raise', nonexistent: _Nonexistent='raise') -> pl.Expr:
        """Parse a strict ISO String Expr with a fixed unit/timezone schema."""
        return _iso_expression(self._expr, tz=tz, unit=unit, ambiguous=ambiguous, nonexistent=nonexistent)

    def combine(self, time: _CombineTime | pl.Expr=None, *, tz: _Zone=None, unit: _Unit | None=None, ambiguous: _ExprAmbiguous='raise', nonexistent: _Nonexistent='raise') -> pl.Expr:
        """Compose a date Expr with a native clock, keeping a fixed schema."""
        return _combine_expression(self._expr, time, tz=tz, unit=unit,
                                    ambiguous=ambiguous, nonexistent=nonexistent)

    def fromordinal(self, *, tz: _Zone=None, unit: _Unit='us', ambiguous: _ExprAmbiguous='raise', nonexistent: _Nonexistent='raise') -> pl.Expr:
        """Build dates from Gregorian day numbers, with 1 for January 1 of year 1."""
        return _calendar_expression("ordinal", (self._expr,), tz=tz, unit=unit,
                                    ambiguous=ambiguous, nonexistent=nonexistent)

    def fromisocalendar(self, week: _ExprCalendarInput, weekday: _ExprCalendarInput, *, tz: _Zone=None, unit: _Unit='us', ambiguous: _ExprAmbiguous='raise', nonexistent: _Nonexistent='raise') -> pl.Expr:
        """Build dates from ISO week-years, week numbers and weekdays."""
        return _calendar_expression("iso", (self._expr, week, weekday), tz=tz, unit=unit,
                                    ambiguous=ambiguous, nonexistent=nonexistent)

    def fromdayofyear(self, doy: _ExprCalendarInput, *, tz: _Zone=None, unit: _Unit='us', ambiguous: _ExprAmbiguous='raise', nonexistent: _Nonexistent='raise') -> pl.Expr:
        """Build dates from years and their one-based day numbers."""
        return _calendar_expression("doy", (self._expr, doy), tz=tz, unit=unit,
                                    ambiguous=ambiguous, nonexistent=nonexistent)

    def parse(self, *, unit: _Unit | None=None, tz: _Zone=None, default: _EpochDateScalar | None=None, yearfirst: _Boolean | None=None, dayfirst: _Boolean | None=None, isoformat: _Boolean=True, strict: _Boolean=False, cfg: Configs | None=None, ambiguous: _ExprAmbiguous='raise', nonexistent: _Nonexistent='raise') -> pl.Expr:
        """Freeze shared String parsing rules and a static output schema."""
        return _text_expression(self._expr, unit=unit, tz=tz, default=default,
                                yearfirst=yearfirst, dayfirst=dayfirst,
                                isoformat=isoformat, strict=strict, cfg=cfg,
                                ambiguous=ambiguous, nonexistent=nonexistent)

    def strptime(self, fmt: str, *, tz: _Zone=None, unit: _Unit | None=None, cfg: Configs | None=None, ambiguous: _ExprAmbiguous='raise', nonexistent: _Nonexistent='raise') -> pl.Expr:
        """Parse text with a format and a known output unit."""
        return _text_expression(self._expr, fmt=fmt, unit=unit, tz=tz, cfg=cfg,
                                ambiguous=ambiguous, nonexistent=nonexistent)

    def fromseconds(self, *, tz: _Zone=None, unit: _Unit | None=None, ambiguous: _ExprAmbiguous='raise', nonexistent: _Nonexistent='raise') -> pl.Expr:
        """Build a date expression from a column of seconds measured on a local clock."""
        return _numeric_expression(self._expr, 'seconds', tz=tz, unit=unit, ambiguous=ambiguous, nonexistent=nonexistent, entry="Expr.pldt.fromseconds")

    def frommicroseconds(self, *, tz: _Zone=None, unit: _Unit | None=None, ambiguous: _ExprAmbiguous='raise', nonexistent: _Nonexistent='raise') -> pl.Expr:
        """Build dates from integer microseconds measured on a local clock."""
        return _numeric_expression(self._expr, 'micros', tz=tz, unit=unit, ambiguous=ambiguous, nonexistent=nonexistent, entry="Expr.pldt.frommicroseconds")

    def fromtimestamp(self, *, tz: _Zone=None, unit: _Unit | None=None) -> pl.Expr:
        """Convert POSIX seconds to clock fields in the target timezone."""
        return _numeric_expression(self._expr, ("local_timestamp" if tz is None else "timestamp"), tz=tz, unit=unit, entry="Expr.pldt.fromtimestamp")

    def utcfromtimestamp(self, *, unit: _Unit | None=None) -> pl.Expr:
        """Convert POSIX seconds to timezone-aware UTC dates."""
        return _numeric_expression(self._expr, 'utc_timestamp', tz=timezone.utc, unit=unit, entry="Expr.pldt.utcfromtimestamp")

    def fromdate(self, *, tz: _Zone=None, unit: _Unit | None=None, ambiguous: _ExprAmbiguous='raise', nonexistent: _Nonexistent='raise') -> pl.Expr:
        """Take each source's local calendar date at midnight."""
        return _date_expression(self._expr, "date", tz=tz, unit=unit,
                                  ambiguous=ambiguous, nonexistent=nonexistent)

    def fromdatetime(self, *, tz: _Zone=None, unit: _Unit | None=None, ambiguous: _ExprAmbiguous='raise', nonexistent: _Nonexistent='raise') -> pl.Expr:
        """Read the complete source clock fields and keep the source zone by default."""
        return _date_expression(self._expr, "datetime", tz=tz, unit=unit,
                                  ambiguous=ambiguous, nonexistent=nonexistent)

    def as_unit(self, unit: _Unit, round_ok: _Boolean=True) -> pl.Expr:
        """Return an Expr with statically selected ms/us/ns resolution."""
        entry = "Expr.pldt.as_unit"
        try:
            target = _unit(unit)
        except Exception as error:
            _raise_argument_context(error, entry, "unit", unit)
        round_ok = _bool_option(round_ok, entry, "round_ok")
        return register_plugin_function(plugin_path=_PLUGIN_PATH, function_name="pldt_as_unit",
                                        args=[self._expr], kwargs={"version": _WIRE_VERSION, "unit": target, "round_ok": round_ok}, is_elementwise=True)

    def tz_localize(self, tz: _Zone, ambiguous: _ExprAmbiguous='raise', nonexistent: _Nonexistent='raise') -> pl.Expr:
        """Interpret naive clocks, or remove a timezone while keeping clocks."""
        return _tz_expr(self._expr, "localize", tz, ambiguous=ambiguous, nonexistent=nonexistent)

    def tz_convert(self, tz: _Zone) -> pl.Expr:
        """Preserve actual instants; None removes the UTC timezone metadata."""
        return _tz_expr(self._expr, "convert", tz)

    def astimezone(self, tz: _Zone=None, *, ambiguous: _ExprAmbiguous='raise', nonexistent: _Nonexistent='raise') -> pl.Expr:
        """Convert to the target; naive input uses the process-local timezone."""
        return _tz_expr(self._expr, "astimezone", tz, ambiguous=ambiguous, nonexistent=nonexistent)

    def tz_switch(self, targ_tz: _Zone, base_tz: _Zone=None, naive: _Boolean=False, *, ambiguous: _ExprAmbiguous='raise', nonexistent: _Nonexistent='raise') -> pl.Expr:
        """Convert with an explicit naive source zone, optionally removing target metadata."""
        return _tz_expr(self._expr, "switch", targ_tz, base_tz, naive, ambiguous, nonexistent)
