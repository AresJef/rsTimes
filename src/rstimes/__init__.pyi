"""Parse, shift, and inspect dates and timestamps across Python, pandas, and Polars.

Pydt extends datetime.datetime with calendar, boundary, and timezone helpers.
Delta applies calendar and clock adjustments to Python dates, datetimes, and
rsTimes columns. Configs and the parse* functions read date text, objects, and
standalone numbers. to_unix_ms and from_unix_ms convert between aware datetimes
and integer Unix milliseconds without consulting the host local timezone.

Raises
------
ImportError
    Accessing Pddt requires pandas. Accessing Pldt requires Polars.
"""
from .pydt import Pydt as Pydt
from datetime import datetime
from typing import SupportsIndex
from .delta import Delta as Delta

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
    ...

def from_unix_ms(value: SupportsIndex) -> datetime:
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
    ...
from .parser import Configs as Configs, parse_str as parse_str, parse as parse
from .pddt import Pddt as Pddt
from .pldt import Pldt as Pldt
from .parser import parse_to_epoch as parse_to_epoch
from .parser import parse_to_integer as parse_to_integer, parse_to_float as parse_to_float
