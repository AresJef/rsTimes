"""Build immutable calendar and clock shifts with Delta for dates, datetimes, and rsTimes columns.

rstimes.Delta and rstimes.delta.Delta refer to the same class. Choose calendar
fields (years, quarters, months) for whole-month calendar steps, fixed-ratio
clock/day fields (weeks through nanoseconds, accepting fractional floats
combined at fixed ratios at construction) for calendar and wall-clock shifts,
and singular fields (year through nanosecond) to replace individual components.
When applied to aware datetimes or columns across a DST transition, Delta
shifts local wall-clock fields (for example, adding Delta(hours=24) across a
spring-forward night keeps the same local clock hour). To add elapsed UTC
instant time instead, add datetime.timedelta on Pddt/Pldt columns (or
pandas.Timestamp); for aware Python datetime or Pydt scalars, convert to UTC
first, add datetime.timedelta, and convert back if needed (because Python's
datetime + timedelta also operates on local wall-clock fields). Use natural
infix expressions (date + delta, date - delta, delta1 + delta2), apply_many to
shift an iterable in order, and to_timedelta to convert to a standard
datetime.timedelta. Only unpickle Delta data from trusted sources.

Examples
--------
>>> from datetime import date
>>> from rstimes import Delta
>>> date(2024, 1, 31) + Delta(months=1)
datetime.date(2024, 2, 29)
>>> delta = Delta(microseconds=-1)
>>> (delta.days, delta.hours, delta.minutes, delta.seconds, delta.microseconds)
(-1, 23, 59, 59, 999999)
"""
from datetime import date, datetime, timedelta
from typing import ClassVar, Iterable, TypeVar, overload, SupportsIndex
import numpy as np
from dateutil.relativedelta import relativedelta
_DateT = TypeVar('_DateT', bound=date)
_DeltaT = TypeVar('_DeltaT', bound='Delta')
_Metadata = dict[str, object] | tuple[dict[str, object] | None, dict[str, object]] | None
_State = tuple[str, int, tuple[int, ...], _Metadata]
_FixedAmount = SupportsIndex | float | np.float16 | np.float32 | np.float64

class Delta:
    """Immutable calendar and clock adjustment for dates, datetimes, and rsTimes columns.

    Use Delta when you want to add or subtract calendar months/years, shift
    calendar and local wall-clock fields by exact or fractional fixed-ratio
    units, or replace specific date and clock fields in one reusable value.

    Three parameter groups cover different kinds of changes:

    - Calendar steps (years, quarters, months): whole integers only (accepts
      int or objects implementing __index__, read once). Months are calendar
      steps, never approximated as fixed days, so floats (including 1.0) and
      booleans raise TypeError.
    - Fixed-ratio units (weeks, days, hours, minutes, seconds, milliseconds,
      microseconds, nanoseconds): combined at fixed ratios at construction
      (1 week = 7 days, 1 day = 24 hours, etc.). Accepts integers (or
      __index__) and binary floating-point numbers (Python float and supported
      binary floating-point scalars). Integer amounts stay exact; fractional
      amounts are combined and rounded once to the nearest nanosecond (ties to
      even). When applied to a datetime or column, Delta shifts local
      calendar/wall-clock fields rather than elapsed UTC instant time across
      DST transitions. For elapsed UTC instant time, use datetime.timedelta
      directly on Pddt/Pldt columns (or pandas.Timestamp); on aware Python
      datetime or Pydt scalars, convert to UTC before adding
      datetime.timedelta and convert back if needed (Python's datetime +
      timedelta also operates on local wall-clock fields). Booleans, Decimal,
      Fraction, complex numbers, strings, binary buffers, and objects with only
      __float__ are rejected.
    - Field replacements (year, month, day, weekday, hour, minute, second,
      millisecond, microsecond, nanosecond): integers (or __index__) or None
      to leave that replacement unset (except setting millisecond or
      microsecond with nanosecond=None still clears any sub-microsecond tail
      on the target). Explicit 0 on a clock field sets it to zero. Booleans
      and floats are rejected.

    Parameters
    ----------
    years, quarters, months : int, default 0
        Whole calendar units to add or subtract. Accepts int and __index__
        objects (read once); booleans and floats (including 1.0) raise
        TypeError.
    weeks, days, hours, minutes, seconds, milliseconds, microseconds : int | float, default 0
        Fixed-ratio units to add or subtract. Accepts integers (or
        __index__) and binary floating-point numbers. Integer inputs stay
        exact; float fractions are combined and rounded once to the nearest
        nanosecond, with ties to even. Booleans, Decimal, Fraction, and
        __float__-only objects are rejected.
    nanoseconds : int | float, keyword-only, default 0
        Relative nanoseconds combined with the other fixed-ratio units under
        the same numeric rules.
    year, month, day : int | None, default None
        Replace the date's year, month, or day. Must be positive integers (or
        __index__) when set; values above 9999, 12, or 31 are clamped to those
        upper bounds. None leaves the field unchanged.
    weekday : int | None, default None
        Move the result to a weekday in its ISO week: 0 (Monday) through
        6 (Sunday). None leaves the weekday unchanged.
    hour, minute, second : int | None, default None
        Replace clock fields: hour (0..23), minute (0..59), and second
        (0..59). None leaves a field unchanged; 0 sets it explicitly to zero.
    millisecond : int | None, default None
        Replace the millisecond field (0..999). Setting millisecond replaces
        the fractional second and, when nanosecond is None, clears any
        sub-microsecond tail on the target (and sub-millisecond microseconds
        unless microsecond is also set).
    microsecond : int | None, default None
        Replace the microsecond field (0..999999). When millisecond is also
        set, only the last three digits of microsecond are used. Setting
        microsecond without nanosecond clears any sub-microsecond tail on the
        target.
    nanosecond : int | None, keyword-only, default None
        Replace the sub-microsecond tail after the six microsecond digits
        (0..999). None leaves the tail unchanged only when neither millisecond
        nor microsecond is set; 0 clears it explicitly.

    Returns
    -------
    Delta
        A new immutable Delta with normalized relative fields and any explicit
        field replacements.

    Raises
    ------
    TypeError
        A numeric argument is a bool, a float is passed to a calendar or
        replacement field, or an unsupported type (such as Decimal, Fraction,
        str, or a binary buffer) is supplied.
    ValueError
        A float argument is NaN, or a replacement field is outside its valid
        range.
    OverflowError
        A float argument is infinite, or a numeric value or normalized total
        exceeds the supported 64-bit range.

    Notes
    -----
    When applied to a date or datetime, Delta replaces absolute fields first,
    adds relative calendar and clock amounts second, and adjusts weekday last.
    Moving into a shorter month clamps the day to that month's last day, so
    adding a month and subtracting a month may not return to the start date.

    Prefer natural infix operators (date + delta, delta + date, date - delta,
    delta1 + delta2, delta1 - delta2). Both + and - follow standard Python
    NotImplemented negotiation: Delta.__add__, __radd__, __sub__, and __rsub__
    return NotImplemented for unsupported operands (including NumPy arrays and
    delta - date; use date - delta instead), and __radd__ / __rsub__ return
    NotImplemented for another Delta so the left-hand operand controls
    dispatch. Exceptions from third-party conversions, custom constructors,
    and callbacks propagate unchanged.

    Target precision depends on the operand:

    - Python datetime and Pydt round the complete result once to microseconds
      (ties to even).
    - Python date selects the calendar day of the exact result from midnight.
    - pandas Timestamp, Pddt, Pldt, and Expr.pldt retain nanosecond precision;
      existing Pddt and Pldt columns keep their fixed unit and raise
      ValueError if the result does not fit without rounding.

    Delta values are immutable, hashable, and comparable for equality only
    (ordering with < or > raises TypeError). Calling __init__ again leaves an
    existing instance unchanged.

    Examples
    --------
    >>> from datetime import date
    >>> from rstimes import Delta
    >>> date(2024, 1, 31) + Delta(months=1)
    datetime.date(2024, 2, 29)
    >>> date(2024, 1, 31) + Delta(months=1, day=15)
    datetime.date(2024, 2, 15)

    >>> from rstimes import Delta
    >>> Delta(hours=1.5)
    <'Delta' (hours=1, minutes=30)>

    >>> from datetime import datetime
    >>> from rstimes import Delta
    >>> datetime(2024, 1, 1, microsecond=1) + Delta(nanoseconds=500)
    datetime.datetime(2024, 1, 1, 0, 0, 0, 2)
    >>> (Delta(hour=None).hour is None, Delta(hour=0).hour)
    (True, 0)
    """

    # Priority used in binary operations with NumPy arrays and scalars.
    __array_priority__: ClassVar[float]

    def __new__(cls: type[_DeltaT], years: SupportsIndex=0, quarters: SupportsIndex=0, months: SupportsIndex=0, weeks: _FixedAmount=0, days: _FixedAmount=0, hours: _FixedAmount=0, minutes: _FixedAmount=0, seconds: _FixedAmount=0, milliseconds: _FixedAmount=0, microseconds: _FixedAmount=0, year: SupportsIndex | None=None, month: SupportsIndex | None=None, day: SupportsIndex | None=None, weekday: SupportsIndex | None=None, hour: SupportsIndex | None=None, minute: SupportsIndex | None=None, second: SupportsIndex | None=None, millisecond: SupportsIndex | None=None, microsecond: SupportsIndex | None=None, *, nanoseconds: _FixedAmount=0, nanosecond: SupportsIndex | None=None) -> _DeltaT:
        """Allocate and initialize an immutable Delta (or subclass) instance.

        Accepts the same calendar, fixed-ratio, and replacement parameters
        as Delta(...). All validation and normalization happen here; calling
        __new__ directly returns a complete instance with no separate empty
        initialization step.

        Parameters
        ----------
        years, quarters, months : int, default 0
            Whole calendar units to add or subtract. Accepts int and __index__
            objects (read once); booleans and floats are rejected.
        weeks, days, hours, minutes, seconds, milliseconds, microseconds : int | float, default 0
            Fixed-ratio units to add or subtract. Accepts integers (or
            __index__) and binary floating-point numbers. Fractions are
            combined and rounded once to nanoseconds (ties to even). Booleans,
            Decimal, Fraction, and __float__-only objects are rejected.
        nanoseconds : int | float, keyword-only, default 0
            Relative nanoseconds combined with the other fixed-ratio units.
        year, month, day : int | None, default None
            Positive integer (or __index__) replacements clamped to 9999, 12,
            and 31, or None.
        weekday : int | None, default None
            ISO weekday replacement (0=Monday through 6=Sunday), or None.
        hour, minute, second, millisecond : int | None, default None
            Clock field replacements (0..23, 0..59, 0..59, 0..999), or None.
        microsecond : int | None, default None
            Microsecond replacement (0..999999), or None.
        nanosecond : int | None, keyword-only, default None
            Sub-microsecond replacement (0..999), or None.

        Returns
        -------
        Delta
            A complete immutable instance of cls.

        Raises
        ------
        TypeError
            A numeric argument is a bool, a float is passed to an integer-only
            field, or an unsupported numeric type is supplied.
        ValueError
            A float argument is NaN, or a replacement field is out of range.
        OverflowError
            A float argument is infinite, or a numeric value or normalized
            total exceeds 64-bit storage.
        """
        ...

    def __init__(self, years: SupportsIndex=0, quarters: SupportsIndex=0, months: SupportsIndex=0, weeks: _FixedAmount=0, days: _FixedAmount=0, hours: _FixedAmount=0, minutes: _FixedAmount=0, seconds: _FixedAmount=0, milliseconds: _FixedAmount=0, microseconds: _FixedAmount=0, year: SupportsIndex | None=None, month: SupportsIndex | None=None, day: SupportsIndex | None=None, weekday: SupportsIndex | None=None, hour: SupportsIndex | None=None, minute: SupportsIndex | None=None, second: SupportsIndex | None=None, millisecond: SupportsIndex | None=None, microsecond: SupportsIndex | None=None, *, nanoseconds: _FixedAmount=0, nanosecond: SupportsIndex | None=None) -> None:
        """Leave an already constructed immutable Delta unchanged.

        Delta fields are validated and frozen in __new__. Calling __init__
        again on an existing instance ignores the supplied arguments and
        preserves its fields and hash.

        Parameters
        ----------
        years, quarters, months : int, default 0
            Applied in __new__; ignored on repeated __init__ calls.
        weeks, days, hours, minutes, seconds, milliseconds, microseconds : int | float, default 0
            Applied in __new__; ignored on repeated __init__ calls.
        nanoseconds : int | float, keyword-only, default 0
            Applied in __new__; ignored on repeated __init__ calls.
        year, month, day, weekday, hour, minute, second, millisecond, microsecond : int | None, default None
            Applied in __new__; ignored on repeated __init__ calls.
        nanosecond : int | None, keyword-only, default None
            Applied in __new__; ignored on repeated __init__ calls.

        Returns
        -------
        None
            Always returns None without modifying the instance.
        """
        ...

    @classmethod
    def from_relativedelta(cls, rd: relativedelta) -> Delta:
        """Convert a dateutil.relativedelta into a Delta.

        Requires the optional python-dateutil package (install rsTimes[dateutil]
        and restart Python if it is not already available). Rules that Delta
        cannot represent accurately, such as weekday selectors or nonzero leapdays,
        raise ValueError instead of being silently dropped.

        Parameters
        ----------
        rd : relativedelta
            A dateutil.relativedelta instance whose relative amounts and absolute
            field settings can be represented by Delta.

        Returns
        -------
        Delta
            A new Delta (always the base Delta type, even when called on a
            subclass).

        Raises
        ------
        ImportError
            python-dateutil is not installed. Install rsTimes[dateutil] and
            restart Python.
        TypeError
            rd is not a dateutil.relativedelta instance.
        ValueError
            rd sets weekday or nonzero leapdays, or contains an out-of-range
            field value.
        OverflowError
            A converted field or normalized total exceeds the supported 64-bit
            range.

        Notes
        -----
        - Source fields are read directly without calling rd.normalized().
        - Following dateutil's conventions, zero on an absolute date field (year,
          month, day) means unset, whereas zero on a clock field (hour, minute,
          second, microsecond) is an explicit replacement.
        - Fractional fixed durations (days through microseconds) are combined and
          rounded once to nanoseconds, matching Delta(...).
        - The returned Delta uses Delta's own date, fold, and arithmetic rules;
          it is not a drop-in substitute for every relativedelta behavior.

        Examples
        --------
        >>> from dateutil.relativedelta import relativedelta
        >>> from rstimes import Delta
        >>> change = Delta.from_relativedelta(relativedelta(months=1, hours=1.5))
        >>> (change.months, change.hours, change.minutes)
        (1, 1, 30)
        """
        ...

    def to_timedelta(self, start: date | datetime | None=None) -> timedelta:
        """Convert this Delta to a datetime.timedelta, measured from start when needed.

        Call with no arguments when this Delta contains only fixed-ratio units
        (weeks through nanoseconds). Pass start whenever years, months, or
        absolute field settings are present so the length can be measured from a
        concrete date or timestamp.

        Parameters
        ----------
        start : date | datetime | None, default None
            Starting date or datetime used to compute (start + self) - start.
            Required when this Delta sets years, months, or any absolute field.

        Returns
        -------
        timedelta
            A standard-library datetime.timedelta. Any sub-microsecond remainder
            is rounded once at the end to the nearest microsecond, with ties to
            even.

        Raises
        ------
        ValueError
            start is None while this Delta contains years, months, or an absolute
            field; or applying this Delta to start fails validation (for example,
            pandas NaT).
        TypeError
            start is neither None nor a date/datetime instance, or custom
            arithmetic on start does not return a timedelta.
        OverflowError
            The adjusted year exceeds the target date range, or the resulting
            span exceeds datetime.timedelta's supported range.

        Notes
        -----
        - A date anchor produces whole days.
        - A Python datetime anchor uses Python's standard subtraction rules
          (wall-clock subtraction when both endpoints share the same tzinfo
          object).
        - A pandas Timestamp anchor measures elapsed instant time, retains
          nanosecond precision until the single final microsecond rounding, and
          supports spans larger than pandas Timedelta if datetime.timedelta can
          hold them.
        - Months are never approximated as a fixed number of days. Custom
          subclasses that override arithmetic keep control of their results and
          exceptions.

        Examples
        --------
        >>> from datetime import date
        >>> from rstimes import Delta
        >>> Delta(hours=25).to_timedelta()
        datetime.timedelta(days=1, seconds=3600)
        >>> Delta(months=1).to_timedelta(date(2024, 1, 31))
        datetime.timedelta(days=29)
        >>> Delta(nanoseconds=1500).to_timedelta()
        datetime.timedelta(microseconds=2)
        """
        ...

    def apply_many(self, values: Iterable[object]) -> list[object]:
        """Add this Delta to every item in values and return a list in input order.

        Each item is evaluated with the same rules, return types, and exceptions
        as value + self, including Python dates, datetimes, timedeltas, Deltas,
        and supported NumPy scalars. Outer strings and binary buffers (bytes,
        bytearray, memoryview, and their subclasses) are rejected before
        iteration so characters or bytes are never iterated as date items.

        Parameters
        ----------
        values : Iterable[object]
            Iterable of items supporting value + self (for example, a list,
            tuple, or generator). Outer str, bytes, bytearray, and memoryview
            values are rejected before reading any item.

        Returns
        -------
        list[object]
            Results in input order, matching [value + self for value in values].
            An empty iterable returns [].

        Raises
        ------
        TypeError
            values is a str, bytes, bytearray, memoryview (or subclass), or not
            iterable; or an item does not support value + self.
        ValueError
            An item fails date or NaT validation during value + self.
        OverflowError
            An item's result overflows its target date or duration range.
        Exception
            Errors raised by iteration or a custom __add__ method propagate
            unchanged. No partial list is returned, and an iterator stays
            consumed up to the failing item.

        Examples
        --------
        >>> from datetime import date
        >>> from rstimes import Delta
        >>> Delta(months=1).apply_many([date(2024, 1, 31), date(2024, 5, 31)])
        [datetime.date(2024, 2, 29), datetime.date(2024, 6, 30)]
        """
        ...

    @property
    def years(self) -> int:
        """Normalized relative years, including whole years carried from months and quarters.

        Negative calendar totals borrow from years so months stays in 0..11.

        Returns
        -------
        int
            Signed whole years.
        """
        ...

    @property
    def months(self) -> int:
        """Normalized relative months remaining after whole years (0..11).

        Negative month totals borrow from years, so months is always non-negative.

        Returns
        -------
        int
            Integer from 0 through 11.
        """
        ...

    @property
    def days(self) -> int:
        """Normalized relative days, including weeks and whole days carried from clock units.

        Negative fixed durations borrow from days so sub-day fields (hours
        through nanoseconds) remain non-negative.

        Returns
        -------
        int
            Signed whole days.
        """
        ...

    @property
    def hours(self) -> int:
        """Normalized relative hours remaining after whole days (0..23).

        Returns
        -------
        int
            Integer from 0 through 23.
        """
        ...

    @property
    def minutes(self) -> int:
        """Normalized relative minutes remaining after whole hours (0..59).

        Returns
        -------
        int
            Integer from 0 through 59.
        """
        ...

    @property
    def seconds(self) -> int:
        """Normalized relative seconds remaining after whole minutes (0..59).

        Returns
        -------
        int
            Integer from 0 through 59.
        """
        ...

    @property
    def microseconds(self) -> int:
        """Normalized relative microseconds remaining after whole seconds (0..999999).

        Returns
        -------
        int
            Integer from 0 through 999999.
        """
        ...

    @property
    def nanoseconds(self) -> int:
        """Normalized relative nanoseconds remaining after whole microseconds (0..999).

        Negative fixed durations borrow from days, so sub-day fields (hours
        through nanoseconds) are always non-negative.

        Returns
        -------
        int
            Integer from 0 through 999.

        Examples
        --------
        >>> from rstimes import Delta
        >>> Delta(nanoseconds=1500).nanoseconds
        500
        >>> (Delta(nanoseconds=-1).days, Delta(nanoseconds=-1).nanoseconds)
        (-1, 999)
        """
        ...

    @property
    def year(self) -> int | None:
        """Absolute year replacement (1..9999), or None when unset.

        Returns
        -------
        int | None
            Positive integer up to 9999 when set, or None when unset.
        """
        ...

    @property
    def month(self) -> int | None:
        """Absolute month replacement (1..12), or None when unset.

        Returns
        -------
        int | None
            Integer from 1 through 12 when set, or None when unset.
        """
        ...

    @property
    def day(self) -> int | None:
        """Absolute day-of-month replacement (1..31), or None when unset.

        Returns
        -------
        int | None
            Integer from 1 through 31 when set, or None when unset.
        """
        ...

    @property
    def weekday(self) -> int | None:
        """Absolute ISO weekday replacement (0=Monday through 6=Sunday), or None.

        Returns
        -------
        int | None
            Integer from 0 through 6 when set, or None when unset.
        """
        ...

    @property
    def hour(self) -> int | None:
        """Absolute hour replacement (0..23), or None when unset.

        Returns
        -------
        int | None
            Integer from 0 through 23 when set, or None when unset.
        """
        ...

    @property
    def minute(self) -> int | None:
        """Absolute minute replacement (0..59), or None when unset.

        Returns
        -------
        int | None
            Integer from 0 through 59 when set, or None when unset.
        """
        ...

    @property
    def second(self) -> int | None:
        """Absolute second replacement (0..59), or None when unset.

        Returns
        -------
        int | None
            Integer from 0 through 59 when set, or None when unset.
        """
        ...

    @property
    def microsecond(self) -> int | None:
        """Absolute microsecond replacement (0..999999), or None when unset.

        Returns
        -------
        int | None
            Integer from 0 through 999999 when set, or None when unset.
        """
        ...

    @property
    def nanosecond(self) -> int | None:
        """Absolute nanosecond replacement after the microsecond digits (0..999), or None.

        None leaves a target's sub-microsecond tail unchanged only when neither
        millisecond nor microsecond is set; setting either millisecond or
        microsecond with nanosecond=None clears the tail. Setting nanosecond=0
        explicitly clears the tail and makes the Delta truthy.

        Returns
        -------
        int | None
            Integer from 0 through 999 when set, or None when unset.

        Examples
        --------
        >>> from rstimes import Delta
        >>> (Delta().nanosecond is None, Delta(nanosecond=0).nanosecond)
        (True, 0)
        >>> bool(Delta(nanosecond=0))
        True
        """
        ...

    @overload
    def __add__(self, o: _DateT, /) -> _DateT:
        """Apply this Delta to a date/datetime/NumPy datetime64, or combine it with another duration.

        Apply this Delta to a Python date or datetime, keeping its concrete type.

        Replaces absolute fields first, adds relative calendar and clock amounts
        second, and adjusts weekday last. Standard datetime results preserve
        tzinfo and fold and round any sub-microsecond total once to
        microseconds (ties to even); Pydt results instead resolve regional
        local time via Pydt rules (preferring the original offset on repeated
        times, setting fold=0 when unambiguous, and choosing an existing local
        time across DST gaps). Date results select the calendar day of the
        exact midnight-based result.

        Parameters
        ----------
        o : date subclass
            Positional-only date or datetime (including Pydt and pandas
            Timestamp) to adjust.

        Returns
        -------
        date subclass
            Adjusted value with the same concrete type as o. pandas Timestamp
            retains nanoseconds unless an absolute millisecond or microsecond
            setting replaces the fractional second.

        Raises
        ------
        ValueError
            o is pandas NaT or the adjusted date is invalid.
        OverflowError
            The adjusted year exceeds the target date range, or an intermediate
            calculation overflows.

        Examples
        --------
        >>> from datetime import date
        >>> from rstimes import Delta
        >>> Delta(months=1, day=15) + date(2024, 1, 31)
        datetime.date(2024, 2, 15)
        """
        ...

    @overload
    def __add__(self, o: timedelta | Delta | relativedelta | np.timedelta64, /) -> Delta:
        """Apply this Delta to a date/datetime/NumPy datetime64, or combine it with another duration.

        Combine this Delta with another duration into a new Delta.

        Relative calendar and fixed-ratio amounts are added together. When
        both operands set the same absolute field, the right-hand operand wins;
        unset fields on the right keep the left-hand setting.

        Parameters
        ----------
        o : timedelta | Delta | relativedelta | numpy.timedelta64
            Positional-only duration or relative adjustment to add.

        Returns
        -------
        Delta
            A new base Delta with combined relative amounts and merged absolute
            fields.

        Raises
        ------
        ValueError
            The NumPy timedelta64 unit is unsupported (ps, fs, or as).
            o is NumPy NaT, or a relativedelta sets weekday or nonzero leapdays.
        OverflowError
            The combined relative total exceeds the supported 64-bit range.

        Examples
        --------
        >>> from rstimes import Delta
        >>> Delta(months=2, hour=9) + Delta(months=1, hour=0)
        <'Delta' (months=3, hour=0)>
        """
        ...

    @overload
    def __add__(self, o: np.datetime64, /) -> datetime:
        """Apply this Delta to a date/datetime/NumPy datetime64, or combine it with another duration.

        Apply this Delta to a NumPy datetime64 scalar, returning a naive datetime.

        Applies the same order as Python dates (absolute fields, relative
        amounts, then weekday) and rounds the final result once to microseconds
        (ties to even).

        Parameters
        ----------
        o : numpy.datetime64
            Positional-only scalar NumPy timestamp (arrays are not supported).

        Returns
        -------
        datetime
            A naive standard-library datetime. (Note: in a reversed expression
            o + self with a coarse Y/M/W/D datetime64 on the left, NumPy
            converts o to datetime.date first, returning a datetime.date.)

        Raises
        ------
        ValueError
            The NumPy datetime64 unit is unsupported (ps, fs, or as).
            o is NumPy NaT or falls outside Python's 1..9999 year range.
        OverflowError
            The intermediate or final date calculation overflows.

        Examples
        --------
        >>> import numpy as np
        >>> from rstimes import Delta
        >>> Delta(days=1) + np.datetime64("2024-01-31")
        datetime.datetime(2024, 2, 1, 0, 0)
        """
        ...

    @overload
    def __radd__(self, o: _DateT, /) -> _DateT:
        """Apply reflected addition (other + self) to a date, duration, or NumPy scalar.

        Apply this Delta to a left-hand Python date or datetime (o + self).

        Prefer the natural infix expression o + delta. Python calls this
        reflected slot when o.__add__(delta) returns NotImplemented (for
        example, for datetime.date, datetime.datetime, and Pydt). Follows the
        same application order, precision, and tzinfo/fold rules as __add__
        (standard datetime preserves fold; Pydt resolves regional local time
        via Pydt rules).

        Parameters
        ----------
        o : date subclass
            Positional-only left-hand date or datetime (including Pydt and
            pandas Timestamp).

        Returns
        -------
        date subclass
            Adjusted value with the same concrete type as o.

        Raises
        ------
        ValueError
            o is pandas NaT or the adjusted date is invalid.
        OverflowError
            The adjusted year exceeds the target date range, or an intermediate
            calculation overflows.

        Examples
        --------
        >>> from datetime import date
        >>> from rstimes import Delta
        >>> date(2024, 1, 31) + Delta(months=1)
        datetime.date(2024, 2, 29)
        """
        ...

    @overload
    def __radd__(self, o: timedelta | relativedelta | np.timedelta64, /) -> Delta:
        """Apply reflected addition (other + self) to a date, duration, or NumPy scalar.

        Combine a left-hand duration with this Delta (o + self) into a new Delta.

        Relative amounts are added together, and right-hand absolute fields on
        self take precedence over left-hand settings on the same field. In an
        expression o + self, NumPy raises TypeError for left-hand timedelta64
        with calendar units Y or M before reflected dispatch; calling
        self.__radd__(o) directly returns a Delta.

        Parameters
        ----------
        o : timedelta | relativedelta | numpy.timedelta64
            Positional-only left-hand duration or relative adjustment.

        Returns
        -------
        Delta
            A new base Delta with combined relative amounts and merged absolute
            fields.

        Raises
        ------
        TypeError
            NumPy rejects Y/M timedelta64 on the left of a + expression.
        ValueError
            The NumPy timedelta64 unit is unsupported (ps, fs, or as).
            o is NumPy NaT, or a relativedelta sets weekday or nonzero leapdays.
        OverflowError
            The combined relative total exceeds the supported 64-bit range.

        Examples
        --------
        >>> from datetime import timedelta
        >>> from rstimes import Delta
        >>> timedelta(hours=12) + Delta(hours=14)
        <'Delta' (days=1, hours=2)>
        """
        ...

    @overload
    def __radd__(self, o: np.datetime64, /) -> datetime:
        """Apply reflected addition (other + self) to a date, duration, or NumPy scalar.

        Apply this Delta to a left-hand NumPy datetime64 scalar (o + self).

        In an expression o + self, NumPy converts coarse datetime64 units
        (Y, M, W, D) to datetime.date before reflected dispatch, returning a
        datetime.date; calling self.__radd__(o) directly returns a naive
        datetime.

        Parameters
        ----------
        o : numpy.datetime64
            Positional-only left-hand scalar NumPy timestamp (arrays are not
            supported).

        Returns
        -------
        datetime
            A naive standard-library datetime when called directly with
            numpy.datetime64 (or datetime.date in o + self for Y/M/W/D units).

        Raises
        ------
        ValueError
            The NumPy datetime64 unit is unsupported (ps, fs, or as).
            o is NumPy NaT or falls outside Python's 1..9999 year range.
        OverflowError
            The intermediate or final date calculation overflows.

        Examples
        --------
        >>> import numpy as np
        >>> from rstimes import Delta
        >>> np.datetime64("2024-01-31T12:00") + Delta(hours=2)
        datetime.datetime(2024, 1, 31, 14, 0)
        """
        ...

    def __sub__(self, o: timedelta | Delta | relativedelta | np.timedelta64, /) -> Delta:
        """Subtract another duration from this Delta, returning a new base Delta.

        Prefer the natural infix expression delta - other. Subtracts the
        right-hand relative amounts from self. Dates, datetimes, and other
        unsupported operands return NotImplemented so delta - date raises
        TypeError; write date - delta instead (handled by __rsub__).

        Parameters
        ----------
        o : timedelta | Delta | relativedelta | numpy.timedelta64
            Positional-only duration or relative adjustment to subtract.

        Returns
        -------
        Delta
            A new base Delta with subtracted relative amounts and merged
            absolute fields (or NotImplemented when called directly with an
            unsupported operand).

        Raises
        ------
        TypeError
            The - expression fails after NotImplemented (for example,
            delta - date).
        ValueError
            The NumPy timedelta64 unit is unsupported (ps, fs, or as), o is
            NaT, or a relativedelta sets weekday or nonzero leapdays.
        OverflowError
            Subtraction or normalization exceeds the supported 64-bit range.

        Examples
        --------
        >>> from rstimes import Delta
        >>> Delta(days=3, hours=2) - Delta(hours=5)
        <'Delta' (days=2, hours=21)>
        """
        ...

    @overload
    def __rsub__(self, o: _DateT, /) -> _DateT:
        """Subtract this Delta from a left-hand date, duration, or NumPy scalar (other - self).

        Subtract this Delta from a left-hand Python date or datetime (o - self).

        Prefer the natural infix expression o - delta. Python calls this
        reflected slot when o.__sub__(delta) returns NotImplemented. Replaces
        absolute fields first, subtracts relative calendar and clock amounts
        second, and adjusts weekday last. Standard datetime results preserve
        tzinfo and fold; Pydt results resolve regional local time via Pydt
        rules.

        Parameters
        ----------
        o : date subclass
            Positional-only left-hand date or datetime (including Pydt and
            pandas Timestamp).

        Returns
        -------
        date subclass
            Adjusted value with the same concrete type as o.

        Raises
        ------
        ValueError
            o is pandas NaT or the adjusted date is invalid.
        OverflowError
            The adjusted year exceeds the target date range, or negation or
            an intermediate calculation overflows.

        Examples
        --------
        >>> from datetime import date
        >>> from rstimes import Delta
        >>> date(2024, 3, 31) - Delta(months=1)
        datetime.date(2024, 2, 29)
        """
        ...

    @overload
    def __rsub__(self, o: timedelta | relativedelta | np.timedelta64, /) -> Delta:
        """Subtract this Delta from a left-hand date, duration, or NumPy scalar (other - self).

        Subtract this Delta from a left-hand duration (o - self), returning a Delta.

        In an expression o - self, NumPy raises TypeError for left-hand
        timedelta64 with calendar units Y or M before reflected dispatch;
        calling self.__rsub__(o) directly returns a Delta.

        Parameters
        ----------
        o : timedelta | relativedelta | numpy.timedelta64
            Positional-only left-hand duration or relative adjustment.

        Returns
        -------
        Delta
            A new base Delta representing o - self.

        Raises
        ------
        TypeError
            NumPy rejects Y/M timedelta64 on the left of a - expression.
        ValueError
            The NumPy timedelta64 unit is unsupported (ps, fs, or as).
            o is NumPy NaT, or a relativedelta sets weekday or nonzero leapdays.
        OverflowError
            Subtraction or normalization exceeds the supported 64-bit range.

        Examples
        --------
        >>> from datetime import timedelta
        >>> from rstimes import Delta
        >>> timedelta(days=2) - Delta(hours=6)
        <'Delta' (days=1, hours=18)>
        """
        ...

    @overload
    def __rsub__(self, o: np.datetime64, /) -> datetime:
        """Subtract this Delta from a left-hand date, duration, or NumPy scalar (other - self).

        Subtract this Delta from a left-hand NumPy datetime64 scalar (o - self).

        In an expression o - self, NumPy converts coarse datetime64 units
        (Y, M, W, D) to datetime.date before reflected dispatch, returning a
        datetime.date; calling self.__rsub__(o) directly returns a naive
        datetime.

        Parameters
        ----------
        o : numpy.datetime64
            Positional-only left-hand scalar NumPy timestamp (arrays are not
            supported).

        Returns
        -------
        datetime
            A naive standard-library datetime when called directly with
            numpy.datetime64 (or datetime.date in o - self for Y/M/W/D units).

        Raises
        ------
        ValueError
            The NumPy datetime64 unit is unsupported (ps, fs, or as).
            o is NumPy NaT or falls outside Python's 1..9999 year range.
        OverflowError
            Negation or date calculation overflows.

        Examples
        --------
        >>> import numpy as np
        >>> from rstimes import Delta
        >>> np.datetime64("2024-03-01T00:00") - Delta(days=1)
        datetime.datetime(2024, 2, 29, 0, 0)
        """
        ...

    def __neg__(self) -> Delta:
        """Negate all relative fields while keeping absolute field replacements unchanged.

        Returns
        -------
        Delta
            A new base Delta with negated relative amounts and the same
            absolute field settings.

        Raises
        ------
        OverflowError
            Negating a minimum-boundary years or days value overflows 64-bit
            storage.

        Examples
        --------
        >>> from rstimes import Delta
        >>> -Delta(days=2, hours=3, hour=9)
        <'Delta' (days=-3, hours=21, hour=9)>
        """
        ...

    def __abs__(self) -> Delta:
        """Make the calendar group and fixed-duration group non-negative independently.

        If the normalized calendar total (years and months) is negative, it is
        negated as a group; if the normalized fixed-duration total (days through
        nanoseconds) is negative, it is negated as a group. Absolute field
        settings (year through nanosecond) are kept unchanged.

        Returns
        -------
        Delta
            A new Delta whose calendar total and fixed-duration total are both
            non-negative, with all absolute field settings preserved.

        Raises
        ------
        OverflowError
            Negating a minimum-boundary years or days value overflows 64-bit
            storage.

        Examples
        --------
        >>> from rstimes import Delta
        >>> abs(Delta(days=-2, hours=3))
        <'Delta' (days=1, hours=21)>
        >>> abs(Delta(months=-1, days=2))
        <'Delta' (months=1, days=2)>
        """
        ...

    def __eq__(self, o: object, /) -> bool:
        """Return True if another Delta has identical normalized fields.

        Compares all 8 relative fields and all 9 absolute fields; subclass
        attributes do not affect equality. Direct calls with non-Delta operands
        return NotImplemented, which Python evaluates as False for ==.

        Parameters
        ----------
        o : object
            Positional-only object to compare against this Delta.

        Returns
        -------
        bool
            True if o is a Delta with identical relative and absolute fields,
            False if o is a Delta with different fields, or NotImplemented when
            called directly with a non-Delta operand.

        Notes
        -----
        A subclass that inherits __eq__ keeps value equality even when
        __hash__ is set to None or only __ne__ is overridden. A subclass that
        defines its own __eq__ keeps standard Python comparison dispatch.
        """
        ...

    def __ne__(self, o: object, /) -> bool:
        """Return True if another Delta differs in any normalized field.

        Direct calls with non-Delta operands return NotImplemented, which
        Python evaluates as True for !=.

        Parameters
        ----------
        o : object
            Positional-only object to compare against this Delta.

        Returns
        -------
        bool
            True if o is a Delta with different relative or absolute fields,
            False if all fields match, or NotImplemented when called directly
            with a non-Delta operand.

        Notes
        -----
        A subclass that overrides __eq__ without overriding __ne__ delegates
        here to the negation of its own __eq__, preserving NotImplemented and
        any exception raised by __eq__.
        """
        ...

    def __bool__(self) -> bool:
        """Return True if any relative amount is nonzero or any absolute field is set.

        An explicit zero on an absolute field (such as hour=0 or nanosecond=0) is
        a real setting, so it makes the Delta truthy. Only an empty Delta with
        all relative amounts equal to zero and all absolute fields unset is False.

        Returns
        -------
        bool
            True if applying this Delta can change a date or clock; False if it
            is a no-op Delta().

        Examples
        --------
        >>> from rstimes import Delta
        >>> (bool(Delta()), bool(Delta(hour=0)), bool(Delta(nanosecond=0)))
        (False, True, True)
        """
        ...

    def __repr__(self) -> str:
        """Return a readable summary of the class name and all active fields.

        Zero relative fields and unset absolute fields are omitted; weekday is
        shown as MO through SU. str(delta) returns the same string.

        Returns
        -------
        str
            Summary in the form <'Delta' (field=value, ...)>.

        Examples
        --------
        >>> from rstimes import Delta
        >>> repr(Delta(days=2, weekday=0))
        "<'Delta' (days=2, weekday=MO)>"
        """
        ...

    def __hash__(self) -> int:
        """Return a hash derived from the normalized relative and absolute fields.

        Equal Delta instances always share the same hash. Additional subclass
        attributes are not included in the hash.

        Returns
        -------
        int
            Integer hash value for dictionary keys and set membership.
        """
        ...

    def __getstate__(self) -> _State:
        """Return the version 2 serialization tuple used by pickle and copy.

        Returns
        -------
        tuple[str, int, tuple[int, ...], dict[str, object] | tuple[dict[str, object] | None, dict[str, object]] | None]
            A four-item tuple: ("rstimes.delta", 2, fields, subclass_attrs),
            where fields is a tuple of 17 normalized integers (8 relative fields
            followed by 9 absolute fields, using -1 for unset absolute fields)
            and subclass_attrs holds any subclass __dict__ or slot attributes
            (None for a plain Delta). Derived caches are excluded.

        Notes
        -----
        Use pickle or copy rather than editing this tuple manually. Only unpickle
        data from trusted sources. Version 1 and older microsecond-only state
        formats are rejected when restoring; re-save values with the current
        version instead.

        Examples
        --------
        >>> from rstimes import Delta
        >>> tag, version, fields, attrs = Delta(days=1, nanosecond=0).__getstate__()
        >>> (tag, version, len(fields), fields[2], fields[-1], attrs)
        ('rstimes.delta', 2, 17, 1, 0, None)
        """
        ...

    def __setstate__(self, state: object) -> None:
        """Restore saved subclass attributes while keeping this Delta's fields unchanged.

        Parameters
        ----------
        state : object
            Version 2 state tuple produced by __getstate__, or subclass attribute
            state passed by pickle.

        Returns
        -------
        None
            Restores subclass attributes in place without modifying the Delta's
            frozen relative or absolute fields.

        Raises
        ------
        TypeError
            state has an unsupported container or field type.
        ValueError
            state is malformed, uses an unsupported version, or does not match
            this Delta's existing fields.
        OverflowError
            A saved field integer exceeds 64-bit storage.

        Notes
        -----
        Only unpickle data from trusted sources. Slot entries are captured
        before attribute setters run, and errors raised by subclass attribute
        setters propagate unchanged.
        """
        ...

    def __reduce__(self) -> tuple[object, ...]:
        """Return the pickle reconstruction recipe for this Delta.

        Returns
        -------
        tuple[object, ...]
            Pickle reconstruction tuple preserving all 17 normalized fields and
            any subclass attributes.

        Notes
        -----
        Use pickle or copy rather than editing this tuple manually. Only
        unpickle data from trusted sources.
        """
        ...

    def __reduce_ex__(self, protocol: SupportsIndex, /) -> tuple[object, ...]:
        """Return the pickle reconstruction recipe for the requested protocol.

        Parameters
        ----------
        protocol : int
            Pickle protocol version requested by the caller.

        Returns
        -------
        tuple[object, ...]
            Pickle reconstruction tuple preserving all 17 normalized fields and
            any subclass attributes.

        Notes
        -----
        Use pickle or copy rather than editing this tuple manually. Only
        unpickle data from trusted sources.
        """
        ...
