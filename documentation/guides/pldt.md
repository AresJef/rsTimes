# Build a Polars date column with Pldt

`Pldt` is a `polars.Series` subclass with `Datetime` storage (`"ms"`, `"us"`, or `"ns"`), one optional timezone in its dtype, and Polars' independent `null` validity mask. Install the Polars extra (`python -m pip install "rsTimes[polars]"`), and import `rstimes.pldt` or `Pldt` to register the `.pldt` accessor on both `Pldt` and ordinary Polars `Series` / `Expr` objects.

## Parse a text column

Pass a one-dimensional collection to `Pldt(...)` or call `.pldt.parse(...)` on an existing Polars `Series`. To parse a DataFrame column, select that Series explicitly or switch to [Polars expressions](expressions.md).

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

Supply a complete `default` date when text omits year, month, or day fields. Recognized missing markers stay `null` in place, and unrecognized text raises `ParseError`. Set `strict=True` to reject out-of-range calendar fields instead of fitting them to valid bounds.

## Use the registered `.pldt` accessor

Access `.pldt` as a property on a `Pldt` or an ordinary `polars.Series`—never call the namespace class directly. `Pldt.pldt` is library-owned and exposes the same Series date namespace as `Series.pldt`, keeping date-field methods such as `.pldt.replace(...)` separate from Polars' inherited `Series.replace(...)` value-replacement method and Polars' native `.dt` namespace.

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

## Choose the storage unit and preserve valid endpoints

Every `Pldt` has a fixed `unit` of `"ms"`, `"us"`, or `"ns"` (Polars does not support `"s"` `Datetime` storage). Ordinary operations preserve the existing `unit` instead of silently changing resolution.

| Input with no explicit `unit` | Initial storage `unit` |
| --- | --- |
| Native Polars `Datetime` | The source column's `"ms"`, `"us"`, or `"ns"` unit. |
| Native `Date`, coarser NumPy dates, or empty / all-missing untyped input | `"ms"`. |
| Date strings and Python `datetime` values | `"us"` (7–9 fractional digits in text, including trailing zeros, select `"ns"`). |
| Bare integer ticks | `"ns"`. |

Pass a one-dimensional list, tuple, generator, array, or `Series` (wrap a single scalar in a one-element list, or pass `size=...` to a class factory). Non-1D arrays, nested rows, mappings, sets, DataFrames, and unsupported temporal dtypes raise `ValueError` or `TypeError`.

Because Polars tracks `null` in a separate validity bitmap, the minimum signed 64-bit tick (`-(2**63)`) stays a valid timestamp rather than turning into missing data:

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

NumPy and NumPy-backed pandas reserve `-(2**63)` for `NaT`; see [export, interop, and state](pldt-interop-state.md) before exporting an endpoint column.

## Convert to a coarser or finer unit

Call `as_unit("ms" | "us" | "ns")` to change storage resolution explicitly. By default (`round_ok=True`), coarsening floors toward the earlier tick; pass `round_ok=False` to raise `ValueError` at the first inexact row instead. If a converted timestamp exceeds signed 64-bit capacity, `as_unit` raises `OverflowError` even when `round_ok=True`.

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

On an ordinary Polars `Datetime` `Series`, `.pldt.as_unit(...)` performs the same conversion and keeps the column name, timezone, and `null` positions:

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

## Choose a factory for structured inputs

Class factories on `Pldt` repeat a scalar input when you pass `size`; omit `size` for a sequence or `Series`. When a factory accepts multiple components, scalars broadcast to the shared column length, and mismatched column lengths raise `ValueError`.

| Input source | Factory and rule |
| --- | --- |
| Calendar date | `fromdate`: midnight on that calendar date; drops any source timezone. |
| Python or Polars datetime | `fromdatetime`: preserves the source instant when `tz` is omitted; an explicit `tz` reinterprets the source wall clock in that zone. |
| NumPy `datetime64` | `fromdatetime64`: decodes the array's declared unit and step multiplier into `"ms"`, `"us"`, or `"ns"`. |
| ISO 8601 text | `fromisoformat`: validates ISO strings and requires exact representation in the target `unit`. |
| Formatted text | `strptime`: parses with an explicit format string (and optional `Configs` names); a coarser `unit` truncates fractional digits. |
| Current clock | `now` and `today` sample the local clock once and repeat across `size`; `utcnow` returns aware UTC. |

### Wall-clock epoch coordinates vs POSIX instants

`fromseconds` and `frommicroseconds` decode numeric values as wall-clock fields since `1970-01-01 00:00:00` and then attach `tz`. `fromtimestamp` treats numeric values as POSIX UTC seconds and converts that instant into `tz` (or local wall clock if `tz` is omitted); `utcfromtimestamp` returns aware UTC.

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

Compare all three epoch factories side by side with the same timezone:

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

When epoch numbers already live in a Polars `Series`, call the matching `.pldt` factory directly—the column name and `null` positions stay intact:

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

`fromordinal` uses the proleptic Gregorian calendar (`1` is `0001-01-01`; zero and negative ordinals are supported). `fromisocalendar` numbers weekdays Monday=`1` through Sunday=`7`. In `fromisocalendar` and `fromdayofyear`, values above the year's or week's maximum clamp to the final valid day, while values below `1` raise `ValueError`. Native unsigned integer Series (including `UInt128`) are accepted when values fit in signed 64-bit storage.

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
If a native integer column contains a value outside signed 64-bit capacity, eager construction reports the zero-based failing row (`data[i]`):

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

`combine` pairs a date input with a Python `time` or a Polars `Time` Series (which carries nanosecond precision):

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

Passing `tz` to `fromdatetime` reinterprets the source wall clock in that zone rather than converting the instant; call `tz_convert(...)` afterward to keep the instant and change only the displayed zone.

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

Use `fromisoformat` for strict ISO 8601 strings and `strptime` for custom format strings:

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

`fromdatetime64` decodes NumPy `datetime64` multipliers (such as `3ms`) into supported Polars units:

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

## Generate a date range

`Pldt.date_range` builds a `Pldt` schedule. Provide any two of `start`, `end`, and `periods` together with `freq`, or provide all three with `freq=None` to divide the endpoints on the integer tick grid. Only `start` may be positional; bare numeric endpoints are ticks (default `"ns"`).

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

Calendar `"D"` keeps `12:00` local wall clock across the spring-forward transition; use `"24h"` for fixed elapsed hours (`13:00` on March 10). Range `inclusive` accepts `"both"`, `"left"`, `"right"`, or `"neither"`. Every supplied endpoint must fit the chosen `unit` even when excluded or `periods=0` (`normalize=True` zeroes the clock before the endpoint check).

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

Fixed ticks, calendar days, anchored frequencies (`W-MON`, `ME`), and static business rules run with only the Polars extra. Semi-month starts (`SMS`) accept anchors `2..27` (`SMS-1` raises `ValueError`, even for `periods=0`), while semi-month ends (`SME`) accept anchors `1..27`:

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

Custom business calendars, business hours, general `DateOffset` objects, and 52/53-week fiscal offsets delegate to pandas and raise `ImportError` if pandas is not installed:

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

Next steps:
- [Shift, round, diff, and query Pldt](pldt-operations.md) for calendar arithmetic, boundary snapping, and ISO calendar fields.
- [Handle timezones on Pldt](pldt-timezones.md) for localization, conversion, and DST rules.
- [Export, interop, and state for Pldt](pldt-interop-state.md) for NumPy, pandas, Arrow, formatting, and pickling.
- [Build Polars date expressions](expressions.md) for lazy DataFrame and LazyFrame queries.
