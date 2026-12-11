"""Exercise the installed native boundary and inline public documentation gate."""

import ast
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
from types import ModuleType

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
        ("default", "_pldt_binary: stub signature"),
        ("default_type", "_pldt_binary: stub signature"),
        ("sentinel", "_pldt_binary.return_only: unexpected ellipsis default"),
        ("binding", "Configs.from_parserinfo: stub binding staticmethod differs from runtime classmethod"),
        ("carrier_member", "_RangeFrequency: native methods missing from stub []; missing from runtime ['imaginary']"),
        ("carrier_class", "missing from native factories: ['_InventedCarrier']"),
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
    elif change == "qualified":
        (package / "probe.py").write_text(
            "from . import _native as ffi\nffi._bool_option(True, 'entry', 'parameter', typo='name')\n"
        )
    elif change in {"default", "default_type", "sentinel"}:
        replacement = {"default": "True", "default_type": "0", "sentinel": "..."}[change]
        original = "return_only: bool = False"
        contents = stub.read_text()
        assert contents.count(original) == 1
        stub.write_text(contents.replace(original, f"return_only: bool = {replacement}"))
    elif change == "binding":
        parser = package / "parser.pyi"
        contents = parser.read_text()
        original = "@classmethod\n    def from_parserinfo("
        assert contents.count(original) == 1
        parser.write_text(contents.replace(original, original.replace("classmethod", "staticmethod")))
    elif change == "carrier_member":
        contents = stub.read_text()
        original = "class _RangeFrequency:"
        assert contents.count(original) == 1
        # Append after the existing class body without displacing its docstring.
        owner = next(node for node in ast.parse(contents).body
                     if isinstance(node, ast.ClassDef) and node.name == "_RangeFrequency")
        lines = contents.splitlines(keepends=True)
        lines.insert(owner.end_lineno, "    def imaginary(self) -> int: ...\n")
        stub.write_text("".join(lines))
    else:
        with stub.open("a") as file:
            file.write("\n@type_check_only\nclass _InventedCarrier: ...\n")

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
def test_public_docs_prefers_stubs_and_checks_inline_annotations(tmp_path, with_stub, monkeypatch):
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
    runtime = ModuleType("rstimes.errors")
    exec(compile(source.read_text(), str(source), "exec"), vars(runtime))
    monkeypatch.setitem(sys.modules, runtime.__name__, runtime)
    (tmp_path / "_native.pyi").write_text("this is invalid Python")
    expected = "errors.py"
    if with_stub:
        (tmp_path / "errors.pyi").write_text(source.read_text())
        source.write_text("def untyped(missing): ...")
        expected = "errors.pyi"
    result = audit(tmp_path, ("errors",))
    assert result["files"] == [{"file": expected, "definitions": 2, "runtime_definitions": 2,
                               "inherited_declarations": 0}]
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


def test_public_docs_rejects_a_deleted_runtime_method(tmp_path):
    import rstimes

    package = tmp_path / "rstimes"
    shutil.copytree(Path(rstimes.__file__).parent, package, ignore=shutil.ignore_patterns("__pycache__"))
    path = package / "pydt.pyi"
    if not path.is_file():
        path = path.with_suffix(".py")
    lines = path.read_text().splitlines(keepends=True)
    owner = next(node for node in ast.parse("".join(lines)).body
                 if isinstance(node, ast.ClassDef) and node.name == "Pydt")
    method = next(node for node in owner.body if isinstance(node, ast.FunctionDef) and node.name == "snap")
    del lines[method.lineno - 1:method.end_lineno]
    path.write_text("".join(lines))
    result = subprocess.run(
        [sys.executable, "-I", "-B", "-c",
         """
from pathlib import Path
import runpy
import sys

tool = runpy.run_path(sys.argv[1])
result = tool["audit_public_docs"](Path(sys.argv[2]), ("pydt",))
print(result["missing"])
raise SystemExit(bool(result["missing"] or result["example_failures"]))
""",
         str(TOOLS / "check_public_docs.py"), str(package)],
        cwd=tmp_path, text=True, capture_output=True, check=False,
    )
    assert result.returncode == 1, result.stderr
    assert f"('{path.name}', 'Pydt.snap', 'public declaration')" in result.stdout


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


def test_generator_check_rejects_version_link_drift(tmp_path, monkeypatch, capsys):
    script = TOOLS / "generate_pldt_stubs.py"
    generator = runpy.run_path(str(script))
    main = generator["main"]
    monkeypatch.setattr(sys, "argv", [str(script), "--check"])
    assert main() == 0
    capsys.readouterr()

    original = (PACKAGE / "pldt.pyi").read_bytes()
    docs_root = generator["DOCS_ROOT"]
    current_link = f"{docs_root}{generator['DOCS_VERSION']}/".encode("utf-8")
    stale_link = f"{docs_root}1.0.0/".encode("utf-8")
    assert current_link in original and current_link != stale_link
    shutil.copyfile(PACKAGE / "pldt.py", tmp_path / "pldt.py")
    shutil.copytree(PACKAGE / "_pldt", tmp_path / "_pldt", ignore=shutil.ignore_patterns("__pycache__"))
    stub = tmp_path / "pldt.pyi"
    stub.write_bytes(original.replace(current_link, stale_link, 1))
    monkeypatch.setitem(main.__globals__, "STUB", stub)

    assert main() != 0
    assert "src/rstimes/pldt.pyi drifted" in capsys.readouterr().err
