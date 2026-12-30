# Attach, convert, or remove a Polars date timezone

A `Pldt` column stores one optional timezone in its Polars `Datetime` dtype (`UTC`, an IANA region name such as `"America/New_York"` or `"Asia/Shanghai"`, or a supported fixed offset). Timezone lookup keys are bounded to **128 UTF-8 bytes total** (including `/`) and **64 UTF-8 bytes per segment** (invalid names, path traversal, and reserved device names raise `ValueError`). When a timestamp falls outside a regional timezone's supported date range, eager `Pldt` and `Series.pldt` operations raise `OverflowError`.

---

## Attach a wall-clock zone or convert an instant

Use `tz_localize` to attach a timezone to naive wall clocks (or pass `None` to strip a zone while keeping local wall clocks), and `tz_convert` to move aware instants into another zone:

(pldt-attach-and-convert-zone)=
```python
import polars as pl
import rstimes.pldt

clock = pl.Series("event", [28_800_000_000, None], dtype=pl.Datetime("us"))
regional = clock.pldt.tz_localize("Asia/Shanghai")
utc = regional.tz_convert("UTC")
print(regional.isoformat().to_list())
print(utc.isoformat().to_list())
```

**Output**

```text
['1970-01-01T08:00:00+08:00', None]
['1970-01-01T00:00:00+00:00', None]
```

| Call | Behavior | State & error rule |
| --- | --- | --- |
| `tz_localize(zone)` | Interpret naive wall clocks in `zone`. | Passing a non-`None` zone to an already-aware column raises `ValueError` (use `tz_convert(...)` to keep instants). |
| `tz_localize(None)` or `tz_switch(None)` | Remove the timezone and keep the local wall-clock reading. | Valid on aware `Pldt` / `Series.pldt` columns; strips timezone metadata without shifting clock fields. |
| `tz_convert(zone)` | Keep the UTC instant and display it in `zone`. | Calling `tz_convert(...)` on a naive column raises `ValueError` (localize first with `tz_localize(...)`). |
| `tz_convert(None)` | Convert aware instants to UTC and drop the timezone. | Returns naive UTC wall clocks. |
| `tz_switch(zone, base_tz=...)` | Localize naive data with `base_tz` (if needed) and convert to `zone`; `naive=True` drops the timezone after converting. | Requires `base_tz` on a naive column (`ValueError` otherwise). |
| `astimezone(zone=None)` | Convert an aware column to `zone` (or the system-local zone when omitted). | Naive inputs localize using the system-local zone before converting. |

Compare all five calls on `Pldt` and on an ordinary `polars.Series`:

(reader-pldt-timezone-choices)=
```python
from rstimes import Pldt

source = Pldt(['2024-01-02 00:00'], unit='us')
tokyo = source.tz_localize('Asia/Tokyo')
utc = tokyo.tz_convert(None)
local_clock = tokyo.tz_localize(None)
aware_utc = tokyo.astimezone('UTC')
switched = source.tz_switch('UTC', base_tz='Asia/Tokyo', naive=True)
print(tokyo.isoformat().to_list()[0])
print(utc.isoformat().to_list()[0])
print(local_clock.isoformat().to_list()[0])
print(aware_utc.isoformat().to_list()[0])
print(switched.isoformat().to_list()[0])
```

**Output**

```text
2024-01-02T00:00:00+09:00
2024-01-01T15:00:00
2024-01-02T00:00:00
2024-01-01T15:00:00+00:00
2024-01-01T15:00:00
```

(reader-series-timezone-choices)=
```python
import polars as pl
import rstimes.pldt
from rstimes import Pldt

source = pl.Series('event', ['2024-01-02 00:00']).str.to_datetime(time_unit='us')
tokyo = source.pldt.tz_localize('Asia/Tokyo')
utc = pl.Series(tokyo).pldt.tz_convert(None)
local_clock = pl.Series(tokyo).pldt.tz_localize(None)
aware_utc = pl.Series(tokyo).pldt.astimezone('UTC')
switched = source.pldt.tz_switch('UTC', base_tz='Asia/Tokyo', naive=True)
print(tokyo.isoformat().to_list()[0])
print(utc.isoformat().to_list()[0])
print(local_clock.isoformat().to_list()[0])
print(aware_utc.isoformat().to_list()[0])
print(switched.isoformat().to_list()[0])
```

**Output**

```text
2024-01-02T00:00:00+09:00
2024-01-01T15:00:00
2024-01-02T00:00:00
2024-01-01T15:00:00+00:00
2024-01-01T15:00:00
```

(pldt-zone-metadata)=
Read `col.tzinfo` (or `series.pldt.tzinfo`) for the normalized Python `tzinfo` object, `col.dtype.time_zone` for the Polars timezone string, `col.tz_available` (a Python `set` of supported IANA names), and `col.is_utc()` / `col.is_local()` (Python `bool`). Named timezone abbreviations inside raw text require `Configs` registration ([Configure parsing rules](configs.md)); target `tz` arguments accept standard zone names directly.

---

## Handle ambiguous (repeated) and nonexistent local times

Regional DST transitions create two edge cases during localization:

- **Repeated wall clocks (`ambiguous`)**: accepts `"raise"` (default, raises `ValueError`), `"NaT"` (produces Polars `null` at ambiguous rows), `"infer"` (uses surrounding row order), `bool`, or an equal-length boolean sequence spanning every input row including `null`s (`True` picks the earlier occurrence, `False` picks the later occurrence). Passing `"null"`, `"earliest"`, or `"latest"` raises `ValueError`; passing non-booleans (such as `1` or `None`) raises `TypeError`.
- **Skipped wall clocks (`nonexistent`)**: accepts `"raise"` (default, raises `ValueError`), `"NaT"` (produces Polars `null` at nonexistent rows), `"shift_forward"`, `"shift_backward"`, or a `datetime.timedelta` (must land on a valid wall clock). Passing `"null"` raises `ValueError`.

(pldt-choose-repeated-clock)=
```python
from rstimes import Pldt

events = Pldt(
    ["2024-11-03 01:30", None, "2024-11-03 01:30"],
    tz="America/New_York", ambiguous=[True, False, False],
)
print(events.tz_convert("UTC").isoformat().to_list())
```

**Output**

```text
['2024-11-03T05:30:00+00:00', None, '2024-11-03T06:30:00+00:00']
```

(pldt-handle-missing-clock)=
Boundary shifts (`"shift_forward"` and `"shift_backward"`) pick the nearest valid tick in the column's locked `unit`. `"NaT"` handles only timezone gaps or overlaps—invalid calendar text still raises `ParseError`.

---

## Custom `ZoneInfo` subclasses: source vs target

An aware Python `datetime` with a custom `ZoneInfo` or `tzinfo` subclass is read using its actual `utcoffset(...)` when converting into a supported target timezone:

(pldt-business-zone-as-source)=
```python
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from rstimes import Pldt

class BusinessZone(ZoneInfo):
    def utcoffset(self, value):
        return timedelta(hours=2)

source = datetime(2024, 1, 1, 12, tzinfo=BusinessZone("UTC"))
events = Pldt([source], tz="UTC")
print(events.isoformat().to_list())
```

**Output**

```text
['2024-01-01T10:00:00+00:00']
```

However, target `tz` arguments on `Pldt`, `Series.pldt`, and `Expr.pldt` require an encodable IANA name, a built-in `datetime.timezone` with a representable offset, or an exact named `zoneinfo.ZoneInfo`. `ZoneInfo` subclasses, `ZoneInfo.from_file(...)`, and custom `tzinfo` rules are rejected as targets with `ValueError` because Polars `Datetime` dtypes cannot encode custom Python timezone classes. Pass a standard IANA name or `"UTC"` as the target. See [Troubleshooting](../troubleshooting.md) for common timezone errors.
