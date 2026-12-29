"""Work with single microsecond-precision datetimes using Pydt calendar, boundary, and timezone helpers."""

from __future__ import annotations

import datetime as _dt
from datetime import datetime
from typing import TYPE_CHECKING, Self, SupportsIndex, Literal, TypedDict, Unpack, overload

if TYPE_CHECKING:
    import numpy as np
    from time import struct_time as _struct_time
    from dateutil.relativedelta import relativedelta
    from .delta import Delta
    from .parser import Configs

type _BinaryNumber = SupportsIndex | float | np.float16 | np.float32 | np.float64
type DatetimeLike = str | _dt.date | np.datetime64 | _BinaryNumber


class _ReplaceFields(TypedDict, total=False):
    """Keyword fields accepted by Pydt.__replace__.

    Parameters
    ----------
    year, month, day, hour, minute, second, microsecond, fold : int or None, optional
        New numeric fields. Omitted values and None preserve the stored field.
    tzinfo : tzinfo, str or None, optional
        Omitted preserves the timezone; None removes it; a name selects ZoneInfo.

    Returns
    -------
    _ReplaceFields
        A keyword dictionary; pass its fields to Pydt.__replace__().
    """
    year: SupportsIndex | None
    month: SupportsIndex | None
    day: SupportsIndex | None
    hour: SupportsIndex | None
    minute: SupportsIndex | None
    second: SupportsIndex | None
    microsecond: SupportsIndex | None
    tzinfo: _dt.tzinfo | str | None
    fold: SupportsIndex | np.bool_ | None


__all__ = ["Pydt"]

_UNSET: _dt.tzinfo | str | None

class Pydt(datetime):
    """Immutable datetime.datetime subclass with calendar, boundary, and timezone methods.

    Pydt stores microsecond-precision dates from year 1 through 9999 and
    accepts IANA timezone names (such as "Asia/Shanghai") directly wherever a
    tzinfo is expected. Unlike plain datetime, constructing or replacing into
    a nonexistent regional local time raises ValueError.

    Parameters
    ----------
    year, month, day : int, default 1
        Calendar date fields (year 1..9999, month 1..12, day 1..31). Accepts
        Python int and objects implementing __index__ (read once). Booleans,
        floats (including 1.0), strings, and binary buffers are rejected.
    hour, minute, second, microsecond : int, default 0
        Clock fields (hour 0..23, minute 0..59, second 0..59, microsecond
        0..999999). Accepts Python int and __index__ objects (read once);
        booleans and floats are rejected.
    tzinfo : datetime.tzinfo | str | None, default None
        Timezone object or IANA name (resolved via ZoneInfo). Keys must be
        valid UTF-8 up to 128 bytes total (including '/' separators) and at
        most 64 UTF-8 bytes per '/'-separated segment, without path traversal
        or reserved device names. None creates a naive Pydt. Nonexistent
        regional local times raise ValueError.
    fold : int | bool, default 0
        Selects the earlier (0) or later (1) occurrence of an ambiguous
        repeated local time (accepts 0/1 integers, __index__, or booleans).
        Does not make a nonexistent local time valid.

    Returns
    -------
    Pydt
        A new immutable Pydt instance.

    Raises
    ------
    TypeError
        A date/clock field is a bool, a float, or does not implement
        __index__; fold has an unsupported type; or tzinfo is neither None,
        tzinfo, nor str.
    ValueError
        The calendar date is invalid, fold is an integer other than 0 or 1,
        the IANA timezone key is invalid or unknown, or the local time does
        not exist in a regional timezone.
    OverflowError
        An integer argument exceeds the supported range.

    Notes
    -----
    - Calling convention: native calendar, boundary, timezone, arithmetic, and
      factory methods accept self (or cls) as positional-only (/). Call them
      as dt.is_year(2024), dt.is_year(year=2024), or Pydt.is_year(dt, 2024);
      passing self=dt or cls=Pydt as a keyword raises TypeError.
    - Inheritance and return types: Pydt is a true datetime.datetime subclass.
      Overridden date-producing methods (to_*, add, sub, replace, __replace__,
      astimezone, tz_*, round, ceil, floor, snap, fsp, normalize, combine,
      parse, strptime, now, today, utcnow, from*, and +/- with durations)
      return the same Pydt subclass. Subtracting another date or datetime
      returns datetime.timedelta. Inherited standard-library methods that Pydt
      does not override (such as date, time, timetz, isoformat, utcoffset,
      tzname, timestamp, toordinal, isocalendar, weekday, and isoweekday)
      delegate directly to Python's datetime.datetime.
    - Epoch factory comparison (same value 1):
      fromtimestamp(1, tz) converts UTC instant +1 s into tz (ties-to-even to
      us); fromseconds(1, tz) reads naive seconds and attaches tz without
      conversion (floats floored to us); frommicroseconds(1, tz) reads exact
      integer microseconds and attaches tz without conversion; root
      rstimes.from_unix_ms(1) returns a standard UTC datetime from exact
      integer milliseconds. All reject bool, Decimal, Fraction, binary
      buffers, and __float__-only objects.
    - Calendar moves (to_month, to_year, add, sub) clamp days to shorter
      months, prefer the original UTC offset on repeated local times, and
      choose an existing local time across DST gaps.
    - Period boundaries (to_start_of, to_end_of) stay inside the requested
      period; round, ceil, and floor round local clock fields to the grid.
    - Comparisons, hashing, and subtraction with standard datetimes follow
      Python semantics. Comparisons with a pandas Timestamp preserve exact
      nanoseconds without rounding; subtracting a pandas Timestamp rounds once
      to microseconds (ties to even).

    Examples
    --------
    >>> from rstimes import Pydt
    >>> Pydt(2024, 1, 31).to_month(1).isoformat()
    '2024-02-29T00:00:00'
    >>> Pydt(2024, 5, 7, 12, tzinfo="Asia/Shanghai").tz_convert("UTC").hour
    4

    >>> from rstimes import Pydt, from_unix_ms
    >>> Pydt.fromtimestamp(1, "Asia/Shanghai").isoformat()
    '1970-01-01T08:00:01+08:00'
    >>> Pydt.fromseconds(1, "Asia/Shanghai").isoformat()
    '1970-01-01T00:00:01+08:00'
    >>> Pydt.frommicroseconds(1, "Asia/Shanghai").isoformat()
    '1970-01-01T00:00:00.000001+08:00'
    >>> from_unix_ms(1).isoformat()
    '1970-01-01T00:00:00.001000+00:00'
    """

    def isoyear(self, /) -> int:
        """Return the ISO week-numbering year.

        Near January 1 or December 31, the ISO year can differ by one from the
        Gregorian calendar year.

        Returns
        -------
        int
            ISO week-numbering year.

        Examples
        --------
        >>> from rstimes import Pydt
        >>> (Pydt(2021, 1, 1).year, Pydt(2021, 1, 1).isoyear())
        (2021, 2020)
        """
        ...

    def isoweek(self, /) -> int:
        """Return the ISO week number (1..53).

        Returns
        -------
        int
            ISO week number from 1 through 53.
        """
        ...

    def is_year(self, /, year: SupportsIndex) -> bool:
        """Return True if this datetime's calendar year equals year.

        Call as dt.is_year(2024) or Pydt.is_year(dt, 2024); self is
        positional-only (passing self= raises TypeError).

        Parameters
        ----------
        year : int
            Calendar year to compare against. Accepts int and __index__
            objects (read once); booleans and floats are rejected.

        Returns
        -------
        bool
            True if self.year == year; False otherwise.

        Raises
        ------
        TypeError
            year is a bool, a float, or does not implement __index__.
        OverflowError
            year exceeds the supported integer range.
        """
        ...

    def leap_bt_year(self, /, year: SupportsIndex) -> int:
        """Count leap years in the half-open range [min(self.year, year), max(self.year, year)).

        Includes the smaller year if it is a leap year and excludes the larger
        year; the result is always non-negative regardless of argument order.

        Parameters
        ----------
        year : int
            Target year in 1 through 9999. Accepts int and __index__ objects
            (read once); booleans and floats are rejected.

        Returns
        -------
        int
            Non-negative count of leap years from the smaller year (inclusive)
            up to the larger year (exclusive).

        Raises
        ------
        TypeError
            year is a bool, a float, or does not implement __index__.
        ValueError
            year is outside 1..9999.
        OverflowError
            year exceeds the supported integer range.
        """
        ...

    @property
    def quarter(self, /) -> int:
        """Calendar quarter, 1 through 4.

        Returns
        -------
        int
            Calendar quarter, 1 through 4.
        """
        ...

    def is_quarter(self, /, quarter: SupportsIndex) -> bool:
        """Return True if this datetime falls in the given calendar quarter (1..4).

        Parameters
        ----------
        quarter : int
            Quarter number to compare against (1 through 4). Accepts int and
            __index__ objects (read once); non-matching integers return False,
            while booleans and floats raise TypeError.

        Returns
        -------
        bool
            True if self.quarter == quarter; False otherwise.

        Raises
        ------
        TypeError
            quarter is a bool, a float, or does not implement __index__.
        OverflowError
            quarter exceeds the supported integer range.
        """
        ...

    def is_month(self, /, month: SupportsIndex | str) -> bool:
        """Return True if this datetime's month matches a month number or name.

        Parameters
        ----------
        month : int | str
            Month number (1..12, accepting int or __index__ read once) or a
            month name in rsTimes's default vocabulary (for example, "Feb" or
            "February"). Non-matching integers return False; unknown or empty
            names raise ValueError.

        Returns
        -------
        bool
            True if the calendar month matches month; False otherwise.

        Raises
        ------
        TypeError
            month is a bool, a float, or neither an integer index nor a str.
        ValueError
            month is an unknown or empty month name.
        OverflowError
            An integer month exceeds the supported range.
        """
        ...

    def is_weekday(self, /, weekday: SupportsIndex | str) -> bool:
        """Return True if this datetime's weekday matches a number (0=Monday) or name.

        Parameters
        ----------
        weekday : int | str
            Weekday number (0=Monday through 6=Sunday, accepting int or
            __index__ read once) or a weekday name in rsTimes's default
            vocabulary (for example, "Mon" or "Monday"). Non-matching integers
            return False; unknown or empty names raise ValueError.

        Returns
        -------
        bool
            True if the weekday matches weekday; False otherwise.

        Raises
        ------
        TypeError
            weekday is a bool, a float, or neither an integer index nor a str.
        ValueError
            weekday is an unknown or empty weekday name.
        OverflowError
            An integer weekday exceeds the supported range.
        """
        ...

    def is_day(self, /, day: SupportsIndex) -> bool:
        """Return True if this datetime's day of the month equals day.

        Parameters
        ----------
        day : int
            Day of month to compare against. Accepts int and __index__ objects
            (read once); non-matching integers return False, while booleans and
            floats raise TypeError.

        Returns
        -------
        bool
            True if self.day == day; False otherwise.

        Raises
        ------
        TypeError
            day is a bool, a float, or does not implement __index__.
        OverflowError
            day exceeds the supported integer range.
        """
        ...

    def month_name(self, /, locale: str | None=None) -> str:
        """Return the full month name in the requested locale (default English).

        Parameters
        ----------
        locale : str | None, default None
            CLDR locale identifier (for example, 'en_US' or 'zh_CN'). None
            returns the English name.

        Returns
        -------
        str
            Full localized month name.

        Raises
        ------
        TypeError
            locale is neither None nor a str.
        ValueError
            The locale is unknown or contains an unpaired surrogate.
        """
        ...

    def weekday_name(self, /, locale: str | None=None) -> str:
        """Return the full weekday name in the requested locale (default English).

        Parameters
        ----------
        locale : str | None, default None
            CLDR locale identifier (for example, 'en_US' or 'zh_CN'). None
            returns the English name.

        Returns
        -------
        str
            Full localized weekday name.

        Raises
        ------
        TypeError
            locale is neither None nor a str.
        ValueError
            The locale is unknown or contains an unpaired surrogate.
        """
        ...

    @property
    def millisecond(self, /) -> int:
        """Millisecond part of the current second, from 0 through 999.

        Returns
        -------
        int
            Millisecond part of the current second, from 0 through 999.
        """
        ...

    def is_long_year(self, /) -> bool:
        """Return whether the local calendar year contains 53 ISO weeks.

        Use the datetime's local Gregorian year even when the date's ISO week belongs
        to the preceding or following year.

        Returns
        -------
        bool
            True if the local calendar year contains 53 ISO weeks.

        Examples
        --------
        >>> from rstimes import Pydt
        >>> Pydt(2021, 1, 1).is_long_year()
        False
        >>> Pydt(2020, 1, 1).is_long_year()
        True
        """
        ...

    def days_in_year(self, /) -> int:
        """Return the total number of days in this datetime's calendar year (365 or 366).

        Returns
        -------
        int
            366 in a leap year, or 365 otherwise.
        """
        ...

    def days_bf_year(self, /) -> int:
        """Return the total number of calendar days before January 1 of this year, from year 1.

        Returns
        -------
        int
            Zero-based day count from 0001-01-01 to the start of self.year.
        """
        ...

    def days_in_quarter(self, /) -> int:
        """Return the total number of days in this datetime's calendar quarter (90..92).

        Returns
        -------
        int
            Number of days in self.quarter (90 to 92 depending on quarter and
            leap year).
        """
        ...

    def days_bf_quarter(self, /) -> int:
        """Return the number of days in this year before the start of this quarter.

        Returns
        -------
        int
            Elapsed days in self.year prior to the first day of self.quarter.
        """
        ...

    def day_of_quarter(self, /) -> int:
        """Return the one-based day number within this calendar quarter (1..92).

        Returns
        -------
        int
            Day number within self.quarter, starting at 1.
        """
        ...

    def days_bf_month(self, /) -> int:
        """Return the number of days in this year before the first day of this month.

        Returns
        -------
        int
            Elapsed days in self.year prior to the first day of self.month.
        """
        ...

    def day_of_month(self, /) -> int:
        """Return the one-based day of the month (1..31).

        Returns
        -------
        int
            Day number within self.month (same value as self.day).
        """
        ...

    def __new__(
        cls,
        year: SupportsIndex=1,
        month: SupportsIndex=1,
        day: SupportsIndex=1,
        hour: SupportsIndex=0,
        minute: SupportsIndex=0,
        second: SupportsIndex=0,
        microsecond: SupportsIndex=0,
        tzinfo: _dt.tzinfo | str | None=None,
        *,
        fold: SupportsIndex | np.bool_=0,
    ) -> Self:
        """Allocate and validate a new Pydt (or subclass) instance.

        Parameters
        ----------
        year, month, day : int, default 1
            Calendar date fields (year 1..9999, month 1..12, day 1..31).
            Accepts int and __index__ objects (read once); booleans and floats
            are rejected.
        hour, minute, second, microsecond : int, default 0
            Clock fields (0..23, 0..59, 0..59, 0..999999). Accepts int and
            __index__ objects (read once); booleans and floats are rejected.
        tzinfo : datetime.tzinfo | str | None, default None
            Timezone object or IANA name (resolved via ZoneInfo; up to 128
            UTF-8 bytes total including '/' separators and at most 64 UTF-8
            bytes per '/'-separated segment). Nonexistent regional local times
            raise ValueError.
        fold : int | bool, default 0
            0 (earlier) or 1 (later) occurrence of a repeated local time.

        Returns
        -------
        Pydt
            A new immutable instance of cls.

        Raises
        ------
        TypeError
            A field, fold, or tzinfo has an unsupported type (booleans and
            floats rejected for date/clock fields).
        ValueError
            The date, fold value (not 0 or 1), timezone name, or regional local
            time is invalid.
        OverflowError
            An integer argument exceeds the supported range.
        """
        ...

    def to_month(self, /, offset: SupportsIndex, day: SupportsIndex | None=None) -> Self:
        """Shift by offset calendar months, clamping the day to the target month's length.

        Parameters
        ----------
        offset : int
            Signed number of calendar months to shift (0 stays in the current
            month). Booleans and floats are rejected.
        day : int | None, default None
            Optional day of month (1..31) to select after shifting, clamped to
            the destination month's last day. None keeps the current day.

        Returns
        -------
        Pydt
            Shifted value of the same Pydt subclass (may return self if
            unchanged). Keeps the clock when that local time exists in a
            regional timezone; across a DST gap, selects an existing local
            time.

        Raises
        ------
        TypeError
            offset is a bool, a float, or does not implement __index__; or a
            non-None day is a bool, a float, or does not implement __index__.
        ValueError
            day is outside 1..31.
        OverflowError
            offset or the resulting date falls outside years 1..9999.
        """
        ...

    @classmethod
    def parse(
        cls, /,
        dtobj: DatetimeLike,
        default: DatetimeLike | None=None,
        yearfirst: bool | np.bool_ | None=None,
        dayfirst: bool | np.bool_ | None=None,
        ignoretz: bool | np.bool_=True,
        isoformat: bool | np.bool_=True,
        strict: bool | np.bool_=False,
        cfg: Configs | None=None,
    ) -> Self:
        """Parse text or a supported scalar date/time value into this Pydt class.

        Parameters
        ----------
        dtobj : DatetimeLike
            Date/time text, Python date or datetime, numeric epoch seconds, or
            NumPy datetime64 scalar. Booleans, NaN, NaT, and collections are
            rejected.
        default : DatetimeLike | None, default None
            Complete fallback date used to fill missing year, month, and day in
            text inputs. Read and validated on text inputs (even when the text
            already specifies a full date) and ignored on non-text inputs. A
            datetime default also supplies fold; otherwise fold=0.
        yearfirst : bool | None, default None
            Prefer a leading year in ambiguous numeric date text. None uses cfg
            (or True when cfg is None). Validated on both text and non-text
            inputs.
        dayfirst : bool | None, default None
            Prefer day before month in ambiguous numeric date text. None uses
            cfg (or False when cfg is None). Validated on both text and
            non-text inputs.
        ignoretz : bool, default True
            For text, True discards recognized timezone offsets and names;
            False attaches them. Existing datetime inputs keep their own
            timezone regardless of ignoretz. Validated on both text and
            non-text inputs.
        isoformat : bool, default True
            For text, try ISO 8601 forms before the general grammar. Validated
            on both text and non-text inputs.
        strict : bool, default False
            For text, True rejects invalid or conflicting fields, inconsistent
            weekdays, and hours outside 1..12 with AM/PM; False clamps invalid
            fields without carrying. Validated on both text and non-text
            inputs.
        cfg : Configs | None, default None
            Optional vocabulary, timezone-name, and date-order rules for text.
            Validated on both text and non-text inputs.

        Returns
        -------
        Pydt
            Parsed instance of cls.

        Raises
        ------
        TypeError
            dtobj or a validated option has an unsupported type.
        ParseError
            Text cannot be interpreted, a required date part is missing, or a
            strict rule fails.
        ValueError
            An input is NaN or NaT, a NumPy unit is unsupported, or the
            regional local time does not exist.
        OverflowError
            The year falls outside 1..9999 or a numeric epoch value overflows.
        RuntimeError
            A concurrent edit prevents access to the parser configuration.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/2.0.0/guides/pydt.html#reader-pydt-month-and-fields
        """
        ...

    @classmethod
    def now(cls, /, tz: _dt.tzinfo | str | None=None) -> Self:
        """Return the current time in tz, or naive local time when tz is None.

        Parameters
        ----------
        tz : datetime.tzinfo | str | None, default None
            Timezone object or IANA name (resolved via ZoneInfo). None returns
            the host local wall clock without a timezone attached.

        Returns
        -------
        Pydt
            Current datetime as an instance of cls.

        Raises
        ------
        TypeError
            tz is neither None, tzinfo, nor str.
        ValueError
            tz is an unknown or invalid timezone name.
        """
        ...

    @classmethod
    def today(cls) -> Self:
        """Return the current local date and time as a naive Pydt.

        Returns
        -------
        Pydt
            Current local wall clock as an immutable instance of cls without a
            timezone.
        """
        ...

    @classmethod
    def utcnow(cls, /) -> Self:
        """Return the current time with the standard UTC timezone attached.

        Returns
        -------
        Pydt
            An immutable Pydt value of the same subclass.
        """
        ...

    @classmethod
    def combine(cls, date: DatetimeLike | None=None, time: DatetimeLike | _dt.time | None=None, tz: _dt.tzinfo | str | None=None) -> Self:  # pyright: ignore[reportIncompatibleMethodOverride] -- TY040; see tests/typing/pyright_exceptions.json.
        """Combine date and clock fields into a Pydt; omitted parts default to today and midnight.

        Parameters
        ----------
        date : DatetimeLike | None, default None
            Date source (date, datetime, date text, epoch seconds, or NumPy
            datetime64). Only calendar date fields are read. None uses today;
            NaT raises ValueError.
        time : DatetimeLike | datetime.time | None, default None
            Clock source (time, datetime, or any scalar accepted by parse).
            Only clock fields, timezone, and fold are read. None uses 00:00:00.
        tz : datetime.tzinfo | str | None, default None
            Optional timezone object or IANA name to attach without converting
            the clock fields. None keeps time's timezone (or naive if none).

        Returns
        -------
        Pydt
            Combined instance of cls.

        Raises
        ------
        TypeError
            date, time, or tz has an unsupported type.
        ParseError
            A date or clock string cannot be parsed.
        ValueError
            An input is NaN or NaT, a unit or timezone is invalid, or the
            combined local time does not exist.
        OverflowError
            The year falls outside 1..9999 or a numeric epoch value overflows.

        Examples
        --------
        >>> import datetime
        >>> from rstimes import Pydt
        >>> Pydt.combine(datetime.date(2024, 5, 7), datetime.datetime(2000, 1, 1, 9, 30)).isoformat()
        '2024-05-07T09:30:00'
        """
        ...

    @classmethod
    def fromordinal(cls, /, ordinal: SupportsIndex, tz: _dt.tzinfo | str | None=None) -> Self:
        """Build a midnight Pydt from a Gregorian ordinal (ordinal 1 is 0001-01-01).

        Parameters
        ----------
        ordinal : int
            Proleptic Gregorian ordinal (1..3652059). Booleans, floats, and
            text are rejected.
        tz : datetime.tzinfo | str | None, default None
            Optional timezone object or IANA name attached to 00:00:00 without
            converting clock fields. Nonexistent regional midnights raise
            ValueError.

        Returns
        -------
        Pydt
            Midnight instance of cls for the given ordinal.

        Raises
        ------
        TypeError
            ordinal is a bool, a float, or does not implement __index__, or tz
            has an unsupported type.
        ValueError
            ordinal is outside 1..3652059, tz is invalid, or midnight does not
            exist in tz.
        OverflowError
            ordinal exceeds the supported integer range.
        """
        ...

    @classmethod
    def fromseconds(cls, /, seconds: _BinaryNumber, tz: _dt.tzinfo | str | None=None) -> Self:
        """Build from naive epoch seconds since 1970-01-01, attaching tz without conversion.

        Unlike fromtimestamp (which converts a UTC POSIX instant into tz),
        fromseconds treats seconds as a naive calendar clock since
        1970-01-01T00:00:00 and attaches tz directly without shifting the clock.
        Floating inputs follow parse and round down to the earlier microsecond.

        Parameters
        ----------
        seconds : int | float
            Seconds since 1970-01-01T00:00:00. Accepts Python int, __index__
            objects (read once), and standard binary floats (Python float and
            supported binary floating-point scalars). Rejects bool, str,
            binary buffers (bytes, bytearray, memoryview), Decimal, Fraction,
            and objects with only __float__.
        tz : datetime.tzinfo | str | None, default None
            Optional timezone object or IANA name attached to the resulting
            wall clock without converting it. Nonexistent regional local times
            raise ValueError.

        Returns
        -------
        Pydt
            Instance of cls at the decoded date and clock.

        Raises
        ------
        TypeError
            seconds is bool, str, a binary buffer, Decimal, Fraction, or an
            unsupported numeric type; or tz has an unsupported type.
        ValueError
            seconds is NaN, tz is invalid, or the local time does not exist in
            tz.
        OverflowError
            seconds is infinite, the microsecond conversion overflows, or the
            year falls outside 1..9999.

        Examples
        --------
        >>> from rstimes import Pydt
        >>> Pydt.fromseconds(1, "Asia/Shanghai").isoformat()
        '1970-01-01T00:00:01+08:00'
        >>> Pydt.fromseconds(-0.000001).tomicroseconds()
        -1
        """
        ...

    @classmethod
    def frommicroseconds(cls, /, us: SupportsIndex, tz: _dt.tzinfo | str | None=None) -> Self:
        """Build from exact integer epoch microseconds since 1970-01-01, attaching tz without conversion.

        Accepts exact integers only (no floating-point rounding). Unlike
        fromtimestamp, attaches tz directly to the decoded wall clock without
        UTC conversion.

        Parameters
        ----------
        us : int
            Whole microseconds since 1970-01-01T00:00:00. Accepts Python int
            and __index__ objects (read once); booleans, floats (including
            1.0), Decimal, Fraction, strings, and binary buffers are rejected.
        tz : datetime.tzinfo | str | None, default None
            Optional timezone object or IANA name attached to the resulting
            wall clock without converting it. Nonexistent regional local times
            raise ValueError.

        Returns
        -------
        Pydt
            Instance of cls at the decoded date and clock.

        Raises
        ------
        TypeError
            us is a bool, a float, a binary buffer, or does not implement
            __index__; or tz has an unsupported type.
        ValueError
            tz is invalid, or the local time does not exist in tz.
        OverflowError
            us falls outside years 1..9999.

        Examples
        --------
        >>> from rstimes import Pydt
        >>> Pydt.frommicroseconds(1, "Asia/Shanghai").isoformat()
        '1970-01-01T00:00:00.000001+08:00'
        >>> Pydt.frommicroseconds(-1).isoformat()
        '1969-12-31T23:59:59.999999'
        """
        ...

    @classmethod
    def fromtimestamp(cls, /, ts: _BinaryNumber, tz: _dt.tzinfo | str | None=None) -> Self:  # pyright: ignore[reportIncompatibleMethodOverride] -- TY041; see tests/typing/pyright_exceptions.json.
        """Convert a POSIX timestamp (seconds since UTC epoch) to tz or naive local time.

        Unlike fromseconds and frommicroseconds (which attach tz without
        conversion), fromtimestamp interprets ts as a UTC instant and converts
        it into tz (or the process local timezone via the shared local
        timezone service when tz is None), without relying on OS CRT timestamp
        limits. For exact integer UTC milliseconds returning standard
        datetime, see rstimes.from_unix_ms.

        Parameters
        ----------
        ts : int | float
            POSIX seconds since 1970-01-01T00:00:00Z, rounded once to the
            nearest microsecond (ties to even). Accepts Python int, __index__
            objects (read once), and standard binary floats (Python float and
            supported binary floating-point scalars). Rejects booleans,
            strings, binary buffers (bytes, bytearray, memoryview), Decimal,
            Fraction, and objects with only __float__.
        tz : datetime.tzinfo | str | None, default None
            Target timezone object or IANA name. None converts through the
            process local timezone (resolved after ts is validated) and returns
            a naive wall clock.

        Returns
        -------
        Pydt
            Converted instance of cls.

        Raises
        ------
        TypeError
            ts is a bool, a binary buffer, Decimal, Fraction, or an
            unsupported numeric type; or tz has an unsupported type.
        ValueError
            ts is NaN, tz is invalid, or local timezone data is unavailable.
        OverflowError
            ts is infinite or the UTC or converted date falls outside years 1..9999.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/2.0.0/guides/pydt-timezones-interop.html#reader-pydt-three-epoch-inputs
        """
        ...

    @classmethod
    def utcfromtimestamp(cls, /, ts: _BinaryNumber) -> Self:
        """Convert a POSIX timestamp to an aware UTC Pydt without relying on OS CRT limits.

        Parameters
        ----------
        ts : int | float
            POSIX seconds since 1970-01-01T00:00:00Z, rounded once to the
            nearest microsecond (ties to even). Accepts Python int, __index__
            objects (read once), and standard binary floats (Python float and
            supported binary floating-point scalars). Rejects booleans,
            strings, binary buffers (bytes, bytearray, memoryview), Decimal,
            Fraction, and objects with only __float__.

        Returns
        -------
        Pydt
            Instance of cls with datetime.timezone.utc attached.

        Raises
        ------
        TypeError
            ts is a bool, a binary buffer, Decimal, Fraction, or an
            unsupported numeric type.
        ValueError
            ts is NaN.
        OverflowError
            ts is infinite or the UTC date falls outside years 1..9999.
        """
        ...

    @classmethod
    def fromisoformat(cls, /, dtstr: str) -> Self:
        """Parse an ISO 8601 date or datetime string into this Pydt class.

        Uses the shared native ISO parser restricted to years 1..9999,
        accepting basic and extended calendar, ordinal (YYYY-DDD / YYYYDDD),
        and week dates (including mixed basic/extended week forms). Local 24:00,
        including hour-only T24, advances to midnight of the following day.
        Offsets must be strictly less than one day in magnitude.
        Submicrosecond digits are truncated.

        Parameters
        ----------
        dtstr : str
            ISO 8601 date or datetime text (reads the string's stored text directly).

        Returns
        -------
        Pydt
            Parsed instance of cls.

        Raises
        ------
        TypeError
            dtstr is not a str.
        ParseError
            dtstr is not a valid ISO 8601 date or datetime string.
        OverflowError
            The parsed year falls outside 1..9999.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/2.0.0/guides/parsing.html#parse-compact-iso-clock
        """
        ...

    @classmethod
    def fromisocalendar(cls, /, year: SupportsIndex, week: SupportsIndex, weekday: SupportsIndex, tz: _dt.tzinfo | str | None=None) -> Self:  # pyright: ignore[reportIncompatibleMethodOverride] -- TY042; see tests/typing/pyright_exceptions.json.
        """Build a midnight Pydt from an ISO year, week, and weekday, clamping high values.

        Parameters
        ----------
        year : int
            ISO year in 1..9999. Booleans and floats are rejected.
        week : int
            One-based ISO week number. Values below 1 raise ValueError; values
            above the ISO year's last week clamp to week 52 or 53.
        weekday : int
            ISO weekday (1=Monday through 7=Sunday). Values below 1 raise
            ValueError; values above 7 clamp to Sunday (7).
        tz : datetime.tzinfo | str | None, default None
            Optional timezone object or IANA name attached to 00:00:00 without
            converting clock fields.

        Returns
        -------
        Pydt
            Midnight instance of cls for the resolved ISO date.

        Raises
        ------
        TypeError
            year, week, or weekday is a bool, a float, or does not implement
            __index__, or tz has an unsupported type.
        ValueError
            year is outside 1..9999, week or weekday is below 1, tz is invalid,
            or the local time does not exist in tz.
        OverflowError
            An integer argument exceeds the supported range, or a valid ISO
            date resolves outside Gregorian years 1..9999.
        """
        ...

    @classmethod
    def fromdayofyear(cls, /, year: SupportsIndex, doy: SupportsIndex, tz: _dt.tzinfo | str | None=None) -> Self:
        """Build a midnight Pydt from a year and 1-based day of year, clamping high days to Dec 31.

        Parameters
        ----------
        year : int
            Calendar year in 1..9999. Booleans and floats are rejected.
        doy : int
            One-based day of the year. Values below 1 raise ValueError; values
            above 365 (or 366 in a leap year) clamp to December 31.
        tz : datetime.tzinfo | str | None, default None
            Optional timezone object or IANA name attached to 00:00:00 without
            converting clock fields.

        Returns
        -------
        Pydt
            Midnight instance of cls for the resolved date.

        Raises
        ------
        TypeError
            year or doy is a bool, a float, or does not implement __index__, or
            tz has an unsupported type.
        ValueError
            year is outside 1..9999, doy is below 1, or midnight does not exist
            in tz.
        OverflowError
            An integer argument exceeds the supported range.
        """
        ...

    @classmethod
    def fromdate(cls, /, date: _dt.date, tz: _dt.tzinfo | str | None=None) -> Self:
        """Copy calendar date fields at midnight (00:00:00) with an optional timezone.

        Parameters
        ----------
        date : datetime.date
            Python date or datetime (including pandas Timestamp). Only year,
            month, and day are copied; clock, timezone, and fold are ignored.
            pandas NaT raises ValueError.
        tz : datetime.tzinfo | str | None, default None
            Optional timezone object or IANA name attached to 00:00:00 without
            converting clock fields.

        Returns
        -------
        Pydt
            Midnight instance of cls on date's calendar day.

        Raises
        ------
        TypeError
            date is not a datetime.date, or tz has an unsupported type.
        ValueError
            date is pandas NaT, tz is invalid, or midnight does not exist in tz.
        OverflowError
            A pandas Timestamp date falls outside years 1..9999.
        """
        ...

    @classmethod
    def fromdatetime(cls, /, dt: _dt.datetime, tz: _dt.tzinfo | str | None=None) -> Self:
        """Copy a datetime into this Pydt class, optionally replacing its timezone without conversion.

        Parameters
        ----------
        dt : datetime.datetime
            Python datetime (including Pydt and pandas Timestamp). Copies date,
            clock, timezone, and fold; pandas NaT raises ValueError.
        tz : datetime.tzinfo | str | None, default None
            Optional timezone object or IANA name to attach in place of dt's
            timezone without shifting clock fields. None keeps dt's timezone
            and fold.

        Returns
        -------
        Pydt
            Instance of cls (returns dt itself when type(dt) is cls and tz is
            None).

        Raises
        ------
        TypeError
            dt is not a datetime.datetime, or tz has an unsupported type.
        ValueError
            dt is pandas NaT, tz is invalid, or the local time does not exist
            in a regional timezone.
        OverflowError
            A pandas Timestamp falls outside years 1..9999.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/2.0.0/guides/pydt-timezones-interop.html#reader-pydt-datetime-source-zone
        """
        ...

    def replace(
        self,
        year: SupportsIndex | None=None,
        month: SupportsIndex | None=None,
        day: SupportsIndex | None=None,
        hour: SupportsIndex | None=None,
        minute: SupportsIndex | None=None,
        second: SupportsIndex | None=None,
        microsecond: SupportsIndex | None=None,
        tzinfo: _dt.tzinfo | str | None = _UNSET,
        *,
        fold: SupportsIndex | np.bool_ | None=None,
    ) -> Self:
        """Return a new Pydt with selected fields replaced, or self if nothing changes.

        Omitted or None numeric fields keep their current values. Omitting
        tzinfo keeps the current timezone; passing tzinfo=None removes it;
        passing an IANA name resolves it via ZoneInfo without converting the
        clock. Invalid dates and nonexistent regional local times raise
        ValueError.

        Parameters
        ----------
        year, month, day : int | None, optional
            Replacement calendar fields (1..9999, 1..12, 1..31), or None to
            keep the current value.
        hour, minute, second, microsecond : int | None, optional
            Replacement clock fields (0..23, 0..59, 0..59, 0..999999), or None
            to keep the current value.
        tzinfo : datetime.tzinfo | str | None, optional
            Timezone object, IANA name, or None (to make naive). Omit to keep
            the current timezone.
        fold : int | bool | None, optional
            0 (earlier) or 1 (later) for a repeated local time, or None to keep
            the current fold.

        Returns
        -------
        Pydt
            Updated instance of the same Pydt subclass, or self if unchanged.

        Raises
        ------
        TypeError
            A field or tzinfo has an unsupported type.
        ValueError
            The resulting date is invalid (no day clamping; use to_date or
            to_datetime to clamp), tzinfo is invalid, or the regional local
            time does not exist.
        OverflowError
            An integer field exceeds the supported range.

        Examples
        --------
        >>> import datetime
        >>> from rstimes import Pydt
        >>> value = Pydt(2024, 1, 2, 12)
        >>> value.replace(hour=None) is value
        True
        >>> value.replace(tzinfo="UTC").tzinfo is datetime.timezone.utc
        True
        """
        ...

    def __replace__(self, **changes: Unpack[_ReplaceFields]) -> Self:
        """Support copy.replace(value, **changes) using replace() rules, returning self if unchanged.

        Parameters
        ----------
        **changes : keyword arguments
            Any combination of year, month, day, hour, minute, second,
            microsecond, tzinfo, and fold. None on a numeric field keeps the
            current value; tzinfo=None removes the timezone.

        Returns
        -------
        Pydt
            Updated instance of the same Pydt subclass, or self if unchanged.

        Raises
        ------
        TypeError
            An unknown keyword or unsupported field type is supplied.
        ValueError
            The resulting date, timezone, or regional local time is invalid.
        OverflowError
            An integer field exceeds the supported range.
        """
        ...

    @classmethod
    def fromdatetime64(cls, /, dt64: np.datetime64, tz: _dt.tzinfo | str | None=None) -> Self:
        """Convert a NumPy datetime64 scalar to a Pydt at microsecond precision.

        Sub-microsecond units (such as ns) are floored toward negative infinity
        to whole microseconds.

        Parameters
        ----------
        dt64 : numpy.datetime64
            Scalar NumPy datetime64 (arrays are not supported). Multipliers
            (such as '5m') are honored; NaT raises ValueError.
        tz : datetime.tzinfo | str | None, default None
            Optional timezone object or IANA name attached to the decoded clock
            fields without converting them. Nonexistent regional local times
            raise ValueError.

        Returns
        -------
        Pydt
            Instance of cls representing dt64.

        Raises
        ------
        TypeError
            dt64 is not a numpy.datetime64 scalar, or tz has an unsupported
            type.
        ValueError
            dt64 is NaT, its unit is unsupported, tz is invalid, or
            the local time does not exist in tz.
        OverflowError
            The calendar conversion overflows or the year falls outside 1..9999.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/2.0.0/guides/pydt-timezones-interop.html#pydt-read-negative-numpy-tick
        """
        ...

    @classmethod
    def strptime(cls, dtstr: str, fmt: str, *, cfg: Configs | None=None) -> Self:
        """Parse text using an explicit strptime format string into this Pydt class.

        Parameters
        ----------
        dtstr : str
            Date/time text matching fmt.
        fmt : str
            strptime format string (for example, "%Y-%m-%d %H:%M:%S.%f").
            Fractional seconds longer than 6 digits are truncated once to
            microseconds.
        cfg : Configs | None, default None
            Optional Configs supplying month, weekday, AM/PM, and registered
            %Z timezone names. None uses the default vocabulary.

        Returns
        -------
        Pydt
            Parsed instance of cls.

        Raises
        ------
        TypeError
            dtstr or fmt is not a str, or cfg is neither None nor a Configs.
        ParseError
            Text does not match fmt or a registered timezone is unavailable.
        ValueError
            The format has invalid or conflicting directives, or the regional
            local time does not exist.
        OverflowError
            The parsed year falls outside 1..9999.
        RuntimeError
            The parser configuration is busy or LC_TIME changes during format compilation.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/2.0.0/guides/parsing.html#parse-explicit-format-fraction
        """
        ...

    def dst(self, /) -> _dt.timedelta | None:
        """Return the timezone's daylight-saving adjustment, or None.

        Returns
        -------
        datetime.timedelta | None
            The timezone's actual duration, including a supported pandas duration.

        Raises
        ------
        TypeError
            The timezone returns something other than None or a timedelta.
        ValueError
            The adjustment is not strictly between -24 and +24 hours.
        """
        ...

    def timetuple(self, /) -> _struct_time:
        """Return local calendar fields as a time.struct_time.

        Returns
        -------
        time.struct_time
            Local fields. tm_isdst is -1 for an unknown adjustment, 0 for zero,
            or 1 for a nonzero adjustment, including negative daylight saving.

        Raises
        ------
        TypeError
            The timezone returns an unsupported DST value.
        ValueError
            The daylight-saving adjustment is outside the supported range.
        """
        ...

    def timedict(self, /) -> dict[str, int]:
        """Return local calendar fields under the standard tm_* names.

        Returns
        -------
        dict[str, int]
            Local calendar fields. tm_isdst is -1 for None, 0 for zero, and 1
            for a legal nonzero DST duration, including negative or nanosecond values.
        """
        ...

    def utctimedict(self, /) -> dict[str, int]:
        """Return UTC calendar fields under the standard tm_* names.

        Returns
        -------
        dict[str, int]
            UTC calendar fields under the standard tm_* names.
        """
        ...

    def tomicroseconds(self, /, utc: bool | np.bool_=False) -> int:
        """Return exact integer microseconds since 1970-01-01T00:00:00.

        Parameters
        ----------
        utc : bool, default False
            True subtracts the UTC offset of an aware Pydt to measure UTC epoch
            microseconds. False measures local wall-clock fields directly.
            Naive values use their clock fields in both modes. Accepts Python
            bool and NumPy boolean scalars only.

        Returns
        -------
        int
            Signed integer microseconds since 1970-01-01T00:00:00.

        Raises
        ------
        TypeError
            utc is not a bool or NumPy boolean scalar (integers such as 1 are
            rejected).

        Examples
        --------
        >>> from rstimes import Pydt
        >>> value = Pydt(1970, 1, 1, 8, tzinfo="Asia/Shanghai")
        >>> value.tomicroseconds(), value.tomicroseconds(utc=True)
        (28800000000, 0)
        """
        ...

    def toseconds(self, /, utc: bool | np.bool_=False) -> float:
        """Return floating-point seconds since 1970-01-01T00:00:00, including microseconds.

        Rounded once from exact integer microseconds to the nearest IEEE-754
        float64 value, matching Pddt.toseconds and Pldt.toseconds.

        Parameters
        ----------
        utc : bool, default False
            True subtracts the UTC offset of an aware Pydt to measure UTC epoch
            seconds. False measures local wall-clock fields directly. Naive
            values use their clock fields in both modes. Accepts Python bool
            and NumPy boolean scalars only.

        Returns
        -------
        float
            Correctly rounded signed seconds since 1970-01-01T00:00:00.

        Raises
        ------
        TypeError
            utc is not a bool or NumPy boolean scalar (integers such as 1 are
            rejected).

        Examples
        --------
        >>> from rstimes import Pydt
        >>> value = Pydt(1970, 1, 1, 8, tzinfo="Asia/Shanghai")
        >>> value.toseconds(), value.toseconds(utc=True)
        (28800.0, 0.0)
        """
        ...

    def to_year(
        self, /,
        offset: SupportsIndex,
        month: SupportsIndex | str | None=None,
        day: SupportsIndex | None=None,
    ) -> Self:
        """Shift by offset calendar years, optionally selecting month and day.

        Parameters
        ----------
        offset : int
            Signed number of years to shift (0 stays in the current year).
            Booleans and floats are rejected.
        month : int | str | None, default None
            Month number (1..12) or default month name; None keeps the current
            month.
        day : int | None, default None
            Day of month (1..31), clamped to the destination month's last day;
            None keeps the current day.

        Returns
        -------
        Pydt
            Shifted value of the same Pydt subclass (may return self if
            unchanged). Keeps the clock when that local time exists in a
            regional timezone; across a DST gap, selects an existing local
            time.

        Raises
        ------
        TypeError
            An argument has an unsupported type (booleans rejected).
        ValueError
            month or day is out of range, or month is an unknown name.
        OverflowError
            offset or the resulting date falls outside years 1..9999.
        """
        ...

    def to_curr_year(self, /, month: SupportsIndex | str | None=None, day: SupportsIndex | None=None) -> Self:
        """Select a date in the current year, keeping the clock when valid in the timezone.

        Parameters
        ----------
        month : int | str | None, default None
            Month number (1..12) or default month name; None keeps the current
            month.
        day : int | None, default None
            Day of month (1..31), clamped to the destination month's last day;
            None keeps the current day.

        Returns
        -------
        Pydt
            Updated value of the same Pydt subclass (may return self if
            unchanged). Across a regional DST gap, selects an existing local
            time.

        Raises
        ------
        TypeError
            month or day has an unsupported type (booleans rejected).
        ValueError
            month or day is out of range, or month is an unknown name.
        OverflowError
            An integer argument exceeds the supported range.
        """
        ...

    def to_prev_year(self, /, month: SupportsIndex | str | None=None, day: SupportsIndex | None=None) -> Self:
        """Select a date in the previous year, keeping the clock when valid in the timezone.

        Parameters
        ----------
        month : int | str | None, default None
            Month number (1..12) or default month name; None keeps the current
            month.
        day : int | None, default None
            Day of month (1..31), clamped to the destination month's last day;
            None keeps the current day.

        Returns
        -------
        Pydt
            Updated value of the same Pydt subclass. Across a regional DST gap,
            selects an existing local time.

        Raises
        ------
        TypeError
            month or day has an unsupported type (booleans rejected).
        ValueError
            month or day is out of range, or month is an unknown name.
        OverflowError
            An integer argument exceeds the supported range, or the previous
            year falls before year 1.
        """
        ...

    def to_next_year(self, /, month: SupportsIndex | str | None=None, day: SupportsIndex | None=None) -> Self:
        """Select a date in the next year, keeping the clock when valid in the timezone.

        Parameters
        ----------
        month : int | str | None, default None
            Month number (1..12) or default month name; None keeps the current
            month.
        day : int | None, default None
            Day of month (1..31), clamped to the destination month's last day;
            None keeps the current day.

        Returns
        -------
        Pydt
            Updated value of the same Pydt subclass. Across a regional DST gap,
            selects an existing local time.

        Raises
        ------
        TypeError
            month or day has an unsupported type (booleans rejected).
        ValueError
            month or day is out of range, or month is an unknown name.
        OverflowError
            An integer argument exceeds the supported range, or the next year
            exceeds year 9999.
        """
        ...

    def to_quarter(
        self, /,
        offset: SupportsIndex,
        month: SupportsIndex | None=None,
        day: SupportsIndex | None=None,
    ) -> Self:
        """Shift by offset calendar quarters, optionally selecting quarter month (1..3) and day.

        Parameters
        ----------
        offset : int
            Signed number of calendar quarters to shift (0 stays in the current
            quarter). Booleans and floats are rejected.
        month : int | None, default None
            Month position within the destination quarter (1, 2, or 3); None
            keeps the current position within the quarter.
        day : int | None, default None
            Day of month (1..31), clamped to the destination month's last day;
            None keeps the current day.

        Returns
        -------
        Pydt
            Shifted value of the same Pydt subclass (may return self if
            unchanged). Keeps the clock when that local time exists in a
            regional timezone; across a DST gap, selects an existing local
            time.

        Raises
        ------
        TypeError
            offset is a bool, a float, or does not implement __index__; or a
            non-None month or day is a bool, a float, or does not implement
            __index__.
        ValueError
            month is outside 1..3 or day is outside 1..31.
        OverflowError
            offset or the resulting date falls outside years 1..9999.
        """
        ...

    def to_curr_quarter(self, /, month: SupportsIndex | None=None, day: SupportsIndex | None=None) -> Self:
        """Select a date in the current quarter, keeping the clock when valid in the timezone.

        Parameters
        ----------
        month : int | None, default None
            Month position within the quarter (1, 2, or 3); None keeps the
            current position.
        day : int | None, default None
            Day of month (1..31), clamped to the destination month's last day;
            None keeps the current day.

        Returns
        -------
        Pydt
            Updated value of the same Pydt subclass (may return self if
            unchanged). Across a regional DST gap, selects an existing local
            time.

        Raises
        ------
        TypeError
            A non-None month or day is a bool, a float, or does not implement
            __index__.
        ValueError
            month is outside 1..3 or day is outside 1..31.
        OverflowError
            An integer argument exceeds the supported range.
        """
        ...

    def to_prev_quarter(self, /, month: SupportsIndex | None=None, day: SupportsIndex | None=None) -> Self:
        """Select a date in the previous quarter, keeping the clock when valid in the timezone.

        Parameters
        ----------
        month : int | None, default None
            Month position within the quarter (1, 2, or 3); None keeps the
            current position.
        day : int | None, default None
            Day of month (1..31), clamped to the destination month's last day;
            None keeps the current day.

        Returns
        -------
        Pydt
            Updated value of the same Pydt subclass. Across a regional DST gap,
            selects an existing local time.

        Raises
        ------
        TypeError
            A non-None month or day is a bool, a float, or does not implement
            __index__.
        ValueError
            month is outside 1..3 or day is outside 1..31.
        OverflowError
            An integer argument exceeds the supported range, or the target
            falls before year 1.
        """
        ...

    def to_next_quarter(self, /, month: SupportsIndex | None=None, day: SupportsIndex | None=None) -> Self:
        """Select a date in the next quarter, keeping the clock when valid in the timezone.

        Parameters
        ----------
        month : int | None, default None
            Month position within the quarter (1, 2, or 3); None keeps the
            current position.
        day : int | None, default None
            Day of month (1..31), clamped to the destination month's last day;
            None keeps the current day.

        Returns
        -------
        Pydt
            Updated value of the same Pydt subclass. Across a regional DST gap,
            selects an existing local time.

        Raises
        ------
        TypeError
            A non-None month or day is a bool, a float, or does not implement
            __index__.
        ValueError
            month is outside 1..3 or day is outside 1..31.
        OverflowError
            An integer argument exceeds the supported range, or the target
            exceeds year 9999.
        """
        ...

    def to_weekday(self, /, offset: SupportsIndex, weekday: SupportsIndex | str | None=None) -> Self:
        """Shift by offset weeks (Monday..Sunday) and optionally pick a weekday.

        Parameters
        ----------
        offset : int
            Signed number of weeks to shift (0 stays in the current week).
            Booleans and floats are rejected.
        weekday : int | str | None, default None
            Weekday number (0=Monday through 6=Sunday) or default weekday name;
            None keeps the current weekday.

        Returns
        -------
        Pydt
            Shifted value of the same Pydt subclass (may return self if
            unchanged). Keeps the clock when that local time exists in a
            regional timezone; across a DST gap, selects an existing local
            time.

        Raises
        ------
        TypeError
            offset is a bool, a float, or does not implement __index__, or
            weekday has an unsupported type (booleans rejected).
        ValueError
            weekday is outside 0..6 or is an unknown name.
        OverflowError
            offset or the resulting date falls outside years 1..9999.
        """
        ...

    def to_curr_weekday(self, /, weekday: SupportsIndex | str | None=None) -> Self:
        """Select a weekday in the current Monday..Sunday week, keeping the clock when valid.

        Parameters
        ----------
        weekday : int | str | None, default None
            Weekday number (0=Monday through 6=Sunday) or default weekday name;
            None keeps the current weekday.

        Returns
        -------
        Pydt
            Updated value of the same Pydt subclass (may return self if
            unchanged). Across a regional DST gap, selects an existing local
            time.

        Raises
        ------
        TypeError
            weekday has an unsupported type (booleans rejected).
        ValueError
            weekday is outside 0..6 or is an unknown name.
        OverflowError
            An integer argument exceeds the supported range, or the target date
            falls outside years 1..9999.
        """
        ...

    def to_prev_weekday(self, /, weekday: SupportsIndex | str | None=None) -> Self:
        """Select a weekday in the previous Monday..Sunday week, keeping the clock when valid.

        Parameters
        ----------
        weekday : int | str | None, default None
            Weekday number (0=Monday through 6=Sunday) or default weekday name;
            None keeps the current weekday.

        Returns
        -------
        Pydt
            Updated value of the same Pydt subclass. Across a regional DST gap,
            selects an existing local time.

        Raises
        ------
        TypeError
            weekday has an unsupported type (booleans rejected).
        ValueError
            weekday is outside 0..6 or is an unknown name.
        OverflowError
            An integer argument exceeds the supported range, or the target
            falls before year 1.
        """
        ...

    def to_next_weekday(self, /, weekday: SupportsIndex | str | None=None) -> Self:
        """Select a weekday in the next Monday..Sunday week, keeping the clock when valid.

        Parameters
        ----------
        weekday : int | str | None, default None
            Weekday number (0=Monday through 6=Sunday) or default weekday name;
            None keeps the current weekday.

        Returns
        -------
        Pydt
            Updated value of the same Pydt subclass. Across a regional DST gap,
            selects an existing local time.

        Raises
        ------
        TypeError
            weekday has an unsupported type (booleans rejected).
        ValueError
            weekday is outside 0..6 or is an unknown name.
        OverflowError
            An integer argument exceeds the supported range, or the target
            exceeds year 9999.
        """
        ...

    def to_curr_month(self, /, day: SupportsIndex | None=None) -> Self:
        """Select a day in the current month, clamping to the month's last day.

        Parameters
        ----------
        day : int | None, default None
            Day of month (1..31), clamped to the month's last day; None keeps
            the current day.

        Returns
        -------
        Pydt
            Updated value of the same Pydt subclass (may return self if
            unchanged). Keeps the clock when that local time exists in a
            regional timezone; across a DST gap, selects an existing local
            time.

        Raises
        ------
        TypeError
            A non-None day is a bool, a float, or does not implement __index__.
        ValueError
            day is outside 1..31.
        OverflowError
            day exceeds the supported integer range.
        """
        ...

    def to_prev_month(self, /, day: SupportsIndex | None=None) -> Self:
        """Select a day in the previous month, clamping to that month's last day.

        Parameters
        ----------
        day : int | None, default None
            Day of month (1..31), clamped to the previous month's last day;
            None keeps the current day.

        Returns
        -------
        Pydt
            Updated value of the same Pydt subclass. Keeps the clock when that
            local time exists in a regional timezone; across a DST gap, selects
            an existing local time.

        Raises
        ------
        TypeError
            A non-None day is a bool, a float, or does not implement __index__.
        ValueError
            day is outside 1..31.
        OverflowError
            day exceeds the supported integer range, or the previous month
            falls before year 1.
        """
        ...

    def to_next_month(self, /, day: SupportsIndex | None=None) -> Self:
        """Select a day in the next month, clamping to that month's last day.

        Parameters
        ----------
        day : int | None, default None
            Day of month (1..31), clamped to the next month's last day; None
            keeps the current day.

        Returns
        -------
        Pydt
            Updated value of the same Pydt subclass. Keeps the clock when that
            local time exists in a regional timezone; across a DST gap, selects
            an existing local time.

        Raises
        ------
        TypeError
            A non-None day is a bool, a float, or does not implement __index__.
        ValueError
            day is outside 1..31.
        OverflowError
            day exceeds the supported integer range, or the next month exceeds
            year 9999.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/2.0.0/guides/pydt.html#reader-pydt-month-and-fields
        """
        ...

    def to_monday(self, /) -> Self:
        """Return Monday of this week, keeping the clock when valid in the timezone.

        Returns
        -------
        Pydt
            Monday of this week as the same Pydt subclass (may return self if
            unchanged). Across a regional DST gap, selects an existing local
            time.
        """
        ...

    def to_tuesday(self, /) -> Self:
        """Return Tuesday of this week, keeping the clock when valid in the timezone.

        Returns
        -------
        Pydt
            Tuesday of this week as the same Pydt subclass (may return self if
            unchanged). Across a regional DST gap, selects an existing local
            time.
        """
        ...

    def to_wednesday(self, /) -> Self:
        """Return Wednesday of this week, keeping the clock when valid in the timezone.

        Returns
        -------
        Pydt
            Wednesday of this week as the same Pydt subclass (may return self
            if unchanged). Across a regional DST gap, selects an existing local
            time.
        """
        ...

    def to_thursday(self, /) -> Self:
        """Return Thursday of this week, keeping the clock when valid in the timezone.

        Returns
        -------
        Pydt
            Thursday of this week as the same Pydt subclass (may return self if
            unchanged). Across a regional DST gap, selects an existing local
            time.
        """
        ...

    def to_friday(self, /) -> Self:
        """Return Friday of this week, keeping the clock when valid in the timezone.

        Returns
        -------
        Pydt
            Friday of this week as the same Pydt subclass (may return self if
            unchanged). Across a regional DST gap, selects an existing local
            time.
        """
        ...

    def to_saturday(self, /) -> Self:
        """Return Saturday of this week, keeping the clock when valid in the timezone.

        Returns
        -------
        Pydt
            Saturday of this week as the same Pydt subclass (may return self if
            unchanged). Across a regional DST gap, selects an existing local
            time.

        Raises
        ------
        OverflowError
            Saturday of this week exceeds year 9999.
        """
        ...

    def to_sunday(self, /) -> Self:
        """Return Sunday of this week, keeping the clock when valid in the timezone.

        Returns
        -------
        Pydt
            Sunday of this week as the same Pydt subclass (may return self if
            unchanged). Across a regional DST gap, selects an existing local
            time.

        Raises
        ------
        OverflowError
            Sunday of this week exceeds year 9999.
        """
        ...

    def to_day(self, /, offset: SupportsIndex) -> Self:
        """Shift by offset whole calendar days, keeping the clock when valid in the timezone.

        Parameters
        ----------
        offset : int
            Signed number of calendar days to shift (0 returns self). Booleans
            and floats are rejected.

        Returns
        -------
        Pydt
            Shifted value of the same Pydt subclass (may return self if
            unchanged). Across a regional DST gap, selects an existing local
            time.

        Raises
        ------
        TypeError
            offset is a bool, a float, or does not implement __index__.
        OverflowError
            offset or the resulting date falls outside years 1..9999.
        """
        ...

    def to_yesterday(self, /) -> Self:
        """Return the preceding calendar day, keeping the clock when valid in the timezone.

        Returns
        -------
        Pydt
            Preceding calendar day as the same Pydt subclass. Across a regional
            DST gap, selects an existing local time.

        Raises
        ------
        OverflowError
            The preceding calendar day falls before year 1.
        """
        ...

    def to_tomorrow(self, /) -> Self:
        """Return the next calendar day, keeping the clock when valid in the timezone.

        Returns
        -------
        Pydt
            Next calendar day as the same Pydt subclass. Across a regional DST
            gap, selects an existing local time.

        Raises
        ------
        OverflowError
            The next calendar day exceeds year 9999.
        """
        ...

    def normalize(self, /) -> Self:
        """Return the first existing local time on this date, retaining the timezone.

        A missing midnight selects the first existing time within this date; it
        never uses the preceding date as a substitute. A wholly missing date has
        no valid beginning.

        Returns
        -------
        Pydt
            First existing local time on this date as the same Pydt subclass
            (may return self if already at that instant).
        """
        ...

    def to_datetime(
        self, /,
        year: SupportsIndex | None=None,
        month: SupportsIndex | None=None,
        day: SupportsIndex | None=None,
        hour: SupportsIndex | None=None,
        minute: SupportsIndex | None=None,
        second: SupportsIndex | None=None,
        microsecond: SupportsIndex | None=None,
    ) -> Self:
        """Set selected date and clock fields, clamping day to the target month's length.

        Omitted or None fields keep their current values. Unlike replace(), a
        day in 1..31 is clamped to the destination month's last day instead of
        raising ValueError.

        Parameters
        ----------
        year : int | None, default None
            Calendar year (1..9999), or None to keep the current year.
        month : int | None, default None
            Month number (1..12), or None to keep the current month. Floats,
            booleans, and month names raise TypeError.
        day : int | None, default None
            Day of month (1..31), clamped to the destination month's last day,
            or None to keep the current day.
        hour, minute, second, microsecond : int | None, default None
            Clock fields (0..23, 0..59, 0..59, 0..999999), or None to keep the
            current value.

        Returns
        -------
        Pydt
            Updated value of the same Pydt subclass (may return self if
            unchanged).

        Raises
        ------
        TypeError
            A non-None field is a bool, a float, a str, or does not implement
            __index__.
        ValueError
            A field is outside its valid range.
        OverflowError
            An integer argument exceeds the supported range.

        Examples
        --------
        >>> from rstimes import Pydt
        >>> value = Pydt(2024, 1, 31, 12)
        >>> result = value.to_datetime(month=2, hour=0)
        >>> (result.month, result.day, result.hour)
        (2, 29, 0)
        """
        ...

    def to_date(
        self, /,
        year: SupportsIndex | None=None,
        month: SupportsIndex | None=None,
        day: SupportsIndex | None=None,
    ) -> Self:
        """Set selected date fields while keeping the clock, clamping day to month end.

        Parameters
        ----------
        year : int | None, default None
            Calendar year (1..9999), or None to keep the current year.
        month : int | None, default None
            Month number (1..12), or None to keep the current month. Floats,
            booleans, and month names raise TypeError.
        day : int | None, default None
            Day of month (1..31), clamped to the destination month's last day,
            or None to keep the current day.

        Returns
        -------
        Pydt
            Updated value of the same Pydt subclass (may return self if
            unchanged).

        Raises
        ------
        TypeError
            A non-None field is a bool, a float, a str, or does not implement
            __index__.
        ValueError
            A field is outside its valid range.
        OverflowError
            An integer argument exceeds the supported range.

        Examples
        --------
        >>> from rstimes import Pydt
        >>> value = Pydt(2024, 1, 31, 12)
        >>> result = value.to_date(month=2)
        >>> (result.month, result.day)
        (2, 29)
        """
        ...

    def to_time(
        self, /,
        hour: SupportsIndex | None=None,
        minute: SupportsIndex | None=None,
        second: SupportsIndex | None=None,
        microsecond: SupportsIndex | None=None,
    ) -> Self:
        """Set selected clock fields while keeping the calendar date; None keeps a field and 0 sets it to zero.

        Parameters
        ----------
        hour : int | None, default None
            Hour (0..23), or None to keep the current hour.
        minute : int | None, default None
            Minute (0..59), or None to keep the current minute.
        second : int | None, default None
            Second (0..59), or None to keep the current second.
        microsecond : int | None, default None
            Microsecond (0..999999), or None to keep the current microsecond.

        Returns
        -------
        Pydt
            Updated value of the same Pydt subclass (may return self if
            unchanged).

        Raises
        ------
        TypeError
            A non-None field is a bool, a float, or does not implement
            __index__.
        ValueError
            A field is outside its valid range.
        OverflowError
            An integer argument exceeds the supported range.

        Examples
        --------
        >>> from rstimes import Pydt
        >>> value = Pydt(2024, 1, 2, 12)
        >>> (value.to_time(hour=None).hour, value.to_time(hour=0).hour)
        (12, 0)
        """
        ...

    def to_first_of(self, /, unit: str) -> Self:
        """Move to the first calendar day of the given period or named month, keeping the clock when valid.

        Parameters
        ----------
        unit : str
            Calendar period (Y, Q, M, W) or a default month name (such as
            'March'). Unknown or empty names raise ValueError.

        Returns
        -------
        Pydt
            Updated value on the period's first calendar day (may return self
            if unchanged). Across a regional DST gap, selects an existing local
            time.

        Raises
        ------
        TypeError
            unit is not a str.
        ValueError
            unit is empty or unrecognized.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/2.0.0/guides/pydt.html#reader-pydt-month-boundaries
        """
        ...

    def is_first_of(self, /, unit: str) -> bool:
        """Return True if this date is the first calendar day of unit, ignoring the clock.

        Parameters
        ----------
        unit : str
            Calendar period (Y, Q, M, W) or a default month name. Unknown or
            empty names raise ValueError.

        Returns
        -------
        bool
            True if the calendar date falls on the first day of unit; False
            otherwise.

        Raises
        ------
        TypeError
            unit is not a str.
        ValueError
            unit is empty or unrecognized.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/2.0.0/guides/pydt.html#reader-pydt-month-boundaries
        """
        ...

    def to_last_of(self, /, unit: str) -> Self:
        """Move to the last calendar day of the given period or named month, keeping the clock when valid.

        Parameters
        ----------
        unit : str
            Calendar period (Y, Q, M, W) or a default month name (such as
            'February'). Unknown or empty names raise ValueError.

        Returns
        -------
        Pydt
            Updated value on the period's last calendar day (may return self if
            unchanged). Across a regional DST gap, selects an existing local
            time.

        Raises
        ------
        TypeError
            unit is not a str.
        ValueError
            unit is empty or unrecognized.
        OverflowError
            The period's last day (for example, week end near 9999-12-31)
            exceeds year 9999.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/2.0.0/guides/pydt.html#reader-pydt-month-boundaries
        """
        ...

    def is_last_of(self, /, unit: str) -> bool:
        """Return True if this date is the last calendar day of unit, ignoring the clock.

        Parameters
        ----------
        unit : str
            Calendar period (Y, Q, M, W) or a default month name. Unknown or
            empty names raise ValueError.

        Returns
        -------
        bool
            True if the calendar date falls on the last day of unit; False
            otherwise.

        Raises
        ------
        TypeError
            unit is not a str.
        ValueError
            unit is empty or unrecognized.
        """
        ...

    def to_start_of(self, /, unit: str) -> Self:
        """Move to the first valid local instant of the selected period.

        Unlike to_first_of, to_start_of also resets finer clock fields to the
        start of the period (choosing the first existing local time across a
        spring-forward gap). For 'us' (or its 'ns' alias), returns self
        unchanged.

        Parameters
        ----------
        unit : str
            Period or clock unit: Y, Q, M, W, D, h, m, min, s, ms, or us (plus
            ns as an alias for us), or a default month or weekday name.

        Returns
        -------
        Pydt
            First existing instant within unit (may return self if unchanged).

        Raises
        ------
        TypeError
            unit is not a str.
        ValueError
            unit is empty or unrecognized, or the entire period is skipped in a
            regional timezone.
        OverflowError
            The requested start boundary falls outside years 1..9999. An
            out-of-range opposite end (such as the Sunday of 9999-12-27's week)
            does not cause to_start_of to fail.

        Examples
        --------
        >>> from rstimes import Pydt
        >>> value = Pydt(2024, 3, 18, 14, 30)
        >>> print(value.to_first_of("M").isoformat())
        2024-03-01T14:30:00
        >>> print(value.to_start_of("M").isoformat())
        2024-03-01T00:00:00
        """
        ...

    def is_start_of(self, /, unit: str) -> bool:
        """Return True if this datetime is the first existing local instant of unit.

        Always returns True for the native microsecond unit 'us' (and its 'ns'
        alias). Only the requested start boundary needs to lie in years
        1..9999.

        Parameters
        ----------
        unit : str
            Period or clock unit: Y, Q, M, W, D, h, m, min, s, ms, or us (plus
            ns as an alias for us), or a default month or weekday name.

        Returns
        -------
        bool
            True if self equals the first existing local instant of unit; False
            otherwise.

        Raises
        ------
        TypeError
            unit is not a str.
        ValueError
            unit is empty or unrecognized.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/2.0.0/guides/pydt.html#reader-pydt-month-boundaries
        """
        ...

    def to_end_of(self, /, unit: str) -> Self:
        """Move to the last valid local instant of the selected period.

        Sets finer clock fields to the period's last microsecond (staying
        within the period across DST transitions). For 'us' (or its 'ns'
        alias), returns self unchanged.

        Parameters
        ----------
        unit : str
            Period or clock unit: Y, Q, M, W, D, h, m, min, s, ms, or us (plus
            ns as an alias for us), or a default month or weekday name.

        Returns
        -------
        Pydt
            Last existing instant within unit (may return self if unchanged).

        Raises
        ------
        TypeError
            unit is not a str.
        ValueError
            unit is empty or unrecognized, or the entire period is skipped in a
            regional timezone.
        OverflowError
            The period's end boundary (for example, week end near 9999-12-31)
            exceeds year 9999.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/2.0.0/guides/pydt.html#reader-pydt-month-boundaries
        """
        ...

    def is_end_of(self, /, unit: str) -> bool:
        """Return True if this datetime is the last existing local instant of unit.

        Always returns True for the native microsecond unit 'us' (and its 'ns'
        alias).

        Parameters
        ----------
        unit : str
            Period or clock unit: Y, Q, M, W, D, h, m, min, s, ms, or us (plus
            ns as an alias for us), or a default month or weekday name.

        Returns
        -------
        bool
            True if self equals the last existing local instant of unit; False
            otherwise.

        Raises
        ------
        TypeError
            unit is not a str.
        ValueError
            unit is empty or unrecognized.
        """
        ...

    def round(self, /, freq: Literal['D', 'h', 'm', 'min', 's', 'ms', 'us', 'ns']) -> Self:
        """Round local clock fields to the nearest freq boundary (ties to even).

        Regional timezones select an existing aligned boundary when a boundary
        falls in a DST gap.

        Parameters
        ----------
        freq : str
            Single rounding unit: D, h, m, min, s, ms, us, or ns (ns acts as
            an alias for us). Multi-step frequencies such as '15min' are not
            supported on Pydt.

        Returns
        -------
        Pydt
            Rounded instance of the same Pydt subclass (may return self if
            unchanged).

        Raises
        ------
        TypeError
            freq is not a str.
        ValueError
            freq is not one of the supported single units.
        OverflowError
            Rounding exceeds years 1..9999.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/2.0.0/guides/pydt.html#reader-pydt-second-grid
        """
        ...

    def ceil(self, /, freq: Literal['D', 'h', 'm', 'min', 's', 'ms', 'us', 'ns']) -> Self:
        """Round local clock fields up to the nearest existing freq boundary at or after self.

        Parameters
        ----------
        freq : str
            Single rounding unit: D, h, m, min, s, ms, us, or ns (ns acts as
            an alias for us). Multi-step frequencies such as '15min' are not
            supported on Pydt.

        Returns
        -------
        Pydt
            Ceiling-rounded instance of the same Pydt subclass (may return self
            if unchanged).

        Raises
        ------
        TypeError
            freq is not a str.
        ValueError
            freq is not one of the supported single units.
        OverflowError
            Rounding up exceeds year 9999.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/2.0.0/guides/pydt.html#reader-pydt-second-grid
        """
        ...

    def floor(self, /, freq: Literal['D', 'h', 'm', 'min', 's', 'ms', 'us', 'ns']) -> Self:
        """Round local clock fields down to the nearest existing freq boundary at or before self.

        Parameters
        ----------
        freq : str
            Single rounding unit: D, h, m, min, s, ms, us, or ns (ns acts as
            an alias for us). Multi-step frequencies such as '15min' are not
            supported on Pydt.

        Returns
        -------
        Pydt
            Floor-rounded instance of the same Pydt subclass (may return self
            if unchanged).

        Raises
        ------
        TypeError
            freq is not a str.
        ValueError
            freq is not one of the supported single units.
        OverflowError
            Rounding down falls before year 1.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/2.0.0/guides/pydt.html#reader-pydt-second-grid
        """
        ...

    def snap(self, /, unit: str='s') -> Self:
        """Snap to the nearest existing period start; ties choose the later boundary.

        For aware values, distances are measured between UTC instants. Calendar
        periods (D, W, M, Q, Y) use the first occurrence (fold=0) of a repeated
        boundary (such as midnight in America/Havana); clock periods (h, m/min,
        s, ms, us) compare both occurrences as distinct instants.

        Parameters
        ----------
        unit : str, default 's'
            Single unit (Y, Q, M, W, D, h, m, min, s, ms, us, or ns alias) or
            a default month or weekday name. Weeks start on Monday; month names
            repeat annually. Multi-step frequencies are not supported.

        Returns
        -------
        Pydt
            Nearest period start of the same Pydt subclass (may return self if
            unchanged).

        Raises
        ------
        TypeError
            unit is not a str.
        ValueError
            unit is empty or unrecognized.
        OverflowError
            The nearest boundary falls outside years 1..9999.

        Examples
        --------
        >>> from rstimes import Pydt
        >>> Pydt(2024, 1, 2, 12, 30).snap("h").hour
        13
        >>> Pydt(2024, 1, 2).snap("January").month
        1
        """
        ...

    def fsp(self, /, precision: SupportsIndex) -> Self:
        """Truncate stored microseconds to precision decimal places without rounding.

        Parameters
        ----------
        precision : int
            Non-negative number of fractional-second digits to keep. Values of
            6 or higher leave this microsecond-precision Pydt unchanged.
            Booleans and floats are rejected.

        Returns
        -------
        Pydt
            Truncated instance of the same Pydt subclass (may return self if
            unchanged).

        Raises
        ------
        TypeError
            precision is a bool, a float, or does not implement __index__.
        ValueError
            precision is negative.
        OverflowError
            precision exceeds the supported integer range.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/2.0.0/guides/pydt.html#reader-pydt-second-grid
        """
        ...

    @property
    def tz_available(self) -> set[str]:
        """Set of timezone keys available to the system's ZoneInfo database.

        Returns
        -------
        set[str]
            Set of timezone keys available to the system's ZoneInfo database.
        """
        ...

    @property
    def tz(self, /) -> _dt.tzinfo | None:
        """Timezone attached to this value; an alias of tzinfo.

        Returns
        -------
        datetime.tzinfo | None
            The attached tzinfo object, or None for a naive datetime.
        """
        ...

    def is_local(self) -> bool:
        """Return True if this Pydt uses the process-local timezone.

        Returns
        -------
        bool
            True if the attached timezone matches the cached local timezone;
            False otherwise (including for naive values).

        Raises
        ------
        ValueError
            The local timezone cannot be resolved.
        """
        ...

    def is_utc(self, /) -> bool:
        """Return True if this datetime uses datetime.timezone.utc.

        Returns
        -------
        bool
            True if self.tzinfo is datetime.timezone.utc; False otherwise.
        """
        ...

    def is_dst(self, /) -> bool:
        """Return whether the daylight-saving adjustment is nonzero.

        Returns
        -------
        bool
            False for None or a zero duration. Any legal nonzero adjustment,
            including negative daylight saving or a nanosecond, returns True.

        Raises
        ------
        TypeError
            The timezone returns something other than None or a timedelta.
        ValueError
            The adjustment is not strictly between -24 and +24 hours.

        Examples
        --------
        >>> from rstimes import Pydt
        >>> Pydt(2024, 7, 1, tzinfo="America/New_York").is_dst()
        True
        """
        ...

    def utcoffset_seconds(self, /) -> int | None:
        """Return the UTC offset in whole seconds, or None for a naive value.

        Returns
        -------
        int | None
            Whole seconds east of UTC, or None when the datetime has no UTC offset.
        """
        ...

    def astimezone(self, /, tz: _dt.tzinfo | str | None=None) -> Self:
        """Convert this instant to tz, or to the system local timezone when tz is None.

        Naive values are first interpreted in the system local timezone before
        converting to tz, matching datetime.astimezone.

        Parameters
        ----------
        tz : datetime.tzinfo | str | None, default None
            Target timezone object or IANA name. None converts to the system
            local timezone.

        Returns
        -------
        Pydt
            Instance of the same Pydt subclass representing the same instant in
            tz (may return self if unchanged).

        Raises
        ------
        TypeError
            tz is neither None, tzinfo, nor str.
        ValueError
            tz is invalid, or a naive value is nonexistent in the system local
            timezone.
        OverflowError
            Converting the instant crosses year 1 or year 9999.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/2.0.0/guides/pydt-timezones-interop.html#reader-pydt-timezone-choices
        """
        ...

    def tz_localize(self, /, tz: _dt.tzinfo | str | None) -> Self:
        """Attach a timezone to a naive Pydt without shifting clock fields, or remove it with tz=None.

        Fails with ValueError if called with a non-None tz on an already aware
        Pydt (use tz_convert instead), or if the wall clock does not exist in a
        regional timezone.

        Parameters
        ----------
        tz : datetime.tzinfo | str | None
            Timezone object or IANA name to attach to naive clock fields, or
            None to strip any timezone without shifting the clock.

        Returns
        -------
        Pydt
            Localized (or naive) instance of the same Pydt subclass (may return
            self if unchanged).

        Raises
        ------
        TypeError
            tz is neither None, tzinfo, nor str.
        ValueError
            self is already aware (when tz is not None), tz is invalid, or the
            local wall time does not exist in tz.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/2.0.0/guides/pydt-timezones-interop.html#reader-pydt-timezone-choices
        """
        ...

    def tz_convert(self, /, tz: _dt.tzinfo | str | None) -> Self:
        """Convert an aware Pydt to tz, preserving the UTC instant.

        Fails with ValueError on naive values (call tz_localize first). Passing
        tz=None converts to UTC and then drops tzinfo.

        Parameters
        ----------
        tz : datetime.tzinfo | str | None
            Target timezone object or IANA name, or None to convert to UTC and
            return a naive Pydt.

        Returns
        -------
        Pydt
            Converted instance of the same Pydt subclass (may return self if
            unchanged).

        Raises
        ------
        TypeError
            tz is neither None, tzinfo, nor str.
        ValueError
            self is naive, or tz is an invalid timezone name.
        OverflowError
            Converting the instant crosses year 1 or year 9999.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/2.0.0/guides/pydt-timezones-interop.html#reader-pydt-timezone-choices
        """
        ...

    def tz_switch(
        self, /,
        targ_tz: _dt.tzinfo | str | None,
        base_tz: _dt.tzinfo | str | None=None,
        naive: bool | np.bool_=False,
    ) -> Self:
        """Convert to targ_tz, localizing a naive Pydt with base_tz first if needed.

        Parameters
        ----------
        targ_tz : datetime.tzinfo | str | None
            Target timezone object or IANA name. None immediately strips any
            timezone without checking base_tz or shifting clock fields, always
            returning a naive Pydt regardless of naive.
        base_tz : datetime.tzinfo | str | None, default None
            Source timezone used to localize a naive Pydt before converting to
            targ_tz. Required when self is naive and targ_tz is not None;
            ignored when self is already aware or targ_tz is None.
        naive : bool, default False
            When targ_tz is not None, True strips targ_tz after conversion,
            returning a naive Pydt in targ_tz's wall clock, and False returns
            an aware Pydt. When targ_tz is None, the result is always naive.

        Returns
        -------
        Pydt
            Converted instance of the same Pydt subclass (may return self if
            unchanged).

        Raises
        ------
        TypeError
            targ_tz, base_tz, or naive has an unsupported type.
        ValueError
            self is naive without base_tz, a timezone name is invalid, or the
            naive wall clock does not exist in base_tz.
        OverflowError
            Converting the instant crosses year 1 or year 9999.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/2.0.0/guides/pydt-timezones-interop.html#reader-pydt-timezone-choices
        """
        ...

    def add(
        self, /,
        years: SupportsIndex=0,
        quarters: SupportsIndex=0,
        months: SupportsIndex=0,
        weeks: SupportsIndex=0,
        days: SupportsIndex=0,
        hours: SupportsIndex=0,
        minutes: SupportsIndex=0,
        seconds: SupportsIndex=0,
        milliseconds: SupportsIndex=0,
        microseconds: SupportsIndex=0,
    ) -> Self:
        """Add integer calendar and clock amounts on local wall time.

        Parameters
        ----------
        years, quarters, months : int, default 0
            Signed calendar units to add (day clamps to shorter target months).
        weeks, days, hours, minutes, seconds, milliseconds, microseconds : int, default 0
            Signed fixed-duration clock units to add.

        Returns
        -------
        Pydt
            Shifted value of the same Pydt subclass (may return self if all
            arguments are 0). Across a regional DST gap, selects an existing
            local time.

        Raises
        ------
        TypeError
            An argument is a bool, a float, None, or does not implement
            __index__ (use Delta for fractional durations).
        OverflowError
            An argument or the shifted date falls outside years 1..9999.
        """
        ...

    def sub(
        self, /,
        years: SupportsIndex=0,
        quarters: SupportsIndex=0,
        months: SupportsIndex=0,
        weeks: SupportsIndex=0,
        days: SupportsIndex=0,
        hours: SupportsIndex=0,
        minutes: SupportsIndex=0,
        seconds: SupportsIndex=0,
        milliseconds: SupportsIndex=0,
        microseconds: SupportsIndex=0,
    ) -> Self:
        """Subtract integer calendar and clock amounts on local wall time.

        Parameters
        ----------
        years, quarters, months : int, default 0
            Signed calendar units to subtract (day clamps to shorter target
            months).
        weeks, days, hours, minutes, seconds, milliseconds, microseconds : int, default 0
            Signed fixed-duration clock units to subtract.

        Returns
        -------
        Pydt
            Shifted value of the same Pydt subclass (may return self if all
            arguments are 0). Across a regional DST gap, selects an existing
            local time.

        Raises
        ------
        TypeError
            An argument is a bool, a float, None, or does not implement
            __index__ (use Delta for fractional durations).
        OverflowError
            An argument or the shifted date falls outside years 1..9999.
        """
        ...

    def diff(
        self, /,
        dtobj: DatetimeLike,
        unit: Literal['Y', 'Q', 'M', 'W', 'D', 'h', 'm', 'min', 's', 'ms', 'us'],
        absolute: bool | np.bool_=False,
        inclusive: Literal['one', 'both', 'neither']='one',
    ) -> int:
        """Count crossed unit boundaries from dtobj to self.

        Counts unit-bucket transitions rather than elapsed duration (for
        example, 2024-01-01 23:59 to 2024-01-02 00:01 crosses 1 day boundary).
        Aware datetimes are converted to UTC before bucketing, so two local
        times on adjacent local dates can fall in the same UTC day (diff 0).
        Computes the signed bucket difference (self_bucket - dtobj_bucket),
        applies abs() when absolute=True, and finally applies the inclusive
        endpoint adjustment.

        Parameters
        ----------
        dtobj : DatetimeLike
            Reference date/time input (text, date, datetime, epoch seconds, or
            NumPy datetime64 scalar). Booleans, NaN, NaT, and collections are
            rejected.
        unit : str
            Calendar or clock boundary unit: Y, Q, M, W, D, h, m, min, s, ms,
            or us.
        absolute : bool, default False
            True takes abs() of the bucket difference before applying
            inclusive; False preserves the bucket difference's sign. Because
            inclusive='neither' runs last, same-bucket inputs return -1 for
            both absolute=False and absolute=True.
        inclusive : str, default 'one'
            Endpoint adjustment applied after optional abs(): one leaves the
            count unchanged, both shifts away from 0 by 1 (adding 1 when
            non-negative or subtracting 1 when negative), and neither shifts
            toward 0 by 1 (subtracting 1 when non-negative, so 0 becomes -1,
            and adding 1 when negative).

        Returns
        -------
        int
            Boundary count in unit after optional abs() and inclusive
            adjustment.

        Raises
        ------
        TypeError
            dtobj, unit, absolute, or inclusive has an unsupported type, or
            aware and naive datetimes are mixed.
        ParseError
            A date string cannot be parsed.
        ValueError
            A unit or inclusion rule is invalid, contains an unpaired
            surrogate, or dtobj is NaN or NaT.
        OverflowError
            The target year falls outside 1..9999 or an epoch value overflows.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/2.0.0/guides/pydt.html#pydt-count-crossed-midnights
        """
        ...

    def __add__(self, /, other: _dt.timedelta | Delta | relativedelta | np.timedelta64) -> Self:
        """Add a duration or calendar adjustment, returning the same Pydt subclass.

        Direct calls handle datetime.timedelta, dateutil.relativedelta
        (delegated to dateutil), and NumPy timedelta64. Passing a Delta (or
        another unsupported type) directly to __add__ returns NotImplemented;
        the self + delta expression then delegates to Delta.__radd__, which
        returns the same Pydt subclass (raising OverflowError if the resulting
        year is outside 1..9999).

        Parameters
        ----------
        other : timedelta | Delta | relativedelta | numpy.timedelta64
            Duration or calendar adjustment to add.

        Returns
        -------
        Pydt
            Adjusted value of the same Pydt subclass (or NotImplemented when
            called directly with Delta or an unsupported type).

        Raises
        ------
        ValueError
            other is NumPy NaT or has an unsupported timedelta64 unit.
        OverflowError
            The adjusted year falls outside 1..9999.

        Examples
        --------
        >>> from datetime import timedelta
        >>> from rstimes import Pydt
        >>> (Pydt(2024, 1, 1) + timedelta(days=1)).day
        2
        """
        ...

    def __radd__(self, /, other: _dt.timedelta | Delta | relativedelta | np.timedelta64) -> Self:
        """Add a left-hand duration or calendar adjustment (other + self), keeping this Pydt subclass.

        Direct calls handle datetime.timedelta, dateutil.relativedelta
        (delegated to dateutil), and NumPy timedelta64; direct calls with a
        Delta or an unsupported type return NotImplemented (delta + self is
        handled by Delta.__add__).

        Parameters
        ----------
        other : timedelta | Delta | relativedelta | numpy.timedelta64
            Left-hand duration or calendar adjustment.

        Returns
        -------
        Pydt
            Adjusted value of the same Pydt subclass (or NotImplemented when
            called directly with Delta or an unsupported type).

        Raises
        ------
        ValueError
            other is NumPy NaT or has an unsupported timedelta64 unit.
        OverflowError
            The adjusted year falls outside 1..9999.
        """
        ...

    @overload
    def __sub__(self, /, other: _dt.datetime | _dt.date | str | np.datetime64) -> _dt.timedelta:
        """Subtract a date-like value to get a timedelta, or a duration or calendar adjustment to get a Pydt.

        Subtract a date, datetime, string, or datetime64, returning a datetime.timedelta.

        Follows standard Python datetime subtraction semantics: two datetimes
        sharing the same tzinfo object subtract wall-clock fields directly
        (ignoring DST offset changes across a transition); datetimes with
        different tzinfo objects subtract UTC instants. A pandas Timestamp
        operand preserves nanoseconds until a single final microsecond rounding
        (ties to even). String operands are parsed with timezones preserved;
        text with no recognizable date/time fields returns NotImplemented from
        __sub__ (so self - text raises TypeError), while field, constructor, or
        naive/aware errors propagate.

        Parameters
        ----------
        other : datetime | date | str | numpy.datetime64
            Right-hand date, datetime, date string, or NumPy datetime64 to
            subtract.

        Returns
        -------
        timedelta
            Signed datetime.timedelta (or NotImplemented when called directly
            with an unrecognizable string or unsupported type).

        Raises
        ------
        TypeError
            In a subtraction expression, other is unsupported or an
            unrecognizable string, or aware and naive datetimes are mixed.
        ParseError
            A recognized date string fails during parsing.
        ValueError
            other is NaT, or a recognized date string has invalid date fields.
        OverflowError
            The parsed year falls outside 1..9999, or the difference exceeds
            datetime.timedelta's supported range.

        Examples
        --------
        >>> import datetime
        >>> from rstimes import Pydt
        >>> from pandas import Timestamp
        >>> Pydt(2024, 1, 1) - Timestamp("2024-01-01 00:00:00.000000877") == datetime.timedelta(microseconds=-1)
        True
        """
        ...

    @overload
    def __sub__(self, /, other: _dt.timedelta | Delta | relativedelta | np.timedelta64) -> Self:
        """Subtract a date-like value to get a timedelta, or a duration or calendar adjustment to get a Pydt.

        Subtract a duration or calendar adjustment, returning the same Pydt subclass.

        Direct calls handle datetime.timedelta, dateutil.relativedelta
        (delegated to dateutil), and NumPy timedelta64. Passing a Delta
        directly to __sub__ returns NotImplemented; the self - delta expression
        then delegates to Delta.__rsub__, which returns the same Pydt subclass
        (raising OverflowError if the resulting year is outside 1..9999).

        Parameters
        ----------
        other : timedelta | Delta | relativedelta | numpy.timedelta64
            Duration or calendar adjustment to subtract.

        Returns
        -------
        Pydt
            Adjusted value of the same Pydt subclass (or NotImplemented when
            called directly with Delta or an unsupported type).

        Raises
        ------
        TypeError
            The subtraction expression has an unsupported operand.
        ValueError
            other is NumPy NaT or has an unsupported timedelta64 unit.
        OverflowError
            The adjusted year falls outside 1..9999.

        Notes
        -----
        Direct calls to __sub__ can return NotImplemented. Subtracting a
        datetime with the same tzinfo object uses wall-clock fields. Different
        tzinfo objects use UTC instants. A pandas Timestamp rounds once to
        microseconds. Strings preserve timezones when parsed. Unrecognizable
        strings and direct Delta arguments return NotImplemented, so self - delta
        delegates to Delta.__rsub__ and self - text raises TypeError when the
        text has no date or time fields.

        Examples
        --------
        >>> from rstimes import Pydt
        >>> (Pydt(2024, 1, 2) - Pydt(2024, 1, 1)).days
        1
        """
        ...

    def is_past(self) -> bool:
        """Return True if this Pydt is strictly before the current instant.

        Values with a UTC offset are compared as real instants, including repeated
        local times during a clock change. Values with no effective UTC offset
        use the local naive clock. A value equal to now returns False.

        Returns
        -------
        bool
            True if this value is strictly before now; otherwise False.
        """
        ...

    def is_future(self) -> bool:
        """Return True if this Pydt is strictly after the current instant.

        Values with a UTC offset are compared as real instants, including repeated
        local times during a clock change. Values with no effective UTC offset
        use the local naive clock. A value equal to now returns False.

        Returns
        -------
        bool
            True if this value is strictly after now; otherwise False.
        """
        ...

    def __repr__(self) -> str:
        """Return this class name and its date, clock, timezone, and fold fields.

        Returns
        -------
        str
            A diagnostic representation; timezone representation uses the
            timezone object's own protocol and preserves its exceptions.
        """
        ...

    def strftime(self, /, format: str) -> str:
        """Format with shared strftime directives plus %.0f through %.9f fractional seconds.

        Bare %Y and %G are zero-padded to at least four digits on every
        platform (for example, '0001'). %f emits six microsecond digits; %.1f
        through %.9f emit a decimal dot followed by that many fractional digits
        (truncating below 6 or zero-padding beyond 6); %.0f emits nothing.

        Parameters
        ----------
        format : str
            strftime format string (may be empty).

        Returns
        -------
        str
            Formatted date/time text. Because Pydt stores microsecond
            precision, digits beyond six are zero-padded rather than measured
            nanoseconds.

        Raises
        ------
        TypeError
            format is not a str.
        ValueError
            An explicit fractional directive is invalid, or the platform
            rejects a system directive.

        Examples
        --------
        >>> from rstimes import Pydt
        >>> Pydt(2024, 1, 1, microsecond=123456).strftime("%f|%.3f|%.9f|%.0f")
        '123456|.123|.123456000|'
        """
        ...

    def __format__(self, fmt: str) -> str:
        """Format this Pydt as ISO text when fmt is empty, or with strftime otherwise.

        Parameters
        ----------
        fmt : str
            Empty string returns self.isoformat(" "); any nonempty string is
            forwarded to self.strftime(fmt).

        Returns
        -------
        str
            Formatted date/time string.

        Raises
        ------
        TypeError
            fmt is not a str.
        ValueError
            strftime rejects a fractional or system directive.
        """
        ...

    def __reduce_ex__(self, protocol: SupportsIndex) -> str | tuple[object, ...]:
        """Return the pickle reconstruction recipe for the requested protocol.

        Saves the 7 date/clock fields, timezone, and fold separately from any
        subclass attributes. During pickle reconstruction, the versioned core
        restorer validates exact int types for version, the 7 date/clock
        fields, and fold (raising TypeError on wrong types or field-tuple
        structure) and requires version 1 with fold in (0, 1) (raising
        ValueError on unsupported versions or invalid core field values). Only
        unpickle data from trusted sources; legacy Cython Pydt pickle payloads
        are not supported.

        Parameters
        ----------
        protocol : int
            Pickle protocol version requested by the caller.

        Returns
        -------
        str | tuple[object, ...]
            Pickle reconstruction tuple preserving date fields, timezone, fold,
            and subclass state.

        Raises
        ------
        TypeError
            The protocol does not support integer indexing.
        """
        ...

    def __reduce__(self) -> str | tuple[object, ...]:
        """Return the versioned pickle reconstruction recipe for this Pydt.

        During pickle reconstruction, the core restorer validates exact int
        types for version, the 7 date/clock fields, and fold (TypeError) and
        requires version 1 with fold in (0, 1) (ValueError) before any
        subclass business state is applied via __setstate__.

        Returns
        -------
        str | tuple[object, ...]
            Pickle reconstruction tuple. Only unpickle data from trusted
            sources.
        """
        ...

    def __setstate__(
        self,
        state: dict[str, object] | tuple[dict[str, object] | None, dict[str, object] | None] | None,
    ) -> None:
        """Restore subclass __dict__ and slot attributes without modifying date fields.

        Validates and applies business subclass state only. Core version,
        date/clock fields, timezone, and fold are validated during pickle
        reconstruction (see __reduce__ / __reduce_ex__) and are never modified
        by __setstate__. Only unpickle Pydt payloads from trusted sources.

        Parameters
        ----------
        state : dict[str, object] | tuple[dict[str, object] | None, dict[str, object] | None] | None
            None, an exact dict of instance attributes, or an exact 2-tuple
            (dict_state, slot_state) where each item is None or an exact dict
            with exact str keys.

        Returns
        -------
        None
            Updates subclass attributes in place; the immutable date and clock
            fields are unchanged.

        Raises
        ------
        TypeError
            The outer state is neither None, an exact dict, nor an exact tuple
            (dict or tuple subclasses such as OrderedDict are rejected); a
            nested dict_state or slot_state container is neither None nor an
            exact dict (for example, ([], None)); or any attribute key is not
            an exact str (for example, (None, {1: "x"})).
        ValueError
            state is a tuple whose length is not 2.
        Exception
            Exceptions raised while updating __dict__ or setting slot
            attributes (such as AttributeError or custom setter errors)
            propagate unchanged.
        """
        ...

    def isoweekday(self) -> int:
        """Return the ISO weekday (1=Monday through 7=Sunday).

        Inherited directly from Python's datetime.datetime.

        Returns
        -------
        int
            ISO weekday from 1 (Monday) through 7 (Sunday).
        """
        ...

    @property
    def is_leap_year(self) -> bool:
        """Whether the Gregorian calendar year has February 29."""
        ...

    @property
    def day_of_year(self) -> int:
        """Day of the year as an integer from 1 through 365, or 366 in a leap year."""
        ...

    @property
    def days_in_month(self) -> int:
        """The length of this calendar month in days, from 28 through 31."""
        ...

    def weekday(self) -> int:
        """Return the day of the week (0=Monday through 6=Sunday).

        Inherited directly from Python's datetime.datetime.

        Returns
        -------
        int
            Weekday integer from 0 (Monday) through 6 (Sunday).
        """
        ...
