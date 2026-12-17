"""Run installed-package regression tests, with a separate frozen-oracle lane.

The pandas3 product matrix cannot co-install cytimes3.1.0, which declares
pandas<3. A compatible pandas2.3 lane runs the complete original suite; the
product matrix also runs the independently frozen upstream string corpus.
"""
import argparse
import importlib.metadata
import importlib.util
import os
from pathlib import Path
import sys
import sysconfig


def run_tests(options: list[str]) -> int:
    """Keep actual t execution GIL-free through the entire selected test lane."""
    if not __debug__:
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")
    gil_at_start = sys._is_gil_enabled()
    import pytest
    import rstimes._native as native

    free_threaded = bool(sysconfig.get_config_var("Py_GIL_DISABLED"))
    if native._free_threaded_build() is not free_threaded:
        raise AssertionError()
    if free_threaded and gil_at_start:
        raise AssertionError("GIL enabled before regression imports")
    gil_after_import = sys._is_gil_enabled()
    if free_threaded and gil_after_import:
        raise AssertionError("regression imports enabled the GIL")
    result = pytest.main(options)
    gil_after_work = sys._is_gil_enabled()
    if free_threaded and gil_after_work:
        raise AssertionError("a regression-test path re-enabled the GIL")
    print(f"GIL at start={gil_at_start}, after imports={gil_after_import}, after tests={gil_after_work}")
    return int(result)


def main():
    """Select the explicit test lane and run its complete applicable suite."""
    if not __debug__:
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--with-oracle", action="store_true")
    parser.add_argument("--core", action="store_true")
    parser.add_argument("--junitxml", required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    report = Path(args.junitxml).resolve()
    os.environ.setdefault("RSTIMES_THREAD_CASE_EVIDENCE", str(
        report.parent / (report.stem + "-thread-cases")))
    sys.path.insert(0, str(root / "tests/parser"))
    if args.core and args.with_oracle:
        parser.error("--core cannot be combined with --with-oracle")
    if args.core:
        paths = [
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
        if importlib.util.find_spec("polars") is not None:
            paths.extend(("pldt", "test_review_iso_factory_disambiguation.py"))
        options = ["-q", *(str(root / "tests" / path) for path in paths),
                   "--junitxml", args.junitxml]
        raise SystemExit(run_tests(options))
    options = ["-q", str(root / "tests"), "--junitxml", args.junitxml]
    if args.with_oracle:
        if importlib.metadata.version("cytimes") != "3.1.0":
            raise AssertionError()
    else:
        # These modules import the original implementation. They remain intact
        # and mandatory in the separate, dependency-compatible oracle job.
        oracle_modules = (
            "parser/test_configs.py", "parser/test_scan.py",
            "parser/test_upstream_parse.py", "parser/test_boundaries.py",
            "pydt/test_review_regressions.py", "pydt/test_constructors_calendar.py",
            "pydt/test_arithmetic_state.py", "pydt/test_calendar_adjustment.py",
            "pddt/test_official_conveniences.py",
        )
        options.extend("--ignore=" + str(root / "tests" / path) for path in oracle_modules)
        options.append("--deselect=tests/pydt/test_approved_refactor.py"
                       "::test_weekday_method_matches_datetime_and_official_value")
        options.append("--deselect=tests/pddt/test_calendar.py"
                       "::test_calendar_cache_is_correct_for_shuffled_and_repeated_days")
    raise SystemExit(run_tests(options))


if __name__ == "__main__":
    main()
