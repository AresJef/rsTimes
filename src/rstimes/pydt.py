"""Work with a single microsecond-precision datetime using calendar and timezone helpers."""

from __future__ import annotations

import datetime as _dt
from ._core import opcodes as _op
from datetime import datetime, date as _date, time as _time, timezone
from time import struct_time as _struct_time
from types import NotImplementedType
from typing import (
    TYPE_CHECKING, Literal, Self, SupportsFloat, SupportsIndex,
    TypedDict, TypeVar, Unpack, cast, overload,
)

from zoneinfo import ZoneInfo, available_timezones

import numpy as np
from numpy import bool_ as _numpy_bool

from ._native import (
    _pydt_register,
    _pydt_shift,
    _pydt_from_us,
    _pydt_compare_now,
    _pydt_to_us,
    _pydt_to_seconds,
    _pydt_move,
    _pydt_adjust,
    _pydt_boundary,
    _pydt_is_boundary,
    _pydt_round,
    _pydt_snap,
    _pydt_fsp,
    _pydt_from_ordinal,
    _pydt_from_doy,
    _pydt_from_iso,
    _pydt_copy_datetime,
    _pydt_copy_date,
    _pydt_from_instant,
    _pydt_combine,
    _pydt_calendar_date,
    _pydt_repr_fields,
    _pydt_replace,
    _pydt_replace_general,
    _pydt_stored_timezone,
    _pydt_normalize,
    _pydt_add,
    _pydt_diff,
    _pydt_offset_seconds,
    _pydt_convert,
    _pydt_is_local,
    _pydt_is_utc,
    _pydt_from_numpy,
    _pydt_timedict,
    _pydt_from_seconds,
    _pydt_strptime,
    _pydt_from_numpy_zoned,
    _pydt_dst,
    _pydt_is_dst,
    _pydt_timetuple,
)
from ._native import parse as _parse, _pydt_strftime
from ._native import _PydtBase, _pydt_binary, _pydt_clock, _pydt_copy_fold, _pydt_reduce
from ._native import _pydt_create, _pydt_diff_input
from ._native import _pydt_day_of_year, _pydt_days_in_month, _pydt_is_leap_year
from .errors import _raise_argument_context, _own_error, _external_error

from ._core.types import boolean as _boolean, public_method_names
from ._core.pydt_calendar import _CalendarMethods
from ._core.formatting import prepare_format as _prepare_format
from ._core.protocol import apply_pydt_state as _apply_state, reduce_ex as _state_reduce
from ._core.localization import local_timezone as _local_timezone, resolve_timezone as _timezone

if TYPE_CHECKING:
    from dateutil.relativedelta import relativedelta
    from .delta import Delta
    from .parser import Configs

_TimedeltaT = TypeVar("_TimedeltaT", bound=_dt.timedelta)

type DatetimeLike = str | _dt.date | _dt.datetime | int | float | np.datetime64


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
_BOOL_TYPES = (bool, _numpy_bool)


def _restore_pydt(cls, version, fields, tz, fold):
    """Restore a complete date value before separate metadata is installed."""
    try:
        if not issubclass(type(cls), type) or not issubclass(cls, Pydt):
            raise _own_error(TypeError("must be a Pydt class"), "cls", cls)
        if type(version) is not int:
            raise _own_error(TypeError("must be an exact int"), "state.version", version)
        if version != 1:
            raise _own_error(ValueError("unsupported version; only version 1 is supported"), "state.version", version)
        if type(fields) is not tuple or len(fields) != 7:
            raise _own_error(TypeError("must be a tuple of seven integer date/time fields"), "state.fields", fields)
        year, month, day, hour, minute, second, microsecond = fields
        if not (
            type(year) is int
            and type(month) is int
            and type(day) is int
            and type(hour) is int
            and type(minute) is int
            and type(second) is int
            and type(microsecond) is int
        ):
            for name, number in zip(("year", "month", "day", "hour", "minute", "second", "microsecond"), fields):
                if type(number) is not int:
                    raise _own_error(TypeError("must be an exact int"), "state.fields." + name, number)
        if type(fold) is not int:
            raise _own_error(TypeError("must be an exact int"), "state.fold", fold)
        if fold not in (0, 1):
            raise _own_error(ValueError("must be 0 or 1"), "state.fold", fold)
        try:
            value = datetime.__new__(cls, *fields, tzinfo=tz, fold=fold)
        except Exception as error:
            raise _external_error(error)
        return _pydt_normalize(value) if tz is not None and type(tz) is not timezone and issubclass(type(tz), ZoneInfo) else value
    except Exception as error:
        _raise_argument_context(error, "Pydt restore", "state", None)


_UNSET = object()


class Pydt(_PydtBase, _CalendarMethods):
    """Immutable datetime.datetime subclass with calendar, boundary, and timezone methods.

    Pydt stores microsecond-precision dates from year 1 through 9999 and
    accepts IANA timezone names (such as "Asia/Shanghai") directly wherever a
    tzinfo is expected. Unlike plain datetime, constructing or replacing into
    a nonexistent regional local time raises ValueError.

    Parameters
    ----------
    year, month, day : int, default 1
        Calendar date fields (year 1..9999, month 1..12, day 1..31). Booleans
        and floats are rejected.
    hour, minute, second, microsecond : int, default 0
        Clock fields (hour 0..23, minute 0..59, second 0..59, microsecond
        0..999999). Booleans and floats are rejected.
    tzinfo : datetime.tzinfo | str | None, default None
        Timezone object or IANA name (resolved via ZoneInfo). None creates a
        naive Pydt. Nonexistent regional local times raise ValueError.
    fold : int | bool, default 0
        Selects the earlier (0) or later (1) occurrence of an ambiguous
        repeated local time. Does not make a nonexistent local time valid.

    Returns
    -------
    Pydt
        A new immutable Pydt instance.

    Raises
    ------
    TypeError
        A date/clock field is not an int (booleans rejected), fold has an
        unsupported type, or tzinfo is neither None, tzinfo, nor str.
    ValueError
        The calendar date is invalid, fold is an integer other than 0 or 1,
        the IANA timezone name is unknown, or the local time does not exist in
        a regional timezone.
    OverflowError
        An integer argument exceeds the supported range.

    Notes
    -----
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
    """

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
        hour, minute, second, microsecond : int, default 0
            Clock fields (0..23, 0..59, 0..59, 0..999999).
        tzinfo : datetime.tzinfo | str | None, default None
            Timezone object or IANA name (resolved via ZoneInfo). Nonexistent
            regional local times raise ValueError.
        fold : int | bool, default 0
            0 (earlier) or 1 (later) occurrence of a repeated local time.

        Returns
        -------
        Pydt
            A new immutable instance of cls.

        Raises
        ------
        TypeError
            A field, fold, or tzinfo has an unsupported type (booleans rejected
            for date/clock fields).
        ValueError
            The date, fold value (not 0 or 1), timezone name, or regional local
            time is invalid.
        OverflowError
            An integer argument exceeds the supported range.
        """
        try:
            zone = None if tzinfo is None else _timezone(tzinfo, "tzinfo")
            return _pydt_create(cls, year, month, day, hour, minute, second,
                                microsecond, zone, fold)
        except Exception as error:
            _raise_argument_context(error, "Pydt", "arguments", None)

    def to_month(self, offset: SupportsIndex, day: SupportsIndex | None=None) -> Self:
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
            offset or day is not an int (booleans are rejected).
        ValueError
            day is outside 1..31.
        OverflowError
            offset or the resulting date falls outside years 1..9999.
        """
        try:
            return _pydt_shift(self, offset, 0, None, day)
        except Exception as error:
            _raise_argument_context(error, "Pydt.to_month", "arguments", None)

    @classmethod
    def parse(
        cls,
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
            dtobj (or default on text inputs) is NaN/NaT, a decoded year is
            outside 1..9999, or the parsed regional local time does not exist.
        OverflowError
            A numeric epoch value exceeds the supported conversion range.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/1.1.2/guides/pydt.html#reader-pydt-month-and-fields
        """
        try:
            return _parse(dtobj, default, yearfirst, dayfirst, ignoretz, isoformat,
                          strict, cfg, cls)
        except Exception as error:
            _raise_argument_context(error, "Pydt.parse", "dtobj", dtobj)

    @classmethod
    def now(cls, tz: _dt.tzinfo | str | None=None) -> Self:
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
        try:
            if cls is Pydt:
                if tz is None or type(tz) is timezone or type(tz) is ZoneInfo:
                    return cast("Self", _pydt_from_instant(datetime.now(tz)))
                zone = _timezone(tz)
                if zone is None or type(zone) is timezone or type(zone) is ZoneInfo:
                    return cast("Self", _pydt_from_instant(datetime.now(zone)))
                return cast("Self", _pydt_convert(datetime.now(timezone.utc), zone, output_class=cls))
            zone = _timezone(tz)
            if zone is None or type(zone) is timezone or type(zone) is ZoneInfo:
                try:
                    return cls.fromdatetime(datetime.now(zone))
                except Exception as error:
                    raise _external_error(error)
            return cast("Self", _pydt_convert(datetime.now(timezone.utc), zone, output_class=cls))
        except Exception as error:
            _raise_argument_context(error, "Pydt.now", "arguments", None)

    @classmethod
    def today(cls) -> Self:
        """Return the current local date and time without a timezone.

        Returns
        -------
        Pydt
            An immutable Pydt value of the same subclass.
        """
        try:
            return cls.now()
        except Exception as error:
            _raise_argument_context(error, "Pydt.today", "arguments", None)

    @classmethod
    def utcnow(cls) -> Self:
        """Return the current time with the standard UTC timezone attached.

        Returns
        -------
        Pydt
            An immutable Pydt value of the same subclass.
        """
        try:
            if cls is Pydt:
                return cast("Self", _pydt_from_instant(datetime.now(timezone.utc)))
            try:
                return cls.fromdatetime(datetime.now(timezone.utc))
            except Exception as error:
                raise _external_error(error)
        except Exception as error:
            _raise_argument_context(error, "Pydt.utcnow", "arguments", None)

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
        ValueError
            An input is NaN/NaT, unparseable text (ParseError), a decoded year
            is outside 1..9999, tz is invalid, or the combined local time does
            not exist in a regional timezone.
        OverflowError
            A numeric epoch input overflows the supported conversion range.

        Examples
        --------
        >>> import datetime
        >>> from rstimes import Pydt
        >>> Pydt.combine(datetime.date(2024, 5, 7), datetime.datetime(2000, 1, 1, 9, 30)).isoformat()
        '2024-05-07T09:30:00'
        """
        try:
            if date is None:
                date = _date.today()
            elif type(date) is not _date and not issubclass(type(date), _date):
                date = _parse(date)
            date = cast(_date, date)
            if time is None:
                if cls is Pydt:
                    return _pydt_copy_date(cls, date, _timezone(tz))
                time = _time()
            elif type(time) is datetime or issubclass(type(time), datetime):
                time = cast(datetime, time)
                if cls is Pydt:
                    if tz is not None:
                        return cast("Self", _pydt_combine(cls, date, time, _timezone(tz)))
                    result = _pydt_combine(cls, date, time)
                    if result is not None:
                        return cast("Self", result)
                    source = _pydt_stored_timezone(time)
                    zone = _timezone(source)
                    return cast("Self", _pydt_combine(cls, date, time, zone, zone is not source))
                if tz is None:
                    source = _pydt_stored_timezone(time)
                    zone = _timezone(source)
                    if zone is not source and _pydt_calendar_date(date) == _pydt_calendar_date(time):
                        selected_fold = _pydt_copy_fold(time, zone)
                        time = _pydt_clock(time)
                        time = _time.replace(time, tzinfo=zone, fold=selected_fold)
                    else:
                        time = _pydt_clock(time)
                else:
                    time = _pydt_clock(time)
            elif not issubclass(type(time), _time):
                time = _parse(cast(DatetimeLike, time), default=datetime(1970, 1, 1), ignoretz=False).timetz()
            time = cast(_time, time)
            if cls is Pydt:
                if tz is None:
                    result = _pydt_combine(cls, date, time)
                    if result is not None:
                        return cast("Self", result)
                    zone = _timezone(_time.tzinfo.__get__(time))
                else:
                    zone = _timezone(tz)
                return cast("Self", _pydt_combine(cls, date, time, zone))
            zone = _timezone(tz if tz is not None else _time.tzinfo.__get__(time))
            year = _date.year.__get__(date)
            if year in (1, 1970, 1972):
                year, month, day = _pydt_calendar_date(date)
            else:
                month, day = _date.month.__get__(date), _date.day.__get__(date)
            try:
                return cls(year, month, day, _time.hour.__get__(time),
                           _time.minute.__get__(time), _time.second.__get__(time),
                           _time.microsecond.__get__(time), zone,
                           fold=_time.fold.__get__(time))
            except Exception as error:
                raise _external_error(error)
        except Exception as error:
            _raise_argument_context(error, "Pydt.combine", "arguments", None)

    @classmethod
    def fromordinal(cls, ordinal: SupportsIndex, tz: _dt.tzinfo | str | None=None) -> Self:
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
            ordinal is not an int (booleans rejected), or tz has an unsupported
            type.
        ValueError
            ordinal is outside 1..3652059, tz is invalid, or midnight does not
            exist in tz.
        OverflowError
            ordinal exceeds the supported integer range.
        """
        try:
            return _pydt_from_ordinal(cls, ordinal, _timezone(tz))
        except Exception as error:
            _raise_argument_context(error, "Pydt.fromordinal", "arguments", None)

    @classmethod
    def fromseconds(cls, seconds: SupportsFloat | SupportsIndex, tz: _dt.tzinfo | str | None=None) -> Self:
        """Build from naive epoch seconds since 1970-01-01, attaching tz without conversion.

        Floating inputs follow parse and round down to the earlier microsecond.

        Parameters
        ----------
        seconds : int | float
            Seconds since 1970-01-01T00:00:00. Booleans, strings, and byte
            strings are rejected.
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
            seconds is bool/str/bytes or not numeric, or tz has an unsupported
            type.
        ValueError
            seconds is NaN, the decoded year is outside 1..9999, tz is invalid,
            or the local time does not exist in tz.
        OverflowError
            seconds overflows the supported microsecond conversion range.

        Examples
        --------
        >>> from rstimes import Pydt
        >>> Pydt.fromseconds(0, "Asia/Shanghai").isoformat()
        '1970-01-01T00:00:00+08:00'
        >>> Pydt.fromseconds(-0.000001).tomicroseconds()
        -1
        """
        try:
            kind = type(seconds)
            if kind is int or kind is float:
                numeric = seconds
            else:
                if issubclass(kind, _BOOL_TYPES) or issubclass(kind, (str, bytes, bytearray)):
                    raise _own_error(TypeError("must be numeric"), "seconds", seconds)
                try:
                    numeric = seconds if issubclass(kind, (int, float)) else float(seconds)
                except Exception as error:
                    raise _external_error(error)
            if cls is Pydt:
                return _pydt_from_seconds(cls, numeric, tz)
            value = _parse(cast("int | float", numeric), dtclass=cls)
            return value if tz is None else value.replace(tzinfo=_timezone(tz))
        except Exception as error:
            _raise_argument_context(error, "Pydt.fromseconds", "arguments", None)

    @classmethod
    def frommicroseconds(cls, us: SupportsIndex, tz: _dt.tzinfo | str | None=None) -> Self:
        """Build from exact integer epoch microseconds since 1970-01-01, attaching tz without conversion.

        Parameters
        ----------
        us : int
            Whole microseconds since 1970-01-01T00:00:00. Booleans, floats, and
            strings are rejected.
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
            us is not an int (booleans rejected), or tz has an unsupported type.
        ValueError
            tz is invalid, or the local time does not exist in tz.
        OverflowError
            us falls outside years 1..9999.

        Examples
        --------
        >>> from rstimes import Pydt
        >>> Pydt.frommicroseconds(-1).isoformat()
        '1969-12-31T23:59:59.999999'
        >>> Pydt.frommicroseconds(1).tomicroseconds()
        1
        """
        try:
            return _pydt_from_us(cls, us, _timezone(tz))
        except Exception as error:
            _raise_argument_context(error, "Pydt.frommicroseconds", "arguments", None)

    @classmethod
    def fromtimestamp(cls, ts: int | float, tz: _dt.tzinfo | str | None=None) -> Self:  # pyright: ignore[reportIncompatibleMethodOverride] -- TY041; see tests/typing/pyright_exceptions.json.
        """Convert a POSIX timestamp (seconds since UTC epoch) to tz or naive local time.

        Unlike fromseconds, fromtimestamp interprets ts as a UTC instant and
        converts it into tz (or the host local timezone when tz is None).

        Parameters
        ----------
        ts : int | float
            POSIX seconds since 1970-01-01T00:00:00Z. Booleans and strings are
            rejected.
        tz : datetime.tzinfo | str | None, default None
            Target timezone object or IANA name. None returns the host local
            wall clock without a timezone attached.

        Returns
        -------
        Pydt
            Converted instance of cls.

        Raises
        ------
        TypeError
            ts is a bool or not numeric, or tz has an unsupported type.
        ValueError
            ts is NaN, the decoded year is outside 1..9999, or tz is invalid.
        OverflowError
            ts is out of range for the platform timestamp conversion (exact
            boundary is platform-dependent).

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/1.1.2/guides/pydt-timezones-interop.html#reader-pydt-three-epoch-inputs
        """
        try:
            if issubclass(type(ts), _BOOL_TYPES):
                raise _own_error(TypeError("must be numeric; boolean values are not accepted"), "ts", ts)
            if cls is Pydt:
                factory = datetime.fromtimestamp
                zone = _timezone(tz)
                if zone is None or type(zone) is timezone or type(zone) is ZoneInfo:
                    return cast("Self", _pydt_from_instant(factory(ts, zone)))
                return cast("Self", _pydt_convert(factory(ts, timezone.utc), zone, output_class=cls))
            zone = _timezone(tz)
            if zone is None or type(zone) is timezone or type(zone) is ZoneInfo:
                try:
                    return cls.fromdatetime(datetime.fromtimestamp(ts, zone))
                except Exception as error:
                    raise _external_error(error)
            return cast("Self", _pydt_convert(datetime.fromtimestamp(ts, timezone.utc), zone, output_class=cls))
        except Exception as error:
            _raise_argument_context(error, "Pydt.fromtimestamp", "arguments", None)

    @classmethod
    def utcfromtimestamp(cls, ts: int | float) -> Self:
        """Convert a POSIX timestamp to an aware UTC Pydt.

        Parameters
        ----------
        ts : int | float
            POSIX seconds since 1970-01-01T00:00:00Z. Booleans and strings are
            rejected.

        Returns
        -------
        Pydt
            Instance of cls with datetime.timezone.utc attached.

        Raises
        ------
        TypeError
            ts is a bool or not numeric.
        ValueError
            ts is NaN or the decoded year is outside 1..9999.
        OverflowError
            ts is out of range for the platform timestamp conversion (exact
            boundary is platform-dependent).
        """
        try:
            if issubclass(type(ts), _BOOL_TYPES):
                raise _own_error(TypeError("must be numeric; boolean values are not accepted"), "ts", ts)
            if cls is Pydt:
                return cast("Self", _pydt_from_instant(datetime.fromtimestamp(ts, timezone.utc)))
            try:
                return cls.fromdatetime(datetime.fromtimestamp(ts, timezone.utc))
            except Exception as error:
                raise _external_error(error)
        except Exception as error:
            _raise_argument_context(error, "Pydt.utcfromtimestamp", "arguments", None)

    @classmethod
    def fromisoformat(cls, dtstr: str) -> Self:
        """Parse an ISO 8601 date or datetime string into this Pydt class.

        Accepts the same ISO 8601 forms as datetime.fromisoformat.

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
        ValueError
            dtstr is not a valid ISO 8601 date or datetime string.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/1.1.2/guides/parsing.html#parse-compact-iso-clock
        """
        try:
            if cls is Pydt:
                return cast("Self", _pydt_from_instant(datetime.fromisoformat(dtstr)))
            try:
                return cls.fromdatetime(datetime.fromisoformat(dtstr))
            except Exception as error:
                raise _external_error(error)
        except Exception as error:
            _raise_argument_context(error, "Pydt.fromisoformat", "arguments", None)

    @classmethod
    def fromisocalendar(cls, year: SupportsIndex, week: SupportsIndex, weekday: SupportsIndex, tz: _dt.tzinfo | str | None=None) -> Self:  # pyright: ignore[reportIncompatibleMethodOverride] -- TY042; see tests/typing/pyright_exceptions.json.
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
            year, week, or weekday is not an int (booleans rejected), or tz has
            an unsupported type.
        ValueError
            year is outside 1..9999, week or weekday is below 1, tz is invalid,
            or the local time does not exist in tz.
        OverflowError
            An integer argument exceeds the supported range, or a valid ISO
            date resolves outside Gregorian years 1..9999.
        """
        try:
            return _pydt_from_iso(cls, year, week, weekday, _timezone(tz))
        except Exception as error:
            _raise_argument_context(error, "Pydt.fromisocalendar", "arguments", None)

    @classmethod
    def fromdayofyear(cls, year: SupportsIndex, doy: SupportsIndex, tz: _dt.tzinfo | str | None=None) -> Self:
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
            year or doy is not an int (booleans rejected), or tz has an
            unsupported type.
        ValueError
            year is outside 1..9999, doy is below 1, or midnight does not exist
            in tz.
        OverflowError
            An integer argument exceeds the supported range.
        """
        try:
            return _pydt_from_doy(cls, year, doy, _timezone(tz))
        except Exception as error:
            _raise_argument_context(error, "Pydt.fromdayofyear", "arguments", None)

    @classmethod
    def fromdate(cls, date: _dt.date, tz: _dt.tzinfo | str | None=None) -> Self:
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
        try:
            if not issubclass(type(date), _date):
                raise _own_error(TypeError("must be datetime.date"), "date", date)
            return _pydt_copy_date(cls, date, _timezone(tz))
        except Exception as error:
            _raise_argument_context(error, "Pydt.fromdate", "arguments", None)

    @classmethod
    def fromdatetime(cls, dt: _dt.datetime, tz: _dt.tzinfo | str | None=None) -> Self:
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
        https://aresjef.github.io/rsTimes/1.1.2/guides/pydt-timezones-interop.html#reader-pydt-datetime-source-zone
        """
        try:
            kind = type(dt)
            if tz is None and cls is Pydt and kind is Pydt:
                return cast("Self", dt)
            if not issubclass(kind, datetime):
                raise _own_error(TypeError("must be datetime.datetime"), "dt", dt)
            if tz is None and kind is cls:
                return cast("Self", dt)
            return _pydt_copy_datetime(cls, dt, None if tz is None else _timezone(tz))
        except Exception as error:
            _raise_argument_context(error, "Pydt.fromdatetime", "arguments", None)

    def replace(
        self,
        year: SupportsIndex | None=None,
        month: SupportsIndex | None=None,
        day: SupportsIndex | None=None,
        hour: SupportsIndex | None=None,
        minute: SupportsIndex | None=None,
        second: SupportsIndex | None=None,
        microsecond: SupportsIndex | None=None,
        tzinfo: _dt.tzinfo | str | None = cast("_dt.tzinfo | str | None", _UNSET),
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
        try:
            supplied = (year, month, day, hour, minute, second, microsecond)
            if type(self) is Pydt:
                return _pydt_replace(self, supplied, tzinfo, fold, _UNSET)
            return _pydt_replace_general(self, supplied, tzinfo, fold, _UNSET, _timezone)
        except Exception as error:
            _raise_argument_context(error, "Pydt.replace", "arguments", None)

    def __replace__(self, **changes: Unpack[_ReplaceFields]) -> Self:
        """Support `copy.replace(value, **changes)` using the same rules as replace().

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
        return self.replace(**changes)

    @classmethod
    def fromdatetime64(cls, dt64: np.datetime64, tz: _dt.tzinfo | str | None=None) -> Self:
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
            dt64 is NaT, the decoded year is outside 1..9999, tz is invalid, or
            the local time does not exist in tz.
        OverflowError
            dt64 overflows the supported calendar conversion range.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/1.1.2/guides/pydt-timezones-interop.html#pydt-read-negative-numpy-tick
        """
        try:
            if tz is None:
                return _pydt_from_numpy(cls, dt64)
            if cls is Pydt:
                return _pydt_from_numpy_zoned(cls, dt64, tz)
            return _pydt_from_numpy(cls, dt64).replace(tzinfo=_timezone(tz))
        except Exception as error:
            _raise_argument_context(error, "Pydt.fromdatetime64", "arguments", None)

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
        ValueError
            dtstr does not match fmt, fmt is invalid, the parsed year is
            outside 1..9999, or the parsed regional local time does not exist.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/1.1.2/guides/parsing.html#parse-explicit-format-fraction
        """
        try:
            return _pydt_strptime(cls, dtstr, _prepare_format(fmt), cfg)
        except Exception as error:
            _raise_argument_context(error, "Pydt.strptime", "arguments", None)

    def dst(self) -> _dt.timedelta | None:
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
        try:
            return _pydt_dst(self)
        except Exception as error:
            _raise_argument_context(error, "Pydt.dst", "arguments", None)

    def timetuple(self) -> _struct_time:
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
        try:
            return _pydt_timetuple(self)
        except Exception as error:
            _raise_argument_context(error, "Pydt.timetuple", "arguments", None)

    def timedict(self) -> dict[str, int]:
        """Return local calendar fields under the standard tm_* names.

        Returns
        -------
        dict[str, int]
            Local calendar fields. tm_isdst is -1 for None, 0 for zero, and 1
            for a legal nonzero DST duration, including negative or nanosecond values.
        """
        try:
            return _pydt_timedict(self, False)
        except Exception as error:
            _raise_argument_context(error, "Pydt.timedict", "arguments", None)

    def utctimedict(self) -> dict[str, int]:
        """Return UTC calendar fields under the standard tm_* names.

        Returns
        -------
        dict[str, int]
            UTC calendar fields under the standard tm_* names.
        """
        try:
            return _pydt_timedict(self, True)
        except Exception as error:
            _raise_argument_context(error, "Pydt.utctimedict", "arguments", None)

    def tomicroseconds(self, utc: bool | np.bool_=False) -> int:
        """Return exact integer microseconds since 1970-01-01T00:00:00.

        Parameters
        ----------
        utc : bool, default False
            True subtracts the UTC offset of an aware Pydt to measure UTC epoch
            microseconds. False measures local wall-clock fields directly.
            Naive values use their clock fields in both modes. Only bool values
            are accepted.

        Returns
        -------
        int
            Signed integer microseconds since 1970-01-01T00:00:00.

        Raises
        ------
        TypeError
            utc is not a bool.

        Examples
        --------
        >>> from rstimes import Pydt
        >>> value = Pydt(1970, 1, 1, 8, tzinfo="Asia/Shanghai")
        >>> value.tomicroseconds(), value.tomicroseconds(utc=True)
        (28800000000, 0)
        """
        try:
            return _pydt_to_us(self, utc)
        except Exception as error:
            _raise_argument_context(error, "Pydt.tomicroseconds", "arguments", None)

    def toseconds(self, utc: bool | np.bool_=False) -> float:
        """Return floating-point seconds since 1970-01-01T00:00:00, including microseconds.

        Parameters
        ----------
        utc : bool, default False
            True subtracts the UTC offset of an aware Pydt to measure UTC epoch
            seconds. False measures local wall-clock fields directly. Naive
            values use their clock fields in both modes. Only bool values are
            accepted.

        Returns
        -------
        float
            Signed seconds since 1970-01-01T00:00:00 as a float.

        Raises
        ------
        TypeError
            utc is not a bool.

        Examples
        --------
        >>> from rstimes import Pydt
        >>> value = Pydt(1970, 1, 1, 8, tzinfo="Asia/Shanghai")
        >>> value.toseconds(), value.toseconds(utc=True)
        (28800.0, 0.0)
        """
        try:
            return _pydt_to_seconds(self, utc)
        except Exception as error:
            _raise_argument_context(error, "Pydt.toseconds", "arguments", None)

    isoweekday = datetime.isoweekday
    weekday = datetime.weekday

    is_leap_year = property(
        _pydt_is_leap_year,
        doc="""Whether the Gregorian calendar year has February 29.""",
    )

    day_of_year = property(
        _pydt_day_of_year,
        doc="""Day of the year as an integer from 1 through 365, or 366 in a leap year.""",
    )

    days_in_month = property(
        _pydt_days_in_month,
        doc="""The length of this calendar month in days, from 28 through 31.""",
    )

    def to_year(
        self,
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
        try:
            return _pydt_move(self, 0, offset, month, day)
        except Exception as error:
            _raise_argument_context(error, "Pydt.to_year", "arguments", None)

    def to_curr_year(self, month: SupportsIndex | str | None=None, day: SupportsIndex | None=None) -> Self:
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
        try:
            return _pydt_move(self, 0, 0, month, day)
        except Exception as error:
            _raise_argument_context(error, "Pydt.to_curr_year", "arguments", None)

    def to_prev_year(self, month: SupportsIndex | str | None=None, day: SupportsIndex | None=None) -> Self:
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
        try:
            return _pydt_move(self, 0, -1, month, day)
        except Exception as error:
            _raise_argument_context(error, "Pydt.to_prev_year", "arguments", None)

    def to_next_year(self, month: SupportsIndex | str | None=None, day: SupportsIndex | None=None) -> Self:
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
        try:
            return _pydt_move(self, 0, 1, month, day)
        except Exception as error:
            _raise_argument_context(error, "Pydt.to_next_year", "arguments", None)

    def to_quarter(
        self,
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
            An argument is not an int (booleans rejected).
        ValueError
            month is outside 1..3 or day is outside 1..31.
        OverflowError
            offset or the resulting date falls outside years 1..9999.
        """
        try:
            return _pydt_move(self, 1, offset, month, day)
        except Exception as error:
            _raise_argument_context(error, "Pydt.to_quarter", "arguments", None)

    def to_curr_quarter(self, month: SupportsIndex | None=None, day: SupportsIndex | None=None) -> Self:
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
            month or day is not an int (booleans rejected).
        ValueError
            month is outside 1..3 or day is outside 1..31.
        OverflowError
            An integer argument exceeds the supported range.
        """
        try:
            return _pydt_move(self, 1, 0, month, day)
        except Exception as error:
            _raise_argument_context(error, "Pydt.to_curr_quarter", "arguments", None)

    def to_prev_quarter(self, month: SupportsIndex | None=None, day: SupportsIndex | None=None) -> Self:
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
            month or day is not an int (booleans rejected).
        ValueError
            month is outside 1..3 or day is outside 1..31.
        OverflowError
            An integer argument exceeds the supported range, or the target
            falls before year 1.
        """
        try:
            return _pydt_move(self, 1, -1, month, day)
        except Exception as error:
            _raise_argument_context(error, "Pydt.to_prev_quarter", "arguments", None)

    def to_next_quarter(self, month: SupportsIndex | None=None, day: SupportsIndex | None=None) -> Self:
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
            month or day is not an int (booleans rejected).
        ValueError
            month is outside 1..3 or day is outside 1..31.
        OverflowError
            An integer argument exceeds the supported range, or the target
            exceeds year 9999.
        """
        try:
            return _pydt_move(self, 1, 1, month, day)
        except Exception as error:
            _raise_argument_context(error, "Pydt.to_next_quarter", "arguments", None)

    def to_weekday(self, offset: SupportsIndex, weekday: SupportsIndex | str | None=None) -> Self:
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
            offset is not an int, or weekday has an unsupported type (booleans
            rejected).
        ValueError
            weekday is outside 0..6 or is an unknown name.
        OverflowError
            offset or the resulting date falls outside years 1..9999.
        """
        try:
            return _pydt_move(self, 3, offset, weekday)
        except Exception as error:
            _raise_argument_context(error, "Pydt.to_weekday", "arguments", None)

    def to_curr_weekday(self, weekday: SupportsIndex | str | None=None) -> Self:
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
        try:
            return _pydt_move(self, 3, 0, weekday)
        except Exception as error:
            _raise_argument_context(error, "Pydt.to_curr_weekday", "arguments", None)

    def to_prev_weekday(self, weekday: SupportsIndex | str | None=None) -> Self:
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
        try:
            return _pydt_move(self, 3, -1, weekday)
        except Exception as error:
            _raise_argument_context(error, "Pydt.to_prev_weekday", "arguments", None)

    def to_next_weekday(self, weekday: SupportsIndex | str | None=None) -> Self:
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
        try:
            return _pydt_move(self, 3, 1, weekday)
        except Exception as error:
            _raise_argument_context(error, "Pydt.to_next_weekday", "arguments", None)

    def to_curr_month(self, day: SupportsIndex | None=None) -> Self:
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
            day is not an int (booleans rejected).
        ValueError
            day is outside 1..31.
        OverflowError
            day exceeds the supported integer range.
        """
        try:
            return _pydt_shift(self, 0, 0, None, day)
        except Exception as error:
            _raise_argument_context(error, "Pydt.to_curr_month", "arguments", None)

    def to_prev_month(self, day: SupportsIndex | None=None) -> Self:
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
            day is not an int (booleans rejected).
        ValueError
            day is outside 1..31.
        OverflowError
            day exceeds the supported integer range, or the previous month
            falls before year 1.
        """
        try:
            return _pydt_shift(self, -1, 0, None, day)
        except Exception as error:
            _raise_argument_context(error, "Pydt.to_prev_month", "arguments", None)

    def to_next_month(self, day: SupportsIndex | None=None) -> Self:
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
            day is not an int (booleans rejected).
        ValueError
            day is outside 1..31.
        OverflowError
            day exceeds the supported integer range, or the next month exceeds
            year 9999.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/1.1.2/guides/pydt.html#reader-pydt-month-and-fields
        """
        try:
            return _pydt_shift(self, 1, 0, None, day)
        except Exception as error:
            _raise_argument_context(error, "Pydt.to_next_month", "arguments", None)

    def to_monday(self) -> Self:
        """Return Monday of this week, keeping the clock when valid in the timezone.

        Returns
        -------
        Pydt
            Monday of this week as the same Pydt subclass (may return self if
            unchanged). Across a regional DST gap, selects an existing local
            time.
        """
        try:
            return _pydt_move(self, 3, 0, 0)
        except Exception as error:
            _raise_argument_context(error, "Pydt.to_monday", "arguments", None)

    def to_tuesday(self) -> Self:
        """Return Tuesday of this week, keeping the clock when valid in the timezone.

        Returns
        -------
        Pydt
            Tuesday of this week as the same Pydt subclass (may return self if
            unchanged). Across a regional DST gap, selects an existing local
            time.
        """
        try:
            return _pydt_move(self, 3, 0, 1)
        except Exception as error:
            _raise_argument_context(error, "Pydt.to_tuesday", "arguments", None)

    def to_wednesday(self) -> Self:
        """Return Wednesday of this week, keeping the clock when valid in the timezone.

        Returns
        -------
        Pydt
            Wednesday of this week as the same Pydt subclass (may return self
            if unchanged). Across a regional DST gap, selects an existing local
            time.
        """
        try:
            return _pydt_move(self, 3, 0, 2)
        except Exception as error:
            _raise_argument_context(error, "Pydt.to_wednesday", "arguments", None)

    def to_thursday(self) -> Self:
        """Return Thursday of this week, keeping the clock when valid in the timezone.

        Returns
        -------
        Pydt
            Thursday of this week as the same Pydt subclass (may return self if
            unchanged). Across a regional DST gap, selects an existing local
            time.
        """
        try:
            return _pydt_move(self, 3, 0, 3)
        except Exception as error:
            _raise_argument_context(error, "Pydt.to_thursday", "arguments", None)

    def to_friday(self) -> Self:
        """Return Friday of this week, keeping the clock when valid in the timezone.

        Returns
        -------
        Pydt
            Friday of this week as the same Pydt subclass (may return self if
            unchanged). Across a regional DST gap, selects an existing local
            time.
        """
        try:
            return _pydt_move(self, 3, 0, 4)
        except Exception as error:
            _raise_argument_context(error, "Pydt.to_friday", "arguments", None)

    def to_saturday(self) -> Self:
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
        try:
            return _pydt_move(self, 3, 0, 5)
        except Exception as error:
            _raise_argument_context(error, "Pydt.to_saturday", "arguments", None)

    def to_sunday(self) -> Self:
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
        try:
            return _pydt_move(self, 3, 0, 6)
        except Exception as error:
            _raise_argument_context(error, "Pydt.to_sunday", "arguments", None)

    def to_day(self, offset: SupportsIndex) -> Self:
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
            offset is not an int (booleans rejected).
        OverflowError
            offset or the resulting date falls outside years 1..9999.
        """
        try:
            return _pydt_shift(self, 0, offset)
        except Exception as error:
            _raise_argument_context(error, "Pydt.to_day", "arguments", None)

    def to_yesterday(self) -> Self:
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
        try:
            return _pydt_shift(self, 0, -1)
        except Exception as error:
            _raise_argument_context(error, "Pydt.to_yesterday", "arguments", None)

    def to_tomorrow(self) -> Self:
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
        try:
            return _pydt_shift(self, 0, 1)
        except Exception as error:
            _raise_argument_context(error, "Pydt.to_tomorrow", "arguments", None)

    def normalize(self) -> Self:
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
        try:
            return _pydt_boundary(self, "D", False, True)
        except Exception as error:
            _raise_argument_context(error, "Pydt.normalize", "arguments", None)

    def to_datetime(
        self,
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
            A field is not an int (booleans and strings rejected).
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
        try:
            return _pydt_adjust(self, year, month, day, hour, minute, second, microsecond)
        except Exception as error:
            _raise_argument_context(error, "Pydt.to_datetime", "arguments", None)

    def to_date(
        self,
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
            A field is not an int (booleans and strings rejected).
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
        try:
            return _pydt_adjust(self, year, month, day)
        except Exception as error:
            _raise_argument_context(error, "Pydt.to_date", "arguments", None)

    def to_time(
        self,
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
            A field is not an int (booleans and floats rejected).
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
        try:
            return _pydt_adjust(self, None, None, None, hour, minute, second, microsecond)
        except Exception as error:
            _raise_argument_context(error, "Pydt.to_time", "arguments", None)

    def to_first_of(self, unit: str | Literal['Y', 'Q', 'M', 'W']) -> Self:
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
        https://aresjef.github.io/rsTimes/1.1.2/guides/pydt.html#reader-pydt-month-boundaries
        """
        try:
            return _pydt_boundary(self, unit, False, False)
        except Exception as error:
            _raise_argument_context(error, "Pydt.to_first_of", "arguments", None)

    def is_first_of(self, unit: str | Literal['Y', 'Q', 'M', 'W']) -> bool:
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
        https://aresjef.github.io/rsTimes/1.1.2/guides/pydt.html#reader-pydt-month-boundaries
        """
        try:
            return _pydt_is_boundary(self, unit, False, False)
        except Exception as error:
            _raise_argument_context(error, "Pydt.is_first_of", "arguments", None)

    def to_last_of(self, unit: str | Literal['Y', 'Q', 'M', 'W']) -> Self:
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
        https://aresjef.github.io/rsTimes/1.1.2/guides/pydt.html#reader-pydt-month-boundaries
        """
        try:
            return _pydt_boundary(self, unit, True, False)
        except Exception as error:
            _raise_argument_context(error, "Pydt.to_last_of", "arguments", None)

    def is_last_of(self, unit: str | Literal['Y', 'Q', 'M', 'W']) -> bool:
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
        try:
            return _pydt_is_boundary(self, unit, True, False)
        except Exception as error:
            _raise_argument_context(error, "Pydt.is_last_of", "arguments", None)

    def to_start_of(self, unit: str | Literal['Y', 'Q', 'M', 'W', 'D', 'h', 'm', 's', 'ms', 'us']) -> Self:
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
            The target weekday or period boundary falls outside years 1..9999.

        Examples
        --------
        >>> from rstimes import Pydt
        >>> value = Pydt(2024, 3, 18, 14, 30)
        >>> print(value.to_first_of("M").isoformat())
        2024-03-01T14:30:00
        >>> print(value.to_start_of("M").isoformat())
        2024-03-01T00:00:00
        """
        try:
            return _pydt_boundary(self, unit, False, True)
        except Exception as error:
            _raise_argument_context(error, "Pydt.to_start_of", "arguments", None)

    def is_start_of(self, unit: str | Literal['Y', 'Q', 'M', 'W', 'D', 'h', 'm', 's', 'ms', 'us']) -> bool:
        """Return True if this datetime is the first existing local instant of unit.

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
        https://aresjef.github.io/rsTimes/1.1.2/guides/pydt.html#reader-pydt-month-boundaries
        """
        try:
            return _pydt_is_boundary(self, unit, False, True)
        except Exception as error:
            _raise_argument_context(error, "Pydt.is_start_of", "arguments", None)

    def to_end_of(self, unit: str | Literal['Y', 'Q', 'M', 'W', 'D', 'h', 'm', 's', 'ms', 'us']) -> Self:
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
        https://aresjef.github.io/rsTimes/1.1.2/guides/pydt.html#reader-pydt-month-boundaries
        """
        try:
            return _pydt_boundary(self, unit, True, True)
        except Exception as error:
            _raise_argument_context(error, "Pydt.to_end_of", "arguments", None)

    def is_end_of(self, unit: str | Literal['Y', 'Q', 'M', 'W', 'D', 'h', 'm', 's', 'ms', 'us']) -> bool:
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
        try:
            return _pydt_is_boundary(self, unit, True, True)
        except Exception as error:
            _raise_argument_context(error, "Pydt.is_end_of", "arguments", None)

    def round(self, freq: Literal['D', 'h', 'm', 'min', 's', 'ms', 'us', 'ns']) -> Self:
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
        https://aresjef.github.io/rsTimes/1.1.2/guides/pydt.html#reader-pydt-second-grid
        """
        try:
            return _pydt_round(self, freq, _op.ROUNDING_NEAREST)
        except Exception as error:
            _raise_argument_context(error, "Pydt.round", "arguments", None)

    def ceil(self, freq: Literal['D', 'h', 'm', 'min', 's', 'ms', 'us', 'ns']) -> Self:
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
        https://aresjef.github.io/rsTimes/1.1.2/guides/pydt.html#reader-pydt-second-grid
        """
        try:
            return _pydt_round(self, freq, _op.ROUNDING_CEIL)
        except Exception as error:
            _raise_argument_context(error, "Pydt.ceil", "arguments", None)

    def floor(self, freq: Literal['D', 'h', 'm', 'min', 's', 'ms', 'us', 'ns']) -> Self:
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
        https://aresjef.github.io/rsTimes/1.1.2/guides/pydt.html#reader-pydt-second-grid
        """
        try:
            return _pydt_round(self, freq, _op.ROUNDING_FLOOR)
        except Exception as error:
            _raise_argument_context(error, "Pydt.floor", "arguments", None)

    def snap(self, unit: str='s') -> Self:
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
        try:
            return _pydt_snap(self, unit)
        except Exception as error:
            _raise_argument_context(error, "Pydt.snap", "unit", unit)

    def fsp(self, precision: SupportsIndex) -> Self:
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
            precision is not an int (booleans rejected).
        ValueError
            precision is negative.
        OverflowError
            precision exceeds the supported integer range.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/1.1.2/guides/pydt.html#reader-pydt-second-grid
        """
        try:
            return _pydt_fsp(self, precision)
        except Exception as error:
            _raise_argument_context(error, "Pydt.fsp", "arguments", None)

    @property
    def tz_available(self) -> set[str]:
        """Set of timezone keys available to the system's ZoneInfo database.

        Returns
        -------
        set[str]
            Set of timezone keys available to the system's ZoneInfo database.
        """
        try:
            return available_timezones()
        except Exception as error:
            _raise_argument_context(error, "Pydt.tz_available", "arguments", None)

    @property
    def tz(self) -> _dt.tzinfo | None:
        """Timezone attached to this value; an alias of tzinfo.

        Returns
        -------
        datetime.tzinfo | None
            The attached tzinfo object, or None for a naive datetime.
        """
        try:
            return _pydt_stored_timezone(self)
        except Exception as error:
            _raise_argument_context(error, "Pydt.tz", "arguments", None)

    def is_local(self) -> bool:
        """Return True if this datetime uses the process-local timezone.

        Returns
        -------
        bool
            True if the attached timezone matches the cached local timezone;
            False otherwise (including for naive values).
        """
        try:
            return _pydt_is_local(self, _local_timezone)
        except Exception as error:
            _raise_argument_context(error, "Pydt.is_local", "arguments", None)

    def is_utc(self) -> bool:
        """Return True if this datetime uses datetime.timezone.utc.

        Returns
        -------
        bool
            True if self.tzinfo is datetime.timezone.utc; False otherwise.
        """
        try:
            return _pydt_is_utc(self)
        except Exception as error:
            _raise_argument_context(error, "Pydt.is_utc", "arguments", None)

    def is_dst(self) -> bool:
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
        try:
            return _pydt_is_dst(self)
        except Exception as error:
            _raise_argument_context(error, "Pydt.is_dst", "arguments", None)

    def utcoffset_seconds(self) -> int | None:
        """Return the UTC offset in whole seconds, or None for a naive value.

        Returns
        -------
        int | None
            Whole seconds east of UTC, or None when the datetime has no UTC offset.
        """
        try:
            return _pydt_offset_seconds(self)
        except Exception as error:
            _raise_argument_context(error, "Pydt.utcoffset_seconds", "arguments", None)

    def astimezone(self, tz: _dt.tzinfo | str | None=None) -> Self:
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
        https://aresjef.github.io/rsTimes/1.1.2/guides/pydt-timezones-interop.html#reader-pydt-timezone-choices
        """
        try:
            target = _local_timezone() if tz is None else _timezone(tz)
            result = _pydt_convert(self, target, astimezone=True)
            if result is not None:
                return result
            # A stored zone with offset=None is just as naive as no zone.
            # Resolve strict local wall time once, then use the same native core.
            local = Pydt.fromdatetime.__func__(type(self), self, _local_timezone())
            result = _pydt_convert(local, target, astimezone=True)
            if result is None:
                raise _own_error(ValueError("local timezone has no usable UTC offset"))
            return result
        except Exception as error:
            _raise_argument_context(error, "Pydt.astimezone", "arguments", None)

    def tz_localize(self, tz: _dt.tzinfo | str | None) -> Self:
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
        https://aresjef.github.io/rsTimes/1.1.2/guides/pydt-timezones-interop.html#reader-pydt-timezone-choices
        """
        try:
            if tz is None:
                return self if _pydt_stored_timezone(self) is None else cast("Self", datetime.replace(self, tzinfo=None))
            zone = _timezone(tz)
            if (type(self) is Pydt and type(zone) is ZoneInfo
                    and datetime.tzinfo.__get__(self) is None
                    and Pydt.__new__ is _DEFAULT_PYDT_NEW
                    and Pydt.__init__ is datetime.__init__):
                return _pydt_copy_datetime(type(self), self, zone)
            try:
                offset = datetime.utcoffset(self)
            except Exception as error:
                raise _external_error(error)
            if offset is not None:
                raise _own_error(ValueError("value is already timezone-aware; use tz_convert()"))
            return _pydt_normalize(datetime.replace(self, tzinfo=zone))
        except Exception as error:
            _raise_argument_context(error, "Pydt.tz_localize", "arguments", None)

    def tz_convert(self, tz: _dt.tzinfo | str | None) -> Self:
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
        https://aresjef.github.io/rsTimes/1.1.2/guides/pydt-timezones-interop.html#reader-pydt-timezone-choices
        """
        try:
            try:
                offset = datetime.utcoffset(self)
            except Exception as error:
                raise _external_error(error)
            if offset is None:
                raise _own_error(ValueError("value is timezone-naive; use tz_localize() first"))
            zone = _timezone(tz)
            target = timezone.utc if zone is None else zone
            result = _pydt_convert(self, target, offset, zone is None)
            if result is not None:
                return result
            result = Pydt.astimezone(self, target)
            return cast("Self", datetime.replace(result, tzinfo=None) if zone is None else result)
        except Exception as error:
            _raise_argument_context(error, "Pydt.tz_convert", "arguments", None)

    def tz_switch(
        self,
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
        https://aresjef.github.io/rsTimes/1.1.2/guides/pydt-timezones-interop.html#reader-pydt-timezone-choices
        """
        try:
            if type(naive) is not bool:
                naive = _boolean(naive, "Pydt.tz_switch", "naive")
            if targ_tz is None:
                return self if _pydt_stored_timezone(self) is None else cast("Self", datetime.replace(self, tzinfo=None))
            target = _timezone(targ_tz, "targ_tz")
            value = self
            try:
                offset = datetime.utcoffset(self)
            except Exception as error:
                raise _external_error(error)
            if offset is None:
                base = _timezone(base_tz, "base_tz")
                if base is None:
                    raise _own_error(ValueError("a naive value requires base_tz before timezone conversion"))
                value = self.tz_localize(base)
                result = Pydt.astimezone(value, target)
            else:
                result = _pydt_convert(value, target, offset)
                if result is None:
                    result = Pydt.astimezone(value, target)
            return cast("Self", datetime.replace(result, tzinfo=None) if naive else result)
        except Exception as error:
            _raise_argument_context(error, "Pydt.tz_switch", "arguments", None)

    def add(
        self,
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
            An argument is not an int (booleans, floats, and None are
            rejected; use Delta for fractional durations).
        OverflowError
            An argument or the shifted date falls outside years 1..9999.
        """
        try:
            return _pydt_add(self, False, years, quarters, months, weeks, days, hours,
                             minutes, seconds, milliseconds, microseconds)
        except Exception as error:
            _raise_argument_context(error, "Pydt.add", "arguments", None)

    def sub(
        self,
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
            An argument is not an int (booleans, floats, and None are
            rejected; use Delta for fractional durations).
        OverflowError
            An argument or the shifted date falls outside years 1..9999.
        """
        try:
            return _pydt_add(self, True, years, quarters, months, weeks, days, hours,
                             minutes, seconds, milliseconds, microseconds)
        except Exception as error:
            _raise_argument_context(error, "Pydt.sub", "arguments", None)

    def diff(
        self,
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
        ValueError
            unit or inclusive is invalid, or dtobj is NaN/NaT, unparseable
            (ParseError), or has a decoded year outside 1..9999.
        OverflowError
            A numeric dtobj overflows the supported calendar range.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/1.1.2/guides/pydt.html#pydt-count-crossed-midnights
        """
        try:
            try:
                value = dtobj if type(dtobj) is datetime else _pydt_diff_input(dtobj)
            except Exception as error:
                _raise_argument_context(error, "Pydt.diff", "dtobj", dtobj)
            return _pydt_diff(self, value, unit, absolute if type(absolute) is bool else _boolean(absolute, "Pydt.diff", "absolute"), inclusive)
        except Exception as error:
            _raise_argument_context(error, "Pydt.diff", "arguments", None)

    def __add__(self, other: _dt.timedelta | Delta | relativedelta | np.timedelta64) -> Self:
        """Add a duration or calendar adjustment, returning the same Pydt subclass.

        Direct calls handle datetime.timedelta, dateutil.relativedelta
        (delegated to dateutil), and NumPy timedelta64. Passing a Delta (or
        another unsupported type) directly to __add__ returns NotImplemented;
        the self + delta expression then delegates to Delta.__radd__, which
        returns the same Pydt subclass (raising ValueError if the resulting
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
        TypeError
            other is a NumPy timedelta64 with an unsupported unit.
        ValueError
            other is NumPy NaT, or a Delta expression produces a year outside
            1..9999.
        OverflowError
            A timedelta, timedelta64, or relativedelta shift exceeds years
            1..9999.

        Examples
        --------
        >>> from datetime import timedelta
        >>> from rstimes import Pydt
        >>> (Pydt(2024, 1, 1) + timedelta(days=1)).day
        2
        """
        try:
            return cast("Self", _pydt_binary(self, other, False))
        except Exception as error:
            _raise_argument_context(error, "Pydt.__add__", "arguments", None)

    def __radd__(self, other: _TimedeltaT | Delta | relativedelta | np.timedelta64) -> Self:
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
        """
        try:
            return cast("Self", _pydt_binary(self, other, False))
        except Exception as error:
            _raise_argument_context(error, "Pydt.__radd__", "arguments", None)

    @overload
    def __sub__(self, other: _dt.datetime | _dt.date | str | np.datetime64) -> _dt.timedelta:
        """Subtract a date, datetime, string, or datetime64, returning a datetime.timedelta.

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
        ValueError
            other is NaT, or a recognized date string has invalid date fields
            or an out-of-range year.
        OverflowError
            The difference exceeds datetime.timedelta's supported range.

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
    def __sub__(self, other: _dt.timedelta | Delta | relativedelta | np.timedelta64) -> Self:
        """Subtract a duration or calendar adjustment, returning the same Pydt subclass.

        Direct calls handle datetime.timedelta, dateutil.relativedelta
        (delegated to dateutil), and NumPy timedelta64. Passing a Delta
        directly to __sub__ returns NotImplemented; the self - delta expression
        then delegates to Delta.__rsub__, which returns the same Pydt subclass
        (raising ValueError if the resulting year is outside 1..9999).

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
            other has an unsupported type (in a subtraction expression) or an
            unsupported NumPy timedelta64 unit.
        ValueError
            other is NumPy NaT, or a Delta expression produces a year outside
            1..9999.
        OverflowError
            A timedelta, timedelta64, or relativedelta shift exceeds years
            1..9999.
        """
        ...

    def __sub__(
        self,
        other: _dt.datetime | _dt.date | str | np.datetime64 | _dt.timedelta | Delta | relativedelta | np.timedelta64,
    ) -> _dt.timedelta | Self | NotImplementedType:
        """Subtract a date/datetime/string (returning timedelta) or a duration (returning Pydt).

        Subtracting a datetime follows Python's datetime rules (same tzinfo
        object subtracts wall-clock fields; different tzinfo objects subtract
        UTC instants; pandas Timestamp rounds once to microseconds). String
        operands preserve timezones when parsed; strings with no recognizable
        date/time fields and direct Delta arguments return NotImplemented (the
        self - delta expression delegates to Delta.__rsub__, while self - text
        raises TypeError when no date/time is found).

        Parameters
        ----------
        other : datetime | date | str | numpy.datetime64 | timedelta | Delta | relativedelta | numpy.timedelta64
            Right-hand date/datetime/text (returns datetime.timedelta) or
            duration/calendar adjustment (returns the same Pydt subclass).

        Returns
        -------
        timedelta | Pydt | NotImplemented
            Signed timedelta for date operands, shifted Pydt for duration
            operands, or NotImplemented for direct Delta calls, unrecognizable
            strings, or unsupported types.

        Examples
        --------
        >>> from rstimes import Pydt
        >>> (Pydt(2024, 1, 2) - Pydt(2024, 1, 1)).days
        1
        """
        try:
            return cast("_dt.timedelta | Self | NotImplementedType", _pydt_binary(self, other, True))
        except Exception as error:
            _raise_argument_context(error, "Pydt.__sub__", "arguments", None)

    def is_past(self) -> bool:
        """Return whether this value is before the current instant.

        Values with a UTC offset are compared as real instants, including repeated
        local times during a clock change. Values with no effective UTC offset
        use the local naive clock. A value equal to now returns False.

        Returns
        -------
        bool
            True if this value is strictly before now; otherwise False.
        """
        try:
            return _pydt_compare_now(self, datetime.now, False)
        except Exception as error:
            _raise_argument_context(error, "Pydt.is_past", "arguments", None)

    def is_future(self) -> bool:
        """Return whether this value is after the current instant.

        Values with a UTC offset are compared as real instants, including repeated
        local times during a clock change. Values with no effective UTC offset
        use the local naive clock. A value equal to now returns False.

        Returns
        -------
        bool
            True if this value is strictly after now; otherwise False.
        """
        try:
            return _pydt_compare_now(self, datetime.now, True)
        except Exception as error:
            _raise_argument_context(error, "Pydt.is_future", "arguments", None)

    def __repr__(self) -> str:
        """Return this class name and its date, clock, timezone and fold fields.

        Returns
        -------
        str
            A diagnostic representation; timezone representation uses the
            timezone object's own protocol and preserves its exceptions.
        """
        try:
            values = _pydt_repr_fields(self)
            zone = _pydt_stored_timezone(self)
            if zone is not None:
                try:
                    values += f", tzinfo={zone!r}"
                except Exception as error:
                    raise _external_error(error)
            if datetime.fold.__get__(self):
                values += ", fold=1"
            return f"{type(self).__name__}({values})"
        except Exception as error:
            _raise_argument_context(error, "Pydt.__repr__", "arguments", None)

    def strftime(self, format: str) -> str:
        """Format with standard strftime directives plus %.0f through %.9f fractional seconds.

        %f emits six microsecond digits. %.1f through %.9f emit a decimal dot
        followed by that many fractional digits (truncating below 6 or
        zero-padding beyond 6); %.0f emits nothing.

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
        try:
            ordinary = (type(self) is Pydt and Pydt.timetuple is _DEFAULT_TIMETUPLE
                        and "timetuple" not in self.__dict__)
            return _pydt_strftime(self, format, ordinary)
        except Exception as error:
            _raise_argument_context(error, "Pydt.strftime", "format", format)

    def __format__(self, fmt: str) -> str:
        """Format this Pydt using an empty specification (isoformat) or a strftime format.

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
        """
        try:
            kind = type(fmt)
            if kind is str:
                empty = not fmt
            elif issubclass(kind, str):
                empty = str.__len__(fmt) == 0
            else:
                raise _own_error(TypeError("must be str"), "fmt", fmt)
            try:
                return self.isoformat(" ") if empty else self.strftime(fmt)
            except Exception as error:
                raise _external_error(error)
        except Exception as error:
            _raise_argument_context(error, "Pydt.__format__", "fmt", fmt)

    def __reduce_ex__(self, protocol: SupportsIndex) -> str | tuple[object, ...]:
        """Return the pickle reconstruction recipe for the requested protocol.

        Saves the 7 date/clock fields, timezone, and fold separately from any
        subclass attributes. Only unpickle data from trusted sources; legacy
        Cython Pydt pickle payloads are not supported.

        Parameters
        ----------
        protocol : int
            Pickle protocol version requested by the caller.

        Returns
        -------
        str | tuple[object, ...]
            Pickle reconstruction tuple preserving date fields, timezone, fold,
            and subclass state.
        """
        try:
            return _state_reduce(self, protocol, _DEFAULT_PYDT_REDUCE)
        except Exception as error:
            _raise_argument_context(error, "Pydt.__reduce_ex__", "protocol", protocol)

    def __reduce__(self) -> str | tuple[object, ...]:
        """Return the versioned pickle reconstruction recipe for this Pydt.

        Returns
        -------
        str | tuple[object, ...]
            Pickle reconstruction tuple. Only unpickle data from trusted
            sources.
        """
        try:
            return _pydt_reduce(self, _restore_pydt)
        except Exception as error:
            _raise_argument_context(error, "Pydt.__reduce__", "arguments", None)

    def __setstate__(
        self,
        state: dict[str, object] | tuple[dict[str, object] | None, dict[str, object] | None] | None,
    ) -> None:
        """Restore subclass __dict__ and slot attributes without modifying date fields.

        Parameters
        ----------
        state : dict[str, object] | tuple[dict[str, object] | None, dict[str, object] | None] | None
            None, an attribute dictionary, or a (dict_state, slot_state) pair.

        Returns
        -------
        None
            Updates subclass attributes in place; the immutable date and clock
            fields are unchanged.
        """
        try:
            _apply_state(self, state)
        except Exception as error:
            _raise_argument_context(error, "Pydt.__setstate__", "arguments", None)

    if TYPE_CHECKING:
        # These methods and properties use inherited or native descriptors.
        def isoweekday(self) -> int:
            """Return the ISO weekday (1=Monday through 7=Sunday).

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

            Returns
            -------
            int
                Weekday integer from 0 (Monday) through 6 (Sunday).
            """
            ...


public_method_names(__name__, "Pydt", _CalendarMethods)
_DEFAULT_PYDT_NEW = Pydt.__new__
_DEFAULT_PYDT_REDUCE = Pydt.__reduce__
_pydt_register(Pydt, _timezone)

_DEFAULT_TIMETUPLE = Pydt.timetuple


class _FormatZone(_dt.tzinfo):
    """Route datetime's lazy zone queries to the original receiver."""

    def __init__(self, zone: _dt.tzinfo, source: datetime) -> None:
        self.zone = zone
        self.source = source

    def utcoffset(self, dt: datetime | None) -> _dt.timedelta | None:
        return self.zone.utcoffset(self.source)

    def tzname(self, dt: datetime | None) -> str | None:
        return self.zone.tzname(self.source)


class _FormatCarrier(datetime):
    """Supply the same calendar tuple that was used to expand bare years."""

    calendar_tuple: _struct_time

    def timetuple(self) -> _struct_time:
        return self.calendar_tuple


def _format_tuple(value: datetime, calendar_tuple: _struct_time, fmt: str) -> str:
    zone = _pydt_stored_timezone(value)
    proxy = None if zone is None else _FormatZone(zone, value)
    carrier = _FormatCarrier(2000, 1, 1, tzinfo=proxy)
    carrier.calendar_tuple = calendar_tuple
    return carrier.strftime(fmt)
