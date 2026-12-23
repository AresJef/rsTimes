"""Independent known answers plus an untimed execution of every manifest row."""
import ast
from collections import Counter
import json
from pathlib import Path
import pickle
import sys
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import worker
import bench
sys.path.pop(0)

from rstimes import Delta, Pldt
import polars as pl


def check_surface():
    source = HERE.parents[2] / "src/rstimes/pldt.pyi"
    declared = {cls.name: {f.name for f in cls.body if isinstance(f, ast.FunctionDef)}
                for cls in ast.parse(source.read_bytes()).body if isinstance(cls, ast.ClassDef)}
    coverage = bench.paired.read(HERE / "surface-coverage.json")
    assert declared == {name: set(rows) for name, rows in coverage.items()}
    counts = {name: len(rows) for name, rows in declared.items()}
    assert counts == {"Pldt": 138, "_SeriesNamespace": 125, "_ExprNamespace": 119}
    for rows in coverage.values():
        for spec in rows.values():
            assert len({"functional", "protocol", "direct"} & spec.keys()) == 1
    return counts


def check_expressions():
    tick = 1709164800000000007  # 2024-02-29 UTC midnight plus 7 ns
    day = 86_400_000_000_000
    x = Pldt([tick, None], name="s", unit="ns")
    dt = pl.Datetime("ns")
    frame = x.to_frame().with_columns(pl.Series("offset", [1, 2]))
    col = pl.col("s").pldt
    cases = [
        (x.year, col.year, pl.Int64, 2024),
        (x.add(days=[1, 2]), col.add(days=pl.col("offset")), dt, tick + day),
        (x.pldt.round("15min"), col.round("15min"), dt, tick - 7),
        (x.pldt.diff(x, "D"), col.diff(pl.col("s"), "D"), pl.Int64, 0),
        (x + Delta(days=1), col.add_delta(Delta(days=1)), dt, tick + day),
        (x.tz_localize("America/New_York"), col.tz_localize("America/New_York"),
         pl.Datetime("ns", "America/New_York"), tick + 5 * day // 24),
        (x.strftime("%Y-%m-%d"), col.strftime("%Y-%m-%d"), pl.String, "2024-02-29"),
    ]
    for eager, expr, dtype, answer in cases:
        assert isinstance(expr, pl.Expr)
        plan = frame.lazy().select(expr)
        assert plan.collect_schema() == pl.Schema({"s": dtype})
        for value in (eager, frame.select(expr)["s"], plan.collect()["s"],
                      plan.collect(engine="streaming")["s"]):
            assert value.name == "s" and value.dtype == dtype
            assert value.is_null().to_list() == [False, True]
            assert value.to_physical().to_list() == [answer, None]
    for name, source, expected in (
        ("parse", pl.Series("s", ["2024-02-29", None]), tick - 7),
        ("fromseconds", pl.Series("s", [1, None]), 1_000_000_000),
    ):
        expr = getattr(col, name)(unit="ns")
        plan = source.to_frame().lazy().select(expr)
        assert plan.collect_schema() == pl.Schema({"s": dt})
        for result in (getattr(source.pldt, name)(unit="ns"), source.to_frame().select(expr)["s"],
                       plan.collect()["s"], plan.collect(engine="streaming")["s"]):
            assert result.name == "s" and result.dtype == dt
            assert result.to_physical().to_list() == [expected, None]
    assert x.to_physical().to_list() == [tick, None]
    minimum = Pldt([-2**63, None], unit="ns", name="s")
    assert minimum.year.to_list() == [1677, None]
    assert minimum.to_physical().to_list() == [-2**63, None]
    assert x.timedf()["tm_yday"].to_list() == [60, None]
    assert x.isocalendar().to_list()[0] == {"year": 2024, "week": 9, "day": 4}


def check_protocols():
    x = Pldt([0], unit="ns", name="s")
    for factory in (Pldt.now, Pldt.today, Pldt.utcnow):
        result = factory(2)
        assert isinstance(result, Pldt) and len(result) == 2 and result.null_count() == 0
    try:
        pandas_result = x.to_pandas()
    except ModuleNotFoundError as missing:
        assert missing.name == "pyarrow"
    else:
        assert pandas_result.name == "s" and pandas_result.array.asi8.tolist() == [0]
    x.__setstate__(x.__getstate__())
    assert isinstance(x.__reduce__(), tuple)
    assert worker.canonical(pickle.loads(pickle.dumps(x))) == worker.canonical(x)
    from rstimes._pldt.namespaces import _ExprNamespace, _SeriesNamespace
    assert type(x.pldt) is _SeriesNamespace
    assert type(pl.col("s").pldt) is _ExprNamespace
    error = RuntimeError("callback sentinel")

    class Failing:
        def __radd__(self, other):
            raise error

    try:
        x + Failing()
    except RuntimeError as raised:
        assert raised is error
    else:
        raise AssertionError("callback swallowed")
    assert x.to_physical().to_list() == [0]


def literal_calls():
    calls = {}
    for row, _ in bench.inventory():
        if row["id"] in {"_ExprNamespace.add", "_ExprNamespace.to_datetime", "_ExprNamespace.replace"}:
            with patch.object(pl, "lit", wraps=pl.lit) as spy:
                eval(row["expr"], worker.inputs(16))
            values = []
            for call in spy.call_args_list:
                assert call.kwargs == {"dtype": pl.Int64} and len(call.args) == 1
                values.append(call.args[0])
            calls[row["id"]] = values
    return calls


def main():
    if not __debug__:
        raise ValueError("assertions required")
    identity = worker.identity(Path(sys.argv[1]))
    counts = check_surface()
    check_expressions()
    check_protocols()
    results = {}
    groups = Counter()
    for row in bench.scenarios():
        key = row["id"]
        assert key not in results
        try:
            _, output = worker.workload(row)
        except Exception as error:
            error.add_note(key)
            raise
        results[key] = output
        groups[row["group"]] += 1
        if row["stage"] == "schema":
            columns = results[key.replace("-schema-", "-create-")]["columns"]
            assert output["schema"] == [(col["name"], col["dtype"]) for col in columns], key
        if row["stage"] in ("select", "lazy", "streaming"):
            assert output == results[key.replace("-" + row["stage"] + "-", "-create-")], key
    assert len(groups) == 9 and sys._is_gil_enabled() == worker.startup
    print(json.dumps(dict(identity=identity, counts=counts, groups=groups,
                          literals=literal_calls(), outputs=results), indent=2))


if __name__ == "__main__":
    main()
