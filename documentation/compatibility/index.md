# Compatibility, platforms, and optional dependencies

rsTimes `1.2.0` ships 40 prebuilt wheels plus a source distribution for 64-bit CPython `3.13`–`3.15` (including free-threaded `3.14t` and `3.15t`). Python 3.12 is no longer supported; on Python 3.12, pin `rsTimes==1.1.2`.

## Supported platforms and Python ABIs

| Operating system | 64-bit architectures | Wheel and OS targets |
| --- | --- | --- |
| macOS | ARM64, Intel x86-64 | macOS 11+ (`cp314t`/`cp315t` Intel and NumPy 2.5.3 ARM64 CPython 3.14/3.15 profiles require macOS 14+). |
| Windows | ARM64, x86-64 | Native Windows wheels; requires `tzdata>=2026.5`. |
| Linux | ARM64, x86-64 | `glibc 2.28+` (`manylinux`) or `musl 1.2+` (`musllinux`), separate wheel tags. |

Choose the wheel matching your exact CPython ABI (`cp314t` and `cp315t` are distinct from ordinary `cp314`/`cp315`). Dependencies can raise the effective OS requirement above a wheel's deployment tag.

## Core and optional dependencies

| Surface | Extra / package | Supported runtime floor |
| --- | --- | --- |
| Core (`Delta`, `Configs`, `parse*`, `Pydt`) | `rsTimes` | `numpy>=2.5.3`, `packaging>=22.0` (plus `tzdata>=2026.5` on Windows). |
| pandas index (`Pddt`, `Pddt.pddt`) | `rsTimes[pandas]` | `pandas>=2.3.3` (`pandas>=3.0.6` on Python 3.15 and Windows ARM64; free-threaded qualification uses `pandas 3.0.6`). |
| Polars columns & expressions (`Pldt`, `Series.pldt`, `Expr.pldt`) | `rsTimes[polars]` | `polars>=2.0.0` (free-threaded qualification uses upstream `Polars 2.1.0`). |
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

## Scalar compatibility and conceptual types

Where docstrings and user guides write conceptual scalar types (`int`, `int | float`, `bool`, `str`), rsTimes-owned scalar parameters in the runtime and shipped `.pyi` stubs generally also accept compatible NumPy scalars (`numpy.integer`, `numpy.floating`, `numpy.bool_`), Python index-protocol integers (`SupportsIndex`), and real `str` subclasses (reading native stored string content directly). Numeric parameters always reject `bool` and `numpy.bool_`. Exact acceptance is governed per parameter by the shipped `.pyi` stubs and inline annotations (for example, the NumPy protocol method `Pldt.__array__(copy=...)` accepts only `bool | None`, not `numpy.bool_`).

## More compatibility guides

- [Free-threaded Python (`3.14t` / `3.15t`)](free-threaded.md)
- [Type checking with Pyright](type-checking.md)
- [Upgrade to rsTimes `1.2.0`](migration.md)
- [Known issues and external protocol limits](known-issues.md)

```{toctree}
:hidden:

free-threaded
type-checking
migration
known-issues
```
