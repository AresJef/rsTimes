# Guides

Choose a guide by the input you hold or the object you want to work with. Each guide pairs plain rules with standalone, runnable examples covering return types, locked storage units, timezones, and recovery from common errors.

---

(choose-date-number-or-unix-ms)=
## Date text, plain numbers, Unix milliseconds, or epoch seconds?

Start here when you are deciding which parsing or conversion entry point matches your raw input:

| Input you have | Use | What you get | Guide |
| --- | --- | --- | --- |
| Date/time text (`"2024-05-07"`, `"20240507"`, `"01/02/2024"`) — eager scalar or column | `parse_str`, `parse`, `Pydt.strptime`, `Pydt.fromisoformat` (or eager `Pddt.parse` / `Pldt.parse` / `Series.pldt.parse`) | `datetime.datetime` (or chosen `dtclass`), `Pydt`, or an eager date column (`ParseError` on bad text) | {ref}`Parse dates, epochs, and numbers <parse-date-number-or-unix-ms>` |
| Date/time text inside a Polars `DataFrame` / `LazyFrame` query | `Expr.pldt.parse`, `Expr.pldt.strptime`, `Expr.pldt.fromisoformat` | Native Polars `Expr` (bad text raises `polars.exceptions.ComputeError` during `select()` or `collect()`, not `ParseError`) | [Build and run Polars date expressions](expressions.md) |
| Plain numeric text (`"1,234"` with `allow_grouping=True`; `"EUR 1.234,56"` with `strict=False, allow_grouping=True`) — **not** dates | `parse_to_integer`, `parse_to_float` | Plain Python `int` (signed 128-bit) or `float` (`ValueError` on bad syntax/grouping) | [Parse integers and decimals](parsing.md#parse-integers-and-decimals-from-text) |
| Integer Unix milliseconds in UTC (`-1`, `1700000000000`) | `from_unix_ms` / `to_unix_ms` | UTC-aware `datetime.datetime` (years `1..9999`) ↔ Python `int` milliseconds | {ref}`Unix millisecond helpers <unix-ms-floor-negative-fraction>` |
| Numeric epoch seconds or ticks (`1`, `1.5`, `np.datetime64`) | `parse_to_epoch`, `parse`, `Pydt.fromtimestamp`, `Pydt.fromseconds`, `Pydt.frommicroseconds` (or `Pddt`/`Pldt` `fromseconds` for float columns) | Exact Python `int` ticks (no `1..9999` limit on `parse_to_epoch`), `datetime.datetime`, or `Pydt` | {ref}`Epoch ticks (parse_to_epoch) <parse-numeric-seconds-to-ms>` · [Work with Pydt](pydt.md#wall-clock-coordinates-versus-unix-instants) |

---

## Guides by container and topic

| Area | Guide | Best for |
| --- | --- | --- |
| Calendar arithmetic | [Shift dates and clocks with Delta](delta.md) | Calendar-aware shifts, fixed-ratio amounts, field replacements, exact nanosecond spans, NumPy/dateutil interop, and `pickle`. |
| Parsing & configuration | [Parse dates, epochs, and numbers](parsing.md) | `parse`, `parse_str`, `parse_to_epoch`, `strptime`, `fromisoformat`, `dtclass` hooks, Unix ms, and plain numeric text. |
| Parsing & configuration | [Configure parsing rules with Configs](configs.md) | Date order flags, custom vocabularies, timezone labels, `dateutil.parserinfo`, copies, snapshots, and thread safety. |
| Scalar `datetime` | [Work with scalar dates using Pydt](pydt.md) | Building `Pydt`, epoch factories, positional-only `self`, calendar shifts, period boundaries, rounding grids, and `diff`. |
| Scalar `datetime` | [Pydt timezones, formatting, and interop](pydt-timezones-interop.md) | Regional DST folds, timezone key bounds, formatting (`isoformat`/`ctime`), NumPy/pandas/dateutil interop, copy, and `pickle`. |
| pandas `DatetimeIndex` | [Create and build Pddt indexes](pddt.md) | Locked `s`/`ms`/`us`/`ns` units, bare ticks vs `fromseconds`, factory constructors, and date ranges. |
| pandas `DatetimeIndex` | [Pddt calendar, boundaries, and queries](pddt-operations.md) | Calendar shifts, field replacement, period boundaries, rounding grids, `diff`, and `isocalendar()`. |
| pandas `DatetimeIndex` | [Pddt timezones, output, and interop](pddt-timezones-interop.md) | DST localization policies, Arrow/NumPy/pandas exports, DataFrame usage, copy, and `pickle`. |
| Polars `Series` | [Build a Polars date column with Pldt](pldt.md) | `Pldt` columns, `Series.pldt`, locked `ms`/`us`/`ns` units, factories, and date ranges. |
| Polars `Series` | [Shift, round, diff, and query Pldt](pldt-operations.md) | Calendar shifts, `Delta` vs `timedelta` DST arithmetic, period boundaries, rounding grids, `diff`, and `isocalendar()`. |
| Polars `Series` | [Attach, convert, or remove a Polars date timezone](pldt-timezones.md) | Regional DST localization policies, timezone conversion, and `ZoneInfo` subclass boundaries. |
| Polars `Series` | [Export, interop, and state for Pldt](pldt-interop-state.md) | NumPy, pandas, and Arrow exchange without silent `NaT` collisions, formatting, copying, and `pickle`. |
| Polars `Expr` | [Build and run Polars date expressions](expressions.md) | `Expr.pldt` creation/planning/execution stages, factories, grouping, frozen `Configs` snapshots, and serialization. |
| Polars `Expr` | [Shift, round, diff, and query in Polars expressions](expressions-operations.md) | Calendar shifts, concrete `Delta` rules, unit conversions, period boundaries, rounding, and `isocalendar()`. |
| Polars `Expr` | [Handle timezones and outputs in Polars expressions](expressions-timezones-output.md) | Localization, DST policies, `timedf()`/`utctimedf()` Structs, numeric coordinates, and formatting. |
| End-to-end workflows | [Recipes across containers](../recipes.md) | Multi-container billing schedules, Polars text ingestion, and lossless Arrow round-trips. |

Hit an error or unexpected result? Jump straight to [Troubleshooting](../troubleshooting.md) or the [API reference](../api/index.md).

```{toctree}
:maxdepth: 1
:hidden:

delta
parsing
configs
pydt
pydt-timezones-interop
pddt
pddt-operations
pddt-timezones-interop
pldt
pldt-operations
pldt-timezones
pldt-interop-state
expressions
expressions-operations
expressions-timezones-output
/recipes
```
