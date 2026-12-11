"""Native Polars date columns and expression namespaces.

Column calculations share a Rust kernel. Loading this module explicitly enables
the official Series/Expr namespaces; the base rsTimes import does not require
Polars. The implementation is being expanded under the approved PLDT contract.

Date text inputs and string defaults accept real str subclasses and read
their native stored content, without calling __str__ or overridden sequence
methods. Call str(value) explicitly when conversion is intended.
"""

from __future__ import annotations

from datetime import date, timezone

import numpy as np

from ._core.optional import require_pandas

from ._pldt import pl


from ._native import _bool_option
from .parser import Configs
from ._native import _pldt_restore_core
from ._pldt.state import _class as _state_class, _shell as _state_shell, _mark_sorted as _state_mark_sorted
from ._pldt.state import (register as _state_register, capture as _capture_state,
                          apply as _apply_state, recipe as _state_recipe, copy_value as _state_copy,
                          reduce as _state_reduce)
from ._core.polars_interop import plain_series as _plain_series, register as _register_polars_base
from ._native import _pldt_check_numpy, _pldt_check_temporal
from ._pldt.tz import prepare_timezone as _prepare_zone
from .errors import _own_error, _raise_argument_context, _external_error
from ._core.types import is_text, public_method_names

from typing import Any, SupportsIndex, Self, TYPE_CHECKING, cast
from types import MethodType, NotImplementedType

if TYPE_CHECKING:
    from ._native import _PldtField

from ._pldt import (
    _ActualDateInput,
    _Ambiguous,
    _Boolean,
    _CalendarInput,
    _CombineTime,
    _DateCollection,
    _DateInput,
    _DateValue,
    _DatetimeInput,
    _IsoInput,
    _Nonexistent,
    _NumericInput,
    _NumpyDateInput,
    _PLUGIN_PATH,
    _Unit,
    _unit,
    _Zone,
)
from ._pldt.input import (
    _NUMPY_DATE_CODES,
    _NUMPY_FLOAT_TYPES,
    _calendar_factory,
    _clock_factory,
    _combine_factory,
    _construct,
    _date_factory,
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
from ._pldt.tz import _TimezoneMetadata, _as_unit, _timezone_policy, _tz_eager


if TYPE_CHECKING:
    from ._backend_types import _PandasTicks, _PandasDateTicks


def _restore_pldt(cls, marker, version, data, validity, unit, zone, name, sorted):
    """Validate the explicit core, without running business new/init."""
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


class Pldt(_TransformMethods, _PeriodMethods, _QueryMethods, _OutputMethods, _PythonOutputMethods, _TimezoneMetadata, pl.Series):
    """A Polars Series of dates with calendar operations and nanosecond support.

    Examples
    --------
    >>> import polars as pl
    >>> from rstimes import Pldt
    >>> x = Pldt(["1970-01-01T00:00:00.000000001", None], name="time")
    >>> x.dtype == pl.Datetime("ns")
    True
    >>> x.to_physical().to_list()
    [1, None]
    >>> expr = pl.col("time").pldt.add(nanoseconds=1)
    >>> isinstance(expr, pl.Expr)
    True
    >>> pl.DataFrame({"time": x}).lazy().select(expr).collect()["time"].to_physical().to_list()
    [2, None]

    Parameters
    ----------
    data : one-dimensional date collection
        Text, actual date/datetime/NumPy scalar values, ticks or supported native
        columns. A bare scalar belongs in [value] or a named scalar factory with
        size. Mapping/set/table/nested/two-dimensional sources are rejected.
    unit : {"ms", "us", "ns"} or None
        Initial source-driven resolution. Text selects its actual declared fraction;
        numeric ticks default to ns; native dates retain a supported unit. Empty or
        untyped missing-only data defaults to ms. Explicit construction is lossless.
    name : str or None
        Column name; None retains a usable source name.
    copy : bool or numpy.bool_, default False
        True isolates native data. False allows safe sharing, but known externally
        writable storage may require an owned result before detached execution.
    default : independently complete date-like value or None
        Fill missing text YMD fields/two-digit-year reference when needed. Never
        supply clock, timezone, nanosecond or fold for the column.
    yearfirst, dayfirst : bool, numpy.bool_ or None
        Explicit non-None > Configs > True/False. False is an explicit setting.
    isoformat, strict : bool or numpy.bool_
        ISO-first with ordinary fallback, and explicit-field validation. These are
        not timezone policies or a request to replace parse failures with null.
    cfg : Configs or None
        Shared parser rules and explicitly configured source region names.
    tz : str, datetime.tzinfo or None
        A target must be an IANA name, a built-in datetime.timezone with a
        representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
        subclasses and ZoneInfo.from_file() are rejected as targets.
        Target zone. Named regions and representable whole-hour fixed offsets use
        native single-zone metadata. UTC normalizes; no hidden source-object table.
    ambiguous, nonexistent : policy
        Full approved localization policies. Already-known instants do not need
        another ambiguity choice; naive/UTC/fixed-offset paths avoid region work.

    Returns
    -------
    Pldt
        Independent Series shell with native Datetime(ms/us/ns) data and a separate
        validity bitmap. Valid int64 MIN is a real date, not null.

    Notes
    -----
    Existing date operations keep their unit and fail on precision/capacity loss;
    use as_unit explicitly. Scalar arguments broadcast, collections must match the
    source length, and length-one collections do not act as scalars. Null query
    results follow their actual result role. Numeric inputs reject booleans.

    Native replace/round/diff keep Polars meanings. Date field replacement, date
    round/ceil/floor and boundary-count diff use .pldt. Expressions remain ordinary
    pl.Expr and execute in the native plugin, without a Python row callback.

    For snap, a repeated calendar start (D, W, M, Q, Y) uses its first
    occurrence (fold=0), including midnight in America/Havana. Clock
    periods (h, min, s and finer) preserve both occurrences.
    """

    def __init__(self, data: _DateCollection, *, unit: _Unit | None=None, name: str | None=None, copy: _Boolean=False, default: _DateValue=None, yearfirst: _Boolean | None=None, dayfirst: _Boolean | None=None, isoformat: _Boolean=True, strict: _Boolean=False, cfg: Configs | None=None, tz: _Zone=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> None:
        """Initialize this Pldt datetime Series from a one-dimensional collection.

        Parameters
        ----------
        data : one-dimensional date collection
            Supported dates, datetimes, text, numeric ticks or native one-dimensional
            columns. Legal mixtures and missing values are accepted. Scalar inputs,
            mappings, sets, tables and nested rows are rejected, without flattening.
        unit : {"ms", "us", "ns"}, default None
            Storage resolution ms/us/ns; Polars has no Datetime(s). None selects
            the resolution using source metadata and the documented parsing rules.
            An explicit unit must preserve the input precision and capacity.
        name : str, default None
            Column name. None retains a usable source name, or uses an empty name.
        copy : bool or numpy.bool_, default False
            True physically isolates date buffers. False allows safe sharing;
            it does not promise zero-copy or a snapshot of arbitrary input objects.
        default : date-like value, default None
            An independently complete fallback date, used only when text needs
            missing YMD fields or a two-digit-year reference. It supplies no
            clock, timezone, fractional second or fold.
        yearfirst : bool, numpy.bool_, default None
            Non-None overrides Configs; otherwise use its preference, or True
            when no Configs is supplied. False is an explicit preference.
        dayfirst : bool, numpy.bool_, default None
            Non-None overrides Configs; otherwise use its preference, or False
            when no Configs is supplied.
        isoformat : bool or numpy.bool_, default True
            Try ISO recognition before the general shared grammar. This is not
            an ISO-only validation option.
        strict : bool or numpy.bool_, default False
            Validate explicit parsed fields and conflicts. Regional ambiguity
            and missing-clock policies remain separate.
        cfg : Configs, default None
            Effective word/region rules; None uses built-in rules. Text with
            a regional name must have that name registered in these rules.
        tz : str, datetime.tzinfo, default None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            A supported target IANA name, ZoneInfo or representable standard
            fixed offset. None retains a supported aware source zone; naive
            sources remain naive. A non-None target localizes naive clocks or
            converts known instants. Business target rules that cannot be
            encoded by Polars raise ValueError instead of being replaced by key.
            ZoneInfo.from_file objects are not accepted as native target rules,
            even when their display key matches a standard name. Standard named
            constructors, no_cache and passive named subclasses remain supported.
        ambiguous : str, bool, numpy.bool_ or one-dimensional boolean mask, default 'raise'
            Repeated-clock policy: 'raise', 'NaT', 'infer', a real boolean or
            an aligned boolean mask. Boolean choices follow pandas-compatible
            candidate rules, not universal earlier/later fold numbering.
        nonexistent : str or datetime.timedelta, default 'raise'
            One missing-clock policy: 'raise', 'NaT', 'shift_forward',
            'shift_backward' or a supported timedelta. Shifts select the
            nearest valid boundary; per-row policy lists are not supported.

        Returns
        -------
        None
            Initializes this Series instance; __init__ does not return a column.
            The surrounding Pldt(...) expression returns the initialized Pldt.

        Raises
        ------
        TypeError
            An input type, scalar protocol, shape or parameter role is unsupported.
        ValueError
            A field, precision conversion, target timezone or localization policy
            is invalid or unsupported.
        OverflowError
            A true value cannot be represented at the chosen unit.

        Examples
        --------
        >>> from datetime import datetime, timezone
        >>> from rstimes import Pldt
        >>> x = Pldt([1, None], unit="ns", name="time")
        >>> x.to_physical().to_list()
        [1, None]
        >>> aware = datetime(2024, 1, 1, 12, tzinfo=timezone.utc)
        >>> Pldt([aware], unit="us", tz=None).dtype.time_zone
        'UTC'
        """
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
            target = _prepare_zone(tz)
            policy, _, _ = _timezone_policy(ambiguous, nonexistent, expression=False)
            carrier = _construct(data, unit=unit, name=name, copy=copy, default=default,
                                 yearfirst=yearfirst, dayfirst=dayfirst, isoformat=isoformat,
                                 strict=strict, cfg=cfg, tz=target, policy=policy)
            super().__init__(carrier)

        except Exception as error:
            _raise_argument_context(error, "Pldt", "arguments", None)

    @classmethod
    def _from_pyseries(cls, pyseries):
        # One mature result boundary: only Datetime columns remain Pldt.
        # Integer/String/Date/etc. outputs keep ordinary Series protocols.
        if pyseries.dtype().base_type() is not pl.Datetime:
            return pl.Series._from_pyseries(pyseries)
        return super()._from_pyseries(pyseries)

    @classmethod
    def parse(cls, data: _DateCollection, *, unit: _Unit | None=None, name: str | None=None, copy: _Boolean=False, tz: _Zone=None, default: _DateValue=None, yearfirst: _Boolean | None=None, dayfirst: _Boolean | None=None, isoformat: _Boolean=True, strict: _Boolean=False, cfg: Configs | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Self:
        """Construct a date column through the same shared native input rules.

        Parameters
        ----------
        data : one-dimensional date collection
            Legal one-dimensional date collection; text/date/datetime/NumPy scalars/numeric ticks and
            supported native columns may mix. No scalar, mapping, set, table, nested row or automatic
            flattening.
        unit : {"ms", "us", "ns"} or None
            Without a unit, text uses us for up to six fractional digits and ns for seven
            through nine, even if the additional digits are zero. An explicit unit must represent every date without loss.
            Without a unit, preserve native Datetime resolution and use ns for bare ticks.
            An untyped empty or all-null input defaults to ms.
        name : str or None
            Set the result's column name. None keeps the source name when present.
            A subclass copy that returns the original cannot assign it a different name.
        copy : bool or numpy.bool_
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
        yearfirst : bool or numpy.bool_ or None
            Prefer the year as the first field in an ambiguous date. None uses the Configs
            setting when present, or True otherwise.
        dayfirst : bool or numpy.bool_ or None
            Prefer the day before the month in an ambiguous numeric date. None uses the Configs
            setting when present, or False otherwise.
        isoformat : bool or numpy.bool_
            Try ISO first and then shared ordinary parsing when needed; this is not ISO-only validation.
        strict : bool or numpy.bool_
            Validate explicit parsed date/clock fields and conflicts; it does not replace the regional DST
            policies.
        cfg : Configs or None
            Parser vocabulary and timezone aliases used by this call. None uses the built-in
            rules.
        ambiguous : str, bool, numpy.bool_ or one-dimensional boolean mask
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
        Self
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Normal business subclasses follow one whole-column constructor; copy/state use
            their actual protocols.

        Raises
        ------
        TypeError
            A supplied type, integer/bool protocol or parameter role is unsupported.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.

        Examples
        --------
        >>> from rstimes import Pldt
        >>> Pldt.parse(["1970-01-01T00:00:00.000000001"]).to_physical().to_list()
        [1]
        """
        try:
            return cls(data, unit=unit, name=name, copy=copy, tz=tz, default=default,
                       yearfirst=yearfirst, dayfirst=dayfirst, isoformat=isoformat,
                       strict=strict, cfg=cfg, ambiguous=ambiguous, nonexistent=nonexistent)

        except Exception as error:
            _raise_argument_context(error, "Pldt.parse", "arguments", None)

    @classmethod
    def strptime(cls, dtstr: _IsoInput, fmt: str, *, size: SupportsIndex | None=None, tz: _Zone=None, unit: _Unit | None=None, name: str | None=None, cfg: Configs | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Self:
        """Match a shared explicit format; scalar text requires size.

        Parameters
        ----------
        dtstr : str, one-dimensional collection of strings or None
            Source/target in this factory's stated role. Actual dtype/unit/zone and independent validity
            are preserved; a scalar broadcasts only where the named factory permits it.
        fmt : str
            Explicit parsing format. %f reads fractional seconds through ns; excess digits and a
            deliberately requested coarser unit truncate at this format-parse exit. %Z uses explicit
            Configs rules. Expr formats with %f require unit; timezone directives require tz.
        size : SupportsIndex or None
            Single nonnegative integer count. Named scalar factories require size; a supplied collection
            cannot also supply size.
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
        ambiguous : str, bool, numpy.bool_ or one-dimensional boolean mask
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
        Self
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Normal business subclasses follow one whole-column constructor; copy/state use
            their actual protocols.

        Raises
        ------
        TypeError
            A supplied type, integer/bool protocol or parameter role is unsupported.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.

        Examples
        --------
        >>> from rstimes import Pldt
        >>> Pldt.strptime(["1970-01-01 00:00:00.123456789"], "%Y-%m-%d %H:%M:%S.%f", unit="ns").nanosecond.to_list()
        [789]
        """
        return _strptime_eager(cls, dtstr, fmt, size=size, tz=tz, unit=unit, name=name,
                              cfg=cfg, ambiguous=ambiguous, nonexistent=nonexistent)

    @classmethod
    def now(cls, size: SupportsIndex, *, tz: _Zone=None, unit: _Unit | None=None, name: str | None=None) -> Self:
        """Repeat one current instant, or its local naive clock when tz is None.

        Parameters
        ----------
        size : SupportsIndex
            Number of copies of the sampled time. A zero count produces an empty date column.
        tz : str, datetime.tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Use an IANA name, a ZoneInfo object or a fixed offset that Polars can represent.
            Display the current instant in this timezone. With None, use the local clock and
            return naive values.
        unit : {"ms", "us", "ns"} or None
            Requested current-time resolution ms/us/ns; None selects us. This deliberately quantizes the
            current time and does not claim nanosecond clock accuracy.
        name : str or None
            Set the result's column name. None keeps the source name when present.

        Returns
        -------
        Self
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Normal business subclasses follow one whole-column constructor; copy/state use
            their actual protocols.

        Raises
        ------
        TypeError
            A supplied type, integer/bool protocol or parameter role is unsupported.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.
        """
        return _clock_factory(cls, size, tz, unit, name, "Pldt.now", tz is None)

    @classmethod
    def today(cls, size: SupportsIndex, *, unit: _Unit | None=None, name: str | None=None) -> Self:
        """Repeat the current full local clock; this does not normalize midnight.

        Parameters
        ----------
        size : SupportsIndex
            Number of copies of the sampled time. A zero count produces an empty date column.
        unit : {"ms", "us", "ns"} or None
            Requested current-time resolution ms/us/ns; None selects us. This deliberately quantizes the
            current time and does not claim nanosecond clock accuracy.
        name : str or None
            Set the result's column name. None keeps the source name when present.

        Returns
        -------
        Self
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Normal business subclasses follow one whole-column constructor; copy/state use
            their actual protocols.

        Raises
        ------
        TypeError
            A supplied type, integer/bool protocol or parameter role is unsupported.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.
        """
        return _clock_factory(cls, size, None, unit, name, "Pldt.today", True)

    @classmethod
    def utcnow(cls, size: SupportsIndex, *, unit: _Unit | None=None, name: str | None=None) -> Self:
        """Repeat one current true instant with UTC metadata and real precision.

        Parameters
        ----------
        size : SupportsIndex
            Number of copies of the sampled time. A zero count produces an empty date column.
        unit : {"ms", "us", "ns"} or None
            Requested current-time resolution ms/us/ns; None selects us. This deliberately quantizes the
            current time and does not claim nanosecond clock accuracy.
        name : str or None
            Set the result's column name. None keeps the source name when present.

        Returns
        -------
        Self
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Normal business subclasses follow one whole-column constructor; copy/state use
            their actual protocols.

        Raises
        ------
        TypeError
            A supplied type, integer/bool protocol or parameter role is unsupported.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.
        """
        return _clock_factory(cls, size, timezone.utc, unit, name, "Pldt.utcnow", False)

    @classmethod
    def fromseconds(cls, seconds: _NumericInput, *, size: SupportsIndex | None=None, tz: _Zone=None, unit: _Unit | None=None, name: str | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Self:
        """Build dates from numeric seconds measured on a local clock.

        Parameters
        ----------
        seconds : number or one-dimensional numeric collection or None
            Numeric seconds in calendar coordinates, including supported finite fractions. Not Unix-local-
            time inference and not raw ticks in the output unit.
        size : SupportsIndex or None
            Single nonnegative integer count. Named scalar factories require size; a supplied collection
            cannot also supply size.
        tz : str, datetime.tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Use an IANA name, a ZoneInfo object or a fixed offset that Polars can represent.
            Attach this zone to the local clock fields counted from midnight on 1970-01-01. With
            None, the result is timezone-naive.
        unit : {"ms", "us", "ns"} or None
            Choose ms, us or ns for the output. None selects us, or ns for a value requiring
            nanosecond precision. Every value must fit the chosen resolution exactly.
        name : str or None
            Set the result's column name. None keeps the source name when present.
        ambiguous : str, bool, numpy.bool_ or one-dimensional boolean mask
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
        Self
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Normal business subclasses follow one whole-column constructor; copy/state use
            their actual protocols.

        Raises
        ------
        TypeError
            A supplied type, integer/bool protocol or parameter role is unsupported.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.

        Notes
        -----
        A missing input value produces a null date. Other supplied fields still need to be valid. A scalar component repeats across the other supplied columns, which must have equal lengths.

        Examples
        --------
        >>> from rstimes import Pldt
        >>> Pldt.fromseconds([1e-9], unit="ns").to_physical().to_list()
        [1]
        """
        return _numeric_eager(cls, seconds, 'seconds', size=size, tz=tz, unit=unit,
                              name=name, ambiguous=ambiguous, nonexistent=nonexistent, entry="Pldt.fromseconds")

    @classmethod
    def frommicroseconds(cls, us: _CalendarInput, *, size: SupportsIndex | None=None, tz: _Zone=None, unit: _Unit | None=None, name: str | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Self:
        """Build dates from integer microseconds measured on a local clock.

        Parameters
        ----------
        us : integer or one-dimensional integer collection or None
            Integer microseconds in the calendar coordinate system; floats/bools/text are rejected.
            Explicit unit conversion must be lossless.
        size : SupportsIndex or None
            Single nonnegative integer count. Named scalar factories require size; a supplied collection
            cannot also supply size.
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
        ambiguous : str, bool, numpy.bool_ or one-dimensional boolean mask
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
        Self
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Normal business subclasses follow one whole-column constructor; copy/state use
            their actual protocols.

        Raises
        ------
        TypeError
            A supplied type, integer/bool protocol or parameter role is unsupported.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.

        Examples
        --------
        >>> from rstimes import Pldt
        >>> Pldt.frommicroseconds([1], unit="ns").to_physical().to_list()
        [1000]
        """
        return _numeric_eager(cls, us, 'micros', size=size, tz=tz, unit=unit,
                              name=name, ambiguous=ambiguous, nonexistent=nonexistent, entry="Pldt.frommicroseconds")

    @classmethod
    def fromtimestamp(cls, ts: _NumericInput, *, size: SupportsIndex | None=None, tz: _Zone=None, unit: _Unit | None=None, name: str | None=None) -> Self:
        """Convert POSIX seconds to clock fields in the target timezone.

        Parameters
        ----------
        ts : number or one-dimensional numeric collection or None
            Numeric Unix seconds representing real UTC instants, including supported finite fractions. Not
            raw ticks in the output unit.
        size : SupportsIndex or None
            Single nonnegative integer count. Named scalar factories require size; a supplied collection
            cannot also supply size.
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
        Self
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Normal business subclasses follow one whole-column constructor; copy/state use
            their actual protocols.

        Raises
        ------
        TypeError
            A supplied type, integer/bool protocol or parameter role is unsupported.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.

        Examples
        --------
        >>> from rstimes import Pldt
        >>> Pldt.fromtimestamp([0], tz="UTC", unit="us").to_physical().to_list()
        [0]
        """
        return _numeric_eager(cls, ts, ("local_timestamp" if tz is None else "timestamp"), size=size, tz=tz, unit=unit,
                              name=name, entry="Pldt.fromtimestamp")

    @classmethod
    def utcfromtimestamp(cls, ts: _NumericInput, *, size: SupportsIndex | None=None, unit: _Unit | None=None, name: str | None=None) -> Self:
        """Convert POSIX seconds to timezone-aware UTC dates.

        Parameters
        ----------
        ts : number or one-dimensional numeric collection or None
            Numeric Unix seconds representing real UTC instants, including supported finite fractions. Not
            raw ticks in the output unit.
        size : SupportsIndex or None
            Single nonnegative integer count. Named scalar factories require size; a supplied collection
            cannot also supply size.
        unit : {"ms", "us", "ns"} or None
            Choose ms, us or ns for the output. None selects us, or ns for a value requiring
            nanosecond precision. Every value must fit the chosen resolution exactly.
        name : str or None
            Set the result's column name. None keeps the source name when present.

        Returns
        -------
        Self
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Normal business subclasses follow one whole-column constructor; copy/state use
            their actual protocols.

        Raises
        ------
        TypeError
            A supplied type, integer/bool protocol or parameter role is unsupported.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.
        """
        return _numeric_eager(cls, ts, 'utc_timestamp', size=size, tz=timezone.utc, unit=unit,
                              name=name, entry="Pldt.utcfromtimestamp")

    @classmethod
    def fromdate(cls, dt: _ActualDateInput, *, size: SupportsIndex | None=None, tz: _Zone=None, unit: _Unit | None=None, name: str | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Self:
        """Take each source's local calendar date at midnight.

        Parameters
        ----------
        dt : date, datetime or one-dimensional date collection or None
            Actual Python date/datetime or native Date/Datetime column. Take local YMD, clear
            clock/fraction/source zone; strings, numbers and NumPy dates do not enter this specialized
            factory.
        size : SupportsIndex or None
            Single nonnegative integer count. Named scalar factories require size; a supplied collection
            cannot also supply size.
        tz : str, datetime.tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Use an IANA name, ZoneInfo or a representable standard fixed offset. Use the source's local
            date. With None the result is naive at midnight. An explicit zone attaches at that midnight.
        unit : {"ms", "us", "ns"} or None
            Storage resolution ms/us/ns. Date inputs default to milliseconds. Datetime columns keep
            their declared unit. A Python datetime defaults to microseconds.
        name : str or None
            Set the result's column name. None keeps the source name when present.
        ambiguous : str, bool, numpy.bool_ or one-dimensional boolean mask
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
        Self
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Normal business subclasses follow one whole-column constructor; copy/state use
            their actual protocols.

        Raises
        ------
        TypeError
            A supplied type, integer/bool protocol or parameter role is unsupported.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.
        """
        return _date_factory(cls, dt, "date", size=size, tz=tz, unit=unit, name=name,
                             ambiguous=ambiguous, nonexistent=nonexistent)

    @classmethod
    def fromdatetime(cls, dt: _DatetimeInput, *, size: SupportsIndex | None=None, tz: _Zone=None, unit: _Unit | None=None, name: str | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Self:
        """Read the complete source clock fields and keep the source zone by default.

        Parameters
        ----------
        dt : datetime or one-dimensional datetime collection or None
            Actual datetime/Pydt/Timestamp or native Datetime column. None target preserves source
            instants/zone; an explicit non-None target replaces the zone while retaining wall fields. Pure
            date, text, numbers and NumPy dates are rejected.
        size : SupportsIndex or None
            Single nonnegative integer count. Named scalar factories require size; a supplied collection
            cannot also supply size.
        tz : str, datetime.tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Use an IANA name, ZoneInfo or a representable standard fixed offset. Omit tz or pass None to
            keep the source timezone and instant. An explicit zone reinterprets the source's local clock
            fields in that zone.
        unit : {"ms", "us", "ns"} or None
            Storage resolution ms/us/ns. Datetime columns keep their declared unit. A Python datetime
            defaults to microseconds.
        name : str or None
            Set the result's column name. None keeps the source name when present.
        ambiguous : str, bool, numpy.bool_ or one-dimensional boolean mask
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
        Self
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Normal business subclasses follow one whole-column constructor; copy/state use
            their actual protocols.

        Raises
        ------
        TypeError
            A supplied type, integer/bool protocol or parameter role is unsupported.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/1.1.1/guides/pldt-factories.html#reader-pldt-datetime-source-zone
        """
        return _date_factory(cls, dt, "datetime", size=size, tz=tz, unit=unit, name=name,
                             ambiguous=ambiguous, nonexistent=nonexistent)

    @classmethod
    def fromdatetime64(cls, dt64: _NumpyDateInput, *, size: SupportsIndex | None=None, tz: _Zone=None, unit: _Unit | None=None, name: str | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Self:
        """Decode dates from the unit and multiplier of NumPy datetime64 values.

        Parameters
        ----------
        dt64 : numpy.datetime64 or one-dimensional NumPy date collection or None
            Actual NumPy datetime64 scalar/one-dimensional date source. Decode unit/multiplier directly;
            do not accept ordinary datetime or pandas/Polars date columns. An explicit zone localizes
            decoded clocks.
        size : SupportsIndex or None
            Single nonnegative integer count. Named scalar factories require size; a supplied collection
            cannot also supply size.
        tz : str, datetime.tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Use an IANA name, a ZoneInfo object or a fixed offset that Polars can represent.
            Attach this timezone to the clock read from NumPy. With None, leave the decoded
            clock timezone-naive.
        unit : {"ms", "us", "ns"} or None
            Storage resolution ms/us/ns. None uses this factory's documented source-driven default; Polars
            has no Datetime(s).
        name : str or None
            Set the result's column name. None keeps the source name when present.
        ambiguous : str, bool, numpy.bool_ or one-dimensional boolean mask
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
        Self
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Normal business subclasses follow one whole-column constructor; copy/state use
            their actual protocols.

        Raises
        ------
        TypeError
            A supplied type, integer/bool protocol or parameter role is unsupported.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/1.1.1/guides/pldt-factories.html#reader-pldt-numpy-date-input
        """
        return _date_factory(cls, dt64, "numpy", size=size, tz=tz, unit=unit, name=name,
                             ambiguous=ambiguous, nonexistent=nonexistent)

    @classmethod
    def fromordinal(cls, ordinal: _CalendarInput, *, size: SupportsIndex | None=None, tz: _Zone=None, unit: _Unit='us', name: str | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Self:
        """Build dates from Gregorian day numbers, with 1 for January 1 of year 1.

        Parameters
        ----------
        ordinal : integer or one-dimensional integer collection or None
            Gregorian ordinal with 0001-01-01 equal to 1. Zero and negative ordinals are real dates in the
            native target's capacity, not missing or skip sentinels.
        size : SupportsIndex or None
            Single nonnegative integer count. Named scalar factories require size; a supplied collection
            cannot also supply size.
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
        ambiguous : str, bool, numpy.bool_ or one-dimensional boolean mask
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
        Self
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Normal business subclasses follow one whole-column constructor; copy/state use
            their actual protocols.

        Raises
        ------
        TypeError
            A supplied type, integer/bool protocol or parameter role is unsupported.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.
        """
        return _calendar_factory(cls, "ordinal", (ordinal,), size=size, tz=tz, unit=unit,
                                  name=name, ambiguous=ambiguous, nonexistent=nonexistent)

    @classmethod
    def fromisocalendar(cls, year: _CalendarInput, week: _CalendarInput, weekday: _CalendarInput, *, size: SupportsIndex | None=None, tz: _Zone=None, unit: _Unit='us', name: str | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Self:
        """Build dates from ISO week-years, week numbers and weekdays.

        Parameters
        ----------
        year : integer or one-dimensional integer collection or None
            Integer calendar/ISO year, including zero and negative years when the unit/backend can
            represent the result. An explicit missing component makes a missing row; it is not a preserve
            sentinel.
        week : integer or one-dimensional integer collection or None
            Integer day-of-year/ISO-week component, scalar or equal-length column. Values below 1 fail;
            approved upper convenience selection is retained. An explicit missing component makes a
            missing row.
        weekday : integer or one-dimensional integer collection or None
            ISO weekday: Monday 1 through Sunday 7. Values below 1 fail, values above 7 select Sunday; an
            explicit missing component makes a missing row.
        size : SupportsIndex or None
            Single nonnegative integer count. Named scalar factories require size; a supplied collection
            cannot also supply size.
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
        ambiguous : str, bool, numpy.bool_ or one-dimensional boolean mask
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
        Self
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Normal business subclasses follow one whole-column constructor; copy/state use
            their actual protocols.

        Raises
        ------
        TypeError
            A supplied type, integer/bool protocol or parameter role is unsupported.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.

        Notes
        -----
        A missing input value produces a null date. Other supplied fields still need to be valid. A scalar component repeats across the other supplied columns, which must have equal lengths.
        """
        return _calendar_factory(cls, "iso", (year, week, weekday), size=size, tz=tz, unit=unit,
                                  name=name, ambiguous=ambiguous, nonexistent=nonexistent)

    @classmethod
    def fromdayofyear(cls, year: _CalendarInput, doy: _CalendarInput, *, size: SupportsIndex | None=None, tz: _Zone=None, unit: _Unit='us', name: str | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Self:
        """Build dates from years and their one-based day numbers.

        Parameters
        ----------
        year : integer or one-dimensional integer collection or None
            Integer calendar/ISO year, including zero and negative years when the unit/backend can
            represent the result. An explicit missing component makes a missing row; it is not a preserve
            sentinel.
        doy : integer or one-dimensional integer collection or None
            Integer day-of-year/ISO-week component, scalar or equal-length column. Values below 1 fail;
            approved upper convenience selection is retained. An explicit missing component makes a
            missing row.
        size : SupportsIndex or None
            Single nonnegative integer count. Named scalar factories require size; a supplied collection
            cannot also supply size.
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
        ambiguous : str, bool, numpy.bool_ or one-dimensional boolean mask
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
        Self
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Normal business subclasses follow one whole-column constructor; copy/state use
            their actual protocols.

        Raises
        ------
        TypeError
            A supplied type, integer/bool protocol or parameter role is unsupported.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.

        Notes
        -----
        A missing input value produces a null date. Other supplied fields still need to be valid. A scalar component repeats across the other supplied columns, which must have equal lengths.
        """
        return _calendar_factory(cls, "doy", (year, doy), size=size, tz=tz, unit=unit,
                                  name=name, ambiguous=ambiguous, nonexistent=nonexistent)

    @classmethod
    def combine(cls, date: _DateInput=None, time: _CombineTime=None, *, size: SupportsIndex | None=None, tz: _Zone=None, unit: _Unit | None=None, name: str | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Self:
        """Combine local YMD and clock fields; only the final result is a Pldt.

        Parameters
        ----------
        date : date-like value or one-dimensional date collection
            Local calendar date to combine with the supplied clock. None uses today's local
            calendar date. A missing row remains null.
        time : time, date-like value, clock column or None
            Clock fields and an optional source zone. A Python time can supply a timezone. A
            Polars Time column supplies native nanosecond fields. A scalar None means midnight.
            Null positions in a clock column remain null.
        size : SupportsIndex or None
            Single nonnegative integer count. Named scalar factories require size; a supplied collection
            cannot also supply size.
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
        ambiguous : str, bool, numpy.bool_ or one-dimensional boolean mask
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
        Self
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Normal business subclasses follow one whole-column constructor; copy/state use
            their actual protocols.

        Raises
        ------
        TypeError
            A supplied type, integer/bool protocol or parameter role is unsupported.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/1.1.1/guides/pldt-factories.html#pldt-combine-precise-clock
        """
        return _combine_factory(cls, date, time, size=size, tz=tz, unit=unit, name=name,
                                 ambiguous=ambiguous, nonexistent=nonexistent)

    @classmethod
    def fromisoformat(cls, dtstr: _IsoInput, *, size: SupportsIndex | None=None, tz: _Zone=None, unit: _Unit | None=None, name: str | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Self:
        """Read complete strict ISO dates, retaining source fraction width.

        Parameters
        ----------
        dtstr : str, one-dimensional collection of strings or None
            Source/target in this factory's stated role. Actual dtype/unit/zone and independent validity
            are preserved; a scalar broadcasts only where the named factory permits it.
        size : SupportsIndex or None
            Single nonnegative integer count. Named scalar factories require size; a supplied collection
            cannot also supply size.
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
        ambiguous : str, bool, numpy.bool_ or one-dimensional boolean mask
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
        Self
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Normal business subclasses follow one whole-column constructor; copy/state use
            their actual protocols.

        Raises
        ------
        TypeError
            A supplied type, integer/bool protocol or parameter role is unsupported.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/1.1.1/guides/pldt-factories.html#reader-pldt-iso-text
        """
        return _iso_factory(cls, dtstr, size=size, tz=tz, unit=unit, name=name,
                             ambiguous=ambiguous, nonexistent=nonexistent)

    @classmethod
    def date_range(cls, start: _DateInput=None, *, end: _DateInput=None, periods: SupportsIndex | None=None, freq: object=None, tz: _Zone=None, normalize: _Boolean=False, inclusive: str='both', unit: _Unit | None=None, name: str | None=None, default: _DateValue=None, yearfirst: _Boolean | None=None, dayfirst: _Boolean | None=None, isoformat: _Boolean=True, strict: _Boolean=False, cfg: Configs | None=None, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Self:
        """Generate native calendar/elapsed dates; only special rules use optional pandas.

        Parameters
        ----------
        start : date-like value or one-dimensional date collection
            First boundary of the range. Supply a scalar date or a value the parser can read. A
            number is a tick of the specified unit, or of ns by default. None leaves the
            boundary unspecified.
        end : date-like value or one-dimensional date collection
            Last boundary of the range. Supply a scalar date or a value the parser can read. A
            number is a tick of the specified unit, or of ns by default. None leaves the
            boundary unspecified.
        periods : SupportsIndex or None
            Number of periods as a nonnegative integer.
        freq : object
            A frequency string, timedelta, or supported pandas DateOffset. The step can be positive
            (forward) or negative (backward). Semi-month starts (SMS) accept day anchors 2 through 27,
            and semi-month ends (SME) accept 1 through 27. With start, end, and periods supplied,
            freq=None spaces the values evenly between the endpoints. Otherwise None defaults to days.
        tz : str, datetime.tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Use an IANA name, a ZoneInfo object or a fixed offset that Polars can represent.
            Interpret naive endpoints in this timezone and convert aware endpoints into it. With
            None, use a common timezone from the endpoints if present.
        normalize : bool or numpy.bool_
            Move prepared endpoints to their local day boundary before range validation/generation when
            True.
        inclusive : str
            Keep both endpoints, only start (left), only end (right), or neither.
        unit : {"ms", "us", "ns"} or None
            Storage resolution ms/us/ns. None uses this factory's documented source-driven default; Polars
            has no Datetime(s).
        name : str or None
            Set the result's column name. None keeps the source name when present.
        default : date-like value or None
            An independently complete fallback date, read only when needed to fill text YMD/two-digit-year
            reference. It does not supply the column clock, zone or fold.
        yearfirst : bool or numpy.bool_ or None
            Prefer the year as the first field in an ambiguous date. None uses the Configs
            setting when present, or True otherwise.
        dayfirst : bool or numpy.bool_ or None
            Prefer the day before the month in an ambiguous numeric date. None uses the Configs
            setting when present, or False otherwise.
        isoformat : bool or numpy.bool_
            Try ISO first and then shared ordinary parsing when needed; this is not ISO-only validation.
        strict : bool or numpy.bool_
            Validate explicit parsed date/clock fields and conflicts; it does not replace the regional DST
            policies.
        cfg : Configs or None
            Parser vocabulary and timezone aliases used by this call. None uses the built-in
            rules.
        ambiguous : str, bool, numpy.bool_ or one-dimensional boolean mask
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
        Self
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Normal business subclasses follow one whole-column constructor; copy/state use
            their actual protocols.

        Raises
        ------
        TypeError
            A supplied type, integer/bool protocol or parameter role is unsupported.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.

        Examples
        --------
        >>> from rstimes import Pldt
        >>> Pldt.date_range("1970-01-01", periods=3, freq="s", unit="us").to_physical().to_list()
        [0, 1000000, 2000000]
        """
        return _range_factory(cls, start, end=end, periods=periods, freq=freq, tz=tz,
                              normalize=normalize, inclusive=inclusive, unit=unit, name=name,
                              default=default, yearfirst=yearfirst, dayfirst=dayfirst,
                              isoformat=isoformat, strict=strict, cfg=cfg,
                              ambiguous=ambiguous, nonexistent=nonexistent)

    def as_unit(self, unit: _Unit, round_ok: _Boolean=True) -> Self:
        """Return the chosen ms/us/ns resolution; round_ok=True floors precision loss.

        Parameters
        ----------
        unit : {"ms", "us", "ns"}
            Required target storage unit. Choose ms, us or ns.
        round_ok : bool or numpy.bool_
            True allows this explicit rescale to floor discarded precision toward earlier ticks; False
            requires an exact conversion.

        Returns
        -------
        Self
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
        >>> from rstimes import Pldt
        >>> Pldt([-1500], unit="ns").as_unit("us").to_physical().to_list()
        [-2]
        """
        return _as_unit(self, unit, round_ok, entry="Pldt.as_unit")

    def tz_localize(self, tz: _Zone, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Self:
        """Interpret naive clocks, or remove a timezone while keeping clocks.

        Parameters
        ----------
        tz : str, datetime.tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Use an IANA name, ZoneInfo or a representable standard fixed offset. Attach the zone to
            naive local clocks. Pass None to remove the zone while keeping the local clock.
        ambiguous : str, bool, numpy.bool_ or one-dimensional boolean mask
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
        Self
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Normal business subclasses follow one whole-column constructor; copy/state use
            their actual protocols.

        Raises
        ------
        TypeError
            A supplied type, integer/bool protocol or parameter role is unsupported.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/1.1.1/guides/pldt-timezones.html#reader-pldt-timezone-choices
        """
        return _tz_eager(self, "localize", tz, ambiguous=ambiguous, nonexistent=nonexistent)

    def tz_convert(self, tz: _Zone) -> Self:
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
        Self
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Normal business subclasses follow one whole-column constructor; copy/state use
            their actual protocols.

        Raises
        ------
        TypeError
            A supplied type, integer/bool protocol or parameter role is unsupported.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/1.1.1/guides/pldt-timezones.html#reader-pldt-timezone-choices
        """
        return _tz_eager(self, "convert", tz)

    def astimezone(self, tz: _Zone=None, *, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Self:
        """Convert to the target; naive input uses the process-local timezone.

        Parameters
        ----------
        tz : str, datetime.tzinfo or None
            A target must be an IANA name, a built-in datetime.timezone with a
            representable offset, or an exact named zoneinfo.ZoneInfo. ZoneInfo
            subclasses and ZoneInfo.from_file() are rejected as targets.
            Use an IANA name, ZoneInfo or a representable standard fixed offset. Omit tz or pass None to
            use the system local timezone. A naive source is interpreted in the local timezone.
        ambiguous : str, bool, numpy.bool_ or one-dimensional boolean mask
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
        Self
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Normal business subclasses follow one whole-column constructor; copy/state use
            their actual protocols.

        Raises
        ------
        TypeError
            A supplied type, integer/bool protocol or parameter role is unsupported.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/1.1.1/guides/pldt-timezones.html#reader-pldt-timezone-choices
        """
        return _tz_eager(self, "astimezone", tz, ambiguous=ambiguous, nonexistent=nonexistent)

    def tz_switch(self, targ_tz: _Zone, base_tz: _Zone=None, naive: _Boolean=False, *, ambiguous: _Ambiguous='raise', nonexistent: _Nonexistent='raise') -> Self:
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
        naive : bool or numpy.bool_
            Remove target timezone metadata after the requested conversion when True.
        ambiguous : str, bool, numpy.bool_ or one-dimensional boolean mask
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
        Self
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Normal business subclasses follow one whole-column constructor; copy/state use
            their actual protocols.

        Raises
        ------
        TypeError
            A supplied type, integer/bool protocol or parameter role is unsupported.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/1.1.1/guides/pldt-timezones.html#reader-pldt-timezone-choices
        """
        return _tz_eager(self, "switch", targ_tz, base_tz, naive, ambiguous, nonexistent)

    def __copy__(self) -> Self:
        """Return an independent same-class shell with shallow business state.

        Returns
        -------
        Self
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Normal business subclasses follow one whole-column constructor; copy/state use
            their actual protocols.

        Raises
        ------
        TypeError
            A supplied type, integer/bool protocol or parameter role is unsupported.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity."""
        return _state_copy(self, False)  # pyright: ignore[reportReturnType] -- TY026; see tests/typing/pyright_exceptions.json.

    def copy(self, name: str | None=None, deep: _Boolean=False) -> Self:
        """Copy dates and business state without rerunning business initialization.

        Parameters
        ----------
        name : str, default None
            Replacement column name. None retains the current name.
        deep : bool or numpy.bool_, default False
            Physically isolate date buffers and copy business state with one
            shared memo when True; otherwise share safe buffers/references.

        Returns
        -------
        Pldt
            A fresh same-class shell under the default protocol. Genuine custom
            copy/reduction hooks retain their return values and exceptions.

        Notes
        -----
        Custom shallow-copy hooks are looked up on the class and receive the source;
        custom deep-copy hooks are looked up on the instance and receive the memo,
        as in Python's copy module. Real descriptors, return choices and exceptions
        are preserved. Actual reducers follow copyreg and __reduce_ex__/__reduce__ fallback, including
        absent/None descriptors and dynamic lookup. Default date copying keeps
        its native buffer path; genuine state hooks retain their own behavior.
        """
        try:
            return _state_copy(self, _bool_option(deep, 'Pldt.copy', 'deep'),  # pyright: ignore[reportReturnType] -- TY027; see tests/typing/pyright_exceptions.json.
                               name=_name(name), honor_copy=True)
        except Exception as error:
            _raise_argument_context(error, 'Pldt.copy', 'arguments', None)

    def __deepcopy__(self, memo: dict[int, Any] | None=None) -> Self:
        """Copy date buffers physically and business state with one shared memo.

        Parameters
        ----------
        memo : dict[int, Any] | None
            Existing Python deep-copy memo; aliases and cycles share this exact dictionary.

        Returns
        -------
        Self
            Date result with the requested metadata and validity. Existing operations keep their unit
            except explicit as_unit; source nulls remain missing and explicit localization policies may
            add nulls. Normal business subclasses follow one whole-column constructor; copy/state use
            their actual protocols.

        Raises
        ------
        TypeError
            A supplied type, integer/bool protocol or parameter role is unsupported.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity."""
        return _state_copy(self, True, memo)  # pyright: ignore[reportReturnType] -- TY028; see tests/typing/pyright_exceptions.json.

    def __getstate__(self) -> object:  # pyright: ignore[reportIncompatibleMethodOverride] -- TY029; see tests/typing/pyright_exceptions.json.
        """Return business dictionary/initialized slots, without native caches.

        Returns
        -------
        object
            The stated native/Python output representation. Genuine external callback choices and
            exceptions retain their normal protocol.

        Raises
        ------
        TypeError
            A supplied type, integer/bool protocol or parameter role is unsupported.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity."""
        return _capture_state(self)

    def __setstate__(self, state: object) -> None:
        """Restore business state without replacing the validated date core.

        Parameters
        ----------
        state : object
            Actual business state, separate from the validated native core; it cannot replace the core
            handle.

        Returns
        -------
        None
            The existing receiver/state/namespace is initialized; no result column is returned.

        Raises
        ------
        TypeError
            A supplied type, integer/bool protocol or parameter role is unsupported.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity."""
        _apply_state(self, state)

    def __reduce__(self) -> str | tuple[object, ...]:
        """Return the versioned native core and separate business state recipe.

        Returns
        -------
        str | tuple[object, ...]
            The stated native/Python output representation. Genuine external callback choices and
            exceptions retain their normal protocol.

        Raises
        ------
        TypeError
            A supplied type, integer/bool protocol or parameter role is unsupported.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity."""
        return _state_recipe(self, _restore_pldt)

    def __reduce_ex__(self, protocol: SupportsIndex) -> str | tuple[object, ...]:
        """Respect a genuine custom reduce hook, otherwise save the current core.

        Parameters
        ----------
        protocol : SupportsIndex
            Standard Python pickle/reduction protocol; only trusted serialized data should be loaded.

        Returns
        -------
        str | tuple[object, ...]
            The stated native/Python output representation. Genuine external callback choices and
            exceptions retain their normal protocol.

        Raises
        ------
        TypeError
            A supplied type, integer/bool protocol or parameter role is unsupported.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity."""
        return _state_reduce(self, protocol)

    def to_numpy(self, *, writable: _Boolean=False, allow_copy: _Boolean=True, allow_nat_collision: _Boolean=False) -> np.ndarray:  # pyright: ignore[reportIncompatibleMethodOverride] -- TY030; see tests/typing/pyright_exceptions.json.
        """Use Polars' NumPy export, rejecting valid ticks that collide with NaT.

        Parameters
        ----------
        writable : bool or numpy.bool_
            Original Polars/NumPy export option, passed to the mature implementation. Requested
            conversions must preserve values/precision/validity unless the collision opt-in applies.
        allow_copy : bool or numpy.bool_
            Original Polars/NumPy export option, passed to the mature implementation. Requested
            conversions must preserve values/precision/validity unless the collision opt-in applies.
        allow_nat_collision : bool or numpy.bool_
            False rejects a valid int64 MIN that the target would turn into NaT. True explicitly permits
            only that representation collision.

        Returns
        -------
        np.ndarray
            The stated native/Python output representation. Genuine external callback choices and
            exceptions retain their normal protocol.

        Raises
        ------
        TypeError
            A supplied type, integer/bool protocol or parameter role is unsupported.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/1.1.1/guides/pldt-output.html#pldt-numpy-explicit-nat-collision
        """
        allow = _bool_option(allow_nat_collision, "Pldt.to_numpy", "allow_nat_collision")
        source = _plain_series(self)
        return _numpy_export(source, writable, allow_copy, allow)

    def to_pandas(self, *, use_pyarrow_extension_array: _Boolean=False, allow_nat_collision: _Boolean=False, **kwargs: Any) -> object:  # pyright: ignore[reportIncompatibleMethodOverride] -- TY032; see tests/typing/pyright_exceptions.json.
        """Use the complete Polars pandas export and check its actual date result.

        Parameters
        ----------
        use_pyarrow_extension_array : bool or numpy.bool_
            Original Polars/NumPy export option, passed to the mature implementation. Requested
            conversions must preserve values/precision/validity unless the collision opt-in applies.
        allow_nat_collision : bool or numpy.bool_
            False rejects a valid int64 MIN that the target would turn into NaT. True explicitly permits
            only that representation collision.
        kwargs : Any
            Original protocol argument, forwarded without inventing another interpretation.

        Returns
        -------
        object
            The stated native/Python output representation. Genuine external callback choices and
            exceptions retain their normal protocol.

        Raises
        ------
        TypeError
            A supplied type, integer/bool protocol or parameter role is unsupported.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/1.1.1/guides/pldt-pandas-arrow.html#pldt-arrow-valid-endpoint-roundtrip
        """
        allow = _bool_option(allow_nat_collision, "Pldt.to_pandas", "allow_nat_collision")
        source = _plain_series(self)
        require_pandas("Pldt.to_pandas")
        result = pl.Series.to_pandas(self, use_pyarrow_extension_array=use_pyarrow_extension_array, **kwargs)  # pyright: ignore[reportArgumentType] -- TY033; see tests/typing/pyright_exceptions.json.
        # This is the actual returned representation, including user callbacks;
        # selecting an Arrow keyword alone is not evidence of preserved validity.
        target = pl.from_pandas(result)
        _pldt_check_temporal(source, target, allow)
        return result

    def __array__(self, dtype: Any=None, copy: bool | None=None) -> np.ndarray:
        """Retain native dtype/copy dispatch and validate explicit dtype changes.

        Parameters
        ----------
        dtype : Any
            Original Polars/NumPy export option, passed to the mature implementation. Requested
            conversions must preserve values/precision/validity unless the collision opt-in applies.
        copy : bool | None
            True requests an independent copy. False raises if the export needs a copy.
            None lets the native exporter decide whether to copy.

        Returns
        -------
        np.ndarray
            The stated native/Python output representation. Genuine external callback choices and
            exceptions retain their normal protocol.

        Raises
        ------
        TypeError
            A supplied type, integer/bool protocol or parameter role is unsupported.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity."""
        # Preserve Polars' dtype/copy protocol, but bind the real exporter once:
        # a neutral attribute wrapper does not transfer ownership of this exit.
        if dtype is None and not self.has_nulls() and self.dtype == pl.String:
            dtype = np.dtype("U")
        if copy is None:
            writable, allow_copy = False, True
        elif copy is True:
            writable, allow_copy = True, True
        elif copy is False:
            writable, allow_copy = False, False
        else:
            raise TypeError(f"invalid input for `copy`: {copy!r}")
        exporter = self.to_numpy
        base_exporter = (type(exporter) is MethodType and exporter.__self__ is self
                         and exporter.__func__ is _BASE_NUMPY_EXPORT)
        protected = dtype is not None and base_exporter
        source = _plain_series(self) if base_exporter else None
        result = (_numpy_export(cast(pl.Series, source), writable, allow_copy, False)
                  if base_exporter else exporter(writable=writable, allow_copy=allow_copy))
        converted = False
        if dtype is not None and dtype != result.dtype:
            if copy is False:
                raise RuntimeError(f"copy not allowed: cast from {result.dtype} to {dtype} prohibited")
            result = result.__array__(dtype)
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
        source = cast(pl.Series, source)
        if result.dtype.kind == "M":
            unit, multiplier = np.datetime_data(result.dtype)
            code = _NUMPY_DATE_CODES.get(unit, _NUMPY_EXPORT_SUBNS.get(unit))
            if code is None:
                raise ValueError("Pldt.__array__: NumPy output needs a concrete date unit")
            _pldt_check_numpy(source, _plain_series(result.view(np.int64)), (code, multiplier))
        elif result.dtype.kind == "f" and result.dtype.type not in _NUMPY_FLOAT_TYPES:
            if np.finfo(result.dtype).nmant < 63:
                _pldt_check_numpy(source, _plain_series(result.astype(np.float64)), None)
            elif source.has_nulls() or not np.array_equal(result, source.to_physical().to_numpy()):
                raise ValueError("Pldt.__array__: requested NumPy dtype cannot preserve the date tick or missing positions")
        elif result.dtype.kind in "iuf":
            _pldt_check_numpy(source, _plain_series(result), None)
        else:
            # Explicit object/text requests still must round-trip each value
            # and missing position. No implicit fallback or replacement dtype.
            original = cast(pl.Datetime, source.dtype).time_unit
            restored = np.asarray(result, dtype=f"datetime64[{original}]")
            _pldt_check_numpy(source, _plain_series(restored.view(np.int64)), (_NUMPY_DATE_CODES[original], 1))
        return result

    def __array_ufunc__(self, ufunc: Any, method: Any, *inputs: Any, **kwargs: Any) -> Any:
        """Preserve NumPy temporal operands for the approved arithmetic routes.

        Parameters
        ----------
        ufunc : Any
            Original protocol argument, forwarded without inventing another interpretation.
        method : Any
            Original protocol argument, forwarded without inventing another interpretation.
        inputs : Any
            Original protocol argument, forwarded without inventing another interpretation.
        kwargs : Any
            Original protocol argument, forwarded without inventing another interpretation.

        Returns
        -------
        Any
            The stated native/Python output representation. Genuine external callback choices and
            exceptions retain their normal protocol.

        Raises
        ------
        TypeError
            A supplied type, integer/bool protocol or parameter role is unsupported.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/1.1.1/guides/pldt-interop.html#reader-pldt-numpy-temporal-arithmetic
        """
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
        """Apply a calendar Delta or fixed elapsed duration at the current unit.

        Parameters
        ----------
        other : Any
            Actual date/duration/Delta operand under ordinary Python negotiation. Unknown operands retain
            NotImplemented/original external protocol behavior.

        Returns
        -------
        Self | pl.Series | NotImplementedType
            The stated native/Python output representation. Genuine external callback choices and
            exceptions retain their normal protocol.

        Raises
        ------
        TypeError
            A supplied type, integer/bool protocol or parameter role is unsupported.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity."""
        return _binary_eager(self, other)

    def __radd__(self, other: Any) -> Self | pl.Series | NotImplementedType:
        """Apply reflected Delta/duration addition through normal Python negotiation.

        Parameters
        ----------
        other : Any
            Actual date/duration/Delta operand under ordinary Python negotiation. Unknown operands retain
            NotImplemented/original external protocol behavior.

        Returns
        -------
        Self | pl.Series | NotImplementedType
            The stated native/Python output representation. Genuine external callback choices and
            exceptions retain their normal protocol.

        Raises
        ------
        TypeError
            A supplied type, integer/bool protocol or parameter role is unsupported.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity."""
        return _binary_eager(self, other, reflected=True)

    def __sub__(self, other: Any) -> Self | pl.Series | NotImplementedType:
        """Subtract Delta/duration, or return a native Duration Series for dates.

        Parameters
        ----------
        other : Any
            Actual date/duration/Delta operand under ordinary Python negotiation. Unknown operands retain
            NotImplemented/original external protocol behavior.

        Returns
        -------
        Self | pl.Series | NotImplementedType
            The stated native/Python output representation. Genuine external callback choices and
            exceptions retain their normal protocol.

        Raises
        ------
        TypeError
            A supplied type, integer/bool protocol or parameter role is unsupported.
        ValueError
            A field, shape, precision reduction or localization rule is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity."""
        return _binary_eager(self, other, subtract=True)


# The namespaces can import Pldt after the public class is defined. The two
# inherited method groups need the same concrete type for postponed annotations.
from ._pldt import period as _period_methods, transform as _transform_methods
from ._pldt.namespaces import _ExprNamespace, _SeriesNamespace

for _module in (_period_methods, _transform_methods):
    vars(_module).update(Pldt=Pldt, _SeriesNamespace=_SeriesNamespace, _ExprNamespace=_ExprNamespace)
del _module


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
