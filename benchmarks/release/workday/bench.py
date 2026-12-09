"""Use the retained paired collector with this task's verified public workloads."""
import builtins
import importlib.util
import json
import os
from pathlib import Path
import sys
import sysconfig

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))
from benchmarks.release.workday.verify import verify_result
from benchmarks.release.pldt import adapter

# Child workers inherit the same registered workload as their parent.
if "--inputs" in sys.argv:
    position = sys.argv.index("--inputs")
    os.environ["RSTIMES_REPAIR_INPUTS"] = str(Path(sys.argv[position + 1]).resolve(strict=True))
    del sys.argv[position:position + 2]
if "RSTIMES_REPAIR_INPUTS" in os.environ:
    INPUTS = Path(os.environ["RSTIMES_REPAIR_INPUTS"]).resolve(strict=True)
else:
    filename = ("01e4f50b4fddc425f5c0149508e7c82fa0ce8c97b676ba7be2d6c76ec3ce7f42.json" if sys.version_info[:2] == (3, 13) else
                "26148912288cff58fd807d6aa45a581d89a1f1d7dfb357527113927060482315.json")
    INPUTS = HERE / "report-metadata" / filename
os.environ["RSTIMES_REPAIR_INPUTS"] = str(INPUTS)
assert INPUTS.parent == HERE / "report-metadata"
ROWS = json.loads(INPUTS.read_bytes())["rows"]
PREWARM = frozenset(row["id"] for row in ROWS if row["preparation"] == "same_n_then_cpu20ms")
for module in (adapter, adapter.retained):
    module.GROUP = "pldt-repair"
    module.ROWS = ROWS
    module.INPUTS = INPUTS
    module.PREWARM = PREWARM
adapter.PARALLEL = frozenset(row["id"] for row in ROWS if row["model"] == "polars-parallel-end-to-end-v1")
adapter._PARALLEL_CODE = frozenset("<pldt-72h-" + ident + ">" for ident in adapter.PARALLEL)
scope = None


def evaluate(expression, namespace):
    global scope
    scope = namespace
    return builtins.eval(expression, namespace)


def observe(value, row):
    if sysconfig.get_config_var("Py_GIL_DISABLED"):
        assert not sys._is_gil_enabled(), "Runtime activated the GIL"
    validated = verify_result(value, row, scope)
    output = adapter.canonical(validated)
    # The benchmark's output cutout includes the real container and optional
    # pandas frequency metadata, in addition to the inherited full tick hash.
    if isinstance(output, dict) and output.get("kind") in {"DatetimeIndex", "Series", "DataFrame"}:
        output["container"] = type(value).__name__
        if output["kind"] == "DatetimeIndex":
            output["frequency"] = repr(value.freq)
    return output


adapter.eval = evaluate
adapter.observed = observe
engine = adapter.retained.m.shared
engine.PROGRAMS = (*engine.PROGRAMS, HERE / "verify.py")
adapter.main()
