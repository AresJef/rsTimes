# Shift dates and clocks with Delta

Use `Delta` when you need calendar-aware shifts—such as adding one month or pinning the 15th—or exact nanosecond clock adjustments across Python `date`/`datetime`, `Pydt`, `Pddt`, `Pldt`, and `Expr.pldt`. Use Python's `timedelta` for fixed elapsed-duration arithmetic on aware `Pddt`/`Pldt` columns (where `+ timedelta(hours=24)` adds 24 elapsed UTC hours across DST, while `+ Delta(hours=24)` shifts wall-clock time) or for plain microsecond durations on Python `date`/`datetime` (note that on a single aware `datetime` or `Pydt`, adding either `timedelta(hours=24)` or `Delta(hours=24)` keeps Python's wall-clock rule across a same-`tzinfo` DST transition; convert to UTC first for elapsed time).

A `Delta` is immutable and separates two kinds of parameters:

- **Plural parameters** (`years`, `quarters`, `months`, `weeks`, `days`, `hours`, `minutes`, `seconds`, `milliseconds`, `microseconds`, `nanoseconds`) shift a value forward or backward.
- **Singular parameters** (`year`, `month`, `day`, `weekday`, `hour`, `minute`, `second`, `millisecond`, `microsecond`, `nanosecond`) replace specific fields in the result. Leave them as `None` to keep the input's field; pass `0` to set a clock field explicitly to zero.

---

## Shift calendar dates and replace fields

When you add a `Delta` to a date or datetime, `rsTimes` applies changes in a fixed order: **absolute field replacements first, relative amounts second, and `weekday` last**.

(delta-set-day-next-month)=
```python
from datetime import date

from rstimes import Delta

start = date(2024, 1, 31)
result = start + Delta(months=1, day=15)
print(result)
```

**Output**

```text
2024-02-15
```

Without an explicit `day`, moving into a shorter month clamps the day to that month's last day (`date(2024, 1, 31) + Delta(months=1)` gives `2024-02-29`; see [the month-end example](../getting-started/index.md#add-one-month-to-a-billing-date)). Because month-end clamping happens on each date addition, adding two combined months can differ from adding one month twice:

(delta-combined-months-versus-two-moves)=
```python
from datetime import date

from rstimes import Delta

start = date(2024, 1, 31)
month = Delta(months=1)
print(start + (month + month))
print((start + month) + month)
```

**Output**

```text
2024-03-31
2024-03-29
```

`month + month` moves directly to March 31, while `(start + month) + month` stops at February 29 and carries day 29 into March.

Combining two `Delta` values adds or subtracts their relative amounts. Each absolute field merges independently: on `a + b`, a field set on `b` overrides `a`; on `a - b`, a field set on `a` is kept if present.

Relative `years`, `quarters`, and `months` require integers (`int`; `bool` and `float` are rejected). Fixed-duration fields (`weeks` through `nanoseconds`) accept integers and floats (`int | float`); all numeric fields reject `bool`.

---

## Keep nanosecond precision until the target decides

`Delta` stores fixed-duration amounts internally to exact nanoseconds. Integer contributions never lose precision; binary float fractions across `weeks` through `nanoseconds` are combined and rounded once to the nearest nanosecond (ties to even).

What happens to sub-microsecond nanoseconds depends on the target you apply the `Delta` to:

- **Python `datetime` and `Pydt`** round the complete result once to microseconds, with ties to even.
- **Python `date`** computes the exact instant from midnight and selects its calendar day (so `date(2024, 1, 1) - Delta(nanoseconds=1)` returns `2023-12-31`).
- **`pandas.Timestamp`, `Pddt`, `Pldt`, and `Expr.pldt`** preserve nanoseconds without premature rounding.

(delta-round-at-datetime-result)=
```python
from datetime import datetime

from rstimes import Delta

start = datetime(2024, 1, 1, microsecond=1)
result = start + Delta(nanoseconds=500)
print(result.isoformat())
```

**Output**

```text
2024-01-01T00:00:00.000002
```

At `1.5` microseconds—exactly halfway between `1` and `2` microseconds—`datetime` rounds to the even microsecond (`2`).

For sub-second replacements on nanosecond targets, `microsecond` and `nanosecond` are stored independently: setting `microsecond` alone clears any sub-microsecond tail when applied, setting `nanosecond=0` explicitly clears the tail while keeping the microseconds, and leaving both `None` preserves the source tail.

---

## Understand signs, borrowing, `abs()`, and equality

`Delta` normalizes its two relative groups separately:

1. **Calendar group** (`years`, `months`): `months` is always in `0..11`; negative months borrow from `years`.
2. **Fixed-duration group** (`days`, `hours`, `minutes`, `seconds`, `microseconds`, `nanoseconds`): sub-day fields are always non-negative; negative clock amounts borrow from `days`.

Unary `-delta` negates both relative groups and keeps absolute field replacements unchanged. `abs(delta)` makes the calendar group and the fixed-duration group non-negative independently, also keeping absolute fields unchanged.

(delta-sign-and-borrowing)=
```python
from rstimes import Delta

back = Delta(nanoseconds=-1)
print(back.days, back.hours, back.minutes, back.seconds, back.microseconds, back.nanoseconds)
print(-Delta(days=1, day=15))
print(abs(Delta(days=-2, hours=3)))
print(abs(Delta(months=-1, days=2)))
```

**Output**

```text
-1 23 59 59 999999 999
<'Delta' (days=-1, day=15)>
<'Delta' (days=1, hours=21)>
<'Delta' (months=1, days=2)>
```

Because `Delta` normalizes on construction, equivalent fixed amounts compare equal and produce the same hash:

(delta-compare-equal-fixed-values)=
```python
from rstimes import Delta

whole = Delta(microseconds=1)
same = Delta(nanoseconds=1000)
print(whole == same)
```

**Output**

```text
True
```

An empty `Delta()` is falsy (`bool(Delta()) is False`), whereas any nonzero relative field or any explicit absolute setting—including zero, such as `Delta(hour=0)` or `Delta(nanosecond=0)`—makes it truthy. Ordering (`<`, `<=`, `>`, `>=`) is intentionally unsupported and raises `TypeError`, because calendar months have no fixed length without a starting date.

---

## Measure an exact span with `to_timedelta()`

Call `to_timedelta()` with no arguments when a `Delta` has only fixed-duration units (`weeks` through `nanoseconds`). Whenever `years`, `months`, or an absolute replacement is present, pass `start` so `rsTimes` can measure `(start + delta) - start` from a real date:

(delta-span-from-month-start)=
```python
from datetime import date

from rstimes import Delta

span = Delta(months=1).to_timedelta(
    date(2024, 1, 31)
)
print(span)
```

**Output**

```text
29 days, 0:00:00
```

Choose `start` based on the subtraction rule you want:

- **`date`**: returns whole days.
- **Python `datetime` or `Pydt`**: uses Python subtraction (wall-clock difference when both endpoints share the same `tzinfo`).
- **`pandas.Timestamp`**: measures elapsed instant time, retains nanoseconds until the single final microsecond rounding (ties to even), and supports spans beyond `pandas.Timedelta` if `datetime.timedelta` can hold them. See [Pydt timezones and interop](pydt-timezones-interop.md) for scalar subtraction details.

---

## Use `Delta` with columns, expressions, NumPy, and `dateutil`

### Preserve fixed units in `Pddt`, `Pldt`, and `Expr.pldt`

Existing `Pddt` and `Pldt` objects always keep their fixed storage `unit` (`s`/`ms`/`us`/`ns` for `Pddt`; `ms`/`us`/`ns` for `Pldt`). Adding a nanosecond `Delta` to a `"ns"` column preserves every nanosecond, name, and missing value; adding it to a `"us"` column raises `ValueError` instead of silently rounding or turning values into missing entries. Call `as_unit("ns")` first if you want finer precision.

(delta-keep-index-nanosecond)=
```python
from rstimes import Delta, Pddt

events = Pddt([0], unit="ns", name="event")
shifted = events + Delta(nanoseconds=1)
print(shifted.isoformat(timespec="ns").tolist())
```

**Output**

```text
['1970-01-01T00:00:00.000000001']
```

In Polars, add a `Delta` directly to a `Pldt` column or apply it inside a DataFrame or LazyFrame query with `Expr.pldt.add_delta(...)` (and `sub_delta(...)` to subtract):

(delta-polars-column-and-expr)=
```python
import polars as pl
from rstimes import Delta, Pldt

events = Pldt(["2024-01-31 09:00:00", "2024-05-31 09:00:00"], unit="ns")
shifted = events + Delta(months=1, nanoseconds=5)
print(shifted.isoformat(timespec="ns").to_list())

frame = pl.DataFrame({"event": events})
expr = pl.col("event").pldt.add_delta(Delta(months=1, nanoseconds=5))
result = frame.select(expr)
print(result["event"].pldt.isoformat(timespec="ns").to_list())
```

**Output**

```text
['2024-02-29T09:00:00.000000005', '2024-06-30T09:00:00.000000005']
['2024-02-29T09:00:00.000000005', '2024-06-30T09:00:00.000000005']
```

For full column and query arithmetic rules, see [Pddt operations](pddt-operations.md), [Pldt](pldt.md), and [Polars expressions](expressions.md).

### Combine `Delta` with NumPy scalars

Adding a `Delta` and a `numpy.timedelta64` scalar returns a `Delta` that keeps exact nanoseconds:

(delta-numpy-duration-plus-delta)=
```python
import numpy as np
from rstimes import Delta

duration = np.timedelta64(1500, "ns")
change = duration + Delta(microseconds=1)
print(change.microseconds, change.nanoseconds)
```

**Output**

```text
2 500
```

Keep three NumPy boundaries in mind:

- **Operand order on coarse `datetime64`**: `np.datetime64("2024-01-01", "D") + Delta(days=1)` (units `Y`, `M`, `W`, `D` on the left) returns a Python `date`; `Delta(days=1) + np.datetime64("2024-01-01", "D")` or any finer unit (`h` through `ns`) returns a naive Python `datetime` rounded once to microseconds.
- **Unsupported units and `NaT`**: `timedelta64` units `ps`, `fs`, and `as` raise `TypeError`; `NaT` raises `ValueError`. NumPy arrays and explicit ufuncs are not supported by `Delta` directly—use `Pddt` or `Pldt` for vectorized columns.
- **Calendar NumPy durations**: `timedelta64` `"Y"` and `"M"` use NumPy's fixed mean durations (`31,556,952` s and `2,629,746` s).

### Convert a `dateutil.relativedelta`

Install the optional [dateutil extra](../getting-started/install.md) (`rsTimes[dateutil]`) and restart Python to import `dateutil.relativedelta` rules:

(delta-import-dateutil-hours)=
```python
from dateutil.relativedelta import relativedelta
from rstimes import Delta

rule = relativedelta(hours=1.5)
change = Delta.from_relativedelta(rule)
print(change.to_timedelta())
```

**Output**

```text
1:30:00
```

`from_relativedelta` reads source fields directly without calling `normalized()`. Rules that `Delta` cannot represent accurately—such as `weekday` selectors or nonzero `leapdays`—raise `ValueError`.

---

## Apply to batches, copy subclasses, and save with `pickle`

Use `apply_many(values)` to add one `Delta` to any iterable (list, tuple, or generator) in input order, preserving each item's `value + delta` return type and exception:

(delta-reuse-rule-across-dates)=
```python
from datetime import date

from rstimes import Delta

starts = [date(2024, 1, 31), date(2024, 5, 31)]
ends = Delta(months=1).apply_many(starts)
for end in ends:
    print(end)
```

**Output**

```text
2024-02-29
2024-06-30
```

If any item fails, `apply_many` stops and propagates that error without returning a partial list (an iterator remains consumed up to the failing item).

If you subclass `Delta` to attach extra attributes, `copy.copy` shares mutable attribute references while `copy.deepcopy` clones them and preserves aliases and cycles:

(delta-copy-business-data)=
```python
from copy import deepcopy

from rstimes import Delta

class Rule(Delta):
    pass

original = Rule(days=1)
original.labels = ["daily"]
trial = deepcopy(original)
trial.labels.append("trial")
print(original.labels)
print(trial.labels)
```

**Output**

```text
['daily']
['daily', 'trial']
```

Use standard `pickle` to persist `Delta` instances, and unpickle data only from trusted sources. `Delta` writes a version 2 tuple containing all 17 normalized fields (preserving nanoseconds and distinguishing unset `-1` from explicit `0`) plus any subclass attributes. Version 1 and older microsecond-only payloads are rejected on load—re-save them with the current version.

---

## Common errors and how to recover

| Triggering call | Exception & reason | Next step & trade-off |
| --- | --- | --- |
| `Delta(months=1).to_timedelta()` | `ValueError`: `start` is required for years, months, or absolute fields. | Pass an explicit anchor, e.g. `to_timedelta(date(2024, 1, 31))`. The span depends on the anchor date. |
| `Pddt([0], unit="us") + Delta(nanoseconds=1)` (same for `Pldt`) | `ValueError`: result precision does not fit the column's fixed `unit`. | Call `events.as_unit("ns") + delta` to keep nanoseconds, or drop sub-microsecond precision explicitly before shifting. |
| `Delta(months=1.0)` or `Delta(days=True)` | `TypeError`: calendar units require integers; all numeric fields reject `bool`. | Convert to an explicit `int` (or use fixed-duration units for fractional days/hours). |
| `Delta.from_relativedelta(relativedelta(weekday=MO(1)))` | `ValueError`: `weekday` rules or nonzero `leapdays` cannot be represented by `Delta`. | Keep `relativedelta` for weekday recurrence rules, or map fixed weekdays to `Delta(weekday=0)` explicitly. |
| `Delta(days=1) < Delta(days=2)` | `TypeError`: ordering is unsupported between `Delta` instances. | Compare `d1.to_timedelta(anchor) < d2.to_timedelta(anchor)` against a chosen starting date. |
| `Pydt(9999, 12, 31) + Delta(days=1)` | `ValueError`: `year 10000 is out of range` (same for `Pydt(1, 1, 1) - Delta(days=1)`). | Keep Python `date`/`datetime`/`Pydt` results within years `1..9999`, or use `Pddt`/`Pldt` with a coarse unit (`"us"`/`"ms"`, or `"s"` on `Pddt`) for wider years. |

For the full parameter ranges and method list, see the [Delta API reference](../api/reference/rstimes/delta/index.rst), [API reference](../api/index.md), and [Troubleshooting](../troubleshooting.md).
