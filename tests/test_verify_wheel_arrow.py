"""Keep the optional PyArrow lane complete without importing PyArrow."""
import ast
import importlib.util
import subprocess
import sys
import sysconfig
from pathlib import Path
import xml.etree.ElementTree as ET

import pytest

pytestmark = [pytest.mark.core, pytest.mark.heavy]


ROOT = Path(__file__).resolve().parents[1]
MODULES = ("tests.pldt.test_arrow_outputs", "tests.pldt.test_arrow_timestamp_inputs",
           "tests.pldt.test_input_units")


def load_tool(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


verify = load_tool("verify_wheel")


@pytest.mark.parametrize("mode", ["full", "pilot", "sdist", "public"])
def test_arrow_lane_selection(mode):
    rows = load_tool("distribution_manifest").release_matrix()["include"]
    assert len(rows) == 40
    selected = []
    for row in rows:
        python = row["python"]
        position = row["platform"]["id"], python["minor"], python["free_threaded"]
        if verify._should_run_arrow_lane(mode, *position):
            selected.append(position)
    assert selected == ([("linux-x86_64", "3.13", False)] if mode == "full" else [])
    assert not verify._should_run_arrow_lane(mode, "linux-x86_64", "3.13", True)


def test_arrow_requirements_are_isolated():
    arrow = ROOT / "requirements-arrow-test.txt"
    assert "-r requirements-test.txt" in arrow.read_text(encoding="utf-8").splitlines()
    assert verify._expected_arrow_version(arrow) == "26.0.1"
    for path in [ROOT / "pyproject.toml", *ROOT.glob("requirements-*.txt")]:
        if path != arrow:
            text = path.read_text(encoding="utf-8").lower()
            assert "pyarrow" not in text and arrow.name not in text, path


@pytest.mark.parametrize("content", [
    "# pyarrow==1.2.3", "pyarrow>=1", "pyarrow==1.*", "pyarrow==1.2.3\npyarrow==1.2.3",
    "pyarrow==1.2.3\npyarrow==2.0.0",
])
def test_invalid_arrow_pin(tmp_path, content):
    path = tmp_path / "requirements.txt"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(AssertionError):
        verify._expected_arrow_version(path)


def test_arrow_targets_cover_all_optional_tests():
    targets = verify.ARROW_TEST_TARGETS
    assert targets == (
        "tests/pldt/test_arrow_outputs.py",
        "tests/pldt/test_arrow_timestamp_inputs.py",
        "tests/pldt/test_input_units.py::test_owned_integer_ticks_keep_the_validity_used_during_conversion",
    )
    files = set()
    for path in (ROOT / "tests").rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        if "pyarrow" not in source or "importorskip" not in source:
            continue
        for node in ast.walk(ast.parse(source)):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "importorskip" and node.args
                    and isinstance(node.args[0], ast.Constant) and node.args[0].value == "pyarrow"):
                files.add(path.relative_to(ROOT).as_posix())
    assert files == {target.partition("::")[0] for target in targets}


@pytest.fixture
def suite():
    root = ET.Element("testsuites")
    group = ET.SubElement(root, "testsuite", tests="3", failures="0", errors="0", skipped="0")
    for module in MODULES:
        ET.SubElement(group, "testcase", classname=module, name="test_example")
    return root


def check_report(tmp_path, suite):
    path = tmp_path / "arrow-tests.xml"
    ET.ElementTree(suite).write(path)
    return verify._verify_arrow_junit(path)


def test_complete_report(tmp_path, suite):
    assert check_report(tmp_path, suite) == {
        "tests": 3, "passed": 3, "failures": 0, "errors": 0, "skipped": 0,
    }


@pytest.mark.parametrize("key,value", [
    ("tests", "2"), ("tests", "4"), ("skipped", "1"), ("failures", "1"), ("errors", "1"),
])
def test_invalid_counts(tmp_path, suite, key, value):
    suite[0].set(key, value)
    with pytest.raises(AssertionError):
        check_report(tmp_path, suite)


@pytest.mark.parametrize("tag", ["skipped", "failure", "error"])
def test_unreported_case_outcome(tmp_path, suite, tag):
    ET.SubElement(suite[0][0], tag)
    with pytest.raises(AssertionError):
        check_report(tmp_path, suite)


@pytest.mark.parametrize("index", range(3))
def test_missing_module(tmp_path, suite, index):
    suite[0][index].set("classname", "tests.pldt.test_other")
    with pytest.raises(AssertionError):
        check_report(tmp_path, suite)


def test_empty_suite(tmp_path, suite):
    del suite[0][:]
    suite[0].set("tests", "0")
    with pytest.raises(AssertionError):
        check_report(tmp_path, suite)


@pytest.mark.parametrize("mode", ["pilot", "full", "sdist", "public"])
@pytest.mark.parametrize("case,reason", [
    ("old", "expected Python >= 3.13"), ("host", "platform ID differs from host OS"),
    ("unknown", "approved matrix position"), ("abi", "interpreter ABI differs"),
])
def test_invalid_lane_stops_before_evidence(tmp_path, mode, case, reason):
    evidence = tmp_path / "evidence"
    platform = "windows-x86_64" if sys.platform != "win32" else "linux-x86_64"
    minor = f"{sys.version_info.major}.{sys.version_info.minor}"
    free = bool(sysconfig.get_config_var("Py_GIL_DISABLED"))
    command = [sys.executable, "-I", "-B", "-S", verify.__file__, "--mode", mode,
               "--python-minor", "3.12" if case == "old" else minor,
               "--platform-id", "unknown" if case == "unknown" else platform,
               "--evidence", str(evidence)]
    if free != (case == "abi"):
        command.append("--free-threaded")
    result = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert result.returncode != 0 and reason in result.stderr, result.stderr
    assert not evidence.exists()


def test_green_modules_cannot_replace_the_required_arrow_node(tmp_path, suite):
    assert check_report(tmp_path, suite)["passed"] == 3
    reports = verify.receipts.Reports()
    for module in MODULES:
        node = module.replace(".", "/") + ".py::test_example"
        reports.collected[node] = set()
        reports.passed.add(node)
    with pytest.raises(ValueError):
        reports.verify(tmp_path / "arrow-tests.xml", set(), set(verify.ARROW_TEST_TARGETS))
