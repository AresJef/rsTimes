# Upgrade to rsTimes 2.0.0

> **Before you upgrade:** `rsTimes 2.0.0` requires **64-bit Python 3.13 or later** (on Python 3.12, pin `rsTimes==1.1.2` or upgrade Python first). If you are upgrading from `1.2.0`, review the five breaking-change checks below before deploying. If you are upgrading from `1.1.1` and have saved `Pldt` pickle files, keep your `1.1.1` environment intact and export them first—see {ref}`Upgrading from earlier releases <upgrade-earlier-releases>` at the bottom of this page.

Upgrade `rsTimes` while keeping only the optional extras your environment needs (`rsTimes==2.0.0` for core-only, or `[pandas]`, `[polars]`, `[dateutil]`):

```sh
python -m pip install --upgrade "rsTimes[pandas,polars]==2.0.0"
```

Declared dependency floors in `2.0.0`:

- **Core**: `numpy>=2.5.3`, `packaging>=22.0`, and `tzdata>=2026.5` on Windows.
- **`pandas` extra**: `pandas>=2.3.3` on Python 3.13–3.14 outside Windows ARM64, and `pandas>=3.0.6` on Python 3.15+ or Windows ARM64.
- **`polars` extra**: `polars>=2.0.0`.
- **`dateutil` extra**: `python-dateutil>=2.9`.

---

## What changed in 1.2.0 → 2.0.0 (who must change what)

### 1. Bare-tick inputs reject non-`NaN` floats such as `1.0`

In `1.2.0`, whole-number floats such as `1.0` were accepted as bare ticks in some column constructors. In `2.0.0`, bare-tick collection inputs (`Pddt([...], unit=...)`, `Pddt.parse(...)`, `Pldt([...], unit=...)`, `Pldt.parse(...)`) accept integers (including `__index__` objects and scalar 0D integer arrays) and preserve `float("nan")` as missing (`NaT` in `Pddt`, `null` in `Pldt`), while rejecting non-`NaN` floats (`1.0`, `inf`) with `TypeError`.

Single `date_range` endpoints (`start` / `end`) follow a separate role: `None` omits that boundary, integers are ticks in `unit`, non-`NaN` floats (`1.0`) raise `TypeError`, and missing values (`float("nan")`, `NaT`, `pd.NA`) raise `ValueError`.

(upgrade-bare-tick-vs-seconds)=
```python
from rstimes import Pddt, Pldt

# Raw integer ticks (float("nan") stays missing)
print(Pddt([1, float("nan")], unit="ms").asi8.tolist())
print(Pldt([1, float("nan")], unit="ms").to_physical().to_list())

# Use fromseconds() when floats represent seconds
print(Pddt.fromseconds([1.0], unit="ms").asi8.tolist())
print(Pldt.fromseconds([1.0], unit="ms").to_physical().to_list())
```

**Output**

```text
[1, -9223372036854775808]
[1, None]
[1000]
[1000]
```

### 2. `Decimal`, `Fraction`, `__float__`-only objects, booleans, and binary buffers are rejected

Numeric and date inputs now reject `bool` / NumPy boolean scalars, `Decimal`, `Fraction`, complex numbers, standalone extended-precision floats (such as a `numpy.longdouble` type distinct from standard `float64`), objects implementing only `__float__`, and binary buffers (`bytes`, `bytearray`, `memoryview`) with `TypeError` before dispatch—including on empty inputs and as the outer argument to `Delta.apply_many`.

Even on platforms (such as macOS ARM64) where `numpy.longdouble` displays `dtype('float64')`, it is still rejected with `TypeError` whenever it is a distinct extended-precision type rather than an alias for standard `float64` (only platforms where `numpy.longdouble` is itself an alias for a supported binary float type treat it as that type). Empty or all-`NaN` arrays with a distinct `numpy.longdouble` dtype also raise `TypeError` before column construction—they are not treated as empty sequences or missing values.

Convert `Decimal`, `Fraction`, or distinct `numpy.longdouble` values explicitly before calling `rsTimes`: use `float(...)` (or `.astype(float)` for arrays) when 64-bit binary floating-point rounding is acceptable, and decode binary buffers to `str` first. Call `int(...)` directly **only when the value is already an exact integer count in the target unit**; to keep fractional values such as `Decimal("1.5")` seconds exact without silently truncating `0.5` seconds, first scale to a finer unit and confirm there is no remainder (for example `Pydt.frommicroseconds(1500000)`), or explicitly round or reject non-whole remainders:

(upgrade-explicit-float-conversion)=
```python
from decimal import Decimal
import numpy as np
from rstimes import Pydt

# Before (1.2.0): Pydt.fromseconds(Decimal("1.5"))
# In 2.0.0, Decimal, Fraction, and distinct numpy.longdouble values raise TypeError.
# Convert explicitly to float when 64-bit binary rounding is acceptable:
value = Pydt.fromseconds(float(Decimal("1.5")))
from_longdouble = Pydt.fromseconds(float(np.longdouble(1.5)))
# Or scale to a finer unit once confirmed whole (do not truncate with int(Decimal("1.5"))):
exact = Pydt.frommicroseconds(1500000)
print(value.isoformat())
print(from_longdouble.isoformat())
print(exact.isoformat())
```

**Output**

```text
1970-01-01T00:00:01.500000
1970-01-01T00:00:01.500000
1970-01-01T00:00:01.500000
```

### 3. Positional-only `self` on 81 native `Pydt` instance methods

81 native `Pydt` instance methods (out of 84 native members moved onto the immutable native base, alongside the 3 read-only properties `quarter`, `millisecond`, and `tz`) now declare `self` as positional-only. Call them on an instance or pass the instance positionally instead of `self=`:

(upgrade-pydt-positional-self)=
```python
from rstimes import Pydt

dt = Pydt(2024, 5, 7)
# Before (1.2.0): Pydt.is_year(self=dt, year=2024)
# After (2.0.0):
print(dt.is_year(year=2024))
print(Pydt.is_year(dt, year=2024))
```

**Output**

```text
True
True
```

### 4. Unified exception handlers, compile-time format checks, and Polars `ComputeError`

Review `except` clauses and error-message assertions against these `2.0.0` boundaries:

| Area | `2.0.0` exception & phase | How to update your code |
| --- | --- | --- |
| Text parsing (`strptime`, `fromisoformat`, Polars Series offsets, unavailable registered zones) | `ParseError` (subclass of `RstimesError` and `ValueError`) | Place `except ParseError:` before `except ValueError:` to distinguish bad text from bad options or timezone state. |
| Out-of-range parsed/shifted dates, narrow exports, and container capacity | `OverflowError` (while direct `Pydt(10000, 1, 1)` / `replace(year=10000)` still raises `ValueError`) | Handle `OverflowError` on `parse_str`/`parse`, `Pydt + Delta`, `Pydt.fromdatetime64`, `Pddt.datetime()`/`date` (previously `ValueError` in `1.2.0`), `parse_to_epoch`, and `Pldt.combine`, `Pldt.pldt.diff`, or `Series.pldt.diff` text overflow. Keep wide columns in `"us"`/`"ms"` and read `.year`/`.isoformat()`/`.isocalendar()`. |
| Timezone state errors | `ValueError` | Attaching a non-`None` zone to an aware column with `tz_localize(...)` (previously `TypeError` in `1.2.0`) raises `ValueError` (`tz_localize(None)` still legally drops the zone keeping local wall clocks); `tz_convert(...)` on naive data (previously `TypeError` in `1.2.0`) or an unsupported `Pldt` source zone also raises `ValueError`. |
| UTF-8 encoding and unsupported NumPy units (`ps`/`fs`/`as`/`generic`) | `ValueError` (preserving `__cause__` on UTF-8 failures; valid generic `NaT` excluded) | Replace `except TypeError:` for unsupported NumPy units with `except ValueError:`. Note on `strftime("\ud800")`: eager `Pldt.strftime` / `Series.pldt.strftime` raise `UnicodeEncodeError` when formatting non-null values (empty/all-null inputs do not evaluate the format), while `Expr.pldt.strftime` raises `ValueError` at creation—always pass a valid UTF-8 format string. |
| Invalid `strptime` format (`%G` without `%V`, or `%G` with `%j`) | `ValueError` at format compile time | Expect immediate `ValueError` even on empty columns (`Pddt.strptime([], "%G")`) and when creating `Expr.pldt.strptime(...)`. |
| Polars `Expr.pldt` planning & execution | `polars.exceptions.ComputeError` (`Expr.pldt.<method>:` prefix, no parentheses) | Catch Python exceptions at expression creation and `ComputeError` at `collect_schema()`, `select()`, or `collect()`. Execution diagnostics report batch-local item positions, not guaranteed source row numbers. |
| `Pydt.__setstate__` business state | `TypeError` for wrong container/key type; `ValueError` for wrong tuple length | Core version/date/fold validation runs in `__reduce__` reconstruction; `__setstate__` validates subclass `dict` / `(dict, slots)` containers only. |

(upgrade-catch-parse-and-compute-errors)=
```python
import polars as pl
import rstimes.pldt
from rstimes import Pddt
from rstimes.errors import ParseError

try:
    Pddt.strptime(["not-a-date"], "%Y-%m-%d")
except ParseError as exc:
    print("parse:", type(exc).__name__)

try:
    pl.col("raw").pldt.strptime("%G", unit="us")
except ValueError as exc:
    print("compile:", type(exc).__name__)

frame = pl.DataFrame({"raw": ["2024-01-31", "not-a-date"]})
try:
    frame.select(pl.col("raw").pldt.parse(unit="us"))
except pl.exceptions.ComputeError as exc:
    print("execute:", type(exc).__name__)
```

**Output**

```text
parse: ParseError
compile: ValueError
execute: ComputeError
```

### 5. Timezone lookup key limits and container capacity bounds

- **Timezone lookup keys**: IANA timezone keys are bounded to **128 UTF-8 bytes** total (including `/`) and **64 UTF-8 bytes per path segment**; keys exceeding those limits or containing path traversal or reserved device names raise `ValueError`.
- **Capacity versus allocation**: Container size/capacity overflow raises `OverflowError`, whereas native memory allocation failure returns `MemoryError`.

See the [2.0.0 release notes](https://github.com/AresJef/rsTimes/blob/v2.0.0/docs/releases/v2.0.0.md) for the complete release summary.

---

(upgrade-earlier-releases)=
## Upgrading from earlier releases (1.1.x, 1.1.0, and 1.0.x)

### From `1.1.2` to `1.2.0+`

`1.2.0` dropped Python 3.12, standardized four-digit `%Y`/`%G` and negative-year padding, aligned `Pydt.toseconds()` single rounding, moved `Pydt.fromisoformat()` to the shared native ISO grammar, and made `Pydt.fromtimestamp()` OS-independent. See the [1.2.0 release notes](https://github.com/AresJef/rsTimes/blob/v1.2.0/docs/releases/v1.2.0.md) for details.

### From `1.1.1`: re-export `Pldt` pickles before upgrading

`Pldt` pickles created in `1.1.2` or `1.2.0` already use `rstimes.pldt._restore_pldt` (core version `1`) and continue to load directly in `2.0.0` (load only trusted pickle data). Only `1.1.1` and earlier `Pldt` pickles reference the removed private module `rstimes._pldt_state` and raise `ModuleNotFoundError: No module named 'rstimes._pldt_state'` in `2.0.0`.

Export saved `1.1.1` `Pldt` pickles **inside your `1.1.1` environment** before upgrading:

- **Arrow/Parquet (recommended, requires `pyarrow` in both environments)**: preserves `unit`, IANA timezone name, `name`, `null`s, and valid `-(2**63)` ticks.

  ```sh
  # Run in rsTimes 1.1.1
  python - <<'PY'
  import pickle
  import pyarrow.parquet as pq

  with open("events_111.pkl", "rb") as fh:
      col = pickle.load(fh)
  pq.write_table(col.to_frame().to_arrow(), "events_111.parquet")
  PY
  ```

  ```sh
  # Run in rsTimes 2.0.0
  python - <<'PY'
  import pickle
  import polars as pl
  import pyarrow.parquet as pq
  from rstimes import Pldt

  table = pq.read_table("events_111.parquet")
  series = pl.from_arrow(table).to_series().rename(table.column_names[0])
  col = Pldt(series)
  with open("events_200.pkl", "wb") as fh:
      pickle.dump(col, fh)
  PY
  ```

  Calling `.rename(table.column_names[0])` preserves unnamed (`""`) columns instead of letting Polars rename them to `"column_0"`. Re-attach any custom `Pldt` subclass attributes manually.

- **Without `pyarrow` (physical integer ticks)**: export `col.to_physical().to_list()` along with `col.dtype.time_unit`, `col.dtype.time_zone`, and `col.name` to JSON in `1.1.1`, then recreate with `Pldt(payload["ticks"], unit=payload["unit"], tz=payload["tz"], name=payload["name"])` in `2.0.0`. (Only use ISO text if every timestamp lies within `Pldt.fromisoformat`'s parseable year range and you store `unit`/`tz`/`name` separately.)

Other `1.1.1 → 1.1.2+` notes: replace any private module imports with public modules (`rstimes`, `rstimes.delta`, `rstimes.parser`, `rstimes.pydt`, `rstimes.pddt`, `rstimes.pldt`, `rstimes.errors`); recreate or re-pickle older version 1 `Configs` payloads (version 2 is required); and copy `Delta` instances via standard `copy.copy` / `copy.deepcopy`.

### From `1.1.0`: `isocalendar()` `Int64` year schema and earlier changes

In the pandas table and Polars Struct returned by `isocalendar()`, the `year` field now uses `Int64` and can be negative. If you declare the result schema yourself, change `year` to `Int64`. The `week` and `day` fields still use `UInt32`. See the {ref}`Pddt example <pddt-iso-week-year>` and the {ref}`Polars example <pldt-extract-iso-week-struct>`.

Other `1.1.1+` rules that remain active in `2.0.0`:

- Semi-month-start (`SMS`) ranges require an anchor from day `2` through `27` (`SMS-1` raises `ValueError`, even for `periods=0`), while semi-month-end (`SME`) accepts `1..27` ({ref}`Polars range frequencies <pldt-choose-range-frequency>`).
- Wide integer inputs exceeding signed 64-bit tick capacity report the first failing row ({ref}`out-of-range tick example <pldt-locate-wide-tick>`).
- Installed pandas or Polars versions below the supported minimum emit {ref}`DependencyWarning <dependency-warning-filter>`.
- Eager Polars unit-conversion errors identify the first inexact row and target unit ({ref}`recovery example <pldt-recover-inexact-eager-unit>`).

For exact archived documentation sites, consult the [1.2.0 documentation](https://aresjef.github.io/rsTimes/1.2.0/), [1.1.2 documentation](https://aresjef.github.io/rsTimes/1.1.2/), [1.1.1 documentation](https://aresjef.github.io/rsTimes/1.1.1/), [1.1.0 documentation](https://aresjef.github.io/rsTimes/1.1.0/), or [1.0.0 documentation](https://aresjef.github.io/rsTimes/1.0.0/) (including the [beta-to-1.0.0 migration guide](https://aresjef.github.io/rsTimes/1.0.0/compatibility/migration.html)).

### Earlier `1.0.x` patterns still verified in `2.0.0`

Create a separate `Configs` instance when date order changes (`yearfirst` and `dayfirst` are immutable once allocated):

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
