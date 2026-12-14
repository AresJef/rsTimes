# Upgrade to rsTimes 1.1.2

> **Before you upgrade:** If you have `Pldt` pickle files saved in `1.1.1`, keep your `1.1.1` environment intact and export them first—`1.1.2` cannot unpickle `1.1.1` `Pldt` files directly. The recommended Parquet migration steps below require `pyarrow` in both your `1.1.1` and `1.1.2` environments; if you prefer not to install `pyarrow`, use the physical-tick or ISO text fallback described in the same section.

Upgrade `rsTimes` while keeping the optional extras your environment uses:

```bash
python -m pip install --upgrade "rsTimes[pandas,polars]==1.1.2"
```

## What changed in 1.1.1 → 1.1.2 (who must change what)

### 1. Re-export `1.1.1` `Pldt` pickles before upgrading

In `1.1.2`, `Pldt` pickle restoration moved from `rstimes._pldt_state.restore` to `rstimes.pldt._restore_pldt`, and the private module `rstimes._pldt_state` was removed. Unpickling a `1.1.1` `Pldt` file in `1.1.2` raises:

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

2. **Upgrade to `1.1.2`**, read the Arrow table back through Polars while restoring the original column name from `table.column_names[0]`, wrap it in `Pldt`, and save a fresh `1.1.2` pickle (which now records `rstimes.pldt._restore_pldt`). Calling `.rename(table.column_names[0])` is required because an unnamed `Pldt(...)` has `name == ""`, and `pl.from_arrow(table).to_series()` otherwise renames an empty Arrow column name to `"column_0"`:

   ```bash
   # Run in rsTimes 1.1.2
   python - <<'PY'
   import pickle
   import polars as pl
   import pyarrow.parquet as pq
   from rstimes import Pldt

   table = pq.read_table("events_111.parquet")
   series = pl.from_arrow(table).to_series().rename(table.column_names[0])
   col = Pldt(series)
   with open("events_112.pkl", "wb") as fh:
       pickle.dump(col, fh)
   PY
   ```

Before removing your `1.1.1` environment, verify that each restored `1.1.2` column matches the original `1.1.1` `name`, `dtype`, and `to_physical()` values. Parquet transfers column data and Arrow metadata only; if you pickle a custom `Pldt` subclass with extra attributes, re-attach those attributes yourself in `1.1.2`.

**Fallbacks without `pyarrow`:**

- **Physical integer ticks (full 64-bit range, recommended without `pyarrow`):** Export nullable signed integer ticks (`col.to_physical().to_list()`) together with `col.dtype.time_unit`, `col.dtype.time_zone`, and `col.name`, then reconstruct in `1.1.2` with `Pldt(ticks, unit=..., tz=..., name=...)`:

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
  # Run in rsTimes 1.1.2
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
  with open("events_112.pkl", "wb") as fh:
      pickle.dump(col, fh)
  PY
  ```

- **ISO text fallback (ordinary parseable years only):** Plain ISO strings alone do **not** preserve column metadata—for example, `ms` and `ns` columns in `"Asia/Tokyo"` both format tick `0` as `'1970-01-01T09:00:00+09:00'`, and passing that bare list to `Pldt(...)` produces an unnamed `Datetime("us", "Etc/GMT-9")` column. Export full precision (such as `isoformat(timespec="ns")` for nanosecond columns) together with `unit` (`col.dtype.time_unit`), original IANA timezone name (`col.dtype.time_zone`), and `col.name`, then reconstruct with `Pldt.fromisoformat(strings, unit=..., tz=..., name=...)`. This text fallback only covers dates within `Pldt.fromisoformat`'s parseable year range: extreme ticks such as `-(2**63)` in `"ms"` or `"us"` format to years like `-292275055-...` or `-290308-...`, which raise `ValueError` in `fromisoformat`. Use the Arrow/Parquet path or the physical integer ticks fallback above for columns that contain out-of-range ticks.

### 2. Switch any private imports to public modules

Internal Python helpers were reorganized under `_core`, `_pddt`, and `_pldt`. Replace any private imports with the public module paths: `rstimes`, `rstimes.delta`, `rstimes.parser`, `rstimes.pydt`, `rstimes.pddt`, `rstimes.pldt`, and `rstimes.errors`.

### 3. `Configs` state format tightened to version 2

`Configs.__reduce_ex__` emits a 6-tuple version 2 state payload. Calling `Configs.__setstate__` with an older 5-tuple version 1 state now raises `ValueError` (`Configs restore: unsupported state format`). Recreate `Configs` from your application setup code or re-pickle in `1.1.2`.

### 4. `Delta` copying uses standard `copy.copy` / `copy.deepcopy`

`Delta` no longer exposes direct `__copy__` or `__deepcopy__` methods; standard `copy.copy(delta)` and `copy.deepcopy(delta)` continue to work through `__reduce_ex__`.

### 5. Public APIs and container inheritance carry over

If you use only public APIs, public signatures, return types/dtypes, minimum dependency versions, and host container inheritance (`Pydt` subclasses `datetime.datetime`, `Pddt` subclasses `pandas.DatetimeIndex`, `Pldt` subclasses `polars.Series`) carry over unchanged from `1.1.1` (internal private mixin bases were reorganized under `_core` and `_pldt`). See the [1.1.2 release notes](https://github.com/AresJef/rsTimes/blob/v1.1.2/docs/releases/v1.1.2.md).

## Upgrading from 1.1.0 (1.1.0 → 1.1.1+)

In the pandas table and Polars Struct returned by `isocalendar()`, the `year` field now uses `Int64` and can be negative. If you declare the result schema yourself, change `year` to `Int64`. The `week` and `day` fields still use `UInt32`. See the {ref}`Pddt example <pddt-iso-week-year>` and the {ref}`Polars example <pldt-extract-iso-week-struct>`.

Other `1.1.1+` changes that remain active in `1.1.2`:

- Semi-month-start (`SMS`) ranges require an anchor from day `2` through `27` (`SMS-1` raises `ValueError`, even for `periods=0`), while semi-month-end (`SME`) accepts `1..27` ({ref}`Polars range frequencies <pldt-choose-range-frequency>`).
- Wide integer inputs exceeding signed 64-bit tick capacity report the first failing row ({ref}`out-of-range tick example <pldt-locate-wide-tick>`).
- Installed pandas or Polars versions below the supported minimum emit {ref}`DependencyWarning <dependency-warning-filter>`.
- Eager Polars unit-conversion errors identify the first inexact row and target unit ({ref}`recovery example <pldt-recover-inexact-eager-unit>`).

For earlier documentation sites, consult the [1.1.1 documentation](https://aresjef.github.io/rsTimes/1.1.1/), [1.1.0 documentation](https://aresjef.github.io/rsTimes/1.1.0/), or [1.0.0 documentation](https://aresjef.github.io/rsTimes/1.0.0/) (including the [beta-to-1.0.0 migration guide](https://aresjef.github.io/rsTimes/1.0.0/compatibility/migration.html)).

## Earlier 1.0.x patterns still verified in 1.1.2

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
