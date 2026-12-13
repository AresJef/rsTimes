"""Parse, shift, and inspect dates and timestamps across Python, pandas, and Polars.

Pydt extends datetime.datetime with calendar, boundary, and timezone helpers.
Delta applies calendar and clock adjustments to Python dates, datetimes, and
rsTimes columns. Configs and the parse* functions read date text, objects, and
standalone numbers. to_unix_ms and from_unix_ms convert between aware datetimes
and integer Unix milliseconds without consulting the host local timezone.
"""

from datetime import datetime, timedelta, timezone
from .pydt import Pydt
from ._core.types import is_integer
from .delta import Delta
from .parser import Configs, parse_str, parse, parse_to_epoch, parse_to_integer, parse_to_float
from .errors import _own_error, _external_error, _raise_argument_context

__all__ = ["Pddt", "Pldt", "Pydt", "Delta", "Configs", "parse_str", "parse", "parse_to_epoch", "parse_to_integer", "parse_to_float", "to_unix_ms", "from_unix_ms"]

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def to_unix_ms(value: datetime) -> int:
    """Convert an aware datetime to integer Unix milliseconds, rounding down.

    Uses exact integer arithmetic in UTC without consulting the host local
    timezone. Any sub-millisecond remainder is floored toward negative
    infinity (for example, one microsecond before 1970-01-01T00:00:00Z
    returns -1, not 0).

    Parameters
    ----------
    value : datetime
        Timezone-aware datetime (including Pydt and other datetime subclasses).

    Returns
    -------
    int
        Whole milliseconds since 1970-01-01T00:00:00Z, floored when value has
        a sub-millisecond remainder.

    Raises
    ------
    TypeError
        value is not a datetime instance.
    ValueError
        value is timezone-naive.
    OverflowError
        Converting value to UTC exceeds Python's supported datetime range.

    Examples
    --------
    >>> from datetime import datetime, timezone
    >>> from rstimes import to_unix_ms
    >>> to_unix_ms(datetime(1970, 1, 1, tzinfo=timezone.utc))
    0
    >>> to_unix_ms(datetime(1969, 12, 31, 23, 59, 59, 999999, tzinfo=timezone.utc))
    -1
    """
    try:
        if not issubclass(type(value), datetime):
            raise _own_error(TypeError("value must be a datetime"))
        try:
            offset = value.utcoffset()
        except Exception as error:
            raise _external_error(error)
        if offset is None:
            raise _own_error(ValueError("value must be timezone-aware"))
        try:
            delta = value.astimezone(timezone.utc) - _EPOCH
            return (delta.days * 86_400 + delta.seconds) * 1_000 + delta.microseconds // 1_000
        except Exception as error:
            raise _external_error(error)
    except Exception as error:
        _raise_argument_context(error, "to_unix_ms", "value", value)


def from_unix_ms(value: int) -> datetime:
    """Convert integer Unix milliseconds to a UTC-aware datetime.

    Negative values represent instants before 1970-01-01T00:00:00Z. Accepted
    values span -62135596800000 through 253402300799999 inclusive (UTC years
    1 through 9999).

    Parameters
    ----------
    value : int
        Integer milliseconds since 1970-01-01T00:00:00Z. Booleans are rejected.

    Returns
    -------
    datetime
        A standard-library datetime with timezone.utc attached.

    Raises
    ------
    TypeError
        value is a bool or not an integer.
    OverflowError
        value falls outside Python's supported datetime range (years 1..9999).

    Examples
    --------
    >>> from rstimes import from_unix_ms, to_unix_ms
    >>> from_unix_ms(0).isoformat()
    '1970-01-01T00:00:00+00:00'
    >>> to_unix_ms(from_unix_ms(-1))
    -1
    """
    try:
        kind = type(value)
        if kind is not int:
            if not is_integer(value):
                raise _own_error(TypeError("value must be an int; bool is not accepted"))
            prepared = int.__index__(value)
        else:
            prepared = value
        try:
            return _EPOCH + timedelta(microseconds=prepared * 1_000)
        except Exception as error:
            raise _external_error(error)
    except Exception as error:
        _raise_argument_context(error, "from_unix_ms", "value", value)


def __getattr__(name):
    if name == "Pldt":
        from .pldt import Pldt
        globals()[name] = Pldt
        return Pldt
    if name == "Pddt":
        from .pddt import Pddt
        globals()[name] = Pddt
        return Pddt
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
