# Troubleshooting rsTimes

Diagnose errors by checking three things: the **failing phase** (creation, query planning, or evaluation), the **locked storage `unit` and timezone**, and whether the exception comes from `rsTimes` or from Python, pandas, or Polars.

<div class="rstimes-filter-bar">
  <input type="search" data-filter-input placeholder="Filter by error, method, or symptom (e.g. ParseError, ComputeError, float, self, NaT, DST, pickle)..." aria-label="Filter troubleshooting entries">
</div>

## Common errors and recovery steps

<div class="rstimes-trouble-item" data-filter-row>

**`ParseError` — direct date text rejected (`parse_str`, `Pddt.parse`, `Pldt.parse`, `strptime`, `fromisoformat`)**

- **Trigger**: `parse_str("2024-02-30", strict=True)`, `Pddt.strptime(["bad"], "%Y-%m-%d")`, `Pldt.fromisoformat(["2024-02-29T24:00:00"])`, an invalid UTC offset in Polars Series text, or an unavailable registered timezone in `Configs`.
- **Phase**: Immediate evaluation of scalar or eager column parsers (for Polars `Expr.pldt.*` queries, see the separate `ComputeError` card below).
- **Recovery & trade-off**: Catch `ParseError` before `ValueError` (since `ParseError` subclasses `RstimesError` and `ValueError`) and inspect the reported position and 96-code-point preview. Use `strict=True` (see {ref}`strict parsing <parse-reject-impossible-day>`) to reject impossible calendar days such as February 30; keep default permissive parsing only when clamping invalid days or inferring missing fields is acceptable. For day-first order or custom words, pass an explicit `Configs` object ([Configure parsing rules](guides/configs.md)).

</div>

<div class="rstimes-trouble-item" data-filter-row>

**Polars `ComputeError` — `Expr.pldt` fails during query planning (`collect_schema()`) or execution (`select()` / `collect()`)**

- **Trigger**: An unsupported input column dtype at planning, or a bad text value, non-`NaN` float in a float column, out-of-range regional timezone date, or precision mismatch during execution inside `Expr.pldt.*` (prefixed with `Expr.pldt.<method>:`, without parentheses).
- **Phase**: Query planning (`LazyFrame.collect_schema()`, no row index) or batch execution (`DataFrame.select()` / `LazyFrame.collect()`), not expression creation.
- **Recovery & trade-off**: Expression creation validates static options, compiles `strptime` formats, and freezes a `Configs` snapshot immediately, raising ordinary Python exceptions (`TypeError`/`ValueError`). Planning and execution errors raise `polars.exceptions.ComputeError`. Note that execution diagnostics report the **batch-local item position** inside the evaluated chunk, which is not guaranteed to match the original source row number after filtering or chunking. Inspect column dtypes with `collect_schema()` before running `collect()`, and rebuild the expression if you edited `Configs` afterward ([Polars expressions](guides/expressions.md)).

</div>

<div class="rstimes-trouble-item" data-filter-row>

**`TypeError` — bare-tick float (`1.0`), `Decimal`, `Fraction`, extended-precision float, boolean, or binary buffer rejected**

- **Trigger**: `Pddt([1.0], unit="ms")`, `Pldt([1.0], unit="ms")`, `Pddt.date_range(1.0, periods=1, freq="D", unit="ms")`, `Pydt.fromseconds(Decimal("1.5"))`, `Pydt.fromseconds(np.longdouble(1.5))`, `Pddt.fromseconds(np.array([], dtype=np.longdouble), unit="ms")`, `Pldt(np.array([np.nan], dtype=np.longdouble), unit="ms")` (on platforms where `numpy.longdouble` is distinct from standard `float64`, even when its `dtype` prints as `float64` such as on macOS ARM64), `Delta(days=True)`, or `Delta(days=1).apply_many(b"abc")`.
- **Phase**: Immediate input validation at call time (before dispatching, iterating, or converting dtypes—including on empty inputs and empty or all-`NaN` arrays with a distinct `numpy.longdouble` dtype).
- **Recovery & trade-off**: Pass integers (including `__index__` objects or scalar 0D integer arrays) for bare-tick columns (`float("nan")` remains missing `NaT`/`null` in bare-tick collections, while missing `date_range` endpoints raise `ValueError`), or call `fromseconds(...)` when your floats represent seconds. Convert `Decimal`, `Fraction`, or distinct `numpy.longdouble` values explicitly: use `float(...)` (or `.astype(float)` for arrays) when 64-bit binary rounding is acceptable; call `int(...)` directly **only when the value is already an exact integer count in the target unit**—for fractional exact values such as `Decimal("1.5")` seconds, scale to a finer unit and confirm there is no remainder first (for example `Pydt.frommicroseconds(1500000)`), or explicitly round or reject non-whole remainders instead of silently truncating with `int(Decimal("1.5"))`. (Only on platforms where `numpy.longdouble` is itself an alias for a supported binary float type is it accepted directly as that type.) Pass `int` instead of `bool`, and decode `bytes`/`bytearray`/`memoryview` to `str` before calling `rsTimes` ([Upgrade to 2.0.0](compatibility/migration.md)).

</div>

<div class="rstimes-trouble-item" data-filter-row>

**`TypeError` — passing `self=` by keyword to a native `Pydt` instance method**

- **Trigger**: Calling an unbound native `Pydt` instance method with keyword `self=`, such as `Pydt.is_year(self=dt, year=2024)` (affects 81 native `Pydt` instance methods).
- **Phase**: Immediate Python argument binding at call time.
- **Recovery & trade-off**: Call the method on the instance (`dt.is_year(year=2024)`) or pass the receiver positionally (`Pydt.is_year(dt, year=2024)`). No runtime behavior changes once bound ([Work with scalar dates using Pydt](guides/pydt.md)).

</div>

<div class="rstimes-trouble-item" data-filter-row>

**`ValueError` — invalid `strptime` format rejected at compile time (even on empty columns or `Expr` creation)**

- **Trigger**: `Pddt.strptime([], "%G")`, `Pldt.strptime([], "%G")`, or `pl.col("raw").pldt.strptime("%G", unit="us")` where an ISO week-year directive (`%G`) is missing `%V` or conflicts with `%j`.
- **Phase**: Format compilation at call or expression creation time—before any row is read.
- **Recovery & trade-off**: Provide a complete, non-conflicting format string (for example, `"%G-W%V-%u"`) before building or executing the query. Because format compilation runs upfront, empty inputs no longer hide broken format strings ([Upgrade to 2.0.0](compatibility/migration.md)).

</div>

<div class="rstimes-trouble-item" data-filter-row>

**`ConfigError` or `RuntimeError` — invalid parser configuration or concurrent edit conflict**

- **Trigger**: Registering a conflicting token or out-of-range timezone offset via `Configs.add_*` / `Configs.set_*` (`ConfigError`), or editing a `Configs` instance while another thread reads or edits the same instance (`RuntimeError`).
- **Phase**: Configuration mutation (`ConfigError` / `RuntimeError`) or concurrent parse (`RuntimeError`).
- **Recovery & trade-off**: Fix the malformed token or offset range (`[-86399, 86399]` seconds) before parsing; failed mutations leave the existing `Configs` unchanged. In multi-threaded or free-threaded code, finish all `Configs` edits before sharing the instance across threads, synchronize external edits, or make independent copies beforehand with `copy.copy(cfg)` (`Configs` has no `.copy()` method). Concurrent read-only parsing is thread-safe, whereas concurrent writes can raise `RuntimeError` and should never rely on exceptions to catch every race ([Configure parsing rules](guides/configs.md) and [Free-threaded Python](compatibility/free-threaded.md)).

</div>

<div class="rstimes-trouble-item" data-filter-row>

**`ValueError` — locked `unit` cannot represent a finer fraction (operations vs `as_unit` vs `to_pydatetime`)**

- **Trigger**: In-unit operations such as `Pddt([0], unit="us") + Delta(nanoseconds=1)`, lossless `fromisoformat`/`parse` with sub-unit digits, or calling `as_unit("us", round_ok=False)` on a nanosecond column with nonzero sub-microsecond ticks. (By contrast, `as_unit("us")` with default `round_ok=True` floors toward the earlier tick—including negative timestamps—and `Pddt.to_pydatetime()` returns microsecond `datetime` values without raising `ValueError`.)
- **Phase**: In-unit arithmetic/parsing (`+`, `-`, `fromisoformat`, `parse`) or checked conversion (`as_unit(..., round_ok=False)`).
- **Recovery & trade-off**: Existing `Pddt` (`s`/`ms`/`us`/`ns`) and `Pldt` (`ms`/`us`/`ns`) objects never silently change their `unit`. Call `col.as_unit("ns")` before the operation to keep nanoseconds (trade-off: `"ns"` has a **narrower** representable year range than `"us"`, `"ms"`, or `"s"`, so distant dates such as year `10000` raise `OverflowError`), or explicitly floor/round/truncate sub-unit precision first ([Core concepts](getting-started/concepts.md)).

</div>

<div class="rstimes-trouble-item" data-filter-row>

**`OverflowError` or `ValueError` — date out of range, capacity limit, or NumPy `NaT` collision**

- **Trigger**:
  - **`OverflowError`**: valid relative moves (`Pydt.add`, `Pydt.sub`, `Pydt.to_year`, `Pydt.to_month`, `Pydt.to_day`, etc.) or `Pydt + Delta(...)` / `Pydt - Delta(...)` whose computed result falls outside years `1..9999`; parsing or converting valid wide years into narrow `1..9999` targets (`parse_str`, `Pydt.fromdatetime64`, `Pddt.datetime()`, `Pddt.date`); `Pddt`/`Pldt` overflowing 64-bit storage bounds (such as converting year `10000` to `"ns"`); container capacity limits; or `Pldt.to_numpy()` encountering a valid `-(2**63)` tick.
  - **`ValueError`**: passing an explicit out-of-range calendar field value outside `1..9999` (such as `Pydt(10000, 1, 1)`, `dt.replace(year=10000)`, `dt.to_date(year=10000)`, `dt.to_datetime(year=10000)`, `Pydt.fromisocalendar(10000, 1, 1)`, or `Pydt.fromdayofyear(10000, 1)`).
- **Phase**: Evaluation, unit conversion (`as_unit("ns")`), or export (`to_numpy()`, `datetime()`, `date`).
- **Recovery & trade-off**: For wide historical or future years on columns, keep a coarser storage unit (`"us"` or `"ms"` instead of `"ns"`) and read `.year`, `.isoformat()`, or `.isocalendar()` instead of exporting to Python `datetime`/`date`. For `Pldt` columns containing valid `-(2**63)`, export via `to_arrow()` to keep independent validity, or pass `allow_nat_collision=True` to `to_numpy()` if converting that tick to `NaT` is acceptable ({ref}`Exchange exact timestamps through Arrow <exchange-roundtrip-full-date-tick>`).

</div>

<div class="rstimes-trouble-item" data-filter-row>

**DST `ambiguous` or `nonexistent` wall clock raises `ValueError` (or `TypeError` on `Pydt`)**

- **Trigger**: Localizing a spring-forward gap (`2024-03-10 02:30` in `"America/New_York"`) or fall-back overlap (`2024-11-03 01:30`) without a supported policy, attaching a non-`None` zone to an already-aware column with `tz_localize(...)`, or passing `ambiguous=`/`nonexistent=` to scalar `Pydt.tz_localize`.
- **Phase**: Localization (`tz_localize`, `tz_switch`), `tz_convert` on naive data, or `Pydt` construction.
- **Recovery & trade-off**:
  - **`Pddt`, `Pldt`, and `Expr.pldt`**: pass `ambiguous` as `"raise"`, `"NaT"`, `"infer"`, a `bool`, or an equal-length boolean sequence, and `nonexistent` as `"raise"`, `"NaT"`, `"shift_forward"`, `"shift_backward"`, or a `timedelta`. Use the string `"NaT"` on both containers (`Pddt` produces `NaT`, `Pldt` produces Polars `null`); `"earliest"`, `"latest"`, and `"null"` are rejected with `ValueError`. To change an aware column's zone keeping instants, use `tz_convert(...)`; to remove the zone keeping local wall clocks, use `tz_localize(None)`.
  - **`Pydt`**: does not accept `ambiguous`/`nonexistent` (`TypeError`). Nonexistent wall times raise `ValueError` even with `fold=1`; repeated fall-back wall times default to `fold=0` and use `fold=0`/`1` to choose the occurrence. See [Pydt timezones](guides/pydt-timezones-interop.md), [Pddt timezones](guides/pddt-timezones-interop.md), and [Pldt timezones](guides/pldt-timezones.md).

</div>

<div class="rstimes-trouble-item" data-filter-row>

**`DependencyWarning`, missing extra, or broken optional dependency import (`.pldt`, pandas, dateutil)**

- **Trigger**: Accessing `Pddt`, `Pldt`, `Series.pldt`, `Expr.pldt`, or `from_relativedelta` when the optional package is missing, below its supported floor, installed after Python started, or broken when loading its own extensions.
- **Phase**: Import or first access to the optional entry point.
- **Recovery & trade-off**: Install the matching extra (`rsTimes[pandas]`, `rsTimes[polars]`, or `rsTimes[dateutil]`) and restart Python. To register `.pldt` on native Polars `Series`/`Expr`, import `rstimes.pldt` (or `from rstimes import Pldt`). If the dependency is already installed but raises an internal import error, `rsTimes` preserves that original exception so you can fix the broken environment. Filter version warnings specifically via {ref}`DependencyWarning <dependency-warning-filter>` rather than silencing all warnings ([Installation](getting-started/install.md) and [Compatibility](compatibility/index.md)).

</div>

<div class="rstimes-trouble-item" data-filter-row>

**`ModuleNotFoundError: No module named 'rstimes._pldt_state'` after upgrading from 1.1.1 to 2.0.0**

- **Trigger**: Calling `pickle.loads(...)` in `rsTimes 2.0.0` (or `1.1.2`+) on a `Pldt` pickle written by `rsTimes 1.1.1`.
- **Phase**: Deserialization (`pickle.load` / `pickle.loads`).
- **Recovery & trade-off**: Since `1.1.2` (continuing in `2.0.0`), `Pldt` pickle restoration lives in `rstimes.pldt._restore_pldt` and `rstimes._pldt_state` was removed. Load the old pickle in `1.1.1`, export the column to Arrow/Parquet (recommended) or nullable physical integer ticks with `unit`/`tz`/`name` (use ISO strings only for ordinary parseable years), upgrade to `2.0.0`, and recreate the `Pldt` object. See the [Upgrade guide](compatibility/migration.md).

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
2. A minimal standalone reproducer showing exact inputs, locked storage `unit`, timezone, and missing values (`NaT`/`null`).
3. For Polars expressions, both `collect_schema()` and the failing `select()` or `collect()` call with the full traceback.
