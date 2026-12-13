# Shift, round, diff, and query Pldt

Calendar transforms, arithmetic, rounding, and boundary snaps on `Pldt` and `Series.pldt` preserve the column's `unit`, timezone, name, and `null` positions.

## Shift by calendar fields or move to a target period

Use `to_year`, `to_quarter`, `to_month`, `to_weekday`, and `to_day` (plus their `current`, `prev`, and `next` variants) to move to a target calendar period. Target days clamp to the last valid day of the destination month; weekdays number Monday=`0` through Sunday=`6` (or call `to_monday` through `to_sunday` for the current week).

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

Use `to_datetime` or `to_date` when you want to set calendar date fields with month-end clamping (legal day numbers `1..31` clamp to the target month's length—for example, `month=2, day=31` fits to February 29 in 2024—while `day=0` or `day=32` raises `ValueError`). Use `to_time` only for clock fields (`hour`, `minute`, `second`, `microsecond`, `nanosecond`); passing date keywords such as `month` or `day` to `to_time` raises `TypeError` immediately:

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

Setting `microsecond` in `to_datetime` or `to_time` replaces the 6-digit microsecond field and clears any previous nanosecond tail (for example, `Pldt([1789], unit="ns").to_time(microsecond=1)` produces `1000` ns, dropping the `789` ns tail); modifying other date or clock fields preserves the existing sub-second fraction.

### Replace exact calendar fields without clamping

Call `.pldt.replace(...)` for strict date-field replacement (without month-end clamping). Polars' inherited `Series.replace(...)` keeps its standard value-replacement behavior. Scalar arguments broadcast; column arguments align positionally and must match length, including `null` rows. Pass `None` to leave an optional field unchanged.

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

## Add or subtract calendar increments, Delta, and durations

`add(...)` and `sub(...)` apply calendar and clock increments while keeping the column's existing `unit`. Precision is checked on the net result, so cancelling fine components still succeeds on a coarser column:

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

`Delta` shifts follow the local wall clock, whereas Python `timedelta`, NumPy `timedelta64`, and Polars `Duration` advance by fixed elapsed time. When a calendar shift (`+ Delta`, `- Delta`, `add`, or `sub`) lands inside a regional DST spring-forward gap, it adjusts in the direction of the shift (forward moves after the gap; backward moves before the gap).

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
On an ordinary Polars `Datetime` `Series`, use `.pldt.add_delta(...)` and `.pldt.sub_delta(...)` to apply a `Delta`. Subtracting a `Delta` negates relative fields while keeping absolute field assignments (for example, subtracting `Delta(day=1)` still sets day 1). Any result finer than the column's `unit` raises `ValueError` (call `as_unit(...)` first), and signed 64-bit overflow raises `OverflowError`.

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

## Find period boundaries and round to a grid

`to_first_of` and `to_last_of` move to the first or last calendar day of a period while keeping the time of day. `to_start_of` and `to_end_of` move to the first or last representable tick of the period in the column's `unit`. The matching `is_*` predicates return a Boolean Series with `False` at `null` rows.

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
`normalize()` moves each row to the first valid local clock of its day (handling midnight DST transitions); if a boundary cannot fit the current `unit` or named-zone range, it raises `OverflowError`.

### Round, floor, ceil, fsp, and snap

Use `.pldt.round(freq)`, `.pldt.floor(freq)`, and `.pldt.ceil(freq)` with a positive fixed frequency string (such as `"s"`, `"us"`, `"500ms"`) or `timedelta`. Midpoints in `round` break ties to the even bucket. Use `fsp(precision)` to return a new column with fractional seconds truncated to the requested width (`fsp` does not mutate the source column in place—assign its return value), or `snap(unit)` to move to the nearest natural period start (breaking ties toward the later instant). All of these keep the column's `unit`.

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

## Count calendar boundaries vs measure elapsed duration

Three different operations answer three different questions:

- **`.pldt.diff(dtobj, unit, absolute=False, inclusive="one")`**: counts crossed unit buckets (`self - dtobj`) and returns a nullable `Int64` Series. Both sides must match awareness (naive vs aware); numeric targets are seconds.
- **`events - other_date`**: subtracts two dates and returns a Polars `Duration` Series at the **finer common precision** of the two operands (whereas subtracting a duration `events - td` keeps `Pldt` and its original `unit`).
- **`events.diff()`** (inherited from `polars.Series`): compares adjacent rows inside the same column and returns a Polars `Duration` Series in the input unit.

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
In `.pldt.diff(...)`, `absolute=True` applies before `inclusive`: `"one"` (default) keeps the raw bucket count, `"both"` expands by one step away from zero, and `"neither"` shrinks by one step (at zero, they produce `0`, `1`, and `-1`).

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

## Query calendar fields, ISO weeks, and timezone flags

Calendar integer properties return nullable `Int64` Series (`weekday` numbers Monday=`0`, `isoweekday()` starts at `1`, and `nanosecond` returns the `0..999` tail within the microsecond). Boolean match queries such as `is_month(...)` return `False` at `null` rows.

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

`isocalendar()` returns a named Polars `Struct` Series where the `year` field uses `Int64` (so negative ISO years such as year `-1` for `0000-01-01` are preserved) and the `week` and `day` fields use `UInt32`. Missing rows produce an outer `null` struct.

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

If an aware column with a named regional timezone holds a timestamp outside that zone's supported date range, eager `Pldt` and `Series.pldt` queries raise `OverflowError`. `isoyear()` reads only the signed `Int64` ISO year under the same local calendar rules.

(pldt-query-now-and-zone)=
`is_utc()` and `is_local()` return whole-column Python booleans; `is_dst()` returns a Boolean Series, and `utcoffset_seconds()` returns an `Int64` Series with `null` for missing or naive rows. `is_past()` and `is_future()` compare strictly against the current instant or wall clock (equality matches neither). See [Polars expression operations](expressions-operations.md) for lazy query equivalents.
