# Pydt timezones, formatting, and interop

Use this guide to localize and convert timezones on a single `Pydt`, format or export coordinates, exchange values with NumPy, pandas, and `dateutil`, and copy or pickle `Pydt` subclasses.

---

## Localize, convert, and remove timezones

Attach a zone to a naive wall clock with `tz_localize`, or express an aware instant in another zone with `tz_convert` / `astimezone`:

(pydt-local-clock-to-utc)=
```python
from rstimes import Pydt

wall = Pydt(2024, 1, 1, 8)
local = wall.tz_localize("Asia/Shanghai")
in_utc = local.tz_convert("UTC")
print(in_utc.isoformat())
```

**Output**

```text
2024-01-01T00:00:00+00:00
```

| Call | Behavior |
| --- | --- |
| `tz_localize(zone)` | Interprets a naive wall clock in `zone` (attaching a non-`None` zone to an aware `Pydt` raises `ValueError`). |
| `tz_localize(None)` / `replace(tzinfo=None)` | Legally drops the timezone while keeping the **local wall clock**. |
| `tz_convert(zone)` / `astimezone(zone)` | Keeps the UTC instant and updates the wall clock (`tz_convert` rejects naive input with `ValueError`). |
| `tz_convert(None)` | Converts to UTC first, then drops the timezone (keeps **UTC wall clock**). |
| `astimezone(None)` | Converts to the process-local timezone. |
| `tz_switch(zone, base_tz=..., naive=...)` | Localizes a naive source using `base_tz`, converts to `zone`, and optionally drops the zone (`naive=True`). `tz_switch(None)` drops the zone keeping the current wall clock. |

(reader-pydt-timezone-choices)=
```python
from rstimes import Pydt

source = Pydt.fromisoformat('2024-01-02 00:00')
tokyo = source.tz_localize('Asia/Tokyo')
utc = tokyo.tz_convert(None)
local_clock = tokyo.tz_localize(None)
aware_utc = tokyo.astimezone('UTC')
switched = source.tz_switch('UTC', base_tz='Asia/Tokyo', naive=True)
print(tokyo.isoformat())
print(utc.isoformat())
print(local_clock.isoformat())
print(aware_utc.isoformat())
print(switched.isoformat())
```

**Output**

```text
2024-01-02T00:00:00+09:00
2024-01-01T15:00:00
2024-01-02T00:00:00
2024-01-01T15:00:00+00:00
2024-01-01T15:00:00
```

### Handle DST fall-back folds and spring-forward gaps

`Pydt` does not accept columnar `ambiguous` or `nonexistent` keywords (`TypeError`). Repeated fall-back local hours default to `fold=0` (the earlier occurrence); pass `fold=1` to select the second occurrence. Nonexistent spring-forward wall clocks (such as `2024-03-10 02:30` in `"America/New_York"`) always raise `ValueError`—even with `fold=1`, because `fold` selects repeated times only:

(pydt-fall-back-folds)=
```python
from rstimes import Pydt

zone = "America/New_York"
first = Pydt(
    2024, 11, 3, 1, 30, tzinfo=zone, fold=0
)
second = first.replace(fold=1)
print(first.isoformat())
print(second.isoformat())
```

**Output**

```text
2024-11-03T01:30:00-04:00
2024-11-03T01:30:00-05:00
```

Always convert through `value.tz_convert(zone)` or `value.astimezone(zone)` rather than passing a `Pydt` into external `ZoneInfo.fromutc(...)` or `datetime.astimezone` descriptors (which can invoke `Pydt` calendar arithmetic during repeated hours; construct a plain `datetime` when calling external timezone code). To measure true elapsed time across a DST transition, convert both endpoints to UTC before subtracting (`late.tz_convert("UTC") - early.tz_convert("UTC")`).

### Timezone lookup key bounds and local-zone discovery

- **Lookup key limits**: IANA timezone lookup strings are limited to **128 UTF-8 bytes** total (including `/` separators) and **64 UTF-8 bytes per path segment**. Keys that exceed these byte limits, contain leading/trailing/empty segments, use path traversal (`..`), or match reserved device names raise `ValueError` before consulting timezone data.
- **Process-local timezone discovery**: `astimezone(None)`, `"local"` zone arguments, and `Pydt.fromtimestamp(ts, tz=None)` share the same process-local timezone discovery service (`local_timezone()`). When `ZoneInfo` cannot find `UTC` or `Etc/UTC` in the available timezone data and the discovered local timezone name is `"UTC"` or `"Etc/UTC"`, `rsTimes` falls back to `datetime.timezone.utc`. Other invalid or missing regional timezone names continue to raise `ValueError`.

---

## Format text and export numeric coordinates

### Local wall coordinates versus UTC coordinates

`tomicroseconds()` and `toseconds()` measure from the naive 1970 wall clock by default; pass `utc=True` to use the UTC instant on aware values. `toseconds()` performs a single exact rational rounding to IEEE-754 `float64` (for example, `Pydt(1970, 1, 1, microsecond=5).toseconds()` returns `5e-06`), matching `Pddt.toseconds()` and `Pldt.toseconds()` bit-for-bit, while `timestamp()` continues to inherit standard `datetime.timestamp()`:

(pydt-export-wall-versus-utc-microseconds)=
```python
from rstimes import Pydt

value = Pydt(1970, 1, 1, 8, tzinfo="Asia/Shanghai")
print(value.tomicroseconds())
print(value.tomicroseconds(utc=True))
```

**Output**

```text
28800000000
0
```

### Format fractional seconds (`strftime`, `isoformat`, `ctime`)

In `strftime`, `%f` writes 6 microsecond digits without a dot, whereas `%.1f` through `%.9f` write the decimal point plus that exact digit count (truncating or right-padding with zeros) and `%.0f` omits the fraction without modifying the `Pydt`. Bare `%Y` and `%G` zero-pad to at least four digits on every platform (for example, `Pydt(1, 1, 1).strftime("%Y")` returns `'0001'`). On custom `Pydt` subclasses that override `timetuple()`, `strftime()` calls the override only once, and malformed months or short tuples follow host validation and raise the original exception:

(pydt-format-three-fractional-digits)=
```python
from rstimes import Pydt

value = Pydt(2024, 1, 1, 9, 30, microsecond=123456)
text = value.strftime("%H:%M:%S%.3f")
print(text)
```

**Output**

```text
09:30:00.123
```

`ctime()` returns the fixed English space-padded day format without fractional seconds or UTC offset:

(pydt-english-ctime)=
```python
from datetime import timezone
from rstimes import Pydt

value = Pydt(2024, 2, 9, 9, 30, 0, 123456, tzinfo=timezone.utc)
text = value.ctime()
print(text)
```

**Output**

```text
Fri Feb  9 09:30:00 2024
```

Other standard exports include `date()`, `time()`, `timetz()`, `toordinal()`, `isocalendar()`, `timetuple()` / `utctimetuple()`, `timedict()` / `utctimedict()`, and localized display names via `month_name()` and `weekday_name()`.

---

## Interoperate with `datetime`, epochs, NumPy, pandas, and `dateutil`

### Distinguish wall-clock epochs from POSIX timestamps and source zones

(reader-pydt-three-epoch-inputs)=
```python
from rstimes import Pydt

clock = Pydt.fromseconds(0, tz='Asia/Tokyo')
instant = Pydt.fromtimestamp(0, tz='Asia/Tokyo')
microsecond = Pydt.frommicroseconds(1, tz='Asia/Tokyo')
print(clock.isoformat())
print(instant.isoformat())
print(microsecond.isoformat())
```

**Output**

```text
1970-01-01T00:00:00+09:00
1970-01-01T09:00:00+09:00
1970-01-01T00:00:00.000001+09:00
```

`Pydt.fromdatetime(source)` keeps `source.tzinfo` by default; passing `tz=` reinterprets the same clock fields in the new zone (use `tz_convert` afterward if you want to preserve the UTC instant instead):

(reader-pydt-datetime-source-zone)=
```python
from datetime import datetime, timezone
from rstimes import Pydt

source = datetime(1970, 1, 1, tzinfo=timezone.utc)
original = Pydt.fromdatetime(source)
new_zone = Pydt.fromdatetime(source, tz='Asia/Tokyo')
print(original.isoformat())
print(new_zone.isoformat())
```

**Output**

```text
1970-01-01T00:00:00+00:00
1970-01-01T00:00:00+09:00
```

### NumPy `datetime64`, pandas `Timestamp`, and `dateutil.relativedelta`

`Pydt.fromdatetime64` reads the NumPy unit (including multipliers) and floors sub-microsecond ticks toward negative infinity. Unsupported NumPy units (`ps`, `fs`, `as`, and `generic`) and `NaT` raise `ValueError`, while dates outside `Pydt`'s `1..9999` year range (such as `np.datetime64("10000-01-01", "D")`) raise `OverflowError`:

(pydt-read-negative-numpy-tick)=
```python
import numpy as np
from rstimes import Pydt

tick = np.datetime64(-1, "ns")
value = Pydt.fromdatetime64(tick)
print(value.isoformat())
```

**Output**

```text
1969-12-31T23:59:59.999999
```

Subtracting a nanosecond `pandas.Timestamp` from a `Pydt` keeps exact nanoseconds before rounding once to microseconds (ties to even), and comparisons inspect the full nanosecond timestamp:

(pydt-subtract-nanosecond-timestamp)=
```python
import pandas as pd
from rstimes import Pydt

start = Pydt(1970, 1, 1)
stamp = pd.Timestamp(1500, unit="ns")
difference = start - stamp
print(difference)
```

**Output**

```text
-1 day, 23:59:59.999998
```

With the optional [dateutil extra](../getting-started/install.md), add a `dateutil.relativedelta` directly to a `Pydt`—direct addition delegates full `relativedelta` rules, including `weekday` selectors (for example, `Pydt(2024, 1, 31) + relativedelta(weekday=MO(1))` gives `2024-02-05`) and nonzero `leapdays` (`Pydt(2024, 3, 1) + relativedelta(leapdays=1)` gives `2024-03-02`). Converting through `Delta.from_relativedelta(...)` is narrower and rejects `weekday` rules or nonzero `leapdays` with `ValueError` (see [Delta](delta.md)):

(pydt-add-dateutil-month)=
```python
from dateutil.relativedelta import relativedelta
from rstimes import Pydt

start = Pydt(2024, 1, 31, 9)
shifted = start + relativedelta(months=1)
print(shifted.isoformat())
```

**Output**

```text
2024-02-29T09:00:00
```

---

## Copy and pickle `Pydt` subclasses

`Pydt` subclasses preserve their class, date fields, and subclass attributes through standard `pickle`, `copy.copy` (shared references), and `copy.deepcopy` (cloned attributes with alias and cycle tracking). Unpickle data only from trusted sources.

Pickle validation is split across two distinct steps:

- **Core reconstruction (`__reduce__` / `__reduce_ex__`)**: validates exact `int` types for the payload version, the 7 date/clock fields, and `fold` (`TypeError`), and requires version `1` with `fold in (0, 1)` and valid calendar fields (`ValueError`) before restoring subclass business state.
- **Business subclass state (`__setstate__`)**: validates and applies subclass `__dict__` and slot attributes only, without modifying immutable core date fields. `state` must be `None`, an exact `dict`, or an exact 2-tuple `(dict_state, slot_state)` where each non-`None` container is an exact `dict` with exact `str` keys—wrong container or key types raise `TypeError`, and tuples whose length is not `2` raise `ValueError`.

(pydt-pickle-an-appointment)=
```python
import pickle

from rstimes import Pydt

class Appointment(Pydt):
    pass

event = Appointment(2024, 2, 29, 9, 30)
event.label = "Renewal"
restored = pickle.loads(pickle.dumps(event))
print(restored.isoformat())
print(restored.label)
```

**Output**

```text
2024-02-29T09:30:00
Renewal
```

(pydt-deepcopy-appointment-notes)=
```python
from copy import deepcopy

from rstimes import Pydt

class Appointment(Pydt):
    pass

event = Appointment(2024, 2, 29, 9)
event.notes = ["Original slot"]
trial = deepcopy(event)
trial.notes.append("Check availability")
print(event.notes)
```

**Output**

```text
['Original slot']
```

For full method signatures and known protocol edge cases, see the [Pydt API reference](../api/reference/rstimes/pydt/index.rst) and [Known issues](../compatibility/known-issues.md).
