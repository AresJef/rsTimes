# Known issues and external protocol limits

This page records timezone, copy/reduction, callback-exception, and unit-conversion boundaries in rsTimes `1.2.0`.

## Custom `ZoneInfo` subclasses cannot be Polars target timezones (RV03)

Because a Polars `Datetime` dtype only stores standard IANA names, `UTC`, or supported fixed offsets, passing a `ZoneInfo` subclass or custom `tzinfo` as a target `tz` raises `ValueError` instead of silently dropping the subclass offset (RV03):

(compat-reject-custom-date-target)=
```python
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from rstimes import Pldt

class BusinessZone(ZoneInfo):
    def utcoffset(self, value):
        return timedelta(hours=2)

zone = BusinessZone("UTC")
try:
    Pldt([datetime(2024, 1, 1, 12)], tz=zone)
except ValueError as error:
    print(type(error).__name__)
```

**Output**

```text
ValueError
```

An aware *source* datetime using a custom `ZoneInfo` subclass still supplies its real `utcoffset` when converted into a standard target zone; see {ref}`converting an aware business-zone source <pldt-business-zone-as-source>`.

## Subclass copy and reduction protocols are respected (RV04)

`Pddt.copy()` and `Pldt.copy()` delegate to a subclass's active copy or reduction protocol rather than bypassing it (RV04):

(compat-copy-business-reduction)=
```python
from rstimes import Pddt

class EventIndex(Pddt):
    __copy__ = None
    __deepcopy__ = None
    __reduce_ex__ = None

    def __reduce__(self):
        return str, ("application copy",)

events = EventIndex([0], unit="us")
print(events.copy())
```

**Output**

```text
application copy
```

See [Pddt interop and state](../guides/pddt-timezones-interop.md) and [Pldt interop and state](../guides/pldt-interop-state.md) for standard shallow/deep copy and pickle behavior.

## Original callback and `__index__` exceptions propagate untouched (RV05)

Exceptions raised inside user-defined integer index protocols, constructors, or timezone callbacks propagate with their original object identity and type intact (RV05):

(compat-preserve-index-exception)=
```python
from rstimes import Delta

class ProjectInputError(Exception):
    pass

original = ProjectInputError("invalid application input")

class Count:
    def __index__(self):
        raise original

try:
    Delta(days=Count())
except ProjectInputError as caught:
    print(caught is original)
```

**Output**

```text
True
```

See [errors and exception protocols](../api/errors.md) for domain vs callback error rules.

## Calling `ZoneInfo.fromutc(...)` directly on a `Pydt`

`Pydt.tz_convert()` and `Pydt.astimezone()` preserve the exact UTC instant across fall-back overlaps. Calling the standard library's `ZoneInfo.fromutc(value)` directly on a `Pydt` runs external stdlib code that may pick the opposite occurrence during a repeated hour; pass a plain `datetime.datetime` carrying the same fields, timezone, and `fold` when calling external timezone APIs directly (see [Pydt timezones](../guides/pydt-timezones-interop.md)).

## Recovering from an inexact Polars `as_unit` conversion

With `round_ok=False`, `Pldt.as_unit()` and `Series.pldt.as_unit()` report the zero-based index of the first row that cannot be represented exactly in the requested `unit`:

(pldt-recover-inexact-eager-unit)=
```python
import polars as pl
import rstimes.pldt

event = pl.Series("event", [1000, -1500, None], dtype=pl.Datetime("ns"))
try:
    event.pldt.as_unit("us", round_ok=False)
except ValueError as error:
    diagnostic = str(error)
    print(diagnostic)

rounded = event.pldt.as_unit("us", round_ok=True)
print(rounded.to_physical().to_list())
```

**Output**

```text
Series.pldt.as_unit(): data[1]: precision cannot be preserved in 'us'; keep the source unit or pass round_ok=True to round toward the earlier tick
[1, -2, None]
```

Keep the source `unit` to retain full precision, or pass `round_ok=True` (the default) when flooring toward the earlier tick is acceptable. If `as_unit` raises `OverflowError`, the timestamp exceeds signed 64-bit capacity even with rounding; keep a coarser unit. For lazy expressions, see {ref}`converting a column's unit inside a query <pldt-expr-as-unit>`.
