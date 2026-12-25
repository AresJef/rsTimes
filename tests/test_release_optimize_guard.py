"""Release gates must reject optimization before performing any release action."""
import ast
from email.message import Message
import importlib
import os
from pathlib import Path
import sys
from textwrap import dedent

import pytest

pytestmark = [pytest.mark.core, pytest.mark.heavy]


TOOLS = Path(__file__).resolve().parents[1] / "tools"
ENTRY_POINTS = {
    "release_candidate": {"validate_ci": 3, "validate_performance": 3,
                          "validate_optional_performance": 2, "verify_bundle": 2},
    "distribution_manifest": {
        "release_matrix": 0, "validate_requirements": 2, "archive_paths": 1,
        "check_wheel": 2, "check_sdist": 2, "matrix_key": 1, "validate_matrix": 1,
        "validate_cargo_versions": 2, "production_files": 0,
    },
    "github_release": {"gh": 0, "api": 1, "verify_remote_files": 4, "verify_release_metadata": 5},
    "verify_wheel": {},
    "check_test_hygiene": {},
    "check_public_docs": {},
    "verify_rust_tests": {},
    "record_fixed_pandas3": {},
    "_test_receipt": {"prepare": 1, "xml_counts": 1, "read": 2, "check_docs": 2},
    "run_release_tests": {"run_tests": 1},
    "wheel_smoke": {},
    "download_public": {"select_position": 3},
    "prepare_polars_ci": {"source_files": 1},
}


@pytest.mark.parametrize("name", ENTRY_POINTS)
def test_no_removable_assertions(name):
    tree = ast.parse((TOOLS / f"{name}.py").read_text(encoding="utf-8"))
    assert not [node.lineno for node in ast.walk(tree) if isinstance(node, ast.Assert)]


@pytest.mark.parametrize("name", ENTRY_POINTS)
def test_optimized_cli_refuses_before_argument_parsing(name, tmp_path):
    from rstimes_test_support.subproc import run_isolated_python

    result = run_isolated_python("-O", TOOLS / f"{name}.py", "--help", cwd=tmp_path)
    assert result.returncode != 0
    assert "RuntimeError: Release checks" in result.stderr
    assert "PYTHONOPTIMIZE" in result.stderr
    assert not list(tmp_path.iterdir())


def test_imported_gates_and_invalid_inputs_under_optimization(tmp_path):
    from rstimes_test_support.subproc import run_env_optimized_python, run_isolated_python

    run_isolated_python("-O", __file__, cwd=tmp_path, check=True)
    run_env_optimized_python(__file__, cwd=tmp_path, check=True)
    assert not list(tmp_path.iterdir())


def _reject_actions(event, args):
    if event in {"subprocess.Popen", "socket.connect", "os.mkdir", "os.remove", "os.rename"}:
        raise AssertionError(f"Unexpected action: {event}")
    if event == "open" and args[2] & (os.O_CREAT | os.O_WRONLY | os.O_RDWR | os.O_TRUNC):
        raise AssertionError(f"Unexpected write: {args[0]}")


def _optimized_checks():
    if __debug__:
        raise RuntimeError("Run this probe under -O")
    sys.path.insert(0, str(TOOLS))
    try:
        modules = {name: importlib.import_module(name) for name in ENTRY_POINTS}
    finally:
        sys.path.pop(0)
    sys.path.insert(0, str(Path(__file__).resolve().parent / "_support"))
    try:
        from rstimes_test_support.packaging import HISTORICAL, complete_performance_receipt
    finally:
        sys.path.pop(0)

    sys.addaudithook(_reject_actions)
    for name, functions in ENTRY_POINTS.items():
        for function, count in {"main": 0, **functions}.items():
            with pytest.raises(RuntimeError, match="Release checks.*-O.*PYTHONOPTIMIZE"):
                getattr(modules[name], function)(*([None] * count))
            print("Rejected", name, function)

    # Exercise the underlying predicates independently of the public guards.
    candidate = modules["release_candidate"]
    manifest = modules["distribution_manifest"]
    smoke = modules["wheel_smoke"]
    if smoke.LICENSES is not manifest.LICENSES:
        raise AssertionError("Smoke must use the manifest's license tuple")
    receipt, cert, historical = complete_performance_receipt()
    candidate.CONTRACT_FILE = Path.cwd() / "missing.json"
    with pytest.raises(AssertionError, match="No active release performance contract frozen"):
        candidate._check_performance(receipt, cert, historical)
    candidate.CONTRACT_FILE = HISTORICAL
    candidate._check_performance(receipt, cert, historical)
    with pytest.raises(AssertionError):
        candidate._check_performance(receipt, {"performance_sha256": "0" * 64}, historical)
    receipt["items"].pop()
    cert["performance_sha256"] = candidate.digest_json(receipt)
    with pytest.raises(AssertionError):
        candidate._check_performance(receipt, cert, historical)
    with pytest.raises(AssertionError):
        manifest._release_matrix("full", b'{"pythons":[]}')
    with pytest.raises(AssertionError, match="cp315-cp315t"):
        manifest._matrix_key("cp315-cp315t-macosx_11_0_arm64", {("cp315", "cp315")}, [])
    with pytest.raises(AssertionError):
        manifest._check_requirements({"dependencies": ["numpy"]}, Message(), {"include": []})
    with pytest.raises(AssertionError, match="LICENSE"):
        smoke._check_licenses([])
    print("Rejected invalid SHA, certificate, matrix, ABI, dependencies and license list")


if __name__ == "__main__":
    _optimized_checks()


@pytest.fixture(params=["publish.yml", "verify-published.yml"])
def workflow_gate(request):
    workflow = TOOLS.parent / ".github/workflows" / request.param
    source = workflow.read_text(encoding="utf-8")
    start = "<<'PYCODE'\n"
    end = "          PYCODE\n"
    assert source.count(start) == source.count(end) == 1
    return dedent(source.split(start, 1)[1].split(end, 1)[0])


def test_workflow_gate_has_no_removable_assertions(workflow_gate):
    tree = ast.parse(workflow_gate)
    assert not [node.lineno for node in ast.walk(tree) if isinstance(node, ast.Assert)]


@pytest.mark.parametrize("mode", ["explicit", "environment"])
def test_workflow_gate_refuses_optimization_before_io(tmp_path, workflow_gate, mode):
    probe = """
import sys

def reject_io(event, args):
    if event == "open" and str(args[0]).endswith("release-manifest.json"):
        raise AssertionError("Unexpected manifest read")
    if event in {"urllib.Request", "socket.connect", "subprocess.Popen"}:
        raise AssertionError("Unexpected release action")

sys.addaudithook(reject_io)
"""
    from rstimes_test_support.subproc import run_env_optimized_python, run_isolated_python

    if mode == "explicit":
        result = run_isolated_python("-O", "-c", probe + workflow_gate, cwd=tmp_path)
    else:
        result = run_env_optimized_python("-c", probe + workflow_gate, cwd=tmp_path)
    assert result.returncode != 0
    error = "RuntimeError: Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE."
    assert result.stderr.rstrip().endswith(error)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("mode", ["explicit", "environment"])
def test_optimized_public_docs_creates_no_evidence(tmp_path, mode):
    from rstimes_test_support.subproc import run_env_optimized_python, run_isolated_python

    evidence = tmp_path / "docs"
    command = (TOOLS / "check_public_docs.py", "--evidence-dir", evidence)
    if mode == "explicit":
        result = run_isolated_python("-O", *command, cwd=tmp_path)
    else:
        result = run_env_optimized_python(*command, cwd=tmp_path)
    assert result.returncode != 0
    assert "RuntimeError" in result.stderr and "PYTHONOPTIMIZE" in result.stderr
    assert not evidence.exists()
