"""Static scalar optimization preserves native values, strict shapes and ordered DST."""
import numpy as np
import polars as pl
import pytest
from datetime import datetime
from rstimes import Delta, Pldt

pytestmark = pytest.mark.polars


TEXT = ["2024-01-31T12:34:56.123456789", None,
        "2024-02-29T12:34:56.123456789", "2024-01-30T12:34:56.123456789"]


def ticks(text):
    return None if text is None else int(np.datetime64(text, "ns").astype(np.int64))


def operation(kind, source):
    if kind == "move":
        return source.pldt.to_next_month()
    if kind == "replace":
        return source.pldt.replace(day=1)
    if kind == "delta":
        return source.pldt.add_delta(Delta(months=1, nanoseconds=1))
    if kind == "query":
        return source.pldt.is_month(1)
    return source.pldt.diff(np.datetime64("2024-01-01", "ns"), "D")


def expected(kind):
    if kind == "query":
        return [True, False, False, True]
    if kind == "diff":
        return [30, None, 59, 29]
    if kind == "replace":
        return [ticks("2024-01-01T12:34:56.123456789"), None,
                ticks("2024-02-01T12:34:56.123456789"), ticks("2024-01-01T12:34:56.123456789")]
    values = [ticks("2024-02-29T12:34:56.123456789"), None,
              ticks("2024-03-29T12:34:56.123456789"), ticks("2024-02-29T12:34:56.123456789")]
    return [None if value is None else value + (kind == "delta") for value in values]


@pytest.mark.parametrize("kind", ["move", "replace", "delta", "query", "diff"])
@pytest.mark.parametrize("rechunk", [False, True])
def test_static_scalar_routes_preserve_all_values_in_streaming_groups_and_windows(kind, rechunk):
    chunks = [pl.Series(Pldt(TEXT[:2], unit="ns", name="time")),
              pl.Series(Pldt(TEXT[2:3], unit="ns", name="time")),
              pl.Series(Pldt(TEXT[3:], unit="ns", name="time"))]
    source = pl.concat(chunks, rechunk=rechunk)
    frame = pl.DataFrame({"time": source, "group": [0, 1, 0, 1]})
    original = source.to_physical().to_list()
    expr = operation(kind, pl.col("time"))
    want = expected(kind)
    for engine in ("auto", "streaming"):
        result = frame.lazy().select(expr).collect(engine=engine)["time"]
        assert result.to_physical().to_list() == want
        assert result.name == "time"
        assert result.dtype == (pl.Boolean if kind == "query" else pl.Int64 if kind == "diff" else pl.Datetime("ns"))
        sliced = frame.lazy().select(expr).slice(1, 2).collect(engine=engine)["time"]
        assert sliced.to_physical().to_list() == want[1:3]
    assert frame.select(expr.over("group"))["time"].to_physical().to_list() == want
    grouped = frame.group_by("group", maintain_order=True).agg(expr.to_physical())
    assert grouped["time"].to_list() == [[want[0], want[2]], [want[1], want[3]]]
    filtered = frame.lazy().with_columns(expr.alias("answer")).filter(pl.col("group") == 0).collect()
    assert filtered["answer"].to_physical().to_list() == [want[0], want[2]]
    assert source.to_physical().to_list() == original


@pytest.mark.parametrize("kind", ["move", "replace", "delta", "query", "diff"])
def test_static_scalar_routes_preserve_empty_all_null_and_literal_source_shapes(kind):
    for data in ([], [None, None]):
        source = Pldt(data, unit="ns", name="time")
        result = pl.DataFrame({"time": source}).lazy().select(operation(kind, pl.col("time"))).collect(engine="streaming")
        assert result.height == len(data)
        assert result.to_series().to_physical().to_list() == ([False] * len(data) if kind == "query" else [None] * len(data))
    # A genuinely scalar source remains a scalar; no N-row synthetic expansion.
    frame = pl.DataFrame({"n": [1, 2, 3]})
    result = frame.select(operation(kind, pl.lit(datetime(2024, 1, 31)).cast(pl.Datetime("ns"))))
    assert result.height == 1


@pytest.mark.parametrize("kind", ["move", "delta", "query", "diff"])
@pytest.mark.parametrize("slice_result", [False, True])
def test_one_element_collections_remain_strict_even_with_result_slice(kind, slice_result):
    source = Pldt(TEXT, unit="ns", name="time")
    namespace = pl.col("time").pldt
    if kind == "move":
        expr = namespace.to_day([1])
    elif kind == "delta":
        expr = namespace.add_delta([Delta(days=1)])
    elif kind == "query":
        expr = namespace.is_month([1])
    else:
        expr = namespace.diff(["2024-01-01"], "D")
    query = pl.DataFrame({"time": source}).lazy().select(expr)
    if slice_result:
        query = query.head(1)
    with pytest.raises((ValueError, pl.exceptions.PolarsError), match="length|scalar|shape"):
        query.collect(engine="streaming")


def test_infer_and_explicit_full_masks_keep_sequence_wide_dst_semantics():
    wall = ["2024-11-03T00:30", "2024-11-03T01:30", "2024-11-03T01:30", "2024-11-03T02:30"]
    source = pl.concat([pl.Series(Pldt(wall[:2], unit="ns", name="time")),
                        pl.Series(Pldt(wall[2:], unit="ns", name="time"))], rechunk=False)
    frame = pl.DataFrame({"time": source})
    want = [ticks(value) for value in ["2024-11-03T04:30", "2024-11-03T05:30", "2024-11-03T06:30", "2024-11-03T07:30"]]
    for ambiguous in ("infer", [True, True, False, False]):
        expr = pl.col("time").pldt.replace(tzinfo="America/New_York", ambiguous=ambiguous)
        result = frame.lazy().select(expr).collect(engine="streaming").to_series()
        assert result.dtype == pl.Datetime("ns", "America/New_York")
        assert result.to_physical().to_list() == want


@pytest.mark.parametrize("engine", ["auto", "streaming"])
@pytest.mark.parametrize("operation", ["head", "slice", "filter"])
def test_diff_projection_cannot_hide_overflow(operation, engine):
    maximum = 2**63 - 1
    values = [maximum, 0] if operation == "slice" else [0, maximum]
    frame = pl.DataFrame({"time": pl.Series(values, dtype=pl.Datetime("ns")), "keep": [True, False]})
    expr = pl.col("time").pldt.diff(np.datetime64(-1, "ns"), "ns").alias("out")
    if operation == "filter":
        plan = frame.lazy().with_columns(expr).filter("keep").select("out")
    else:
        plan = frame.lazy().select(expr).slice(1, 1) if operation == "slice" else frame.lazy().select(expr).head(1)
    assert plan.collect_schema() == {"out": pl.Int64}
    row = 0 if operation == "slice" else 1
    with pytest.raises(pl.exceptions.ComputeError, match=f"batch item {row}.*exceed"):
        plan.collect(engine=engine)


def test_diff_only_packs_present_static_objects_on_column_sources(monkeypatch):
    import rstimes._pldt.query as query

    register = query.register_plugin_function
    calls = []

    def observe(**options):
        calls.append(options)
        return register(**options)

    monkeypatch.setattr(query, "register_plugin_function", observe)
    source = pl.col("time")
    target = np.datetime64(-1, "ns")
    source.pldt.diff(target, "ns")
    assert calls[0]["kwargs"]["prepared"] == b"\xff" * 16 + b"\x00"
    for other in (np.datetime64("NaT", "ns"), [target], pl.lit(target), source.min()):
        source.pldt.diff(other, "ns")
    source.head(1).pldt.diff(target, "ns")
    assert [len(call["args"]) for call in calls] == [1, 2, 2, 2, 2, 2]
    assert all(call["is_elementwise"] is False for call in calls)
    assert all("prepared" not in call["kwargs"] for call in calls[1:])


def test_diff_protocol_rejects_mixed_fields_invalid_records_and_wrong_arity():
    from rstimes._pldt import _PLUGIN_PATH
    from polars.plugins import register_plugin_function

    frame = pl.DataFrame({"time": pl.Series([3], dtype=pl.Datetime("ns"))})
    source = pl.col("time")
    record = bytes(17)
    common = dict(version=1, unit="ns", absolute=False, inclusive="one")
    static = dict(common, prepared=record)
    columns = dict(common, scalar=False, storage=0, numpy=None, aware=False)
    invalid = [
        ([source], common), ([source], columns), ([source, source], static),
        ([source, source, source], columns), ([source], dict(static, version=2)),
        ([source, source], dict(columns, version=2)),
        ([source, source], dict(columns, prepared=record)),
        ([source], dict(static, scalar=True)), ([source], dict(static, numpy=None)),
    ]
    for key in columns:
        invalid.append(([source, source], {k: v for k, v in columns.items() if k != key}))
    for bad in (record[:-1], record + b"x", record[:-1] + b"\x02", None, list(record)):
        invalid.append(([source], dict(common, prepared=bad)))
    for args, kwargs in invalid:
        expr = register_plugin_function(plugin_path=_PLUGIN_PATH, function_name="pldt_diff",
                                        args=args, kwargs=kwargs, is_elementwise=False)
        with pytest.raises(pl.exceptions.PolarsError):
            frame.lazy().select(expr).collect_schema()
        with pytest.raises(pl.exceptions.PolarsError):
            frame.select(expr)
        assert frame.select(source.pldt.diff(np.datetime64(0, "ns"), "ns")).to_dict(as_series=False) == {"time": [3]}


@pytest.mark.parametrize("kind", ["all", "names", "regex", "column", "alias", "aggregate"])
@pytest.mark.parametrize("operation", ["month", "delta"])
@pytest.mark.parametrize("lazy", [False, True])
def test_public_sources_keep_calendar_values_and_shape(
    kind: str, operation: str, lazy: bool,
) -> None:
    """Selectors stay valid; aggregate and alias shape/name semantics survive."""
    dates = Pldt([0, 86_400_000_000, None], unit="us", name="time1")
    frame = pl.DataFrame({"time1": dates, "time2": dates})
    sources = {
        "all": pl.all(),
        "names": pl.col(["time1", "time2"]),
        "regex": pl.col("^time.*$"),
        "column": pl.col("time1"),
        "alias": pl.col("time1").alias("renamed"),
        "aggregate": pl.col("time1").max(),
    }
    source = sources[kind]
    expression = (
        source.pldt.to_next_month()
        if operation == "month"
        else source.pldt.add_delta(Delta(months=1))
    )
    assert isinstance(expression, pl.Expr)
    result = frame.lazy().select(expression).collect() if lazy else frame.select(expression)
    expected = [2_678_400_000_000, 2_764_800_000_000, None]
    columns = ["time1", "time2"] if kind in ("all", "names", "regex") else [
        "renamed" if kind == "alias" else "time1"
    ]
    if kind == "aggregate":
        expected = [2_764_800_000_000]
    assert result.columns == columns
    assert all(dtype == pl.Datetime("us") for dtype in result.dtypes)
    assert [series.cast(pl.Int64).to_list() for series in result] == [expected] * len(columns)
