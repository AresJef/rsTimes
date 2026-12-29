# Handle timezones and outputs in Polars expressions

`Expr.pldt` provides full timezone localization and conversion inside lazy queries and returns native Polars numeric, string, temporal, and `Struct` columns so queries stay inside Polars until `collect()`.

---

## Localize, convert, or drop timezones

Use `tz_localize` to interpret naive wall clocks in a zone (or pass `None` to drop the zone while keeping local wall clocks), and `tz_convert` to change the displayed zone while keeping the UTC instant (`tz_convert(None)` converts to UTC and drops the zone).

- **Timezone state checks at planning (`collect_schema()`)**: attaching a non-`None` zone to an already-aware column with `tz_localize(zone)` or calling `tz_convert(zone)` on a naive column raises `polars.exceptions.ComputeError` during `collect_schema()` (prefixed with `Expr.pldt.tz_localize:` or `Expr.pldt.tz_convert:`). `tz_localize(None)` on an aware column is valid and removes the timezone while preserving local wall clocks.
- **Target timezone rules at expression creation**: timezone lookup keys are bounded to **128 UTF-8 bytes total** (including `/`) and **64 UTF-8 bytes per segment**. Target `tz` requires an encodable IANA name, a built-in `datetime.timezone` with a representable offset, or an exact named `zoneinfo.ZoneInfo`; invalid names, path traversal, `ZoneInfo` subclasses, and `ZoneInfo.from_file(...)` targets raise `ValueError` at expression creation.

(expr-localize-then-convert)=
```python
import polars as pl
import rstimes.pldt

frame = pl.DataFrame({
    "event": pl.Series([28_800_000_000, None], dtype=pl.Datetime("us")),
})
expr = pl.col("event").pldt.tz_localize("Asia/Shanghai").pldt.tz_convert("UTC")
print(frame.lazy().select(expr).collect()["event"].to_physical().to_list())
```

**Output**

```text
[0, None]
```

Compare all five timezone operations side by side:

(reader-expr-timezone-choices)=
```python
import polars as pl
import rstimes.pldt

source = pl.Series('event', ['2024-01-02 00:00']).str.to_datetime(time_unit='us')
frame = pl.DataFrame([source])
tokyo = pl.col('event').pldt.tz_localize('Asia/Tokyo')
utc = tokyo.pldt.tz_convert(None)
local_clock = tokyo.pldt.tz_localize(None)
aware_utc = tokyo.pldt.astimezone('UTC')
switched = pl.col('event').pldt.tz_switch('UTC', base_tz='Asia/Tokyo', naive=True)
print(frame.select(tokyo.pldt.isoformat())['event'].to_list()[0])
print(frame.select(utc.pldt.isoformat())['event'].to_list()[0])
print(frame.select(local_clock.pldt.isoformat())['event'].to_list()[0])
print(frame.select(aware_utc.pldt.isoformat())['event'].to_list()[0])
print(frame.select(switched.pldt.isoformat())['event'].to_list()[0])
```

**Output**

```text
2024-01-02T00:00:00+09:00
2024-01-01T15:00:00
2024-01-02T00:00:00
2024-01-01T15:00:00+00:00
2024-01-01T15:00:00
```

(expr-clock-policies)=
### Resolve DST gaps and repeated clocks

- **`nonexistent`**: accepts `"raise"` (default), `"NaT"` (produces Polars `null`), `"shift_forward"`, `"shift_backward"`, or a `datetime.timedelta`. Passing `"null"` raises `ValueError` at expression creation.
- **`ambiguous`**: accepts `"raise"` (default), `"NaT"` (produces Polars `null`), `"infer"` (uses logical row order inside the column or group), `bool`, or an equal-length boolean column spanning all input rows including `null`s (`True` picks the earlier occurrence, `False` picks the later). Passing `"null"`, `"earliest"`, or `"latest"` raises `ValueError` at expression creation.

(expr-shift-daylight-saving-gap)=
```python
import polars as pl
import rstimes.pldt

frame = pl.DataFrame({"raw": ["2024-03-10 02:30", None]})
expr = pl.col("raw").pldt.parse(
    unit="ns", tz="America/New_York", nonexistent="shift_forward",
).pldt.isoformat()
print(frame.select(expr)["raw"].to_list())
```

**Output**

```text
['2024-03-10T03:00:00-04:00', None]
```

(expr-timezone-queries)=
`utcoffset_seconds()` returns nullable `Int64` (`null` for naive or missing rows), and `is_dst()` returns `Boolean` (`False` for missing rows). Dates outside a regional timezone's supported range raise `polars.exceptions.ComputeError` during `select()` or `collect()`.

---

## Read time-field Structs, numbers, and formatted text

### Extract local or UTC clock fields from `timedf()` / `utctimedf()`

In expressions, `timedf()` (local wall clock) and `utctimedf()` (UTC for aware dates) return a single nine-field Polars `Struct` (`tm_year`, `tm_mon`, `tm_mday`, `tm_hour`, `tm_min`, `tm_sec` as a whole second, `tm_wday`, `tm_yday`, `tm_isdst`). Select one field with `.struct.field(...)` or expand all nine with `.struct.unnest()`.

(expr-select-time-field-from-struct)=
```python
import polars as pl
import rstimes.pldt

frame = pl.DataFrame({
    "event": pl.Series([0, None], dtype=pl.Datetime("us", "Asia/Shanghai")),
})
expr = pl.col("event").pldt.timedf().struct.field("tm_hour").alias("hour")
utc_hour = pl.col("event").pldt.utctimedf().struct.field("tm_hour").alias("utc_hour")
out = frame.lazy().select(expr, utc_hour).collect()
print(out["hour"].to_list())
print(out["utc_hour"].to_list())
```

**Output**

```text
[8, None]
[0, None]
```

### Numeric coordinates and POSIX seconds

`toseconds()` (`Float64`) and `tomicroseconds()` (`Int64`, floored) default to local wall-clock coordinates (`utc=True` uses UTC for aware columns). `timestamp()` returns float POSIX seconds (`Float64`).

(pldt-expr-toseconds)=
```python
import polars as pl
import rstimes.pldt
frame = pl.DataFrame([pl.Series('event', [0, None], dtype=pl.Datetime('us', 'Asia/Shanghai'))])
expr = pl.col('event').pldt.toseconds()
dates = frame.select(expr)['event']
print(dates.to_list())
```

**Output**

```text
[28800.0, None]
```

(pldt-expr-tomicroseconds)=
```python
import polars as pl
import rstimes.pldt
frame = pl.DataFrame([pl.Series('event', [-1500, None], dtype=pl.Datetime('ns'))])
expr = pl.col('event').pldt.tomicroseconds()
dates = frame.select(expr)['event']
print(dates.to_list())
```

**Output**

```text
[-2, None]
```

(pldt-expr-timestamp)=
```python
import polars as pl
import rstimes.pldt
frame = pl.DataFrame([pl.Series('event', [0, None], dtype=pl.Datetime('us', 'Asia/Shanghai'))])
expr = pl.col('event').pldt.timestamp()
dates = frame.select(expr)['event']
print(dates.to_list())
```

**Output**

```text
[0.0, None]
```

### ISO and custom string formatting

`isoformat(timespec=...)` formats timestamps with explicit fractional precision, and `strftime(...)` formats with `%f` (6 digits for `ms`/`us`, 9 for `ns`) or explicit `%.0f`–`%.9f` widths. `isoformat()`, `ctime()`, and native `strftime()` (`%Y`/`%G`) zero-pad negative years to four digits (for example `"-0001"`), and bare `%Y`/`%G` zero-pad to at least four digits on every platform. `month_name()` and `weekday_name()` use bundled CLDR locale data.

**Format validation on `Expr.pldt.strftime(...)`**:
- Passing a format string containing an unpaired surrogate (such as `"\ud800"`) or platform/locale-dependent directives that require eager evaluation raises `ValueError` (`__cause__ is None`) immediately at expression creation regardless of row contents.
- By contrast, eager `Pldt.strftime("\ud800")` and `Series.pldt.strftime("\ud800")` raise `UnicodeEncodeError` (`__cause__ is None`) only when formatting at least one non-null element (`[]` and `[None]` return without error). Always pass a valid UTF-8 native format string in expressions (or collect and call eager `strftime` for platform-locale directives).

(expr-format-iso-to-text)=
```python
import polars as pl
import rstimes.pldt

frame = pl.DataFrame({
    "event": pl.Series([123456789, None], dtype=pl.Datetime("ns")),
})
expr = pl.col("event").pldt.isoformat(timespec="ns").alias("label")
print(frame.select(expr)["label"].to_list())
```

**Output**

```text
['1970-01-01T00:00:00.123456789', None]
```

(pldt-expr-strftime)=
```python
import polars as pl
import rstimes.pldt
frame = pl.DataFrame([pl.Series('event', [123_456_789, None], dtype=pl.Datetime('ns'))])
expr = pl.col('event').pldt.strftime('%f|%.3f|%.0f')
dates = frame.select(expr)['event']
print(dates.to_list())
```

**Output**

```text
['123456789|.123|', None]
```

---

## Export after collection

A collected column is an ordinary Polars `Series`. Wrap it with `Pldt(column)` to use `rsTimes`' checked `to_numpy()` / `to_pandas()` exports (which guard against valid `-(2**63)` ticks colliding with `NaT`) or Python object exports (`datetime()`, `timetz`); see [export, interop, and state for Pldt](pldt-interop-state.md).
