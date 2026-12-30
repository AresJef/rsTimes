# Pddt timezones, output, and interop

Use this guide to localize or convert `Pddt` timezones across DST transitions, format and export ticks or field tables, exchange data with pandas DataFrames, Apache Arrow, NumPy, and Polars, and copy or pickle `Pddt` subclasses.

---

## Localize, convert, and resolve DST transitions

Every `Pddt` index holds one timezone across all rows. When parsing inputs with mixed offsets (or mixed naive and aware values), supply `tz=` so aware values convert to that instant while naive values localize into that zone; omitting `tz=` on mixed-zone inputs raises `ValueError`. Timezone lookup keys are bounded to **128 UTF-8 bytes total** (including `/`) and **64 UTF-8 bytes per segment** (invalid names, path traversal, and reserved device names raise `ValueError`).

### Ambiguous (fall-back) local times

The default `ambiguous="raise"` rejects unresolved repeated clocks with `ValueError`. Supported policies are `"raise"`, `"NaT"`, `"infer"`, a `bool` scalar, or a row-aligned boolean sequence (`"earliest"`, `"latest"`, and `"null"` raise `ValueError`). Following pandas convention, `True` selects the **earlier** (first) occurrence and `False` selects the **later** (second) occurrence: for a standard fall-back DST transition such as `"America/New_York"` on `2024-11-03 01:30`, `True` is daylight-saving time (`-04:00`) and `False` is standard time (`-05:00`), whereas for non-DST-transition offset setbacks (such as `"Europe/Warsaw"` `1915-08-04 23:50`, where both `+01:24` and `+01:00` have `is_dst=False`, or `"Europe/Kyiv"` `1990-07-01 01:30`, where both `+04:00` and `+03:00` have `is_dst=True`), `True`/`False` still picks the earlier versus later offset:

(pddt-select-dst-occurrences-by-row)=
```python
from rstimes import Pddt

clocks = ["2024-11-03 01:30"] * 2
events = Pddt(
    clocks, tz="America/New_York",
    ambiguous=[True, False], unit="us",
)
for text in events.isoformat():
    print(text)
```

**Output**

```text
2024-11-03T01:30:00-04:00
2024-11-03T01:30:00-05:00
```

### Nonexistent (spring-forward) local times

The default `nonexistent="raise"` rejects clocks skipped by DST with `ValueError`. Choose `"shift_forward"` (next valid boundary), `"shift_backward"` (previous valid tick in the index's unit), `"NaT"`, or an explicit `datetime.timedelta` offset (must land on a valid wall clock; `"null"` raises `ValueError`):

(pddt-move-missing-clock-forward)=
```python
from rstimes import Pddt

clock = Pddt(["2024-03-10 02:30"], unit="us")
events = clock.tz_localize(
    "America/New_York", nonexistent="shift_forward"
)
print(events.isoformat()[0])
```

**Output**

```text
2024-03-10T03:00:00-04:00
```

### Attach, convert, switch, or drop a timezone

| Goal | Method | State & error rule |
| --- | --- | --- |
| Attach a zone to naive clocks | `tz_localize(zone, ambiguous=..., nonexistent=...)` | Passing a non-`None` zone to an already-aware `Pddt` raises `ValueError` (use `tz_convert(...)` instead). |
| Drop zone, keeping **local wall clock** | `tz_localize(None)` or `tz_switch(None)` | Valid on aware `Pddt` indexes; strips timezone metadata without shifting local fields. |
| Convert aware instants to another zone | `tz_convert(zone)` or `astimezone(zone)` | Calling `tz_convert(...)` on a naive `Pddt` raises `ValueError` (localize first). `astimezone(None)` uses the process-local zone. |
| Drop zone, keeping **UTC wall clock** | `tz_convert(None)` | Converts aware instants to UTC and removes the timezone. |
| Localize naive clocks and convert in one step | `tz_switch(target, base_tz=source, naive=...)` | Requires `base_tz` when the source is naive (`ValueError` otherwise); `naive=True` strips the target zone after converting. |

(reader-pddt-timezone-choices)=
```python
from rstimes import Pddt

source = Pddt(['2024-01-02 00:00'], unit='us')
tokyo = source.tz_localize('Asia/Tokyo')
utc = tokyo.tz_convert(None)
local_clock = tokyo.tz_localize(None)
aware_utc = tokyo.astimezone('UTC')
switched = source.tz_switch('UTC', base_tz='Asia/Tokyo', naive=True)
print(tokyo.isoformat().tolist()[0])
print(utc.isoformat().tolist()[0])
print(local_clock.isoformat().tolist()[0])
print(aware_utc.isoformat().tolist()[0])
print(switched.isoformat().tolist()[0])
```

**Output**

```text
2024-01-02T00:00:00+09:00
2024-01-01T15:00:00
2024-01-02T00:00:00
2024-01-01T15:00:00+00:00
2024-01-01T15:00:00
```

Read `events.tzinfo` (same object as `events.tz`), `events.tz_available` (`set` of available IANA names), `events.is_utc()`, and `events.is_local()`. To parse IANA region names embedded inside date text before converting, register them with `Configs.add_tzone` ([Configure parsing rules](configs.md)).

---

## Export ticks, formatted text, and field tables

### Microsecond / second coordinates and raw storage

`tomicroseconds(utc=True)` floors aware UTC instants to a nullable `Int64` `pandas.Index` (omitting `utc=True` reads local wall-clock microseconds; overflowing signed 64-bit ticks raises `OverflowError`). `toseconds()` returns float seconds with `NaN` for `NaT`; `timestamp()` returns POSIX seconds (for naive indexes, it uses the process-local zone and raises `ValueError` on local DST transitions—localize explicitly first). `asi8` exposes stored ticks in the index's unit (`-(2**63)` for `NaT`); `values_naive` returns a naive local-clock NumPy view while inherited `values` uses UTC coordinates for aware indexes.

(pddt-export-utc-microseconds-and-nat)=
```python
from rstimes import Pddt

events = Pddt(
    ["1970-01-01 08:00:00.000000123", None],
    unit="ns", tz="Asia/Shanghai",
)
ticks = events.tomicroseconds(utc=True)
print(ticks.tolist())
```

**Output**

```text
[0, <NA>]
```

### Format strings (`strftime` / `isoformat`) and field tables (`timedf`)

`strftime` runs on a shared native/fallback formatting plan and returns a `pandas.Index` of strings keeping `name`. `%f` writes 9 digits for `"ns"` indexes and 6 digits for `"s"`/`"ms"`/`"us"`; `%.1f` through `%.9f` write a decimal point plus that exact digit count (truncating or zero-padding), and `%.0f` omits the fraction. Bare `%Y` and `%G` zero-pad to at least four digits on every platform, including negative years (for example, year `-1` formats `%Y` as `"-0001"` and `0000-01-01` formats `%G` as `"-0001"`). The returned `dtype` dynamically follows the host `pd.DatetimeIndex([]).strftime("%Y").dtype` (`StringDtype` on pandas 3.x by default, `object` on pandas 2.x by default), falling back to `object` only when rendered output contains unpaired surrogate code points. `isoformat()` and `ctime()` also zero-pad negative years to four digits (`"-0001"`):

(pddt-format-native-nanosecond-text)=
```python
from rstimes import Pddt

events = Pddt(
    ["2024-02-29T12:34:56.123456789"],
    unit="ns", name="event",
)
text = events.strftime("%H:%M:%S.%f")
print(text.tolist())
```

**Output**

```text
['12:34:56.123456789']
```

`timedf()` (and `utctimedf()`) returns a 9-column DataFrame (`tm_year` through `tm_isdst`, with `tm_sec` as a whole second) of nullable integers on a `RangeIndex` (`NaT` rows become all-`<NA>`):

(pddt-export-local-hours-table)=
```python
from rstimes import Pddt

events = Pddt(
    ["2024-02-29 12:30", None], unit="us"
)
calendar = events.timedf()
print(calendar["tm_hour"].tolist())
```

**Output**

```text
[12, <NA>]
```

Use `datetime()` for an object array of `Pydt` values and `pd.NaT` (projected to microseconds, years `1..9999`), or the `date`, `time`, and `timetz` properties for standard Python objects. Exporting dates outside years `1..9999` through `datetime()` or `.date` raises `OverflowError`—keep the wide `Pddt` index and read `.year`, `.isoformat()`, or `.isocalendar()` instead.

---

## Interoperate with pandas DataFrames, Arrow, NumPy, Polars, and `Delta`

### Label-based indexing in pandas DataFrames

Because `Pddt` is a real `pandas.DatetimeIndex` subclass, pandas DataFrames use it directly for label lookup and alignment:

(pddt-use-index-in-dataframe)=
```python
import pandas as pd
from rstimes import Pddt

events = Pddt(
    ["2024-02-28", "2024-02-29"],
    unit="us", name="day",
)
sales = pd.DataFrame({"count": [3, 8]}, index=events)
print(sales.loc["2024-02-29", "count"])
```

**Output**

```text
8
```

### Apache Arrow, NumPy, and Polars interchange

With PyArrow installed, `pa.array(events)` preserves `unit`, `tz`, and validity:

(pddt-export-arrow-native-ticks)=
```python
import pyarrow as pa
from rstimes import Pddt

events = Pddt([123, None], unit="ns", tz="UTC")
column = pa.array(events)
print(column.cast(pa.int64()).to_pylist())
```

**Output**

```text
[123, None]
```

To import a raw Arrow timestamp array, wrap it in a pandas `Series` with its Arrow timestamp dtype and pass it to `Pddt(...)`. One-dimensional NumPy `datetime64` arrays (including non-contiguous slices) are decoded using their source unit and multiplier into a supported `Pddt` storage unit (`"s"`, `"ms"`, `"us"`, `"ns"`—for example, `datetime64[3ms]` becomes `"ms"` with scaled ticks and `datetime64[D]` becomes `"s"`); pass `copy=True` to isolate from mutable source buffers. Supported Polars `Date`/`Datetime` Series can construct `Pddt` (a valid Polars `-(2**63)` tick raises `OverflowError` because pandas reserves `-(2**63)` for `NaT`; see [Core concepts](../getting-started/concepts.md)).

### Row-wise `Delta` arithmetic

Add a scalar `Delta` to shift every row, or an equal-length sequence of `Delta` values to shift each row independently (missing source `NaT` stays `NaT`; a `None` operand raises `TypeError`):

(pddt-apply-row-calendar-deltas)=
```python
from rstimes import Delta, Pddt

events = Pddt(
    ["2024-01-31", "2024-02-29"],
    unit="us", name="event",
)
moved = events + [Delta(days=1), Delta(months=1)]
print(moved.strftime("%Y-%m-%d").tolist())
```

**Output**

```text
['2024-02-01', '2024-03-29']
```

Across DST transitions on aware `Pddt` columns, `+ Delta(...)` shifts local wall-clock fields whereas `+ datetime.timedelta(...)` shifts elapsed UTC durations; subtracting compatible dates returns a `pandas.TimedeltaIndex`.

---

## Copy and pickle `Pddt` subclasses

`copy(deep=False)` creates a shallow shell sharing subclass attribute references, whereas `copy(deep=True)` (and `copy.deepcopy`) clones the backing tick buffer and subclass attributes with full alias/cycle tracking without re-running subclass `__init__`:

(pddt-copy-index-keeps-business-state)=
```python
from rstimes import Pddt

class Schedule(Pddt):
    pass

events = Schedule(
    ["2024-02-29"], unit="us", name="day"
)
events.labels = ["renewal"]
trial = events.copy(deep=True)
trial.labels.append("review")
print(events.labels)
print(trial.labels)
```

**Output**

```text
['renewal']
['renewal', 'review']
```

Standard `pickle` persists `Pddt` indexes with a versioned core format plus subclass metadata (load only trusted pickle data). See the [Pddt API reference](../api/reference/rstimes/pddt/index.rst) and [Known issues](../compatibility/known-issues.md).
