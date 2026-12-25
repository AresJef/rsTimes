"""Exercise shared host objects in bounded concurrent callers."""
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from importlib.util import find_spec

import numpy as np
import pytest

from rstimes_test_support.watchdog import bounded_case, stage


@pytest.mark.pandas
@pytest.mark.heavy
@pytest.mark.free_threaded
@pytest.mark.parametrize("workers", [1, 2, 4])
@pytest.mark.parametrize("unit", ["us", "ns"])
@bounded_case(optional_modules=("pandas",))
def test_shared_large_public_transforms_and_errors_complete_in_real_callers(workers, unit):
    from rstimes._core.optional import optional_pandas

    if optional_pandas() is None:
        pytest.skip("Pddt requires pandas")
    from rstimes import Pddt

    size = 65536
    original = np.array(["2024-01-31T12:34:56.123456789", "NaT", "2024-03-31T01:02:03.000000001"], dtype="datetime64[ns]").astype(f"datetime64[{unit}]")
    answer = np.array(["2024-02-29T12:34:56.123456789", "NaT", "2024-04-30T01:02:03.000000001"], dtype="datetime64[ns]").astype(f"datetime64[{unit}]")
    source = Pddt(np.resize(original, size), name="shared")
    before = source.asi8.copy()
    expected = np.resize(answer, size).view("i8")
    error_source = Pddt(np.zeros(size, dtype="i8"), unit="us")
    years = np.zeros(size, dtype="i8")
    years[-1] = (1 << 63)-1
    nanos = np.zeros(size, dtype="i8")
    nanos[0] = 1
    gate = threading.Barrier(workers + 1)
    gil_before = sys._is_gil_enabled()

    def read():
        ident = threading.get_ident()
        gate.wait(timeout=15)
        stage("large public transform callers passed ready gate")
        result = source.add(months=1)
        assert type(result) is Pddt and result.unit == unit and result.name == "shared"
        assert result.tz is None and np.array_equal(result.asi8, expected)
        del result
        with pytest.raises(OverflowError) as error:
            error_source.add(years=years, nanoseconds=nanos)
        message = str(error.value)
        assert message.startswith(f"Pddt.add(): result[{size - 1}]:")
        assert all(term in message for term in ("integer overflow", "Delta"))
        return ident

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(read) for _ in range(workers)]
        gate.wait(timeout=15)
        callers = [future.result(timeout=20) for future in futures]
    assert len(set(callers)) == workers
    assert np.array_equal(source.asi8, before) and not error_source.asi8.any()
    assert sys._is_gil_enabled() is gil_before


@pytest.mark.polars
@pytest.mark.heavy
@pytest.mark.free_threaded
@pytest.mark.parametrize("workers", [2, 4])
@bounded_case(optional_modules=("polars",))
def test_rv02_actual_exporter_and_guard_are_safe_for_shared_reads(workers):
    if find_spec("polars") is None:
        pytest.skip("Pldt export integration requires optional Polars")
    from rstimes import Pldt

    class Neutral(Pldt):
        def __getattribute__(self, name):
            return super().__getattribute__(name)

    source = Neutral([1000, None, 3000], unit="ns")
    bad = Neutral([1], unit="ns")
    calls = 0
    lock = threading.Lock()

    class Business(Pldt):
        def to_numpy(self, **kwargs):
            nonlocal calls
            with lock:
                calls += 1
            return np.array([7, 8])

    business = Business([0, 1])

    def read(_):
        for _ in range(100):
            assert np.asarray(source, dtype="datetime64[us]").view("i8").tolist() == [1, -(1 << 63), 3]
            with pytest.raises(ValueError):
                np.asarray(bad, dtype="datetime64[us]")
            assert np.asarray(business, dtype=float).tolist() == [7., 8.]
        return True

    with ThreadPoolExecutor(max_workers=workers) as executor:
        assert list(executor.map(read, range(workers))) == [True] * workers
    assert calls == workers * 100
    assert source.to_physical().to_list() == [1000, None, 3000]
    assert bad.to_physical().to_list() == [1]
