"""Run installed-package regression tests, with a separate frozen-oracle lane.

The pandas3 product matrix cannot co-install cytimes3.1.0, which declares
pandas<3. A compatible pandas2.3 lane runs the complete original suite; the
product matrix also runs the independently frozen upstream string corpus.
"""
import argparse
import importlib.metadata
import importlib.util
import json
import os
from pathlib import Path
import sys
import sysconfig


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("_test_receipt", ROOT / "tools/_test_receipt.py")
if spec is None or spec.loader is None:
    raise ImportError("Cannot load local test receipt checker")
receipts = importlib.util.module_from_spec(spec)
spec.loader.exec_module(receipts)

LANES = ("fast", "core", "core-polars", "product", "oracle", "public", "arrow")
CORE = [
    "test_optional_dateutil.py", "test_release_matrix.py",
    "test_product_ready_numpy_loader.py",
    "test_product_ready_descriptor_binding.py",
    "test_rewrite_numeric_preparation.py",
    "test_free_threaded_contract.py", "test_thread_case_watchdog.py",
    "parser/test_frozen_parse.py", "parser/test_entrypoints.py",
    "parser/test_behavior_revision.py", "parser/test_object_parse.py",
    "parser/test_numeric_text.py", "parser/test_numeric_text_fast_paths.py",
    "parser/test_numeric_short_decimal_fold_optimization.py", "parser/test_numeric_text_threads.py",
    "parser/test_product_ready_parser.py",
    "parser/test_product_ready_wide_epoch.py",
    "parser/test_product_ready_configs.py",
    "parser/test_product_ready_configs_owners.py",
    "pydt/test_product_ready_pydt.py",
    "pydt/test_product_ready_restore_private_slots.py",
    "pydt/test_product_ready_iso_calendar.py",
    "delta/test_product_ready_delta.py",
    "delta/test_product_ready_completion_comparison.py",
    "delta/test_single_pass_duration_merge.py",
    "delta/test_product_ready_copy.py",
]
ORACLE = (
    "parser/test_configs.py", "parser/test_scan.py",
    "parser/test_upstream_parse.py", "parser/test_boundaries.py",
    "pydt/test_review_regressions.py", "pydt/test_constructors_calendar.py",
    "pydt/test_arithmetic_state.py", "pydt/test_calendar_adjustment.py",
    "pddt/test_official_conveniences.py",
)
COMPARISONS = (
    "tests/pydt/test_approved_refactor.py::test_weekday_method_matches_datetime_and_official_value",
    "tests/pddt/test_calendar.py::test_calendar_cache_is_correct_for_shuffled_and_repeated_days",
)
PUBLIC = (
    "test_optional_dateutil.py", "test_release_pandas_tail.py", "test_astra_relative_live_rules.py",
    "pddt/test_installation.py", "parser/test_from_parserinfo.py", "test_thread_case_watchdog.py",
)


def required(lane: str, free_threaded: bool, pandas: str) -> tuple[set[str], set[str]]:
    """Derive responsibilities before collection, including mixed-module comparisons."""
    modules: set[str] = set()
    groups: set[str] = set()
    if lane == "public":
        return {"tests/" + path for path in PUBLIC}, groups
    if lane == "arrow":
        return modules, set(receipts.ARROW_TEST_TARGETS)
    if lane == "probe":
        return modules, groups
    modules.update("tests/" + path for path in CORE)
    if lane == "fast":
        modules.remove("tests/test_thread_case_watchdog.py")
    if lane in ("core-polars", "product", "oracle"):
        if not (ROOT / "tests/pldt").is_dir():
            raise ValueError("Missing Polars test directory")
        modules.add("tests/test_review_iso_factory_disambiguation.py")
        directory = ROOT / "tests" / "pldt" if lane == "core-polars" else ROOT / "tests"
        modules.update(path.relative_to(ROOT).as_posix() for path in directory.rglob("test_*.py"))
        if lane == "product":
            modules.difference_update("tests/" + path for path in ORACLE)
        if lane == "core-polars":
            # This module exercises pandas sources exclusively.
            modules.discard("tests/pldt/test_special_timezone_source_units.py")
        # Real Arrow modules are mandatory in their dedicated environment.
        modules.difference_update(path for path in receipts.ARROW_TEST_TARGETS if "::" not in path)
    if free_threaded:
        groups.add("tests/test_free_threaded_contract.py::test_core_import_and_work_keep_unforced_gil_disabled")
    if lane in ("product", "oracle"):
        frozen = "tests/delta/test_frozen_registration.py::"
        if sys.version_info >= (3, 14):
            groups.add(frozen + "test_pep590_empty_names_and_offset")
        if free_threaded:
            groups.add(frozen + "test_concurrent_constructor_frames")
            groups.add("tests/test_free_threaded_contract.py::test_complete_import_and_work_keep_unforced_gil_disabled")
        if pandas.startswith("3."):
            groups.add("tests/pddt/test_construction.py::test_default_follows_pandas3")
    if lane == "oracle":
        groups.update(COMPARISONS)
        groups.update("tests/" + path for path in ORACLE)
    return modules, groups


def selection_for(lane: str) -> list[str]:
    """Only this plan may generate a named release receipt."""
    options = ["-q"]
    if lane in ("fast", "core", "core-polars", "public"):
        paths = list(PUBLIC if lane == "public" else CORE)
        if lane == "fast":
            paths.remove("test_thread_case_watchdog.py")
        if lane == "core-polars":
            paths.extend(("pldt", "test_review_iso_factory_disambiguation.py"))
        options.extend(str(ROOT / "tests" / path) for path in paths)
    elif lane == "arrow":
        options.extend(str(ROOT / path) for path in receipts.ARROW_TEST_TARGETS)
    else:
        options.append(str(ROOT / "tests"))
        if lane == "product":
            options.extend("--ignore=" + str(ROOT / "tests" / path) for path in ORACLE)
            options.extend("--deselect=" + node for node in COMPARISONS)
    return options


def run_tests(options: list[str]) -> int:
    """Keep actual t execution GIL-free through the entire selected test lane."""
    if not __debug__:
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")
    gil_at_start = sys._is_gil_enabled()
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument("--lane", default="probe")
    parser.add_argument("--junitxml", type=Path, required=True)
    args, selection = parser.parse_known_args(options)
    report = args.junitxml.resolve()
    receipts.prepare(report)
    probe = args.lane == "probe"
    if not probe:
        if args.lane not in LANES:
            parser.error("Unknown release lane")
        plan = selection_for(args.lane)
        if selection and selection != plan:
            parser.error("Partial selections cannot certify a release lane")
        selection = plan
        sys.path.insert(0, str(ROOT / "tests/parser"))
    if args.lane == "oracle" and importlib.metadata.version("cytimes") != "3.1.0":
        raise ValueError("Expected the frozen cytimes 3.1.0 oracle")
    free_threaded = bool(sysconfig.get_config_var("Py_GIL_DISABLED"))
    pandas = ""
    if args.lane in ("product", "oracle", "public", "arrow"):
        pandas = importlib.metadata.version("pandas")
    modules, groups = required(args.lane, free_threaded, pandas)
    plugin = receipts.Reports(None if probe else selection)
    import pytest
    import rstimes._native as native

    if native._free_threaded_build() is not free_threaded:
        raise AssertionError()
    if free_threaded and gil_at_start:
        raise AssertionError("GIL enabled before regression imports")
    gil_after_import = sys._is_gil_enabled()
    if free_threaded and gil_after_import:
        raise AssertionError("regression imports enabled the GIL")
    result = pytest.main([*selection, "-p", "no:cacheprovider", "--junitxml", str(report)],
                         plugins=[plugin])
    gil_after_work = sys._is_gil_enabled()
    if free_threaded and gil_after_work:
        raise AssertionError("a regression-test path re-enabled the GIL")
    print(f"GIL at start={gil_at_start}, after imports={gil_after_import}, after tests={gil_after_work}")
    if result:
        return int(result)
    data = plugin.verify(report, modules, groups)
    data.update(lane=args.lane, free_threaded=free_threaded, python=sys.implementation.cache_tag,
                gil=[gil_at_start, gil_after_import, gil_after_work])
    if pandas:
        data["pandas"] = pandas
    with report.with_suffix(".receipt.json").open("x", encoding="utf-8") as stream:
        json.dump(data, stream, indent=2)
        stream.write("\n")
    return 0


def main():
    receipts.require_debug()
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    lanes = parser.add_mutually_exclusive_group()
    lanes.add_argument("--lane", choices=LANES,
                       default="product")
    lanes.add_argument("--with-oracle", dest="lane", action="store_const", const="oracle")
    lanes.add_argument("--core", dest="lane", action="store_const", const="core")
    parser.add_argument("--junitxml", type=Path, required=True)
    args = parser.parse_args()
    report = args.junitxml.resolve()
    os.environ.setdefault("RSTIMES_THREAD_CASE_EVIDENCE", str(report.parent / (report.stem + "-thread-cases")))
    options = ["--lane", args.lane, "--junitxml", str(report)]
    raise SystemExit(run_tests(options))


if __name__ == "__main__":
    main()
