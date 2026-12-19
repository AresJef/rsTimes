# Pddt calendar, boundaries, and queries

Use `Pddt`'s calendar methods to move every timestamp in a pandas index while keeping its fixed storage `unit`, timezone, `name`, and `NaT` positions.

---

## Shift calendar dates and replace fields

### Positional per-row selectors (`to_date`, `to_datetime`, `to_time`)

Pass a scalar field to apply one value to all rows, or a 1-D collection of the exact same length to pair **by position** (pandas Series index labels are ignored). `to_date` and `to_datetime` clamp days within the valid `1..31` range to the target month's last valid day (values outside `1..31`, such as `day=0` or `day=32`, raise `ValueError`); `None` keeps the existing field.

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

Use `events.pddt.replace(...)` for strict calendar-field replacement (raising `ValueError` on invalid combinations). Direct `events.replace(...)` does not replace calendar fields: on pandas 2.3 and 3.0 it raises `AttributeError` (`pandas.DatetimeIndex` has no `.replace` method), whereas on pandas 3.1+ it calls inherited `Index.replace(...)`, which replaces whole values and returns a plain `pandas.DatetimeIndex` (passing field keywords such as `day=1` raises `TypeError`; see [pandas host differences](../api/host-pandas.md)). Setting `microsecond` clears the nanosecond tail unless `nanosecond` is also passed; setting `nanosecond` alone preserves existing microseconds:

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

### Period steps, `add`/`sub`, DST gaps, and pandas `DateOffset`

`to_year`, `to_quarter`, `to_month`, `to_weekday`, and `to_day` (plus `to_curr_*`, `to_prev_*`, `to_next_*`) shift by signed calendar periods (`0` = Monday; quarter months are `1..3`):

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

Keep three rules in mind:

- **Fixed storage `unit`**: `add(...)`, `sub(...)`, and `+ Delta(...)` preserve the index's `unit` and return `Pddt`. If an operation requires finer precision than the index's unit, it raises `ValueError`—call `as_unit("ns")` first.
- **Regional DST spring-forward gaps**: When a calendar move on an aware `Pddt` lands inside a nonexistent local wall-clock gap, `Pddt` adjusts in the direction of movement (forward moves shift forward past the gap; backward moves shift backward).
- **pandas `DateOffset` delegation**: Adding a pandas `DateOffset` delegates to pandas and returns a plain `pandas.DatetimeIndex` rather than `Pddt`. Use `Delta` or `Pddt` calendar methods when you want to stay in `Pddt`.

---

## Query calendar fields and `isocalendar()`

Boolean queries such as `is_month`, `is_weekday`, `is_first_of`, and `is_start_of` return a `bool` `pandas.Index` where `NaT` rows evaluate to `False`. Passing a missing target raises `TypeError`; unknown month/weekday names raise `ValueError`.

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

`isocalendar()` returns a `pandas.DataFrame` indexed by the original `Pddt` (preserving its `name`). Because `Pddt` supports negative/wide years, the `year` column uses nullable `Int64`. The `week` and `day` columns use nullable `UInt32`. Missing `NaT` rows produce `<NA>` in all three columns. Use `isoyear()` when you only need the year:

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

`to_first_of` / `to_last_of` (`Y`, `Q`, `M`, `W`) select the first or last day of the period while keeping the clock time. `to_start_of` / `to_end_of` (`Y`, `Q`, `M`, `W`, `D`, `h`, `m`, `s`, `ms`, `us`) move to the first or last representable tick of the period in the index's `unit`:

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
