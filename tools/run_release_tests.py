"""Run installed-package regression tests, with a separate frozen-oracle lane.

The pandas3 product matrix cannot co-install cytimes3.1.0, which declares
pandas<3. A compatible pandas2.3 lane runs the complete original suite; the
product matrix also runs the independently frozen upstream string corpus.
"""
import argparse
import ast
import importlib.metadata
import importlib.util
import json
import os
from pathlib import Path
import sys
import sysconfig


if __name__ == "__main__" and (not __debug__ or os.environ.get("PYTHONOPTIMIZE")):
    raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("_test_receipt", ROOT / "tools/_test_receipt.py")
if spec is None or spec.loader is None:
    raise ImportError("Cannot load local test receipt checker")
receipts = importlib.util.module_from_spec(spec)
spec.loader.exec_module(receipts)

LANES = ("fast", "core", "core-polars", "product", "oracle", "public", "arrow")
CORE = [
    "delta/test_compact_nanosecond_boundaries.py",
    "delta/test_comparison_roles.py",
    "delta/test_exact_native_adapter_boundaries.py",
    "delta/test_fraction_arithmetic.py",
    "delta/test_frozen_registration.py",
    "delta/test_metadata_and_deepcopy.py",
    "delta/test_nanosecond_operands.py",
    "delta/test_nanosecond_state_bulk.py",
    "delta/test_nanosecond_upgrade.py",
    "delta/test_product_ready_completion_comparison.py",
    "delta/test_product_ready_copy.py",
    "delta/test_single_pass_duration_merge.py",
    "guards/test_ci_workflow_guards.py",
    "guards/test_hygiene_guard.py",
    "guards/test_packaging_and_docs_guards.py",
    "guards/test_typing_and_docs_tooling.py",
    "parser/test_behavior_revision.py",
    "parser/test_calendar_and_clock_overflow.py",
    "parser/test_config_and_numeric_limits.py",
    "parser/test_config_stored_tokens.py",
    "parser/test_decimal_clock.py",
    "parser/test_entrypoints.py",
    "parser/test_epoch_capacity.py",
    "parser/test_epoch_projection.py",
    "parser/test_epoch_unit_arguments.py",
    "parser/test_frozen_parse.py",
    "parser/test_iso_week_and_ordinal.py",
    "parser/test_numeric_objects.py",
    "parser/test_numeric_text.py",
    "parser/test_numeric_text_fast_paths.py",
    "parser/test_numeric_text_precision.py",
    "parser/test_object_parse.py",
    "parser/test_product_ready_configs.py",
    "parser/test_product_ready_configs_owners.py",
    "parser/test_rewrite_epoch_and_year_contract.py",
    "parser/test_scalar_rule_callbacks.py",
    "pydt/test_approved_refactor.py",
    "pydt/test_arithmetic_descriptors.py",
    "pydt/test_calendar_properties.py",
    "pydt/test_clock_construction_optimization.py",
    "pydt/test_current_time_predicates.py",
    "pydt/test_diff_carrier_optimization.py",
    "pydt/test_epoch_diff_replace.py",
    "pydt/test_factory_targets.py",
    "pydt/test_inline_default_token_adapter.py",
    "pydt/test_native_descriptors.py",
    "pydt/test_next14_optimizations.py",
    "pydt/test_product_ready_pydt.py",
    "pydt/test_rewrite_shared_contract.py",
    "pydt/test_timezone_protocols.py",
    "pydt/test_top11_optimization.py",
    "pydt/test_zone_movement.py",
    "test_astra_documentation.py",
    "test_epoch_and_unix_ms.py",
    "test_final_decisions_localization.py",
    "test_final_decisions_parser.py",
    "test_final_decisions_state_bulk.py",
    "test_final_decisions_types.py",
    "test_format_and_seconds.py",
    "test_free_threaded_contract.py",
    "test_important_four_fixes.py",
    "test_iso_epoch_selectors.py",
    "test_opcode_alignment.py",
    "test_optional_dateutil.py",
    "test_product_ready_descriptor_binding.py",
    "test_product_ready_numpy_loader.py",
    "test_public_distribution_gate.py",
    "test_public_error_context.py",
    "test_regional_timezones.py",
    "test_release_baseline_gate.py",
    "test_release_candidate.py",
    "test_release_history_gate.py",
    "test_release_matrix.py",
    "test_release_optimize_guard.py",
    "test_release_records.py",
    "test_remaining_guard_hotpaths.py",
    "test_review_candidate_boundaries.py",
    "test_review_error_values.py",
    "test_review_installed_contracts.py",
    "test_review_iso_factory_disambiguation.py",
    "test_review_simplification_controls.py",
    "test_rewrite_numeric_preparation.py",
    "test_rstimes.py",
    "test_seven_findings.py",
    "test_thread_case_watchdog.py",
    "test_unified_boundaries.py",
    "test_unified_creation.py",
    "test_unified_fields.py",
    "test_unified_parser.py",
    "test_v_errors_contract.py",
    "test_v_parser_clock.py",
    "test_verify_wheel_arrow.py",
]
ORACLE = (
    "parser/test_configs.py", "parser/test_oracle_strings.py", "parser/test_boundaries.py",
    "pydt/test_review_regressions.py", "pydt/test_constructors_calendar.py",
    "pydt/test_arithmetic_state.py", "pydt/test_calendar_adjustment.py",
    "pddt/test_official_conveniences.py",
)
COMPARISONS = (
    "tests/pydt/test_approved_refactor.py::test_weekday_method_matches_datetime_and_official_value",
    "tests/pddt/test_calendar.py::test_calendar_cache_is_correct_for_shuffled_and_repeated_days",
)
PUBLIC = (
    "test_optional_dateutil.py", "test_release_pandas_tail.py",
    "test_relativedelta_import.py::test_cr04_immutable_name_cache_retains_live_field_order",
    "test_relativedelta_import.py::test_cr04_live_weekday_after_numeric_callback_is_rejected",
    "test_relativedelta_import.py::test_cr04_late_numeric_exception_is_the_original_object",
    "pddt/test_installation.py::test_native_unit_and_nat",
    "pddt/test_installation.py::test_existing_modules_still_import_and_run",
    "parser/test_from_parserinfo.py", "test_thread_case_watchdog.py",
)


def core_paths(lane: str) -> list[str]:
    """Check the fixed allowlist before pytest can import a test module."""
    if lane not in ("fast", "core", "core-polars"):
        return CORE
    paths: list[str] = []
    optional = {"pandas", "polars", "pyarrow", "cytimes", "dateutil", "pytz",
                "rstimes.pddt", "rstimes.pldt", "rstimes.Pddt", "rstimes.Pldt"}
    for relative in CORE:
        path = ROOT / "tests" / relative
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        marks: set[str] = set()
        for node in tree.body:
            if isinstance(node, ast.Import):
                imports = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                imports = [node.module or ""]
                if node.module == "rstimes":
                    imports.extend(f"rstimes.{alias.name}" for alias in node.names)
            else:
                imports = []
            if any(name in optional or name.partition(".")[0] in optional for name in imports):
                raise ValueError(f"Optional import in core module {relative}")
            if isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == "pytestmark" for target in node.targets
            ):
                marks = {ast.unparse(mark) for mark in ast.walk(node.value) if isinstance(mark, ast.Attribute)}
        # The unittest suite preserves pytest's native subtest reporting.
        if relative != "parser/test_object_parse.py" and "pytest.mark.core" not in marks:
            raise ValueError(f"Non-core module in core manifest: {relative}")
        if lane != "fast" or "pytest.mark.heavy" not in marks:
            paths.append(relative)
    return paths


class CoreSelection:
    """Filter optional parameters in import-safe mixed modules before setup."""

    def __init__(self, lane: str):
        self.excluded = {"pandas", "dateutil", "oracle", "arrow"}
        if lane != "core-polars":
            self.excluded.add("polars")
        if lane == "fast":
            self.excluded.add("heavy")

    def pytest_collection_modifyitems(self, config, items):
        selected = []
        deselected = []
        for item in items:
            if any(mark.name in self.excluded for mark in item.iter_markers()):
                deselected.append(item)
            else:
                selected.append(item)
        config.hook.pytest_deselected(items=deselected)
        items[:] = selected


def required(lane: str, free_threaded: bool, pandas: str) -> tuple[set[str], set[str]]:
    """Derive responsibilities before collection, including mixed-module comparisons."""
    modules: set[str] = set()
    groups: set[str] = set()
    if lane == "public":
        for path in PUBLIC:
            if "::" in path:
                groups.add("tests/" + path)
            else:
                modules.add("tests/" + path)
        return modules, groups
    if lane == "arrow":
        return modules, set(receipts.ARROW_TEST_TARGETS)
    if lane == "probe":
        return modules, groups
    modules.update("tests/" + path for path in core_paths(lane))
    if lane in ("core-polars", "product", "oracle"):
        if not (ROOT / "tests/pldt").is_dir():
            raise ValueError("Missing Polars test directory")
        directory = ROOT / "tests" / "pldt" if lane == "core-polars" else ROOT / "tests"
        modules.update(path.relative_to(ROOT).as_posix() for path in directory.rglob("test_*.py"))
        if lane == "product":
            modules.difference_update("tests/" + path for path in ORACLE)
        if lane == "core-polars":
            modules.add("tests/test_threaded_host_exports.py")
            # This module exercises pandas sources exclusively.
            modules.discard("tests/pldt/test_special_timezone_source_units.py")
        # Real Arrow modules are mandatory in their dedicated environment.
        modules.difference_update(path for path in receipts.ARROW_TEST_TARGETS if "::" not in path)
    frozen = "tests/delta/test_frozen_registration.py::"
    if sys.version_info >= (3, 14):
        groups.add(frozen + "test_pep590_empty_names_and_offset")
    if free_threaded:
        groups.add("tests/test_free_threaded_contract.py::test_core_import_and_work_keep_unforced_gil_disabled")
        if lane != "fast":
            groups.add(frozen + "test_concurrent_constructor_frames")
    if lane in ("product", "oracle"):
        if free_threaded:
            groups.add("tests/test_free_threaded_contract.py::test_complete_import_and_work_keep_unforced_gil_disabled")
        if pandas.startswith("3."):
            groups.add("tests/pddt/test_construction.py::test_default_follows_pandas3")
    if lane == "oracle":
        groups.update(COMPARISONS)
        groups.update((
            "tests/parser/test_oracle_strings.py::test_scan_matches_approved_behavior",
            "tests/parser/test_oracle_strings.py::test_upstream_datetime_matches_approved_contract",
        ))
        groups.update("tests/" + path for path in ORACLE)
    return modules, groups


def selection_for(lane: str) -> list[str]:
    """Only this plan may generate a named release receipt."""
    options = ["-q"]
    if lane in ("fast", "core", "core-polars", "public"):
        paths: list[str] = list(PUBLIC) if lane == "public" else core_paths(lane)
        if lane == "core-polars":
            paths.extend(("pldt", "test_threaded_host_exports.py"))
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
    if not __debug__ or os.environ.get("PYTHONOPTIMIZE"):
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
    plugins: list[object] = [plugin]
    if args.lane in ("fast", "core", "core-polars"):
        plugins.append(CoreSelection(args.lane))
    result = pytest.main([*selection, "-p", "no:cacheprovider", "--junitxml", str(report)],
                         plugins=plugins)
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
