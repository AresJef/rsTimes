# Move your first date with rsTimes

Install `rsTimes 1.2.0` (requires Python 3.13 or later; on Python 3.12, pin `rsTimes==1.1.2`) and apply a calendar shift to a standard Python `date` in under five minutes. The same Rust calendar rules work across Python `datetime`, pandas `DatetimeIndex`, and Polars `Series` and `Expr`.

```sh
python -m pip install "rsTimes==1.2.0"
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

Pick the class that matches the object you already hold and the output type you need:

| What you have | What to use | What you get |
| --- | --- | --- |
| A Python `date` or `datetime` | [`Delta`](../guides/delta.md) | Calendar and nanosecond clock shifts that preserve the operand's concrete date or datetime type. |
| One scalar timestamp | [`Pydt`](../guides/pydt.md) | A `datetime.datetime` subclass with microsecond precision, calendar methods, and explicit timezone helpers. |
| A pandas date index | [`Pddt`](../guides/pddt.md) | A `pandas.DatetimeIndex` subclass with fixed `s`/`ms`/`us`/`ns` storage units and pandas `NaT` handling. |
| A Polars `Series` | [`Pldt` and `Series.pldt`](../guides/pldt.md) | A `polars.Series` subclass with fixed `ms`/`us`/`ns` units and Polars `null` validity (preserving valid `-(2**63)` ticks). |
| A Polars `DataFrame` or `LazyFrame` query | [`Expr.pldt`](../guides/expressions.md) | A native Polars `Expr` evaluated lazily during `select()` or `collect()`. |
| Date text or epoch numbers | [`parse`, `parse_str`, `parse_to_epoch`](../guides/parsing.md) | A scalar `datetime` (or custom `dtclass`) or an exact integer epoch tick in your chosen unit. |

### Where to go next

- Read [Install rsTimes](install.md) for optional extras (`pandas`, `polars`, `dateutil`) and free-threaded CPython 3.14t/3.15t setup.
- Read [Core concepts](concepts.md) before working with nanosecond units, missing values, or regional timezones.
- Upgrading from 1.1.0, 1.1.1, or 1.1.2? Check the [1.2.0 migration guide](../compatibility/migration.md) first—including Python 3.13+ requirements, formatting/rounding/ISO updates, and the 1.1.1 `Pldt` pickle migration.

```{toctree}
:hidden:

install
concepts
```
