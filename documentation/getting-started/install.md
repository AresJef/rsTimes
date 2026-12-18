# Install rsTimes

`rsTimes 1.2.0` ships binary wheels for 64-bit CPython 3.13 through 3.15 on macOS (ARM64 and Intel), Windows (ARM64 and x86-64), and Linux (ARM64 and x86-64, glibc 2.28+ or musl 1.2+), including free-threaded CPython 3.14t and 3.15t builds. Python 3.12 is no longer supported in `1.2.0`; on Python 3.12, pin `rsTimes==1.1.2`.

Install the core package for `Delta`, `Pydt`, `Configs`, and the parsing functions. Core dependencies are `numpy>=2.5.3` and `packaging>=22.0` (plus `tzdata` on Windows).

```sh
python -m pip install "rsTimes==1.2.0"
```

---

## Verify the installed version

Run this check with the same Python interpreter you used to install `rsTimes`:

(install-check-distribution-version)=
```python
from importlib.metadata import version

installed = version("rsTimes")
print(installed)
```

**Output**

```text
1.2.0
```

---

## Install optional container and adapter extras

pandas, Polars, and `python-dateutil` are loaded lazily only when you use their entry points. Install any extra you need **before** starting Python:

```sh
# pandas DatetimeIndex subclass (Pddt)
python -m pip install "rsTimes[pandas]==1.2.0"

# Polars Series subclass (Pldt) and Series.pldt / Expr.pldt namespaces
python -m pip install "rsTimes[polars]==1.2.0"

# dateutil parserinfo and relativedelta adapters
python -m pip install "rsTimes[dateutil]==1.2.0"

# Combine multiple extras in one command
python -m pip install "rsTimes[pandas,polars]==1.2.0"
```

If an installed pandas or Polars version is below the supported minimum, loading its adapter emits a {ref}`DependencyWarning <dependency-warning-filter>`.

---

## Free-threaded CPython (3.14t / 3.15t)

Free-threaded builds (`cp314t` and `cp315t`) use a distinct ABI from ordinary CPython wheels:

- Always install the matching `t` wheel for your interpreter ABI; renaming or installing an ordinary wheel does not enable GIL-free execution.
- All loaded native dependencies must also support free-threaded execution:
  - **Core** (`Delta`, `Pydt`, `Configs`, `parse*`): NumPy 2.5.3+ and `packaging>=22.0` (no pandas or Polars required).
  - **`Pddt`**: package install floor is `pandas>=2.3.3` (`>=3.0.6` on Python 3.15 or Windows ARM64); free-threaded qualification uses **pandas 3.0.6**.
  - **`Pldt` / `Expr.pldt`**: ordinary install floor is `polars>=2.0.0`; free-threaded qualification uses a compatible upstream **Polars 2.1.0** runtime built for that interpreter ABI (compatibility with arbitrary future versions is not guaranteed).

See [Compatibility overview](../compatibility/index.md) for the full OS/ABI matrix and [Free-threaded Python](../compatibility/free-threaded.md) to verify GIL state before and after imports and calculations.

Next: [Move your first date](index.md#add-one-month-to-a-billing-date) or read [Core concepts](concepts.md).
