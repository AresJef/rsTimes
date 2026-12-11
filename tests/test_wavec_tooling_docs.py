"""Exercise the installed native boundary and inline public documentation gate."""

import ast
from pathlib import Path
import runpy
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "src/rstimes"
TOOLS = ROOT / "tools"


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ("missing", "native functions missing from _native.pyi: ['_free_threaded_build']"),
        ("arity", "_free_threaded_build: stub signature (extra) differs from runtime ()"),
        ("call", "probe.py:2: _integer_arg: missing a required argument"),
        ("qualified", "probe.py:2: _bool_option: got an unexpected keyword argument 'typo'"),
    ],
)
def test_native_signature_rejects_drift(tmp_path, change, message):
    package = tmp_path / "rstimes"
    shutil.copytree(PACKAGE, package, ignore=shutil.ignore_patterns("__pycache__"))
    stub = package / "_native.pyi"
    if change == "missing":
        text = stub.read_text()
        definition = next(node for node in ast.parse(text).body if isinstance(node, ast.FunctionDef)
                          and node.name == "_free_threaded_build")
        lines = text.splitlines(keepends=True)
        del lines[definition.lineno - 1:definition.end_lineno]
        stub.write_text("".join(lines))
    elif change == "arity":
        stub.write_text(stub.read_text().replace(
            "def _free_threaded_build()", "def _free_threaded_build(extra: object)"))
    elif change == "call":
        (package / "probe.py").write_text("from ._native import _integer_arg as integer\ninteger(1)\n")
    else:
        (package / "probe.py").write_text(
            "from . import _native as ffi\nffi._bool_option(True, 'entry', 'parameter', typo='name')\n"
        )

    result = subprocess.run(
        [sys.executable, "-I", "-B", "-c",
         """
from pathlib import Path
import runpy
import sys
import rstimes._native as native

tool = runpy.run_path(sys.argv[1])
tool["check_native"](Path(sys.argv[2]), native)
""",
         str(TOOLS / "check_typing.py"), str(package)],
        cwd=tmp_path, text=True, capture_output=True, check=False,
    )
    assert result.returncode != 0
    assert message in result.stderr, result.stderr


@pytest.mark.parametrize("with_stub", [False, True])
def test_public_docs_prefers_stubs_and_checks_inline_annotations(tmp_path, with_stub):
    audit = runpy.run_path(str(TOOLS / "check_public_docs.py"))["audit_public_docs"]
    source = tmp_path / "errors.py"
    source.write_text(
        '''def public(value: int, /, *items: int, extra: int = 0, **named: int) -> int:
    """Run an inline example.

    >>> 1 + 1
    2
    """
    def helper(untyped):
        pass
    return value

def _private(untyped):
    pass

class Public:
    """Public class."""

    def __private_impl__(self, untyped):
        pass
'''
    )
    (tmp_path / "_native.pyi").write_text("this is invalid Python")
    expected = "errors.py"
    if with_stub:
        (tmp_path / "errors.pyi").write_text(source.read_text())
        source.write_text("def untyped(missing): ...")
        expected = "errors.pyi"
    result = audit(tmp_path, ("errors",))
    assert result["files"] == [{"file": expected, "definitions": 2}]
    assert result["missing"] == []
    assert result["examples"] == 1
    assert result["example_failures"] == 0

    path = tmp_path / expected
    path.write_text(path.read_text().replace("*items: int", "*items")
                    .replace("**named: int", "**named").replace(" -> int:", ":")
                    .replace("    2\n", "    3\n").replace('"""Public class."""', "pass"))
    result = audit(tmp_path, ("errors",))
    assert (expected, "public", "items") in result["missing"]
    assert (expected, "public", "named") in result["missing"]
    assert (expected, "public", "return annotation") in result["missing"]
    assert (expected, "Public", "docstring") in result["missing"]
    assert result["example_failures"] == 1


def test_generator_reads_runtime_docstrings():
    generator = runpy.run_path(str(TOOLS / "generate_pldt_stubs.py"))
    modules = generator["runtime_modules"]()
    baseline = generator["render_stub"](modules)
    marker = "Synthetic runtime-only docstring change."
    source = PACKAGE / "pldt.py"
    tree = modules[source]
    owner = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "Pldt")
    method = next(node for node in owner.body if isinstance(node, ast.FunctionDef) and node.name == "tz_convert")
    doc = method.body[0]
    assert isinstance(doc, ast.Expr) and isinstance(doc.value, ast.Constant)
    text = doc.value.value
    doc.value.value = text.replace(text.splitlines()[0], marker, 1)
    generated = generator["render_stub"](modules)
    assert marker not in baseline
    assert generated.count(marker) == 3


    namespace_path = PACKAGE / "_pldt/namespaces.py"
    expr = next(node for node in modules[namespace_path].body
                if isinstance(node, ast.ClassDef) and node.name == "_ExprNamespace")
    factory = next(node for node in expr.body if isinstance(node, ast.FunctionDef) and node.name == "fromisoformat")
    doc = factory.body[0]
    assert isinstance(doc, ast.Expr) and isinstance(doc.value, ast.Constant)
    doc.value.value = doc.value.value.replace("Use an IANA name", "Synthetic Expr target rule", 1)
    assert generator["render_stub"](modules).count("Synthetic Expr target rule") == 1
