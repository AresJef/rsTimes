# Compatibility, platforms, and optional dependencies

rsTimes `2.0.0` targets **40 prebuilt wheels plus 1 source distribution** for 64-bit CPython `3.13`–`3.15` (including free-threaded `3.14t` and `3.15t` builds). Python 3.12 is not supported in `2.0.0`; on Python 3.12, pin `rsTimes==1.1.2`.

## Target platforms and Python ABIs

| Operating system | 64-bit architectures | Wheel and OS targets |
| --- | --- | --- |
| macOS | ARM64, Intel x86-64 | macOS 11+ (`cp314t`/`cp315t` Intel and NumPy 2.5.3 ARM64 CPython 3.14/3.15 profiles require macOS 14+). |
| Windows | ARM64, x86-64 | Native Windows wheels; requires `tzdata>=2026.5`. |
| Linux | ARM64, x86-64 | `glibc 2.28+` (`manylinux`) or `musl 1.2+` (`musllinux`), separate wheel tags. |

Choose the wheel matching your exact CPython ABI (`cp314t` and `cp315t` are distinct from ordinary `cp314`/`cp315`). Upstream dependencies can raise the effective OS requirement above a wheel's deployment tag. Each release seal records the exact build and runtime matrix verified for that release.

## Core and optional dependencies

| Surface | Extra / package | Declared runtime floor & free-threaded note |
| --- | --- | --- |
| Core (`Delta`, `Configs`, `parse*`, `Pydt`) | `rsTimes` | `numpy>=2.5.3`, `packaging>=22.0`, and `tzdata>=2026.5` on Windows. |
| pandas index (`Pddt`, `Pddt.pddt`) | `rsTimes[pandas]` | `pandas>=2.3.3` on Python 3.13–3.14 outside Windows ARM64; `pandas>=3.0.6` on Python 3.15+ or Windows ARM64. Free-threaded execution requires a compatible free-threaded pandas build (qualified with `pandas 3.0.6`). |
| Polars columns & expressions (`Pldt`, `Series.pldt`, `Expr.pldt`) | `rsTimes[polars]` | `polars>=2.0.0` (ordinary declared floor). Free-threaded execution requires a compatible upstream Polars runtime built for that `t` interpreter ABI; each `2.0.0` release seal records its own verified runtime provenance. |
| `dateutil` adapters (`parserinfo`, `relativedelta`) | `rsTimes[dateutil]` | `python-dateutil>=2.9`. |
| Arrow / Parquet interchange | `pyarrow` | Optional; required for Arrow-backed `to_pandas(use_pyarrow_extension_array=True)` and Parquet export. |

Importing `rstimes` defers pandas and Polars imports until `Pddt` or `Pldt` entry points are used. If an installed pandas or Polars version is below its supported minimum, rsTimes emits {ref}`DependencyWarning <dependency-warning-filter>`. Restart the interpreter after installing a new extra so Python discovers it.

### Missing optional dependency error

In a core-only installation without pandas, importing `Pddt` raises `ImportError` with the exact install command:

(optional-missing-pandas)=
```python
from rstimes import Pddt
```

**Output**

```text
ImportError: Pddt requires pandas; install rstimes[pandas].
```

To use Polars without pandas, install `rsTimes[polars]` and see [Polars expressions](../guides/expressions.md).

## Input compatibility by parameter role

Where docstrings and user guides write conceptual scalar types (`int`, `int | float`, `bool`, `str`), `rsTimes 2.0.0` validates inputs by **parameter role** rather than accepting arbitrary numeric or string-like objects:

- **Discrete integer roles** (calendar fields, counts, precision, microseconds, `from_unix_ms`): accept Python `int`, `__index__` objects (read once), and scalar 0D integer arrays; reject `bool`, floats (including `1.0`), `Decimal`, `Fraction`, strings, and binary buffers with `TypeError`.
- **Mixed numeric roles** (`Delta` fixed-ratio units `weeks` through `nanoseconds`, `fromseconds`, `fromtimestamp`, `utcfromtimestamp`, `parse` / `parse_to_epoch` numeric seconds): accept integers (`__index__`) and standard binary floating-point scalars; reject `bool`, `Decimal`, `Fraction`, complex numbers, strings, binary buffers (`bytes`, `bytearray`, `memoryview`), and `__float__`-only objects with `TypeError`.
- **Bare-tick collections vs `date_range` endpoints**: `Pddt([...])` and `Pldt([...])` accept integers and preserve `float("nan")` as missing (`NaT`/`null`) while rejecting non-`NaN` floats (`1.0`, `inf`) with `TypeError`; `date_range` endpoints treat `None` as omitted, reject non-`NaN` floats with `TypeError`, and reject missing values (`float("nan")`, `NaT`, `pd.NA`) with `ValueError`.
- **Boolean switches and text options**: boolean switches accept Python `bool` and NumPy boolean scalars only (rejecting `1` with `TypeError`); string options accept real `str` and `str` subclasses (reading stored string content directly).
- **Host protocol exceptions**: external protocol hooks follow their host's exact signature rather than widening scalar acceptance (for example, NumPy's `Pldt.__array__(copy=...)` accepts only Python `bool | None`).

Exact parameter signatures live in the shipped `.pyi` stubs and inline `rstimes.errors` annotations (see [Type checking with Pyright](type-checking.md)).

## More compatibility guides

- [Free-threaded Python (`3.14t` / `3.15t`)](free-threaded.md)
- [Type checking with Pyright](type-checking.md)
- [Upgrade to rsTimes `2.0.0`](migration.md)
- [Known issues and external protocol limits](known-issues.md)

```{toctree}
:hidden:

free-threaded
type-checking
known-issues
```
