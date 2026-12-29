# Shift, round, diff, and query Pldt

Calendar transforms, arithmetic, rounding, and boundary snaps on `Pldt` and `Series.pldt` execute eagerly, preserve the column's locked `unit`, timezone, name (including names containing embedded NUL bytes on single-column outputs, while multi-field outputs keep their defined field names), and `null` positions, and raise Python `ValueError`, `TypeError`, or `OverflowError` directly on invalid inputs (numeric parameters reject `bool` and floats in discrete integer slots with `TypeError`).

---

## Shift by calendar fields or move to a target period

Use `to_year`, `to_quarter`, `to_month`, `to_weekday`, and `to_day` (plus the current, previous, and next variants `to_curr_*`, `to_prev_*`, and `to_next_*` for `year`, `quarter`, `month`, and `weekday`—there are no `*_day` variants; use `to_yesterday` / `to_tomorrow` for adjacent days) to move to a target calendar period. Target days clamp to the last valid day of the destination month; weekdays number Monday=`0` through Sunday=`6` (or call `to_monday` through `to_sunday` for the current week).

(pldt-fit-next-month-end)=
```python
import polars as pl
from rstimes import Pldt
events = Pldt(["2024-01-31T12:00:00.123456789", None], name="event")
base = pl.Series(events)
moved = base.pldt.to_next_month()
print(moved.isoformat().to_list())
```

**Output**

```text
['2024-02-29T12:00:00.123456789', None]
```

`to_datetime` and `to_date` set calendar fields with month-end clamping (`day` `1..31` clamps to the target month; `day=0` or `day=32` raises `ValueError`). `to_time` sets only clock fields (`hour`, `minute`, `second`, `microsecond`, `nanosecond`; date keywords raise `TypeError`). In `to_datetime` and `to_time`, setting `microsecond` clears any previous nanosecond tail (`Pldt([1789], unit="ns").to_time(microsecond=1)` gives `1000` ns) unless `nanosecond` is also passed to set the new tail; setting `nanosecond` alone replaces only the `0..999` tail while keeping existing microseconds, and modifying date or whole-second clock fields (`year` through `second`) preserves existing sub-second fractions:

(reader-pldt-month-and-fields)=
```python
from rstimes import Pldt
source = Pldt.parse(['2024-01-31 14:30'], unit='us')
moved = source.to_next_month()
edited = source.to_datetime(month=2, day=31, hour=9)
print(moved.strftime('%Y-%m-%d %H:%M').to_list()[0])
print(edited.strftime('%Y-%m-%d %H:%M').to_list()[0])
```

**Output**

```text
2024-02-29 14:30
2024-02-29 09:30
```

(reader-series-month-and-fields)=
```python
import polars as pl
import rstimes.pldt
source = pl.Series('event', ['2024-01-31 14:30']).str.to_datetime(time_unit='us')
moved = source.pldt.to_next_month()
edited = source.pldt.to_datetime(month=2, day=31, hour=9)
print(moved.strftime('%Y-%m-%d %H:%M').to_list()[0])
print(edited.strftime('%Y-%m-%d %H:%M').to_list()[0])
```

**Output**

```text
2024-02-29 14:30
2024-02-29 09:30
```

### Replace exact calendar fields without clamping

Call `.pldt.replace(...)` for strict calendar- and clock-field replacement without clamping (inherited `Series.replace(...)` replaces whole values). Scalars broadcast, and column arguments align positionally with matching length. Passing `None` for ordinary calendar or whole-second clock fields (`year` through `second`) leaves them unchanged; for sub-second fields, setting `microsecond` clears any previous nanosecond tail (even when `nanosecond=None`) unless an explicit `nanosecond` sets the new tail, while setting `nanosecond` alone replaces only the tail and keeps existing microseconds. Omitting `tzinfo` keeps the existing timezone, whereas passing explicit `tzinfo=None` keeps local wall clocks and drops the timezone:

(pldt-replace-fields-positionally)=
```python
import polars as pl
from rstimes import Pldt
events = Pldt(["2024-01-05", "2024-01-06", None], tz="UTC", name="event")
days = pl.Series([10, 20, None], dtype=pl.Int64)
adjusted = events.pldt.replace(day=days)
print(adjusted.isoformat().to_list())
```

**Output**

```text
['2024-01-10T00:00:00+00:00', '2024-01-20T00:00:00+00:00', None]
```

(pldt-series-replace)=
```python
import polars as pl
import rstimes.pldt
source = pl.Series("event", ["2024-01-31", None]).str.to_datetime(time_unit="us")
adjusted = source.pldt.replace(month=2, day=28)
print(adjusted.isoformat().to_list())
```

**Output**

```text
['2024-02-28T00:00:00', None]
```

---

## Add or subtract calendar increments, `Delta`, and durations

`add(...)` and `sub(...)` apply calendar and clock increments while keeping the column's locked `unit`; precision is checked on the net result, so cancelling fine components still succeeds on a coarser column:

(pldt-add-calendar-month)=
```python
from rstimes import Pldt
events = Pldt(["2024-01-31 14:30", None], unit="us")
print(events.add(months=1).isoformat().to_list())
```

**Output**

```text
['2024-02-29T14:30:00', None]
```

(pldt-add-cancelling-fine-amounts)=
```python
from rstimes import Pldt
events = Pldt(["2024-01-31 12:00", None], unit="ms")
adjusted = events.add(months=1, microseconds=1, nanoseconds=-1000)
print(adjusted.isoformat().to_list())
```

**Output**

```text
['2024-02-29T12:00:00', None]
```

(pldt-series-add)=
```python
import polars as pl
import rstimes.pldt
source = pl.Series("event", ["2024-01-31 14:30", None]).str.to_datetime(time_unit="us")
dates = source.pldt.add(months=1)
print(dates.isoformat().to_list())
```

**Output**

```text
['2024-02-29T14:30:00', None]
```

### Calendar days (`Delta`) vs fixed elapsed duration (`timedelta` / `Duration`)

Across a regional DST transition on an aware `Pldt`:
- **`+ Delta(days=1)`**, **`+ Delta(hours=24)`**, **`add(...)`**, and **`sub(...)`** shift **local wall-clock fields** (`12:00 → 12:00`). If a calendar move lands inside a spring-forward gap, `Pldt` adjusts in the direction of movement (forward moves step after the gap; backward moves step before it).
- **`+ datetime.timedelta(...)`**, NumPy `timedelta64`, and Polars `Duration` shift **elapsed UTC instant time** (`12:00 → 13:00` across a 23-hour spring-forward day). (By contrast, on scalar `Pydt` and Python `datetime`, both `+ Delta` and `+ timedelta` move local wall clocks.)

(pldt-calendar-day-versus-duration)=
```python
from datetime import timedelta
from rstimes import Delta, Pldt
events = Pldt(["2024-03-09 12:00", None], tz="America/New_York", name="event")
calendar = events + Delta(days=1)
elapsed = events + timedelta(days=1)
print(calendar.isoformat().to_list())
print(elapsed.isoformat().to_list())
```

**Output**

```text
['2024-03-10T12:00:00-04:00', None]
['2024-03-10T13:00:00-04:00', None]
```

(pldt-arithmetic-dispatch)=
On a plain Polars `Datetime` `Series`, use `.pldt.add_delta(...)` and `.pldt.sub_delta(...)`. Subtracting a `Delta` negates relative fields while keeping absolute field assignments (e.g., `Delta(day=1)` still sets day 1). Finer-than-unit results raise `ValueError` (call `as_unit(...)` first), and 64-bit overflow raises `OverflowError`:

(pldt-series-delta-precision)=
```python
import polars as pl
from rstimes import Delta
import rstimes.pldt
events = pl.Series("event", [123456789, None], dtype=pl.Datetime("ns"))
adjusted = events.pldt.add_delta(Delta(nanoseconds=1))
print(adjusted.to_physical().to_list())
```

**Output**

```text
[123456790, None]
```

(reader-series-subtract-delta)=
```python
import polars as pl
import rstimes.pldt
from rstimes import Delta
source = pl.Series('event', ['2024-01-31 14:30']).str.to_datetime(time_unit='us')
delta = Delta(months=1)
moved = source.pldt.sub_delta(delta)
print(moved.strftime('%Y-%m-%d %H:%M').to_list()[0])
```

**Output**

```text
2023-12-31 14:30
```

---

## Find period boundaries and round to a grid

`to_first_of` / `to_last_of` (`"Y"`, `"Q"`, `"M"`, `"W"`) select the first or last calendar day while keeping clock time; `to_start_of` / `to_end_of` (`"Y"`, `"Q"`, `"M"`, `"W"`, `"D"`, `"h"`, `"m"`, `"s"`, `"ms"`, `"us"`) move to the first or last representable tick in the column's locked `unit`. Matching `is_*` predicates return a Boolean `Series` with `False` at `null` rows:

(pldt-exact-month-boundary)=
```python
from rstimes import Pldt
events = Pldt(["2024-02-15T12:34:56.123456789", None], name="event")
boundary = events.to_end_of("M")
print(boundary.isoformat().to_list())
print(boundary.is_end_of("M").to_list())
```

**Output**

```text
['2024-02-29T23:59:59.999999999', None]
[True, False]
```

(reader-pldt-month-boundaries)=
```python
from rstimes import Pldt
source = Pldt(['2024-03-15 14:30'], unit='us')
first = source.to_first_of('M')
start = source.to_start_of('M')
last = source.to_last_of('M')
end = source.to_end_of('M')
print(first.strftime('%Y-%m-%d %H:%M:%S.%f').to_list()[0])
print(start.strftime('%Y-%m-%d %H:%M:%S.%f').to_list()[0])
print(last.strftime('%Y-%m-%d %H:%M:%S.%f').to_list()[0])
print(end.strftime('%Y-%m-%d %H:%M:%S.%f').to_list()[0])
print(first.is_first_of('M')[0], first.is_start_of('M')[0])
```

**Output**

```text
2024-03-01 14:30:00.000000
2024-03-01 00:00:00.000000
2024-03-31 14:30:00.000000
2024-03-31 23:59:59.999999
True False
```

(reader-series-month-boundaries)=
```python
import polars as pl
import rstimes.pldt
source = pl.Series('event', ['2024-03-15 14:30']).str.to_datetime(time_unit='us')
first = source.pldt.to_first_of('M')
start = source.pldt.to_start_of('M')
last = source.pldt.to_last_of('M')
end = source.pldt.to_end_of('M')
print(first.strftime('%Y-%m-%d %H:%M:%S.%f').to_list()[0])
print(start.strftime('%Y-%m-%d %H:%M:%S.%f').to_list()[0])
print(last.strftime('%Y-%m-%d %H:%M:%S.%f').to_list()[0])
print(end.strftime('%Y-%m-%d %H:%M:%S.%f').to_list()[0])
first_day = pl.Series(first).pldt
print(first_day.is_first_of('M')[0], first_day.is_start_of('M')[0])
```

**Output**

```text
2024-03-01 14:30:00.000000
2024-03-01 00:00:00.000000
2024-03-31 14:30:00.000000
2024-03-31 23:59:59.999999
True False
```

(pldt-calendar-clock-edge)=
`normalize()` moves each row to the first valid local clock of its day (handling midnight DST transitions) and raises `OverflowError` on eager `Pldt` / `Series.pldt` if a boundary exceeds `unit` or named-zone capacity.

### Round, floor, ceil, `fsp`, and `snap`

`.pldt.round(freq)` (ties to even), `.pldt.floor(freq)`, and `.pldt.ceil(freq)` take a positive fixed frequency string (`"s"`, `"us"`, `"500ms"`) or `datetime.timedelta` (call them through `.pldt` so they stay separate from inherited `Series.round`/`floor`/`ceil`). `fsp(precision)` returns a new column with truncated fractional seconds (not in-place), and `snap(unit)` moves to the nearest natural period start (midpoints break toward the later instant); all preserve `unit`:

(pldt-round-ties-even)=
```python
from rstimes import Pldt
events = Pldt([1500, 2500, -1500, None], unit="ns")
rounded = events.pldt.round("us")
print(rounded.to_physical().to_list())
```

**Output**

```text
[2000, 2000, -2000, None]
```

(reader-pldt-second-grid)=
```python
from rstimes import Pldt
source = Pldt(['2024-02-29 12:00:01.567891'], unit='us')
rounded = source.pldt.round('s')
ceiling = source.pldt.ceil('s')
below = source.pldt.floor('s')
shortened = source.fsp(3)
print(rounded.strftime('%H:%M:%S.%f').to_list()[0])
print(ceiling.strftime('%H:%M:%S.%f').to_list()[0])
print(below.strftime('%H:%M:%S.%f').to_list()[0])
print(shortened.strftime('%H:%M:%S.%f').to_list()[0])
```

**Output**

```text
12:00:02.000000
12:00:02.000000
12:00:01.000000
12:00:01.567000
```

(reader-series-second-grid)=
```python
import polars as pl
import rstimes.pldt
source = pl.Series('event', ['2024-02-29 12:00:01.567891']).str.to_datetime(time_unit='us')
rounded = source.pldt.round('s')
ceiling = source.pldt.ceil('s')
below = source.pldt.floor('s')
shortened = source.pldt.fsp(3)
print(rounded.strftime('%H:%M:%S.%f').to_list()[0])
print(ceiling.strftime('%H:%M:%S.%f').to_list()[0])
print(below.strftime('%H:%M:%S.%f').to_list()[0])
print(shortened.strftime('%H:%M:%S.%f').to_list()[0])
```

**Output**

```text
12:00:02.000000
12:00:02.000000
12:00:01.000000
12:00:01.567000
```

(pldt-snap-period-start)=
```python
from rstimes import Pldt
events = Pldt(["2024-01-02 12:30", None])
print(events.snap("h").isoformat().to_list())
```

**Output**

```text
['2024-01-02T13:00:00', None]
```

(pldt-series-snap)=
```python
import polars as pl
import rstimes.pldt
source = pl.Series("event", ["2024-01-02 11:59", "2024-01-02 12:00", None])
source = source.str.to_datetime(time_unit="us")
dates = source.pldt.snap("D")
print(dates.isoformat().to_list())
```

**Output**

```text
['2024-01-02T00:00:00', '2024-01-03T00:00:00', None]
```

---

## Count calendar boundaries vs measure elapsed duration

- **`.pldt.diff(dtobj, unit, absolute=False, inclusive="one")`**: counts crossed unit buckets (`self - dtobj`) as nullable `Int64` (awareness must match; numeric targets are seconds; out-of-range target strings raise `OverflowError`).
- **`events - other_date`**: returns a Polars `Duration` Series at the finer common precision (subtracting a duration `events - td` keeps `Pldt` and its locked `unit`).
- **`events.diff()`** (inherited from `polars.Series`): compares adjacent rows and returns a Polars `Duration` Series in the input unit.

(pldt-count-month-boundary)=
```python
from rstimes import Pldt
event = Pldt(["2024-02-01 00:00:00", None], name="event")
crossings = event.pldt.diff("2024-01-31 23:59:59", "M")
print(crossings.to_list())
```

**Output**

```text
[1, None]
```

(pldt-series-diff)=
```python
import polars as pl
import rstimes.pldt
source = pl.Series("event", ["2024-01-03", None]).str.to_datetime(time_unit="us")
days = source.pldt.diff("2024-01-01", "D")
print(days.to_list())
```

**Output**

```text
[2, None]
```

(pldt-count-endpoint-inclusion)=
In `.pldt.diff(...)`, `absolute=True` applies before `inclusive`: `"one"` (default) keeps raw signed crossings, `"both"` expands nonzero counts by one step away from zero (and gives `1` at zero), and `"neither"` shrinks nonzero counts by one step toward zero—for example, `[-2, 0, 2]` becomes `[-1, -1, 1]` (giving `0`, `1`, and `-1` at zero).

(pldt-measure-actual-duration)=
```python
from datetime import datetime
from rstimes import Pldt
event = Pldt(["2024-02-01 00:00:00", None], unit="us")
elapsed = event - datetime(2024, 1, 31, 23, 59, 59)
print(elapsed.to_physical().to_list())
```

**Output**

```text
[1000000, None]
```

(pldt-adjacent-duration)=
```python
from rstimes import Pldt
event = Pldt([1001, 2002, None], unit="us", name="event")
elapsed = event.diff()
print(elapsed.to_physical().to_list())
```

**Output**

```text
[None, 1001, None]
```

---

## Query calendar fields, ISO weeks, and timezone flags

Check whether a member on `Pldt` / `Series.pldt` is a **property** or a **method**:

| Category | Members | Return type & `null` behavior |
| --- | --- | --- |
| **Properties** (no `()`) | `year`, `quarter`, `month`, `day`, `hour`, `minute`, `second`, `millisecond`, `microsecond`, `nanosecond`, `weekday` (Monday=`0`), `day_of_year`, `days_in_month`, `is_leap_year`, `date`, `time`, `timetz`, `values_naive`, `tzinfo`, `tz_available` (`set`), plus `pldt` on `Pldt` instances only (not nested inside `Series.pldt`) | Nullable `Int64` / `Boolean` / temporal `Series`, `ndarray` (`timetz`), or column metadata (`nanosecond` is the `0..999` tail within the microsecond). |
| **Integer methods** (call with `()`) | `isoyear()`, `isoweek()`, `isoweekday()` (Monday=`1`), `day_of_month()`, `day_of_quarter()`, `days_in_quarter()`, `days_in_year()`, `days_bf_month()`, `days_bf_quarter()`, `days_bf_year()`, `leap_bt_year(...)`, `utcoffset_seconds()` | Nullable `Int64` `Series` (`utcoffset_seconds()` is `null` for missing or naive rows). |
| **Boolean methods** (call with `()`) | `is_long_year()`, `is_year(...)`, `is_quarter(...)`, `is_month(...)`, `is_day(...)`, `is_weekday(...)`, `is_first_of(...)`, `is_last_of(...)`, `is_start_of(...)`, `is_end_of(...)`, `is_dst()`, `is_past()`, `is_future()` | `Boolean` `Series` with `False` at `null` rows (`is_utc()` and `is_local()` return a single Python `bool`). Note that `is_long_year()` is a **method**, unlike the `is_leap_year` property. |

(pldt-match-calendar-month)=
```python
import polars as pl
from rstimes import Pldt
events = Pldt(["2024-02-29", "2024-03-01", None], name="event")
matches = pl.Series(events).pldt.is_month("February")
print(matches.to_list())
```

**Output**

```text
[True, False, False]
```

### Read ISO calendar fields (`Int64` / `UInt32` Struct)

`isocalendar()` returns a named Polars `Struct` Series where the `year` field uses `Int64` (preserving negative ISO years like `-1` for `0000-01-01`) and the `week` and `day` fields use `UInt32` (`null` rows produce an outer `null` struct). `isoyear()` reads only the signed `Int64` ISO year; aware regional-timezone timestamps outside the zone's supported range raise `OverflowError`:

(pldt-extract-iso-week-struct)=
```python
from rstimes import Pldt
dates = Pldt(["0000-01-01", None], unit="us", name="event")
weeks = dates.isocalendar()
print(weeks.to_list())
```

**Output**

```text
[{'year': -1, 'week': 52, 'day': 6}, None]
```

(pldt-query-now-and-zone)=
`is_utc()` and `is_local()` return whole-column Python booleans; `is_dst()` returns a Boolean Series, and `utcoffset_seconds()` returns `Int64` (`null` for missing or naive rows). `is_past()` and `is_future()` compare strictly against the current instant (for aware columns) or local wall clock (for naive columns); equality matches neither. See [Polars expression operations](expressions-operations.md) for lazy equivalents.
