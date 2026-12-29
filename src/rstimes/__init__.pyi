"""Pick Pydt for single dates, Delta for shifts, parse functions for inputs, or lazy Pddt/Pldt for columns.

Importing rstimes loads only the core tools; Pddt (pandas) and Pldt (Polars)
are imported lazily on first access, so neither optional package is required
to use the root package.

Choose an entry point by the input or object you hold:

- Single Python datetime with calendar, boundary, and timezone helpers: Pydt.
- Calendar or clock shift applied to dates, datetimes, or columns: Delta.
- Date or datetime text: parse_str (returns datetime.datetime, a chosen
  subclass, or a custom callback result).
- Mixed scalar inputs (date text, date, datetime, epoch seconds, or
  numpy.datetime64): parse (returns datetime.datetime, a chosen subclass,
  or a custom callback result).
- Integer epoch ticks with no 1..9999 year limit: parse_to_epoch (returns int
  in s, ms, us, or ns).
- Aware datetime <-> integer Unix milliseconds in UTC: to_unix_ms and
  from_unix_ms.
- Standalone numeric strings (with optional digit grouping, not dates):
  parse_to_integer and parse_to_float (see docs/NumericParsing.md).
- Custom parser vocabulary, timezone aliases, and date order: Configs.
- Pandas DatetimeIndex or Polars Series/Expr columns: Pddt or Pldt.
- Library exception and warning classes: import from rstimes.errors.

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

    Computes whole UTC milliseconds using exact integer arithmetic without
    consulting the host local timezone. Any sub-millisecond remainder is
    floored toward negative infinity, so one microsecond before the Unix epoch
    (1969-12-31T23:59:59.999999Z) returns -1 rather than 0.

    Parameters
    ----------
    value : datetime
        Timezone-aware datetime (including Pydt and other datetime subclasses).
        Naive datetimes raise ValueError.

    Returns
    -------
    int
        Whole milliseconds since 1970-01-01T00:00:00Z, floored toward negative
        infinity when value has a sub-millisecond remainder.

    Raises
    ------
    TypeError
        value is not a datetime instance.
    ValueError
        value is timezone-naive.
    OverflowError
        Converting value to UTC exceeds Python's supported 1..9999 year range.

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

    Accepts any Python int or object implementing the integer index protocol
    (__index__), reading __index__ at most once. Negative values represent
    instants before 1970-01-01T00:00:00Z. Valid values span
    -62135596800000 through 253402300799999 inclusive (UTC years 1..9999).

    Parameters
    ----------
    value : int or integer index
        Whole milliseconds since 1970-01-01T00:00:00Z. Accepts Python int and
        other objects implementing __index__ (read once). Booleans, floats
        (including 1.0), strings, and binary buffers are rejected.

    Returns
    -------
    datetime
        A standard-library datetime with datetime.timezone.utc attached.

    Raises
    ------
    TypeError
        value is a bool, a float, or does not implement __index__.
    OverflowError
        value falls outside Python's supported datetime range (UTC years 1..9999).

    Examples
    --------
    >>> from rstimes import from_unix_ms, to_unix_ms
    >>> from_unix_ms(0).isoformat()
    '1970-01-01T00:00:00+00:00'
    >>> from_unix_ms(-1).isoformat()
    '1969-12-31T23:59:59.999000+00:00'
    >>> to_unix_ms(from_unix_ms(-1))
    -1
    """
    ...
from .parser import Configs as Configs, parse_str as parse_str, parse as parse
from .pddt import Pddt as Pddt
from .pldt import Pldt as Pldt
from .parser import parse_to_epoch as parse_to_epoch
from .parser import parse_to_integer as parse_to_integer, parse_to_float as parse_to_float
