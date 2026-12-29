# Build a Polars date column with Pldt

`Pldt` is a `polars.Series` subclass with locked `Datetime` storage (`"ms"`, `"us"`, or `"ns"`), one optional timezone in its dtype, and Polars' independent `null` validity mask. Install the [Polars extra](../getting-started/install.md) (`python -m pip install "rsTimes[polars]"`), and import `rstimes.pldt` or `Pldt` to register the `.pldt` accessor on both `Pldt` and ordinary Polars `Series` and `Expr` objects.

**Eager `Series.pldt` versus lazy `Expr.pldt`**:
- **`Pldt` and `Series.pldt`** execute immediately and return `Pldt`, `polars.Series` / `polars.DataFrame`, a NumPy `ndarray` (`datetime()` and `timetz`), or column metadata (`tzinfo`, `tz_available` `set`, and `is_utc()` / `is_local()` `bool`). Errors raise Python `ParseError`, `ValueError`, `TypeError`, or `OverflowError` directly.
- **`Expr.pldt`** builds a native Polars `Expr` for `DataFrame` / `LazyFrame` queries and reports schema-planning or row-evaluation errors as `polars.exceptions.ComputeError` (see [Build and run Polars date expressions](expressions.md)).

---

## Parse a text column

Pass a 1-D collection to `Pldt(...)` or call `.pldt.parse(...)` on an existing Polars `Series`. To parse a DataFrame column inside a query, select that Series explicitly or switch to [Polars expressions](expressions.md).

(pldt-parse-event-series)=
```python
import polars as pl
import rstimes.pldt
text = pl.Series("event", ["29/02/2024", None])
events = text.pldt.parse(dayfirst=True)
print(events.isoformat().to_list())
```

**Output**

```text
['2024-02-29T00:00:00', None]
```

Pass a complete `default` date when text omits date fields. Recognized missing markers (`None`, `float("nan")`, typed NumPy `NaT`, and the exact strings `""`, `"NaT"`, `"NAT"`, `"nat"`, `"NaN"`, `"NAN"`, `"nan"`) become `null`. Unrecognized text, invalid UTC offsets, or unavailable registered timezones raise `ParseError` (which subclasses `RstimesError` and `ValueError`; catch `ParseError` before `ValueError`). Pass `strict=True` to reject impossible calendar days such as `"2024-02-31"` instead of clamping them.

---

## Use the registered `.pldt` accessor

Read `.pldt` as a property on a `Pldt` or ordinary `polars.Series` (never construct the namespace class directly). Library-owned `Pldt.pldt` mirrors `Series.pldt`, keeping date methods like `.pldt.replace(...)` separate from inherited `Series.replace(...)` and Polars `.dt`:

(ref-pldt-native-registered-accessor)=
```python
from rstimes import Pldt
events = Pldt(["2024-02-29", None], unit="us", name="event")
days = events.pldt.day
print(days.to_list())
```

**Output**

```text
[29, None]
```

---

## Choose the storage unit, handle bare ticks, and preserve valid endpoints

Every `Pldt` keeps a locked `unit` of `"ms"`, `"us"`, or `"ns"` (Polars has no `"s"` `Datetime` storage) across ordinary operations. Pass a 1-D sequence, generator, array, or `Series` (wrap a scalar in a 1-element list, or use `size=...` on a factory); non-1-D arrays, nested rows, mappings, sets, DataFrames, and unsupported temporal dtypes raise `ValueError` or `TypeError`.

### Bare integer ticks versus floats and strict input roles

- **Bare-tick collections (`Pldt([...])`, `Pldt.parse(...)`)**: integer ticks (including `__index__` objects and 0D integer arrays) are accepted in `unit`, and `float("nan")` becomes `null`. Any non-`NaN` float such as `1.0` or `±inf` raises `TypeError`—use `fromseconds(...)` when your floats represent seconds.
- **Rejected input types**: `bool`, `Decimal`, `Fraction`, complex numbers, binary buffers (`bytes`, `bytearray`, `memoryview`), and `__float__`-only objects raise `TypeError` before dispatch (even on empty inputs). Convert `Decimal` or `Fraction` explicitly (`float(...)` or `int(...)`) and decode binary buffers to `str` first.

### Initial `unit` inference

| Input with no explicit `unit` | Initial storage `unit` |
| --- | --- |
| Native Polars `Datetime` | Source column's `"ms"`, `"us"`, or `"ns"` unit. |
| Native `Date`, coarser NumPy dates (such as `"s"` or `"D"`), or empty / all-missing untyped input | `"ms"`. |
| Date strings and Python `datetime` values | `"us"` (7–9 fractional digits in text, including trailing zeros, select `"ns"`). |
| Bare integer ticks (or typed float arrays) | `"ns"`. |

Construction raises `ValueError` if an input contains finer sub-unit digits than an explicit `unit`, and `OverflowError` if a timestamp exceeds signed 64-bit storage for that unit.

Because Polars tracks `null` in a separate validity bitmap, `-(2**63)` stays a valid timestamp rather than becoming missing data. NumPy and NumPy-backed pandas reserve `-(2**63)` for `NaT`, so default `to_pandas()` rejects a valid `-(2**63)` tick with `OverflowError`, whereas Arrow-backed `to_pandas(use_pyarrow_extension_array=True)` preserves both `-(2**63)` and `null` (see [export, interop, and state](pldt-interop-state.md)):

(pldt-read-independent-null-mask)=
```python
from rstimes import Pldt
events = Pldt([-(2**63), None], unit="ns", name="event")
print(events.to_physical().to_list())
print(events.is_null().to_list())
```

**Output**

```text
[-9223372036854775808, None]
[False, True]
```

---

## Convert to a coarser or finer unit

Call `as_unit("ms" | "us" | "ns")` on a `Pldt` or `.pldt.as_unit(...)` on an ordinary Polars `Datetime` `Series` to change resolution while keeping name, timezone, and `null` positions. Default `round_ok=True` floors toward the earlier tick (including negative timestamps); `round_ok=False` raises `ValueError` at the first inexact row, and signed 64-bit overflow always raises `OverflowError`:

(pldt-floor-unit-conversion)=
```python
from rstimes import Pldt
events = Pldt([1500, -1500, None], unit="ns")
coarse = events.as_unit("us")
print(coarse.to_physical().to_list())
```

**Output**

```text
[1, -2, None]
```

(pldt-series-as-unit)=
```python
import polars as pl
import rstimes.pldt
source = pl.Series("event", [-1500, None], dtype=pl.Datetime("ns", "UTC"))
coarse = source.pldt.as_unit("us")
print(coarse.to_physical().to_list())
```

**Output**

```text
[-2, None]
```

---

## Choose a factory for structured inputs

Class factories on `Pldt` repeat a scalar when you pass `size`; omit `size` for a sequence or `Series`. Multi-component factories broadcast scalars to the shared length and reject mismatched lengths with `ValueError`.

| Input source | Factory and rule |
| --- | --- |
| Calendar date | `fromdate`: midnight on that calendar date; drops any source timezone. |
| Python or Polars datetime | `fromdatetime`: preserves the source instant when `tz` is omitted; an explicit `tz` reinterprets the source wall clock in that zone. |
| NumPy `datetime64` | `fromdatetime64`: decodes the array's declared unit and step multiplier into `"ms"`, `"us"`, or `"ns"` (`ps`/`fs`/`as` and non-`NaT` generic raise `ValueError`). |
| ISO 8601 text | `fromisoformat`: validates ISO strings, requires lossless fit in `unit`, and raises `ParseError` on bad text. |
| Formatted text | `strptime`: compiles the format upfront—invalid or conflicting directives (such as `"%G"` without `"%V"`) raise `ValueError` even on empty inputs—truncates `%f` to `unit`, and raises `ParseError` on bad text. |
| Current clock | `now` and `today` sample the local clock once and repeat across `size`; `utcnow` returns aware UTC. |

### Wall-clock epoch coordinates vs POSIX instants

`fromseconds` and `frommicroseconds` decode numbers as wall-clock fields since `1970-01-01 00:00:00` and then attach `tz`. `fromtimestamp` treats numbers as POSIX UTC seconds and converts that instant into `tz` (or local wall clock if omitted); `utcfromtimestamp` returns aware UTC.

- `fromseconds`, `fromtimestamp`, and `utcfromtimestamp` accept integers (`__index__`) and binary floats: `float("nan")` becomes `null`, `±inf` raises `OverflowError`, and fractional seconds that cannot fit cleanly in the chosen `unit` raise `ValueError` (choose a finer `unit` or call `as_unit(...)` explicitly).
- `frommicroseconds` requires whole integers (`__index__`, plus `float("nan")` → `null`) and rejects non-`NaN` floats such as `1.0` with `TypeError`.

All four work on `Pldt` and on numeric Polars `Series` via `.pldt`, preserving column name and `null` positions:

(pldt-attach-or-convert-epoch)=
```python
from rstimes import Pldt
wall = Pldt.fromseconds(0, size=1, tz="Asia/Shanghai")
instant = Pldt.fromtimestamp(0, size=1, tz="Asia/Shanghai")
print(wall.isoformat().to_list())
print(instant.isoformat().to_list())
```

**Output**

```text
['1970-01-01T00:00:00+08:00']
['1970-01-01T08:00:00+08:00']
```

(reader-pldt-three-epoch-inputs)=
```python
from rstimes import Pldt
clock = Pldt.fromseconds(0, tz='Asia/Tokyo', size=1, unit='us')
instant = Pldt.fromtimestamp(0, tz='Asia/Tokyo', size=1, unit='us')
microsecond = Pldt.frommicroseconds(1, tz='Asia/Tokyo', size=1, unit='us')
print(clock.isoformat().to_list()[0])
print(instant.isoformat().to_list()[0])
print(microsecond.isoformat().to_list()[0])
```

**Output**

```text
1970-01-01T00:00:00+09:00
1970-01-01T09:00:00+09:00
1970-01-01T00:00:00.000001+09:00
```

(pldt-series-fromseconds)=
```python
import polars as pl
from rstimes import Pldt
seconds = pl.Series("seconds", [1, None, -1])
dates = seconds.pldt.fromseconds(unit="ms")
print(dates.to_physical().to_list())
```

**Output**

```text
[1000, None, -1000]
```

(pldt-series-frommicroseconds)=
```python
import polars as pl
import rstimes.pldt
source = pl.Series('event', [1, None, -1])
dates = source.pldt.frommicroseconds(unit='ns')
print(dates.to_physical().to_list())
```

**Output**

```text
[1000, None, -1000]
```

(pldt-series-fromtimestamp)=
```python
import polars as pl
import rstimes.pldt
source = pl.Series('event', [0, None])
dates = source.pldt.fromtimestamp(tz='Asia/Tokyo', unit='us')
print(dates.dt.strftime('%Y-%m-%d %H:%M %z').to_list())
```

**Output**

```text
['1970-01-01 09:00 +0900', None]
```

### Calendar coordinates and out-of-range ticks

`fromordinal` uses the proleptic Gregorian calendar (`1` is `0001-01-01`; `0` is `0000-12-31`, `-1` is `0000-12-30`; zero and negative ordinals are supported without a lower bound of `1`). `fromdayofyear(year, doy)` supports zero and negative years, rejects `doy < 1` with `ValueError`, and clamps overly large `doy` to December 31 of that year. `fromisocalendar(year, week, weekday)` supports zero and negative ISO years, numbers weekdays Monday=`1`..Sunday=`7`, rejects `week < 1` or `weekday < 1` with `ValueError`, clamps overly large `week` to the year's final ISO week while preserving a valid `weekday` (for example, `(2024, 54, 1)` gives Monday `2024-12-23`), and clamps `weekday > 7` to Sunday (`7`, e.g., `(2024, 54, 9)` gives Sunday `2024-12-29`). When you pass explicit `size=0` to `fromordinal`, `fromisocalendar`, or `fromdayofyear`, `rsTimes` validates argument types, shapes, low values (such as `doy < 1`), and DST policies first, then returns an empty column without raising spurious overflow errors on wide scalar years (for example, `Pldt.fromdayofyear(2**63 - 1, 1, size=0, unit="us")`). Native unsigned integer Series (including `UInt128`) work when values fit in signed 64-bit storage:

(pldt-unsigned-calendar-columns)=
```python
import polars as pl
from rstimes import Pldt
years = pl.Series("year", [2024, 2023, None], dtype=pl.UInt16)
days = pl.Series([60, 60, None], dtype=pl.UInt8)
events = years.pldt.fromdayofyear(days)
print(events.isoformat().to_list())
```

**Output**

```text
['2024-02-29T00:00:00', '2023-03-01T00:00:00', None]
```

(pldt-locate-wide-tick)=
An integer outside signed 64-bit capacity raises `OverflowError` naming the zero-based failing row (`data[i]`):

(pldt-wide-tick-error)=
```python
import polars as pl
from rstimes import Pldt
ticks = pl.Series("event", [0, None, 2**63], dtype=pl.UInt64)
try:
    Pldt(ticks, unit="ns")
except OverflowError as error:
    print(error)
```

**Output**

```text
Pldt(): data[2]: numeric date tick exceeds signed64
```

### Combine dates with clock columns

`combine` pairs a date input with a Python `time` or nanosecond-precision Polars `Time` Series:

(pldt-combine-precise-clock)=
```python
from datetime import date
import polars as pl
from rstimes import Pldt
clock = pl.Series("clock", [34_200_000_000_123, None], dtype=pl.Int64).cast(pl.Time)
events = Pldt.combine(date(2024, 1, 2), clock)
print(events.isoformat().to_list())
```

**Output**

```text
['2024-01-02T09:30:00.000000123', None]
```

(reader-series-combine-clock)=
```python
from datetime import date, time
import polars as pl
import rstimes.pldt
source = pl.Series('event', [date(2024, 2, 29), date(2024, 3, 1)])
dates = source.pldt.combine(time(9, 30), unit='us')
print(dates.isoformat().to_list())
```

**Output**

```text
['2024-02-29T09:30:00', '2024-03-01T09:30:00']
```

(pldt-other-date-factory-roles)=
### Reinterpret source zones, ISO text, formatted text, and NumPy dates

Passing `tz` to `fromdatetime` reinterprets the source wall clock in that zone. To preserve the original UTC instant while changing the timezone, **omit `tz`** in `fromdatetime(...)` and chain `.tz_convert(...)` (for example, `Pldt.fromdatetime([source]).tz_convert("Asia/Tokyo")` gives `1970-01-01T09:00:00+09:00`). `fromisoformat`, `strptime`, and `fromdatetime64` decode ISO 8601 strings, custom formats, and NumPy `datetime64` multipliers (such as `3ms`):

(reader-pldt-datetime-source-zone)=
```python
from datetime import datetime, timezone
from rstimes import Pldt
source = datetime(1970, 1, 1, tzinfo=timezone.utc)
original = Pldt.fromdatetime(source, size=1)
new_zone = Pldt.fromdatetime(source, tz='Asia/Tokyo', size=1)
print(original.isoformat().to_list()[0])
print(new_zone.isoformat().to_list()[0])
```

**Output**

```text
1970-01-01T00:00:00+00:00
1970-01-01T00:00:00+09:00
```

(reader-series-datetime-source-zone)=
```python
import polars as pl
import rstimes.pldt
source = pl.Series('event', [0], dtype=pl.Datetime('us', 'UTC'))
original = source.pldt.fromdatetime()
new_zone = source.pldt.fromdatetime(tz='Asia/Tokyo')
print(original.isoformat().to_list()[0])
print(new_zone.isoformat().to_list()[0])
```

**Output**

```text
1970-01-01T00:00:00+00:00
1970-01-01T00:00:00+09:00
```

(reader-pldt-iso-text)=
```python
from rstimes import Pldt
dates = Pldt.fromisoformat(['2024-02-29T03:04:05'], unit='us')
print(dates.isoformat().to_list())
```

**Output**

```text
['2024-02-29T03:04:05']
```

(reader-series-iso-text)=
```python
import polars as pl
import rstimes.pldt
raw = pl.Series('event', ['2024-02-29T03:04:05', None])
dates = raw.pldt.fromisoformat(unit='us')
print(dates.isoformat().to_list())
```

**Output**

```text
['2024-02-29T03:04:05', None]
```

(reader-pldt-formatted-text)=
```python
from rstimes import Pldt
dates = Pldt.strptime(['1970-01-01 00:00:00.123456789'], '%Y-%m-%d %H:%M:%S.%f', unit='ns')
print(dates.to_physical().to_list())
```

**Output**

```text
[123456789]
```

(pldt-series-strptime)=
```python
import polars as pl
import rstimes.pldt
source = pl.Series('event', ['1970-01-01 00:00:00.123456789', None])
dates = source.pldt.strptime('%Y-%m-%d %H:%M:%S.%f', unit='ns')
print(dates.to_physical().to_list())
```

**Output**

```text
[123456789, None]
```

(reader-pldt-numpy-date-input)=
```python
import numpy as np
from rstimes import Pldt
source = np.array([1, 2], dtype='datetime64[3ms]')
dates = Pldt.fromdatetime64(source)
print(dates.to_physical().to_list())
```

**Output**

```text
[3, 6]
```

---

## Generate a date range

`Pldt.date_range` builds a `Pldt` schedule from any two of `start`, `end`, and `periods` with `freq`, or all three with `freq=None` to subdivide on the integer tick grid (only `start` may be positional).

**Endpoint rules for `start` and `end`**:
- `None` omits that boundary.
- Text strings (parsed by `rsTimes`), date/datetime values, or bare integer ticks (`__index__` / 0D integer arrays, default `"ns"`) are accepted.
- Non-`NaN` floats such as `1.0` or `±inf` raise `TypeError` (and `bool` raises `TypeError` in any numeric slot).
- Missing values (`float("nan")`, `NaT`, `pd.NA`) raise `ValueError`.

Calendar `"D"` preserves local wall clock across DST (use `"24h"` for fixed elapsed hours); `inclusive` accepts `"both"`, `"left"`, `"right"`, or `"neither"`, and all supplied endpoints must fit `unit` even when excluded or `periods=0` (`normalize=True` zeroes the clock before the endpoint check):

(pldt-local-daily-schedule)=
```python
from rstimes import Pldt
schedule = Pldt.date_range(
    "2024-03-09 12:00", periods=3, freq="D", tz="America/New_York",
)
print(schedule.isoformat().to_list())
```

**Output**

```text
['2024-03-09T12:00:00-05:00', '2024-03-10T12:00:00-04:00', '2024-03-11T12:00:00-04:00']
```

(pldt-subdivide-nanos-range)=
```python
from rstimes import Pldt
points = Pldt.date_range(0, end=5, periods=4, unit="ns", name="tick")
print(points.to_physical().to_list())
```

**Output**

```text
[0, 1, 3, 5]
```

(pldt-choose-range-frequency)=
### Built-in frequencies vs optional pandas offsets

Fixed ticks, calendar days, anchored frequencies (`W-MON`, `ME`), and static business rules run with only the Polars extra. Semi-month starts (`SMS`) accept anchors `2..27` (`SMS-1` raises `ValueError`, even for `periods=0`), while semi-month ends (`SME`) accept `1..27`:

(pldt-semi-month-range)=
```python
from rstimes import Pldt
schedule = Pldt.date_range("2024-01-01", periods=3, freq="SME-1", unit="us")
print(schedule.isoformat().to_list())
```

**Output**

```text
['2024-01-01T00:00:00', '2024-01-31T00:00:00', '2024-02-01T00:00:00']
```

Custom business calendars, business hours, general `DateOffset` objects, and 52/53-week fiscal offsets delegate to pandas (`ImportError` if pandas is absent):

(pldt-custom-holiday-range)=
```python
import pandas as pd
from rstimes import Pldt
workdays = pd.offsets.CustomBusinessDay(
    weekmask="Mon Wed Fri", holidays=["2024-01-03"],
)
schedule = Pldt.date_range("2024-01-01", periods=3, freq=workdays)
print(schedule.day.to_list())
```

**Output**

```text
[1, 5, 8]
```

See also [Pldt operations](pldt-operations.md), [Pldt timezones](pldt-timezones.md), [Pldt interop and state](pldt-interop-state.md), and [Polars expressions](expressions.md).
