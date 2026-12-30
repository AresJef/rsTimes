# Move your first date with rsTimes

Install the core `rsTimes 2.0.0` package (requires 64-bit Python 3.13 or later; on Python 3.12, pin `rsTimes==1.1.2`) and add a calendar month to a standard Python `date`. You do not need pandas or Polars for this first step—the same Rust calendar kernel powers Python `datetime`, pandas `DatetimeIndex`, and Polars `Series` and `Expr`.

```sh
python -m pip install "rsTimes==2.0.0"
```

The package name on PyPI is `rsTimes`; import it in Python as `rstimes`.

---

## Add one month to a billing date

An invoice dated January 31 renews on the last valid day of February when you add one calendar month. A fixed 30-day duration would overshoot into March.

(getting-started-calendar-change)=
```python
from datetime import date

from rstimes import Delta

invoice_date = date(2024, 1, 31)
next_invoice = invoice_date + Delta(months=1)
print(next_invoice)
```

**Output**

```text
2024-02-29
```

Because February 2024 is a leap year with 29 days, `Delta(months=1)` clamps day 31 to February 29 and returns a standard Python `date`.

---

## Choose the right API for your data

Pick the entry point that matches the object you already hold and the output you need:

| What you have | What to use | What you get |
| --- | --- | --- |
| A Python `date` or `datetime` | [`Delta`](../guides/delta.md) | Calendar and wall-clock shifts that preserve the operand's concrete date or datetime type. |
| One scalar timestamp | [`Pydt`](../guides/pydt.md) | A `datetime.datetime` subclass with microsecond precision, calendar methods, and explicit timezone helpers. |
| Date text or mixed scalar date values | [`parse_str`, `parse`, `parse_to_epoch`](../guides/parsing.md) | A `datetime.datetime` (or custom `dtclass`), or an exact integer epoch tick in `"s"`, `"ms"`, `"us"`, or `"ns"`. |
| Unix milliseconds or plain numeric text | {ref}`from_unix_ms / to_unix_ms, parse_to_integer / parse_to_float <parse-date-number-or-unix-ms>` | A UTC-aware `datetime.datetime` / integer ms, or a plain Python `int` / `float` (not a date). |
| A pandas date index (install `rsTimes[pandas]`) | [`Pddt`](../guides/pddt.md) | A `pandas.DatetimeIndex` subclass with locked `s`/`ms`/`us`/`ns` storage units and pandas `NaT` handling. |
| A Polars `Series` (install `rsTimes[polars]`) | [`Pldt` and `Series.pldt`](../guides/pldt.md) | A `polars.Series` subclass with locked `ms`/`us`/`ns` units and a separate `null` validity bitmap (preserving valid `-(2**63)` ticks). |
| A Polars `DataFrame` or `LazyFrame` query (install `rsTimes[polars]`) | [`Expr.pldt`](../guides/expressions.md) | A native Polars `Expr` evaluated lazily during `select()` or `collect()`. |

### Where to go next

- Read [Install rsTimes](install.md) to verify your Python interpreter, add optional extras (`pandas`, `polars`, `dateutil`), or configure free-threaded CPython 3.14t/3.15t.
- Read [Core concepts](concepts.md) before working with locked units, bare ticks vs floats, missing values, or DST arithmetic.
- Upgrading from `1.2.0` (or `1.1.x`)? Check the [2.0.0 upgrade guide](../compatibility/migration.md) first for bare-tick float rejections, strict numeric/buffer inputs, positional-only `self`, and exception updates.

```{toctree}
:hidden:

install
concepts
```
