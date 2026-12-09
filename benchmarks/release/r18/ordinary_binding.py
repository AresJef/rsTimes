"""Frozen ordinary workload binding on the existing paired collector only."""
from pathlib import Path
import importlib.util
import json
import sys

HERE = Path(__file__).resolve().parent
from benchmarks.release.pldt import adapter


def main(group):
    adapter.GROUP = group
    adapter.INPUTS = HERE / (group + "_inputs.json")
    adapter.ROWS = json.loads(adapter.INPUTS.read_text())["rows"]
    adapter.PARALLEL = frozenset(row["id"] for row in adapter.ROWS
                                 if row["model"] == "polars-parallel-end-to-end-v1")
    adapter._PARALLEL_CODE = frozenset("<pldt-72h-" + ident + ">" for ident in adapter.PARALLEL)
    adapter.PREWARM = frozenset(row["id"] for row in adapter.ROWS
                                if group in ("shared", "deltans", "coherent")
                                and not row["api"].startswith("bulk:") and row["id"] != "GN33")
    for name in ("GROUP", "INPUTS", "ROWS", "PREWARM"):
        setattr(adapter.retained, name, getattr(adapter, name))
    adapter.retained.m.shared.PROGRAMS = (*adapter.retained.m.shared.PROGRAMS, Path(__file__))
    adapter.main()
