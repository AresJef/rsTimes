"""Exercise detached NumPy reads and cold Polars export caches."""
from concurrent.futures import ThreadPoolExecutor
from datetime import time
import subprocess
import sys
import threading

import numpy as np
import polars as pl
import pytest

from rstimes import Pldt, _native
from rstimes._pldt import input as inputs

pytestmark = pytest.mark.polars


@pytest.mark.parametrize("dtype", [
    np.int8, np.int16, np.int32, np.int64, np.uint8, np.uint16, np.uint32,
    np.uint64, np.float16, np.float32, np.float64,
])
@pytest.mark.parametrize("entry", ["_pldt_native", "_pldt_number_column", "_pldt_parts_column"])
def test_external_writes_do_not_reach_detached_reads(monkeypatch, dtype, entry):
    # Start the writer at the FFI boundary. This tests snapshot isolation
    # without assuming NumPy array.copy() is atomic against concurrent writes.
    source = np.zeros(8192, dtype=dtype)
    alias = source.view()
    changed = threading.Event()
    stop = threading.Event()
    native = getattr(inputs, entry)

    def overwrite():
        while not stop.is_set():
            alias.fill(1)
            changed.set()
            alias.fill(2)

    def read(carrier, *args, **kwargs):
        # Fail safely even if a future regression reintroduces aliasing.
        assert not np.shares_memory(carrier.to_numpy(), alias)
        with ThreadPoolExecutor(max_workers=1) as pool:
            writer = pool.submit(overwrite)
            try:
                assert changed.wait(5)
                return native(carrier, *args, **kwargs)
            finally:
                stop.set()
                writer.result(timeout=5)

    monkeypatch.setattr(inputs, entry, read)
    if entry == "_pldt_native":
        if np.issubdtype(dtype, np.floating):
            with pytest.raises(TypeError, match=r"data\[0\]"):
                Pldt(source, unit="us", copy=False)
            assert changed.is_set()
            return
        result = Pldt(source, unit="us", copy=False)
    elif entry == "_pldt_number_column":
        result = Pldt.fromseconds(source, unit="us")
    else:
        result = Pldt.combine(source, time(), unit="us")
    assert changed.is_set()
    assert result.to_physical().to_list() == [0] * len(source)


@pytest.mark.parametrize("module, attribute", [("polars.series.series", "Series"), ("polars._plr", "PySeries")])
@pytest.mark.parametrize("mode", ["reenter", "retry", "concurrent"])
def test_cold_export(module, attribute, mode):
    subprocess.run(
        [sys.executable, "-I", "-B", __file__, module, attribute, mode],
        check=True, timeout=30,
    )


def cold_export(module, attribute, mode):
    series = pl.Series
    source = series("ticks", [7, None, -9], dtype=pl.Int64)
    failure = RuntimeError("first export lookup")
    barrier = threading.Barrier(4, timeout=10)
    calls = []
    results = []

    def export():
        results.append(_native._pldt_native(source, series, "us"))

    # Intercept exactly the class lookup performed by each cache preparer.
    target = sys.modules[module]
    original_type = type(target)

    class Hook(original_type):
        def __getattribute__(self, name):
            if name == attribute:
                calls.append(name)
                if mode == "concurrent":
                    barrier.wait()
                elif len(calls) == 1:
                    if mode == "retry":
                        raise failure
                    export()
            return super().__getattribute__(name)

    target.__class__ = Hook
    if mode == "concurrent":
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(export) for _ in range(4)]
            for future in futures:
                future.result()
        assert len(calls) == 4
    else:
        if mode == "retry":
            with pytest.raises(RuntimeError) as caught:
                export()
            assert caught.value is failure
        export()
        assert len(calls) == 2
    prepared = len(calls)
    export()
    assert len(calls) == prepared

    # Polars itself looks up pl.Series when wrapping to_physical() results.
    target.__class__ = original_type
    assert len(results) == {"reenter": 3, "retry": 2, "concurrent": 5}[mode]
    for result in results:
        assert result.dtype == pl.Datetime("us")
        assert result.to_physical().to_list() == [7, None, -9]


if __name__ == "__main__":
    cold_export(*sys.argv[1:])


@pytest.mark.parametrize("operation,unit", [
    ("seconds", "us"), ("ordinal", "us"), ("clock", "us"),
    ("both", "us"), ("iso", "ms"), ("formatted", "us"),
])
def test_large_null_factories_avoid_materialized_intermediate_rows(operation, unit):
    from rstimes_test_support.subproc import run_isolated_python

    run_isolated_python("-c", """
from datetime import time
import sys
import polars as pl
from rstimes import Pldt

operation, unit = sys.argv[1:]
size = 50_000_000
source = pl.repeat(None, size, dtype=pl.Null, eager=True).rename("clock")
assert len(source) == size and source.estimated_size() == 0
factories = {
    "seconds": Pldt.fromseconds,
    "ordinal": Pldt.fromordinal,
    "clock": lambda data: Pldt.combine(data, time()),
    "both": lambda data: Pldt.combine(data, data),
    "iso": Pldt.fromisoformat,
    "formatted": lambda data: Pldt.strptime(data, "%Y"),
}
if sys.platform in ("darwin", "linux"):
    import resource
    before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
if operation == "seconds":
    try:
        Pldt([1]) - source
    except ValueError as error:
        assert type(error) is ValueError and "length" in str(error)
    else:
        raise AssertionError("mismatched Null operand was accepted")
result = factories[operation](source)
assert result.name == "clock" and result.dtype == pl.Datetime(unit)
assert len(result) == result.null_count() == size
assert result[0] is None and result[-1] is None
if sys.platform in ("darwin", "linux"):
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    growth = (peak - before) * (1024 if sys.platform == "linux" else 1)
    # Allow even a fully resident typed output, but no second per-row buffer.
    output_bytes = size * 8 + (size + 7) // 8
    assert growth < output_bytes + 128 * 1024**2, growth
""", operation, unit, check=True)


def test_missing_ordinal_capacity_is_checked_before_allocation():
    with pytest.raises(OverflowError, match=r"Pldt\.fromordinal"):
        Pldt.fromordinal(None, size=sys.maxsize)
    assert len(Pldt.fromordinal(None, size=0)) == 0
