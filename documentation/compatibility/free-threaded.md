# Run rsTimes on free-threaded (no-GIL / nogil) Python (3.14t / 3.15t)

`rsTimes 2.0.0` targets wheels for 64-bit CPython `3.13`–`3.15` and free-threaded (nogil) 64-bit CPython `3.14t` / `3.15t` with identical date semantics and public APIs. Always install the wheel built for your exact interpreter ABI (`cp314t` or `cp315t`); renaming or installing an ordinary wheel does not enable GIL-free execution. See the [compatibility matrix](index.md) for OS and architecture targets.

## Interpreter and dependency qualification

Every native extension loaded into a free-threaded process must support execution with the GIL disabled:

- **Core (`Delta`, `Configs`, `parse*`, `Pydt`)**: requires `numpy>=2.5.3` and `packaging>=22.0` (plus `tzdata>=2026.5` on Windows); does not require pandas or Polars.
- **`Pddt` (pandas)**: declared install floor is `pandas>=3.0.6` on Python 3.15+ or Windows ARM64, and `pandas>=2.3.3` elsewhere; free-threaded qualification uses `pandas 3.0.6`, while `pandas 2.3.3` compatibility tests run on ordinary interpreters.
- **`Pldt` (Polars)**: declared ordinary install floor is `polars>=2.0.0`, while free-threaded execution requires a compatible upstream Polars runtime built for that free-threaded interpreter ABI. Historical `1.2.0` CI qualification pinned unmodified upstream Polars `2.1.0` source commit `7f902bd3ffd27ff82d14278a09a295ff2f7aed92`; each `2.0.0` release seal records its own verified runtime provenance rather than carrying forward historical `1.2.0` records. Obtain compatible Polars builds from upstream; `rsTimes` does not patch, download, or distribute a Polars runtime.
- **Optional `dateutil` adapters**: `python-dateutil>=2.9`.
- **macOS floor**: Intel macOS free-threaded profiles and NumPy `2.5.3` macOS ARM64 CPython `3.14`/`3.15` profiles (ordinary and free-threaded alike) require macOS `14.0` or later. An `rsTimes` wheel with an older deployment tag does not lower third-party runtime requirements.

## Verify GIL state at startup, after import, and after real work

Being able to install or import a wheel does not prove GIL-free execution: importing any incompatible native extension can silently re-enable the GIL. Check `sys._is_gil_enabled()` at three points—at startup, after imports, and after running real date calculations—without passing `-X gil=0` or `PYTHON_GIL=0` to mask an incompatible dependency:

(free-threaded-check-after-query)=
```python
import sys
import sysconfig

if sysconfig.get_config_var("Py_GIL_DISABLED") != 1 or sys.version_info[:2] not in {(3, 14), (3, 15)}:
    raise SystemExit("Use free-threaded CPython 3.14t or 3.15t.")
before = sys._is_gil_enabled()
if before:
    raise SystemExit("The GIL is enabled at startup. Start without -X gil=1 or PYTHON_GIL=1.")

import polars as pl
import rstimes.pldt

after_import = sys._is_gil_enabled()
source = pl.Series("event", ["2024-01-31 14:30", None]).str.to_datetime(time_unit="us")
frame = source.to_frame()
expr = pl.col("event").pldt.add(months=1)
selected = frame.select(expr)["event"]
events = frame.lazy().select(expr).collect()["event"]
after_query = sys._is_gil_enabled()
if after_import or after_query:
    raise SystemExit("A loaded extension enabled the GIL. Check the installed wheel and dependencies.")
print(events[0].date())
print(before, after_import, after_query)
```

**Output**

```text
2024-02-29
False False False
```

In a core-only or pandas-only environment, run the same three-point check around your actual `Delta`/`Pydt` or `Pddt` operations.

## Share `Configs` safely across threads

Finish all `Configs` edits before submitting parsing work to worker threads. Concurrent read-only parsing on a shared `Configs` instance—including initial read-only cache preparation—is thread-safe:

(free-threaded-read-shared-month)=
```python
from concurrent.futures import ThreadPoolExecutor

from rstimes import Configs, parse_str

config = Configs()
config.add_month("harvest", 10)

def read_month(text):
    return parse_str(text, cfg=config).month

with ThreadPoolExecutor(max_workers=2) as pool:
    print(list(pool.map(read_month, ["7 harvest 2024", "8 harvest 2024"])))
```

**Output**

```text
[10, 10]
```

Different `Configs` instances can be mutated concurrently on separate threads. Avoid overlapping edits or concurrent edit/read calls on the **same** `Configs` instance: synchronize shared mutations in application code or create separate instances beforehand with `copy.copy(cfg)` (`Configs` has no `.copy()` method). Concurrent writes on a shared `Configs` can raise `RuntimeError`, but do not rely on catching an exception to detect every race. For Polars queries, `Expr.pldt` freezes `Configs` at expression creation so execution threads never touch Python objects.

## Input stability, thread pools, and performance

Keep shared input buffers stable during a call; application-defined `dtclass` constructors, `tzinfo` callbacks, and subclass hooks remain your synchronization responsibility. `rsTimes` does not spawn its own user thread pool, though Polars retains its internal execution pool when evaluating expressions. Free-threaded support does not imply linear multi-thread speedup on every workload; historical `1.2.0` benchmarks apply only to `1.2.0` and are not carried forward to `2.0.0`.
