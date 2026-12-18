# rsTimes

rsTimes helps you work with calendar dates in Python, pandas, and Polars. Add a calendar month, parse a date string, or apply the same date operation across a column using a shared Rust calendar kernel.

## Install

If you use Python 3.12, pin `rsTimes==1.1.2` or upgrade to Python 3.13 or later before installing a newer release.

```sh
python -m pip install rsTimes
```

The package is named `rsTimes` on PyPI and imported as `rstimes`. Install optional container extras as needed:

```sh
python -m pip install "rsTimes[pandas]"
python -m pip install "rsTimes[polars]"
```

## Try a calendar month

An invoice dated January 31 renews on the last valid day of February when you add one calendar month. A fixed 30-day duration would move it into March.

```python
from datetime import date
from rstimes import Delta

invoice = date(2024, 1, 31)
renewal = invoice + Delta(months=1)
print(renewal)
# 2024-02-29
```

## Choose the API that fits your data

- **Single dates & parsing**: Use `Delta` for calendar arithmetic on Python dates, `Pydt` for a single datetime, and `parse` / `parse_str` (with optional `Configs`) to read dates from text.
- **pandas indexes**: Use `Pddt` (a `pandas.DatetimeIndex` subclass with explicit `s`/`ms`/`us`/`ns` units). Install with `python -m pip install "rsTimes[pandas]"`.
- **Polars Series & expressions**: Use `Pldt` (a `polars.Series` subclass with `ms`/`us`/`ns` units) or import `rstimes.pldt` to enable `Series.pldt` and `Expr.pldt` in DataFrames and LazyFrames. Install with `python -m pip install "rsTimes[polars]"`.

**Upgrading to 1.2.0?** rsTimes 1.2.0 requires Python 3.13 or later (pin `rsTimes==1.1.2` on Python 3.12), standardizes four-digit year zero-padding in `strftime`/`isoformat`/`ctime` across containers, and aligns `Pddt.strftime` dtypes, `Pydt.toseconds()` rounding, and `Pydt` ISO/timestamp factories on the shared native kernel. Upgrading from 1.1.1 or 1.1.0? See the migration guide below for `Pldt` pickle export and `isocalendar()` `Int64` schema updates.

Wheels are available for 64-bit CPython 3.13–3.15 on macOS, Windows, and Linux, including free-threaded 3.14t and 3.15t builds (which require compatible upstream dependencies). rsTimes is MIT-licensed.

[Developer documentation](https://aresjef.github.io/rsTimes/1.2.0/index.html) · [Getting started](https://aresjef.github.io/rsTimes/1.2.0/getting-started/index.html) · [Migration guide](https://aresjef.github.io/rsTimes/1.2.0/compatibility/migration.html) · [Release notes (1.2.0)](https://github.com/AresJef/rsTimes/blob/v1.2.0/docs/releases/v1.2.0.md) · [Free-threaded setup](https://aresjef.github.io/rsTimes/1.2.0/compatibility/free-threaded.html) · [Type checking](https://aresjef.github.io/rsTimes/1.2.0/compatibility/type-checking.html) · [Report an issue](https://github.com/AresJef/rsTimes/issues)
