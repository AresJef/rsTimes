---
html_theme.sidebar_secondary.remove: true
---

# rsTimes 1.2.0

Work with calendar dates, nanosecond timestamps, and timezones across Python `datetime`, pandas `DatetimeIndex`, and Polars `Series` / `Expr` using one shared Rust calendar kernel, fixed storage units, and full CPython 3.13–3.15 (including free-threaded 3.14t/3.15t) support.

::::{div} rstimes-hero-actions
:::{button-ref} getting-started/index
:ref-type: doc
:color: primary

Get started
:::
:::{button-ref} api/index
:ref-type: doc
:color: secondary
:outline:

API reference
:::
::::

```sh
python -m pip install rsTimes
python -m pip install "rsTimes[pandas]"
python -m pip install "rsTimes[polars]"
```

**Support summary**: 64-bit CPython 3.13–3.15 and free-threaded 3.14t/3.15t (Python 3.12 users: pin `rsTimes==1.1.2`) · core requires NumPy 2.5.3+ and `packaging>=22.0` (`tzdata` on Windows) · optional pandas (`>=2.3.3`; `>=3.0.6` on Python 3.15 or Windows ARM64; `3.0.6` qualified for free-threaded), Polars (`>=2.0.0`; `2.1.0` qualified for free-threaded with a compatible upstream runtime), and `python-dateutil>=2.9`. See the [compatibility matrix](compatibility/index.md).

## Same calendar rule across every container

Adding one calendar month to January 31, 2024 lands on February 29, 2024 (the last valid day of that leap-year February) across every `rsTimes` container:

::::{tab-set}
:::{tab-item} Delta

(home-delta-month)=
```python
from datetime import date
from rstimes import Delta

billing = date(2024, 1, 31)
renewal = billing + Delta(months=1)
print(renewal.isoformat())
```

**Output**

```text
2024-02-29
```

:::
:::{tab-item} Pydt

(home-pydt-month)=
```python
from rstimes import Delta, Pydt

billing = Pydt(2024, 1, 31, 9, 30)
renewal = billing + Delta(months=1)
print(renewal.isoformat())
```

**Output**

```text
2024-02-29T09:30:00
```

:::
:::{tab-item} Pddt

(home-pddt-month)=
```python
from rstimes import Delta, Pddt

billing = Pddt(["2024-01-31 09:30:00"], unit="ns")
renewal = billing + Delta(months=1)
print(renewal.isoformat().tolist())
```

**Output**

```text
['2024-02-29T09:30:00']
```

:::
:::{tab-item} Pldt & Expr.pldt

(home-pldt-expr-month)=
```python
import polars as pl
from rstimes import Delta, Pldt

billing = Pldt(["2024-01-31 09:30:00"], unit="ns")
shifted = billing + Delta(months=1)
frame = pl.DataFrame({"billing": billing})
expr = pl.col("billing").pldt.add_delta(Delta(months=1))
result = frame.select(expr)
print(shifted.isoformat().to_list())
print(result["billing"].pldt.isoformat().to_list())
```

**Output**

```text
['2024-02-29T09:30:00']
['2024-02-29T09:30:00']
```

:::
::::

## Start from the data you have

::::{grid} 1 2 2 3
:gutter: 3

:::{grid-item-card} Python date & datetime
:link: guides/delta
:link-type: doc

Shift calendar months and clocks with `Delta`, or work with a single `datetime` subclass using [Pydt](guides/pydt.md).
:::

:::{grid-item-card} pandas DatetimeIndex
:link: guides/pddt
:link-type: doc

Build and transform `Pddt` indexes with explicit `s`/`ms`/`us`/`ns` storage units and pandas `NaT` handling.
:::

:::{grid-item-card} Polars Series & Expr
:link: guides/pldt
:link-type: doc

Process `Pldt` columns and `Series.pldt` directly, or run lazy queries with [Expr.pldt](guides/expressions.md).
:::

:::{grid-item-card} Date strings & epoch values
:link: guides/parsing
:link-type: doc

Parse ISO strings, custom vocabularies, formatted text, and Unix timestamps into datetimes or exact epoch ticks.
:::

:::{grid-item-card} Recipes across containers
:link: recipes
:link-type: doc

Follow complete workflows: parse text feeds in Polars, align calendar moves across containers, and round-trip through Arrow.
:::

:::{grid-item-card} Upgrading to 1.2.0
:link: compatibility/migration
:link-type: doc

Check Python 3.13+ requirements, unified formatting/rounding/ISO updates, plus 1.1.1 `Pldt` pickle and 1.1.0 `isocalendar()` `Int64` migrations.
:::

::::

```{toctree}
:maxdepth: 1
:hidden:

Getting started <getting-started/index>
Guides <guides/index>
Recipes <recipes>
API reference <api/index>
Compatibility <compatibility/index>
Troubleshooting <troubleshooting>
Development <development/index>
```
