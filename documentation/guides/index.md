# Guides

Choose a guide by the object you have or the task you need to complete. Each guide pairs plain rules with standalone, runnable examples covering return types, fixed storage units, timezones, and recovery from common errors.

| Area | Guide | Best for |
| --- | --- | --- |
| Calendar arithmetic | [Shift dates and clocks with Delta](delta.md) | Calendar-aware shifts, field replacements, exact nanosecond spans, NumPy/dateutil interop, and `pickle`. |
| Parsing & configuration | [Parse dates, epochs, and numbers](parsing.md) | `parse`, `parse_str`, `parse_to_epoch`, `strptime`, `fromisoformat`, `dtclass` hooks, Unix ms, and numeric text. |
| Parsing & configuration | [Configure parsing rules with Configs](configs.md) | Date order flags, custom vocabularies, timezone labels, `dateutil.parserinfo`, copies, and snapshots. |
| Scalar `datetime` | [Work with scalar dates using Pydt](pydt.md) | Building `Pydt`, calendar shifts, period boundaries, rounding grids, and boundary counts (`diff`). |
| Scalar `datetime` | [Pydt timezones, formatting, and interop](pydt-timezones-interop.md) | Regional DST folds, formatting (`isoformat`/`ctime`), NumPy/pandas/dateutil interop, copy, and `pickle`. |
| pandas `DatetimeIndex` | [Create and build Pddt indexes](pddt.md) | Fixed `s`/`ms`/`us`/`ns` units, factory constructors, and date range generation. |
| pandas `DatetimeIndex` | [Pddt calendar, boundaries, and queries](pddt-operations.md) | Calendar shifts, field replacement, period boundaries, rounding grids, `diff`, and `isocalendar()`. |
| pandas `DatetimeIndex` | [Pddt timezones, output, and interop](pddt-timezones-interop.md) | DST localization policies, Arrow/NumPy/pandas exports, DataFrame usage, copy, and `pickle`. |
| Polars `Series` | [Build a Polars date column with Pldt](pldt.md) | `Pldt` columns, `Series.pldt`, fixed `ms`/`us`/`ns` units, factories, and date ranges. |
| Polars `Series` | [Shift, round, diff, and query Pldt](pldt-operations.md) | Calendar shifts, `Delta` vs duration arithmetic, period boundaries, rounding grids, `diff`, and `isocalendar()`. |
| Polars `Series` | [Attach, convert, or remove a Polars date timezone](pldt-timezones.md) | Regional DST localization policies, timezone conversion, and `ZoneInfo` subclass boundaries. |
| Polars `Series` | [Export, interop, and state for Pldt](pldt-interop-state.md) | NumPy, pandas, and Arrow exchange without silent `NaT` collisions, formatting, copying, and `pickle`. |
| Polars `Expr` | [Build and run Polars date expressions](expressions.md) | `Expr.pldt` creation/schema/evaluation stages, factories, grouping, snapshots, and serialization. |
| Polars `Expr` | [Shift, round, diff, and query in Polars expressions](expressions-operations.md) | Calendar shifts, concrete `Delta` rules, unit conversions, period boundaries, rounding, and `isocalendar()`. |
| Polars `Expr` | [Handle timezones and outputs in Polars expressions](expressions-timezones-output.md) | Localization, DST policies, `timedf()`/`utctimedf()` Structs, numeric coordinates, and formatting. |

For end-to-end workflows combining multiple containers, see [Recipes](../recipes.md). For exact parameter tables and signatures, see the [API reference](../api/index.md).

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
```
