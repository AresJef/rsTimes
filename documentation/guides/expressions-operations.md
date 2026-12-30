# Shift, round, diff, and query in Polars expressions

Date transformations, boundary snaps, rounding, and unit conversions on `Expr.pldt` preserve the column's timezone and `null` positions and run inside eager `select()`, lazy `collect()`, and streaming plans. Invalid static arguments (including `bool` in numeric slots) raise Python `TypeError` or `ValueError` at expression creation; unsupported input column dtypes raise `polars.exceptions.ComputeError` during `collect_schema()` planning; row-level range or precision failures raise `polars.exceptions.ComputeError` (prefixed with `Expr.pldt.<method>:` without parentheses) during `select()` or `collect()`.

---

## Move by calendar period or replace fields

Calendar date selectors (`to_next_month`, `to_datetime`, `to_date`, `to_year`, `to_quarter`, `to_month`, `to_weekday`, `to_day`, and the `to_curr_*` / `to_prev_*` / `to_next_*` variants for `year`, `quarter`, `month`, and `weekday`—there are no `*_day` variants; use `to_yesterday` / `to_tomorrow` for adjacent days) clamp legal day numbers (`1..31`) to the target month's length (invalid day numbers such as `day=32` raise `ValueError`) while keeping the existing locked storage unit. Use `to_time` only for clock fields (`hour`, `minute`, `second`, `microsecond`, `nanosecond`)—passing date keywords like `month` or `day` to `to_time` raises `TypeError` at expression creation. Note that passing `microsecond` to `to_datetime` or `to_time` clears any previous nanosecond tail unless `nanosecond` is also supplied, whereas editing other fields keeps the existing sub-second precision.

**Regional timezone range and input-dtype rules for shortcut moves (`to_monday`–`to_sunday`, `to_yesterday`, `to_tomorrow`, `normalize`)**:
- **Schema planning (`collect_schema()`)**: `to_monday`–`to_sunday`, `to_yesterday`, and `to_tomorrow` accept `Datetime` or `Date` columns directly (`Date` plans to `Datetime("ms")`), whereas `normalize()` accepts only `Datetime` (`Date` columns require calling `.pldt.fromdate()` first). All 10 shortcut moves reject untyped `Null` columns (`pl.Null`) and other non-temporal columns (such as `Boolean`, `Int64`, or `String`) with `polars.exceptions.ComputeError` during planning: cast `Null` columns with `.cast(pl.Datetime("us"))` (or convert through `.pldt.parse(...)` / `.pldt.fromdate()`, which default to `Datetime("ms")` when `unit` is omitted), convert `String` columns with `.pldt.parse(unit="us")` (or another explicit `unit`), convert bare integer ticks counted in the target unit with `.pldt.parse(unit=...)` (or use `.pldt.fromseconds(unit=...)` / `.pldt.frommicroseconds(unit=...)` when integers represent epoch seconds or epoch microseconds), and map `Boolean` values explicitly to dates or timestamps first (neither `parse()` nor `fromdate()` accepts `Boolean`).
- **Query evaluation (`select()` / `collect()`)**: on columns with a named regional timezone, any timestamp outside that timezone's supported date range raises `polars.exceptions.ComputeError` prefixed with `Expr.pldt.<method>:`. Naive, UTC, and fixed-offset columns retain the full selected unit range.

(expr-fit-date-in-next-month)=
```python
import polars as pl
import rstimes.pldt

frame = pl.DataFrame({
    "event": pl.Series([1706659200000000123, None], dtype=pl.Datetime("ns", "UTC")),
})
expr = pl.col("event").pldt.to_next_month()
print(frame.lazy().select(expr).collect()["event"].to_physical().to_list())
```

**Output**

```text
[1709164800000000123, None]
```

(reader-expr-month-and-fields)=
```python
import polars as pl
import rstimes.pldt

source = pl.Series('event', ['2024-01-31 14:30']).str.to_datetime(time_unit='us')
frame = pl.DataFrame([source])
moved = pl.col('event').pldt.to_next_month()
edited = pl.col('event').pldt.to_datetime(month=2, day=31, hour=9)
print(frame.select(moved.pldt.strftime('%Y-%m-%d %H:%M'))['event'].to_list()[0])
print(frame.select(edited.pldt.strftime('%Y-%m-%d %H:%M'))['event'].to_list()[0])
```

**Output**

```text
2024-02-29 14:30
2024-02-29 09:30
```

Use `.pldt.replace(...)` for strict field replacement without month-end clamping. Companion columns align positionally, scalars broadcast within the current group, and `None` leaves a date or clock field unchanged (whereas passing explicit `tzinfo=None` drops the timezone—converting an aware column to naive while keeping local wall clocks—and omitting `tzinfo` keeps the existing timezone):

(expr-replace-field-by-column)=
```python
import polars as pl
import rstimes.pldt

frame = pl.DataFrame({
    "event": pl.Series([0, 0, None], dtype=pl.Datetime("us")),
    "day": [2, 3, None],
})
expr = pl.col("event").pldt.replace(day=pl.col("day"))
print(frame.select(expr)["event"].to_list())
```

**Output**

```text
[datetime.datetime(1970, 1, 2, 0, 0), datetime.datetime(1970, 1, 3, 0, 0), None]
```

---

## Apply concrete `Delta` shifts and convert units

`add_delta`, `sub_delta`, `add`, and `sub` capture concrete `Delta` rules at expression creation (Object columns or dynamic Python arithmetic overrides are not accepted in expressions) and move **local wall-clock fields** across DST transitions (whereas adding a Polars `Duration` moves elapsed UTC instant time). Relative amounts combine before checking that the result fits the column's locked `unit`; finer-than-unit results or signed 64-bit overflow raise `ComputeError` at evaluation.

(expr-apply-concrete-delta)=
```python
import polars as pl
from rstimes import Delta
import rstimes.pldt

frame = pl.DataFrame({
    "event": pl.Series([123456789, None], dtype=pl.Datetime("ns")),
})
expr = pl.col("event").pldt.add_delta(Delta(nanoseconds=1))
opposite = pl.col("event").pldt.sub_delta(Delta(nanoseconds=1))
print(frame.lazy().select(expr).collect()["event"].to_physical().to_list())
print(frame.lazy().select(opposite).collect()["event"].to_physical().to_list())
```

**Output**

```text
[123456790, None]
[123456788, None]
```

(reader-expr-subtract-delta)=
```python
import polars as pl
import rstimes.pldt
from rstimes import Delta

source = pl.Series('event', ['2024-01-31 14:30']).str.to_datetime(time_unit='us')
frame = pl.DataFrame([source])
delta = Delta(months=1)
moved = pl.col('event').pldt.sub_delta(delta)
print(frame.select(moved.pldt.strftime('%Y-%m-%d %H:%M'))['event'].to_list()[0])
```

**Output**

```text
2023-12-31 14:30
```

Call `.pldt.as_unit("ms" | "us" | "ns")` to change storage resolution explicitly inside a query (default `round_ok=True` floors toward the earlier tick; `round_ok=False` raises `ComputeError` at evaluation on inexact rows):

(pldt-expr-as-unit)=
```python
import polars as pl
import rstimes.pldt

source = pl.Series("event", [-1500, None], dtype=pl.Datetime("ns", "UTC"))
frame = pl.DataFrame([source])
converted = pl.col("event").pldt.as_unit("us")
print(frame.select(converted)["event"].to_physical().to_list())
print(frame.lazy().select(converted).collect()["event"].to_physical().to_list())
```

**Output**

```text
[-2, None]
[-2, None]
```

---

## Find period boundaries and round to a fixed grid

`to_first_of` / `to_last_of` (`"Y"`, `"Q"`, `"M"`, `"W"`) keep the clock on the chosen calendar day; `to_start_of` / `to_end_of` (`"Y"`, `"Q"`, `"M"`, `"W"`, `"D"`, `"h"`, `"m"`, `"s"`, `"ms"`, `"us"`) jump to the first or last representable tick of the period in the column's locked `unit`. The matching `is_*` predicates return `Boolean` with `False` at `null` rows.

(expr-find-exact-month-end)=
```python
import polars as pl
import rstimes.pldt

frame = pl.DataFrame({
    "event": pl.Series([0, None], dtype=pl.Datetime("ms", "UTC")),
})
expr = pl.col("event").pldt.to_end_of("M")
check_end = expr.pldt.is_end_of("M").alias("at_end")
out = frame.lazy().select(expr, check_end).collect()
print(out["event"].to_physical().to_list())
print(out["at_end"].to_list())
```

**Output**

```text
[2678399999, None]
[True, False]
```

(reader-expr-month-boundaries)=
```python
import polars as pl
import rstimes.pldt

source = pl.Series('event', ['2024-03-15 14:30']).str.to_datetime(time_unit='us')
frame = pl.DataFrame([source])
first = pl.col('event').pldt.to_first_of('M')
start = pl.col('event').pldt.to_start_of('M')
last = pl.col('event').pldt.to_last_of('M')
end = pl.col('event').pldt.to_end_of('M')
print(frame.select(first.pldt.strftime('%Y-%m-%d %H:%M:%S.%f'))['event'].to_list()[0])
print(frame.select(start.pldt.strftime('%Y-%m-%d %H:%M:%S.%f'))['event'].to_list()[0])
print(frame.select(last.pldt.strftime('%Y-%m-%d %H:%M:%S.%f'))['event'].to_list()[0])
print(frame.select(end.pldt.strftime('%Y-%m-%d %H:%M:%S.%f'))['event'].to_list()[0])
is_first = first.pldt.is_first_of('M').alias('first')
is_start = first.pldt.is_start_of('M').alias('start')
checks = frame.lazy().select(is_first, is_start).collect()
print(checks['first'][0], checks['start'][0])
```

**Output**

```text
2024-03-01 14:30:00.000000
2024-03-01 00:00:00.000000
2024-03-31 14:30:00.000000
2024-03-31 23:59:59.999999
True False
```

### Round, ceil, floor, `fsp`, and `snap`

`round` breaks ties to the nearest even bucket; `ceil` and `floor` move in the requested direction; `fsp` truncates fractional seconds; `snap` picks the nearest natural period start (breaking ties to the later instant). All retain the existing locked storage `unit`.

(expr-round-signed-ticks)=
```python
import polars as pl
import rstimes.pldt

frame = pl.DataFrame({
    "event": pl.Series([1500, 2500, -1500, None], dtype=pl.Datetime("ns")),
})
expr = pl.col("event").pldt.round("us")
up = pl.col("event").pldt.ceil("us").alias("up")
down = pl.col("event").pldt.floor("us").alias("down")
out = frame.select(expr, up, down)
print(out["event"].to_physical().to_list())
print(out["up"].to_physical().to_list())
print(out["down"].to_physical().to_list())
```

**Output**

```text
[2000, 2000, -2000, None]
[2000, 3000, -1000, None]
[1000, 2000, -2000, None]
```

(reader-expr-second-grid)=
```python
import polars as pl
import rstimes.pldt

source = pl.Series('event', ['2024-02-29 12:00:01.567891']).str.to_datetime(time_unit='us')
frame = pl.DataFrame([source])
rounded = pl.col('event').pldt.round('s')
ceiling = pl.col('event').pldt.ceil('s')
below = pl.col('event').pldt.floor('s')
shortened = pl.col('event').pldt.fsp(3)
print(frame.select(rounded.pldt.strftime('%H:%M:%S.%f'))['event'].to_list()[0])
print(frame.select(ceiling.pldt.strftime('%H:%M:%S.%f'))['event'].to_list()[0])
print(frame.select(below.pldt.strftime('%H:%M:%S.%f'))['event'].to_list()[0])
print(frame.select(shortened.pldt.strftime('%H:%M:%S.%f'))['event'].to_list()[0])
```

**Output**

```text
12:00:02.000000
12:00:02.000000
12:00:01.000000
12:00:01.567000
```

(pldt-expr-snap)=
```python
import polars as pl
import rstimes.pldt

source = pl.Series("event", ["2024-01-02 11:59", "2024-01-02 12:00", None])
frame = pl.DataFrame([source.str.to_datetime(time_unit="us")])
expr = pl.col("event").pldt.snap("D")
dates = frame.select(expr)["event"]
print(dates.dt.strftime("%Y-%m-%dT%H:%M:%S").to_list())
```

**Output**

```text
['2024-01-02T00:00:00', '2024-01-03T00:00:00', None]
```

---

## Query calendar fields, count crossings, and read ISO Structs

Check whether a member on `Expr.pldt` is a **property** or a **method**—passing an unbound method without `()` to `select()` raises `TypeError`:

| Category | Members | Output Polars dtype |
| --- | --- | --- |
| **Properties** (no `()`) | `year`, `quarter`, `month`, `day`, `hour`, `minute`, `second`, `millisecond`, `microsecond`, `nanosecond`, `weekday` (Monday=`0`), `day_of_year`, `days_in_month`, `is_leap_year`, `date`, `time`, `values_naive` | `Int64`, `Boolean`, `Date`, `Time`, or naive `Datetime` (`null` propagates on numeric/temporal properties; `is_leap_year` returns `False` at `null` rows). |
| **Integer methods** (call with `()`) | `isoyear()`, `isoweek()`, `isoweekday()` (Monday=`1`), `day_of_month()`, `day_of_quarter()`, `days_in_quarter()`, `days_in_year()`, `days_bf_month()`, `days_bf_quarter()`, `days_bf_year()`, `leap_bt_year(...)`, `utcoffset_seconds()` | Nullable `Int64` (always call with `()`, e.g., `pl.col("event").pldt.isoweekday()`). |
| **Boolean methods** (call with `()`) | `is_long_year()`, `is_year(...)`, `is_quarter(...)`, `is_month(...)`, `is_day(...)`, `is_weekday(...)`, `is_first_of(...)`, `is_last_of(...)`, `is_start_of(...)`, `is_end_of(...)`, `is_dst()`, `is_past()`, `is_future()` | `Boolean` with `False` at `null` rows. Note that `is_long_year()` is a **method**, unlike the `is_leap_year` property. |

Boolean match expressions (`is_month`, `is_day`, etc.) return `False` for `null` dates and reject `null` target values.

(expr-match-month-column)=
```python
import polars as pl
import rstimes.pldt

frame = pl.DataFrame({
    "event": pl.Series([0, 2678400000000000, None], dtype=pl.Datetime("ns")),
    "month": [1, 1, 3],
})
expr = pl.col("event").pldt.is_month(pl.col("month")).alias("match")
calendar_month = pl.col("event").pldt.month.alias("cal_month")
out = frame.lazy().select(expr, calendar_month).collect()
print(out["match"].to_list())
print(out["cal_month"].to_list())
```

**Output**

```text
[True, False, False]
[1, 2, None]
```

`.pldt.diff(dtobj, unit, absolute=False, inclusive="one")` counts crossed unit buckets and returns nullable `Int64` (distinct from Polars' built-in `Expr.diff()` row-to-row difference):

(expr-count-month-crossings)=
```python
import polars as pl
import rstimes.pldt

frame = pl.DataFrame({
    "event": pl.Series([1706745600000000000, None], dtype=pl.Datetime("ns")),
})
expr = pl.col("event").pldt.diff("2024-01-31 23:59:59", "M").alias("months")
print(frame.select(expr)["months"].to_list())
```

**Output**

```text
[1, None]
```

### ISO calendar Struct (`Int64` / `UInt32`)

`isocalendar()` returns a Polars `Struct` expression where the `year` field uses `Int64` and can be negative, and the `week` and `day` fields use `UInt32`. A missing date gives an outer `null` Struct. A date outside the range supported for its named timezone raises `polars.exceptions.ComputeError` when `select()` or `collect()` evaluates that row.

(expr-iso-field-structure)=
```python
import polars as pl
import rstimes.pldt

source = pl.Series("event", ["2021-01-01", None]).str.to_datetime(time_unit="us")
frame = source.to_frame()
expr = pl.col("event").pldt.isocalendar()
print(frame.lazy().select(expr).collect()["event"].to_list())
```

**Output**

```text
[{'year': 2020, 'week': 53, 'day': 5}, None]
```

(expr-clock-reference)=
`is_past()` and `is_future()` capture the current clock at expression creation; rebuild the expression to compare against a fresh timestamp. Both comparisons are strict and return `False` for `null` rows.
