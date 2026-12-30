# Create and build Pddt indexes

`Pddt` is a `pandas.DatetimeIndex` subclass with explicit, locked storage units (`"s"`, `"ms"`, `"us"`, `"ns"`), shared Rust parsing and calendar rules, and pandas `NaT` handling. Install the [pandas extra](../getting-started/install.md) (`rsTimes[pandas]`) before importing `Pddt`.

---

## Create a `Pddt`, pick a fixed `unit`, and handle missing dates

Pass any 1-D sequence (list, tuple, generator, 1-D NumPy array, pandas `Series` or `Index`, or supported Polars `Series`) to `Pddt(...)`. Wrap a single scalar as `[value]`; passing a bare scalar, a DataFrame, or a non-1-D array raises `TypeError` or `ValueError`.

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

Indexing a valid element returns a `pandas.Timestamp`, while indexing a missing position (such as `events[1]` in the `NaT` example below) returns `pandas.NaT` (`is pd.NaT`). `rsTimes` date operations preserve `unit`, `tz`, `name`, and `NaT` positions (and retain `freq` when still valid).

### Bare integer ticks versus floats and strict input roles

Bare integers in `Pddt([...], unit=...)` and `Pddt.parse(...)` are ticks of the chosen `unit` (`Pddt([1], unit="ms")` is `1 ms` after the Unix epoch):

- **Integers and `float("nan")`**: integer ticks (including `__index__` objects and 0D integer arrays) are accepted; `float("nan")` becomes `NaT`.
- **Non-`NaN` floats (`1.0`, `±inf`)**: rejected with `TypeError` so `Pddt` never guesses whether a float means ticks or seconds. Use `Pddt.fromseconds(...)` when your floats represent seconds. Watch out for plain `pd.Index([0, 1, None])`, which pandas builds as a `float64` Index (`0.0`, `1.0`, `nan`) and `Pddt` therefore rejects with `TypeError`; pass `pd.Index([0, 1, pd.NA], dtype="Int64")` for nullable integer ticks.
- **Rejected input types**: `bool`, `Decimal`, `Fraction`, complex numbers, binary buffers (`bytes`, `bytearray`, `memoryview`), and `__float__`-only objects raise `TypeError` before dispatch—even on empty containers. Convert `Decimal` or `Fraction` explicitly (`float(...)` or `int(...)`) and decode binary text to `str` first.

### Initial `unit` selection and explicit `as_unit()`

When `unit` is omitted, `Pddt(...)` infers it from the input:

| Input without explicit `unit` | Inferred `unit` |
| --- | --- |
| Native dates with a supported unit (`DatetimeIndex`, `datetime64`, Polars `Datetime`) | Source unit |
| Python `date` values, coarse NumPy date units (`Y`/`M`/`W`/`D`), or untyped empty/all-missing inputs | `"s"` |
| Python `datetime` values or date strings with up to 6 fractional digits | `"us"` |
| Date strings with 7–9 fractional digits (including trailing zeros) or bare integer ticks (or typed float arrays) | `"ns"` |

Existing `Pddt` objects never silently widen or narrow their locked `unit`. Construction raises `ValueError` if an input has finer sub-unit digits than an explicit `unit` (for example, nanoseconds into `unit="us"`). To change precision explicitly, call `as_unit(target)`—it floors toward negative infinity by default (including negative timestamps), or pass `round_ok=False` to raise `ValueError` if any nonzero sub-unit digits would be dropped. Converting distant years (such as year `10000`) into `"ns"` raises `OverflowError` because `"ns"` spans a narrower 64-bit year range:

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

### Missing dates (`NaT`) and text parsing errors

`None`, `pd.NaT`, `pd.NA`, typed NumPy `NaT`, `float("nan")`, and the exact text tokens `""`, `"NaT"`, `"NAT"`, `"nat"`, `"NaN"`, `"NAN"`, `"nan"` become `NaT` in place. Unrecognized or malformed date strings (including `"None"`, `"null"`, or padded `" NaT "`) raise `ParseError` (which subclasses `RstimesError` and `ValueError`; catch `ParseError` before `ValueError`). Pass `strict=True` to reject impossible calendar days such as `"2024-02-31"` instead of clamping them:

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

Named factories skip generic type guessing and return a `Pddt`. Pass `size` when all inputs are scalars (`size=0` creates an empty typed index); omit `size` when passing column inputs (multi-component factories broadcast scalars to match column length and reject mismatched lengths with `ValueError`).

| Source | Factory | Key behavior & error rules |
| --- | --- | --- |
| Python `date` / `datetime` | `fromdate`, `fromdatetime` | `fromdate` sets midnight (`00:00:00`). `fromdatetime` preserves the source timezone unless you pass `tz=`, which reinterprets the same local wall clock in `tz`. |
| NumPy `datetime64` | `fromdatetime64` | Decodes the declared unit and step multiplier into `"s"`, `"ms"`, `"us"`, or `"ns"` (for example, `datetime64[3ms]` becomes `"ms"` with scaled ticks; `datetime64[D]` maps to `"s"`), preserving typed `NaT` unit where supported. Unsupported units (`ps`, `fs`, `as`, non-`NaT` generic) raise `ValueError`. |
| Wall-clock coordinates vs POSIX instants | `fromseconds`, `frommicroseconds`, `fromtimestamp`, `utcfromtimestamp` | `fromseconds`/`frommicroseconds` decode naive 1970 wall clocks and attach `tz`; `fromtimestamp`/`utcfromtimestamp` convert UTC instants into `tz` (or local clock / UTC). `fromseconds`/`fromtimestamp`/`utcfromtimestamp` accept integers and binary floats (`float("nan")` → `NaT`, `±inf` → `OverflowError`, inexact fit for explicit `unit` → `ValueError`); `frommicroseconds` requires whole integers (plus `float("nan")` → `NaT`) and rejects non-`NaN` floats such as `1.0` with `TypeError`. |
| Calendar coordinates | `fromordinal`, `fromisocalendar`, `fromdayofyear` | Accepts whole integers (`__index__`) and supports zero, negative, and wide years beyond `9999` within `unit` capacity. `fromordinal` accepts zero and negative ordinals (`0` is `0000-12-31`, `-1` is `0000-12-30`). `fromdayofyear(year, doy)` accepts zero/negative `year`, rejects `doy < 1` with `ValueError`, and clamps overly large `doy` to December 31. `fromisocalendar(year, week, weekday)` accepts zero/negative `year`, rejects `week < 1` or `weekday < 1` with `ValueError`, clamps overly large `week` to the year's final ISO week while keeping a valid `weekday` (for example, `(2024, 54, 1)` → Monday `2024-12-23`), and clamps `weekday > 7` to Sunday (`7`, e.g., `(2024, 54, 9)` → Sunday `2024-12-29`). |
| Separate dates & clocks | `combine(date, time)` | Pairs a date column or scalar with a clock column or scalar. |
| Text | `parse`, `fromisoformat`, `strptime` | `parse` and `fromisoformat` require lossless fit in `unit`; `strptime` compiles the format upfront—invalid or conflicting directives (such as `"%G"` without `"%V"`) raise `ValueError` even on empty inputs—and truncates `%f` to `unit`. Bad text raises `ParseError`. |
| Current clock | `now`, `today`, `utcnow` | Samples the clock once and repeats across `size`. |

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

Compare `fromseconds`, `fromtimestamp`, and `frommicroseconds` with the same regional target `"Asia/Tokyo"`:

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

`fromdatetime` preserves the source timezone and UTC instant when `tz` is omitted; passing `tz=` reinterprets the same local clock fields in the new zone. To keep the original UTC instant while changing the timezone, **omit `tz`** in `fromdatetime(...)` and chain `.tz_convert(...)` (for example, `Pddt.fromdatetime([source]).tz_convert("Asia/Tokyo")` gives `1970-01-01T09:00:00+09:00`, whereas passing `tz="Asia/Tokyo"` directly shifts the instant by 9 hours):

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

`Pddt.date_range` builds a schedule from `start`, `end`, `periods`, and `freq` (such as `"D"` for calendar days, `"24h"` for 24 elapsed hours, `"B"` for business days, `"min"` for minutes, `"ME"` for month ends, or pandas offset objects).

**Endpoint rules for `start` and `end`**:
- `None` omits that boundary.
- Text strings (parsed by `rsTimes`), Python `date`/`datetime`, or bare integers (`__index__` / 0D integer arrays) are accepted as ticks in `unit`.
- Non-`NaN` floats such as `1.0` or `±inf` raise `TypeError` (and `bool` raises `TypeError` in any numeric slot).
- Missing values (`float("nan")`, `pd.NaT`, `pd.NA`) raise `ValueError`—an endpoint cannot be missing.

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

When a workday offset carries sub-second precision, `date_range` infers a fine enough unit (passing an explicit coarser `unit="s"` raises `ValueError`):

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

Pass `freq=None` with `start`, `end`, and `periods` to place evenly spaced ticks floored to the target unit (`inclusive` selects `"both"`, `"left"`, `"right"`, or `"neither"` endpoints):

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
