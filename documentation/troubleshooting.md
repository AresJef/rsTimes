# Troubleshooting rsTimes

Diagnose errors by checking three things: the **failing phase** (creation, query planning, or evaluation), the **storage `unit` and timezone**, and whether the exception comes from `rsTimes` or from Python, pandas, or Polars.

<div class="rstimes-filter-bar">
  <input type="search" data-filter-input placeholder="Filter by error, method, or symptom (e.g. ParseError, NaT, DST, pickle)..." aria-label="Filter troubleshooting entries">
</div>

## Common errors and recovery steps

<div class="rstimes-trouble-item" data-filter-row>

**`ParseError` — text rejected or calendar field clamped**

- **Trigger**: `parse_str("2024-02-30", strict=True)` or unrecognizable text passed to `parse_str`, `Pddt.parse`, or `Pldt.parse`.
- **Phase**: Evaluation (or `select()`/`collect()` for `Expr.pldt.parse`).
- **Recovery & trade-off**: Inspect the reported position and preview. Use `strict=True` (see {ref}`strict parsing <parse-reject-impossible-day>`) when you want impossible calendar days like February 30 to raise `ParseError`; use default permissive parsing only when clamping invalid days or inferring missing fields is acceptable. For custom month/weekday words or day-first order, pass an explicit `Configs` object ([Configure parsing rules](guides/configs.md)).

</div>

<div class="rstimes-trouble-item" data-filter-row>

**`ConfigError` or `RuntimeError` — invalid parser configuration or concurrent edit**

- **Trigger**: Registering an invalid timezone offset or unknown vocabulary entry on `Configs`, or mutating one `Configs` instance from two threads at the same time.
- **Phase**: Configuration mutation (`Configs.set_*`, `Configs.add_*`, `Configs.tzoffset`) or concurrent parse.
- **Recovery & trade-off**: Fix the malformed token or offset range (`[-86399, 86399]` seconds) before parsing. In multi-threaded or free-threaded code, finish all `Configs` edits before sharing the instance across threads, or call `cfg.copy()` per thread ([Configure parsing rules](guides/configs.md) and [Free-threaded Python](compatibility/free-threaded.md)).

</div>

<div class="rstimes-trouble-item" data-filter-row>

**`ValueError` — fixed `unit` cannot represent a finer fraction**

- **Trigger**: `Pddt([0], unit="us") + Delta(nanoseconds=1)` or converting a nanosecond `Pddt`/`Pldt` to a coarser unit that would drop nonzero sub-unit digits.
- **Phase**: Operation or conversion (`+`, `-`, `as_unit`, `fromisoformat`, `to_pydatetime`).
- **Recovery & trade-off**: Existing `Pddt` (`s`/`ms`/`us`/`ns`) and `Pldt` (`ms`/`us`/`ns`) objects never silently round or widen their `unit`. Call `col.as_unit("ns")` before the operation to keep nanoseconds (wider storage range trade-off), or explicitly floor/round/truncate sub-unit precision first ([Core concepts](getting-started/concepts.md)).

</div>

<div class="rstimes-trouble-item" data-filter-row>

**`OverflowError` — date out of range or NumPy `NaT` collision**

- **Trigger**: Calendar shift past `date.min`/`date.max` (`Pydt`) or past 64-bit storage bounds (`Pddt`/`Pldt`), or calling `Pldt.to_numpy()` on a column containing a valid `-(2**63)` timestamp.
- **Phase**: Evaluation or export (`to_numpy()`, calendar move, `as_unit("ns")` on far dates).
- **Recovery & trade-off**: For wide historical/future years, keep a coarser storage unit (`"us"` or `"ms"` instead of `"ns"`). For `Pldt` columns containing valid `-(2**63)`, export via `to_arrow()` to keep independent validity, or pass `allow_nat_collision=True` to `to_numpy()` if converting that tick to `NaT` is acceptable ({ref}`Exchange exact timestamps through Arrow <exchange-roundtrip-full-date-tick>`).

</div>

<div class="rstimes-trouble-item" data-filter-row>

**DST `ambiguous` or `nonexistent` wall clock raises `ValueError`**

- **Trigger**: Localizing a spring-forward gap (`2024-03-10 02:30` in `"America/New_York"`) or fall-back overlap (`2024-11-03 01:30`) without an explicit policy.
- **Phase**: Localization (`tz_localize`, `tz_switch`) or calendar shift across a regional timezone boundary.
- **Recovery & trade-off**: Pass `ambiguous` (`"earliest"`, `"latest"`, `"infer"`, `"NaT"`/`"null"`, or a boolean mask) and `nonexistent` (`"shift_forward"`, `"shift_backward"`, `"NaT"`/`"null"`, or a fixed duration) explicitly. On `Pydt`, inspect or set `fold=0`/`1`. Shifting or masking alters either the local wall clock or missingness—see [Pydt timezones](guides/pydt-timezones-interop.md), [Pddt timezones](guides/pddt-timezones-interop.md), and [Pldt timezones](guides/pldt-timezones.md).

</div>

<div class="rstimes-trouble-item" data-filter-row>

**Polars `ComputeError` — expression runs but fails at `select()` / `collect()`**

- **Trigger**: A bad input value, out-of-range regional timezone date, or precision mismatch inside an `Expr.pldt.*` expression.
- **Phase**: Execution (`DataFrame.select()` or `LazyFrame.collect()`), not expression creation.
- **Recovery & trade-off**: Expression construction validates arguments and captures a configuration snapshot immediately, then defers row evaluation to Polars execution. If you edited `Configs` after creating the expression, rebuild the expression. Inspect the failing column dtype/unit with `collect_schema()` before running `collect()` ([Polars expressions](guides/expressions.md)).

</div>

<div class="rstimes-trouble-item" data-filter-row>

**`DependencyWarning` or missing optional integration (`.pldt`, pandas, dateutil)**

- **Trigger**: Accessing `Pddt`, `Pldt`, `Series.pldt`, `Expr.pldt`, or `from_relativedelta` when the optional package is missing, below the supported floor, or installed after Python started.
- **Phase**: Import or first access to the optional entry point.
- **Recovery & trade-off**: Install the matching extra (`rsTimes[pandas]`, `rsTimes[polars]`, or `rsTimes[dateutil]`) and restart Python. To register `.pldt` on native Polars `Series`/`Expr`, import `rstimes.pldt` (or `from rstimes import Pldt`). Filter version warnings specifically via {ref}`DependencyWarning <dependency-warning-filter>` rather than silencing all warnings ([Installation](getting-started/install.md) and [Compatibility](compatibility/index.md)).

</div>

<div class="rstimes-trouble-item" data-filter-row>

**`ModuleNotFoundError: No module named 'rstimes._pldt_state'` after upgrading to 1.1.2**

- **Trigger**: Calling `pickle.loads(...)` in `rsTimes 1.1.2` on a `Pldt` pickle written by `rsTimes 1.1.1`.
- **Phase**: Deserialization (`pickle.load` / `pickle.loads`).
- **Recovery & trade-off**: In `1.1.2`, `Pldt` pickle restoration moved to `rstimes.pldt._restore_pldt` and `rstimes._pldt_state` was removed. Load the old pickle in `1.1.1`, export the data to Arrow/Parquet or ISO strings, upgrade to `1.1.2`, and recreate the `Pldt` object. See the [Migration guide](compatibility/migration.md).

</div>

<div class="rstimes-trouble-item" data-filter-row>

**Unexpected return type, missing `.replace`, or month-end drift**

- **Trigger**: Calling an inherited host method (returning a plain `datetime`, `DatetimeIndex`, or `polars.Series`), calling `Series.replace` instead of `.pldt.replace`, or adding then subtracting one month from January 31.
- **Phase**: Runtime result inspection.
- **Recovery & trade-off**: Use `Pddt.pddt.replace(...)` or `Pldt.pldt.replace(...)` for date-field replacement (host `.replace` replaces values). Month-end clamping is not reversible (`Jan 31 + 1m → Feb 29`, `Feb 29 - 1m → Jan 29`). For static typing of registered `.pldt` accessors, see [Type checking](compatibility/type-checking.md); for host return rules, see [Core concepts](getting-started/concepts.md) and [API reference](api/index.md).

</div>

---

## Protocol edge cases and known limitations

External callbacks, custom `tzinfo` objects, and subclass copy hooks preserve their real Python behavior and original exceptions. For documented edge cases—including custom timezone carriers at repeated fall-back folds and copy/pickle reduction hooks—see [Known issues and protocol limits](compatibility/known-issues.md).

## Reporting a bug

When opening an issue on [GitHub](https://github.com/AresJef/rsTimes/issues), include:

1. `rsTimes` version (`importlib.metadata.version("rsTimes")`), Python version/ABI (including whether free-threaded `t`), and optional dependency versions (`numpy`, `pandas`, `polars`, `pyarrow`, `python-dateutil`).
2. A minimal standalone reproducer showing exact inputs, storage `unit`, timezone, and missing values (`NaT`/`null`).
3. For Polars expressions, both `collect_schema()` and the failing `select()` or `collect()` call with the full traceback.
