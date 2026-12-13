"""Registered Polars Series and Expr namespaces."""

from __future__ import annotations

from datetime import timezone
from polars.plugins import register_plugin_function
from . import (
    _Ambiguous,
    _Boolean,
    _CalendarInput,
    _CombineTime,
    _DateValue,
    _DeltaInput,
    _DiffInput,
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
    """Run rsTimes date operations on a native Polars Series.

    Import rstimes.pldt to register the accessor. Date operations produce a
    Pldt, and queries retain their native Polars result types.

    Examples
    --------
    >>> import polars as pl
    >>> import rstimes.pldt
    >>> source = pl.Series("day", ["2024-02-29", None])
    >>> source.pldt.parse(unit="us").isoformat().to_list()
    ['2024-02-29T00:00:00', None]

    For Pldt(...).pldt, see
    https://aresjef.github.io/rsTimes/1.1.2/guides/pldt.html#ref-pldt-native-registered-accessor

    For snap, a repeated calendar start (D, W, M, Q, Y) uses its first
    occurrence (fold=0), including midnight in America/Havana. Clock
    periods (h, min, s and finer) preserve both occurrences.
    """

    def diff(self, dtobj: _DiffInput, unit: str, absolute: _Boolean=False, inclusive: str='one') -> pl.Series | pl.Expr:
        """Count date-unit boundaries; numeric targets are seconds, not ticks.

        Parameters
        ----------
        dtobj : date-like value or one-dimensional date collection
            Date scalar or equal-length collection to subtract from this column.
            Bare numbers represent epoch seconds, not raw ticks. Aware and naive
            dates cannot be mixed.
        unit : str
            Boundary bucket Y/Q/M/W/D/h/m/min/s/ms/us/ns; it is not a storage-unit conversion.
        absolute : bool
            Take the absolute boundary difference before applying inclusive.
        inclusive : str
            Use 'one' for the signed difference in unit boundaries, 'both' to increase
            its magnitude, or 'neither' to decrease it (a zero difference yields -1).
            The native Series.diff compares rows with their predecessors by default.

        Returns
        -------
        pl.Series | pl.Expr
            The result column, computed from the supplied Series.

        Raises
        ------
        TypeError
            An argument has an unsupported type, or a numeric argument received a boolean.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.

        Examples
        --------
        >>> import polars as pl
        >>> import rstimes.pldt
        >>> source = pl.Series('event', ['2024-01-03', None]).str.to_datetime(time_unit='us')
        >>> dates = source.pldt.diff('2024-01-01', 'D')
        >>> print(dates.to_list())
        [2, None]

        Using the accessor on a Pldt

        >>> from rstimes import Pldt
        >>> Pldt(["2024-01-03"]).pldt.diff("2024-01-01", "D").to_list()
        [2]
        """
        return _boundary_difference(self, dtobj, unit, absolute, inclusive)

    def round(self, freq: _FixedFrequency='s') -> Pldt:
        """Round to the nearest point on a fixed time grid, breaking ties toward an even tick.

        Parameters
        ----------
        freq : str | datetime.timedelta | pandas fixed offset
            Positive fixed grid, for example '15min' or timedelta(minutes=15). With pandas
            installed, accept Timedelta and exact Nano, Micro, Milli, Second, Minute, Hour or Day
            offsets. A single value applied to the entire column.

        Returns
        -------
        Pldt
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Subclasses follow one whole-column constructor; copy and pickle use
            Python's copy and state protocols.

        Raises
        ------
        TypeError
            An argument has an unsupported type, or a numeric argument received a boolean.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.

        Examples
        --------

        For Series.pldt.round, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/pldt-operations.html#reader-series-second-grid
        """
        return _period_operation(self, "round", None, freq, 0, False, "pldt.round")

    def ceil(self, freq: _FixedFrequency='s') -> Pldt:
        """Round up to the first point on a fixed time grid at or after each date.

        Parameters
        ----------
        freq : str | datetime.timedelta | pandas fixed offset
            Positive fixed grid, for example '15min' or timedelta(minutes=15). With pandas
            installed, accept Timedelta and exact Nano, Micro, Milli, Second, Minute, Hour or Day
            offsets. A single value applied to the entire column.

        Returns
        -------
        Pldt
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Subclasses follow one whole-column constructor; copy and pickle use
            Python's copy and state protocols.

        Raises
        ------
        TypeError
            An argument has an unsupported type, or a numeric argument received a boolean.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.

        Examples
        --------

        For Series.pldt.ceil, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/pldt-operations.html#reader-series-second-grid
        """
        return _period_operation(self, "round", None, freq, 1, False, "pldt.ceil")

    def floor(self, freq: _FixedFrequency='s') -> Pldt:
        """Round down to the last point on a fixed time grid at or before each date.

        Parameters
        ----------
        freq : str | datetime.timedelta | pandas fixed offset
            Positive fixed grid, for example '15min' or timedelta(minutes=15). With pandas
            installed, accept Timedelta and exact Nano, Micro, Milli, Second, Minute, Hour or Day
            offsets. A single value applied to the entire column.

        Returns
        -------
        Pldt
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Subclasses follow one whole-column constructor; copy and pickle use
            Python's copy and state protocols.

        Raises
        ------
        TypeError
            An argument has an unsupported type, or a numeric argument received a boolean.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.

        Examples
        --------

        For Series.pldt.floor, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/pldt-operations.html#reader-series-second-grid
        """
        return _period_operation(self, "round", None, freq, 2, False, "pldt.floor")

    def add_delta(self, delta: _DeltaInput) -> Pldt:
        """Apply actual Delta rules and return one final Pldt column.

        Parameters
        ----------
        delta : Delta or one-dimensional Delta collection
            Actual Delta scalar or equal-length Delta values. All absolute fields and relative nanoseconds
            remain intact; source data is not modified.

        Returns
        -------
        Pldt
            One final date column in the source unit, timezone and name. Native rules and per-row
            callbacks retain source nulls. A real whole-column callback instead owns its returned
            values and validity, including values at formerly null source positions; every returned
            value is checked for awareness, exact precision and final capacity. Its date collection
            must have the complete source length. A Pldt subclass is constructed once.

        Examples
        --------
        >>> import polars as pl
        >>> import rstimes.pldt
        >>> from rstimes import Delta
        >>> source = pl.Series('event', ['2024-01-31', None]).str.to_datetime(time_unit='us')
        >>> dates = source.pldt.add_delta(Delta(months=1))
        >>> print(dates.dt.date().cast(pl.String).to_list())
        ['2024-02-29', None]

        Using the accessor on a Pldt

        >>> from rstimes import Delta, Pldt
        >>> class Fill(Delta):
        ...     def __radd__(self, column):
        ...         return Pldt([7, None], unit="us")
        >>> Pldt([None, 0], unit="us").pldt.add_delta(Fill()).to_physical().to_list()
        [7, None]

        Raises
        ------
        TypeError
            An argument has an unsupported type, or a numeric argument received a boolean.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.
        """
        return _binary_eager(self, delta, named=True)

    def sub_delta(self, delta: _DeltaInput) -> Pldt:
        """Reverse relative Delta quantities while retaining absolute fields.

        Parameters
        ----------
        delta : Delta or one-dimensional Delta collection
            Actual Delta scalar or equal-length Delta values. All absolute fields and relative nanoseconds
            remain intact; source data is not modified.

        Returns
        -------
        Pldt
            One final date column in the source unit, timezone and name. Native rules and per-row
            callbacks retain source nulls. A real whole-column callback instead owns its returned
            values and validity, including values at formerly null source positions; every returned
            value is checked for awareness, exact precision and final capacity. Its date collection
            must have the complete source length. A Pldt subclass is constructed once.

        Raises
        ------
        TypeError
            An argument has an unsupported type, or a numeric argument received a boolean.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.

        Examples
        --------

        For Series.pldt.sub_delta, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/pldt-operations.html#reader-series-subtract-delta
        """
        return _binary_eager(self, delta, subtract=True, named=True)

    def replace(self, year: _OptionalField=None, month: _OptionalField=None, day: _OptionalField=None, hour: _OptionalField=None, minute: _OptionalField=None, second: _OptionalField=None, microsecond: _OptionalField=None, nanosecond: _OptionalField=None, tzinfo: _Zone=_UNCHANGED_ZONE, *, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Pldt:
        """Strictly merge date fields; omitted tzinfo retains, None removes the zone.

        Parameters
        ----------
        year : integer or one-dimensional integer collection or None
            Set the calendar year when supplied. Zero, negative and wide years depend on the
            date unit and chosen timezone.
        month : integer or one-dimensional integer collection or None
            Set the month using 1 through 12. None keeps the current month.
        day : integer or one-dimensional integer collection or None
            Set the day of the month using 1 through 31. None keeps the current day.
        hour : integer or one-dimensional integer collection or None
            Set the local hour using 0 through 23. None keeps the current hour.
        minute : integer or one-dimensional integer collection or None
            Set the local minute using 0 through 59. None keeps the current minute.
        second : integer or one-dimensional integer collection or None
            Set the local second using 0 through 59. None keeps the current second.
        microsecond : integer or one-dimensional integer collection or None
            Set the microsecond field using 0 through 999999. None keeps it. A supplied
            microsecond clears the previous nanosecond tail unless you supply nanosecond as
            well.
        nanosecond : integer or one-dimensional integer collection or None
            Set the additional nanosecond tail using 0 through 999. None keeps the tail unless
            microsecond is set.
        tzinfo : str, datetime.tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Omit tzinfo to keep the current zone. Pass None to remove the zone while keeping the
            local clock. A supplied timezone assigns that zone to the edited clock fields.
        ambiguous : str, bool, or one-dimensional boolean mask
            Choose 'raise' (default), 'NaT', 'infer', a boolean or a same-length boolean mask.
            True selects the earlier occurrence and False selects the later one. In
            Europe/Dublin, True selects summer standard time and False selects
            winter time with negative DST. Infer uses the order of the input rows.
        nonexistent : str or datetime.timedelta
            Choose 'raise' (default), 'NaT', 'shift_forward', 'shift_backward', or a single
            timedelta. The shift choices use the closest valid boundary at the current
            precision.

        Returns
        -------
        Pldt
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Subclasses follow one whole-column constructor; copy and pickle use
            Python's copy and state protocols.

        Raises
        ------
        TypeError
            An argument has an unsupported type, or a numeric argument received a boolean.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.

        Notes
        -----
        None keeps an optional field. An explicit zero sets a clock field to zero.
        A supplied year, month or day must form a real date.
        A scalar applies to each row. One-dimensional inputs pair by position and must match the source length, including missing rows.

        Examples
        --------
        >>> import polars as pl
        >>> import rstimes.pldt
        >>> source = pl.Series('event', ['2024-01-31', None]).str.to_datetime(time_unit='us')
        >>> dates = source.pldt.replace(day=28, month=2)
        >>> print(dates.dt.date().cast(pl.String).to_list())
        ['2024-02-28', None]

        Using the accessor on a Pldt

        >>> from rstimes import Pldt
        >>> Pldt(["2024-01-31"]).pldt.replace(day=28, month=2).day.to_list()
        [28]
        """
        return _date_operation(self, "replace", (year, month, day, hour, minute, second, microsecond, nanosecond),
                               "pldt.replace", tzinfo=tzinfo, ambiguous=ambiguous, nonexistent=nonexistent)

    def __init__(self, series: pl.Series) -> None:
        """Initialize the registered Series.pldt namespace.

        Parameters
        ----------
        series : pl.Series
            Native Polars Series retained by this namespace.

        Returns
        -------
        None
            Initializes the namespace wrapper; no result column is returned.
        """
        self._series = series

    def fromisoformat(self, *, tz: _Zone=None, unit: _Unit | None=None, name: str | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Pldt:
        """Parse complete ISO text into one native date column.

        Parameters
        ----------
        tz : str, datetime.tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Use an IANA name, a ZoneInfo object or a fixed offset that Polars can represent.
            Attach the chosen zone to naive ISO dates and convert ISO values with a zone to it.
            With None, keep a common zone from the input if one is present.
        unit : {"ms", "us", "ns"} or None
            Without a unit, text uses us for up to six fractional digits and ns for seven
            through nine, even if the additional digits are zero. An explicit unit must represent every date without loss.
            An empty or all-null text input without a declared resolution uses ms.
        name : str or None
            Set the result's column name. None keeps the source name when present.
        ambiguous : str, bool, or one-dimensional boolean mask
            Choose 'raise' (default), 'NaT', 'infer', a boolean or a same-length boolean mask.
            True selects the earlier occurrence and False selects the later one. In
            Europe/Dublin, True selects summer standard time and False selects
            winter time with negative DST. Infer uses the order of the input rows.
        nonexistent : str or datetime.timedelta
            Choose 'raise' (default), 'NaT', 'shift_forward', 'shift_backward', or a single
            timedelta. The shift choices use the closest valid boundary at the current
            precision.

        Returns
        -------
        Pldt
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Subclasses follow one whole-column constructor; copy and pickle use
            Python's copy and state protocols.

        Raises
        ------
        TypeError
            An argument has an unsupported type, or a numeric argument received a boolean.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.

        Examples
        --------

        For Series.pldt.fromisoformat, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/pldt.html#reader-series-iso-text
        """
        cls = type(self._series) if isinstance(self._series, _bindings.public) else _bindings.public
        return _iso_factory(cls, self._series, tz=tz, unit=unit, name=name,
                             ambiguous=ambiguous, nonexistent=nonexistent)

    def combine(self, time: _CombineTime=None, *, tz: _Zone=None, unit: _Unit | None=None, name: str | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Pldt:
        """Use this Series for dates and compose one final native Pldt.

        Parameters
        ----------
        time : time, date-like value, clock column or None
            Clock fields and an optional source zone. A Python time can supply a timezone. A
            Polars Time column supplies native nanosecond fields. A scalar None means midnight.
            Null positions in a clock column remain null.
        tz : str, datetime.tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Use an IANA name, a ZoneInfo object or a fixed offset that Polars can represent.
            Attach this timezone to the assembled local fields. With None, keep the clock's zone
            when it supplies one. A Polars Time column supplies clock fields and no zone.
        unit : {"ms", "us", "ns"} or None
            Choose ms, us or ns. None selects us, or ns when the clock supplies a nonzero
            nanosecond tail. The result must fit the output unit exactly.
        name : str or None
            Set the result's column name. None keeps the source name when present.
        ambiguous : str, bool, or one-dimensional boolean mask
            Choose 'raise' (default), 'NaT', 'infer', a boolean or a same-length boolean mask.
            True selects the earlier occurrence and False selects the later one. In
            Europe/Dublin, True selects summer standard time and False selects
            winter time with negative DST. Infer uses the order of the input rows.
        nonexistent : str or datetime.timedelta
            Choose 'raise' (default), 'NaT', 'shift_forward', 'shift_backward', or a single
            timedelta. The shift choices use the closest valid boundary at the current
            precision.

        Returns
        -------
        Pldt
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Subclasses follow one whole-column constructor; copy and pickle use
            Python's copy and state protocols.

        Raises
        ------
        TypeError
            An argument has an unsupported type, or a numeric argument received a boolean.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.

        Examples
        --------

        For Series.pldt.combine, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/pldt.html#reader-series-combine-clock
        """
        cls = type(self._series) if isinstance(self._series, _bindings.public) else _bindings.public
        return _combine_factory(cls, self._series, time, tz=tz, unit=unit, name=name,
                                 ambiguous=ambiguous, nonexistent=nonexistent)

    def fromordinal(self, *, tz: _Zone=None, unit: _Unit='us', name: str | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Pldt:
        """Build dates from Gregorian day numbers, with 1 for January 1 of year 1.

        Parameters
        ----------
        tz : str, datetime.tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Use an IANA name, a ZoneInfo object or a fixed offset that Polars can represent.
            Attach this timezone at the computed local midnight. With None, return naive dates.
        unit : {"ms", "us", "ns"}, default "us"
            Output ms/us/ns, normally the us default shown in the signature. Unit capacity limits the true
            final date; no automatic fallback. Explicit None is not accepted.
        name : str or None
            Set the result's column name. None keeps the source name when present.
        ambiguous : str, bool, or one-dimensional boolean mask
            Choose 'raise' (default), 'NaT', 'infer', a boolean or a same-length boolean mask.
            True selects the earlier occurrence and False selects the later one. In
            Europe/Dublin, True selects summer standard time and False selects
            winter time with negative DST. Infer uses the order of the input rows.
        nonexistent : str or datetime.timedelta
            Choose 'raise' (default), 'NaT', 'shift_forward', 'shift_backward', or a single
            timedelta. The shift choices use the closest valid boundary at the current
            precision.

        Returns
        -------
        Pldt
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Subclasses follow one whole-column constructor; copy and pickle use
            Python's copy and state protocols.

        Raises
        ------
        TypeError
            An argument has an unsupported type, or a numeric argument received a boolean.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.
        """
        cls = type(self._series) if isinstance(self._series, _bindings.public) else _bindings.public
        return _calendar_factory(cls, "ordinal", (self._series,), tz=tz, unit=unit, name=name,
                                 ambiguous=ambiguous, nonexistent=nonexistent)

    def fromisocalendar(self, week: _CalendarInput, weekday: _CalendarInput, *, tz: _Zone=None, unit: _Unit='us', name: str | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Pldt:
        """Build dates from ISO week-years, week numbers and weekdays.

        Parameters
        ----------
        week : integer or one-dimensional integer collection or None
            Integer day-of-year/ISO-week component, scalar or equal-length column. Values below 1 fail;
            approved upper convenience selection is retained. An explicit missing component makes a
            missing row.
        weekday : integer or one-dimensional integer collection or None
            ISO weekday: Monday 1 through Sunday 7. Values below 1 fail, values above 7 select Sunday; an
            explicit missing component makes a missing row.
        tz : str, datetime.tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Use an IANA name, a ZoneInfo object or a fixed offset that Polars can represent.
            Attach this timezone at the computed local midnight. With None, return naive dates.
        unit : {"ms", "us", "ns"}, default "us"
            Output ms/us/ns, normally the us default shown in the signature. Unit capacity limits the true
            final date; no automatic fallback. Explicit None is not accepted.
        name : str or None
            Set the result's column name. None keeps the source name when present.
        ambiguous : str, bool, or one-dimensional boolean mask
            Choose 'raise' (default), 'NaT', 'infer', a boolean or a same-length boolean mask.
            True selects the earlier occurrence and False selects the later one. In
            Europe/Dublin, True selects summer standard time and False selects
            winter time with negative DST. Infer uses the order of the input rows.
        nonexistent : str or datetime.timedelta
            Choose 'raise' (default), 'NaT', 'shift_forward', 'shift_backward', or a single
            timedelta. The shift choices use the closest valid boundary at the current
            precision.

        Returns
        -------
        Pldt
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Subclasses follow one whole-column constructor; copy and pickle use
            Python's copy and state protocols.

        Raises
        ------
        TypeError
            An argument has an unsupported type, or a numeric argument received a boolean.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.
        """
        cls = type(self._series) if isinstance(self._series, _bindings.public) else _bindings.public
        return _calendar_factory(cls, "iso", (self._series, week, weekday), tz=tz, unit=unit, name=name,
                                 ambiguous=ambiguous, nonexistent=nonexistent)

    def fromdayofyear(self, doy: _CalendarInput, *, tz: _Zone=None, unit: _Unit='us', name: str | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Pldt:
        """Build dates from years and their one-based day numbers.

        Parameters
        ----------
        doy : integer or one-dimensional integer collection or None
            Integer day-of-year/ISO-week component, scalar or equal-length column. Values below 1 fail;
            approved upper convenience selection is retained. An explicit missing component makes a
            missing row.
        tz : str, datetime.tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Use an IANA name, a ZoneInfo object or a fixed offset that Polars can represent.
            Attach this timezone at the computed local midnight. With None, return naive dates.
        unit : {"ms", "us", "ns"}, default "us"
            Output ms/us/ns, normally the us default shown in the signature. Unit capacity limits the true
            final date; no automatic fallback. Explicit None is not accepted.
        name : str or None
            Set the result's column name. None keeps the source name when present.
        ambiguous : str, bool, or one-dimensional boolean mask
            Choose 'raise' (default), 'NaT', 'infer', a boolean or a same-length boolean mask.
            True selects the earlier occurrence and False selects the later one. In
            Europe/Dublin, True selects summer standard time and False selects
            winter time with negative DST. Infer uses the order of the input rows.
        nonexistent : str or datetime.timedelta
            Choose 'raise' (default), 'NaT', 'shift_forward', 'shift_backward', or a single
            timedelta. The shift choices use the closest valid boundary at the current
            precision.

        Returns
        -------
        Pldt
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Subclasses follow one whole-column constructor; copy and pickle use
            Python's copy and state protocols.

        Raises
        ------
        TypeError
            An argument has an unsupported type, or a numeric argument received a boolean.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.
        """
        cls = type(self._series) if isinstance(self._series, _bindings.public) else _bindings.public
        return _calendar_factory(cls, "doy", (self._series, doy), tz=tz, unit=unit, name=name,
                                 ambiguous=ambiguous, nonexistent=nonexistent)

    def parse(self, *, unit: _Unit | None=None, name: str | None=None, copy: _Boolean=False, tz: _Zone=None, default: _DateValue=None, yearfirst: _Boolean | None=None, dayfirst: _Boolean | None=None, isoformat: _Boolean=True, strict: _Boolean=False, cfg: Configs | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Pldt:
        """Parse supported native data into a Pldt without a Python row UDF.

        Parameters
        ----------
        unit : {"ms", "us", "ns"} or None
            Without a unit, text uses us for up to six fractional digits and ns for seven
            through nine, even if the additional digits are zero. An explicit unit must represent every date without loss.
            Without a unit, preserve native Datetime resolution and use ns for bare ticks.
            An untyped empty or all-null input defaults to ms.
        name : str or None
            Set the result's column name. None keeps the source name when present.
        copy : bool
            True isolates source date buffers; False permits safe sharing but does not promise zero-copy
            or an independent snapshot.
        tz : str, datetime.tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Use an IANA name, a ZoneInfo object or a fixed offset that Polars can represent.
            Attach the chosen zone to naive dates and convert aware dates to it while keeping
            their instants. With None, use the source timezone when the input can form a single
            zone.
        default : date-like value or None
            An independently complete fallback date, read only when needed to fill text YMD/two-digit-year
            reference. It does not supply the column clock, zone or fold.
        yearfirst : bool or None
            Prefer the year as the first field in an ambiguous date. None uses the Configs
            setting when present, or True otherwise.
        dayfirst : bool or None
            Prefer the day before the month in an ambiguous numeric date. None uses the Configs
            setting when present, or False otherwise.
        isoformat : bool
            Try ISO first and then shared ordinary parsing when needed; this is not ISO-only validation.
        strict : bool
            Validate explicit parsed date/clock fields and conflicts; it does not replace the regional DST
            policies.
        cfg : Configs or None
            Parser vocabulary and timezone aliases used by this call. None uses the built-in
            rules.
        ambiguous : str, bool, or one-dimensional boolean mask
            Choose 'raise' (default), 'NaT', 'infer', a boolean or a same-length boolean mask.
            True selects the earlier occurrence and False selects the later one. In
            Europe/Dublin, True selects summer standard time and False selects
            winter time with negative DST. Infer uses the order of the input rows.
        nonexistent : str or datetime.timedelta
            Choose 'raise' (default), 'NaT', 'shift_forward', 'shift_backward', or a single
            timedelta. The shift choices use the closest valid boundary at the current
            precision.

        Returns
        -------
        Pldt
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Subclasses follow one whole-column constructor; copy and pickle use
            Python's copy and state protocols.

        Raises
        ------
        TypeError
            An argument has an unsupported type, or a numeric argument received a boolean.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.

        Examples
        --------
        >>> import polars as pl
        >>> import rstimes.pldt
        >>> source = pl.Series('event', ['1970-01-01T00:00:00.000000001', None])
        >>> dates = source.pldt.parse(unit='ns')
        >>> print(dates.to_physical().to_list())
        [1, None]
        """
        cls = type(self._series) if isinstance(self._series, _bindings.public) else _bindings.public
        try:
            return cls(self._series, unit=unit, name=name, copy=copy, tz=tz,
                              default=default, yearfirst=yearfirst, dayfirst=dayfirst,
                              isoformat=isoformat, strict=strict, cfg=cfg,
                              ambiguous=ambiguous, nonexistent=nonexistent)

        except Exception as error:
            _raise_argument_context(error, "Pldt.parse", "arguments", None)

    def strptime(self, fmt: str, *, tz: _Zone=None, unit: _Unit | None=None, name: str | None=None, cfg: Configs | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Pldt:
        """Match text using the shared format language and final output unit.

        Parameters
        ----------
        fmt : str
            Explicit parsing format. %f reads fractional seconds through ns; excess digits and a
            deliberately requested coarser unit truncate at this format-parse exit. %Z uses explicit
            Configs rules.
        tz : str, datetime.tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Use an IANA name, a ZoneInfo object or a fixed offset that Polars can represent.
            Attach the chosen zone to clocks parsed without a zone and convert aware parsed
            values to it. With None, keep a common zone from the parsed input if one is present.
        unit : {"ms", "us", "ns"} or None
            Storage resolution ms/us/ns. None uses this factory's documented source-driven default; Polars
            has no Datetime(s).
        name : str or None
            Set the result's column name. None keeps the source name when present.
        cfg : Configs or None
            Parser vocabulary and timezone aliases used by this call. None uses the built-in
            rules.
        ambiguous : str, bool, or one-dimensional boolean mask
            Choose 'raise' (default), 'NaT', 'infer', a boolean or a same-length boolean mask.
            True selects the earlier occurrence and False selects the later one. In
            Europe/Dublin, True selects summer standard time and False selects
            winter time with negative DST. Infer uses the order of the input rows.
        nonexistent : str or datetime.timedelta
            Choose 'raise' (default), 'NaT', 'shift_forward', 'shift_backward', or a single
            timedelta. The shift choices use the closest valid boundary at the current
            precision.

        Returns
        -------
        Pldt
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Subclasses follow one whole-column constructor; copy and pickle use
            Python's copy and state protocols.

        Raises
        ------
        TypeError
            An argument has an unsupported type, or a numeric argument received a boolean.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.

        Examples
        --------
        >>> import polars as pl
        >>> import rstimes.pldt
        >>> source = pl.Series('event', ['1970-01-01 00:00:00.123456789', None])
        >>> dates = source.pldt.strptime('%Y-%m-%d %H:%M:%S.%f', unit='ns')
        >>> print(dates.to_physical().to_list())
        [123456789, None]
        """
        return _bindings.public.strptime(self._series, fmt, tz=tz, unit=unit, name=name, cfg=cfg,
                             ambiguous=ambiguous, nonexistent=nonexistent)

    def fromseconds(self, *, tz: _Zone=None, unit: _Unit | None=None, name: str | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Pldt:
        """Build dates from a Series of seconds measured on a local clock.

        Parameters
        ----------
        tz : str, tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Attach this zone to the clock fields counted from midnight on 1970-01-01.
            With None, the clock fields remain timezone-naive.
        unit : {"ms", "us", "ns"} or None
            Store the result at this resolution. The default is "us" or "ns" if
            any value needs nanosecond precision.
        name : str or None
            Use this column name. None keeps the source name.
        ambiguous : str, bool or boolean column
            Choose how to handle a repeated local time. The default raises an error.
            Use "NaT", "infer", a boolean, or a mask aligned by position.
        nonexistent : str or datetime.timedelta
            Choose how to handle a missing local time. The default raises an error.
            Use "NaT", "shift_forward", "shift_backward", or one timedelta.

        Returns
        -------
        Pldt
            A date column with the source nulls in the same positions.

        Notes
        -----
        A requested unit must represent every result exactly. Use a finer unit
        when seconds carry additional fractional digits. Use fromtimestamp to
        convert POSIX instants into a target timezone.

        Examples
        --------
        >>> import polars as pl
        >>> import rstimes.pldt
        >>> seconds = pl.Series("seconds", [1, None, -1])
        >>> dates = seconds.pldt.fromseconds(unit="ms")
        >>> dates.to_physical().to_list()
        [1000, None, -1000]
        """
        return _numeric_eager((type(self._series) if isinstance(self._series, _bindings.public) else _bindings.public), self._series, 'seconds', tz=tz, unit=unit, name=name, ambiguous=ambiguous, nonexistent=nonexistent, entry="Pldt.fromseconds")

    def frommicroseconds(self, *, tz: _Zone=None, unit: _Unit | None=None, name: str | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Pldt:
        """Build dates from integer microseconds measured on a local clock.

        Parameters
        ----------
        tz : str, datetime.tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Use an IANA name, a ZoneInfo object or a fixed offset that Polars can represent.
            Attach this zone to the local clock fields counted from midnight on 1970-01-01. With
            None, the result is timezone-naive.
        unit : {"ms", "us", "ns"} or None
            Choose ms, us or ns for the output. None selects us. The input is always integer
            microseconds, and the result must fit the output unit exactly.
        name : str or None
            Set the result's column name. None keeps the source name when present.
        ambiguous : str, bool, or one-dimensional boolean mask
            Choose 'raise' (default), 'NaT', 'infer', a boolean or a same-length boolean mask.
            True selects the earlier occurrence and False selects the later one. In
            Europe/Dublin, True selects summer standard time and False selects
            winter time with negative DST. Infer uses the order of the input rows.
        nonexistent : str or datetime.timedelta
            Choose 'raise' (default), 'NaT', 'shift_forward', 'shift_backward', or a single
            timedelta. The shift choices use the closest valid boundary at the current
            precision.

        Returns
        -------
        Pldt
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Subclasses follow one whole-column constructor; copy and pickle use
            Python's copy and state protocols.

        Raises
        ------
        TypeError
            An argument has an unsupported type, or a numeric argument received a boolean.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.

        Examples
        --------
        >>> import polars as pl
        >>> import rstimes.pldt
        >>> source = pl.Series('event', [1, None, -1])
        >>> dates = source.pldt.frommicroseconds(unit='ns')
        >>> print(dates.to_physical().to_list())
        [1000, None, -1000]
        """
        return _numeric_eager((type(self._series) if isinstance(self._series, _bindings.public) else _bindings.public), self._series, 'micros', tz=tz, unit=unit, name=name, ambiguous=ambiguous, nonexistent=nonexistent, entry="Pldt.frommicroseconds")

    def fromtimestamp(self, *, tz: _Zone=None, unit: _Unit | None=None, name: str | None=None) -> Pldt:
        """Convert POSIX seconds to clock fields in the target timezone.

        Parameters
        ----------
        tz : str, datetime.tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Use an IANA name, a ZoneInfo object or a fixed offset that Polars can represent.
            Display each POSIX instant in this timezone. With None, use the system's local clock
            and return a timezone-naive column.
        unit : {"ms", "us", "ns"} or None
            Choose ms, us or ns for the output. None selects us, or ns for a value requiring
            nanosecond precision. Every value must fit the chosen resolution exactly.
        name : str or None
            Set the result's column name. None keeps the source name when present.

        Returns
        -------
        Pldt
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Subclasses follow one whole-column constructor; copy and pickle use
            Python's copy and state protocols.

        Raises
        ------
        TypeError
            An argument has an unsupported type, or a numeric argument received a boolean.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.

        Examples
        --------
        >>> import polars as pl
        >>> import rstimes.pldt
        >>> source = pl.Series('event', [0, None])
        >>> dates = source.pldt.fromtimestamp(tz='Asia/Tokyo', unit='us')
        >>> print(dates.dt.strftime('%Y-%m-%d %H:%M %z').to_list())
        ['1970-01-01 09:00 +0900', None]
        """
        return _numeric_eager((type(self._series) if isinstance(self._series, _bindings.public) else _bindings.public), self._series, ("local_timestamp" if tz is None else "timestamp"), tz=tz, unit=unit, name=name, entry="Pldt.fromtimestamp")

    def utcfromtimestamp(self, *, unit: _Unit | None=None, name: str | None=None) -> Pldt:
        """Convert POSIX seconds to timezone-aware UTC dates.

        Parameters
        ----------
        unit : {"ms", "us", "ns"} or None
            Choose ms, us or ns for the output. None selects us, or ns for a value requiring
            nanosecond precision. Every value must fit the chosen resolution exactly.
        name : str or None
            Set the result's column name. None keeps the source name when present.

        Returns
        -------
        Pldt
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Subclasses follow one whole-column constructor; copy and pickle use
            Python's copy and state protocols.

        Raises
        ------
        TypeError
            An argument has an unsupported type, or a numeric argument received a boolean.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.
        """
        return _numeric_eager((type(self._series) if isinstance(self._series, _bindings.public) else _bindings.public), self._series, 'utc_timestamp', tz=timezone.utc, unit=unit, name=name, entry="Pldt.utcfromtimestamp")

    def fromdate(self, *, tz: _Zone=None, unit: _Unit | None=None, name: str | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Pldt:
        """Take each source's local calendar date at midnight.

        Parameters
        ----------
        tz : str, datetime.tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Use an IANA name, ZoneInfo or a representable standard fixed offset. Use the source's local
            date. With None the result is naive at midnight. An explicit zone attaches at that midnight.
        unit : {"ms", "us", "ns"} or None
            Storage resolution ms/us/ns. Date inputs default to milliseconds. Datetime columns keep
            their declared unit.
        name : str or None
            Set the result's column name. None keeps the source name when present.
        ambiguous : str, bool, or one-dimensional boolean mask
            Choose 'raise' (default), 'NaT', 'infer', a boolean or a same-length boolean mask.
            True selects the earlier occurrence and False selects the later one. In
            Europe/Dublin, True selects summer standard time and False selects
            winter time with negative DST. Infer uses the order of the input rows.
        nonexistent : str or datetime.timedelta
            Choose 'raise' (default), 'NaT', 'shift_forward', 'shift_backward', or a single
            timedelta. The shift choices use the closest valid boundary at the current
            precision.

        Returns
        -------
        Pldt
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Subclasses follow one whole-column constructor; copy and pickle use
            Python's copy and state protocols.

        Raises
        ------
        TypeError
            An argument has an unsupported type, or a numeric argument received a boolean.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.
        """
        return _date_factory((type(self._series) if isinstance(self._series, _bindings.public) else _bindings.public), self._series, "date", tz=tz, unit=unit, name=name,
                                  ambiguous=ambiguous, nonexistent=nonexistent)

    def fromdatetime(self, *, tz: _Zone=None, unit: _Unit | None=None, name: str | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Pldt:
        """Read the complete source clock fields and keep the source zone by default.

        Parameters
        ----------
        tz : str, datetime.tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Use an IANA name, ZoneInfo or a representable standard fixed offset. Omit tz or pass None to
            keep the source timezone and instant. An explicit zone reinterprets the source's local clock
            fields in that zone.
        unit : {"ms", "us", "ns"} or None
            Storage resolution ms/us/ns. Datetime columns keep their declared unit.
        name : str or None
            Set the result's column name. None keeps the source name when present.
        ambiguous : str, bool, or one-dimensional boolean mask
            Choose 'raise' (default), 'NaT', 'infer', a boolean or a same-length boolean mask.
            True selects the earlier occurrence and False selects the later one. In
            Europe/Dublin, True selects summer standard time and False selects
            winter time with negative DST. Infer uses the order of the input rows.
        nonexistent : str or datetime.timedelta
            Choose 'raise' (default), 'NaT', 'shift_forward', 'shift_backward', or a single
            timedelta. The shift choices use the closest valid boundary at the current
            precision.

        Returns
        -------
        Pldt
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Subclasses follow one whole-column constructor; copy and pickle use
            Python's copy and state protocols.

        Raises
        ------
        TypeError
            An argument has an unsupported type, or a numeric argument received a boolean.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.

        Examples
        --------

        For Series.pldt.fromdatetime, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/pldt.html#reader-series-datetime-source-zone
        """
        return _date_factory((type(self._series) if isinstance(self._series, _bindings.public) else _bindings.public), self._series, "datetime", tz=tz, unit=unit, name=name,
                                  ambiguous=ambiguous, nonexistent=nonexistent)

    def as_unit(self, unit: _Unit, round_ok: _Boolean=True) -> Pldt:
        """Convert Date/Datetime storage with explicit loss permission.

        Parameters
        ----------
        unit : {"ms", "us", "ns"}
            Required target storage unit. Choose ms, us or ns.
        round_ok : bool
            True allows this explicit rescale to floor discarded precision toward earlier ticks; False
            requires an exact conversion.

        Returns
        -------
        Pldt
            Date column with the target unit. The column name, timezone and nulls are retained.

        Raises
        ------
        TypeError
            The unit or round_ok argument has an unsupported type.
        ValueError
            The unit is unsupported, or an exact conversion would lose precision.
        OverflowError
            A value exceeds the target unit's capacity, even when rounding is allowed.

        Examples
        --------
        >>> import polars as pl
        >>> import rstimes.pldt
        >>> values = pl.Series("event", [-1500, None], dtype=pl.Datetime("ns", "UTC"))
        >>> values.pldt.as_unit("us").to_physical().to_list()
        [-2, None]
        """
        return cast(Pldt, _as_unit(self._series, unit, round_ok, entry="Series.pldt.as_unit"))

    def tz_localize(self, tz: _Zone, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Pldt:
        """Interpret naive clocks, or remove a timezone while keeping clocks.

        Parameters
        ----------
        tz : str, datetime.tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Use an IANA name, ZoneInfo or a representable standard fixed offset. Attach the zone to
            naive local clocks. Pass None to remove the zone while keeping the local clock.
        ambiguous : str, bool, or one-dimensional boolean mask
            Choose 'raise' (default), 'NaT', 'infer', a boolean or a same-length boolean mask.
            True selects the earlier occurrence and False selects the later one. In
            Europe/Dublin, True selects summer standard time and False selects
            winter time with negative DST. Infer uses the order of the input rows.
        nonexistent : str or datetime.timedelta
            Choose 'raise' (default), 'NaT', 'shift_forward', 'shift_backward', or a single
            timedelta. The shift choices use the closest valid boundary at the current
            precision.

        Returns
        -------
        Pldt
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Subclasses follow one whole-column constructor; copy and pickle use
            Python's copy and state protocols.

        Raises
        ------
        TypeError
            An argument has an unsupported type, or a numeric argument received a boolean.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.

        Examples
        --------

        For Series.pldt.tz_localize, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/pldt-timezones.html#reader-series-timezone-choices
        """
        return cast(Pldt, _tz_eager(self._series, "localize", tz, ambiguous=ambiguous, nonexistent=nonexistent))

    def tz_convert(self, tz: _Zone) -> Pldt:
        """Preserve actual instants; None removes the UTC timezone metadata.

        Parameters
        ----------
        tz : str, datetime.tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Use an IANA name, ZoneInfo or a representable standard fixed offset. The source must be
            timezone-aware. Pass None to convert to UTC and then remove the zone. A target zone
            preserves the instant.

        Returns
        -------
        Pldt
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Subclasses follow one whole-column constructor; copy and pickle use
            Python's copy and state protocols.

        Raises
        ------
        TypeError
            An argument has an unsupported type, or a numeric argument received a boolean.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.

        Examples
        --------

        For Series.pldt.tz_convert, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/pldt-timezones.html#reader-series-timezone-choices
        """
        return cast(Pldt, _tz_eager(self._series, "convert", tz))

    def astimezone(self, tz: _Zone=None, *, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Pldt:
        """Convert to the target; naive input uses the process-local timezone.

        Parameters
        ----------
        tz : str, datetime.tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Use an IANA name, ZoneInfo or a representable standard fixed offset. Omit tz or pass None to
            use the system local timezone. A naive source is interpreted in the local timezone.
        ambiguous : str, bool, or one-dimensional boolean mask
            Choose 'raise' (default), 'NaT', 'infer', a boolean or a same-length boolean mask.
            True selects the earlier occurrence and False selects the later one. In
            Europe/Dublin, True selects summer standard time and False selects
            winter time with negative DST. Infer uses the order of the input rows.
        nonexistent : str or datetime.timedelta
            Choose 'raise' (default), 'NaT', 'shift_forward', 'shift_backward', or a single
            timedelta. The shift choices use the closest valid boundary at the current
            precision.

        Returns
        -------
        Pldt
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Subclasses follow one whole-column constructor; copy and pickle use
            Python's copy and state protocols.

        Raises
        ------
        TypeError
            An argument has an unsupported type, or a numeric argument received a boolean.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.

        Examples
        --------

        For Series.pldt.astimezone, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/pldt-timezones.html#reader-series-timezone-choices
        """
        return cast(Pldt, _tz_eager(self._series, "astimezone", tz, ambiguous=ambiguous, nonexistent=nonexistent))

    def tz_switch(self, targ_tz: _Zone, base_tz: _Zone=None, naive: _Boolean=False, *, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Pldt:
        """Convert with an explicit naive source zone, optionally removing target metadata.

        Parameters
        ----------
        targ_tz : str, datetime.tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Required target timezone. Use an IANA name, ZoneInfo or a representable standard fixed
            offset. Pass None to remove the timezone and keep local clocks. A non-None target converts
            the instant. naive=True removes a target timezone after conversion.
        base_tz : str, datetime.tzinfo or None
            Source timezone for a naive date when converting to a non-None target. It is required for
            that conversion. An aware source uses its own timezone.
        naive : bool
            Remove target timezone metadata after the requested conversion when True.
        ambiguous : str, bool, or one-dimensional boolean mask
            Choose 'raise' (default), 'NaT', 'infer', a boolean or a same-length boolean mask.
            True selects the earlier occurrence and False selects the later one. In
            Europe/Dublin, True selects summer standard time and False selects
            winter time with negative DST. Infer uses the order of the input rows.
        nonexistent : str or datetime.timedelta
            Choose 'raise' (default), 'NaT', 'shift_forward', 'shift_backward', or a single
            timedelta. The shift choices use the closest valid boundary at the current
            precision.

        Returns
        -------
        Pldt
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Subclasses follow one whole-column constructor; copy and pickle use
            Python's copy and state protocols.

        Raises
        ------
        TypeError
            An argument has an unsupported type, or a numeric argument received a boolean.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.

        Examples
        --------

        For Series.pldt.tz_switch, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/pldt-timezones.html#reader-series-timezone-choices
        """
        return cast(Pldt, _tz_eager(self._series, "switch", targ_tz, base_tz, naive, ambiguous, nonexistent))

class _ExprNamespace(_TransformMethods, _PeriodMethods, _QueryMethods, _OutputMethods):
    """Build native Polars expressions for rsTimes date operations.

    Import rstimes.pldt to register the accessor. Use the result in select
    or with_columns. Lazy queries evaluate it when you call collect.

    Examples
    --------
    >>> import polars as pl
    >>> import rstimes.pldt
    >>> frame = pl.DataFrame({"day": ["2024-02-29", None]})
    >>> expr = pl.col("day").pldt.parse(unit="us")
    >>> frame.lazy().select(expr.pldt.isoformat()).collect()["day"].to_list()
    ['2024-02-29T00:00:00', None]

    For snap, a repeated calendar start (D, W, M, Q, Y) uses its first
    occurrence (fold=0), including midnight in America/Havana. Clock
    periods (h, min, s and finer) preserve both occurrences.
    """

    def diff(self, dtobj: _DiffInput | pl.Expr, unit: str, absolute: _Boolean=False, inclusive: str='one') -> pl.Series | pl.Expr:
        """Return native Int64 boundary counts in the logical row domain.

        Parameters
        ----------
        dtobj : date-like value, one-dimensional date collection, or polars.Expr
            Date scalar, equal-length collection, or expression to subtract from
            this column. Bare numbers represent epoch seconds, not raw ticks.
            Aware and naive dates cannot be mixed.
        unit : str
            Boundary bucket Y/Q/M/W/D/h/m/min/s/ms/us/ns; it is not a storage-unit conversion.
        absolute : bool
            Take the absolute boundary difference before applying inclusive.
        inclusive : str
            Use 'one' for the signed difference in unit boundaries, 'both' to increase
            its magnitude, or 'neither' to decrease it (a zero difference yields -1).
            The native Series.diff compares rows with their predecessors by default.

        Returns
        -------
        pl.Series | pl.Expr
            A native expression evaluated by Polars in select or collect.

        Raises
        ------
        TypeError
            Creating the expression rejects an unsupported Python option type,
            including a boolean passed to a numeric option.
        ValueError
            Creating the expression rejects an invalid Python option, field,
            timezone, or localization policy.
        OverflowError
            A literal Python argument exceeds the supported native integer range
            when creating the expression.
        polars.exceptions.ComputeError
            Unsupported input dtypes fail during planning; invalid values,
            precision loss, localization failures, or unit overflow fail during
            select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Examples
        --------
        >>> import polars as pl
        >>> import rstimes.pldt
        >>> frame = pl.DataFrame([pl.Series('event', ['2024-01-03', None]).str.to_datetime(time_unit='us')])
        >>> expr = pl.col('event').pldt.diff('2024-01-01', 'D')
        >>> dates = frame.select(expr)['event']
        >>> print(dates.to_list())
        [2, None]
        """
        return _boundary_difference(self, dtobj, unit, absolute, inclusive)

    def round(self, freq: _FixedFrequency='s') -> pl.Expr:
        """Round to the nearest point on a fixed time grid, breaking ties toward an even tick.

        Parameters
        ----------
        freq : str | datetime.timedelta | pandas fixed offset
            Positive fixed grid, for example '15min' or timedelta(minutes=15). With pandas
            installed, accept Timedelta and exact Nano, Micro, Milli, Second, Minute, Hour or Day
            offsets. A single value applied to the entire column.

        Returns
        -------
        pl.Expr
            A native expression evaluated by Polars in select or collect.

        Raises
        ------
        TypeError
            Creating the expression rejects an unsupported Python option type,
            including a boolean passed to a numeric option.
        ValueError
            Creating the expression rejects an invalid Python option, field,
            timezone, or localization policy.
        OverflowError
            A literal Python argument exceeds the supported native integer range
            when creating the expression.
        polars.exceptions.ComputeError
            Unsupported input dtypes fail during planning; invalid values,
            precision loss, localization failures, or unit overflow fail during
            select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Examples
        --------

        For Expr.pldt.round, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/expressions-operations.html#reader-expr-second-grid
        """
        return _period_operation(self, "round", None, freq, 0, False, "pldt.round")

    def ceil(self, freq: _FixedFrequency='s') -> pl.Expr:
        """Round up to the first point on a fixed time grid at or after each date.

        Parameters
        ----------
        freq : str | datetime.timedelta | pandas fixed offset
            Positive fixed grid, for example '15min' or timedelta(minutes=15). With pandas
            installed, accept Timedelta and exact Nano, Micro, Milli, Second, Minute, Hour or Day
            offsets. A single value applied to the entire column.

        Returns
        -------
        pl.Expr
            A native expression evaluated by Polars in select or collect.

        Raises
        ------
        TypeError
            Creating the expression rejects an unsupported Python option type,
            including a boolean passed to a numeric option.
        ValueError
            Creating the expression rejects an invalid Python option, field,
            timezone, or localization policy.
        OverflowError
            A literal Python argument exceeds the supported native integer range
            when creating the expression.
        polars.exceptions.ComputeError
            Unsupported input dtypes fail during planning; invalid values,
            precision loss, localization failures, or unit overflow fail during
            select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Examples
        --------

        For Expr.pldt.ceil, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/expressions-operations.html#reader-expr-second-grid
        """
        return _period_operation(self, "round", None, freq, 1, False, "pldt.ceil")

    def floor(self, freq: _FixedFrequency='s') -> pl.Expr:
        """Round down to the last point on a fixed time grid at or before each date.

        Parameters
        ----------
        freq : str | datetime.timedelta | pandas fixed offset
            Positive fixed grid, for example '15min' or timedelta(minutes=15). With pandas
            installed, accept Timedelta and exact Nano, Micro, Milli, Second, Minute, Hour or Day
            offsets. A single value applied to the entire column.

        Returns
        -------
        pl.Expr
            A native expression evaluated by Polars in select or collect.

        Raises
        ------
        TypeError
            Creating the expression rejects an unsupported Python option type,
            including a boolean passed to a numeric option.
        ValueError
            Creating the expression rejects an invalid Python option, field,
            timezone, or localization policy.
        OverflowError
            A literal Python argument exceeds the supported native integer range
            when creating the expression.
        polars.exceptions.ComputeError
            Unsupported input dtypes fail during planning; invalid values,
            precision loss, localization failures, or unit overflow fail during
            select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Examples
        --------

        For Expr.pldt.floor, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/expressions-operations.html#reader-expr-second-grid
        """
        return _period_operation(self, "round", None, freq, 2, False, "pldt.floor")

    def add_delta(self, delta: _DeltaInput) -> pl.Expr:
        """Build a native Expr from concrete ordinary Delta snapshots.

        Parameters
        ----------
        delta : Delta or one-dimensional Delta collection
            Actual Delta scalar or equal-length Delta values. All absolute fields and relative nanoseconds
            remain intact; source data is not modified.

        Returns
        -------
        pl.Expr
            A native expression evaluated by Polars in select or collect.

        Raises
        ------
        TypeError
            Creating the expression rejects an unsupported Python option type,
            including a boolean passed to a numeric option.
        ValueError
            Creating the expression rejects an invalid Python option, field,
            timezone, or localization policy.
        OverflowError
            A literal Python argument exceeds the supported native integer range
            when creating the expression.
        polars.exceptions.ComputeError
            Unsupported input dtypes fail during planning; invalid values,
            precision loss, localization failures, or unit overflow fail during
            select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Examples
        --------

        For Expr.pldt.add_delta, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/expressions-operations.html#expr-apply-concrete-delta
        """
        return _delta_expression(self._expr, delta, False)

    def sub_delta(self, delta: _DeltaInput) -> pl.Expr:
        """Build a native Expr reversing only relative Delta quantities.

        Parameters
        ----------
        delta : Delta or one-dimensional Delta collection
            Actual Delta scalar or equal-length Delta values. All absolute fields and relative nanoseconds
            remain intact; source data is not modified.

        Returns
        -------
        pl.Expr
            A native expression evaluated by Polars in select or collect.

        Raises
        ------
        TypeError
            Creating the expression rejects an unsupported Python option type,
            including a boolean passed to a numeric option.
        ValueError
            Creating the expression rejects an invalid Python option, field,
            timezone, or localization policy.
        OverflowError
            A literal Python argument exceeds the supported native integer range
            when creating the expression.
        polars.exceptions.ComputeError
            Unsupported input dtypes fail during planning; invalid values,
            precision loss, localization failures, or unit overflow fail during
            select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Examples
        --------

        For Expr.pldt.sub_delta, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/expressions-operations.html#reader-expr-subtract-delta
        """
        return _delta_expression(self._expr, delta, True)

    def replace(self, year: _ExprOptionalField=None, month: _ExprOptionalField=None, day: _ExprOptionalField=None, hour: _ExprOptionalField=None, minute: _ExprOptionalField=None, second: _ExprOptionalField=None, microsecond: _ExprOptionalField=None, nanosecond: _ExprOptionalField=None, tzinfo: _Zone=_UNCHANGED_ZONE, *, ambiguous: _ExprAmbiguous='raise', nonexistent: _Nonexistent='raise') -> pl.Expr:
        """Strictly merge date fields; omitted tzinfo retains, None removes the zone.

        Parameters
        ----------
        year : integer or one-dimensional integer collection or None or polars.Expr
            Set the calendar year when supplied. Zero, negative and wide years depend on the
            date unit and chosen timezone.
        month : integer or one-dimensional integer collection or None or polars.Expr
            Set the month using 1 through 12. None keeps the current month.
        day : integer or one-dimensional integer collection or None or polars.Expr
            Set the day of the month using 1 through 31. None keeps the current day.
        hour : integer or one-dimensional integer collection or None or polars.Expr
            Set the local hour using 0 through 23. None keeps the current hour.
        minute : integer or one-dimensional integer collection or None or polars.Expr
            Set the local minute using 0 through 59. None keeps the current minute.
        second : integer or one-dimensional integer collection or None or polars.Expr
            Set the local second using 0 through 59. None keeps the current second.
        microsecond : integer or one-dimensional integer collection or None or polars.Expr
            Set the microsecond field using 0 through 999999. None keeps it. A supplied
            microsecond clears the previous nanosecond tail unless you supply nanosecond as
            well.
        nanosecond : integer or one-dimensional integer collection or None or polars.Expr
            Set the additional nanosecond tail using 0 through 999. None keeps the tail unless
            microsecond is set.
        tzinfo : str, datetime.tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Omit tzinfo to keep the current zone. Pass None to remove the zone while keeping the
            local clock. A supplied timezone assigns that zone to the edited clock fields.
        ambiguous : str, bool, one-dimensional boolean mask or polars.Expr
            Choose 'raise' (default), 'NaT', 'infer', a boolean or a same-length boolean mask.
            True selects the earlier occurrence and False selects the later one. In
            Europe/Dublin, True selects summer standard time and False selects
            winter time with negative DST. Infer uses the order of the input rows. A Boolean
            expression can supply the mask.
        nonexistent : str or datetime.timedelta
            Choose 'raise' (default), 'NaT', 'shift_forward', 'shift_backward', or a single
            timedelta. The shift choices use the closest valid boundary at the current
            precision.

        Returns
        -------
        pl.Expr
            A native expression evaluated by Polars in select or collect.

        Raises
        ------
        TypeError
            Creating the expression rejects an unsupported Python option type,
            including a boolean passed to a numeric option.
        ValueError
            Creating the expression rejects an invalid Python option, field,
            timezone, or localization policy.
        OverflowError
            A literal Python argument exceeds the supported native integer range
            when creating the expression.
        polars.exceptions.ComputeError
            Unsupported input dtypes fail during planning; invalid values,
            precision loss, localization failures, or unit overflow fail during
            select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        None keeps an optional field. An explicit zero sets a clock field to zero.
        A supplied year, month or day must form a real date.
        A scalar applies to each row. One-dimensional inputs pair by position and must match the source length, including missing rows.

        Examples
        --------
        >>> import polars as pl
        >>> import rstimes.pldt
        >>> frame = pl.DataFrame([pl.Series('event', ['2024-01-31', None]).str.to_datetime(time_unit='us')])
        >>> expr = pl.col('event').pldt.replace(day=28, month=2)
        >>> dates = frame.select(expr)['event']
        >>> print(dates.dt.date().cast(pl.String).to_list())
        ['2024-02-28', None]
        """
        return _date_operation(self, "replace", (year, month, day, hour, minute, second, microsecond, nanosecond),
                               "pldt.replace", tzinfo=tzinfo, ambiguous=ambiguous, nonexistent=nonexistent)

    def __init__(self, expr: pl.Expr) -> None:
        """Initialize the registered Expr.pldt namespace without collecting data.

        Parameters
        ----------
        expr : pl.Expr
            Native Polars Expr retained by this namespace.

        Returns
        -------
        None
            Initializes the namespace wrapper; no result expression is returned.
        """
        self._expr = expr

    def fromisoformat(self, *, tz: _Zone=None, unit: _Unit | None=None, ambiguous: _ExprAmbiguous='raise', nonexistent: _Nonexistent='raise') -> pl.Expr:
        """Parse a strict ISO String Expr with a fixed unit/timezone schema.

        Parameters
        ----------
        tz : str, datetime.tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Use an IANA name, ZoneInfo or a representable standard fixed offset. Give an explicit output
            timezone if ISO text contains a timezone. This is checked when reading the values.
        unit : {"ms", "us", "ns"} or None
            Use ms/us/ns for String input, including whole-second text and String columns containing
            only nulls. This is checked when the schema is resolved. A Null input uses milliseconds if
            no unit is given.
        ambiguous : str, bool, one-dimensional boolean mask or polars.Expr
            Choose 'raise' (default), 'NaT', 'infer', a boolean or a same-length boolean mask.
            True selects the earlier occurrence and False selects the later one. In
            Europe/Dublin, True selects summer standard time and False selects
            winter time with negative DST. Infer uses the order of the input rows. A Boolean
            expression can supply the mask.
        nonexistent : str or datetime.timedelta
            Choose 'raise' (default), 'NaT', 'shift_forward', 'shift_backward', or a single
            timedelta. The shift choices use the closest valid boundary at the current
            precision.

        Returns
        -------
        pl.Expr
            A native expression evaluated by Polars in select or collect.

        Raises
        ------
        TypeError
            Creating the expression rejects an unsupported Python option type,
            including a boolean passed to a numeric option.
        ValueError
            Creating the expression rejects an invalid Python option, field,
            timezone, or localization policy.
        OverflowError
            A literal Python argument exceeds the supported native integer range
            when creating the expression.
        polars.exceptions.ComputeError
            Unsupported input dtypes fail during planning; invalid values,
            precision loss, localization failures, or unit overflow fail during
            select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Examples
        --------

        For Expr.pldt.fromisoformat, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/expressions.html#reader-expr-iso-text
        """
        return _iso_expression(self._expr, tz=tz, unit=unit, ambiguous=ambiguous, nonexistent=nonexistent)

    def combine(self, time: _CombineTime | pl.Expr=None, *, tz: _Zone=None, unit: _Unit | None=None, ambiguous: _ExprAmbiguous='raise', nonexistent: _Nonexistent='raise') -> pl.Expr:
        """Compose a date Expr with a native clock, keeping a fixed schema.

        Parameters
        ----------
        time : time, date-like value, clock column or None or polars.Expr
            Clock fields and an optional source zone. A Python time can supply a timezone. A
            Polars Time column supplies native nanosecond fields. A scalar None means midnight.
            Null positions in a clock column remain null.
        tz : str, datetime.tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Use an IANA name, ZoneInfo or a representable standard fixed offset. An explicit timezone
            attaches to the combined local clock. A typed Datetime clock can supply its timezone. If a
            String clock contains a timezone, give an explicit target.
        unit : {"ms", "us", "ns"} or None
            Choose ms, us or ns. A future clock column of Time, Datetime(ns), String or
            floating-point seconds requires an explicit unit. A Python time commonly defaults to
            us. The result must fit the output unit exactly.
        ambiguous : str, bool, one-dimensional boolean mask or polars.Expr
            Choose 'raise' (default), 'NaT', 'infer', a boolean or a same-length boolean mask.
            True selects the earlier occurrence and False selects the later one. In
            Europe/Dublin, True selects summer standard time and False selects
            winter time with negative DST. Infer uses the order of the input rows. A Boolean
            expression can supply the mask.
        nonexistent : str or datetime.timedelta
            Choose 'raise' (default), 'NaT', 'shift_forward', 'shift_backward', or a single
            timedelta. The shift choices use the closest valid boundary at the current
            precision.

        Returns
        -------
        pl.Expr
            A native expression evaluated by Polars in select or collect.

        Raises
        ------
        TypeError
            Creating the expression rejects an unsupported Python option type,
            including a boolean passed to a numeric option.
        ValueError
            Creating the expression rejects an invalid Python option, field,
            timezone, or localization policy.
        OverflowError
            A literal Python argument exceeds the supported native integer range
            when creating the expression.
        polars.exceptions.ComputeError
            Unsupported input dtypes fail during planning; invalid values,
            precision loss, localization failures, or unit overflow fail during
            select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Examples
        --------

        For Expr.pldt.combine, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/expressions.html#reader-expr-combine-clock
        """
        return _combine_expression(self._expr, time, tz=tz, unit=unit,
                                    ambiguous=ambiguous, nonexistent=nonexistent)

    def fromordinal(self, *, tz: _Zone=None, unit: _Unit='us', ambiguous: _ExprAmbiguous='raise', nonexistent: _Nonexistent='raise') -> pl.Expr:
        """Build dates from Gregorian day numbers, with 1 for January 1 of year 1.

        Parameters
        ----------
        tz : str, datetime.tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Use an IANA name, a ZoneInfo object or a fixed offset that Polars can represent.
            Attach this timezone at the computed local midnight. With None, return naive dates.
        unit : {"ms", "us", "ns"}, default "us"
            Output ms/us/ns, normally the us default shown in the signature. Unit capacity limits the true
            final date; no automatic fallback. Explicit None is not accepted.
        ambiguous : str, bool, one-dimensional boolean mask or polars.Expr
            Choose 'raise' (default), 'NaT', 'infer', a boolean or a same-length boolean mask.
            True selects the earlier occurrence and False selects the later one. In
            Europe/Dublin, True selects summer standard time and False selects
            winter time with negative DST. Infer uses the order of the input rows. A Boolean
            expression can supply the mask.
        nonexistent : str or datetime.timedelta
            Choose 'raise' (default), 'NaT', 'shift_forward', 'shift_backward', or a single
            timedelta. The shift choices use the closest valid boundary at the current
            precision.

        Returns
        -------
        pl.Expr
            A native expression evaluated by Polars in select or collect.

        Raises
        ------
        TypeError
            Creating the expression rejects an unsupported Python option type,
            including a boolean passed to a numeric option.
        ValueError
            Creating the expression rejects an invalid Python option, field,
            timezone, or localization policy.
        OverflowError
            A literal Python argument exceeds the supported native integer range
            when creating the expression.
        polars.exceptions.ComputeError
            Unsupported input dtypes fail during planning; invalid values,
            precision loss, localization failures, or unit overflow fail during
            select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.
        """
        return _calendar_expression("ordinal", (self._expr,), tz=tz, unit=unit,
                                    ambiguous=ambiguous, nonexistent=nonexistent)

    def fromisocalendar(self, week: _ExprCalendarInput, weekday: _ExprCalendarInput, *, tz: _Zone=None, unit: _Unit='us', ambiguous: _ExprAmbiguous='raise', nonexistent: _Nonexistent='raise') -> pl.Expr:
        """Build dates from ISO week-years, week numbers and weekdays.

        Parameters
        ----------
        week : integer or one-dimensional integer collection or None or polars.Expr
            Integer day-of-year/ISO-week component, scalar or equal-length column. Values below 1 fail;
            approved upper convenience selection is retained. An explicit missing component makes a
            missing row.
        weekday : integer or one-dimensional integer collection or None or polars.Expr
            ISO weekday: Monday 1 through Sunday 7. Values below 1 fail, values above 7 select Sunday; an
            explicit missing component makes a missing row.
        tz : str, datetime.tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Use an IANA name, a ZoneInfo object or a fixed offset that Polars can represent.
            Attach this timezone at the computed local midnight. With None, return naive dates.
        unit : {"ms", "us", "ns"}, default "us"
            Output ms/us/ns, normally the us default shown in the signature. Unit capacity limits the true
            final date; no automatic fallback. Explicit None is not accepted.
        ambiguous : str, bool, one-dimensional boolean mask or polars.Expr
            Choose 'raise' (default), 'NaT', 'infer', a boolean or a same-length boolean mask.
            True selects the earlier occurrence and False selects the later one. In
            Europe/Dublin, True selects summer standard time and False selects
            winter time with negative DST. Infer uses the order of the input rows. A Boolean
            expression can supply the mask.
        nonexistent : str or datetime.timedelta
            Choose 'raise' (default), 'NaT', 'shift_forward', 'shift_backward', or a single
            timedelta. The shift choices use the closest valid boundary at the current
            precision.

        Returns
        -------
        pl.Expr
            A native expression evaluated by Polars in select or collect.

        Raises
        ------
        TypeError
            Creating the expression rejects an unsupported Python option type,
            including a boolean passed to a numeric option.
        ValueError
            Creating the expression rejects an invalid Python option, field,
            timezone, or localization policy.
        OverflowError
            A literal Python argument exceeds the supported native integer range
            when creating the expression.
        polars.exceptions.ComputeError
            Unsupported input dtypes fail during planning; invalid values,
            precision loss, localization failures, or unit overflow fail during
            select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.
        """
        return _calendar_expression("iso", (self._expr, week, weekday), tz=tz, unit=unit,
                                    ambiguous=ambiguous, nonexistent=nonexistent)

    def fromdayofyear(self, doy: _ExprCalendarInput, *, tz: _Zone=None, unit: _Unit='us', ambiguous: _ExprAmbiguous='raise', nonexistent: _Nonexistent='raise') -> pl.Expr:
        """Build dates from years and their one-based day numbers.

        Parameters
        ----------
        doy : integer or one-dimensional integer collection or None or polars.Expr
            Integer day-of-year/ISO-week component, scalar or equal-length column. Values below 1 fail;
            approved upper convenience selection is retained. An explicit missing component makes a
            missing row.
        tz : str, datetime.tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Use an IANA name, a ZoneInfo object or a fixed offset that Polars can represent.
            Attach this timezone at the computed local midnight. With None, return naive dates.
        unit : {"ms", "us", "ns"}, default "us"
            Output ms/us/ns, normally the us default shown in the signature. Unit capacity limits the true
            final date; no automatic fallback. Explicit None is not accepted.
        ambiguous : str, bool, one-dimensional boolean mask or polars.Expr
            Choose 'raise' (default), 'NaT', 'infer', a boolean or a same-length boolean mask.
            True selects the earlier occurrence and False selects the later one. In
            Europe/Dublin, True selects summer standard time and False selects
            winter time with negative DST. Infer uses the order of the input rows. A Boolean
            expression can supply the mask.
        nonexistent : str or datetime.timedelta
            Choose 'raise' (default), 'NaT', 'shift_forward', 'shift_backward', or a single
            timedelta. The shift choices use the closest valid boundary at the current
            precision.

        Returns
        -------
        pl.Expr
            A native expression evaluated by Polars in select or collect.

        Raises
        ------
        TypeError
            Creating the expression rejects an unsupported Python option type,
            including a boolean passed to a numeric option.
        ValueError
            Creating the expression rejects an invalid Python option, field,
            timezone, or localization policy.
        OverflowError
            A literal Python argument exceeds the supported native integer range
            when creating the expression.
        polars.exceptions.ComputeError
            Unsupported input dtypes fail during planning; invalid values,
            precision loss, localization failures, or unit overflow fail during
            select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.
        """
        return _calendar_expression("doy", (self._expr, doy), tz=tz, unit=unit,
                                    ambiguous=ambiguous, nonexistent=nonexistent)

    def parse(self, *, unit: _Unit | None=None, tz: _Zone=None, default: _DateValue=None, yearfirst: _Boolean | None=None, dayfirst: _Boolean | None=None, isoformat: _Boolean=True, strict: _Boolean=False, cfg: Configs | None=None, ambiguous: _ExprAmbiguous='raise', nonexistent: _Nonexistent='raise') -> pl.Expr:
        """Freeze shared String parsing rules and a static output schema.

        Parameters
        ----------
        unit : {"ms", "us", "ns"} or None
            Use ms/us/ns for String input, even for a String column containing only nulls. Without a
            unit, Datetime keeps its declared unit, Date and Null use milliseconds, and numeric ticks
            use nanoseconds. A missing unit for String is rejected when the schema is resolved.
        tz : str, datetime.tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Use an IANA name, ZoneInfo or a representable standard fixed offset. Give an explicit output
            timezone if text contains a timezone. This is checked when reading the values.
        default : date-like value or None
            Supply a complete fallback date. The expression prepares it at creation and uses it
            for missing calendar fields or a two-digit year. Clock, timezone and fold come from the input.
        yearfirst : bool or None
            Prefer the year as the first field in an ambiguous date. None uses the Configs
            setting when present, or True otherwise.
        dayfirst : bool or None
            Prefer the day before the month in an ambiguous numeric date. None uses the Configs
            setting when present, or False otherwise.
        isoformat : bool
            Try ISO first and then shared ordinary parsing when needed; this is not ISO-only validation.
        strict : bool
            Validate explicit parsed date/clock fields and conflicts; it does not replace the regional DST
            policies.
        cfg : Configs or None
            Shared Configs word/region rules. None uses the existing defaults; Expr freezes effective
            rules when it is created.
        ambiguous : str, bool, one-dimensional boolean mask or polars.Expr
            Choose 'raise' (default), 'NaT', 'infer', a boolean or a same-length boolean mask.
            True selects the earlier occurrence and False selects the later one. In
            Europe/Dublin, True selects summer standard time and False selects
            winter time with negative DST. Infer uses the order of the input rows. A Boolean
            expression can supply the mask.
        nonexistent : str or datetime.timedelta
            Choose 'raise' (default), 'NaT', 'shift_forward', 'shift_backward', or a single
            timedelta. The shift choices use the closest valid boundary at the current
            precision.

        Returns
        -------
        pl.Expr
            A native expression evaluated by Polars in select or collect.

        Raises
        ------
        TypeError
            Creating the expression rejects an unsupported Python option type,
            including a boolean passed to a numeric option.
        ValueError
            Creating the expression rejects an invalid Python option, field,
            timezone, or localization policy.
        OverflowError
            A literal Python argument exceeds the supported native integer range
            when creating the expression.
        polars.exceptions.ComputeError
            Unsupported input dtypes fail during planning; invalid values,
            precision loss, localization failures, or unit overflow fail during
            select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Examples
        --------
        >>> import polars as pl
        >>> import rstimes.pldt
        >>> frame = pl.DataFrame([pl.Series('event', ['1970-01-01T00:00:00.000000001', None])])
        >>> expr = pl.col('event').pldt.parse(unit='ns')
        >>> dates = frame.select(expr)['event']
        >>> print(dates.to_physical().to_list())
        [1, None]
        """
        return _text_expression(self._expr, unit=unit, tz=tz, default=default,
                                yearfirst=yearfirst, dayfirst=dayfirst,
                                isoformat=isoformat, strict=strict, cfg=cfg,
                                ambiguous=ambiguous, nonexistent=nonexistent)

    def strptime(self, fmt: str, *, tz: _Zone=None, unit: _Unit | None=None, cfg: Configs | None=None, ambiguous: _ExprAmbiguous='raise', nonexistent: _Nonexistent='raise') -> pl.Expr:
        """Parse text with a format and a known output unit.

        Parameters
        ----------
        fmt : str
            Parsing format. An active %f reads fractional seconds through nanoseconds. A literal %%f
            matches text. %Z uses the explicit Configs rules.
        tz : str, datetime.tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Use an IANA name, ZoneInfo or a representable standard fixed offset. Formats with an active
            timezone directive require an explicit output timezone when creating the expression.
        unit : {"ms", "us", "ns"} or None
            Use ms/us/ns. An active %f fractional-second directive requires a unit when creating the
            expression. Formats without that directive default to microseconds, including a literal %%f.
            Choosing a coarser unit truncates fractional digits at output.
        cfg : Configs or None
            Shared Configs word/region rules. None uses the existing defaults; Expr freezes effective
            rules when it is created.
        ambiguous : str, bool, one-dimensional boolean mask or polars.Expr
            Choose 'raise' (default), 'NaT', 'infer', a boolean or a same-length boolean mask.
            True selects the earlier occurrence and False selects the later one. In
            Europe/Dublin, True selects summer standard time and False selects
            winter time with negative DST. Infer uses the order of the input rows. A Boolean
            expression can supply the mask.
        nonexistent : str or datetime.timedelta
            Choose 'raise' (default), 'NaT', 'shift_forward', 'shift_backward', or a single
            timedelta. The shift choices use the closest valid boundary at the current
            precision.

        Returns
        -------
        pl.Expr
            A native expression evaluated by Polars in select or collect.

        Raises
        ------
        TypeError
            Creating the expression rejects an unsupported Python option type,
            including a boolean passed to a numeric option.
        ValueError
            Creating the expression rejects an invalid Python option, field,
            timezone, or localization policy.
        OverflowError
            A literal Python argument exceeds the supported native integer range
            when creating the expression.
        polars.exceptions.ComputeError
            Unsupported input dtypes fail during planning; invalid values,
            precision loss, localization failures, or unit overflow fail during
            select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Examples
        --------
        >>> import polars as pl
        >>> import rstimes.pldt
        >>> frame = pl.DataFrame([pl.Series('event', ['1970-01-01 00:00:00.123456789', None])])
        >>> expr = pl.col('event').pldt.strptime('%Y-%m-%d %H:%M:%S.%f', unit='ns')
        >>> dates = frame.select(expr)['event']
        >>> print(dates.to_physical().to_list())
        [123456789, None]
        """
        return _text_expression(self._expr, fmt=fmt, unit=unit, tz=tz, cfg=cfg,
                                ambiguous=ambiguous, nonexistent=nonexistent)

    def fromseconds(self, *, tz: _Zone=None, unit: _Unit | None=None, ambiguous: _ExprAmbiguous='raise', nonexistent: _Nonexistent='raise') -> pl.Expr:
        """Build a date expression from a column of seconds measured on a local clock.

        Parameters
        ----------
        tz : str, tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Attach this zone to the clock fields counted from midnight on 1970-01-01.
            With None, the clock fields remain timezone-naive.
        unit : {"ms", "us", "ns"} or None
            Store the result at this resolution. An integer column defaults to
            "us". Give a unit for a floating-point column so Polars can plan its dtype.
        ambiguous : str, bool or boolean column
            Choose how to handle a repeated local time. The default raises an error.
            Use "NaT", "infer", a boolean, or a same-length boolean mask, including a Boolean expression.
        nonexistent : str or datetime.timedelta
            Choose how to handle a missing local time. The default raises an error.
            Use "NaT", "shift_forward", "shift_backward", or one timedelta.

        Returns
        -------
        polars.Expr
            A native expression that evaluates to dates with the source column name
            and null positions.

        Notes
        -----
        A requested unit must represent every result exactly. Use a finer unit
        when seconds carry additional fractional digits. Python option errors can
        occur when the expression is created. Polars reports schema and row errors
        when it plans or evaluates the expression. Use fromtimestamp to convert
        POSIX instants into a target timezone.

        Examples
        --------
        >>> import polars as pl
        >>> import rstimes.pldt
        >>> frame = pl.DataFrame({"seconds": [1, None, -1]})
        >>> expr = pl.col("seconds").pldt.fromseconds(unit="ms")
        >>> dates = frame.select(expr)["seconds"]
        >>> dates.to_physical().to_list()
        [1000, None, -1000]
        """
        return _numeric_expression(self._expr, 'seconds', tz=tz, unit=unit, ambiguous=ambiguous, nonexistent=nonexistent, entry="Pldt.fromseconds")

    def frommicroseconds(self, *, tz: _Zone=None, unit: _Unit | None=None, ambiguous: _ExprAmbiguous='raise', nonexistent: _Nonexistent='raise') -> pl.Expr:
        """Build dates from integer microseconds measured on a local clock.

        Parameters
        ----------
        tz : str, datetime.tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Use an IANA name, a ZoneInfo object or a fixed offset that Polars can represent.
            Attach this zone to the local clock fields counted from midnight on 1970-01-01. With
            None, the result is timezone-naive.
        unit : {"ms", "us", "ns"} or None
            Choose ms, us or ns for the output. None selects us. The input is an integer
            microsecond column, and the result must fit the output unit exactly.
        ambiguous : str, bool, one-dimensional boolean mask or polars.Expr
            Choose 'raise' (default), 'NaT', 'infer', a boolean or a same-length boolean mask.
            True selects the earlier occurrence and False selects the later one. In
            Europe/Dublin, True selects summer standard time and False selects
            winter time with negative DST. Infer uses the order of the input rows. A Boolean
            expression can supply the mask.
        nonexistent : str or datetime.timedelta
            Choose 'raise' (default), 'NaT', 'shift_forward', 'shift_backward', or a single
            timedelta. The shift choices use the closest valid boundary at the current
            precision.

        Returns
        -------
        pl.Expr
            A native expression evaluated by Polars in select or collect.

        Raises
        ------
        TypeError
            Creating the expression rejects an unsupported Python option type,
            including a boolean passed to a numeric option.
        ValueError
            Creating the expression rejects an invalid Python option, field,
            timezone, or localization policy.
        OverflowError
            A literal Python argument exceeds the supported native integer range
            when creating the expression.
        polars.exceptions.ComputeError
            Unsupported input dtypes fail during planning; invalid values,
            precision loss, localization failures, or unit overflow fail during
            select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Examples
        --------
        >>> import polars as pl
        >>> import rstimes.pldt
        >>> frame = pl.DataFrame([pl.Series('event', [1, None, -1])])
        >>> expr = pl.col('event').pldt.frommicroseconds(unit='ns')
        >>> dates = frame.select(expr)['event']
        >>> print(dates.to_physical().to_list())
        [1000, None, -1000]
        """
        return _numeric_expression(self._expr, 'micros', tz=tz, unit=unit, ambiguous=ambiguous, nonexistent=nonexistent, entry="Pldt.frommicroseconds")

    def fromtimestamp(self, *, tz: _Zone=None, unit: _Unit | None=None) -> pl.Expr:
        """Convert POSIX seconds to clock fields in the target timezone.

        Parameters
        ----------
        tz : str, datetime.tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Use an IANA name, a ZoneInfo object or a fixed offset that Polars can represent.
            Display each POSIX instant in this timezone. With None, use the system's local clock
            and return a timezone-naive column.
        unit : {"ms", "us", "ns"} or None
            Choose ms, us or ns for the output. An integer source defaults to us. Give an
            explicit unit for floating-point seconds. Every value must fit the chosen resolution
            exactly.

        Returns
        -------
        pl.Expr
            A native expression evaluated by Polars in select or collect.

        Raises
        ------
        TypeError
            Creating the expression rejects an unsupported Python option type,
            including a boolean passed to a numeric option.
        ValueError
            Creating the expression rejects an invalid Python option, field,
            timezone, or localization policy.
        OverflowError
            A literal Python argument exceeds the supported native integer range
            when creating the expression.
        polars.exceptions.ComputeError
            Unsupported input dtypes fail during planning; invalid values,
            precision loss, localization failures, or unit overflow fail during
            select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Examples
        --------
        >>> import polars as pl
        >>> import rstimes.pldt
        >>> frame = pl.DataFrame([pl.Series('event', [0, None])])
        >>> expr = pl.col('event').pldt.fromtimestamp(tz='Asia/Tokyo', unit='us')
        >>> dates = frame.select(expr)['event']
        >>> print(dates.dt.strftime('%Y-%m-%d %H:%M %z').to_list())
        ['1970-01-01 09:00 +0900', None]
        """
        return _numeric_expression(self._expr, ("local_timestamp" if tz is None else "timestamp"), tz=tz, unit=unit, entry="Pldt.fromtimestamp")

    def utcfromtimestamp(self, *, unit: _Unit | None=None) -> pl.Expr:
        """Convert POSIX seconds to timezone-aware UTC dates.

        Parameters
        ----------
        unit : {"ms", "us", "ns"} or None
            Choose ms, us or ns for the output. An integer source defaults to us. Give an
            explicit unit for floating-point seconds. Every value must fit the chosen resolution
            exactly.

        Returns
        -------
        pl.Expr
            A native expression evaluated by Polars in select or collect.

        Raises
        ------
        TypeError
            Creating the expression rejects an unsupported Python option type,
            including a boolean passed to a numeric option.
        ValueError
            Creating the expression rejects an invalid Python option, field,
            timezone, or localization policy.
        OverflowError
            A literal Python argument exceeds the supported native integer range
            when creating the expression.
        polars.exceptions.ComputeError
            Unsupported input dtypes fail during planning; invalid values,
            precision loss, localization failures, or unit overflow fail during
            select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.
        """
        return _numeric_expression(self._expr, 'utc_timestamp', tz=timezone.utc, unit=unit, entry="Pldt.utcfromtimestamp")

    def fromdate(self, *, tz: _Zone=None, unit: _Unit | None=None, ambiguous: _ExprAmbiguous='raise', nonexistent: _Nonexistent='raise') -> pl.Expr:
        """Take each source's local calendar date at midnight.

        Parameters
        ----------
        tz : str, datetime.tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Use an IANA name, ZoneInfo or a representable standard fixed offset. Use the source's local
            date. With None the result is naive at midnight. An explicit zone attaches at that midnight.
        unit : {"ms", "us", "ns"} or None
            Storage resolution ms/us/ns. Date inputs default to milliseconds. Datetime columns keep
            their declared unit.
        ambiguous : str, bool, one-dimensional boolean mask or polars.Expr
            Choose 'raise' (default), 'NaT', 'infer', a boolean or a same-length boolean mask.
            True selects the earlier occurrence and False selects the later one. In
            Europe/Dublin, True selects summer standard time and False selects
            winter time with negative DST. Infer uses the order of the input rows. A Boolean
            expression can supply the mask.
        nonexistent : str or datetime.timedelta
            Choose 'raise' (default), 'NaT', 'shift_forward', 'shift_backward', or a single
            timedelta. The shift choices use the closest valid boundary at the current
            precision.

        Returns
        -------
        pl.Expr
            A native expression evaluated by Polars in select or collect.

        Raises
        ------
        TypeError
            Creating the expression rejects an unsupported Python option type,
            including a boolean passed to a numeric option.
        ValueError
            Creating the expression rejects an invalid Python option, field,
            timezone, or localization policy.
        OverflowError
            A literal Python argument exceeds the supported native integer range
            when creating the expression.
        polars.exceptions.ComputeError
            Unsupported input dtypes fail during planning; invalid values,
            precision loss, localization failures, or unit overflow fail during
            select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.
        """
        return _date_expression(self._expr, "date", tz=tz, unit=unit,
                                  ambiguous=ambiguous, nonexistent=nonexistent)

    def fromdatetime(self, *, tz: _Zone=None, unit: _Unit | None=None, ambiguous: _ExprAmbiguous='raise', nonexistent: _Nonexistent='raise') -> pl.Expr:
        """Read the complete source clock fields and keep the source zone by default.

        Parameters
        ----------
        tz : str, datetime.tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Use an IANA name, ZoneInfo or a representable standard fixed offset. Omit tz or pass None to
            keep the source timezone and instant. An explicit zone reinterprets the source's local clock
            fields in that zone.
        unit : {"ms", "us", "ns"} or None
            Storage resolution ms/us/ns. Datetime columns keep their declared unit.
        ambiguous : str, bool, one-dimensional boolean mask or polars.Expr
            Choose 'raise' (default), 'NaT', 'infer', a boolean or a same-length boolean mask.
            True selects the earlier occurrence and False selects the later one. In
            Europe/Dublin, True selects summer standard time and False selects
            winter time with negative DST. Infer uses the order of the input rows. A Boolean
            expression can supply the mask.
        nonexistent : str or datetime.timedelta
            Choose 'raise' (default), 'NaT', 'shift_forward', 'shift_backward', or a single
            timedelta. The shift choices use the closest valid boundary at the current
            precision.

        Returns
        -------
        pl.Expr
            A native expression evaluated by Polars in select or collect.

        Raises
        ------
        TypeError
            Creating the expression rejects an unsupported Python option type,
            including a boolean passed to a numeric option.
        ValueError
            Creating the expression rejects an invalid Python option, field,
            timezone, or localization policy.
        OverflowError
            A literal Python argument exceeds the supported native integer range
            when creating the expression.
        polars.exceptions.ComputeError
            Unsupported input dtypes fail during planning; invalid values,
            precision loss, localization failures, or unit overflow fail during
            select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Examples
        --------

        For Expr.pldt.fromdatetime, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/expressions.html#reader-expr-datetime-source-zone
        """
        return _date_expression(self._expr, "datetime", tz=tz, unit=unit,
                                  ambiguous=ambiguous, nonexistent=nonexistent)

    def as_unit(self, unit: _Unit, round_ok: _Boolean=True) -> pl.Expr:
        """Return an Expr with statically selected ms/us/ns resolution.

        Parameters
        ----------
        unit : {"ms", "us", "ns"}
            Required target storage unit. Choose ms, us or ns.
        round_ok : bool
            True allows this explicit rescale to floor discarded precision toward earlier ticks; False
            requires an exact conversion.

        Returns
        -------
        pl.Expr
            Native Polars expression. Evaluate it to obtain a Polars Series with the target unit. The
            column name, timezone and nulls are retained.

        Raises
        ------
        TypeError
            Creating the expression rejects an unsupported type for unit or round_ok.
        ValueError
            Creating the expression rejects any unit string outside ms, us and ns.
        polars.exceptions.ComputeError
            During select or collect, a value would lose precision with round_ok=False,
            or would exceed the target unit's capacity even when rounding is allowed.

        Notes
        -----
        Schema planning for a Datetime input exposes the target unit and preserves
        the timezone without converting any row values. A conversion error can
        report the position within the batch being evaluated.

        Examples
        --------
        >>> import polars as pl
        >>> import rstimes.pldt
        >>> values = pl.Series("event", [-1500, None], dtype=pl.Datetime("ns", "UTC"))
        >>> frame = pl.DataFrame([values])
        >>> converted = pl.col("event").pldt.as_unit("us")
        >>> frame.select(converted)["event"].to_physical().to_list()
        [-2, None]
        >>> frame.lazy().select(converted).collect()["event"].to_physical().to_list()
        [-2, None]
        """
        entry = "Expr.pldt.as_unit"
        try:
            target = _unit(unit)
        except Exception as error:
            _raise_argument_context(error, entry, "unit", unit)
        round_ok = _bool_option(round_ok, entry, "round_ok")
        return register_plugin_function(plugin_path=_PLUGIN_PATH, function_name="pldt_as_unit",
                                        args=[self._expr], kwargs={"version": _WIRE_VERSION, "unit": target, "round_ok": round_ok}, is_elementwise=True)

    def tz_localize(self, tz: _Zone, ambiguous: _ExprAmbiguous='raise', nonexistent: _Nonexistent='raise') -> pl.Expr:
        """Interpret naive clocks, or remove a timezone while keeping clocks.

        Parameters
        ----------
        tz : str, datetime.tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Use an IANA name, ZoneInfo or a representable standard fixed offset. Attach the zone to
            naive local clocks. Pass None to remove the zone while keeping the local clock.
        ambiguous : str, bool, one-dimensional boolean mask or polars.Expr
            Choose 'raise' (default), 'NaT', 'infer', a boolean or a same-length boolean mask.
            True selects the earlier occurrence and False selects the later one. In
            Europe/Dublin, True selects summer standard time and False selects
            winter time with negative DST. Infer uses the order of the input rows. A Boolean
            expression can supply the mask.
        nonexistent : str or datetime.timedelta
            Choose 'raise' (default), 'NaT', 'shift_forward', 'shift_backward', or a single
            timedelta. The shift choices use the closest valid boundary at the current
            precision.

        Returns
        -------
        pl.Expr
            A native expression evaluated by Polars in select or collect.

        Raises
        ------
        TypeError
            Creating the expression rejects an unsupported Python option type,
            including a boolean passed to a numeric option.
        ValueError
            Creating the expression rejects an invalid Python option, field,
            timezone, or localization policy.
        OverflowError
            A literal Python argument exceeds the supported native integer range
            when creating the expression.
        polars.exceptions.ComputeError
            Unsupported input dtypes fail during planning; invalid values,
            precision loss, localization failures, or unit overflow fail during
            select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Examples
        --------

        For Expr.pldt.tz_localize, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/expressions-timezones-output.html#reader-expr-timezone-choices
        """
        return _tz_expr(self._expr, "localize", tz, ambiguous=ambiguous, nonexistent=nonexistent)

    def tz_convert(self, tz: _Zone) -> pl.Expr:
        """Preserve actual instants; None removes the UTC timezone metadata.

        Parameters
        ----------
        tz : str, datetime.tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Use an IANA name, ZoneInfo or a representable standard fixed offset. The source must be
            timezone-aware. Pass None to convert to UTC and then remove the zone. A target zone
            preserves the instant.

        Returns
        -------
        pl.Expr
            A native expression evaluated by Polars in select or collect.

        Raises
        ------
        TypeError
            Creating the expression rejects an unsupported Python option type,
            including a boolean passed to a numeric option.
        ValueError
            Creating the expression rejects an invalid Python option, field,
            timezone, or localization policy.
        OverflowError
            A literal Python argument exceeds the supported native integer range
            when creating the expression.
        polars.exceptions.ComputeError
            Unsupported input dtypes fail during planning; invalid values,
            precision loss, localization failures, or unit overflow fail during
            select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Examples
        --------

        For Expr.pldt.tz_convert, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/expressions-timezones-output.html#reader-expr-timezone-choices
        """
        return _tz_expr(self._expr, "convert", tz)

    def astimezone(self, tz: _Zone=None, *, ambiguous: _ExprAmbiguous='raise', nonexistent: _Nonexistent='raise') -> pl.Expr:
        """Convert to the target; naive input uses the process-local timezone.

        Parameters
        ----------
        tz : str, datetime.tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Use an IANA name, ZoneInfo or a representable standard fixed offset. Omit tz or pass None to
            use the system local timezone. A naive source is interpreted in the local timezone.
        ambiguous : str, bool, one-dimensional boolean mask or polars.Expr
            Choose 'raise' (default), 'NaT', 'infer', a boolean or a same-length boolean mask.
            True selects the earlier occurrence and False selects the later one. In
            Europe/Dublin, True selects summer standard time and False selects
            winter time with negative DST. Infer uses the order of the input rows. A Boolean
            expression can supply the mask.
        nonexistent : str or datetime.timedelta
            Choose 'raise' (default), 'NaT', 'shift_forward', 'shift_backward', or a single
            timedelta. The shift choices use the closest valid boundary at the current
            precision.

        Returns
        -------
        pl.Expr
            A native expression evaluated by Polars in select or collect.

        Raises
        ------
        TypeError
            Creating the expression rejects an unsupported Python option type,
            including a boolean passed to a numeric option.
        ValueError
            Creating the expression rejects an invalid Python option, field,
            timezone, or localization policy.
        OverflowError
            A literal Python argument exceeds the supported native integer range
            when creating the expression.
        polars.exceptions.ComputeError
            Unsupported input dtypes fail during planning; invalid values,
            precision loss, localization failures, or unit overflow fail during
            select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Examples
        --------

        For Expr.pldt.astimezone, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/expressions-timezones-output.html#reader-expr-timezone-choices
        """
        return _tz_expr(self._expr, "astimezone", tz, ambiguous=ambiguous, nonexistent=nonexistent)

    def tz_switch(self, targ_tz: _Zone, base_tz: _Zone=None, naive: _Boolean=False, *, ambiguous: _ExprAmbiguous='raise', nonexistent: _Nonexistent='raise') -> pl.Expr:
        """Convert with an explicit naive source zone, optionally removing target metadata.

        Parameters
        ----------
        targ_tz : str, datetime.tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Required target timezone. Use an IANA name, ZoneInfo or a representable standard fixed
            offset. Pass None to remove the timezone and keep local clocks. A non-None target converts
            the instant. naive=True removes a target timezone after conversion.
        base_tz : str, datetime.tzinfo or None
            Source timezone for a naive date when converting to a non-None target. It is required for
            that conversion. An aware source uses its own timezone. A supplied base_tz is validated
            before the input schema is known.
        naive : bool
            Remove target timezone metadata after the requested conversion when True.
        ambiguous : str, bool, one-dimensional boolean mask or polars.Expr
            Choose 'raise' (default), 'NaT', 'infer', a boolean or a same-length boolean mask.
            True selects the earlier occurrence and False selects the later one. In
            Europe/Dublin, True selects summer standard time and False selects
            winter time with negative DST. Infer uses the order of the input rows. A Boolean
            expression can supply the mask.
        nonexistent : str or datetime.timedelta
            Choose 'raise' (default), 'NaT', 'shift_forward', 'shift_backward', or a single
            timedelta. The shift choices use the closest valid boundary at the current
            precision.

        Returns
        -------
        pl.Expr
            A native expression evaluated by Polars in select or collect.

        Raises
        ------
        TypeError
            Creating the expression rejects an unsupported Python option type,
            including a boolean passed to a numeric option.
        ValueError
            Creating the expression rejects an invalid Python option, field,
            timezone, or localization policy.
        OverflowError
            A literal Python argument exceeds the supported native integer range
            when creating the expression.
        polars.exceptions.ComputeError
            Unsupported input dtypes fail during planning; invalid values,
            precision loss, localization failures, or unit overflow fail during
            select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Examples
        --------

        For Expr.pldt.tz_switch, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/expressions-timezones-output.html#reader-expr-timezone-choices
        """
        return _tz_expr(self._expr, "switch", targ_tz, base_tz, naive, ambiguous, nonexistent)
