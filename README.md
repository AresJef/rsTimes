# rsTimes

rsTimes helps you work with calendar dates in Python, pandas, and Polars. Add a calendar month, parse a date string, or apply the same date operation across a column using a shared Rust calendar kernel.

## Install

rsTimes 2.0.0 requires **Python 3.13 or later** (64-bit). On Python 3.12, pin `rsTimes==1.1.2` or upgrade Python before installing 2.0.0.

```sh
python -m pip install rsTimes
```

The package is named `rsTimes` on PyPI and imported as `rstimes`. Core installation requires `numpy>=2.5.3`, `packaging>=22.0`, and (on Windows) `tzdata>=2026.5`. Install optional extras only for the containers or adapters you use:

```sh
python -m pip install "rsTimes[pandas]"
python -m pip install "rsTimes[polars]"
python -m pip install "rsTimes[dateutil]"
```

Optional dependency floors: `pandas>=2.3.3` on Python 3.13–3.14 outside Windows ARM64 (`pandas>=3.0.6` on Python 3.15+ or Windows ARM64), `polars>=2.0.0`, and `python-dateutil>=2.9`.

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

- **Single dates & calendar shifts**: Use `Delta` for calendar and wall-clock adjustments on Python dates, and `Pydt` (a `datetime.datetime` subclass) for single datetimes.
- **Parsing dates, epochs, or plain numbers**: Use `parse_str` / `parse` / `parse_to_epoch` (with optional `Configs`) for date text and scalar values, `to_unix_ms` / `from_unix_ms` for integer Unix milliseconds, and `parse_to_integer` / `parse_to_float` for plain numeric text (not dates).
- **pandas indexes**: Use `Pddt` (a `pandas.DatetimeIndex` subclass with locked `s`/`ms`/`us`/`ns` units and pandas `NaT`). Install with `python -m pip install "rsTimes[pandas]"`.
- **Polars Series & expressions**: Use `Pldt` (a `polars.Series` subclass with locked `ms`/`us`/`ns` units and a separate validity bitmap) or `import rstimes.pldt` to enable `Series.pldt` and `Expr.pldt` in DataFrames and LazyFrames. Install with `python -m pip install "rsTimes[polars]"`.

## Upgrading from 1.2.0 to 2.0.0

```sh
python -m pip install --upgrade "rsTimes[pandas,polars]==2.0.0"
```

Keep only the extras you need (for example `rsTimes==2.0.0` for core-only use). Before deploying 2.0.0, check your code for these breaking changes:

- **Bare-tick inputs reject non-`NaN` floats**: `Pddt([1.0], unit="ms")` and `Pldt([1.0], unit="ms")` now raise `TypeError` (while `float("nan")` remains missing `NaT`/`null`). Pass integers for ticks, or use `fromseconds()` for floating-point seconds.
- **Strict numeric and buffer inputs**: Numeric and date inputs reject `bool`, `Decimal`, `Fraction`, binary buffers (`bytes`, `bytearray`, `memoryview`), and `__float__`-only objects with `TypeError`. Convert `Decimal`/`Fraction` explicitly and decode binary buffers before calling rsTimes.
- **Positional-only `self` on 81 native `Pydt` instance methods**: Call `dt.is_year(year=2024)` or `Pydt.is_year(dt, year=2024)` rather than passing `self=` as a keyword argument.
- **Unified exceptions and compile-time format checks**: Catch `ParseError` (subclass of `ValueError`) before `ValueError` for text parse failures across `strptime`/`fromisoformat` and Polars Series offsets; handle `OverflowError` for narrow-year parsing/exports and capacity limits; invalid `strptime` formats (such as `%G` without `%V` or combined with `%j`) now fail with `ValueError` when compiled (including on empty columns and `Expr.pldt.strptime` creation); and Polars `Expr.pldt` planning/execution errors raise `polars.exceptions.ComputeError`.

See the [2.0.0 release notes](https://github.com/AresJef/rsTimes/blob/v2.0.0/docs/releases/v2.0.0.md) for full migration examples and details (including links for upgrading from 1.1.x).

Target release artifacts cover 64-bit CPython 3.13–3.15 on macOS, Windows, and Linux, including free-threaded 3.14t and 3.15t builds (which require compatible upstream dependencies). rsTimes is MIT-licensed.

[Developer documentation](https://aresjef.github.io/rsTimes/2.0.0/index.html) · [Getting started](https://aresjef.github.io/rsTimes/2.0.0/getting-started/index.html) · [Migration guide](https://aresjef.github.io/rsTimes/2.0.0/compatibility/migration.html) · [Release notes (2.0.0)](https://github.com/AresJef/rsTimes/blob/v2.0.0/docs/releases/v2.0.0.md) · [Free-threaded setup](https://aresjef.github.io/rsTimes/2.0.0/compatibility/free-threaded.html) · [Type checking](https://aresjef.github.io/rsTimes/2.0.0/compatibility/type-checking.html) · [Report an issue](https://github.com/AresJef/rsTimes/issues)
