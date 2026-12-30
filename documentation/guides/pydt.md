# Work with scalar dates using Pydt

`Pydt` is a `datetime.datetime` subclass with microsecond precision (years `1` through `9999`), calendar-aware moves, period boundaries, rounding grids, and boundary counting. Use `Pydt` for single timestamps; use [Pddt](pddt.md) or [Pldt](pldt.md) for columns.

---

## Create a `Pydt` from fields, epochs, or factories

Build a naive wall-clock `Pydt` from calendar fields, or pass `tzinfo` when the fields belong to a specific zone (see [Pydt timezones and interop](pydt-timezones-interop.md)):

(pydt-build-a-wall-clock)=
```python
from rstimes import Pydt

opening = Pydt(2024, 2, 29, 9, 30)
print(opening.isoformat())
```

**Output**

```text
2024-02-29T09:30:00
```

### Wall-clock coordinates versus Unix instants

Pick the epoch factory that matches both your input unit and whether your number is a UTC instant or a local 1970 wall clock:

| Entry point | Input unit & accepted types | Timezone rule | Fractional rounding | Return type |
| --- | --- | --- | --- | --- |
| `Pydt.fromseconds(seconds, tz=None)` | Seconds (`int`, `__index__`, 0D integer array, or standard binary `float`) | Decodes on a naive 1970 wall clock, then attaches `tz` without UTC conversion | **Rounds down to the earlier microsecond** (floors toward negative infinity) | `Pydt` (or subclass) |
| `Pydt.fromtimestamp(ts, tz=None)` / `utcfromtimestamp(ts)` | POSIX seconds since UTC epoch (`int`, `__index__`, 0D integer array, or standard binary `float`) | Converts UTC instant into `tz` (or naive local clock if `tz=None`; UTC for `utcfromtimestamp`) | **Rounds once to the nearest microsecond (ties to even)** | `Pydt` (or subclass) |
| `Pydt.frommicroseconds(us, tz=None)` | Whole microseconds (`int`, `__index__`, 0D integer array only; rejects floats including `1.0`) | Decodes on a naive 1970 wall clock, then attaches `tz` without UTC conversion | None (exact integers only) | `Pydt` (or subclass) |
| `from_unix_ms(ms)` (root helper) | Whole UTC milliseconds (`int`, `__index__`, 0D integer array only; rejects floats including `1.0`) | Interprets as UTC instant | None (exact integers only) | **UTC-aware `datetime.datetime`** (not `Pydt`) |

(pydt-clock-seconds-versus-unix-seconds)=
```python
from rstimes import Pydt

zone = "Asia/Shanghai"
wall = Pydt.fromseconds(0, zone)
instant = Pydt.fromtimestamp(0, zone)
print(wall.isoformat())
print(instant.isoformat())
```

**Output**

```text
1970-01-01T00:00:00+08:00
1970-01-01T08:00:00+08:00
```

Comparing all four factories on the same number `1` and on `-0.0000005` seconds highlights the unit, timezone, return-type, and rounding differences:

(pydt-compare-epoch-factories)=
```python
from rstimes import Pydt, from_unix_ms

print("fromseconds(1):     ", Pydt.fromseconds(1, "Asia/Tokyo").isoformat())
print("fromtimestamp(1):   ", Pydt.fromtimestamp(1, "Asia/Tokyo").isoformat())
print("frommicroseconds(1):", Pydt.frommicroseconds(1, "Asia/Tokyo").isoformat())
unix_dt = from_unix_ms(1)
print("from_unix_ms(1):    ", type(unix_dt).__name__, unix_dt.isoformat())

print("fromseconds(-0.5us):  ", Pydt.fromseconds(-0.0000005).isoformat())
print("fromtimestamp(-0.5us):", Pydt.fromtimestamp(-0.0000005, "UTC").isoformat())
```

**Output**

```text
fromseconds(1):      1970-01-01T00:00:01+09:00
fromtimestamp(1):    1970-01-01T09:00:01+09:00
frommicroseconds(1): 1970-01-01T00:00:00.000001+09:00
from_unix_ms(1):     datetime 1970-01-01T00:00:00.001000+00:00
fromseconds(-0.5us):   1969-12-31T23:59:59.999999
fromtimestamp(-0.5us): 1970-01-01T00:00:00+00:00
```

All four factories run independently of OS C runtime limits (avoiding Windows `OSError` on negative timestamps). All numeric slots reject `bool`, `Decimal`, `Fraction`, complex numbers, strings, binary buffers (`bytes`, `bytearray`, `memoryview`), and `__float__`-only objects with `TypeError`. Convert `Decimal` or `Fraction` explicitly (`float(...)` or `int(...)`) before calling. On the seconds factories that accept floats (`fromseconds`, `fromtimestamp`, `utcfromtimestamp`), `NaN` raises `ValueError` and `±inf` raises `OverflowError`; on the integer-only factories (`frommicroseconds` and `from_unix_ms`), any floating-point input—including `1.0`, `NaN`, and `±inf`—raises `TypeError`. Timestamps outside years `1..9999` raise `OverflowError` across all four factories. With `tz=None` on `fromtimestamp`, input validation finishes before resolving the process-local timezone (see [Pydt timezones and interop](pydt-timezones-interop.md)).

### Combine a date and a clock

`Pydt.combine(date, time)` defaults a missing date to today and a missing time to midnight; it keeps `time.tzinfo` unless you pass an explicit `tz`, and preserves `time.fold` in both cases:

(pydt-combine-calendar-and-clock)=
```python
from datetime import date, time

from rstimes import Pydt

meeting = Pydt.combine(
    date(2024, 5, 7), time(9, 30)
)
print(meeting.isoformat())
```

**Output**

```text
2024-05-07T09:30:00
```

### Choose a factory for other inputs

| Source | Factory | Key behavior |
| --- | --- | --- |
| Python `date` | `Pydt.fromdate(d)` | Reads year, month, day at `00:00:00`. |
| Python `datetime` | `Pydt.fromdatetime(dt, tz=...)` | Preserves clock; explicit `tz` reinterprets the wall clock in `tz`. |
| NumPy `datetime64` | `Pydt.fromdatetime64(tick)` | Reads declared NumPy unit and floors to whole microseconds (`ps`/`fs`/`as`/`generic` raise `ValueError`; years outside `1..9999` raise `OverflowError`). |
| Ordinal / ISO / day-of-year | `fromordinal`, `fromisocalendar`, `fromdayofyear` | Ordinal starts at `1` (`0001-01-01`). Values below `1` (such as `doy=0`, `week=0`, or `weekday=0`) raise `ValueError`; only upper out-of-range day-of-year or ISO week/weekday values clamp to the final valid day (for example, `fromdayofyear(2024, 367)` returns `2024-12-31`). |
| Text | `parse`, `fromisoformat`, `strptime` | See [Parse dates](parsing.md). |
| Current clock | `now(tz)`, `today()`, `utcnow()` | `now()`/`today()` return naive local time; `utcnow()` returns aware UTC. |

Integer factories and date fields accept `int` and `__index__` objects (read once, including 0D integer arrays) and reject `bool` and floats with `TypeError`.

---

## Positional-only `self` and `copy.replace`

81 native `Pydt` instance methods (out of 84 native members on the immutable native base, alongside the 3 read-only properties `quarter`, `millisecond`, and `tz`) accept `self` as **positional-only**. Call them on an instance (`dt.is_year(year=2024)`) or pass the instance positionally (`Pydt.is_year(dt, year=2024)`); passing `self=` as a keyword argument raises `TypeError`:

(pydt-positional-only-self)=
```python
from copy import replace
from rstimes import Pydt

dt = Pydt(2024, 5, 7)
print(dt.is_year(year=2024))
print(Pydt.is_year(dt, year=2024))
print(replace(dt) is dt)
```

**Output**

```text
True
True
True
```

`Pydt.__replace__` backs `copy.replace(dt, **changes)` using `replace()` rules and may reuse `self` when no field changes.

---

## Shift calendar dates and replace fields

### Clamping selectors (`to_datetime`, `to_next_month`) versus strict `replace`

Calendar selectors clamp days within the valid `1..31` field domain to the target month's last valid day (for example, `month=2, day=31` becomes `Feb 29`, while `day=0` or `day=32` raises `ValueError`; `None` keeps the current field and `0` explicitly sets a clock field to zero). Standard `replace(...)` is strict and raises `ValueError` on invalid combinations such as February 31 or `year=10000`:

(pydt-select-day-in-short-month)=
```python
from rstimes import Pydt

start = Pydt(2024, 1, 31, 16, 30)
result = start.to_datetime(month=2, day=31)
print(result.isoformat())
```

**Output**

```text
2024-02-29T16:30:00
```

(reader-pydt-month-and-fields)=
```python
from rstimes import Pydt

source = Pydt.parse('2024-01-31 14:30')
moved = source.to_next_month()
edited = source.to_datetime(month=2, day=31, hour=9)
print(moved.strftime('%Y-%m-%d %H:%M'))
print(edited.strftime('%Y-%m-%d %H:%M'))
```

**Output**

```text
2024-02-29 14:30
2024-02-29 09:30
```

| Method family | Action |
| --- | --- |
| `to_year`, `to_quarter`, `to_month` | Move by a signed offset and optionally pin month/day inside the target period (`to_quarter` month is `1..3`). |
| `to_weekday`, `to_day` | Move by weeks or days (Monday = `0`). |
| `to_curr_*`, `to_prev_*`, `to_next_*` | Jump to the current, previous, or next period. |
| `to_monday` … `to_sunday`, `to_yesterday`, `to_tomorrow` | Pick a weekday in the current week or an adjacent calendar day. |
| `add(...)`, `sub(...)` | Apply whole integer calendar and clock amounts (combines relative months first, then days/clock). |

(pydt-add-two-calendar-days)=
```python
from rstimes import Pydt

due = Pydt(2024, 2, 28, 9)
moved = due.add(days=2)
print(moved.isoformat())
```

**Output**

```text
2024-03-01T09:00:00
```

Keep three boundaries in mind:

- **Year range exceptions (`OverflowError` vs `ValueError`)**: When valid relative moves (`add`, `sub`, `to_year`, `to_month`, `to_day`, etc.) or `Pydt + Delta(...)` / `Pydt - Delta(...)` compute a result outside years `1` through `9999`, they raise `OverflowError`. Passing an explicit out-of-range calendar field value—such as `Pydt(10000, 1, 1)`, `replace(year=10000)`, `to_date(year=10000)`, `to_datetime(year=10000)`, `fromisocalendar(10000, 1, 1)`, or `fromdayofyear(10000, 1)`—raises `ValueError`.
- **DST spring-forward gap**: When a calendar move on a regional-timezone `Pydt` lands inside a nonexistent wall-clock gap, `Pydt` adjusts in the direction of movement (for example, moving forward across `2024-03-10 02:30` in `"America/New_York"` lands at `03:30-04:00`, while moving backward lands at `01:30-05:00`).
- **Fractional shifts**: Use [`Delta`](delta.md) with natural infix syntax (`start + Delta(...)`) for fractional or nanosecond adjustments (`Pydt` rounds the final result once to microseconds, ties to even).

### Inspect calendar properties

Properties such as `day_of_year`, `days_in_month`, `quarter`, `millisecond`, `tz`, and `is_leap_year` read calendar metadata directly without parentheses, whereas `is_long_year()` (53-week ISO year check) and `weekday()` (`0` = Monday, matching Python `datetime`) are methods and must be called with `()`:

(pydt-read-day-of-year)=
```python
from rstimes import Pydt

value = Pydt(2024, 2, 29)
print(value.day_of_year)
```

**Output**

```text
60
```

---

## Find period boundaries, snap or round clocks, and count crossed boundaries

### First/last calendar day versus start/end instant

`to_first_of` and `to_last_of` (for example `Y`, `Q`, `M`, `W`, or named months) pick the first or last calendar day while keeping the clock time. `to_start_of` and `to_end_of` (for example `Y`, `Q`, `M`, `W`, `D`, `h`, `m`/`min`, `s`, `ms`, `us`, `ns`, or named months) jump to the first or last valid microsecond instant of the period (see the [Pydt API reference](../api/reference/rstimes/pydt/index.rst) for all accepted unit tokens). `normalize()` moves to local midnight.

(pydt-start-of-month)=
```python
from rstimes import Pydt

value = Pydt(2024, 2, 15, 14, 30)
print(value.to_first_of("M").isoformat())
print(value.to_start_of("M").isoformat())
print(value.to_start_of("h").isoformat())
```

**Output**

```text
2024-02-01T14:30:00
2024-02-01T00:00:00
2024-02-15T14:00:00
```

(reader-pydt-month-boundaries)=
```python
from rstimes import Pydt

source = Pydt.fromisoformat('2024-03-15 14:30')
first = source.to_first_of('M')
start = source.to_start_of('M')
last = source.to_last_of('M')
end = source.to_end_of('M')
print(first.strftime('%Y-%m-%d %H:%M:%S.%f'))
print(start.strftime('%Y-%m-%d %H:%M:%S.%f'))
print(last.strftime('%Y-%m-%d %H:%M:%S.%f'))
print(end.strftime('%Y-%m-%d %H:%M:%S.%f'))
print(first.is_first_of('M'), first.is_start_of('M'))
```

**Output**

```text
2024-03-01 14:30:00.000000
2024-03-01 00:00:00.000000
2024-03-31 14:30:00.000000
2024-03-31 23:59:59.999999
True False
```

Valid nonmatches on `is_first_of` / `is_last_of` / `is_start_of` / `is_end_of` return `False`; unknown or empty unit names raise `ValueError`. On regional-timezone `Pydt` values, `to_start_of`, `to_end_of`, `is_start_of`, and `is_end_of` validate only the requested endpoint side against years `1` through `9999`. For example, `Pydt(9999, 12, 27, tzinfo="America/New_York").to_start_of("W")` returns `9999-12-27T00:00:00-05:00` and `.is_start_of("W")` returns `True` (`.is_end_of("W")` returns `False`), while only requesting the out-of-range end side via `.to_end_of("W")` raises `OverflowError`.

### Round, floor, ceil, snap, and truncate fractional seconds (`fsp`)

- `round(freq)` rounds to the nearest fixed-frequency tick (`D`, `h`, `m`/`min`, `s`, `ms`, `us`, `ns`), breaking midpoint ties to even.
- `floor(freq)` and `ceil(freq)` move to the tick at or before / at or after the timestamp.
- `snap(unit=...)` jumps to the nearest named period boundary (including weekday and month names), breaking ties toward the **later** boundary.
- `fsp(n)` truncates fractional seconds to `n` decimal places (`0` clears microseconds; `>= 6` keeps all 6 microsecond digits; negative values raise `ValueError`).

(pydt-nearest-second-midpoint)=
```python
from rstimes import Pydt

value = Pydt(2024, 1, 1, 0, 0, 10, 500000)
print(value.round("s").isoformat())
print(value.snap(unit="s").isoformat())
```

**Output**

```text
2024-01-01T00:00:10
2024-01-01T00:00:11
```

(reader-pydt-second-grid)=
```python
from rstimes import Pydt

source = Pydt.fromisoformat('2024-02-29 12:00:01.567891')
rounded = source.round('s')
ceiling = source.ceil('s')
below = source.floor('s')
shortened = source.fsp(3)
print(rounded.strftime('%H:%M:%S.%f'))
print(ceiling.strftime('%H:%M:%S.%f'))
print(below.strftime('%H:%M:%S.%f'))
print(shortened.strftime('%H:%M:%S.%f'))
```

**Output**

```text
12:00:02.000000
12:00:02.000000
12:00:01.000000
12:00:01.567000
```

(pydt-truncate-fractional-value)=
```python
from rstimes import Pydt

value = Pydt(2024, 1, 1, microsecond=123456)
print(value.fsp(3).isoformat())
```

**Output**

```text
2024-01-01T00:00:00.123000
```

### Count crossed unit boundaries with `diff`

Standard `late - early` follows Python `datetime` subtraction: when both `Pydt` values share the same `tzinfo` object, it measures wall-clock difference (`24h` between noon before and noon after a 23-hour spring-forward day), whereas converting both to UTC first (`late.tz_convert("UTC") - early.tz_convert("UTC")`) gives true elapsed time (`23h`). By contrast, `diff(dtobj, unit, absolute=False, inclusive="one")` subtracts `dtobj`'s unit bucket from `self`'s (supported units: `Y`, `Q`, `M`, `W`, `D`, `h`, `m`/`min`, `s`, `ms`, `us`) and compares aware values in UTC coordinates (`late.diff(early, "h")` returns `23`). Both operands must be naive or both aware:

(pydt-count-crossed-midnights)=
```python
from rstimes import Pydt

early = Pydt(2024, 1, 31, 23, 59, 59)
late = Pydt(2024, 2, 1)
print(late.diff(early, "D"))
```

**Output**

```text
1
```

Control endpoint inclusion with `inclusive` (applied after `absolute=True` if set):

- `"one"` (default): exact bucket difference (`3` for Jan 1 → Jan 4; `0` on the same day).
- `"both"`: adds 1 to the magnitude (`4` for Jan 1 → Jan 4; `1` on the same day; `-4` for Jan 4 → Jan 1).
- `"neither"`: subtracts 1 from the magnitude (`2` for Jan 1 → Jan 4; `-1` on the same day; `-2` for Jan 4 → Jan 1—it is not clamped at `0`).

Continue with [Pydt timezones, formatting, and interop](pydt-timezones-interop.md) or the [Pydt API reference](../api/reference/rstimes/pydt/index.rst).
