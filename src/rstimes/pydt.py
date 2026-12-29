"""Work with single microsecond-precision datetimes using Pydt calendar, boundary, and timezone helpers."""

from __future__ import annotations

import datetime as _dt
from datetime import datetime, date as _date, time as _time, timezone
from time import struct_time as _struct_time
from types import MethodType as _MethodType
from typing import Self, SupportsIndex, cast
from zoneinfo import ZoneInfo, available_timezones
import numpy as np

from ._native import (
    Configs,
    _PydtBase, parse as _parse,
    _pydt_compare_now, _pydt_create, _pydt_replace,
    _pydt_calendar_date, _pydt_clock, _pydt_combine, _pydt_copy_date, _pydt_copy_fold,
    _pydt_day_of_year, _pydt_days_in_month, _pydt_is_leap_year,
    _pydt_is_local, _pydt_normalize, _pydt_stored_timezone,
    _pydt_reduce, _pydt_register, _pydt_repr_fields, _pydt_strptime,
)
from .errors import _raise_argument_context, _own_error, _external_error

from ._core.formatting import prepare_format as _prepare_format
from ._core.protocol import apply_pydt_state as _apply_state, reduce_ex as _state_reduce
from ._core.localization import local_timezone as _local_timezone, resolve_timezone as _timezone

type DatetimeLike = str | _dt.date | _dt.datetime | int | float | np.datetime64

__all__ = ["Pydt"]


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


class Pydt(_PydtBase):
    """Immutable datetime.datetime subclass with calendar, boundary, and timezone methods."""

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
        """Allocate and validate a new Pydt (or subclass) instance."""
        try:
            zone = None if tzinfo is None else _timezone(tzinfo, 'tzinfo')
            return _pydt_create(cls, year, month, day, hour, minute, second, microsecond, zone, fold)
        except Exception as error:
            _raise_argument_context(error, 'Pydt', 'arguments', None)

    @classmethod
    def today(cls):
        """Return the current local date and time as a naive Pydt."""
        try:
            return cls.now()
        except Exception as error:
            _raise_argument_context(error, 'Pydt.today', 'arguments', None)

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
        """Return a new Pydt with selected fields replaced, or self if nothing changes."""
        try:
            return _pydt_replace(self, year, month, day, hour, minute, second, microsecond, tzinfo, fold, _UNSET, None if type(self) is Pydt else _timezone)
        except Exception as error:
            _raise_argument_context(error, 'Pydt.replace', 'arguments', None)

    def __replace__(self, **changes):
        """Support copy.replace(value, **changes) using replace() rules, returning self if unchanged."""
        replace = None
        try:
            replace = self.replace
            return replace(**changes)
        except Exception as error:
            # Inspect the actual binding once lookup or invocation has failed.
            # A business override can re-raise a previously caught library error.
            if not (type(replace) is _MethodType
                    and replace.__self__ is self and replace.__func__ is _DEFAULT_PYDT_REPLACE):
                _external_error(error)
            _raise_argument_context(error, 'Pydt.__replace__', 'arguments', None)

    @classmethod
    def strptime(cls, dtstr, fmt, *, cfg=None):
        """Parse text using an explicit strptime format string into this Pydt class."""
        try:
            if cfg is not None and not issubclass(type(cfg), Configs):
                raise _own_error(TypeError("must be a Configs instance or None"), "cfg", cfg)
            return _pydt_strptime(cls, dtstr, _prepare_format(fmt), cfg)
        except Exception as error:
            _raise_argument_context(error, 'Pydt.strptime', 'arguments', None)

    isoweekday = datetime.isoweekday
    weekday = datetime.weekday
    is_leap_year = property(_pydt_is_leap_year, doc='Whether the Gregorian calendar year has February 29.')
    day_of_year = property(_pydt_day_of_year, doc='Day of the year as an integer from 1 through 365, or 366 in a leap year.')
    days_in_month = property(_pydt_days_in_month, doc='The length of this calendar month in days, from 28 through 31.')

    @property
    def tz_available(self):
        """Set of timezone keys available to the system's ZoneInfo database."""
        try:
            return available_timezones()
        except Exception as error:
            _raise_argument_context(error, 'Pydt.tz_available', 'arguments', None)

    def is_local(self):
        """Return True if this Pydt uses the process-local timezone."""
        try:
            return _pydt_is_local(self, _local_timezone)
        except Exception as error:
            _raise_argument_context(error, 'Pydt.is_local', 'arguments', None)

    def is_past(self):
        """Return True if this Pydt is strictly before the current instant."""
        try:
            return _pydt_compare_now(self, datetime.now, False)
        except Exception as error:
            _raise_argument_context(error, 'Pydt.is_past', 'arguments', None)

    def is_future(self):
        """Return True if this Pydt is strictly after the current instant."""
        try:
            return _pydt_compare_now(self, datetime.now, True)
        except Exception as error:
            _raise_argument_context(error, 'Pydt.is_future', 'arguments', None)

    def __repr__(self):
        """Return this class name and its date, clock, timezone, and fold fields."""
        try:
            values = _pydt_repr_fields(self)
            zone = _pydt_stored_timezone(self)
            if zone is not None:
                try:
                    values += f', tzinfo={zone!r}'
                except Exception as error:
                    raise _external_error(error)
            if datetime.fold.__get__(self):
                values += ', fold=1'
            return f'{type(self).__name__}({values})'
        except Exception as error:
            _raise_argument_context(error, 'Pydt.__repr__', 'arguments', None)

    def __format__(self, fmt):
        """Format this Pydt as ISO text when fmt is empty, or with strftime otherwise."""
        try:
            kind = type(fmt)
            if kind is str:
                empty = not fmt
            elif issubclass(kind, str):
                empty = str.__len__(fmt) == 0
            else:
                raise _own_error(TypeError('must be str'), 'fmt', fmt)
            try:
                return self.isoformat(' ') if empty else self.strftime(fmt)
            except Exception as error:
                raise _external_error(error)
        except Exception as error:
            _raise_argument_context(error, 'Pydt.__format__', 'fmt', fmt)

    def __reduce_ex__(self, protocol):
        """Return the pickle reconstruction recipe for the requested protocol."""
        try:
            return _state_reduce(self, protocol, _DEFAULT_PYDT_REDUCE)
        except Exception as error:
            _raise_argument_context(error, 'Pydt.__reduce_ex__', 'protocol', protocol)

    def __reduce__(self):
        """Return the versioned pickle reconstruction recipe for this Pydt."""
        try:
            return _pydt_reduce(self, _restore_pydt)
        except Exception as error:
            _raise_argument_context(error, 'Pydt.__reduce__', 'arguments', None)

    def __setstate__(self, state):
        """Restore subclass __dict__ and slot attributes without modifying date fields."""
        try:
            _apply_state(self, state)
        except Exception as error:
            _raise_argument_context(error, 'Pydt.__setstate__', 'arguments', None)


def _combine(cls, date=None, time=None, tz=None):
    """Combine date and clock fields into a Pydt; omitted parts default to today and midnight."""
    try:
        if date is None:
            date = _date.today()
        elif not issubclass(type(date), _date):
            date = _parse(date)
        if time is None:
            if cls is Pydt:
                return _pydt_copy_date(cls, date, _timezone(tz))
            time = _time()
        elif type(time) is datetime or issubclass(type(time), datetime):
            if cls is Pydt:
                if tz is not None:
                    return _pydt_combine(cls, date, time, _timezone(tz))
                result = _pydt_combine(cls, date, time)
                if result is not None:
                    return result
                source = _pydt_stored_timezone(time)
                zone = _timezone(source)
                return _pydt_combine(cls, date, time, zone, zone is not source)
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
            time = _parse(time, default=datetime(1970, 1, 1), ignoretz=False).timetz()
        if cls is Pydt:
            if tz is None:
                result = _pydt_combine(cls, date, time)
                if result is not None:
                    return result
                zone = _timezone(_time.tzinfo.__get__(time))
            else:
                zone = _timezone(tz)
            return _pydt_combine(cls, date, time, zone)
        zone = _timezone(tz if tz is not None else _time.tzinfo.__get__(time))
        year = _date.year.__get__(date)
        if year in (1, 1970, 1972):
            year, month, day = _pydt_calendar_date(date)
        else:
            month, day = (_date.month.__get__(date), _date.day.__get__(date))
        try:
            return cls(year, month, day, _time.hour.__get__(time), _time.minute.__get__(time), _time.second.__get__(time), _time.microsecond.__get__(time), zone, fold=_time.fold.__get__(time))
        except Exception as error:
            raise _external_error(error)
    except Exception as error:
        _raise_argument_context(error, 'Pydt.combine', 'arguments', None)

# Pydt accepts tz where datetime.combine accepts tzinfo. Bind the
# classmethod at runtime and keep the public signature in pydt.pyi.
_combine.__name__ = "combine"
_combine.__qualname__ = "Pydt.combine"
_combine.__code__ = _combine.__code__.replace(co_name="combine", co_qualname="Pydt.combine")
setattr(Pydt, "combine", classmethod(_combine))
del _combine

_DEFAULT_PYDT_NEW = Pydt.__new__
_DEFAULT_PYDT_REPLACE = Pydt.replace
_DEFAULT_PYDT_REDUCE = Pydt.__reduce__
_pydt_register(Pydt, _timezone)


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
