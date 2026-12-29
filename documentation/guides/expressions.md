# Build and run Polars date expressions

Import `rstimes.pldt` (after installing `"rsTimes[polars]"`) to register the `.pldt` namespace on Polars expressions (`pl.Expr`). Each `.pldt` call builds an ordinary Polars `Expr` backed by a native Rust plugin that freezes configuration at creation and executes on typed buffers with zero Python interaction on worker threads.

Use `Expr.pldt` inside Polars `DataFrame` / `LazyFrame` queries (`select`, `with_columns`, `group_by`, `.over(...)`); use eager [`Pldt` or `Series.pldt`](pldt.md) when you already hold a single `Series` and want direct Python exceptions (`ParseError`, `ValueError`, `TypeError`, `OverflowError`) or Python object / metadata exports (`datetime()`, `timetz`, `tzinfo`, `tz_available`, `is_utc()`, `is_local()`).

---

## Parse a text column in a lazy query

(getting-started-polars-parse-null)=
```python
import polars as pl
import rstimes.pldt

dates = ["2024-02-29", None]
events = pl.DataFrame({"date": dates})
source = pl.col("date")
parsed = source.pldt.parse(unit="us")
query = events.lazy().select(parsed)
result = query.collect()
column = result["date"]
print(column.dt.date().to_list())
```

**Output**

```text
[datetime.date(2024, 2, 29), None]
```

The same expression runs in eager `frame.select(expr)` and lazy `frame.lazy().select(expr).collect()`:

(expr-parse-native-query)=
```python
import polars as pl
import rstimes.pldt

frame = pl.DataFrame({"raw": ["1970-01-01T00:00:00.000000123", None]})
expr = pl.col("raw").pldt.parse(unit="ns").alias("event")
eager = frame.select(expr)
lazy = frame.lazy().select(expr).collect()
print(eager["event"].to_physical().to_list())
print(lazy["event"].to_physical().to_list())
```

**Output**

```text
[123, None]
[123, None]
```

When parsing aware text inside an expression, specify both `unit` and target `tz` so the output dtype is fixed at planning time:

(expr-parse-aware-text-utc)=
```python
import polars as pl
import rstimes.pldt

frame = pl.DataFrame({"raw": ["1970-01-01T05:30:00+05:30", None]})
expr = pl.col("raw").pldt.parse(unit="ns", tz="UTC").alias("event")
print(frame.lazy().select(expr).collect()["event"].to_physical().to_list())
```

**Output**

```text
[0, None]
```

---

## Understand the three validation stages

Because Polars separates expression creation, schema planning, and query evaluation, errors surface at three distinct stages:

1. **Expression creation (Python)**: invalid static options—such as an unknown `unit`, a `bool` in a numeric parameter, an invalid `ambiguous`/`nonexistent` policy, invalid `Configs`/`Delta` values, invalid or conflicting `strptime` format directives (for example, `"%G"` without `"%V"` or `"%G"` combined with `"%j"`), or unpaired surrogates in `strftime("\ud800")`—raise ordinary Python `TypeError`, `ValueError`, or `OverflowError` immediately, before any rows are read.
2. **Schema planning (`collect_schema()`)**: unsupported input column dtypes (such as `Boolean` on numeric factories or non-`Datetime` columns on `Datetime`-only transforms), invalid timezone state transitions (`tz_convert` on naive or `tz_localize(zone)` on already-aware columns), or missing required `unit` arguments raise `polars.exceptions.ComputeError` prefixed with `Expr.pldt.<method>:` (without parentheses)—for example, `parse()` on `String` input without `unit`, `combine()` with `Time`, `Datetime("ns")`, `String`, or float clocks without `unit`, or `fromseconds()`/`fromtimestamp()`/`utcfromtimestamp()` on a floating-point column when `unit` is omitted.
3. **Query evaluation (`select()` / `collect()`)**: row-level failures raise `polars.exceptions.ComputeError` prefixed with `Expr.pldt.<method>:` and report the **batch-local item position** inside the evaluated chunk (which may differ from the original source row number after filtering or chunking). Because Polars wraps plugin execution errors in `ComputeError`, **`except ParseError:` will not catch malformed date text inside `Expr.pldt`**—catch `polars.exceptions.ComputeError` (or `polars.exceptions.PolarsError`) instead. Execution failures include:
   - malformed text in `parse()`, `fromisoformat()`, or `strptime()`;
   - non-`NaN` floating-point ticks (such as `1.0`, `1.5`, or `±inf`) in `parse()`—in `parse()`, `float("nan")` becomes `null` while any non-`NaN` float raises `ComputeError` (use `fromseconds(unit=...)` for floating-point seconds);
   - `String` values passed to `fromseconds()`, `fromtimestamp()`, or `utcfromtimestamp()`, or floating-point seconds that cannot fit the chosen `unit` without loss (for example, `1.0001` with `unit="ms"`, whereas `1.5` with `unit="us"` succeeds and yields `1500000` ticks);
   - `String` or non-`NaN` floating-point values (such as `1.0` or `1.5`) in the integer-only factories (`fromordinal`, `fromisocalendar`, `fromdayofyear`, `frommicroseconds`), which pass schema planning and fail at evaluation with `ComputeError` (whereas `float("nan")` in a floating-point column evaluates to `null`);
   - inexact unit precision, timezone gaps/ambiguities, regional timezone range limits, or signed 64-bit overflow.

(expr-report-invalid-row)=
```python
import polars as pl
import rstimes.pldt

frame = pl.DataFrame({"raw": ["2024-02-29", "2024-02-30"]})
expr = pl.col("raw").pldt.parse(unit="us", strict=True)
try:
    frame.lazy().select(expr).collect()
except pl.exceptions.PolarsError as error:
    print(type(error).__name__)
```

**Output**

```text
ComputeError
```

Set `strict=True` to reject out-of-range calendar fields (default parsing fits recognized fields to valid bounds). Inspect schemas with `frame.lazy().select(expr).collect_schema()` before running `collect()` to catch dtype or missing-`unit` issues early.

---

## Choose a factory by input column role

(expr-factory-input-roles)=
| Factory | Input role & unit rules |
| --- | --- |
| `parse` | General text, native `Date`/`Datetime`, or bare integer ticks (`float("nan")` → `null`; non-`NaN` floats such as `1.0` fail at execution with `ComputeError`). Requires explicit `unit` for `String` columns and explicit `tz` for aware text. |
| `fromseconds`, `frommicroseconds` | Wall-clock epoch coordinates with optional target `tz`. `fromseconds` accepts integers and floats (supply `unit` for float columns; `String` fails at execution); `frommicroseconds` requires whole integers (`float("nan")` evaluates to `null`, while non-`NaN` floats like `1.0` fail at execution). |
| `fromtimestamp`, `utcfromtimestamp` | POSIX seconds as instants (supply `unit` for float columns; exact fractional seconds such as `1.5` at `unit="us"` succeed; `String` fails at execution). |
| `fromdate` | Native Polars `Date` or `Datetime` columns, or an untyped all-null `pl.Null` column (midnight on the calendar date; drops any source timezone; `Date` and `pl.Null` default to `Datetime("ms")` when `unit` is omitted). |
| `fromdatetime` | Native Polars `Datetime` columns, or an untyped all-null `pl.Null` column (defaulting to `Datetime("ms")` when `unit` is omitted); passing an explicit `Date` column fails `collect_schema()` with `ComputeError`. Omitting `tz` preserves source instants; `fromdatetime(tz=...)` reinterprets source wall clocks in `tz`. |
| `fromordinal`, `fromisocalendar`, `fromdayofyear` | Integer calendar coordinates (default `unit="us"`; `float("nan")` evaluates to `null`, while non-`NaN` floats and strings fail at execution). |
| `fromisoformat`, `strptime` | Strict ISO text (requires explicit `unit` for `String` columns, while an untyped `Null` column defaults to `Datetime("ms")` when `unit` is omitted) or custom format text (`strptime` compiles the format at creation and requires explicit `unit` for `%f`). |
| `combine` | Calendar date column combined with a clock literal or column. |

Eager-only factories (`fromdatetime64`, `date_range`, `now`, `today`, `utcnow`) and Python object exports (`datetime()`, `timetz`) belong on [`Pldt`](pldt.md); pass a completed `Pldt` into a query with `pl.lit(...)`.

### Calendar coordinates (`fromdayofyear`, `fromisocalendar`, `fromordinal`)

Calendar-coordinate factories accept native signed or unsigned integer columns (including `UInt128` for representable values) and default to `"us"`. Missing inputs propagate as `null`.

(expr-native-unsigned-calendar)=
```python
import polars as pl
import rstimes.pldt

frame = pl.DataFrame({
    "year": pl.Series([2024, 2023, None], dtype=pl.UInt16),
    "doy": pl.Series([60, 60, None], dtype=pl.UInt8),
    "week": pl.Series([9, 9, None], dtype=pl.UInt8),
    "ordinal": pl.Series([1, 0, None], dtype=pl.UInt8),
})
expr = pl.col("year").pldt.fromdayofyear(pl.col("doy")).alias("event")
iso_expr = pl.col("year").pldt.fromisocalendar(pl.col("week"), 4).alias("iso")
ord_expr = pl.col("ordinal").pldt.fromordinal().alias("ord")
out = frame.lazy().select(expr, iso_expr, ord_expr).collect()
print(out["event"].to_list())
print(out["iso"].to_list())
print(out["ord"].dt.strftime("%Y-%m-%d").to_list())
```

**Output**

```text
[datetime.datetime(2024, 2, 29, 0, 0), datetime.datetime(2023, 3, 1, 0, 0), None]
[datetime.datetime(2024, 2, 29, 0, 0), datetime.datetime(2023, 3, 2, 0, 0), None]
['0001-01-01', '0000-12-31', None]
```

### Formatted text, ISO text, and clock combination

`strptime` compiles the format string at expression creation (raising `ValueError` immediately on invalid or conflicting directives such as `"%G"` without `"%V"`), requires an explicit `unit` when the format contains a fractional directive such as `%f` (literal `%%f` keeps the `"us"` default), and requires an explicit `tz` when parsing a timezone. `fromisoformat` requires an explicit `unit` for `String` columns (omitting `unit` raises `ComputeError` during `collect_schema()`), whereas an untyped `pl.Null` column plans to `Datetime("ms")` when `unit` is omitted.

(expr-strptime-chosen-resolution)=
```python
import polars as pl
import rstimes.pldt

frame = pl.DataFrame({"raw": ["1970-01-01 00:00:00.123456789", None]})
expr = pl.col("raw").pldt.strptime("%Y-%m-%d %H:%M:%S.%f", unit="us").alias("event")
print(frame.select(expr)["event"].to_physical().to_list())
```

**Output**

```text
[123456, None]
```

(reader-expr-iso-text)=
```python
import polars as pl
import rstimes.pldt

raw = pl.Series('event', ['2024-02-29T03:04:05', None])
frame = pl.DataFrame([raw])
expr = pl.col('event').pldt.fromisoformat(unit='us')
print(frame.lazy().select(expr.pldt.isoformat()).collect()['event'].to_list())
```

**Output**

```text
['2024-02-29T03:04:05', None]
```

(reader-expr-combine-clock)=
```python
from datetime import date, time
import polars as pl
import rstimes.pldt

frame = pl.DataFrame({'event': [date(2024, 2, 29), date(2024, 3, 1)]})
expr = pl.col('event').pldt.combine(time(9, 30), unit='us')
print(frame.select(expr.pldt.isoformat())['event'].to_list())
```

**Output**

```text
['2024-02-29T09:30:00', '2024-03-01T09:30:00']
```

### Epoch columns and `fromdatetime` zone reinterpretation

(pldt-expr-fromseconds)=
```python
import polars as pl
import rstimes.pldt

frame = pl.DataFrame({"seconds": [1, None, -1]})
expr = pl.col("seconds").pldt.fromseconds(unit="ms")
dates = frame.select(expr)["seconds"]
print(dates.to_physical().to_list())
```

**Output**

```text
[1000, None, -1000]
```

(pldt-expr-frommicroseconds)=
```python
import polars as pl
import rstimes.pldt
frame = pl.DataFrame([pl.Series('event', [1, None, -1])])
expr = pl.col('event').pldt.frommicroseconds(unit='ns')
dates = frame.select(expr)['event']
print(dates.to_physical().to_list())
```

**Output**

```text
[1000, None, -1000]
```

(pldt-expr-fromtimestamp)=
```python
import polars as pl
import rstimes.pldt
frame = pl.DataFrame([pl.Series('event', [0, None])])
expr = pl.col('event').pldt.fromtimestamp(tz='Asia/Tokyo', unit='us')
dates = frame.select(expr)['event']
print(dates.dt.strftime('%Y-%m-%d %H:%M %z').to_list())
```

**Output**

```text
['1970-01-01 09:00 +0900', None]
```

Passing `tz` to `fromdatetime` reinterprets source wall clocks in that zone. To preserve the original UTC instant and change only the timezone display, **omit `tz`** in `fromdatetime()` and chain `.pldt.tz_convert(...)` (or call `.pldt.tz_convert(...)` directly on an existing aware `Datetime` column):

(reader-expr-datetime-source-zone)=
```python
import polars as pl
import rstimes.pldt

source = pl.Series('event', [0], dtype=pl.Datetime('us', 'UTC'))
frame = pl.DataFrame([source])
original = pl.col('event').pldt.fromdatetime()
new_zone = pl.col('event').pldt.fromdatetime(tz='Asia/Tokyo')
print(frame.select(original.pldt.isoformat())['event'].to_list()[0])
print(frame.select(new_zone.pldt.isoformat())['event'].to_list()[0])
```

**Output**

```text
1970-01-01T00:00:00+00:00
1970-01-01T00:00:00+09:00
```

---

## Grouping, snapshots, and expression serialization

### Broadcast scalar aggregates inside windows and groups

A scalar expression such as `pl.lit(3)` or a group aggregate (`pl.col("days").max()`) broadcasts across its logical group, while a non-scalar column (including `head(1)`) must match the group's row length.

(expr-broadcast-group-offset)=
```python
import polars as pl
import rstimes.pldt

frame = pl.DataFrame({
    "event": pl.Series([0, 0, 0, None], dtype=pl.Datetime("us")),
    "site": ["A", "B", "A", "B"],
    "days": [1, 2, 3, 4],
})
expr = pl.col("event").pldt.add(days=pl.col("days").max()).over("site")
print(frame.lazy().select(expr).collect()["event"].to_physical().to_list())
```

**Output**

```text
[259200000000, 345600000000, 259200000000, None]
```

### Captured configuration snapshots

An expression captures its `Configs` snapshot, prepared `default` date, format specification, and concrete `Delta` rules when created. Later edits to the `Configs` instance affect only new expressions or eager calls:

(expr-freeze-parser-default)=
```python
import polars as pl
from rstimes import Configs
import rstimes.pldt

config = Configs()
frame = pl.DataFrame({"raw": ["12:30", None]})
expr = pl.col("raw").pldt.parse(
    unit="us", cfg=config, default="14 Jan 2024",
).alias("event")
config.set_month({"jan": 8})
print(frame.lazy().select(expr).collect()["event"].to_list())
fresh = frame["raw"].pldt.parse(unit="us", cfg=config, default="14 Jan 2024")
print(fresh.to_list())
```

**Output**

```text
[datetime.datetime(2024, 1, 14, 12, 30), None]
[datetime.datetime(2024, 8, 14, 12, 30), None]
```

### Serialize and restore expressions in the same environment

Polars can serialize and deserialize `.pldt` expressions within a compatible environment where the same `rsTimes` plugin is installed:

(expr-restore-native-query)=
```python
import io

import polars as pl
import rstimes.pldt

frame = pl.DataFrame({
    "event": pl.Series([0, None], dtype=pl.Datetime("ns")),
})
prepared = pl.col("event").pldt.add(nanoseconds=1)
expr = pl.Expr.deserialize(io.BytesIO(prepared.meta.serialize()))
print(frame.select(expr)["event"].to_physical().to_list())
```

**Output**

```text
[1, None]
```

Elementwise expressions support Polars streaming execution; order-sensitive operations (such as `ambiguous="infer"`) evaluate across the full logical sequence within each group.

Next steps:
- [Shift, round, diff, and query in expressions](expressions-operations.md)
- [Handle timezones and outputs in expressions](expressions-timezones-output.md)
