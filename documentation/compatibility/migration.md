# Upgrade to rsTimes 1.2.0

> **Before you upgrade:** `rsTimes 1.2.0` requires **Python 3.13 or later** (on Python 3.12, pin `rsTimes==1.1.2` or upgrade Python to 3.13+ first). If you are upgrading from `1.1.1` and have saved `Pldt` pickle files, keep your `1.1.1` environment intact and export them first—neither `1.1.2` nor `1.2.0` can unpickle `1.1.1` `Pldt` files directly. The recommended Parquet migration steps below require `pyarrow` in both your `1.1.1` and `1.2.0` environments; if you prefer not to install `pyarrow`, use the physical-tick or ISO text fallback described in the same section.

Upgrade `rsTimes` while keeping the optional extras your environment uses:

```bash
python -m pip install --upgrade "rsTimes[pandas,polars]==1.2.0"
```

## What changed in 1.1.2 → 1.2.0 (who must change what)

### 1. Python 3.13+ is now required (Python 3.12 removed)

`rsTimes 1.2.0` drops CPython 3.12 and ships **40 prebuilt wheels plus 1 source distribution** for 64-bit CPython `3.13`–`3.15` (including free-threaded `3.14t` and `3.15t`). If you must stay on Python 3.12, pin `rsTimes==1.1.2` until you upgrade Python to 3.13 or later. Minimum third-party dependency versions (`numpy`, `packaging`, `pandas`, `polars`, `python-dateutil`) are unchanged.

### 2. Four-digit year padding, negative years, and `Pddt.strftime` dtypes

- **Bare `%Y` and `%G`**: zero-pad to at least four digits on every platform across `Pydt`, `Pddt`, `Pldt` (both native numeric and eager system-fallback paths), and `Expr.pldt` (for example, `'0001'`, `'-0001'`, and `'-0001'` for `%G` on `0000-01-01`).
- **Negative years in `isoformat()` and `ctime()`**: consistently zero-pad to four digits (`'-0001'`) across `Pddt`, `Pldt`, and `Expr.pldt`.
- **`Pddt.strftime` return dtype**: dynamically follows the host `pd.DatetimeIndex([]).strftime("%Y").dtype` (`StringDtype` on pandas 3.x by default, `object` on pandas 2.x by default), falling back to `object` only when rendered output contains unpaired surrogate code points.
- **Custom `Pydt` `timetuple()` overrides**: called only once during `strftime()`, preserving host tuple validation and original exceptions on malformed months or short tuples.

### 3. Single-rounding `Pydt.toseconds()`

`Pydt.toseconds()` now rounds the exact rational value once to IEEE-754 `float64` (so `Pydt(1970, 1, 1, microsecond=5).toseconds()` returns `5e-06`), matching `Pddt.toseconds()` and `Pldt.toseconds()` bit-for-bit instead of showing the previous 1-ULP error. `Pydt.timestamp()` continues to inherit standard `datetime.timestamp()`.

### 4. Shared native ISO parsing in `Pydt.fromisoformat()`

`Pydt.fromisoformat()` now uses the shared native ISO grammar (within `Pydt`'s `1..9999` year range and microsecond truncation). It supports ordinal dates (`"2024-002"` and `"2024002"`), mixed basic/extended week dates (`"2024W01-1"`), and consistent local end-of-day `24[:00[:00[.0+]]]` across Python 3.13–3.15 (for example, `Pydt.fromisoformat("20240229T24Z")` rolls over to `2024-03-01T00:00:00+00:00`; both pre-rollover and post-rollover years must stay in `1..9999`). Column parsers (`Pddt.fromisoformat` and `Pldt.fromisoformat`) continue to reject all end-of-day `24` markers with `ValueError`.

### 5. OS-independent `Pydt.fromtimestamp()` and `Pydt.utcfromtimestamp()`

Both factories no longer depend on OS C runtime time functions, eliminating Windows `OSError` failures on negative timestamps. Integer seconds are handled exactly. For float-protocol inputs (including `Decimal` and `Fraction`), both factories first obtain an IEEE-754 `binary64` (`float`) value and round that value once to the nearest microsecond (ties to even). Both reject `bool` and `memoryview` with `TypeError` and raise `OverflowError` for out-of-range values, including integers wider than 128 bits. With `tz=None`, input validation finishes before resolving the shared `local` timezone service (`local_timezone()`); if `ZoneInfo` cannot find `UTC` or `Etc/UTC` in the available timezone data and the discovered local timezone name is `"UTC"` or `"Etc/UTC"`, it falls back to `datetime.timezone.utc` (other invalid or missing regional names still raise `ValueError`).

### 6. Wide-year, regional boundary, and `size=0` consistency

- Under an exact standard `zoneinfo.ZoneInfo`, whole-second-invariant sub-second `Pddt` operations (`millisecond`, `microsecond`, `nanosecond`, `fsp`, sub-second `floor`/`to_start_of`/`to_end_of`/`is_start_of`/`is_end_of`, and no-op `add(0)`/`sub(0)`) now support wide years beyond `9999` without a spurious `OverflowError` (non-no-op `ceil`, `round`, and `snap` still follow regional transitions, and custom `tzinfo` / `ZoneInfo` subclasses keep their callbacks).
- `Pydt` regional period boundaries (`to_start_of`, `to_end_of`, `is_start_of`, `is_end_of`) validate only the requested endpoint side against years `1` through `9999`.
- `Pldt` calendar factories (`fromordinal`, `fromisocalendar`, `fromdayofyear`) with explicit `size=0` validate argument types, shapes, low values, and DST policies first and return an empty column without raising spurious overflow errors on wide scalar years.

### 7. Embedded-NUL column names and surrogate-character errors

- Eager `Pldt` and `Series.pldt` operations preserve column names containing embedded NUL bytes (`"\x00"`) on single-column outputs (multi-field outputs keep their field-name contracts), covering queries, timezones, period operations, formatting/output, copies, factory inputs, and Arrow-backed pandas exports.
- Month/weekday selectors and period, snap, and frequency entry points raise an ordinary `ValueError` (never `UnicodeEncodeError`) with bounded escaped previews for plain `str` and NumPy string (`U`) arrays and safe type-name previews for `Pldt` `freq` string subclasses, without calling user `__repr__`.

See the [1.2.0 release notes](https://github.com/AresJef/rsTimes/blob/v1.2.0/docs/releases/v1.2.0.md).

## Upgrading from 1.1.1 (1.1.1 → 1.1.2+)

### 1. Re-export `1.1.1` `Pldt` pickles before upgrading

Since `1.1.2` (and continuing in `1.2.0`), `Pldt` pickle restoration lives at `rstimes.pldt._restore_pldt`, and the private module `rstimes._pldt_state` was removed. Unpickling a `1.1.1` `Pldt` file in `1.1.2` or `1.2.0` raises:

```text
ModuleNotFoundError: No module named 'rstimes._pldt_state'
```

To migrate saved `Pldt` pickle files losslessly—preserving the column's `unit`, IANA timezone name, `name`, `null`s, and valid `-(2**63)` (`i64::MIN`) ticks—use **Arrow/Parquet** (recommended):

1. **In your `1.1.1` environment**, load each pickled `Pldt` and write it to Parquet via Arrow:

   ```bash
   # Run in rsTimes 1.1.1
   python - <<'PY'
   import pickle
   import pyarrow.parquet as pq

   with open("events_111.pkl", "rb") as fh:
       col = pickle.load(fh)
   pq.write_table(col.to_frame().to_arrow(), "events_111.parquet")
   PY
   ```

2. **Upgrade to `1.2.0`** (or `1.1.2`), read the Arrow table back through Polars while restoring the original column name from `table.column_names[0]`, wrap it in `Pldt`, and save a fresh pickle (which now records `rstimes.pldt._restore_pldt`). Calling `.rename(table.column_names[0])` is required because an unnamed `Pldt(...)` has `name == ""`, and `pl.from_arrow(table).to_series()` otherwise renames an empty Arrow column name to `"column_0"`:

   ```bash
   # Run in rsTimes 1.2.0
   python - <<'PY'
   import pickle
   import polars as pl
   import pyarrow.parquet as pq
   from rstimes import Pldt

   table = pq.read_table("events_111.parquet")
   series = pl.from_arrow(table).to_series().rename(table.column_names[0])
   col = Pldt(series)
   with open("events_120.pkl", "wb") as fh:
       pickle.dump(col, fh)
   PY
   ```

Before removing your `1.1.1` environment, verify that each restored `1.2.0` column matches the original `1.1.1` `name`, `dtype`, and `to_physical()` values. Parquet transfers column data and Arrow metadata only; if you pickle a custom `Pldt` subclass with extra attributes, re-attach those attributes yourself in `1.2.0`.

**Fallbacks without `pyarrow`:**

- **Physical integer ticks (full 64-bit range, recommended without `pyarrow`):** Export nullable signed integer ticks (`col.to_physical().to_list()`) together with `col.dtype.time_unit`, `col.dtype.time_zone`, and `col.name`, then reconstruct in `1.2.0` with `Pldt(ticks, unit=..., tz=..., name=...)`:

  ```bash
  # Run in rsTimes 1.1.1
  python - <<'PY'
  import json, pickle

  with open("events_111.pkl", "rb") as fh:
      col = pickle.load(fh)
  payload = {
      "ticks": col.to_physical().to_list(),
      "unit": col.dtype.time_unit,
      "tz": col.dtype.time_zone,
      "name": col.name,
  }
  with open("events_111.json", "w", encoding="utf-8") as fh:
      json.dump(payload, fh)
  PY
  ```

  ```bash
  # Run in rsTimes 1.2.0
  python - <<'PY'
  import json, pickle
  from rstimes import Pldt

  with open("events_111.json", encoding="utf-8") as fh:
      payload = json.load(fh)
  col = Pldt(
      payload["ticks"],
      unit=payload["unit"],
      tz=payload["tz"],
      name=payload["name"],
  )
  with open("events_120.pkl", "wb") as fh:
      pickle.dump(col, fh)
  PY
  ```

- **ISO text fallback (ordinary parseable years only):** Plain ISO strings alone do **not** preserve column metadata—for example, `ms` and `ns` columns in `"Asia/Tokyo"` both format tick `0` as `'1970-01-01T09:00:00+09:00'`, and passing that bare list to `Pldt(...)` produces an unnamed `Datetime("us", "Etc/GMT-9")` column. Export full precision (such as `isoformat(timespec="ns")` for nanosecond columns) together with `unit` (`col.dtype.time_unit`), original IANA timezone name (`col.dtype.time_zone`), and `col.name`, then reconstruct with `Pldt.fromisoformat(strings, unit=..., tz=..., name=...)`. This text fallback only covers dates within `Pldt.fromisoformat`'s parseable year range: extreme ticks such as `-(2**63)` in `"ms"` or `"us"` format to years like `-292275055-...` or `-290308-...`, which raise `ValueError` in `fromisoformat`. Use the Arrow/Parquet path or the physical integer ticks fallback above for columns that contain out-of-range ticks.

### 2. Switch any private imports to public modules

Internal Python helpers were reorganized under `_core`, `_pddt`, and `_pldt` in `1.1.2`. Replace any private imports with the public module paths: `rstimes`, `rstimes.delta`, `rstimes.parser`, `rstimes.pydt`, `rstimes.pddt`, `rstimes.pldt`, and `rstimes.errors`.

### 3. `Configs` state format tightened to version 2

Since `1.1.2`, `Configs.__reduce_ex__` emits a 6-tuple version 2 state payload. Calling `Configs.__setstate__` with an older 5-tuple version 1 state raises `ValueError` (`Configs restore: unsupported state format`). Recreate `Configs` from your application setup code or re-pickle in `1.2.0`.

### 4. `Delta` copying uses standard `copy.copy` / `copy.deepcopy`

Since `1.1.2`, `Delta` no longer exposes direct `__copy__` or `__deepcopy__` methods; standard `copy.copy(delta)` and `copy.deepcopy(delta)` continue to work through `__reduce_ex__`. See the [1.1.2 release notes](https://github.com/AresJef/rsTimes/blob/v1.1.2/docs/releases/v1.1.2.md) for historical `1.1.2` details.

## Upgrading from 1.1.0 (1.1.0 → 1.1.1+)

In the pandas table and Polars Struct returned by `isocalendar()`, the `year` field now uses `Int64` and can be negative. If you declare the result schema yourself, change `year` to `Int64`. The `week` and `day` fields still use `UInt32`. See the {ref}`Pddt example <pddt-iso-week-year>` and the {ref}`Polars example <pldt-extract-iso-week-struct>`.

Other `1.1.1+` changes that remain active in `1.2.0`:

- Semi-month-start (`SMS`) ranges require an anchor from day `2` through `27` (`SMS-1` raises `ValueError`, even for `periods=0`), while semi-month-end (`SME`) accepts `1..27` ({ref}`Polars range frequencies <pldt-choose-range-frequency>`).
- Wide integer inputs exceeding signed 64-bit tick capacity report the first failing row ({ref}`out-of-range tick example <pldt-locate-wide-tick>`).
- Installed pandas or Polars versions below the supported minimum emit {ref}`DependencyWarning <dependency-warning-filter>`.
- Eager Polars unit-conversion errors identify the first inexact row and target unit ({ref}`recovery example <pldt-recover-inexact-eager-unit>`).

For earlier documentation sites, consult the [1.1.2 documentation](https://aresjef.github.io/rsTimes/1.1.2/), [1.1.1 documentation](https://aresjef.github.io/rsTimes/1.1.1/), [1.1.0 documentation](https://aresjef.github.io/rsTimes/1.1.0/), or [1.0.0 documentation](https://aresjef.github.io/rsTimes/1.0.0/) (including the [beta-to-1.0.0 migration guide](https://aresjef.github.io/rsTimes/1.0.0/compatibility/migration.html)).

## Earlier 1.0.x patterns still verified in 1.2.0

### Create a new `Configs` when date order changes

`yearfirst` and `dayfirst` are fixed when `Configs` is allocated. Create a separate `Configs` instance when parsing a source with a different date order:

(upgrade-configs-date-order)=
```python
from rstimes import Configs

first = Configs(yearfirst=False, dayfirst=True)
second = Configs(yearfirst=True, dayfirst=False)
print(first.order_hint())
print(second.order_hint())
```

**Output**

```text
D/M/Y
Y/M/D
```

Calling `reset_settings()` restores default token tables while keeping the instance's `yearfirst`/`dayfirst` flags (see [configure parsing rules](../guides/configs.md)).

### Parse grouped numeric text

Use `parse_to_integer` and `parse_to_float` with `allow_grouping=True` for grouped numeric strings:

(upgrade-numeric-token)=
```python
from rstimes import parse_to_integer

quantity = parse_to_integer("1,250", allow_grouping=True)
print(quantity)
```

**Output**

```text
1250
```

### Normalized workday ranges with offsets

Both `Pddt.date_range` and `Pldt.date_range` apply calendar rules and subsecond offsets before normalizing to midnight:

(upgrade-normalized-workday)=
```python
from datetime import timedelta

from pandas.tseries.offsets import BusinessDay
from rstimes import Pddt

rule = BusinessDay(
    offset=timedelta(hours=2), normalize=True
)
schedule = Pddt.date_range(
    "2024-01-13 23:00", periods=1, freq=rule, unit="us"
)
print(schedule[0].date())
```

**Output**

```text
2024-01-16
```

See [pandas date ranges](../guides/pddt.md), [Polars date ranges](../guides/pldt.md), [Delta state](../guides/delta.md), and [Pldt interop and state](../guides/pldt-interop-state.md).
