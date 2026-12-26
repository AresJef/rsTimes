"""Independent row, validity and plugin-layout checks for native Pldt kernels."""
from datetime import date, datetime
import pickle

import polars as pl
from polars.testing import assert_series_equal
import pytest

from rstimes import Delta, Pldt
from rstimes._pldt import transform

pytestmark = pytest.mark.polars


NY = "America/New_York"
MAX = 2**63 - 1
MIN = -(2**63)
NY_GAP = 1710037800000000000  # 2024-03-10 02:30 local wall time


def check_expr(frame, expr, expected):
    query = frame.lazy().select(expr)
    assert query.collect_schema() == expected.to_frame().schema
    for output in (frame.select(expr), query.collect(), query.collect(engine="streaming")):
        assert_series_equal(output[expected.name], expected)


@pytest.mark.parametrize("dtype,bad", [
    (pl.UInt64, MAX + 1),
    (pl.UInt128, MAX + 1),
    (pl.Int128, MAX + 1),
    (pl.Int128, MIN - 1),
])
@pytest.mark.parametrize("copy", [False, True])
def test_dense_wide_overflow_after_nullable_chunk(dtype, bad, copy):
    tail = [bad, MAX + 2]
    source = pl.concat([
        pl.Series("raw", [None, 1], dtype=dtype),
        pl.Series("raw", tail, dtype=dtype),
    ], rechunk=False)
    assert source.chunk_lengths() == [2, 2]
    for data, row in [(source, 2), (source.slice(2), 0)]:
        with pytest.raises(OverflowError, match=rf"data\[{row}\]"):
            Pldt(data, unit="ns", copy=copy)
    assert source.to_list() == [None, 1, *tail]


def test_wide_bitmap_masks_out_of_range_tick():
    # Scatter clears the validity bit while leaving the UInt64 payload in place.
    source = pl.Series("raw", [1, MAX + 1, 3], dtype=pl.UInt64).scatter([1], None)
    assert Pldt(source, unit="ns").to_physical().to_list() == [1, None, 3]
    assert source.to_list() == [1, None, 3]


@pytest.mark.parametrize("dtype,first", [(pl.UInt64, 0), (pl.UInt128, 0), (pl.Int128, MIN)])
@pytest.mark.parametrize("copy", [False, True])
def test_dense_wide_slice_and_empty_chunk(dtype, first, copy):
    name = "raw\0ticks"
    values = [MAX + 1, first, 1, MAX, MAX + 2]
    source = pl.Series(name, values, dtype=dtype)
    for data, expected in [(source.slice(1, 3), values[1:4]), (source.clear(), [])]:
        result = Pldt(data, unit="ns", copy=copy)
        assert (result.name, result.dtype, result.null_count()) == (name, pl.Datetime("ns"), 0)
        assert result.to_physical().to_list() == expected
    assert source.to_list() == values


@pytest.mark.parametrize("dtype,first", [(pl.UInt64, 0), (pl.UInt128, 0), (pl.Int128, MIN)])
def test_dense_wide_parse_expr(dtype, first):
    values = [first, 1, MAX]
    source = pl.Series("raw", values, dtype=dtype)
    expected = pl.Series("raw", values, dtype=pl.Datetime("ns"))
    expr = pl.col("raw").pldt.parse(unit="ns")
    check_expr(source.to_frame(), expr, expected)
    assert source.to_list() == values


def check_localization_failure(source, expr, row, reason):
    frame = source.to_frame()
    query = frame.lazy().select(expr)
    assert query.collect_schema() == pl.Schema({"t": pl.Datetime("ns", NY)})
    for run in (lambda: frame.select(expr), query.collect, lambda: query.collect(engine="streaming")):
        with pytest.raises(pl.exceptions.ComputeError) as info:
            run()
        message = str(info.value)
        assert "Expr.pldt.tz_localize" in message and f"batch item {row}:" in message
        assert reason in message
        if row > 0:
            assert "capacity" not in message and "exceeds the current unit" not in message


@pytest.mark.parametrize("values,chunked,error,row,reason", [
    ([MAX, NY_GAP], False, ValueError, 1, "local time does not exist"),
    ([MAX, None, NY_GAP], True, ValueError, 2, "local time does not exist"),
    ([MAX], False, OverflowError, 0, "exceeds the current unit"),
    ([NY_GAP, None, 0], True, ValueError, 0, "local time does not exist"),
])
def test_localization_failure_phase(values, chunked, error, row, reason):
    source = pl.Series("t", values, dtype=pl.Datetime("ns"))
    if chunked:
        source = pl.concat([source[:1], source[1:]], rechunk=False)
        assert source.chunk_lengths() == [1, 2]
    with pytest.raises(error, match=rf"data\[{row}\]") as info:
        source.pldt.tz_localize(NY)
    assert type(info.value) is error
    assert reason in str(info.value)

    # Only the positional mask guarantees a shared batch for competing failures.
    grouped = pl.col("t").pldt.tz_localize(NY, ambiguous=[False] * len(values))
    check_localization_failure(source, grouped, row, reason)
    if row == 0:
        check_localization_failure(source, pl.col("t").pldt.tz_localize(NY), row, reason)
    assert source.to_physical().to_list() == values


@pytest.mark.parametrize("method", ["add", "sub"])
def test_zero_shift_still_validates_region_and_promotes_date(method):
    regional = pl.Series("t", [None, MAX], dtype=pl.Datetime("us", NY))
    with pytest.raises(OverflowError, match=r"data\[1\]"):
        getattr(regional.pldt, method)(0)
    expr = getattr(pl.col("t").pldt, method)(0)
    with pytest.raises(pl.exceptions.ComputeError, match="batch item 1"):
        regional.to_frame().select(expr)
    for zone in (None, "UTC", "Etc/GMT-2"):
        source = pl.Series("t", [MIN, None, MAX], dtype=pl.Datetime("ns", zone))
        result = getattr(source.pldt, method)(0)
        assert type(result) is Pldt
        assert_series_equal(pl.Series(result), source)
        check_expr(source.to_frame(), expr, source)
    source = pl.Series("t", [date(1970, 1, 2), None])
    expected = source.cast(pl.Datetime("ms"))
    assert_series_equal(pl.Series(getattr(source.pldt, method)(0)), expected)
    check_expr(source.to_frame(), expr, expected)


def test_valid_minimum_and_capacity():
    source = pl.Series("t", [MIN, None], dtype=pl.Datetime("ns"))
    expected = pl.Series("t", [True, False])
    assert_series_equal(source.pldt.is_start_of("ns"), expected)
    check_expr(source.to_frame(), pl.col("t").pldt.is_start_of("ns"), expected)
    with pytest.raises(OverflowError, match=r"data\[0\]"):
        pl.Series("t", [MAX], dtype=pl.Datetime("ms")).pldt.tomicroseconds()


def test_arithmetic_pairs_logical_rows_across_chunks():
    left = pl.Series("t", [1, 2, 3], dtype=pl.Datetime("ms"))
    left = Pldt(pl.concat([left[:1], left[1:]], rechunk=False))
    for dtype, expected, unit in [
        (pl.Datetime("us"), [999, 1998, 2997], pl.Duration("us")),
        (pl.Duration("ms"), [0, 0, 0], pl.Datetime("ms")),
    ]:
        right = pl.Series("other", [1, 2, 3], dtype=dtype)
        right = pl.concat([right[:2], right[2:]], rechunk=False)
        assert left.chunk_lengths() == [1, 2]
        assert right.chunk_lengths() == [2, 1]
        result = left - right
        assert result.dtype == unit
        assert result.to_physical().to_list() == expected


def test_dst_facts_are_per_instant_and_missing_can_be_created():
    source = pl.Series("t", [1710052200, 1710055800], dtype=pl.Int64)
    source = (source * 1000).cast(pl.Datetime("ms", NY))
    expected = pl.Series("t", ["2024 EST -0500", "2024 EDT -0400"])
    assert_series_equal(source.pldt.strftime("%Y %Z %z"), expected)
    check_expr(source.to_frame(), pl.col("t").pldt.strftime("%Y %Z %z"), expected)
    assert source.pldt.tzname().to_list() == ["EST", "EDT"]
    assert source.pldt.timedf()["tm_isdst"].to_list() == [0, 1]
    assert source.pldt.replace(hour=2, nonexistent="NaT").null_count() == 2
    wall = pl.Series("t", [datetime(2024, 3, 10, hour, 30) for hour in (1, 2, 3)])
    localized = wall.pldt.tz_localize(NY, nonexistent="NaT")
    assert localized.to_physical().to_list() == [1710052200000000, None, 1710055800000000]
    utc = source.dt.convert_time_zone("Etc/UTC")
    assert utc.pldt.timedf()["tm_isdst"].to_list() == [-1, -1]
    assert utc.pldt.utctimedf()["tm_isdst"].to_list() == [0, 0]


def plugin(kwargs, *args):
    return pl.plugins.register_plugin_function(
        plugin_path=transform._PLUGIN_PATH, function_name="pldt_transform",
        args=[pl.col("t"), *args], kwargs=kwargs, is_elementwise=False,
    )


def compact(kind, slots, mask=False):
    return dict(version=1, kind=kind, entry="Pldt." + kind, replace_zone=False,
                scalars=[True] * len(slots), mask_scalar=False, policy=None, target=None,
                layout=dict(slots=[dict(value=value) for value in slots], mask=mask))


def test_legacy_compact_and_nonconsecutive_dynamic_roles():
    frame = pl.DataFrame({"t": [datetime(2024, 1, 1), datetime(2024, 2, 1)], "days": [1, 2]})
    values = [0] * 11
    values[4] = 1
    expected = pl.Series("t", [datetime(2024, 1, 2), datetime(2024, 2, 2)])
    kwargs = compact("add", values)
    legacy = kwargs.copy()
    del legacy["layout"]
    for expr in (plugin(legacy, *map(pl.lit, values)), plugin(kwargs)):
        check_expr(frame, pickle.loads(pickle.dumps(expr)), expected)
        check_expr(frame, pl.Expr.deserialize(expr.meta.serialize()), expected)
    kwargs["layout"]["slots"][4] = kwargs["layout"]["slots"][7] = None
    kwargs["scalars"][4] = False
    expected = pl.Series("t", [datetime(2024, 1, 2, 0, 0, 3), datetime(2024, 2, 3, 0, 0, 3)])
    check_expr(frame, plugin(kwargs, pl.col("days"), pl.lit(3)), expected)


@pytest.mark.parametrize("layout", ["compact", "legacy"])
@pytest.mark.parametrize("policy", ["missing", "null", "masked", "strict"])
def test_replace_plugin_policy(layout, policy):
    frame = pl.DataFrame({"t": [datetime(2020, 1, 1), None], "choice": [True, False]})
    values = [2024, 2, 29, 12, 34, 56, 123456, 0]
    kwargs = compact("replace", values, mask=policy == "masked")
    args = []
    if layout == "legacy":
        del kwargs["layout"]
        args.extend(map(pl.lit, values))
    if policy == "strict":
        kwargs["policy"] = dict(ambiguous="raise", nonexistent="raise", mask=[], shift_ns=[0, 0])
        expected = pl.Series("t", [datetime(2024, 2, 29, 12, 34, 56, 123456), None])
        expr = plugin(kwargs, *args)
        check_expr(frame, expr, expected)
        check_expr(frame.head(0), expr, expected.head(0))
        return

    message = "replace transform requires timezone policy"
    if policy == "missing":
        del kwargs["policy"]
    elif policy == "masked":
        args.append(pl.col("choice"))
        message = "unexpected ambiguous mask"
    expr = plugin(kwargs, *args)
    query = frame.lazy().select(expr)
    with pytest.raises(pl.exceptions.PolarsError, match=message):
        query.collect_schema()
    with pytest.raises(pl.exceptions.PolarsError, match=message):
        frame.select(expr)
    with pytest.raises(pl.exceptions.PolarsError, match=message):
        query.collect()
    with pytest.raises(pl.exceptions.PolarsError, match=message):
        query.collect(engine="streaming")


def test_year_plugin_without_policy():
    frame = pl.DataFrame({"t": [datetime(2023, 1, 1), None]})
    kwargs = compact("year", [1, 2, 29])
    del kwargs["policy"]
    expected = pl.Series("t", [datetime(2024, 2, 29), None])
    check_expr(frame, plugin(kwargs), expected)


def test_compact_mask_is_explicit_and_checked():
    frame = pl.DataFrame({"t": [datetime(2024, 11, 3, 0, 30)] * 2, "choice": [True, False]})
    kwargs = compact("replace", [None, None, None, 1, None, None, None, None], True)
    kwargs.update(replace_zone=True, target=transform._prepare_zone(NY, "tzinfo").plugin_kwargs(),
                  policy=transform._timezone_policy(pl.col("choice"), "raise", expression=True)[0].plugin_kwargs())
    expected = pl.Series("t", [1730611800000000, 1730615400000000], dtype=pl.Datetime("us", NY))
    check_expr(frame, plugin(kwargs, pl.col("choice")), expected)
    for args in ([], [pl.col("t")], [pl.col("choice"), pl.col("choice")]):
        with pytest.raises(pl.exceptions.PolarsError):
            frame.lazy().select(plugin(kwargs, *args)).collect_schema()
    with pytest.raises(pl.exceptions.PolarsError, match="without null"):
        frame.select(plugin(kwargs, pl.lit(None, dtype=pl.Boolean)))
    kwargs["layout"]["mask"] = False
    with pytest.raises(pl.exceptions.PolarsError):
        frame.select(plugin(kwargs))
    check_expr(frame.head(0), plugin(kwargs), expected.head(0))
    with pytest.raises(pl.exceptions.PolarsError):
        frame.lazy().select(plugin(kwargs, pl.col("choice"))).collect_schema()


def test_compact_rejects_invalid_slots_and_producer_keeps_elementwise_guards(monkeypatch):
    frame = pl.DataFrame({"t": [datetime(2024, 1, 1)]})
    for invalid in (None, {"value": None}, {"value": True}, {"value": 1, "extra": 2}):
        kwargs = compact("add", [0] * 11)
        kwargs["layout"]["slots"][0] = invalid
        with pytest.raises(pl.exceptions.PolarsError):
            frame.lazy().select(plugin(kwargs)).collect_schema()
    flags = []
    register = transform.register_plugin_function

    def capture(**kwargs):
        flags.append(kwargs["is_elementwise"])
        return register(**kwargs)

    monkeypatch.setattr(transform, "register_plugin_function", capture)
    pl.col("t").pldt.add(days=1)
    pl.col("t").pldt.add(days=pl.lit(1))
    pl.col("t").reverse().pldt.add(days=1)
    pl.col("t").pldt.replace(ambiguous="infer")
    pl.col("t").pldt.replace(ambiguous=pl.lit(True))
    pl.col("t").pldt.replace(ambiguous=[])
    assert flags == [True, False, False, False, False, False]


def test_whole_column_callback_owns_its_validity():
    class Result(Delta):
        def __radd__(self, other):
            return pl.Series("returned", [None, MIN], dtype=pl.Datetime("ns"))

    source = Pldt([1, None], unit="ns", name="t")
    result = source.pldt.add_delta(Result())
    assert result.name == "t"
    assert result.to_physical().to_list() == [None, MIN]


def test_abbreviation_before_negative_fractional_transition():
    # US DST began at 07:00 UTC on 1969-04-27.
    transition = (datetime(1969, 4, 27, 7) - datetime(1970, 1, 1)).days * 86400 + 7 * 3600
    at = transition * 1_000_000_000
    source = pl.Series("t", [at - 1, at], dtype=pl.Datetime("ns", NY))
    assert source.pldt.tzname().to_list() == ["EST", "EDT"]
    assert source.pldt.strftime("%Y %Z %z").to_list() == ["1969 EST -0500", "1969 EDT -0400"]
