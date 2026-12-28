"""Cross-check a live pytest session against its own fresh JUnit report."""
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import runpy
import sys

ARROW_TEST_TARGETS = (
    "tests/pldt/test_arrow_outputs.py",
    "tests/pldt/test_arrow_timestamp_inputs.py",
    "tests/pldt/test_input_units.py::test_owned_integer_ticks_keep_the_validity_used_during_conversion",
)


def require_debug() -> None:
    if not __debug__ or os.environ.get("PYTHONOPTIMIZE"):
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")


def prepare(path: Path) -> None:
    require_debug()
    path.with_suffix(".receipt.json").unlink(missing_ok=True)
    path.unlink(missing_ok=True)
    if os.environ.get("PYTEST_ADDOPTS") or os.environ.get("PYTEST_PLUGINS"):
        raise ValueError("External pytest options or plugins are not permitted")
    os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"


def xml_counts(path: Path) -> dict[str, int]:
    require_debug()
    records = runpy.run_path(str(Path(__file__).with_name("release_records.py")))
    return records["pytest_release_counts"](path)


class Reports:
    """Record parameters before deselection and only credit ordinary call passes."""

    def __init__(self, plan: list[str] | None = None):
        self.plan = plan
        self.filtered = False
        self.collected: dict[str, set[str]] = {}
        self.passed: set[str] = set()
        self.skipped = 0
        self.passed_subtests = 0
        self.unexpected: set[str] = set()

    def pytest_configure(self, config):
        # Explicit node ids can narrow parameters before itemcollected ever runs.
        # A local probe can select freely but cannot certify a required group.
        options = config.option
        targets = list(config.args)
        ignored = list(options.ignore or ())
        deselected = list(options.deselect or ())
        self.filtered = bool(options.keyword or options.markexpr or options.collectonly
                             or options.ignore_glob or options.pyargs
                             or any("[" in t.partition("::")[2] for t in targets))
        if self.plan is None:
            self.filtered |= bool(ignored or deselected or any("::" in t for t in targets))
        else:
            self.filtered |= targets != [arg for arg in self.plan if not arg.startswith("-")]
            self.filtered |= ignored != [arg.split("=", 1)[1] for arg in self.plan if arg.startswith("--ignore=")]
            self.filtered |= deselected != [arg.split("=", 1)[1] for arg in self.plan if arg.startswith("--deselect=")]

    def pytest_itemcollected(self, item):
        self.collected[item.nodeid] = {mark.name for mark in item.iter_markers()}

    def pytest_collectreport(self, report):
        if report.skipped:
            self.skipped += 1

    def pytest_runtest_logreport(self, report):
        if report.skipped:
            self.skipped += 1
        if report.failed or hasattr(report, "wasxfail"):
            self.unexpected.add(report.nodeid)
        elif report.when == "call" and report.passed:
            # pytest 9's SubtestReport carries context and shares its parent's nodeid.
            if hasattr(report, "context"):
                self.passed_subtests += 1
            else:
                self.passed.add(report.nodeid)

    def verify(self, path: Path, modules: set[str], groups: set[str]) -> dict:
        require_debug()
        if self.filtered and (self.plan is not None or modules or groups):
            raise ValueError("Filtered pytest configuration cannot certify mandatory tests")
        counts = xml_counts(path)
        if (self.unexpected or counts["passed_cases"] != len(self.passed)
                or counts["passed_subtests"] != self.passed_subtests
                or counts["skipped"] != self.skipped):
            raise ValueError((counts, len(self.passed), self.passed_subtests, self.skipped, self.unexpected))
        by_module = Counter(node.partition("::")[0] for node in self.passed)
        missing = modules.difference(by_module)
        if missing:
            raise ValueError(f"No passing tests for {sorted(missing)}")
        required = {}
        for group in sorted(groups):
            nodes = {node for node in self.collected if node == group
                     or node.startswith((group + "[", group + "::"))}
            if any("xfail" in self.collected[node] for node in nodes):
                raise ValueError(f"Unexpected xfail marker on {group}")
            if not nodes or not nodes.issubset(self.passed):
                raise ValueError(f"Missing required passes for {group}: {sorted(nodes - self.passed)[:5]}")
            required[group] = len(nodes)
        return {**counts, "modules": dict(sorted(by_module.items())), "required": required,
                "xml_sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def read(path: Path, lane: str) -> dict:
    require_debug()
    receipt = json.loads(path.with_suffix(".receipt.json").read_bytes())
    if (receipt["lane"] != lane or receipt["python"] != sys.implementation.cache_tag
            or receipt["xml_sha256"] != hashlib.sha256(path.read_bytes()).hexdigest()
            or any(receipt[key] != value for key, value in xml_counts(path).items())
            or any(count <= 0 for count in receipt["modules"].values())
            or sum(receipt["modules"].values()) != receipt["passed_cases"]
            or any(count <= 0 for count in receipt["required"].values())
            or receipt["gil"] != [not receipt["free_threaded"]] * 3):
        raise ValueError(f"Inconsistent test receipt for {path}")
    return receipt


def check_docs(result: dict, modules: tuple[str, ...]) -> None:
    require_debug()
    rows = result["files"]
    covered = tuple(Path(row["file"]).stem for row in rows)
    if (not modules or len(set(modules)) != len(modules) or covered != modules
            or any(row["definitions"] <= 0 for row in rows)
            or result["definitions"] != sum(row["definitions"] for row in rows)
            or result["examples"] <= 0):
        raise ValueError("Expected public definitions in every module and executed doctest examples")


def main() -> None:
    require_debug()
    if len(sys.argv) != 3:
        raise SystemExit("usage: _test_receipt.py REPORT.xml LANE")
    print(json.dumps(read(Path(sys.argv[1]), sys.argv[2])))


if __name__ == "__main__":
    main()
