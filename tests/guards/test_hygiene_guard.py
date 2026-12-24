"""Exercise the current-tree guard on tiny, untracked workspaces."""
import json
from pathlib import Path
import runpy
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "tools"
guard = runpy.run_path(str(TOOLS / "check_test_hygiene.py"))
rust = runpy.run_path(str(TOOLS / "verify_rust_tests.py"))
receipts = runpy.run_path(str(TOOLS / "_test_receipt.py"))
COMMAND = "python -I -B -S tools/verify_rust_tests.py --workspace --locked --lib"


@pytest.fixture
def tree(tmp_path):
    for directory in ("rust", "crates/calendar/src", ".github/workflows", "tests/typing", "tools"):
        (tmp_path / directory).mkdir(parents=True)
    (tmp_path / "Cargo.toml").write_text(
        '[workspace]\nmembers=["crates/calendar"]\n[package]\nname="host"\n[lib]\npath="rust/lib.rs"')
    (tmp_path / "crates/calendar/Cargo.toml").write_text('[package]\nname="calendar"\n')
    for lib in ("rust/lib.rs", "crates/calendar/src/lib.rs"):
        (tmp_path / lib).write_text('/* /* #[ignore] */ */ const S: &str = r#"#[ignore]"#;\n'
                                    '#[test] fn independent() { check(); }')
    (tmp_path / ".github/workflows/build.yml").write_text(
        f"jobs:\n  rust:\n    steps:\n      - run: |\n          {COMMAND}\n          {COMMAND} --release\n")
    (tmp_path / "tests/typing/pyright_exceptions.json").write_text(
        json.dumps({"entries": [{"runtime_tests": ["tests/test_calendar.py"]}]}))
    (tmp_path / "pyproject.toml").write_text(
        '[tool.pytest.ini_options]\ntestpaths=["tests"]\naddopts="--strict-markers"\n'
        'markers=["polars","core","pandas","arrow","dateutil","oracle","heavy","free_threaded","narrow_probe"]')
    (tmp_path / "tests/test_calendar.py").write_text("def test_calendar(): check()")
    for name in ("run_release_tests", "verify_wheel", "wheel_smoke", "check_public_docs",
                 "_test_receipt", "verify_rust_tests", "check_test_hygiene", "release_records"):
        source = (TOOLS / f"{name}.py").read_text(encoding="utf-8")
        lines = [line for line in source.splitlines() if "sys.path.insert(0, str(ROOT /" not in line]
        (tmp_path / f"tools/{name}.py").write_text("\n".join(lines), encoding="utf-8")
    return tmp_path


def rules(tree):
    return {row[2] for row in guard["scan"](tree)}


@pytest.mark.parametrize("source,rule", [
    ("def test_nothing(): ...", "PY02"),
    ("def test_empty(): assert True", "PY02"),
    ("def test_echo(): assert result == result", "PY02"),
    ("def test_silent():\n    if absent: return", "PY03"),
    ("pytest.skip('  ')", "PY03"),
    ("from pytest import skip as omit\nomit()", "PY03"),
    ("@pytest.mark.skip\ndef test_deferred(): check()", "PY03"),
    ("from subprocess import run as start\nstart([sys.executable])", "PY05"),
    ("pytest.main(['tests'])", "PY08"),
    ("@pytest.mark.skipif(broken)\ndef test_case(): run()", "PY03"),
    ("try: run()\nexcept Exception: pass", "PY04"),
    ("try: import pandas\nexcept ImportError: pytest.skip('missing')", "PY04"),
    ("Mock(side_effect=lambda value: value)", "PY04"),
    ("fake = Mock(return_value=answer)\nassert fake() == answer", "PY04"),
    ("subprocess.run([sys.executable, '-I','-B'])", "PY05"),
    ("subprocess.run([sys.executable, '-I'], timeout=4)", "PY05"),
    ("subprocess.Popen([sys.executable, '-I', '-B'])", "PY05"),
    ("from test_other import values", "PY06"),
    ("runpy.run_path('test_other.py')", "PY06"),
    ("gate = Barrier(3)\ngate.wait()", "PY07"),
    ("linecache.getline(filename, 2)", "PY07"),
    ("sys.setswitchinterval(1)", "PY07"),
    ("os.environ.get('RSTIMES_RECORD_FIXED_PANDAS3')", "PY07"),
])
def test_untracked_violation(tree, source, rule):
    (tree / "tests/test_extra.py").write_text(source)
    assert rules(tree) == {rule}


@pytest.mark.parametrize("source", [
    "pytest.skip('host unavailable')",
    "if 'RSTIMES_RECORD_FIXED_PANDAS3' in os.environ: raise ValueError()",
    "pytest.skip(result['reason'])",
    "gate = Barrier(3, timeout=10)\ngate.wait()",
    "gate = Barrier(3)\ngate.wait(timeout=1)",
    "@pytest.mark.heavy\ndef test_heavy(): sys.setswitchinterval(0.1)",
    "subprocess.run([sys.executable, '-B', '-I'], timeout=30)",
    "def test_delegate(): validate()",
    "try: import pandas\nexcept ModuleNotFoundError as err:\n if err.name != 'pandas': raise",
])
def test_legitimate_cases(tree, source):
    (tree / "tests/test_extra.py").write_text(source)
    assert not rules(tree)


@pytest.mark.parametrize("change", ["", "PYTHON_GIL", "PYTHONPATH", "PYTHONOPTIMIZE", "timeout", "-I"])
def test_environment_probe(tree, change):
    source = """env = os.environ.copy()
env.pop("PYTHONPATH", None)
env.pop("PYTHON_GIL", None)
env["PYTHONOPTIMIZE"] = "1"
subprocess.run([sys.executable, '-P', '-B', '-s'], env=env, timeout=30)
"""
    if change == "-I":
        source = source.replace("'-s'", "'-s', '-I'")
    elif change:
        source = source.replace(change, "other")
    (tree / "tests/test_probe.py").write_text(source)
    assert rules(tree) == ({"PY05"} if change else set())


@pytest.mark.parametrize("target", ["tests/run.rs", "tests/calendar/main.rs", "tests/common/mod.rs"])
@pytest.mark.parametrize("folder", ["", "crates/calendar"])
def test_cargo_targets(tree, target, folder):
    path = tree / folder / target
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    assert rules(tree) == (set() if target.endswith("mod.rs") else {"RST01"})
    manifest = tree / folder / "Cargo.toml"
    source = manifest.read_text().replace("[package]", "[package]\nautotests=false")
    manifest.write_text(source)
    assert not rules(tree)
    manifest.write_text(source + '\n[[test]]\nname="custom"\npath="checks.rs"')
    assert rules(tree) == {"RST01"}


@pytest.mark.parametrize("source,rule", [
    ("// #[test] fn fake() {}", "RST01"),
    ('#[test] #[ignore = "deferred"] fn f() { check(); }', "RST02"),
    ("#[test]\nfn f() { /* empty */ }", "RST03"),
])
def test_real_attributes(tree, source, rule):
    (tree / "rust/lib.rs").write_text(source)
    assert rules(tree) == {rule}


@pytest.mark.parametrize("command", ["# " + COMMAND, COMMAND + " --no-run", COMMAND + " -- --list",
                                    COMMAND + " --ignored", "cargo test --workspace --locked --lib"])
def test_rust_workflow_requires_execution(tree, command):
    path = tree / ".github/workflows/build.yml"
    path.write_text(path.read_text().replace(COMMAND, command, 1))
    assert rules(tree) == {"RST04"}


@pytest.mark.parametrize("path,before,after,rule", [
    ("pyproject.toml", "arrow", "pyarrow", "PY01"),
    ("tools/run_release_tests.py", "return int(result)", "return 0", "PY08"),
    ("tools/release_records.py", "cases <= skipped", "False", "PY08"),
    ("tools/_test_receipt.py", 'counts["passed_subtests"]', "self.passed_subtests", "PY08"),
    ("tools/run_release_tests.py", "sys._is_gil_enabled()", "False", "PY09"),
    ("tools/wheel_smoke.py", "native.__file__).read_bytes()", "other).read_bytes()", "PY09"),
    ("tools/verify_wheel.py", 'installed["native_sha256"] != native_sha256', "False", "PY09"),
])
def test_lost_evidence(tree, path, before, after, rule):
    target = tree / path
    target.write_text(target.read_text().replace(before, after))
    assert rules(tree) == {rule}


def test_all_exception_entries_and_batch_names(tree):
    registry = tree / "tests/typing/pyright_exceptions.json"
    entries = [{"runtime_tests": ["tests/test_calendar.py"]}] * 15
    entries.append({"runtime_tests": ["tools/wheel_smoke.py", "tests/deleted.py"]})
    registry.write_text(json.dumps({"entries": entries}))
    assert rules(tree) == {"PY08"}
    (tree / "tests/deleted.py").touch()
    (tree / "tests/test_wave_b_s4_calendar.py").touch()
    assert rules(tree) == {"PY06"}


@pytest.mark.parametrize("args", [["--no-run"], ["--", "--list"], ["--ignored"], ["-q"], ["absent"]])
def test_no_partial_rust_runs(tree, args):
    result = subprocess.run([sys.executable, "-I", "-B", "-S", tree / "tools/verify_rust_tests.py", *args],
                            cwd=tree, capture_output=True, timeout=20)
    assert result.returncode == 2 and b"unrecognized arguments" in result.stderr


def test_no_stale_receipt(tmp_path, monkeypatch):
    report = tmp_path / "old.xml"
    receipt = report.with_suffix(".receipt.json")
    for path in (report, receipt):
        path.touch()
    monkeypatch.setenv("PYTEST_ADDOPTS", "--collect-only")
    with pytest.raises(ValueError):
        receipts["prepare"](report)
    assert not report.exists() and not receipt.exists()


def test_required_group_cannot_be_masked_by_another_pass(tmp_path):
    report = tmp_path / "mixed.xml"
    report.write_text('<testsuite tests="2" failures="0" errors="0" skipped="1">'
                      '<testcase/><testcase><skipped/></testcase></testsuite>')
    plugin = receipts["Reports"]()
    plugin.collected = {"mixed.py::test_main": set(), "mixed.py::test_main[other]": set()}
    plugin.passed.add("mixed.py::test_main")
    plugin.skipped = 1
    for target in ("mixed.py::test_main", "mixed.py::test_absent"):
        with pytest.raises(ValueError):
            plugin.verify(report, {"mixed.py"}, {target})


@pytest.mark.parametrize("missing", ["examples", "definitions", "module"])
def test_docs_must_execute_examples(missing):
    names = tuple(f"module{i}" for i in range(7))
    result = {"files": [{"file": name + ".pyi", "definitions": 1} for name in names],
              "definitions": 7, "examples": 1}
    receipts["check_docs"](result, names)
    if missing == "module":
        result["files"][-1]["definitions"] = 0
    else:
        result[missing] = 0
    with pytest.raises(ValueError):
        receipts["check_docs"](result, names)


@pytest.mark.parametrize("missing", ["", "startup", "execution", "cleanup", "kill", "finally"])
def test_supervised_child_requires_deadlines_and_reaping(tree, missing):
    source = """def stop(child, limit):
    child.terminate()
    try:
        child.wait(timeout=limit)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait(timeout=limit)

def run_child(startup, execution, cleanup):
    child = subprocess.Popen([sys.executable, "-I", "-B", "child.py"])
    deadline = start + startup
    try:
        while child.poll() is None:
            if running:
                deadline = now + execution
            if exiting:
                deadline = now + cleanup
            if now >= deadline:
                break
    finally:
        stop(child, cleanup)
"""
    if missing == "finally":
        source = source.replace("finally:", "except Exception:")
    elif missing:
        source = source.replace(missing, "other")
    (tree / "tests/watchdog.py").write_text(source)
    assert rules(tree) == ({"PY05"} if missing else set())


@pytest.mark.parametrize("passed,failed,ignored,filtered", [(0, 0, 0, 0), (1, 1, 0, 0),
                                                            (1, 0, 1, 0), (1, 0, 0, 1)])
def test_partial_rust_results_are_not_passes(passed, failed, ignored, filtered):
    summary = (f"Running unittests src/lib.rs\ntest result: ok. {passed} passed; {failed} failed; "
               f"{ignored} ignored; 0 measured; {filtered} filtered out")
    with pytest.raises(ValueError):
        rust["counts"](summary)


@pytest.mark.parametrize("probe", ["skip", "xfail", "xpass", "deselected", "missing"])
def test_mixed_module_must_execute_every_required_parameter(tmp_path, probe):
    script = tmp_path / "test_mixed.py"
    source = """import pytest
def test_other(): assert 1 + 1 == 2
@pytest.mark.parametrize("n", [1, 2])
def test_required(n):
    if n == 2:
        PROBE
    assert n in (1, 2)
"""
    action = {"skip": "pytest.skip('unavailable')", "xfail": "pytest.xfail('known')"}
    source = source.replace("PROBE", action.get(probe, "check = n"))
    if probe == "xpass":
        source = source.replace("[1, 2]", "[1, pytest.param(2, marks=pytest.mark.xfail(reason='known'))]")
    if probe == "missing":
        source = source.replace("test_required", "test_unrelated")
    script.write_text(source)
    command = """
import runpy, sys, pytest
from pathlib import Path
module = runpy.run_path(sys.argv[1])
reports = module['Reports']()
report = Path('mixed.xml')
module['prepare'](report)
exit_code = pytest.main(['-p', 'no:cacheprovider', '--rootdir=.', 'test_mixed.py',
                         '--junitxml', str(report), *sys.argv[2:]], plugins=[reports])
if exit_code:
    raise SystemExit(exit_code)
try:
    reports.verify(report, {'test_mixed.py'}, {'test_mixed.py::test_required'})
except ValueError:
    raise SystemExit(42)
"""
    args = ["--deselect=test_mixed.py::test_required[2]"] if probe == "deselected" else []
    result = subprocess.run([sys.executable, "-I", "-B", "-c", command, TOOLS / "_test_receipt.py", *args],
                            cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert result.returncode == 42, (result.stdout, result.stderr)


def test_invalid_syntax_and_uncovered_target_fail_before_cargo(tree):
    (tree / "tests/test_broken.py").write_text("def broken(")
    result = subprocess.run([sys.executable, "-I", "-B", "-S", tree / "tools/check_test_hygiene.py"],
                            cwd=tree, capture_output=True, timeout=20)
    assert result.returncode == 2 and b"test_broken.py" in result.stderr
    calendar = tree / "tests/calendar"
    calendar.mkdir()
    (calendar / "main.rs").touch()
    manifest = tree / "Cargo.toml"
    manifest.write_text('[workspace]\nmembers=["crates/*"]\n[package]\nname="rstimes"')
    (tree / "crates/calendar/Cargo.toml").write_text('[package]\nname="rstimes-core"')
    (tree / "crates/polars").mkdir()
    (tree / "crates/polars/Cargo.toml").write_text('[package]\nname="rstimes-polars"')
    result = subprocess.run([sys.executable, "-I", "-B", "-S", tree / "tools/verify_rust_tests.py"],
                            cwd=tree, capture_output=True, timeout=20)
    assert result.returncode == 2 and b"main.rs" in result.stderr
