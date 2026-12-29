# Known issues and external protocol limits

This page records real protocol limits, timezone and encoding boundaries, and host-ecosystem constraints in `rsTimes 2.0.0`.

## Custom `ZoneInfo` subclasses cannot be Polars target timezones

Because a Polars `Datetime` dtype only stores standard IANA names, `UTC`, or supported fixed offsets, passing a `ZoneInfo` subclass, a `ZoneInfo.from_file()` instance, or a custom `tzinfo` as a target `tz` raises `ValueError` instead of silently dropping the custom offset rules:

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

An aware *source* datetime using a custom `ZoneInfo` subclass still supplies its real `utcoffset` when converted into a standard target zone; see {ref}`converting an aware business-zone source <pldt-business-zone-as-source>`. Timezone lookup keys are also bounded to **128 UTF-8 bytes** total (including `/`) and **64 UTF-8 bytes per segment**, rejecting path traversal and reserved device names with `ValueError`.

## Unpaired surrogates in Polars `strftime("\ud800")`

Passing a format string containing an unpaired UTF-16 surrogate (such as `"\ud800"`) behaves differently between eager and expression Polars APIs:

- **Eager `Pldt.strftime("\ud800")` and `Series.pldt.strftime("\ud800")`**: raise `UnicodeEncodeError` directly (`__cause__` is `None`) when formatting produces at least one non-null string. Empty or all-null inputs (`[]` or `[None]`) return without evaluating that format literal.
- **Lazy `Expr.pldt.strftime("\ud800")`**: raises `ValueError` (`__cause__` is `None`) immediately at expression creation regardless of row contents.

Always pass a valid UTF-8 format string across both eager and expression pipelines. For other string arguments that require UTF-8 encoding (such as units, selectors, and locale strings), `rsTimes` converts `UnicodeEncodeError` into `ValueError` while preserving `__cause__` (see [Errors and exception protocols](../api/errors.md)).

## DST arithmetic: local wall clock (`+ Delta`) vs elapsed UTC (`+ datetime.timedelta`)

On aware `Pddt` and `Pldt` columns carrying a regional DST timezone:

- **`+ Delta(...)` / `- Delta(...)`** shifts **local calendar and wall-clock fields** across DST transitions (preserving the wall-clock hour when adding days or months).
- **`+ datetime.timedelta(...)` / `- datetime.timedelta(...)`** shifts **elapsed UTC instant time** (a 24-hour `timedelta` across a spring-forward transition lands one wall-clock hour later).

On scalar `Pydt` (matching Python's `datetime.datetime`), both `+ Delta(...)` and `+ datetime.timedelta(...)` shift local wall-clock fields; convert to UTC first, apply `timedelta`, and convert back when elapsed instant arithmetic is required.

## Polars `Expr.pldt` planning and execution `ComputeError`

Inside Polars `Expr.pldt` pipelines, only expression-creation option, format, and oversized static integer checks raise ordinary Python exceptions (`TypeError`, `ValueError`, or `OverflowError`—for example, `pl.col("event").pldt.fsp(2**100)` raises `OverflowError` at creation). Query planning (`LazyFrame.collect_schema()`) and execution (`DataFrame.select()` / `LazyFrame.collect()`) surface failures as `polars.exceptions.ComputeError` prefixed `Expr.pldt.<method>:` (without parentheses). Execution diagnostics report **batch-local item positions** rather than guaranteed original source row numbers, and `except ParseError:` will not catch bad date text inside `Expr.pldt` (catch `polars.exceptions.ComputeError` or use eager `Series.pldt` / `Pldt` when you need `ParseError`).

## Free-threaded, optional-dependency, and timezone data boundaries

- **Free-threaded Python (`3.14t` / `3.15t`)**: requires the exact `cp314t`/`cp315t` wheel plus free-threaded-compatible optional dependencies (pandas / upstream Polars). Importing any non-free-threaded native extension silently re-enables the GIL; always verify `sys._is_gil_enabled() is False` at startup, after import, and after real calculations (see [Free-threaded Python](free-threaded.md)).
- **Optional dependencies and Windows timezone data**: `pandas`, `polars`, `python-dateutil`, and `pyarrow` are loaded lazily on first use; Windows requires `tzdata>=2026.5` for IANA timezone resolution.
- **Calling `ZoneInfo.fromutc(...)` directly on a `Pydt`**: `Pydt.tz_convert()` and `Pydt.astimezone()` preserve the exact UTC instant across fall-back overlaps. Calling the standard library's `ZoneInfo.fromutc(value)` directly on a `Pydt` runs external stdlib code that may pick the opposite occurrence during a repeated hour; pass a plain `datetime.datetime` carrying the same fields, timezone, and `fold` when calling external timezone APIs directly (see [Pydt timezones](../guides/pydt-timezones-interop.md)).

## Subclass copy and reduction protocols are respected

`Pddt.copy()` and `Pldt.copy()` delegate to a subclass's active copy or reduction protocol rather than bypassing it:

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

## Original callback and `__index__` exceptions propagate untouched

Exceptions raised inside user-defined integer index protocols, constructors, or timezone callbacks propagate with their original object identity and type intact:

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
