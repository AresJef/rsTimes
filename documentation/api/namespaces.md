# Date namespaces

Namespace accessors attach rsTimes date operations to a container without clashing with host methods such as Polars' `Series.replace(...)` or `Expr.diff()`. Read the accessor as a property (`x.pddt`, `x.pldt`) and call a method on it—do not construct namespace helper classes directly.

| Accessor | Available on | Registration | Purpose & full reference |
| --- | --- | --- | --- |
| `Pddt.pddt` | `Pddt` | Built in | Strict calendar/clock field replacement (`x.pddt.replace(...)`). Documented below. |
| `Pldt.pldt` | `Pldt` | Built in (library-owned) | Registered date namespace on `Pldt`, keeping date methods separate from inherited Polars `Series` methods (see {ref}`using .pldt on Pldt <ref-pldt-native-registered-accessor>`). |
| `Series.pldt` | `polars.Series` | `import rstimes.pldt` or `from rstimes import Pldt` | Eager date parsing, transforms, and queries on native Polars `Series` ([`Series.pldt` reference](polars-series.rst)). |
| `Expr.pldt` | `polars.Expr` | `import rstimes.pldt` or `from rstimes import Pldt` | Native Rust plugin expressions for Polars DataFrames and LazyFrames ([`Expr.pldt` reference](polars-expressions.rst)). |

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
| Calendar and clock fields | Integer scalar (`int`) or equal-length positional column. Explicit `None` leaves the field unchanged; `pd.NA` / `NaN` are not accepted as omit markers. |
| `year` | Zero, negative, and extended years are supported within the column's fixed `unit` capacity. |
| `month`, `day` | `1..12` and `1..31`; the resulting calendar date must exist (for example, February 31 raises `ValueError`). |
| `hour`, `minute`, `second` | `0..23`, `0..59`, `0..59`. Explicit `0` sets a real zero. |
| `microsecond`, `nanosecond` | `0..999999` and `0..999`. Replacing `microsecond` clears any previous nanosecond tail before applying an explicit `nanosecond`. |
| `tzinfo` | Timezone name/`tzinfo` or `None`, interpreting the resulting wall clocks locally. |
| `ambiguous`, `nonexistent` | Column localization policies (`"raise"`, `"NaT"`, `"infer"`, bool/sequence; `"shift_forward"`, `"shift_backward"`, `timedelta`). |

The original `unit`, name, row order, and `NaT` positions are preserved. `TypeError` rejects invalid parameter types (including `bool` for numeric fields), `ValueError` rejects impossible calendar dates, mismatched lengths, unresolved DST clocks, or sub-unit precision loss, and `OverflowError` rejects results outside 64-bit capacity. Failed calls leave the source column untouched.

See [Pddt operations](../guides/pddt-operations.md), [Pddt timezones](../guides/pddt-timezones-interop.md), [Series.pldt reference](polars-series.rst), and [Expr.pldt reference](polars-expressions.rst) for complete workflows.
