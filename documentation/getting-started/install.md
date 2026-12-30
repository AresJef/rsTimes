# Install rsTimes

`rsTimes 2.0.0` targets 40 prebuilt wheels plus 1 source distribution for 64-bit CPython 3.13 through 3.15 on macOS (ARM64 and Intel), Windows (ARM64 and x86-64), and Linux (ARM64 and x86-64, glibc 2.28+ or musl 1.2+), including free-threaded CPython 3.14t and 3.15t builds. Python 3.12 is not supported in `2.0.0`; on Python 3.12, pin `rsTimes==1.1.2`.

Install the core package for `Delta`, `Pydt`, `Configs`, and the parsing functions. Core dependencies are `numpy>=2.5.3`, `packaging>=22.0`, and `tzdata>=2026.5` on Windows.

```sh
python -m pip install "rsTimes==2.0.0"
```

---

## Verify the installed interpreter and version

Always run `python` from the same environment you passed to `python -m pip`. If this check still prints an older version (such as `1.2.0`) or raises `PackageNotFoundError`, check `python -c "import sys; print(sys.executable)"` to confirm you are not running a different interpreter:

(install-check-distribution-version)=
```python
from importlib.metadata import version

installed = version("rsTimes")
print(installed)
```

**Output**

```text
2.0.0
```

---

## Install optional container and adapter extras

pandas, Polars, and `python-dateutil` are loaded lazily only when you use their entry points (`Pddt`, `Pldt`, `Series.pldt`, `Expr.pldt`, `Delta.from_relativedelta`, or `Configs.from_parserinfo`). Install any extra you need **before** starting Python (or restart Python after installing):

```sh
# pandas DatetimeIndex subclass (Pddt)
python -m pip install "rsTimes[pandas]==2.0.0"

# Polars Series subclass (Pldt) and Series.pldt / Expr.pldt namespaces
python -m pip install "rsTimes[polars]==2.0.0"

# dateutil parserinfo and relativedelta adapters
python -m pip install "rsTimes[dateutil]==2.0.0"

# Combine multiple extras in one command
python -m pip install "rsTimes[pandas,polars]==2.0.0"
```

### Diagnose optional dependency failures

When an optional integration fails or warns at first use, check which of these three cases occurred:

1. **Package not installed (`ImportError`)**: Accessing `Pddt`, `Pldt`, or a `dateutil` adapter without the package installed raises `ImportError` telling you which extra to install (for example, `Pddt requires pandas; install rstimes[pandas].`). Install the extra and restart Python (or retry after making the package importable).
2. **Installed below the supported floor ({ref}`DependencyWarning <dependency-warning-filter>`)**: If pandas or Polars is installed below its declared floor (`pandas>=2.3.3` on Python 3.13–3.14 outside Windows ARM64, `pandas>=3.0.6` on Python 3.15+ or Windows ARM64, or `polars>=2.0.0`), loading its adapter emits `DependencyWarning` and continues. Upgrade the dependency to match the supported floor, or filter `DependencyWarning` explicitly when testing.
3. **Nested dependency load failure (original exception preserved)**: If pandas, Polars, or `dateutil` is present on disk but fails while importing one of its own dependencies or compiled extensions, `rsTimes` lets that original `ImportError` (or other import exception) propagate unchanged instead of masking it as a missing extra. Fix the broken dependency environment and retry.

---

## Free-threaded CPython (3.14t / 3.15t)

Free-threaded builds (`cp314t` and `cp315t`) use a distinct ABI from ordinary GIL-enabled CPython wheels:

- Always install the matching `t` wheel for your interpreter ABI; installing or renaming a standard `cp314`/`cp315` wheel does not enable GIL-free execution.
- Every native dependency you load must also support free-threaded execution without re-enabling the GIL:
  - **Core** (`Delta`, `Pydt`, `Configs`, `parse*`): `numpy>=2.5.3` and `packaging>=22.0` (plus `tzdata>=2026.5` on Windows; no pandas or Polars needed).
  - **`Pddt`**: declared extra floor is `pandas>=2.3.3` on Python 3.13–3.14 outside Windows ARM64 and `pandas>=3.0.6` on Python 3.15+ or Windows ARM64; free-threaded execution requires a compatible free-threaded pandas build.
  - **`Pldt` / `Expr.pldt`**: declared extra floor is `polars>=2.0.0`; free-threaded execution requires a compatible upstream Polars build for that interpreter ABI.

See [Compatibility overview](../compatibility/index.md) for the platform matrix and [Free-threaded Python](../compatibility/free-threaded.md) to verify `sys._is_gil_enabled() is False` at startup, after import, and after real calculations.

Next: [Move your first date](index.md#add-one-month-to-a-billing-date) or read [Core concepts](concepts.md).
