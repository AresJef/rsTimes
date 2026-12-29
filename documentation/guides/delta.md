# Shift dates and clocks with Delta

Use `Delta` when you need calendar-aware shifts—such as adding one month or pinning the 15th—or local wall-clock and nanosecond adjustments across Python `date`/`datetime`, `Pydt`, `Pddt`, `Pldt`, and `Expr.pldt`.

`Delta` is immutable and separates three parameter groups with distinct input roles:

| Group | Parameters | Accepted inputs & behavior |
| --- | --- | --- |
| **Calendar steps** | `years`, `quarters`, `months` | Whole integers only (`int` or `__index__` objects, read once). Months are calendar steps, never fixed day counts, so floats (including `1.0`) and `bool` raise `TypeError`. |
| **Fixed-ratio units** | `weeks`, `days`, `hours`, `minutes`, `seconds`, `milliseconds`, `microseconds`, keyword-only `nanoseconds` | Combined at fixed ratios at construction (`1 week = 7 days`, `1 day = 24 hours`, etc.). Accepts integers (`__index__`) and standard binary floats; rejects `bool`, `Decimal`, `Fraction`, complex numbers, strings, binary buffers, and `__float__`-only objects with `TypeError`. When applied across a DST transition, shifts **local wall-clock fields** (`12:00 → 12:00`). |
| **Field replacements** | `year`, `month`, `day`, `weekday`, `hour`, `minute`, `second`, `millisecond`, `microsecond`, keyword-only `nanosecond` | Whole integers (`__index__`) or `None` to leave unset (explicit `0` sets a clock field to zero). Setting `millisecond` or `microsecond` with `nanosecond=None` still clears any sub-microsecond tail on the target. Rejects `bool` and floats with `TypeError`. |

**DST rule — `Delta` versus `datetime.timedelta`**:
- On **`Pddt` and `Pldt` columns**, `+ Delta(hours=24)` or `+ Delta(days=1)` moves **local wall-clock fields** (`12:00 → 12:00`), whereas `+ datetime.timedelta(hours=24)` moves **elapsed UTC instant time** (`12:00 → 13:00` across a spring-forward jump).
- On **`Pydt` and Python `datetime` scalars**, both `+ Delta(...)` and `+ datetime.timedelta(...)` operate on **local wall-clock fields** (Python's `datetime` rule). To add elapsed UTC instant time to a scalar, convert to UTC first, add `timedelta`, and convert back.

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

Combining two `Delta` values adds or subtracts their relative amounts. Each absolute field merges independently: on `a + b`, a field set on `b` overrides `a`; on `a - b`, a field set on `a` is kept if present. Prefer natural infix operators (`start + delta`, `start - delta`, `delta1 + delta2`).

---

## Keep nanosecond precision until the target decides

`Delta` stores fixed-ratio amounts internally to exact nanoseconds. Integer contributions never lose precision; binary float fractions across `weeks` through `nanoseconds` are combined at construction and rounded once to the nearest nanosecond (ties to even).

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

For sub-second replacements on nanosecond targets, note how `millisecond`, `microsecond`, and `nanosecond` interact:

- Setting `millisecond` (0..999) or `microsecond` (0..999999) with `nanosecond=None` clears any sub-microsecond tail on the target (and setting `millisecond` without `microsecond` also clears the last three microsecond digits).
- When both `millisecond` and `microsecond` are set, `millisecond` provides the top three fractional digits and only the last three digits of `microsecond` are used.
- Leaving `millisecond`, `microsecond`, and `nanosecond` all `None` preserves the target's sub-microsecond tail; setting `nanosecond=0` clears the tail while keeping the target's microseconds.

---

## Understand signs, borrowing, `abs()`, and equality

`Delta` normalizes its two relative groups separately:

1. **Calendar group** (`years`, `months`): `months` is always in `0..11`; negative months borrow from `years`.
2. **Fixed-ratio group** (`days`, `hours`, `minutes`, `seconds`, `microseconds`, `nanoseconds`): sub-day fields are always non-negative; negative clock amounts borrow from `days`.

Unary `-delta` negates both relative groups and keeps absolute field replacements unchanged. `abs(delta)` makes the calendar group and the fixed-ratio group non-negative independently, also keeping absolute fields unchanged.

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

Because `Delta` normalizes on construction, equivalent fixed-ratio amounts compare equal and produce the same hash:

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

Call `to_timedelta()` with no arguments when a `Delta` has only fixed-ratio units (`weeks` through `nanoseconds`). Whenever `years`, `months`, or an absolute replacement is present, pass `start` so `rsTimes` can measure `(start + delta) - start` from a real date:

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

### Preserve locked units in `Pddt`, `Pldt`, and `Expr.pldt`

Existing `Pddt` and `Pldt` objects always keep their locked storage `unit` (`s`/`ms`/`us`/`ns` for `Pddt`; `ms`/`us`/`ns` for `Pldt`). Adding a nanosecond `Delta` to a `"ns"` column preserves every nanosecond, name, and missing value; adding it to a `"us"` column raises `ValueError` instead of silently rounding or turning values into missing entries. Call `as_unit("ns")` first if you want finer precision.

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
- **Unsupported units and `NaT`**: `timedelta64` and `datetime64` units `ps`, `fs`, `as`, and `generic` raise `ValueError`; `NaT` raises `ValueError`. NumPy arrays and explicit ufuncs are not supported by `Delta` directly—use `Pddt` or `Pldt` for vectorized columns.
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

Use `apply_many(values)` to add one `Delta` to any iterable (list, tuple, or generator) in input order, preserving each item's `value + delta` return type and exception. Outer `str`, `bytes`, `bytearray`, and `memoryview` values (and their subclasses) are rejected with `TypeError` before iteration so individual characters or bytes are never treated as date items:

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
| `Pddt([0], unit="us") + Delta(nanoseconds=1)` (same for `Pldt`) | `ValueError`: result precision does not fit the column's locked `unit`. | Call `events.as_unit("ns") + delta` to keep nanoseconds, or drop sub-microsecond precision explicitly before shifting. |
| `Delta(months=1.0)`, `Delta(days=True)`, or `Delta(hours=Decimal("1.5"))` | `TypeError`: calendar units require integers; fixed-ratio units accept integers and standard binary floats only; all numeric fields reject `bool`, `Decimal`, `Fraction`, and `__float__`-only objects. | Convert explicitly to `int` (calendar/replacement fields) or `float` (fixed-ratio fields). |
| `Delta(days=1).apply_many("2024-01-31")` or `apply_many(b"abc")` | `TypeError`: outer strings and binary buffers are rejected before iteration. | Pass an iterable of date or duration objects, such as `[date(2024, 1, 31)]`. |
| `Delta() + np.timedelta64(1, "ps")` | `ValueError`: unsupported NumPy `timedelta64` unit (`ps`/`fs`/`as`/`generic`). | Convert the NumPy duration to `"ns"` or a coarser supported unit first. |
| `Delta.from_relativedelta(relativedelta(weekday=MO(1)))` | `ValueError`: `weekday` rules or nonzero `leapdays` cannot be represented by `Delta`. | Keep `relativedelta` for weekday recurrence rules, or map fixed weekdays to `Delta(weekday=0)` explicitly. |
| `Delta(days=1) < Delta(days=2)` | `TypeError`: ordering is unsupported between `Delta` instances. | Compare `d1.to_timedelta(anchor) < d2.to_timedelta(anchor)` against a chosen starting date. |
| `Pydt(9999, 12, 31) + Delta(days=1)` | `OverflowError`: result falls outside years `1..9999` (same for `date(9999, 12, 31) + Delta(days=1)` or `Pydt(1, 1, 1) - Delta(days=1)`). | Keep Python `date`/`datetime`/`Pydt` results within years `1..9999`, or use `Pddt`/`Pldt` with a coarse unit (`"us"`/`"ms"`, or `"s"` on `Pddt`) for wider years. |

For the full parameter ranges and method list, see the [Delta API reference](../api/reference/rstimes/delta/index.rst), [API reference](../api/index.md), and [Troubleshooting](../troubleshooting.md).
