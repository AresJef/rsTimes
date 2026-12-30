# Date namespaces

Namespace accessors attach `rsTimes` date operations to a container without clashing with host methods such as Polars' `Series.replace(...)` or `Expr.diff()`. Read the accessor as a property (`x.pddt`, `x.pldt`) and call a method on it—do not construct internal namespace helper classes directly.

| Accessor | Available on | Registration | Return types & error model |
| --- | --- | --- | --- |
| `Pddt.pddt` | `Pddt` | Built in | Strict calendar/clock field replacement (`x.pddt.replace(...)`), returning `Pddt` (or subclass) with eager Python exceptions. Documented below. |
| `Pldt.pldt` | `Pldt` | Built in (library-owned) | Registered date namespace on `Pldt`, keeping date methods separate from inherited Polars `Series` methods (see {ref}`using .pldt on Pldt <ref-pldt-native-registered-accessor>`). |
| `Series.pldt` | `polars.Series` | `import rstimes.pldt` or `from rstimes import Pldt` | Eager date parsing, transforms, and queries returning `Pldt`, Polars `Series`/`DataFrame`, NumPy `ndarray`, or scalar metadata, with eager Python exceptions ([`Series.pldt` reference](polars-series.rst)). |
| `Expr.pldt` | `polars.Expr` | `import rstimes.pldt` or `from rstimes import Pldt` | Native Rust plugin expressions returning `polars.Expr` for DataFrames and LazyFrames; creation checks raise Python exceptions, while planning and execution raise `polars.exceptions.ComputeError` ([`Expr.pldt` reference](polars-expressions.rst)). |

## Choosing between `Series.pldt` and `Expr.pldt`

Both namespaces are registered on Polars when you run `import rstimes.pldt` (or `from rstimes import Pldt`):

- **`Series.pldt` (eager)**: runs immediately on an in-memory `polars.Series`. Date-producing operations return a `Pldt` column (preserving unit, timezone, and name unless changed), field/table queries return Polars `Series` or `DataFrame` objects, Python-object exports such as `datetime()` and `timetz` return a NumPy `ndarray` (whereas collision-checked `to_numpy()` lives on `Pldt`, e.g. `Pldt(series).to_numpy()`), and metadata helpers return Python scalars. Failures raise standard Python exceptions (`TypeError`, `ParseError`, `ValueError`, `OverflowError`) immediately, and `Series.pldt.strftime("\ud800")` raises `UnicodeEncodeError` when formatting at least one non-null element (empty or all-null inputs do not evaluate the format literal).
- **`Expr.pldt` (lazy plugin)**: builds a `polars.Expr` that freezes any supplied `Configs` at expression creation so Polars worker threads execute in Rust with zero Python interaction. Failures follow three distinct stages:
  1. **Expression creation**: validates static options, compiles `strptime` format strings (rejecting invalid directives such as `%G` without `%V` before seeing any rows), and checks `strftime` format encoding—so `pl.col("event").pldt.strftime("\ud800")` raises `ValueError` immediately at creation regardless of row contents.
  2. **Query planning (`LazyFrame.collect_schema()`)**: validates input column dtypes and temporal metadata, raising `polars.exceptions.ComputeError` prefixed `Expr.pldt.<method>:` (without parentheses, with no row index).
  3. **Execution (`DataFrame.select()` / `LazyFrame.collect()`)**: raises `polars.exceptions.ComputeError` prefixed `Expr.pldt.<method>:` with batch-local item positions (not guaranteed source row numbers). This covers invalid date text, non-`NaN` floats in `parse()`, precision loss under `round_ok=False`, and the 10 shortcut calendar move methods (`to_monday`, `to_tuesday`, `to_wednesday`, `to_thursday`, `to_friday`, `to_saturday`, `to_sunday`, `to_yesterday`, `to_tomorrow`, and `normalize`) when a date falls outside its named timezone's supported range, the target regional local day is missing, or the result overflows the column's 64-bit unit capacity.

## Replace a date field on `Pddt`

(ref-pddt-date-field-replace)=
```python
from rstimes import Pddt

source = Pddt(["2024-02-29T12:34:56.123456789", None], tz="UTC", name="event")
changed = source.pddt.replace(day=1)
print(changed.isoformat().dropna().tolist())
```

**Output**

```text
['2024-02-01T12:34:56.123456789+00:00']
```

<span id="rstimes.Pddt.pddt"></span>
`x.pddt` is the date-field namespace belonging to a `Pddt` instance. Use `x.pddt.replace(...)` for strict calendar-field replacement across all supported pandas versions (`pandas.DatetimeIndex` has no `.replace` method on pandas 2.3 and 3.0; on pandas 3.1, inherited `Index.replace(to_replace, value, regex=False)` replaces whole values and returns a plain `pandas.DatetimeIndex`).

<span id="rstimes.Pddt.pddt.replace"></span>
`x.pddt.replace(year=None, month=None, day=None, hour=None, minute=None, second=None, microsecond=None, nanosecond=None, tzinfo=..., *, ambiguous='raise', nonexistent='raise')` returns a `Pddt` (or the receiver's subclass). Omitting `tzinfo` (`...`) keeps the existing timezone; passing `tzinfo=None` drops the timezone while keeping local wall clocks.

| Parameter | Meaning and bounds |
| --- | --- |
| Calendar and clock fields | Integer scalar (`int` / `__index__`) or equal-length positional column. Explicit `None` leaves the field unchanged; `pd.NA` and `NaN` are not accepted as omit markers. |
| `year` | Zero, negative, and extended years are supported within the column's fixed `unit` capacity. |
| `month`, `day` | `1..12` and `1..31`; the resulting calendar date must exist (for example, February 31 raises `ValueError`). |
| `hour`, `minute`, `second` | `0..23`, `0..59`, `0..59`. Explicit `0` sets a real zero. |
| `microsecond`, `nanosecond` | `0..999999` and `0..999`. Replacing `microsecond` clears any previous nanosecond tail before applying an explicit `nanosecond`. |
| `tzinfo` | Timezone name/`tzinfo` or `None`, interpreting the resulting wall clocks locally. |
| `ambiguous`, `nonexistent` | Column localization policies (`"raise"`, `"NaT"`, `"infer"`, `bool`/sequence; `"shift_forward"`, `"shift_backward"`, `timedelta`). |

The original `unit`, name, row order, and `NaT` positions are preserved. `TypeError` rejects invalid parameter types (including `bool`, floats, `Decimal`, `Fraction`, and binary buffers for numeric fields), `ValueError` rejects impossible calendar dates, mismatched lengths, unresolved DST clocks, or sub-unit precision loss, and `OverflowError` rejects results outside 64-bit capacity. Failed calls leave the source column untouched.

See [Pddt operations](../guides/pddt-operations.md), [Pddt timezones](../guides/pddt-timezones-interop.md), [Series.pldt reference](polars-series.rst), and [Expr.pldt reference](polars-expressions.rst) for complete workflows.
