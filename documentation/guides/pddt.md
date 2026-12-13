# Create and build Pddt indexes

`Pddt` is a `pandas.DatetimeIndex` subclass with explicit fixed storage units (`"s"`, `"ms"`, `"us"`, `"ns"`), shared Rust parsing and calendar rules, and pandas `NaT` handling. Install the [pandas extra](../getting-started/install.md) (`rsTimes[pandas]`) before importing `Pddt`.

---

## Create a `Pddt`, pick a fixed `unit`, and handle missing dates

Pass any 1-D sequence (list, tuple, generator, 1-D NumPy array, pandas Series/Index, or supported Polars Series) to `Pddt(...)`. Wrap a single scalar as `[value]`.

(pddt-create-named-index)=
```python
from rstimes import Pddt

events = Pddt(
    ["2024-02-28", "2024-02-29"],
    unit="us", name="event",
)
print(events.strftime("%Y-%m-%d").tolist())
```

**Output**

```text
['2024-02-28', '2024-02-29']
```

Indexing a valid element returns a `pandas.Timestamp`, while indexing a missing position returns `pandas.NaT` (`events[1] is pd.NaT`). `rsTimes` date operations preserve `unit`, `tz`, `name`, and `NaT` positions (and retain `freq` when still valid).

### Initial `unit` selection and explicit `as_unit()`

Bare integers are interpreted as ticks of the chosen `unit` (`Pddt([1], unit="ms")` is `1 ms` after the Unix epoch). When `unit` is omitted:

| Input without explicit `unit` | Inferred `unit` |
| --- | --- |
| Native dates with a supported unit (`DatetimeIndex`, `datetime64`, Polars `Datetime`) | Source unit |
| Python `date` values or coarse NumPy date units (`Y`/`M`/`W`/`D`), or untyped empty/all-missing inputs | `"s"` |
| Python `datetime` values or date strings with up to 6 fractional digits | `"us"` |
| Date strings with 7–9 fractional digits (including trailing zeros) or bare numeric inputs | `"ns"` |

Existing `Pddt` objects never silently widen or narrow their `unit`. Use `as_unit(target)` to convert explicitly—it floors toward negative infinity by default, or pass `round_ok=False` to raise `ValueError` if any nonzero sub-unit digits would be dropped:

(pddt-floor-signed-unit-conversion)=
```python
from rstimes import Pddt

events = Pddt([1500, -1500], unit="ns")
microseconds = events.as_unit("us")
print(microseconds.asi8.tolist())
```

**Output**

```text
[1, -2]
```

### Missing dates (`NaT`)

`None`, `pd.NaT`, `pd.NA`, typed NumPy `NaT`, `NaN`, and the text tokens `""`, `"NaT"`, `"NAT"`, `"nat"`, `"NaN"`, `"NAN"`, `"nan"` become `NaT` in place; malformed date strings raise `ParseError`:

(pddt-report-missing-date)=
```python
from rstimes import Pddt

events = Pddt(["2024-02-29", None], unit="us")
print(events.isna().tolist())
```

**Output**

```text
[False, True]
```

---

## Build from known input types with named factories

Named factories skip generic type guessing and return a `Pddt`. Pass `size` when all inputs are scalars (`size=0` creates an empty typed index); omit `size` when passing column inputs (multi-component factories broadcast scalars to match column length).

| Source | Factory | Notes |
| --- | --- | --- |
| Python `date` / `datetime` | `fromdate`, `fromdatetime` | `fromdatetime(..., tz=...)` reinterprets clock fields in `tz`. |
| NumPy `datetime64` | `fromdatetime64` | Decodes the source unit and multiplier into a supported `Pddt` unit (`"s"`, `"ms"`, `"us"`, `"ns"`—for example, `datetime64[3ms]` decodes to `"ms"` with scaled ticks, and `datetime64[D]` maps to `"s"`), preserving typed `NaT` unit where supported. |
| Unix epoch / wall coordinates | `fromtimestamp`, `utcfromtimestamp`, `fromseconds`, `frommicroseconds` | `fromtimestamp` reads UTC instants; `fromseconds`/`frommicroseconds` read naive 1970 wall coordinates. |
| Calendar coordinates | `fromordinal`, `fromisocalendar`, `fromdayofyear` | Supports years beyond `9999` when the chosen `unit` has capacity. |
| Separate dates & clocks | `combine(date, time)` | Pairs date column/scalar with clock column/scalar. |
| Text | `parse`, `fromisoformat`, `strptime` | `strptime` truncates `%f` to the chosen `unit`; `parse`/`fromisoformat` require lossless fit. |
| Current clock | `now`, `today`, `utcnow` | Repeats one clock reading across `size`. |

### Typed NumPy `datetime64`, multipliers, and wide years

(pddt-broadcast-typed-nat)=
```python
import numpy as np
from rstimes import Pddt

missing = np.datetime64("NaT", "ns")
events = Pddt.fromdatetime64(missing, size=2)
print(events.unit)
print(events.isna().tolist())
```

**Output**

```text
ns
[True, True]
```

(reader-pddt-numpy-date-input)=
```python
import numpy as np
from rstimes import Pddt

source = np.array([1, 2], dtype='datetime64[3ms]')
dates = Pddt.fromdatetime64(source)
print(dates.asi8.tolist())
```

**Output**

```text
[3, 6]
```

(pddt-build-wide-calendar-date)=
```python
from rstimes import Pddt

events = Pddt.fromdayofyear(
    10000, 1, size=1, unit="us"
)
print(events.year.tolist())
```

**Output**

```text
[10000]
```

### Epochs, source zones, ISO text, formatted text, and `combine`

(reader-pddt-three-epoch-inputs)=
```python
from rstimes import Pddt

clock = Pddt.fromseconds(0, tz='Asia/Tokyo', size=1, unit='us')
instant = Pddt.fromtimestamp(0, tz='Asia/Tokyo', size=1, unit='us')
microsecond = Pddt.frommicroseconds(1, tz='Asia/Tokyo', size=1, unit='us')
print(clock.isoformat().tolist()[0])
print(instant.isoformat().tolist()[0])
print(microsecond.isoformat().tolist()[0])
```

**Output**

```text
1970-01-01T00:00:00+09:00
1970-01-01T09:00:00+09:00
1970-01-01T00:00:00.000001+09:00
```

`fromdatetime` preserves the source timezone unless you pass `tz=`, which reinterprets the same local clock fields in the new zone (use `tz_convert` afterward to preserve the UTC instant):

(reader-pddt-datetime-source-zone)=
```python
from datetime import datetime, timezone
from rstimes import Pddt

source = datetime(1970, 1, 1, tzinfo=timezone.utc)
original = Pddt.fromdatetime(source, size=1)
new_zone = Pddt.fromdatetime(source, tz='Asia/Tokyo', size=1)
print(original.isoformat().tolist()[0])
print(new_zone.isoformat().tolist()[0])
```

**Output**

```text
1970-01-01T00:00:00+00:00
1970-01-01T00:00:00+09:00
```

(reader-pddt-iso-text)=
```python
from rstimes import Pddt

dates = Pddt.fromisoformat(['2024-02-29T03:04:05'], unit='us')
print(dates.isoformat().tolist())
```

**Output**

```text
['2024-02-29T03:04:05']
```

(pddt-parse-format-to-utc)=
```python
from rstimes import Pddt

text = [
    "2024-01-01 12:00+0800",
    "2024-01-01 12:00+0900",
]
events = Pddt.strptime(
    text, "%Y-%m-%d %H:%M%z", tz="UTC"
)
for value in events.isoformat():
    print(value)
```

**Output**

```text
2024-01-01T04:00:00+00:00
2024-01-01T03:00:00+00:00
```

(reader-pddt-combine-clock)=
```python
from datetime import date, time
from rstimes import Pddt

dates = Pddt.combine([date(2024, 2, 29), date(2024, 3, 1)], time(9, 30), unit='us')
print(dates.isoformat().tolist())
```

**Output**

```text
['2024-02-29T09:30:00', '2024-03-01T09:30:00']
```

---

## Generate schedules with `Pddt.date_range`

`Pddt.date_range` accepts text endpoints (parsed by `rsTimes`), date/datetime endpoints, or numeric ticks in the selected `unit`, together with `periods` and `freq` (such as `"D"` for calendar days, `"24h"` for 24 elapsed hours, `"B"` for business days, `"min"` for minutes, `"ME"` for month ends, or pandas offset objects).

(pddt-schedule-three-working-days)=
```python
from rstimes import Pddt

days = Pddt.date_range(
    "2024-01-05", periods=3, freq="B",
    unit="us", name="work",
)
for text in days.strftime("%Y-%m-%d"):
    print(text)
```

**Output**

```text
2024-01-05
2024-01-08
2024-01-09
```

When a workday offset carries sub-second precision, `date_range` infers a fine enough unit (an explicit coarse `unit="s"` raises `ValueError`):

(pddt-keep-workday-submicro-offset)=
```python
from datetime import date, timedelta

from pandas.tseries.offsets import BusinessDay
from rstimes import Pddt

rule = BusinessDay(offset=timedelta(microseconds=1))
days = Pddt.date_range(date(2024, 1, 1), periods=2, freq=rule)
for text in days.isoformat(timespec="us"):
    print(text)
```

**Output**

```text
2024-01-01T00:00:00.000000
2024-01-02T00:00:00.000001
```

Custom business offsets with `periods=0` follow pandas's endpoint rolling rules: here `CustomBusinessMonthEnd` rolls `2024-01-31` back to the prior business month-end (`2023-12-29`) and applies `offset=-1 day` (`2023-12-28`); because pandas sets both endpoints to that single rolled anchor on `periods=0`, the result contains `['2023-12-28']` (whereas a daily `periods=0` range is empty):

(pddt-zero-custom-month-ends)=
```python
from datetime import timedelta

from pandas.tseries.offsets import CustomBusinessMonthEnd
from rstimes import Pddt

rule = CustomBusinessMonthEnd(offset=-timedelta(days=1))
days = Pddt.date_range(
    end="2024-01-31", periods=0,
    freq=rule, unit="us"
)
print(days.strftime("%Y-%m-%d").tolist())
```

**Output**

```text
['2023-12-28']
```

Pass `freq=None` with both `start`, `end`, and `periods` to place evenly spaced ticks floored to the target unit (`inclusive` selects `"both"`, `"left"`, `"right"`, or `"neither"` endpoints):

(pddt-even-interval-grid)=
```python
from rstimes import Pddt

grid = Pddt.date_range(
    0, end=5, periods=4, freq=None, unit="ns"
)
print(grid.asi8.tolist())
```

**Output**

```text
[0, 1, 3, 5]
```

Continue with [Pddt operations](pddt-operations.md), [Pddt timezones and interop](pddt-timezones-interop.md), or the [Pddt API reference](../api/reference/rstimes/pddt/index.rst).
