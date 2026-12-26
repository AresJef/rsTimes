"""Boundary-diff exit coverage against exact coordinates and public errors."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from threading import Barrier, BrokenBarrierError

import numpy as np
import polars as pl
import pytest

from rstimes import Pldt, Pydt
from rstimes.errors import ParseError
from rstimes._core.optional import optional_pandas
from rstimes._pldt import query

pytestmark = pytest.mark.polars


def require_pandas():
    pd = optional_pandas()
    if pd is None:
        pytest.skip("pandas column target requires pandas")
    return pd


def assert_result(result, expected):
    assert result.name == "clock"
    assert result.dtype == pl.Int64
    assert result.to_list() == expected


def assert_expr(frame, target, expected, unit="ns"):
    expr = pl.col("clock").pldt.diff(target, unit)
    lazy = frame.lazy().select(expr)
    assert lazy.collect_schema()["clock"] == pl.Int64
    assert_result(frame.select(expr)["clock"], expected)
    assert_result(lazy.collect()["clock"], expected)


@pytest.mark.parametrize("target", [
    Pydt(1970, 1, 1), datetime(1970, 1, 1), date(1970, 1, 1),
    "1970-01-01T00:00:00", 0, 0.0, np.datetime64(0, "ns"),
    None, np.datetime64("NaT", "ns"),
])
def test_scalar_eager_and_expression(target):
    source = Pldt([-1, 2, None], unit="ns", name="clock")
    missing = target is None or (isinstance(target, np.datetime64) and np.isnat(target))
    expected = [None, None, None] if missing else [-1, 2, None]
    assert_result(source.pldt.diff(target, "ns"), expected)
    assert_expr(source.to_frame(), target, expected)


@pytest.mark.parametrize("make_target", [
    lambda ticks: ticks,
    pytest.param(
        lambda ticks: require_pandas().DatetimeIndex(ticks), id="DatetimeIndex", marks=pytest.mark.pandas,
    ),
    pytest.param(
        lambda ticks: require_pandas().Series(ticks), id="Series", marks=pytest.mark.pandas,
    ),
    lambda ticks: list(ticks),
    lambda ticks: pl.Series("native", ticks),
])
def test_columns_eager_and_expression(make_target):
    source = Pldt([2, 9, 15], unit="ns", name="clock")
    ticks = np.array([1, "NaT", 11], dtype="datetime64[ns]")
    target = make_target(ticks)
    expected = [1, None, 4]
    assert_result(source.pldt.diff(target, "ns"), expected)
    assert_expr(source.to_frame(), target, expected)
    if isinstance(target, pl.Series):
        assert_expr(source.to_frame().with_columns(target), pl.col("native"), expected)


@pytest.mark.parametrize("dtype", ["datetime64[2ns]", ">M8[2ns]"])
def test_numpy_layout_multiplier_and_validity(dtype):
    source = Pldt([5, 0, 7], unit="ns", name="clock")
    ticks = np.array([3, 0, "NaT", 0, -1], dtype=dtype)[::2]
    assert_result(source.pldt.diff(ticks, "ns"), [-1, None, 9])
    assert_expr(source.to_frame(), ticks, [-1, None, 9])


def test_aware_targets_and_empty_domain():
    source = Pldt([1, None], unit="ns", tz="UTC", name="clock")
    scalar = datetime(1970, 1, 1, tzinfo=timezone.utc)
    assert_result(source.pldt.diff(scalar, "ns"), [1, None])
    assert_expr(source.to_frame(), scalar, [1, None])
    with pytest.raises(TypeError, match="cannot mix naive and aware date columns"):
        source.head(0).pldt.diff(np.array([], dtype="datetime64[ns]"), "ns")


@pytest.mark.pandas
def test_aware_pandas_target():
    pd = require_pandas()
    source = Pldt([1, None], unit="ns", tz="UTC", name="clock")
    target = pd.DatetimeIndex([pd.Timestamp(1, unit="ns", tz="Asia/Shanghai"), pd.NaT])
    assert_result(source.pldt.diff(target, "ns"), [0, None])
    assert_expr(source.to_frame(), target, [0, None])


def test_error_locations_and_external_iterator_error():
    source = Pldt([None, 2], unit="ns", name="clock")
    with pytest.raises(ParseError, match=r"Series\.pldt\.diff.*dtobj\[1\]"):
        source.pldt.diff(iter([None, "definitely-not-a-date"]), "ns")
    with pytest.raises(TypeError, match=r"Series\.pldt\.diff.*data\[1\]"):
        source.pldt.diff([None, datetime(1970, 1, 1, tzinfo=timezone.utc)], "ns")
    with pytest.raises(ValueError, match="target length must equal source length"):
        source.pldt.diff([None], "ns")
    with pytest.raises(OverflowError, match=r"Series\.pldt\.diff.*data\[1\]"):
        source.pldt.diff(np.array([0, 2**63 - 1], dtype="datetime64[2ns]"), "ns")
    for target in (b"1970-01-01", bytearray(b"1970-01-01")):
        with pytest.raises(TypeError, match="Series.pldt.diff.*dtobj=.*target collection"):
            source.pldt.diff(target, "ns")

    original = RuntimeError("external generator error")

    def failing_target():
        yield None
        raise original

    with pytest.raises(RuntimeError) as exc:
        source.pldt.diff(failing_target(), "ns")
    assert exc.value is original


@pytest.mark.parametrize("size", [0, 2])
@pytest.mark.parametrize("error_type", [RuntimeError, MemoryError, KeyboardInterrupt])
@pytest.mark.parametrize("expression", [False, True], ids=["eager", "expr"])
def test_iterator_failure_at_source_length_preserves_exception(size, error_type, expression):
    source = Pldt([0] * size, unit="ns", name="clock")
    original = error_type("failure at source length")

    def failing_target():
        for _ in range(size):
            yield date(1970, 1, 1)
        raise original

    receiver = pl.col("clock") if expression else source
    with pytest.raises(error_type) as caught:
        receiver.pldt.diff(failing_target(), "ns")
    assert caught.value is original


def test_eager_diff_stops_at_first_excess_item_without_parsing_it():
    source = Pldt([0, 1], unit="ns", name="clock")

    def excess_target():
        yield date(1970, 1, 1)
        yield date(1970, 1, 1)
        yield object()
        raise AssertionError("the iterator advanced beyond the first excess item")

    with pytest.raises(ValueError, match="target length must equal source length"):
        source.pldt.diff(excess_target(), "ns")


def test_eager_diff_bounds_an_infinite_iterator():
    source = Pldt([0, 1], unit="ns", name="clock")
    consumed = []

    def endless_target():
        while True:
            consumed.append(None)
            assert len(consumed) <= len(source) + 1
            yield date(1970, 1, 1)

    with pytest.raises(ValueError, match="target length must equal source length"):
        source.pldt.diff(endless_target(), "ns")
    assert len(consumed) == len(source) + 1


def test_eager_tick_snapshot_is_immutable_at_native_entry(monkeypatch):
    source = Pldt([5, 7], unit="ns", name="clock")
    ticks = np.array([1, 2], dtype="datetime64[ns]")
    execute = query._pldt_diff_numpy

    def mutate_original(source, target, *args):
        assert type(target) is bytes
        ticks[:] = 100
        return execute(source, target, *args)

    monkeypatch.setattr(query, "_pldt_diff_numpy", mutate_original)
    assert_result(source.pldt.diff(ticks, "ns"), [4, 5])


def test_concurrent_calls_with_numpy_and_python_targets():
    def prepare(offset):
        return np.array([offset, offset + 1, 0], dtype="datetime64[ns]")

    check_concurrent_targets(prepare)


def test_preparation_failure_releases_barrier_peers():
    original = RuntimeError("target preparation failed")

    def prepare(offset):
        if offset == 3:
            raise original
        return np.zeros(3, dtype="datetime64[ns]")

    with pytest.raises(RuntimeError) as caught:
        check_concurrent_targets(prepare)
    assert caught.value is original


def check_concurrent_targets(prepare):
    source = Pldt([5, 7, None], unit="ns", name="clock")
    frame = source.to_frame()
    ready = Barrier(4, timeout=15)

    def check(offset):
        try:
            ticks = prepare(offset)
            ready.wait()
        except BaseException:
            ready.abort()
            raise
        for _ in range(12):
            assert_result(source.pldt.diff(ticks, "ns"), [5 - offset, 6 - offset, None])
            assert_result(source.pldt.diff([0, 0, None], "ns"), [5, 7, None])
            assert_expr(frame, 0, [5, 7, None])
        ticks[:] = offset + 20
        assert_result(source.pldt.diff(ticks, "ns"), [-15 - offset, -13 - offset, None])

    with ThreadPoolExecutor(max_workers=4) as executor:
        futures = [executor.submit(check, offset) for offset in range(4)]
        # Surface the original preparation failure before broken peer barriers.
        failures = [future.exception() for future in futures]
        for error in failures:
            if error is not None and not isinstance(error, BrokenBarrierError):
                raise error
        for future in futures:
            future.result()
