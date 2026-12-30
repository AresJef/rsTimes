# Pddt calendar, boundaries, and queries

Use `Pddt`'s calendar methods to move, snap, round, and query every timestamp in a pandas index while keeping its locked storage `unit`, timezone, `name`, and `NaT` positions. Numeric arguments follow strict roles: discrete integer fields reject `bool` and floats with `TypeError`.

---

## Shift calendar dates and replace fields

### Positional per-row selectors (`to_date`, `to_datetime`, `to_time`)

Pass a scalar field to apply one value to all rows, or a 1-D collection of the exact same length to pair **by position** (pandas `Series` index labels are ignored; length mismatches raise `ValueError`). `to_date` and `to_datetime` clamp days within the valid `1..31` range to the target month's last valid day (values outside `1..31`, such as `day=0` or `day=32`, raise `ValueError`); `None` keeps the existing field and `0` explicitly sets a clock field to zero. `to_time` accepts only clock fields (`hour`, `minute`, `second`, `microsecond`, `nanosecond`).

(pddt-pair-calendar-fields-positionally)=
```python
import pandas as pd
from rstimes import Pddt

events = Pddt(
    ["2024-01-31", "2024-03-31"],
    unit="us", name="event",
)
months = pd.Series([2, 4], index=["second", "first"])
moved = events.to_date(month=months)
for text in moved.strftime("%Y-%m-%d"):
    print(text)
```

**Output**

```text
2024-02-29
2024-04-30
```

(reader-pddt-month-and-fields)=
```python
from rstimes import Pddt

source = Pddt.parse(['2024-01-31 14:30'], unit='us')
moved = source.to_next_month()
edited = source.to_datetime(month=2, day=31, hour=9)
print(moved.strftime('%Y-%m-%d %H:%M').tolist()[0])
print(edited.strftime('%Y-%m-%d %H:%M').tolist()[0])
```

**Output**

```text
2024-02-29 14:30
2024-02-29 09:30
```

### Strict date-field replacement via `.pddt.replace(...)`

Use `events.pddt.replace(...)` for strict calendar-field replacement (raising `ValueError` on invalid combinations such as February 31). Direct `events.replace(...)` does **not** replace calendar fields: on pandas 2.3 and 3.0 it raises `AttributeError` (`pandas.DatetimeIndex` has no `.replace` method), whereas on pandas 3.1+ it calls inherited `Index.replace(...)`, which replaces whole values and returns a plain `pandas.DatetimeIndex` (passing field keywords such as `day=1` raises `TypeError`; see [pandas host differences](../api/host-pandas.md)).

For sub-second replacements, setting `microsecond` clears any existing nanosecond tail unless `nanosecond` is also passed; setting `nanosecond` alone replaces only the `0..999` tail while preserving existing microseconds:

(pddt-set-microsecond-and-tail)=
```python
from rstimes import Pddt

events = Pddt(
    ["2024-01-02T12:30:00.123456789"],
    unit="ns",
)
changed = events.pddt.replace(
    microsecond=1, nanosecond=2
)
print(changed.isoformat(timespec="ns")[0])
```

**Output**

```text
2024-01-02T12:30:00.000001002
```

### Period steps, `add`/`sub`, DST arithmetic, and host delegation

`to_year`, `to_quarter`, `to_month`, `to_weekday`, and `to_day` (plus `to_curr_*`, `to_prev_*`, and `to_next_*` for `year`, `quarter`, `month`, and `weekday`—there are no `*_day` variants; use `to_yesterday`, `to_tomorrow`, `to_monday`–`to_sunday`, and `normalize()`) shift by signed calendar periods (`0` = Monday; quarter months are `1..3`):

(pddt-weekday-periods)=
```python
from rstimes import Pddt

events = Pddt(["2024-03-15 14:30", None], unit="us", name="event")
choices = (
    events.to_curr_weekday(0),
    events.to_prev_weekday(0),
    events.to_next_weekday(0),
    events.to_weekday(1, weekday=0),
)
for dates in choices:
    print(dates[0].strftime("%Y-%m-%d %H:%M"))
```

**Output**

```text
2024-03-11 14:30
2024-03-04 14:30
2024-03-18 14:30
2024-03-18 14:30
```

Keep four rules in mind when shifting `Pddt`:

- **DST arithmetic (`Delta` vs `datetime.timedelta`)**: On an aware `Pddt`, `+ Delta(days=1)`, `+ Delta(hours=24)`, `add(...)`, and `sub(...)` move **local wall-clock fields** (`12:00 → 12:00` across a spring-forward jump), whereas `+ datetime.timedelta(hours=24)` moves **elapsed UTC instant time** (`12:00 → 13:00`). (By contrast, on scalar `Pydt` and Python `datetime`, both `+ Delta` and `+ timedelta` move local wall clocks.)
- **Regional DST spring-forward gaps**: When a calendar move on an aware `Pddt` lands inside a nonexistent local wall-clock gap, `Pddt` adjusts in the direction of movement (forward moves step after the gap; backward moves step before it).
- **Locked storage `unit`**: `add(...)`, `sub(...)`, and `+ Delta(...)` keep the index's `unit` and return `Pddt`. If an operation requires finer precision than the index's unit, it raises `ValueError`—call `as_unit("ns")` first; overflowing 64-bit storage raises `OverflowError`.
- **Host delegation**: Adding a pandas `DateOffset` delegates to pandas and returns a plain `pandas.DatetimeIndex` (use `Delta` or `Pddt` calendar methods to stay in `Pddt`). Fully delegated host methods such as `take` and `repeat` preserve pandas behavior and original host exceptions directly.

---

## Query calendar fields and `isocalendar()`

Check whether a member is a **property** or a **method** before calling it:

| Category | Members | Return type & `NaT` behavior |
| --- | --- | --- |
| **Properties** (no `()`) | `year`, `millisecond`, `tzinfo`, `tz_available`, `date`, `time`, `timetz`, `asi8`, `values_naive`, `pddt` (plus inherited pandas properties `month`, `day`, `hour`, `minute`, `second`, `microsecond`, `nanosecond`, `quarter`, `dayofyear`, `weekday`, `days_in_month`, `is_leap_year`) | `Index` / `ndarray` / metadata (`year` is integer or float Index when `NaT` is present in pandas). |
| **Calendar integer methods** (call with `()`) | `isoyear()`, `isoweek()`, `isoweekday()`, `day_of_month()`, `day_of_quarter()`, `days_in_quarter()`, `days_in_year()`, `days_bf_month()`, `days_bf_quarter()`, `days_bf_year()`, `leap_bt_year(...)`, `utcoffset_seconds()` | Integer `Index` (nullable `Int64` when `NaT` is present). |
| **Boolean methods** (call with `()`) | `is_long_year()`, `is_year(...)`, `is_quarter(...)`, `is_month(...)`, `is_day(...)`, `is_weekday(...)`, `is_first_of(...)`, `is_last_of(...)`, `is_start_of(...)`, `is_end_of(...)`, `is_dst()`, `is_past()`, `is_future()` | `bool` `pandas.Index` with `False` at `NaT` rows (`is_utc()` and `is_local()` return a single Python `bool`). Note that `is_long_year()` is a **method**, unlike the inherited `is_leap_year` property. |

Passing a missing target to match methods such as `is_month(...)` raises `TypeError`; unknown month or weekday names raise `ValueError`.

(pddt-query-month-with-missing-date)=
```python
from rstimes import Pddt

events = Pddt(["2024-02-29", None], unit="us")
print(events.is_month("February").tolist())
```

**Output**

```text
[True, False]
```

### ISO week calendar (`Int64` year, `UInt32` week & day)

`isocalendar()` returns a `pandas.DataFrame` indexed by the original `Pddt` (preserving its `name`). Because `Pddt` supports negative and wide years, the `year` column uses nullable `Int64`, while the `week` and `day` columns use nullable `UInt32`. Missing `NaT` rows produce `<NA>` in all three columns. Use `isoyear()` when you only need the signed ISO year:

(pddt-iso-week-year)=
```python
from rstimes import Pddt

dates = Pddt(["0000-01-01", None], unit="us", name="event")
print(dates.isocalendar()["year"].tolist())
```

**Output**

```text
[-1, <NA>]
```

---

## Find period boundaries, round clocks, and count crossed units

### First/last calendar day versus start/end instant

`to_first_of` / `to_last_of` (`"Y"`, `"Q"`, `"M"`, `"W"`) select the first or last day of the period while keeping the clock time. `to_start_of` / `to_end_of` (`"Y"`, `"Q"`, `"M"`, `"W"`, `"D"`, `"h"`, `"m"`, `"s"`, `"ms"`, `"us"`) move to the first or last representable tick of the period in the index's locked `unit`:

(reader-pddt-month-boundaries)=
```python
from rstimes import Pddt

source = Pddt(['2024-03-15 14:30'], unit='us')
first = source.to_first_of('M')
start = source.to_start_of('M')
last = source.to_last_of('M')
end = source.to_end_of('M')
print(first.strftime('%Y-%m-%d %H:%M:%S.%f').tolist()[0])
print(start.strftime('%Y-%m-%d %H:%M:%S.%f').tolist()[0])
print(last.strftime('%Y-%m-%d %H:%M:%S.%f').tolist()[0])
print(end.strftime('%Y-%m-%d %H:%M:%S.%f').tolist()[0])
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

### Round, ceil, floor, `fsp`, and `snap`

`round(freq)` rounds to the nearest fixed-frequency tick (ties to even), `floor(freq)` and `ceil(freq)` move down or up, and `fsp(precision)` truncates trailing fractional digits while keeping the index's `unit`:

(reader-pddt-second-grid)=
```python
from rstimes import Pddt

source = Pddt(['2024-02-29 12:00:01.567891'], unit='us')
rounded = source.round('s')
ceiling = source.ceil('s')
below = source.floor('s')
shortened = source.fsp(3)
print(rounded.strftime('%H:%M:%S.%f').tolist()[0])
print(ceiling.strftime('%H:%M:%S.%f').tolist()[0])
print(below.strftime('%H:%M:%S.%f').tolist()[0])
print(shortened.strftime('%H:%M:%S.%f').tolist()[0])
```

**Output**

```text
12:00:02.000000
12:00:02.000000
12:00:01.000000
12:00:01.567000
```

`snap(unit)` jumps to the nearest named period start, breaking exact midpoint ties toward the **later** boundary:

(reader-pddt-snap-tie)=
```python
from rstimes import Pddt

dates = Pddt(['1970-01-01 12:00'], unit='us')
print(dates.snap('D').isoformat().tolist())
```

**Output**

```text
['1970-01-02T00:00:00']
```

Under an exact standard `zoneinfo.ZoneInfo`, whole-second-invariant sub-second operations on `Pddt`—`millisecond`, `microsecond`, `nanosecond`, `fsp`, sub-second `floor`, `to_start_of`, `to_end_of`, `is_start_of`, and `is_end_of` for sub-second units dividing one second, as well as no-op `add(0)` / `sub(0)`—support wide years beyond `9999` without raising a spurious `OverflowError`. Non-no-op `ceil`, `round`, and `snap` continue to follow real regional timezone transitions, and custom `tzinfo` objects or `ZoneInfo` subclasses keep their per-row callbacks.

### Count crossed boundaries with `diff`

`diff(dtobj, unit, absolute=False, inclusive="one")` counts unit boundaries crossed between each row and a scalar or equal-length target (aware values use UTC coordinates; numeric targets are epoch seconds). Results with `NaT` rows return a nullable `Int64` `pandas.Index`; complete results return an ordinary integer `Index`.

(pddt-count-midnights-with-missing-date)=
```python
from rstimes import Pddt

events = Pddt(["2024-02-01", None], unit="us")
counts = events.diff("2024-01-31 23:59:59", "D")
print(counts.tolist())
```

**Output**

```text
[1, <NA>]
```

See [Pydt boundary counting](pydt.md#count-crossed-unit-boundaries-with-diff) for `inclusive="one" | "both" | "neither"`, [Pddt timezones and interop](pddt-timezones-interop.md), and the [Pddt API reference](../api/reference/rstimes/pddt/index.rst).
