"""Task workloads using the existing release paired collector and statistics."""

import builtins
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))
from benchmarks.release.pldt import adapter
from benchmarks.release.workday import verify

INPUT = HERE / "scenarios.json"
ROWS = json.loads(INPUT.read_bytes())["rows"]
PARALLEL = frozenset(r["id"] for r in ROWS if r["model"] == "polars-parallel-end-to-end-v1")
PREWARM = frozenset(r["id"] for r in ROWS if r["preparation"] == "same_n_then_cpu20ms")
for module in (adapter, adapter.retained):
    module.GROUP = "pldt-review-optimization"
    module.INPUTS = INPUT
    module.ROWS = ROWS
    module.PREWARM = PREWARM
adapter.PARALLEL = PARALLEL
adapter._PARALLEL_CODE = frozenset("<pldt-72h-" + name + ">" for name in PARALLEL)
scope = None


def evaluate(expression, namespace):
    global scope
    scope = namespace
    return builtins.eval(expression, namespace)


def observe(value, row):
    expected = row["expected"]
    pl, pd = (scope[key] for key in ("pl", "pd"))
    name = type(value).__name__
    assert name == expected["container"], (row["id"], name)
    if "ticks_expression" in expected:
        series = value[expected["name"]] if type(value) is pl.DataFrame else value
        if isinstance(series, pl.Series):
            assert series.dtype == pl.Datetime(expected["unit"], expected.get("zone"))
            ticks = series.to_physical().to_list()
        else:
            assert isinstance(series, pd.DatetimeIndex) and series.unit == expected["unit"]
            assert series.tz is None if expected.get("zone") is None else str(series.tz) == expected["zone"]
            ticks = [None if tick == -(2**63) else tick for tick in series.asi8.tolist()]
        assert series.name == expected["name"]
        assert ticks == builtins.eval(expected["ticks_expression"], scope), row["id"]
    else:
        verify.verify_result(value, row, scope)
    if "recipe_value" in expected:
        assert value.recipe_value == expected["recipe_value"]
    output = adapter.canonical(value)
    return {**output, "container": name}


adapter.eval = evaluate
adapter.observed = observe
engine = adapter.retained.m.shared
engine.PROGRAMS = (*engine.PROGRAMS, Path(verify.__file__))
adapter.main()
