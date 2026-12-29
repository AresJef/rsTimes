---
html_theme.sidebar_secondary.remove: true
---

# rsTimes 2.0.0

Work with calendar dates, exact timestamps, and timezones across Python `datetime`, pandas `DatetimeIndex`, and Polars `Series` / `Expr` using one shared Rust calendar kernel and locked storage units.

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

**Support summary**: Target release artifacts cover 64-bit CPython 3.13–3.15 on macOS, Windows, and Linux, including free-threaded 3.14t/3.15t builds when paired with compatible upstream dependencies (Python 3.12 users: pin `rsTimes==1.1.2`). Core requires `numpy>=2.5.3`, `packaging>=22.0`, and `tzdata>=2026.5` on Windows. Optional extras require `pandas>=2.3.3` on Python 3.13–3.14 outside Windows ARM64 (`pandas>=3.0.6` on Python 3.15+ or Windows ARM64), `polars>=2.0.0`, and `python-dateutil>=2.9`. See the [compatibility matrix](compatibility/index.md).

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

Shift calendar months and local wall clocks with `Delta`, or work with a single `datetime` subclass using [Pydt](guides/pydt.md).
:::

:::{grid-item-card} pandas DatetimeIndex
:link: guides/pddt
:link-type: doc

Build and transform `Pddt` indexes with locked `s`/`ms`/`us`/`ns` storage units and pandas `NaT` handling.
:::

:::{grid-item-card} Polars Series & Expr
:link: guides/pldt
:link-type: doc

Process `Pldt` columns and `Series.pldt` directly, or run lazy queries with [Expr.pldt](guides/expressions.md).
:::

:::{grid-item-card} Date text, epochs & numbers
:link: guides/parsing
:link-type: doc

Choose between date strings (`parse_str`/`parse`), exact epoch ticks (`parse_to_epoch`), Unix milliseconds (`from_unix_ms`), and plain numeric text (`parse_to_integer`/`parse_to_float`).
:::

:::{grid-item-card} Recipes across containers
:link: recipes
:link-type: doc

Follow complete workflows: parse text feeds in Polars, align calendar moves across containers, and round-trip exact ticks through Arrow.
:::

:::{grid-item-card} Upgrading to 2.0.0
:link: compatibility/migration
:link-type: doc

Check bare-tick float rejections, strict numeric and buffer rules, positional-only `self` on native `Pydt` methods, compile-time format checks, and unified exception boundaries.
:::

::::

```{toctree}
:maxdepth: 1
:hidden:

Getting started <getting-started/index>
Guides <guides/index>
API reference <api/index>
Upgrade <compatibility/migration>
Troubleshooting <troubleshooting>
Compatibility <compatibility/index>
Development <development/index>
```
