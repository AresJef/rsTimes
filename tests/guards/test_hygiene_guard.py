"""Exercise the current-tree guard on tiny, untracked workspaces."""
import json
from pathlib import Path
import runpy
import subprocess
import sys

import pytest

pytestmark = [pytest.mark.core, pytest.mark.heavy]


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
        '[workspace]\nmembers=["crates/calendar"]\n[package]\nname="host"\n[lib]\npath="rust/lib.rs"', encoding="utf-8")
    (tmp_path / "crates/calendar/Cargo.toml").write_text('[package]\nname="calendar"\n', encoding="utf-8")
    for lib in ("rust/lib.rs", "crates/calendar/src/lib.rs"):
        (tmp_path / lib).write_text('/* /* #[ignore] */ */ const S: &str = r#"#[ignore]"#;\n'
                                    '#[test] fn independent() { check(); }', encoding="utf-8")
    (tmp_path / ".github/workflows/build.yml").write_text(
        f"jobs:\n  rust:\n    steps:\n      - run: |\n          {COMMAND}\n          {COMMAND} --release\n", encoding="utf-8")
    (tmp_path / "tests/typing/pyright_exceptions.json").write_text(
        json.dumps({"entries": [{"runtime_tests": ["tests/test_calendar.py"]}]}), encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text(
        '[tool.pytest.ini_options]\ntestpaths=["tests"]\naddopts="--strict-markers"\n'
        'markers=["polars","core","pandas","arrow","dateutil","oracle","heavy","free_threaded","narrow_probe"]', encoding="utf-8")
    (tmp_path / "tests/test_calendar.py").write_text("def test_calendar(): check()", encoding="utf-8")
    for name in ("run_release_tests", "verify_wheel", "wheel_smoke", "check_public_docs",
                 "_test_receipt", "verify_rust_tests", "check_test_hygiene", "release_records"):
        source = (TOOLS / f"{name}.py").read_text(encoding="utf-8")
        lines = [line for line in source.splitlines() if "sys.path.insert(0, str(ROOT /" not in line]
        (tmp_path / f"tools/{name}.py").write_text("\n".join(lines), encoding="utf-8")
    return tmp_path


def rules(tree):
    return {row[2] for row in guard["scan"](tree)}


@pytest.mark.parametrize("source,rule", [
    ("def test_true(): assert 1 or check()", "PY02"),
    ("def test_not(): assert not False", "PY02"),
    ("def test_early():\n if True: return None\n assert False", "PY03"),
    ("pytestmark = pytest.mark.skip", "PY03"),
    ("pytestmark = [pytest.mark.core, pytest.mark.xfail]", "PY03"),
    ("pytestmark = (pytest.mark.skip,)", "PY03"),
    ("try: assert 1 == 2\nexcept AssertionError: pass", "PY04"),
    ("try: check()\nexcept (AssertionError, ValueError): ...", "PY04"),
    ("def f():\n try: check()\n except (Exception, KeyError): return None", "PY04"),
    ("fake = Mock(return_value=3)\nassert 3 == fake()", "PY04"),
    ("subprocess.call([sys.executable, '-c', 'raise SystemExit(1)'])", "PY05"),
    ("subprocess.call([sys.executable, '-I', '-B'], timeout=3)", "PY05"),
    ("from tests import test_calendar", "PY06"),
    ("other = Path(__file__).with_name('test_calendar.py')\nrunpy.run_path(other)", "PY06"),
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
    (tree / "tests/test_extra.py").write_text(source, encoding="utf-8")
    assert rules(tree) == {rule}


@pytest.mark.parametrize("source", [
    "def test_inner():\n def helper(): return None\n validate(helper())",
    "pytestmark = [pytest.mark.skip('unsupported')]",
    "try: check()\nexcept AssertionError as exc: validate(exc)",
    "from tests import calendar_data",
    "tool = Path('tools/check.py')\nrunpy.run_path(tool)",
    "assert subprocess.call([sys.executable, '-I', '-B'], timeout=3) == 0",
    "pytest.skip('host unavailable')",
    "if 'RSTIMES_RECORD_FIXED_PANDAS3' in os.environ: raise ValueError()",
    "pytest.skip(result['reason'])",
    "gate = Barrier(3, timeout=10)\ngate.wait()",
    "gate = Barrier(3)\ngate.wait(timeout=1)",
    "@pytest.mark.heavy\ndef test_heavy(): sys.setswitchinterval(0.1)",
    "subprocess.run([sys.executable, '-B', '-I'], timeout=30)",
    "def test_delegate(): validate()",
    "def test_branch():\n if case:\n  assert actual == expected\n  return None\n validate()",
    "try: import pandas\nexcept ModuleNotFoundError as err:\n if err.name != 'pandas': raise",
])
def test_legitimate_cases(tree, source):
    (tree / "tests/test_extra.py").write_text(source, encoding="utf-8")
    assert not rules(tree)


@pytest.mark.parametrize("change", ["", "PYTHON_GIL", "PYTHONPATH", "PYTHONOPTIMIZE", "timeout", "-I", "-E"])
def test_environment_probe(tree, change):
    source = """env = os.environ.copy()
env.pop("PYTHONPATH", None)
env.pop("PYTHON_GIL", None)
env["PYTHONOPTIMIZE"] = "1"
subprocess.run([sys.executable, '-P', '-B', '-s'], env=env, timeout=30)
"""
    if change in ("-I", "-E"):
        source = source.replace("'-s'", f"'-s', '{change}'")
    elif change:
        source = source.replace(change, "other")
    (tree / "tests/test_probe.py").write_text(source, encoding="utf-8")
    assert rules(tree) == ({"PY05"} if change else set())


@pytest.mark.parametrize("target", ["tests/run.rs", "tests/calendar/main.rs", "tests/common/mod.rs"])
@pytest.mark.parametrize("folder", ["", "crates/calendar"])
def test_cargo_targets(tree, target, folder):
    path = tree / folder / target
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    assert rules(tree) == (set() if target.endswith("mod.rs") else {"RST01"})
    manifest = tree / folder / "Cargo.toml"
    source = manifest.read_text(encoding="utf-8").replace("[package]", "[package]\nautotests=false")
    manifest.write_text(source, encoding="utf-8")
    assert not rules(tree)
    manifest.write_text(source + '\n[[test]]\nname="custom"\npath="checks.rs"', encoding="utf-8")
    assert rules(tree) == {"RST01"}


@pytest.mark.parametrize("source,rule", [
    ("#[test] pub(crate) fn empty() {}", "RST03"),
    ("#[test] pub(super) fn empty() { return; }", "RST03"),
    ("#[test] fn empty() { /* none */ return; }", "RST03"),
    ("// #[test] fn fake() {}", "RST01"),
    ('#[test] #[ignore = "deferred"] fn f() { check(); }', "RST02"),
    ("#[test]\nfn f() { /* empty */ }", "RST03"),
])
def test_real_attributes(tree, source, rule):
    (tree / "rust/lib.rs").write_text(source, encoding="utf-8")
    assert rules(tree) == {rule}


@pytest.mark.parametrize("command", ["# " + COMMAND, COMMAND + " --no-run", COMMAND + " -- --list",
                                    COMMAND + " --ignored", "cargo test --workspace --locked --lib"])
@pytest.mark.parametrize("release", [False, True])
def test_rust_workflow_requires_execution(tree, command, release):
    path = tree / ".github/workflows/build.yml"
    lines = path.read_text(encoding="utf-8").splitlines()
    index = -1 if release else -2
    lines[index] = lines[index].replace(COMMAND, command)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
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
    target.write_text(target.read_text(encoding="utf-8").replace(before, after), encoding="utf-8")
    assert rules(tree) == {rule}


def test_result_delegation_and_item_names(tree):
    (tree / "rust/lib.rs").write_text("#[test] pub(crate) fn check() -> Result<(), Error> { verify() }", encoding="utf-8")
    (tree / "tests/test_item_selection.py").touch()
    assert not rules(tree)
    (tree / "tests/test_item_271.py").touch()
    assert rules(tree) == {"PY06"}


def test_all_exception_entries_and_batch_names(tree):
    registry = tree / "tests/typing/pyright_exceptions.json"
    entries = [{"runtime_tests": ["tests/test_calendar.py"]}] * 15
    entries.append({"runtime_tests": ["tools/wheel_smoke.py", "tests/deleted.py"]})
    registry.write_text(json.dumps({"entries": entries}), encoding="utf-8")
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
                      '<testcase/><testcase><skipped/></testcase></testsuite>', encoding="utf-8")
    plugin = receipts["Reports"]()
    plugin.collected = {"mixed.py::test_main[first]": set(), "mixed.py::test_main[other]": set()}
    plugin.passed.add("mixed.py::test_main[first]")
    plugin.skipped = 1
    assert plugin.verify(report, {"mixed.py"}, set())["modules"] == {"mixed.py": 1}
    for target in ("mixed.py::test_main", "mixed.py::test_absent"):
        with pytest.raises(ValueError):
            plugin.verify(report, {"mixed.py"}, {target})


def test_required_group_rejects_xfail_even_when_it_passes(tmp_path):
    report = tmp_path / "mixed.xml"
    report.write_text('<testsuite tests="2" failures="0" errors="0" skipped="1">'
                      '<testcase/><testcase><skipped/></testcase></testsuite>', encoding="utf-8")
    plugin = receipts["Reports"]()
    group = "mixed.py::test_main"
    node = group + "[first]"
    plugin.collected = {node: set(), "mixed.py::test_optional": set()}
    plugin.passed.add(node)
    plugin.skipped = 1
    assert plugin.verify(report, {"mixed.py"}, {group})["required"] == {group: 1}
    plugin.collected[node].add("xfail")
    with pytest.raises(ValueError):
        plugin.verify(report, {"mixed.py"}, {group})


@pytest.mark.parametrize("change", [
    "examples", "definitions", "zero_total", "zero_row", "empty", "duplicate_expected",
    "missing", "extra", "duplicate", "reordered",
])
def test_docs_must_execute_examples(change):
    names = tuple(f"module{i}" for i in range(8))
    rows = [{"file": name + ".pyi", "definitions": 1} for name in names]
    result = {"files": rows, "definitions": len(rows), "examples": 1}
    receipts["check_docs"](result, names)
    if change == "empty":
        names = ()
        rows.clear()
    elif change == "zero_row":
        rows[-1]["definitions"] = 0
    elif change == "duplicate_expected":
        names += names[:1]
        rows.append(rows[0])
    elif change == "missing":
        rows.pop()
    elif change == "extra":
        rows.append({"file": "extra.pyi", "definitions": 1})
    elif change == "duplicate":
        rows.append(rows[0])
    elif change == "reordered":
        rows.reverse()
    elif change == "examples":
        result["examples"] = 0
    result["definitions"] = sum(row["definitions"] for row in rows) + int(change == "definitions")
    if change == "zero_total":
        result["definitions"] = 0
    with pytest.raises(ValueError):
        receipts["check_docs"](result, names)


@pytest.mark.parametrize("missing", ["", "startup", "execution", "cleanup", "kill", "finally",
                                     "wait", "communicate", "unbounded", "infinite", "wrong", "unused"])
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
    mutations = {
        "wait": ("child.poll()", "child.wait()"),
        "communicate": ("child.poll()", "child.communicate()"),
        "unbounded": ("child.wait(timeout=limit)", "child.wait()"),
        "infinite": ("deadline = start + startup", "payload = start + startup\n    deadline = float('inf')"),
        "wrong": ("child.poll()", "other.poll()"),
        "unused": ("now >= deadline", "now >= other"),
    }
    if missing in mutations:
        source = source.replace(*mutations[missing])
    elif missing == "finally":
        source = source.replace("finally:", "except Exception:")
    elif missing:
        source = source.replace(missing, "other")
    (tree / "tests/watchdog.py").write_text(source, encoding="utf-8")
    assert rules(tree) == ({"PY05"} if missing else set())


@pytest.mark.parametrize("passed,failed,ignored,filtered", [(0, 0, 0, 0), (1, 1, 0, 0),
                                                            (1, 0, 1, 0), (1, 0, 0, 1)])
def test_partial_rust_results_are_not_passes(passed, failed, ignored, filtered):
    summary = (f"Running unittests src/lib.rs\ntest result: ok. {passed} passed; {failed} failed; "
               f"{ignored} ignored; 0 measured; {filtered} filtered out")
    with pytest.raises(ValueError):
        rust["counts"](summary)


@pytest.mark.parametrize("probe", ["skip", "xfail", "xpass", "deselected", "missing", "partial", "full"])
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
    script.write_text(source, encoding="utf-8")
    command = """
import runpy, sys, pytest
from pathlib import Path
module = runpy.run_path(sys.argv[1])
reports = module['Reports']()
report = Path('mixed.xml')
module['prepare'](report)
exit_code = pytest.main(['-p', 'no:cacheprovider', '--rootdir=.',
                         '--junitxml', str(report), *sys.argv[2:]], plugins=[reports])
if exit_code:
    raise SystemExit(exit_code)
try:
    reports.verify(report, {'test_mixed.py'}, {'test_mixed.py::test_required'})
except ValueError:
    raise SystemExit(42)
"""
    args = ["test_mixed.py::test_required[1]" if probe == "partial" else "test_mixed.py"]
    if probe == "deselected":
        args.append("--deselect=test_mixed.py::test_required[2]")
    result = subprocess.run([sys.executable, "-I", "-B", "-c", command, TOOLS / "_test_receipt.py", *args],
                            cwd=tmp_path, capture_output=True, text=True, timeout=60, encoding="utf-8")
    assert result.returncode == (0 if probe == "full" else 42), (result.stdout, result.stderr)


def test_invalid_syntax_and_uncovered_target_fail_before_cargo(tree):
    (tree / "tests/test_broken.py").write_text("def broken(", encoding="utf-8")
    result = subprocess.run([sys.executable, "-I", "-B", "-S", tree / "tools/check_test_hygiene.py"],
                            cwd=tree, capture_output=True, timeout=20)
    assert result.returncode == 2 and b"test_broken.py" in result.stderr
    calendar = tree / "tests/calendar"
    calendar.mkdir()
    (calendar / "main.rs").touch()
    manifest = tree / "Cargo.toml"
    manifest.write_text('[workspace]\nmembers=["crates/*"]\n[package]\nname="rstimes"', encoding="utf-8")
    (tree / "crates/calendar/Cargo.toml").write_text('[package]\nname="rstimes-core"', encoding="utf-8")
    (tree / "crates/polars").mkdir()
    (tree / "crates/polars/Cargo.toml").write_text('[package]\nname="rstimes-polars"', encoding="utf-8")
    result = subprocess.run([sys.executable, "-I", "-B", "-S", tree / "tools/verify_rust_tests.py"],
                            cwd=tree, capture_output=True, timeout=20)
    assert result.returncode == 2 and b"main.rs" in result.stderr


@pytest.mark.parametrize("lane", ["fast", "core", "core-polars", "product", "public", "oracle", "arrow"])
def test_release_lane_rejects_partial_selection(tmp_path, lane):
    runner = runpy.run_path(str(TOOLS / "run_release_tests.py"))
    report = tmp_path / "partial.xml"
    receipt = report.with_suffix(".receipt.json")
    plan = runner["selection_for"](lane)
    if lane == "arrow":
        plan[-1] += "[unsliced-Int8-b]"
    else:
        plan.extend(["-k", "only_one"])
    receipt.touch()
    with pytest.raises(SystemExit) as error:
        runner["run_tests"](["--lane", lane, "--junitxml", str(report), *plan])
    assert error.value.code == 2
    assert not receipt.exists()


@pytest.mark.parametrize("partial", [False, True])
def test_parameter_selection_cannot_replace_full_module(tmp_path, partial):
    tests = tmp_path / "tests"
    tests.mkdir()
    (tmp_path / "pyproject.toml").write_text('[tool.pytest.ini_options]\nmarkers=["core"]\n', encoding="utf-8")
    (tests / "test_pair.py").write_text(
        "import pytest\npytestmark = pytest.mark.core\n@pytest.mark.parametrize('x', [1, 2])\n"
        "def test_pair(x): assert 0 < x < 3\n", encoding="utf-8")
    command = """
from pathlib import Path
import runpy, sys
run = runpy.run_path(sys.argv[1])['run_tests']
# Use one synthetic module and group on every ABI, without optional hosts.
def required(lane, free_threaded, pandas):
    return {'tests/test_pair.py'}, {'tests/test_pair.py::test_pair'}

run.__globals__.update(ROOT=Path.cwd(), CORE=['test_pair.py'], required=required)
options = ['--lane', 'core', '--junitxml', 'pair.xml']
if sys.argv[2] == 'partial':
    options.extend(['-q', str(Path.cwd() / 'tests/test_pair.py') + '::test_pair[1]'])
sys.exit(run(options))
"""
    result = subprocess.run([sys.executable, "-I", "-B", "-c", command, TOOLS / "run_release_tests.py",
                             "partial" if partial else "full"], cwd=tmp_path, capture_output=True, timeout=60)
    receipt = tmp_path / "pair.receipt.json"
    assert result.returncode == (2 if partial else 0), (result.stdout, result.stderr)
    if partial:
        assert not receipt.exists()
    else:
        data = json.loads(receipt.read_bytes())
        assert data["passed_cases"] == 2
        assert data["required"] == {"tests/test_pair.py::test_pair": 2}


@pytest.mark.parametrize("lane", ["core", "fast"])
@pytest.mark.parametrize("statement", ["import pandas", "from rstimes import Pldt", "import rstimes.pddt"])
def test_core_rejects_optional_imports_before_collection(tmp_path, monkeypatch, lane, statement):
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_adapter.py").write_text(
        f"import pytest\npytestmark = pytest.mark.core\n{statement}\n", encoding="utf-8"
    )
    select = runpy.run_path(str(TOOLS / "run_release_tests.py"))["selection_for"]
    monkeypatch.setitem(select.__globals__, "ROOT", tmp_path)
    monkeypatch.setitem(select.__globals__, "CORE", ["test_adapter.py"])
    with pytest.raises(ValueError, match="Optional import.*test_adapter"):
        select(lane)
