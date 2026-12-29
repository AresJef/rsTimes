# Free-threaded Python

rsTimes 2.0.0 targets wheels for 64-bit CPython 3.13–3.15 and free-threaded
CPython 3.14t / 3.15t. `Delta`, Parser / `Configs`, `Pydt`, `Pddt`, and `Pldt`
keep the same date semantics and public interfaces. See the
[2.0.0 release notes](releases/v2.0.0.md) and the online
[Free-threaded Python guide](https://aresjef.github.io/rsTimes/2.0.0/compatibility/free-threaded.html)
([compatibility matrix](https://aresjef.github.io/rsTimes/2.0.0/compatibility/index.html))
for the target platform matrix and release verification boundary. Use the
matching interpreter ABI and compatible versions of optional runtimes. Follow
the [testing guide](testing.md) for installed-wheel lanes and GIL evidence.

## Interpreter and dependencies

Use an rsTimes wheel built for your actual interpreter ABI and platform. A
`cp314t` or `cp315t` ABI is distinct from the corresponding ordinary ABI.
Installing an ordinary wheel or renaming its filename does not provide
free-threaded support. Only 64-bit interpreters are in this project's supported
matrix.

Core installation requires `numpy>=2.5.3`, `packaging>=22.0`, and (on Windows)
`tzdata>=2026.5`. Container libraries remain optional:

- `Delta`, Parser / `Configs`, and `Pydt` do not require pandas or Polars.
- `Pddt` requires pandas. The declared install floor is `pandas>=3.0.6` on
  Python 3.15+ or Windows ARM64, and `pandas>=2.3.3` elsewhere; free-threaded
  qualification uses pandas 3.0.6, while pandas 2.3.3 compatibility tests run
  on ordinary interpreters.
- `Pldt` requires a compatible upstream Polars runtime for that free-threaded
  interpreter (`polars>=2.0.0` is the declared ordinary minimum; historical
  1.2.0 CI qualification pinned unmodified Polars 2.1.0 source commit
  `7f902bd3ffd27ff82d14278a09a295ff2f7aed92`, and each 2.0.0 release seal
  records its own verified runtime provenance).
- `python-dateutil>=2.9` remains optional for `parserinfo` and `relativedelta`
  adapters.

All native dependencies loaded by your process must support execution with the
GIL disabled. Upstream dependency floors also apply: the Intel macOS
free-threaded profile requires macOS 14.0 or later, and with NumPy 2.5.3 the
macOS ARM64 CPython 3.14 and 3.15 profiles also require macOS 14.0 or later
(ordinary and free-threaded alike). An rsTimes wheel with an older deployment
tag does not lower third-party runtime requirements.

## Polars ownership and availability

Polars and its runtime are maintained by the Polars project. rsTimes maintains
its own `Series.pldt` / `Expr.pldt` namespaces, SDK bridge, and native
expression plugins. It does not patch a Polars fork or distribute a custom
Polars runtime.

Internal development and CI may compile an unmodified official upstream Polars
source commit when a matching upstream free-threaded wheel is unavailable.
Those internal test builds are not a user installation channel or a promise
that an official upstream wheel is published for every interpreter and
platform. Obtain a compatible Polars build from upstream; rsTimes never
downloads, installs, or switches runtimes in your environment.

With compatible upstream dependencies and the matching rsTimes t-ABI wheel,
ordinary APIs work without a separate rsTimes mode.

## Verify GIL stays disabled at startup, import, and calculation

Being able to install or import a wheel does **not** by itself prove
free-threaded execution—importing any incompatible extension can silently
re-enable the GIL. In a fresh 3.14t or 3.15t interpreter, check
`sys._is_gil_enabled()` at three points (startup, after import, and after real
calculation):

```python
import sys
import sysconfig

if sysconfig.get_config_var("Py_GIL_DISABLED") != 1 or sys.version_info[:2] not in {(3, 14), (3, 15)}:
    raise SystemExit("Use free-threaded CPython 3.14t or 3.15t.")
before_import = sys._is_gil_enabled()
if before_import:
    raise SystemExit("The GIL is enabled at startup. Start without -X gil=1 or PYTHON_GIL=1.")

from rstimes import Delta, Pydt

after_import = sys._is_gil_enabled()
renewal = Pydt(2024, 1, 31) + Delta(months=1)
after_calculation = sys._is_gil_enabled()
if after_import or after_calculation:
    raise SystemExit("A loaded extension enabled the GIL. Check the installed wheel and dependencies.")
print(renewal.date())
print(before_import, after_import, after_calculation)
```

Expected output:

```text
2024-02-29
False False False
```

If you use pandas or Polars, repeat the final `sys._is_gil_enabled()` check
after importing them and running actual `Pddt` or `Pldt` / `Expr.pldt` work.
Never pass `PYTHON_GIL=0` or `-X gil=0` to hide a dependency that re-enables
the GIL.

## Share configuration for reading

Finish editing a `Configs` instance before submitting work to threads. Shared
read-only parsing—including initial cache preparation—is thread-safe:

```python
from concurrent.futures import ThreadPoolExecutor
from rstimes import Configs, parse_str

cfg = Configs()
cfg.add_month("harvest", 10)
texts = ["7 harvest 2024", "8 harvest 2024"]

with ThreadPoolExecutor(max_workers=2) as pool:
    values = list(pool.map(lambda text: parse_str(text, cfg=cfg), texts))

print([(value.month, value.day) for value in values])
# [(10, 7), (10, 8)]
```

Different `Configs` instances can be edited concurrently. Overlapping edits or
concurrent edit/read operations on the **same** `Configs` instance raise
`RuntimeError`; synchronize shared mutations in application code or give each
worker its own `Configs`. Polars `Expr.pldt` freezes `Configs` at expression
creation so execution threads never touch Python objects.

## Data, callbacks, and performance

Keep shared input buffers stable during a call. Owners and snapshots protect
rsTimes' references, but they do not make concurrent external array writes,
resizes, shared iterator consumption, or custom application state
transactional. Application-defined constructors, descriptors, timezone
callbacks, and state protocols remain your synchronization responsibility.

rsTimes does not spawn its own user thread pool. Polars keeps its own execution
pool, so application threads and Polars worker threads can overlap; report both
configurations when comparing throughput.

Free-threaded support does not imply that every call is faster or scales
linearly with thread count. When performance evidence is attached to a release,
ordinary-build regression checks, t single-thread cost, and t multithread
throughput are measured separately on the exact released artifacts; historical
1.2.0 records apply only to 1.2.0 and are not carried forward to 2.0.0.
