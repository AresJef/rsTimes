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

- **Trigger**: Registering an invalid timezone offset or conflicting vocabulary entry via `Configs.add_*` / `Configs.set_*` (`Configs.tzoffset` is a read-only dictionary snapshot), or overlapping edits and reads on the same `Configs` instance from multiple threads.
- **Phase**: Configuration mutation (`add_tzoffset`, `set_tzoffset`, `add_*`, `set_*`) or concurrent parse.
- **Recovery & trade-off**: Fix the malformed token or offset range (`[-86399, 86399]` seconds) before parsing. In multi-threaded or free-threaded code, finish all `Configs` edits before publishing the instance to threads, synchronize external edits, or make independent copies beforehand with `copy.copy(cfg)` (`Configs` has no `.copy()` method). Concurrent edits can conflict or raise `RuntimeError`, so do not rely on exceptions to detect every race ([Configure parsing rules](guides/configs.md) and [Free-threaded Python](compatibility/free-threaded.md)).

</div>

<div class="rstimes-trouble-item" data-filter-row>

**`ValueError` — fixed `unit` cannot represent a finer fraction (operations vs `as_unit` vs `to_pydatetime`)**

- **Trigger**: In-unit operations such as `Pddt([0], unit="us") + Delta(nanoseconds=1)`, lossless `fromisoformat`/`parse` with sub-unit digits, or calling `as_unit("us", round_ok=False)` on a nanosecond column with nonzero sub-microsecond ticks. (By contrast, `as_unit("us")` with default `round_ok=True` floors toward the earlier tick—including negative timestamps—and `Pddt.to_pydatetime()` returns microsecond `datetime` values without raising `ValueError`.)
- **Phase**: In-unit arithmetic/parsing (`+`, `-`, `fromisoformat`, `parse`) or checked conversion (`as_unit(..., round_ok=False)`).
- **Recovery & trade-off**: Existing `Pddt` (`s`/`ms`/`us`/`ns`) and `Pldt` (`ms`/`us`/`ns`) objects never silently change their `unit`. Call `col.as_unit("ns")` before the operation to keep nanoseconds (trade-off: `"ns"` has a **narrower** representable year range than `"us"`, `"ms"`, or `"s"`, so distant dates such as year `10000` raise `OverflowError`), or explicitly floor/round/truncate sub-unit precision first ([Core concepts](getting-started/concepts.md)).

</div>

<div class="rstimes-trouble-item" data-filter-row>

**`OverflowError` or `ValueError` — date out of range or NumPy `NaT` collision**

- **Trigger**: `Pydt` calendar methods (`add`, `sub`, `to_*`) moving outside years `1..9999` (`OverflowError`), `Pydt + Delta(...)` / `Pydt - Delta(...)` moving outside years `1..9999` (`ValueError`, e.g. `year 10000 is out of range`), `Pddt`/`Pldt` overflowing 64-bit storage bounds (`OverflowError`, such as converting year `10000` to `"ns"`), or `Pldt.to_numpy()` encountering a valid `-(2**63)` tick (`OverflowError`).
- **Phase**: Evaluation, unit conversion (`as_unit("ns")`), or export (`to_numpy()`).
- **Recovery & trade-off**: For wide historical/future years on columns, keep a coarser storage unit (`"us"` or `"ms"` instead of `"ns"`). For `Pldt` columns containing valid `-(2**63)`, export via `to_arrow()` to keep independent validity, or pass `allow_nat_collision=True` to `to_numpy()` if converting that tick to `NaT` is acceptable ({ref}`Exchange exact timestamps through Arrow <exchange-roundtrip-full-date-tick>`).

</div>

<div class="rstimes-trouble-item" data-filter-row>

**DST `ambiguous` or `nonexistent` wall clock raises `ValueError` (or `TypeError` on `Pydt`)**

- **Trigger**: Localizing a spring-forward gap (`2024-03-10 02:30` in `"America/New_York"`) or fall-back overlap (`2024-11-03 01:30`) without a supported policy, or passing `ambiguous=`/`nonexistent=` to scalar `Pydt.tz_localize`.
- **Phase**: Localization (`tz_localize`, `tz_switch`) or `Pydt` construction.
- **Recovery & trade-off**:
  - **`Pddt`, `Pldt`, and `Expr.pldt`**: pass `ambiguous` as `"raise"`, `"NaT"`, `"infer"`, a `bool`, or an equal-length boolean sequence, and `nonexistent` as `"raise"`, `"NaT"`, `"shift_forward"`, `"shift_backward"`, or a `timedelta`. Use the string `"NaT"` on both containers (`Pddt` produces `NaT`, `Pldt` produces Polars `null`); `"earliest"`, `"latest"`, and `"null"` are rejected with `ValueError`.
  - **`Pydt`**: does not accept `ambiguous`/`nonexistent` (`TypeError`). Nonexistent wall times raise `ValueError` even with `fold=1`; repeated fall-back wall times default to `fold=0` and use `fold=0`/`1` to choose the occurrence. See [Pydt timezones](guides/pydt-timezones-interop.md), [Pddt timezones](guides/pddt-timezones-interop.md), and [Pldt timezones](guides/pldt-timezones.md).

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

**`ModuleNotFoundError: No module named 'rstimes._pldt_state'` after upgrading from 1.1.1 to 1.1.2+ / 1.2.0**

- **Trigger**: Calling `pickle.loads(...)` in `rsTimes 1.1.2` or `1.2.0` on a `Pldt` pickle written by `rsTimes 1.1.1`.
- **Phase**: Deserialization (`pickle.load` / `pickle.loads`).
- **Recovery & trade-off**: Since `1.1.2` (including `1.2.0`), `Pldt` pickle restoration lives in `rstimes.pldt._restore_pldt` and `rstimes._pldt_state` was removed. Load the old pickle in `1.1.1`, export the column to Arrow/Parquet (recommended) or nullable physical integer ticks with `unit`/`tz`/`name` (use ISO strings only for ordinary parseable years), upgrade to `1.2.0`, and recreate the `Pldt` object. See the [Migration guide](compatibility/migration.md).

</div>

<div class="rstimes-trouble-item" data-filter-row>

**Unexpected return type, direct `.replace` behavior, or month-end drift**

- **Trigger**: Calling an inherited host method (returning a plain `datetime`, `DatetimeIndex`, or `polars.Series`), calling `Pddt.replace(...)` directly (raises `AttributeError` on pandas 2.3/3.0 where `pandas.DatetimeIndex` has no `.replace` method, or calls inherited whole-value `Index.replace(...)` on pandas 3.1+, returning a plain `pandas.DatetimeIndex` and raising `TypeError` for field keywords such as `day=1`), calling `Pldt.replace` (inherited `Series.replace`) instead of `.pldt.replace`, or adding then subtracting one month from January 31.
- **Phase**: Runtime result inspection.
- **Recovery & trade-off**: Use `Pddt.pddt.replace(...)` or `Pldt.pldt.replace(...)` for strict date-field replacement across all supported pandas and Polars versions (on pandas 3.1+ and Polars, inherited `.replace(...)` replaces whole values). Month-end clamping is not reversible (`Jan 31 + 1m → Feb 29`, `Feb 29 - 1m → Jan 29`). For static typing of registered `.pldt` accessors, see [Type checking](compatibility/type-checking.md); for host return rules, see [Core concepts](getting-started/concepts.md) and [API reference](api/index.md).

</div>

---

## Protocol edge cases and known limitations

External callbacks, custom `tzinfo` objects, and subclass copy hooks preserve their real Python behavior and original exceptions. For documented edge cases—including custom timezone carriers at repeated fall-back folds and copy/pickle reduction hooks—see [Known issues and protocol limits](compatibility/known-issues.md).

## Reporting a bug

When opening an issue on [GitHub](https://github.com/AresJef/rsTimes/issues), include:

1. `rsTimes` version (`importlib.metadata.version("rsTimes")`), Python version/ABI (including whether free-threaded `t`), and optional dependency versions (`numpy`, `pandas`, `polars`, `pyarrow`, `python-dateutil`).
2. A minimal standalone reproducer showing exact inputs, storage `unit`, timezone, and missing values (`NaT`/`null`).
3. For Polars expressions, both `collect_schema()` and the failing `select()` or `collect()` call with the full traceback.
