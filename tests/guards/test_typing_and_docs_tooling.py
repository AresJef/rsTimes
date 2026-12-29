"""Exercise the installed native boundary and inline public documentation gate."""

import ast
from datetime import date, datetime
import hashlib
import inspect
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tokenize
from types import (BuiltinFunctionType, MethodDescriptorType, ModuleType, SimpleNamespace,
                   WrapperDescriptorType)

import pytest
from rstimes_test_support.subproc import run_env_optimized_python, run_isolated_python

pytestmark = [pytest.mark.core, pytest.mark.heavy]


ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "src/rstimes"
TOOLS = ROOT / "tools"


def _without_signatures(monkeypatch, hidden):
    """Hide signature metadata on real descriptors without changing their types."""
    tool = runpy.run_path(str(TOOLS / "check_typing.py"))
    namespace = tool["check_native"].__globals__
    signature = inspect.signature

    def read_attribute(value, name, *default):
        if name == "__text_signature__":
            if hidden(value):
                return None
        return getattr(value, name, *default)

    def read_signature(value, **kwargs):
        if hidden(value):
            raise ValueError("no signature found for builtin")
        return signature(value, **kwargs)

    monkeypatch.setitem(namespace, "getattr", read_attribute)
    local_inspect = ModuleType("inspect")
    vars(local_inspect).update(vars(inspect), signature=read_signature)
    monkeypatch.setitem(namespace, "inspect", local_inspect)
    return tool


@pytest.mark.parametrize("old_host", [False, True])
def test_typing_rejects_python_312_before_setup(monkeypatch, tmp_path, capsys, old_host):
    main = runpy.run_path(str(TOOLS / "check_typing.py"))["main"]
    output = tmp_path / "evidence"
    argv = ["check_typing.py", "--full", "--evidence-dir", str(output)]
    if not old_host:
        argv.extend(["--python-version", "3.12"])
    host = SimpleNamespace(version_info=(3, 12) if old_host else sys.version_info, argv=argv)
    monkeypatch.setitem(main.__globals__, "sys", host)
    monkeypatch.setattr(sys, "argv", argv)

    def unexpected(*args, **kwargs):
        pytest.fail("unexpected subprocess or directory creation")

    monkeypatch.setattr(subprocess, "run", unexpected)
    monkeypatch.setattr(subprocess, "check_output", unexpected)
    monkeypatch.setattr(Path, "mkdir", unexpected)
    with pytest.raises(SystemExit) as error:
        main()
    if old_host:
        assert "requires Python >= 3.13" in str(error.value)
    else:
        assert error.value.code == 2
        assert "invalid choice" in capsys.readouterr().err
    assert not output.exists()


@pytest.mark.parametrize("text", [None, "(year, month, day)"])
def test_native_datetime_constructor_signature(tmp_path, monkeypatch, text):
    import rstimes._native as native

    tool = runpy.run_path(str(TOOLS / "check_typing.py"))
    namespace = tool["check_native"].__globals__
    checked = []
    runtime_signature = tool["_runtime_signature"]

    def read_attribute(value, name, *default):
        if value is datetime and name == "__text_signature__":
            return text
        return getattr(value, name, *default)

    def signature(location, value):
        if value is datetime or value is native._PydtBase:
            checked.append(value)
            return inspect.signature(lambda year, month, day: None)
        return runtime_signature(location, value)

    monkeypatch.setitem(namespace, "getattr", read_attribute)
    monkeypatch.setitem(namespace, "_runtime_signature", signature)
    check = tool["check_native"]
    report = check(PACKAGE, native)
    assert checked == ([native._PydtBase, datetime, native._PydtBase] if text else [])
    assert report["classes"]["_PydtBase"]["inherited_or_generated_slots"] == 7
    assert report["classes"]["Delta"]["inherited_or_generated_slots"] == 4

    package = tmp_path / "rstimes"
    shutil.copytree(PACKAGE, package)
    (package / "probe.py").write_text("from ._native import _integer_arg\n_integer_arg(1)\n", encoding="utf-8")
    with pytest.raises(ValueError, match="probe.py:2: _integer_arg: missing a required argument"):
        check(package, native)


@pytest.mark.parametrize(("bases", "body", "error"), [
    ("(datetime)", "...", None),
    ("(datetime)", "pass", None),
    ("(datetime)", '"""Native datetime base."""\n    ...', None),
    ("(datetime)", "quarter: int\n    ...", "quarter: int"),
    ("(datetime)", "quarter = ...", "quarter ="),
    ("(datetime)", "def snap(self): ...", "def snap"),
    ("(datetime)", "async def snap(self): ...", "async def snap"),
    ("(datetime)", "class Nested: ...", "class Nested"),
    ("", "...", "must inherit only datetime"),
    ("(datetime, object)", "...", "must inherit only datetime"),
])
def test_native_pydt_base_is_an_empty_datetime_stub(tmp_path, bases, body, error):
    import rstimes._native as native

    package = tmp_path / "rstimes"
    shutil.copytree(PACKAGE, package, ignore=shutil.ignore_patterns("__pycache__"))
    stub = package / "_native.pyi"
    source = stub.read_text(encoding="utf-8")
    original = "class _PydtBase(datetime):\n    ..."
    assert source.count(original) == 1
    stub.write_text(source.replace(original, f"class _PydtBase{bases}:\n    {body}"), encoding="utf-8")
    check = runpy.run_path(str(TOOLS / "check_typing.py"))["check_native"]
    if error is None:
        check(package, native)
    else:
        with pytest.raises(ValueError, match=f"_PydtBase.*{error}"):
            check(package, native)


@pytest.mark.parametrize("params", ["self", "self, other", "self, other, /, *args"])
def test_native_checks_each_delta_binary_overload(params):
    import rstimes._native as native

    tool = runpy.run_path(str(TOOLS / "check_typing.py"))
    tree = ast.parse((PACKAGE / "delta.pyi").read_text(encoding="utf-8"))
    owner = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "Delta")
    overloads = [node for node in owner.body if isinstance(node, ast.FunctionDef) and node.name == "__add__"]
    assert len(overloads) > 1
    overloads[-1].args = ast.parse(f"def f({params}): ...").body[0].args
    with pytest.raises(ValueError, match="Delta.__add__: stub signature .* differs from runtime"):
        tool["_check_native_class"]("Delta", native.Delta, owner)


def test_native_requires_delta_signature_from_313(monkeypatch):
    import rstimes._native as native

    tool = _without_signatures(monkeypatch, lambda obj: obj is native.Delta.__add__)
    with pytest.raises(ValueError, match="Delta.__add__: no usable runtime signature"):
        tool["check_native"](PACKAGE, native)


def test_native_rejects_unrelated_binary_descriptor(monkeypatch):
    tool = _without_signatures(monkeypatch, lambda obj: isinstance(obj, MethodDescriptorType))
    cls = type("Delta", (), {"__add__": str.join})
    declaration = ast.parse("class Delta:\n    def __add__(self, other, /): ...").body[0]
    with pytest.raises(ValueError, match="Delta.__add__: no usable runtime signature"):
        tool["_check_native_class"]("Delta", cls, declaration)


@pytest.mark.parametrize("method, args", [
    ("__add__", "self"), ("__neg__", "self, other"), ("__add__", "self, *args"),
    ("__add__", "self, other=None"), ("__add__", "self, *, other"),
    ("__add__", "self, other, **kwargs"), ("__invert__", "self, other"),
])
def test_native_rejects_invalid_slot_stub(method, args):
    tool = runpy.run_path(str(TOOLS / "check_typing.py"))
    cls = type("Example", (), {method: getattr(int, method)})
    declaration = ast.parse(f"class Example:\n    def {method}({args}): ...").body[0]
    with pytest.raises(ValueError, match=f"Example.{method}: stub signature .* differs from runtime"):
        tool["_check_native_class"]("Example", cls, declaration)


@pytest.mark.parametrize("hidden", [(int.__lt__,), (object.__lt__,), (int.__lt__, object.__lt__)])
def test_native_rejects_missing_slot_signatures(monkeypatch, hidden):
    tool = _without_signatures(monkeypatch, lambda obj: obj in hidden)
    with pytest.raises(ValueError, match="no usable runtime signature"):
        tool["_slot_matches_base"]("Example.__lt__", int.__lt__, object, "__lt__")


@pytest.mark.parametrize("descriptor, location", [
    (MethodDescriptorType, "Configs"),
    (BuiltinFunctionType, "_"),
    (WrapperDescriptorType, r"(Configs|Delta)\."),
])
def test_native_requires_runtime_signature(monkeypatch, descriptor, location):
    import rstimes._native as native

    tool = _without_signatures(monkeypatch, lambda obj: isinstance(obj, descriptor))
    with pytest.raises(ValueError, match=rf"{location}.*: no usable runtime signature"):
        tool["check_native"](PACKAGE, native)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ("missing", "native functions missing from _native.pyi: ['_free_threaded_build']"),
        ("arity", "_free_threaded_build: stub signature (extra) differs from runtime ()"),
        ("call", "probe.py:2: _integer_arg: missing a required argument"),
        ("qualified", "probe.py:2: _bool_option: got an unexpected keyword argument 'typo'"),
        ("default", "_pldt_operand_column: stub signature"),
        ("default_type", "_pldt_operand_column: stub signature"),
        ("sentinel", "_pldt_operand_column.named: unexpected ellipsis default"),
        ("binding", "Configs.from_parserinfo: stub binding staticmethod differs from runtime classmethod"),
        ("carrier_member", "_RangeFrequency: native methods missing from stub []; missing from runtime ['imaginary']"),
        ("fixed_metadata_scale", "_RangeFrequency: native properties missing from stub ['fixed_metadata_scale']"),
        ("calendar_metadata", "_RangeFrequency: native properties missing from stub ['calendar_metadata']"),
        ("with_inferred_precision", "_RangeFrequency: native methods missing from stub ['with_inferred_precision']"),
        ("*args", "probe.py:2: _integer_arg: cannot statically bind starred arguments"),
        ("*(1, 'x', 'y')", "probe.py:2: _integer_arg: cannot statically bind starred arguments"),
        ("carrier_class", "missing from native factories: ['_InventedCarrier']"),
    ],
)
def test_native_signature_rejects_drift(tmp_path, change, message):
    package = tmp_path / "rstimes"
    shutil.copytree(PACKAGE, package, ignore=shutil.ignore_patterns("__pycache__"))
    stub = package / "_native.pyi"
    if change == "missing":
        text = stub.read_text(encoding="utf-8")
        definition = next(node for node in ast.parse(text).body if isinstance(node, ast.FunctionDef)
                          and node.name == "_free_threaded_build")
        lines = text.splitlines(keepends=True)
        del lines[definition.lineno - 1:definition.end_lineno]
        stub.write_text("".join(lines), encoding="utf-8")
    elif change == "arity":
        stub.write_text(stub.read_text(encoding="utf-8").replace(
            "def _free_threaded_build()", "def _free_threaded_build(extra: object)"), encoding="utf-8")
    elif change.startswith("*"):
        (package / "probe.py").write_text(f"from . import _native\n_native._integer_arg({change})\n", encoding="utf-8")
    elif change == "call":
        (package / "probe.py").write_text("from ._native import _integer_arg as integer\ninteger(1)\n", encoding="utf-8")
    elif change == "qualified":
        (package / "probe.py").write_text(
            "from . import _native as ffi\nffi._bool_option(True, 'entry', 'parameter', typo='name')\n",
            encoding="utf-8",
        )
    elif change in {"default", "default_type", "sentinel"}:
        replacement = {"default": "True", "default_type": "0", "sentinel": "..."}[change]
        original = "named: bool = False"
        contents = stub.read_text(encoding="utf-8")
        assert contents.count(original) == 1
        stub.write_text(contents.replace(original, f"named: bool = {replacement}"), encoding="utf-8")
    elif change == "binding":
        parser = package / "parser.pyi"
        contents = parser.read_text(encoding="utf-8")
        original = "@classmethod\n    def from_parserinfo("
        assert contents.count(original) == 1
        parser.write_text(contents.replace(original, original.replace("classmethod", "staticmethod")), encoding="utf-8")
    elif change in {"carrier_member", "fixed_metadata_scale", "calendar_metadata", "with_inferred_precision"}:
        contents = stub.read_text(encoding="utf-8")
        original = "class _RangeFrequency:"
        assert contents.count(original) == 1
        owner = next(node for node in ast.parse(contents).body
                     if isinstance(node, ast.ClassDef) and node.name == "_RangeFrequency")
        lines = contents.splitlines(keepends=True)
        if change == "carrier_member":
            lines.insert(owner.end_lineno, "    def imaginary(self) -> int: ...\n")
        else:
            member = next(node for node in owner.body if isinstance(node, ast.FunctionDef) and node.name == change)
            first = min([member.lineno] + [d.lineno for d in member.decorator_list])
            del lines[first - 1:member.end_lineno]
        stub.write_text("".join(lines), encoding="utf-8")
    else:
        with stub.open("a", encoding="utf-8") as file:
            file.write("\n@type_check_only\nclass _InventedCarrier: ...\n")

    result = run_isolated_python("-c", """
from pathlib import Path
import runpy
import sys
import rstimes._native as native

tool = runpy.run_path(sys.argv[1])
tool["check_native"](Path(sys.argv[2]), native)
""", str(TOOLS / "check_typing.py"), str(package), cwd=tmp_path)
    assert result.returncode != 0
    assert message in result.stderr, result.stderr


@pytest.mark.parametrize("with_stub", [False, True])
def test_public_docs_rejects_errors_stub_and_checks_inline_annotations(tmp_path, with_stub, monkeypatch):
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
''',
        encoding="utf-8",
    )
    runtime = ModuleType("rstimes.errors")
    exec(compile(source.read_text(encoding="utf-8"), str(source), "exec"), vars(runtime))
    monkeypatch.setitem(sys.modules, runtime.__name__, runtime)
    (tmp_path / "_native.pyi").write_text("this is invalid Python", encoding="utf-8")
    expected = "errors.py"
    if with_stub:
        (tmp_path / "errors.pyi").write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
        with pytest.raises(ValueError, match="errors.pyi"):
            audit(tmp_path, ("errors",))
        return
    result = audit(tmp_path, ("errors",))
    assert result["files"] == [{"file": expected, "definitions": 2, "runtime_definitions": 2,
                               "inherited_declarations": 0}]
    assert result["missing"] == []
    assert result["examples"] == 1
    assert result["example_failures"] == 0

    path = tmp_path / expected
    path.write_text(path.read_text(encoding="utf-8").replace("*items: int", "*items")
                    .replace("**named: int", "**named").replace(" -> int:", ":")
                    .replace("    2\n", "    3\n").replace('"""Public class."""', "pass"), encoding="utf-8")
    result = audit(tmp_path, ("errors",))
    assert (expected, "public", "items") in result["missing"]
    assert (expected, "public", "named") in result["missing"]
    assert (expected, "public", "return annotation") in result["missing"]
    assert (expected, "Public", "docstring") in result["missing"]
    assert result["example_failures"] == 1


@pytest.mark.parametrize(("filename", "before", "after", "reason"), [
    ("pddt.py", "def as_unit(", "def missing(", "differing members"),
    ("pddt.pyi", "def replace(", "def missing(", "differing members"),
    ("pddt.pyi", "_data: _PandasDateTicks", "_data: object", "storage declaration"),
    ("pddt.py", "def asi8(", "def ticks(", "differing members"),
    ("pddt.pyi", "type _Boolean = bool", "type _Boolean = int", "type aliases"),
    ("pddt.pyi", "@classmethod", "@staticmethod", "decorators"),
    ("pddt.pyi", "copy: _Boolean=False", "copy: _Boolean=0", "arguments"),
    ("pddt.py", "copy: _Boolean=False", "copy: bool=False", "arguments"),
    ("pddt.pyi", "unit: _Unit, round_ok:", "unit: _Unit, *, round_ok:", "arguments"),
    ("pddt.pyi", "def asi8(self) -> NDArray[np.int64]", "def asi8(self) -> int", "return annotation"),
    ("pddt.pyi", " = _UNSET,", " = None,", "tzinfo"),
    ("pddt.py", 'cast("_dt.tzinfo | str | None", _UNSET)', "_UNSET", "tzinfo"),
    ("pddt.py", 'None", _UNSET)', 'None", None)', "tzinfo"),
    ("pddt.pyi", "@overload", "@classmethod", "overload"),
    ("pddt.pyi", "def __radd__(self, other:", "def __radd__(self, *, other:", "overload"),
    ("pddt.pyi", "def __sub__(self, other: object)", "def __sub__(self, other: str)", "fallback"),
    ("pddt.pyi", "other: object) -> Self | pd.DatetimeIndex", "other: object) -> pd.DatetimeIndex",
     "return annotation"),
])
def test_pddt_core_pair_detects_drift(tmp_path, monkeypatch, filename, before, after, reason):
    check = runpy.run_path(str(TOOLS / "check_typing.py"))["check_pddt_stub"]
    package = tmp_path / "src/rstimes"
    package.mkdir(parents=True)
    for name in ("pddt.py", "pddt.pyi"):
        shutil.copyfile(PACKAGE / name, package / name)
    monkeypatch.setitem(check.__globals__, "find_spec", lambda name: None)
    monkeypatch.setitem(check.__globals__, "import_module", lambda name: pytest.fail(name))
    check(package)
    path = package / filename
    source = path.read_text(encoding="utf-8")
    assert before in source
    path.write_text(source.replace(before, after, 1), encoding="utf-8")
    with pytest.raises(ValueError, match="installed bytes"):
        check(package)
    # Let both copies agree on the mutation to exercise the AST checks alone.
    monkeypatch.setitem(check.__globals__, "ROOT", tmp_path)
    with pytest.raises(ValueError, match=reason):
        check(package)


@pytest.mark.parametrize("core", [True, False])
@pytest.mark.parametrize("filename", ["pddt.py", "pddt.pyi"])
@pytest.mark.parametrize(("owner", "alias"), [
    ("Pddt", "to_next_day = to_tomorrow"),
    ("_PddtNamespace", "replace_fields = replace"),
])
def test_pddt_rejects_unchecked_class_statements(tmp_path, monkeypatch, core, filename, owner, alias):
    check = runpy.run_path(str(TOOLS / "check_typing.py"))["check_pddt_stub"]
    package = tmp_path / "src/rstimes"
    package.mkdir(parents=True)
    for name in ("pddt.py", "pddt.pyi"):
        shutil.copyfile(PACKAGE / name, package / name)
    monkeypatch.setitem(check.__globals__, "ROOT", tmp_path)
    if core:
        monkeypatch.setitem(check.__globals__, "find_spec", lambda name: None)
        monkeypatch.setitem(check.__globals__, "import_module", lambda name: pytest.fail(name))
    check(package)
    path = package / filename
    source = path.read_text(encoding="utf-8")
    cls = next(node for node in ast.parse(source).body if isinstance(node, ast.ClassDef) and node.name == owner)
    lines = source.splitlines(keepends=True)
    for statement in (alias, f"if TYPE_CHECKING: {alias}", "extra: int", "class Nested: ...",
                      "async def extra(self): ...", '"second string"', "if TYPE_CHECKING: pass"):
        changed = [*lines[:cls.end_lineno], f"    {statement}\n", *lines[cls.end_lineno:]]
        path.write_text("".join(changed), encoding="utf-8")
        with pytest.raises(ValueError, match=rf"{owner}.*(unsupported class|storage declaration)"):
            check(package)


@pytest.mark.pandas
def test_pddt_runtime_descriptors_and_defaults(monkeypatch):
    import rstimes.pddt as runtime

    check = runpy.run_path(str(TOOLS / "check_typing.py"))["check_pddt_stub"]
    package = Path(runtime.__file__).parent
    check(package)
    replace = runtime._PddtNamespace.replace
    for owner, key, value, reason in [
        (runtime, "_UNSET", object(), "ops._UNSET"),
        (replace, "__defaults__", (*replace.__defaults__[:-1], object()), "tzinfo"),
        (runtime.Pddt, "asi8", property(lambda self: None), "inherited pandas"),
        (runtime.Pddt, "parse", runtime.Pddt.parse.__func__, "expected classmethod"),
        (runtime.Pddt.as_unit, "__defaults__", (False,), "stub signature"),
        (runtime.Pddt.as_unit, "__annotations__", {"return": "object"}, "annotations"),
    ]:
        with monkeypatch.context() as patch:
            patch.setattr(owner, key, value)
            with pytest.raises(ValueError, match=reason):
                check(package)


@pytest.mark.parametrize("module", [
    pytest.param("__init__", marks=[pytest.mark.pandas, pytest.mark.polars]),
    pytest.param("delta", marks=pytest.mark.dateutil),
    pytest.param("parser", marks=pytest.mark.dateutil),
    "pydt",
    pytest.param("pddt", marks=pytest.mark.pandas),
    pytest.param("pldt", marks=[pytest.mark.polars, pytest.mark.pandas]),
])
def test_public_module_requires_stub_and_exact_summary(tmp_path, module, monkeypatch):
    from importlib import import_module

    audit = runpy.run_path(str(TOOLS / "check_public_docs.py"))["audit_public_docs"]
    imported = import_module("rstimes" if module == "__init__" else f"rstimes.{module}")
    (tmp_path / f"{module}.py").write_text('"""Fallback."""', encoding="utf-8")
    with pytest.raises(ValueError, match="missing public stub"):
        audit(tmp_path, (module,))
    monkeypatch.setattr(imported, "__doc__", imported.__doc__ + "\nExtra line.")
    result = audit(Path(imported.__file__).parent, (module,))
    assert (f"{module}.pyi", "__doc__", "runtime summary") in result["missing"]


@pytest.mark.pandas
def test_public_docs_strict_raw_summaries(monkeypatch):
    import rstimes.pddt as runtime
    from rstimes import Pydt

    audit = runpy.run_path(str(TOOLS / "check_public_docs.py"))["audit_public_docs"]
    targets = {
        "Pydt": Pydt,
        "Pydt.combine": Pydt.combine.__func__,
        "Pydt.__new__": vars(Pydt)["__new__"].__func__,
        "Pddt.__sub__": runtime.Pddt.__sub__,
        "_PddtNamespace": runtime._PddtNamespace,
        "_PddtNamespace.replace": runtime._PddtNamespace.replace,
        "Pddt.pddt": vars(runtime.Pddt)["pddt"],
    }
    for name, target in targets.items():
        suffix = " " if name == "Pydt" else "\nExtra line."
        monkeypatch.setattr(target, "__doc__", target.__doc__ + suffix)
    result = audit(Path(runtime.__file__).parent, ("pydt", "pddt"))
    assert {name for _, name, reason in result["missing"] if reason == "runtime summary"} == set(targets)


def test_public_docs_descriptor_identity():
    from rstimes import Delta, Pydt

    tool = runpy.run_path(str(TOOLS / "check_public_docs.py"))
    slot = tool["_is_slot"]
    assert slot(Delta, "__new__", vars(Delta)["__new__"])
    assert not slot(Delta, "__new__", len)
    assert not slot(Delta, "__new__", object.__new__)
    assert not slot(Delta, "__repr__", vars(int)["__repr__"])
    for key in ("__add__", "__radd__", "__sub__", "__rsub__"):
        raw = vars(Delta)[key]
        assert isinstance(raw, MethodDescriptorType)
        assert not slot(Delta, key, raw)
    assert tool["_host_alias"](Pydt, "weekday", datetime.weekday)
    assert not tool["_host_alias"](Pydt, "weekday", datetime.isoweekday)


@pytest.mark.dateutil
@pytest.mark.parametrize("change", [
    "multiline", "comment", "blank", "doc_attribute", "ordinary_only", "drift", "missing", "duplicate",
])
def test_public_docs_all_rust_slots(tmp_path, monkeypatch, change):
    import rstimes.delta as delta
    import rstimes.parser as parser

    tool = runpy.run_path(str(TOOLS / "check_public_docs.py"))
    audit = tool["audit_public_docs"]
    rust = tmp_path / "rust"
    rust.mkdir()
    expected = set()
    for module, owner, path in [("delta", delta.Delta, "delta.rs"), ("parser", parser.Configs, "parser/config/api.rs")]:
        text = (ROOT / "rust" / path).read_text(encoding="utf-8")
        declarations = dict(tool["public_definitions"](ast.parse((PACKAGE / f"{module}.pyi").read_text(encoding="utf-8")), module))
        for name, declaration in declarations.items():
            if not name.startswith(owner.__name__ + "."):
                continue
            key = declaration.name
            if not tool["_is_slot"](owner, key, vars(owner)[key]):
                continue
            expected.add((f"{module}.pyi", name, "Rust slot summary"))
            line = "/// " + ast.get_docstring(declaration).splitlines()[0]
            assert text.count(line) == 1
            if change == "multiline":
                text = text.replace(line, line + "\n    /// Extra line.")
            elif change == "comment":
                text = text.replace(line, "/// Extra line.\n    // Ordinary comment.\n    " + line)
            elif change == "blank":
                text = text.replace(line, "/// Extra line.\n\n    " + line)
            elif change == "doc_attribute":
                text = text.replace(line, '#[doc = "Extra line."]\n    //// Ordinary comment.\n    ' + line)
            elif change == "ordinary_only":
                text = text.replace(line, line + "\n\n    // Ordinary comment.\n    //// Still ordinary.")
            elif change == "drift":
                text = text.replace(line, line + " drift")
        if change == "ordinary_only":
            text = text.replace("#[new]", "#[new]\n\n    // Keep constructor binding.\n    //// Not a doc.")
        if change != "missing":
            (rust / f"{module}.rs").write_text(text, encoding="utf-8")
        if change == "duplicate":
            (rust / f"{module}_copy.rs").write_text(text, encoding="utf-8")
    assert len(expected) == 12
    monkeypatch.setitem(audit.__globals__, "ROOT", tmp_path)
    result = audit(Path(delta.__file__).parent, ("delta", "parser"))
    assert set(result["missing"]) == (set() if change == "ordinary_only" else expected)


def test_public_docs_preserves_stub_summary_whitespace(tmp_path):
    audit = runpy.run_path(str(TOOLS / "check_public_docs.py"))["audit_public_docs"]
    path = tmp_path / "pydt.pyi"
    text = (PACKAGE / path.name).read_text(encoding="utf-8")
    summary = ast.get_docstring(ast.parse(text))
    path.write_text(text.replace(summary, summary + " ", 1), encoding="utf-8")
    assert audit(tmp_path, ("pydt",))["missing"] == [(path.name, "__doc__", "runtime summary")]


@pytest.mark.dateutil
def test_public_docs_narrow_overload_and_doctest(tmp_path):
    audit = runpy.run_path(str(TOOLS / "check_public_docs.py"))["audit_public_docs"]
    path = tmp_path / "delta.pyi"
    text = (PACKAGE / path.name).read_text(encoding="utf-8")
    owner = next(node for node in ast.parse(text).body if isinstance(node, ast.ClassDef) and node.name == "Delta")
    method = next(node for node in owner.body if isinstance(node, ast.FunctionDef) and node.name == "__add__")
    lines = text.splitlines(keepends=True)
    first = method.body[0].lineno - 1
    lines[first] = lines[first].replace('"""', '"""Drift. ', 1)
    lines.insert(first + 1, "\n        >>> 1 + 1\n        3\n\n")
    path.write_text("".join(lines), encoding="utf-8")
    result = audit(tmp_path, ("delta",))
    assert result["missing"] == [("delta.pyi", "Delta.__add__", "runtime summary")]
    assert result["example_failures"] == 1


def test_pydt_combine_default_rejected_by_both_gates(monkeypatch):
    from rstimes import Pydt, _native

    check = runpy.run_path(str(TOOLS / "check_typing.py"))["check_native"]
    audit = runpy.run_path(str(TOOLS / "check_public_docs.py"))["audit_public_docs"]
    monkeypatch.setattr(Pydt.combine.__func__, "__defaults__", (date(2000, 1, 1), None, None))
    with pytest.raises(ValueError, match="Pydt.combine: stub signature"):
        check(PACKAGE, _native)
    with pytest.raises(ValueError, match="Pydt.combine: stub signature"):
        audit(PACKAGE, ("pydt",))


def test_pydt_combine_runtime_summary(monkeypatch):
    from rstimes import Pydt

    audit = runpy.run_path(str(TOOLS / "check_public_docs.py"))["audit_public_docs"]
    monkeypatch.setattr(Pydt.combine.__func__, "__doc__", "Changed summary.")
    result = audit(PACKAGE, ("pydt",))
    assert ("pydt.pyi", "Pydt.combine", "runtime summary") in result["missing"]


@pytest.mark.parametrize("member", ["strptime", "is_leap_year", "today"])
def test_pydt_retained_signature_and_binding(monkeypatch, member):
    from rstimes import Pydt, _native

    check = runpy.run_path(str(TOOLS / "check_typing.py"))["check_native"]
    if member == "strptime":
        monkeypatch.setattr(Pydt.strptime.__func__, "__kwdefaults__", {})
    elif member == "is_leap_year":
        monkeypatch.setattr(Pydt, member, lambda self: True)
    else:
        monkeypatch.setattr(Pydt, member, Pydt.today.__func__)
    with pytest.raises(ValueError, match=f"Pydt.{member}"):
        check(PACKAGE, _native)


def test_pydt_replace_requires_named_default_and_runtime_identity(monkeypatch):
    from rstimes import pydt

    check = runpy.run_path(str(TOOLS / "check_typing.py"))["check_pydt_signature"]
    tree = ast.parse((PACKAGE / "pydt.pyi").read_text(encoding="utf-8"))
    owner = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "Pydt")
    node = next(node for node in owner.body if isinstance(node, ast.FunctionDef) and node.name == "replace")
    check(node, pydt.Pydt)
    sentinel = node.args.defaults[-1]
    assert isinstance(sentinel, ast.Name) and sentinel.id == "_UNSET"
    node.args.defaults[-1] = ast.Constant(value=Ellipsis)
    with pytest.raises(ValueError, match="_UNSET"):
        check(node, pydt.Pydt)
    node.args.defaults[-1] = sentinel
    monkeypatch.setattr(pydt, "_UNSET", object())
    with pytest.raises(ValueError, match="_UNSET"):
        check(node, pydt.Pydt)


@pytest.mark.parametrize("reason", ["public declaration", "runtime summary"])
def test_public_docs_rejects_native_drift(tmp_path, reason):
    import rstimes

    package = tmp_path / "rstimes"
    shutil.copytree(Path(rstimes.__file__).parent, package, ignore=shutil.ignore_patterns("__pycache__"))
    path = package / "pydt.pyi"
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    owner = next(node for node in ast.parse("".join(lines)).body
                 if isinstance(node, ast.ClassDef) and node.name == "Pydt")
    method = next(node for node in owner.body if isinstance(node, ast.FunctionDef) and node.name == "snap")
    if reason == "public declaration":
        del lines[method.lineno - 1:method.end_lineno]
    else:
        first = method.body[0].lineno - 1
        lines[first] = lines[first].replace('"""', '"""Incorrect summary. ', 1)
    path.write_text("".join(lines), encoding="utf-8")
    result = run_isolated_python("-c", """
from pathlib import Path
import runpy
import sys

tool = runpy.run_path(sys.argv[1])
result = tool["audit_public_docs"](Path(sys.argv[2]), ("pydt",))
print(result["missing"])
raise SystemExit(bool(result["missing"] or result["example_failures"]))
""", str(TOOLS / "check_public_docs.py"), str(package), cwd=tmp_path)
    assert result.returncode == 1, result.stderr
    assert f"('{path.name}', 'Pydt.snap', '{reason}')" in result.stdout


def test_generator_reads_owner_templates(tmp_path, monkeypatch):
    generator = runpy.run_path(str(TOOLS / "generate_pldt_stubs.py"))
    render = generator["render_stub"]
    shutil.copytree(TOOLS / "stubs", tmp_path / "stubs")
    monkeypatch.setitem(render.__globals__, "SPEC", tmp_path / "stubs")
    template = tmp_path / "stubs/pldt_sources.toml"
    text = template.read_text(encoding="utf-8")
    baseline = render()
    start = text.index("tz_convert = ")
    marker = "Synthetic shared documentation."
    position = text.index("\n\n", start)
    text = text[:position] + "\n" + marker + text[position:]
    start = text.index("[_ExprNamespace]")
    start = text.index("fromisoformat = ", start)
    text = text[:start] + text[start:].replace("Use an IANA name", "Synthetic Expr target rule", 1)
    template.write_text(text, encoding="utf-8")
    generated = render()
    assert marker not in baseline
    assert generated.count(marker) == 3
    assert generated.count("Synthetic Expr target rule") == 1
    template.write_text(text.replace("{version}", "1.0.0", 1), encoding="utf-8")
    with pytest.raises(ValueError, match="use .*version"):
        render()


@pytest.mark.parametrize("change,reason", [
    ("conflict", "conflicting Expr Raises"),
    ("missing", "missing Expr evaluation"),
])
def test_generator_expr_raises(tmp_path, monkeypatch, change, reason):
    render = runpy.run_path(str(TOOLS / "generate_pldt_stubs.py"))["render_stub"]
    spec = shutil.copytree(TOOLS / "stubs", tmp_path / "stubs")
    monkeypatch.setitem(render.__globals__, "SPEC", spec)
    template = spec / "pldt_docs.toml"
    text = template.read_text(encoding="utf-8")
    if change == "conflict":
        start = text.index("isoyear = [", text.index("[owner.expr]"))
        text = text[:start] + text[start:].replace("[", '["Raises", ', 1)
    else:
        start = text.index("[expr.isoyear]")
        end = text.index("\n[", start)
        section = text[start:end].replace("polars.exceptions.ComputeError", "", 1)
        text = text[:start] + section + text[end:]
    template.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match=reason):
        render()


@pytest.mark.polars
def test_pldt_owner_summaries_and_projections(monkeypatch):
    import rstimes.pldt as runtime

    tool = runpy.run_path(str(TOOLS / "check_public_docs.py"))
    package = Path(runtime.__file__).parent
    stub = ast.parse((package / "pldt.pyi").read_text(encoding="utf-8"))
    owners = tool["runtime_definitions"]("pldt", runtime)
    roles = {}
    for cls in (node for node in stub.body if isinstance(node, ast.ClassDef)):
        summaries = {}
        for node in cls.body:
            if isinstance(node, ast.FunctionDef):
                # The final declaration is the general arithmetic overload.
                summaries[node.name] = ast.get_docstring(node).splitlines()[0]
        roles[cls.name] = summaries
        for name, summary in summaries.items():
            if name == "pldt":
                continue
            owner = owners[f"{cls.name}.{name}"]
            target = getattr(owner, name)
            actual = target.fget.__doc__ if isinstance(target, property) else target.__doc__
            assert actual and len(actual.splitlines()) == 1
            if name == "isocalendar":
                assert actual == "Get the ISO week year, week number, and weekday for each date."
                assert summary != actual
            else:
                assert actual == summary
    common = set.intersection(*(set(role) for role in roles.values()))
    assert {name for name in common if not name.startswith("_")
            and len({role[name] for role in roles.values()}) > 1} == {
        "isocalendar", "parse", "strptime", "fromseconds", "combine", "fromisoformat", "as_unit",
    }
    missing = []
    tool["check_pldt_docs"](package, stub, owners, missing)
    assert not missing
    for method in (runtime.Pldt.isocalendar, runtime.Pldt.__sub__, runtime._ExprNamespace.parse,
                   runtime._SeriesNamespace, runtime._ExprNamespace):
        monkeypatch.setattr(method, "__doc__", method.__doc__ + " drift")
    tool["check_pldt_docs"](package, stub, owners, missing)
    assert {name for _, name, _ in missing} == {
        "Pldt.isocalendar", "_SeriesNamespace.isocalendar", "_ExprNamespace.isocalendar",
        "Pldt.__sub__", "_ExprNamespace.parse", "_SeriesNamespace", "_ExprNamespace",
    }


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


def test_typing_gate_has_no_removable_assertions():
    tree = ast.parse((TOOLS / "check_typing.py").read_text(encoding="utf-8"))
    assert not any(isinstance(node, ast.Assert) for node in ast.walk(tree))


@pytest.mark.parametrize("mode", ["explicit", "environment"])
def test_typing_rejects_optimized_execution(tmp_path, mode):
    script = TOOLS / "check_typing.py"
    evidence = tmp_path / "evidence"
    if mode == "explicit":
        result = run_isolated_python("-O", script, "--evidence-dir", evidence, cwd=tmp_path)
    else:
        result = run_env_optimized_python(script, "--evidence-dir", evidence, cwd=tmp_path)
    assert result.returncode != 0
    assert "RuntimeError: check_typing requires unoptimized Python" in result.stderr
    assert not evidence.exists()

    # Use explicit failures in the optimized interpreter, including when bypassing
    # the entry guard to exercise the diagnostic comparison itself.
    probe = """
from pathlib import Path
import runpy
import sys

tool = runpy.run_path(sys.argv[1])
output = Path(sys.argv[2])
for name, args in [
    ("main", ()), ("check_native", (output, None)), ("_exceptions", ()),
    ("_installed", ([], output, {}, "3.15")), ("_full", ([], output, {}, output, "3.15")),
    ("_run", ([], output, {})),
]:
    try:
        tool[name](*args)
    except RuntimeError as error:
        if "requires unoptimized Python" not in str(error):
            raise
    else:
        raise AssertionError(name)
if output.exists():
    raise AssertionError("guard wrote evidence")

installed = tool["_installed"]
installed.__globals__["_require_debug"] = lambda: None
extra = {"file": str(tool["_fixtures"]()[0]), "severity": "error", "range": {"start": {"line": 999}}}
installed.__globals__["_run"] = lambda *args: (0, {"generalDiagnostics": [extra]})
try:
    installed([], Path.cwd(), {}, "3.15")
except AssertionError as error:
    if "1000" not in str(error):
        raise
else:
    raise AssertionError("unexpected diagnostic accepted")

import ast
class Carrier:
    @property
    def missing(self):
        return 1

try:
    tool["_check_native_class"]("Carrier", Carrier, ast.parse("class Carrier: pass").body[0])
except ValueError as error:
    if "native properties missing from stub ['missing']" not in str(error):
        raise
else:
    raise AssertionError("missing declaration accepted")
"""
    if mode == "explicit":
        result = run_isolated_python("-O", "-c", probe, script, evidence, cwd=tmp_path)
    else:
        result = run_env_optimized_python("-c", probe, script, evidence, cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    assert not evidence.exists()
    assert not (tmp_path / "typing.json").exists()


def test_typing_counts_checked_locations(tmp_path, monkeypatch):
    import rstimes

    script = TOOLS / "check_typing.py"
    tool = runpy.run_path(str(script))
    main = tool["main"]
    directory = tmp_path / "tests/typing"
    shutil.copytree(ROOT / "tests/typing", directory)
    positives = sorted(directory.glob("*_valid.py"))
    negatives = sorted(directory.glob("*_invalid.py"))
    assert positives and [path.name.removesuffix("_valid.py") for path in positives] == [
        path.name.removesuffix("_invalid.py") for path in negatives
    ]

    def markers_for(path):
        markers = {}
        with path.open("rb") as stream:
            for token in tokenize.tokenize(stream.readline):
                if token.type == tokenize.COMMENT and token.string.startswith("# expect-error "):
                    rules, _, detail = token.string.removeprefix("# expect-error ").partition(" ")
                    markers[token.start[0]] = (rules.split(","), detail)
        assert bool(markers) == path.name.endswith("_invalid.py")
        return markers

    fixtures = {path.name: markers_for(path) for path in positives + negatives}

    def run(command, output, env):
        if "--verifytypes" in command:
            return 0, {"generalDiagnostics": [], "typeCompleteness": {
                "packageRootDirectory": str(Path(rstimes.__file__).parent),
                "exportedSymbolCounts": {"withUnknownType": 0, "withAmbiguousType": 0},
                "completenessScore": 1,
            }}
        filename = Path(command[-1]).name
        markers = fixtures[filename]
        return int(bool(markers)), {"generalDiagnostics": [
            {"file": command[-1], "severity": "error", "range": {"start": {"line": line - 1}},
             "rule": rule, "message": detail}
            for line, (rules, detail) in markers.items() for rule in rules
        ]}

    # Exercise the JSON writer without requiring Node or npm in the release suite.
    checker = tmp_path / "tools/typing/node_modules/pyright/index.js"
    checker.parent.mkdir(parents=True)
    checker.touch()
    monkeypatch.setitem(main.__globals__, "ROOT", tmp_path)
    monkeypatch.setitem(main.__globals__, "check_public_slots", lambda *args: {})
    monkeypatch.setitem(main.__globals__, "check_native", lambda *args: {
        "functions": 0, "classes": {}, "call_sites": 0,
    })
    monkeypatch.setitem(main.__globals__, "_run", run)
    monkeypatch.setattr(shutil, "which", lambda name: name)
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: None)
    monkeypatch.setattr(subprocess, "check_output", lambda *args, **kwargs: tool["NODE_VERSION"])
    monkeypatch.setattr(sys, "argv", [str(script), "--evidence-dir", str(tmp_path)])

    def checked_report():
        main()
        installed = json.loads((tmp_path / "typing.json").read_text(encoding="utf-8"))["installed"]
        rows = installed["fixtures"]
        assert sorted(row["file"] for row in rows) == sorted(fixtures)
        counts = {name: len(markers) for name, markers in fixtures.items()}
        diagnostics = {name: sum(len(rules) for rules, _ in markers.values())
                       for name, markers in fixtures.items()}
        for row in rows:
            name = row["file"]
            assert row["source_sha256"] == hashlib.sha256((directory / name).read_bytes()).hexdigest()
            assert row["error_lines"] == sorted(fixtures[name])
            assert row["diagnostics"] == diagnostics[name]
            assert row["engine_exit"] == int(bool(fixtures[name]))
        assert installed["negative_locations_by_fixture"] == counts
        assert installed["negative_locations_total"] == sum(counts.values())
        assert installed["negative_diagnostics_total"] == sum(diagnostics.values())
        assert {"original_negative_locations", "new_negative_locations", "repair_negative_locations",
                "configs_construction_negative_locations"}.isdisjoint(installed)
        return installed

    baseline = checked_report()
    path = negatives[0]
    with path.open("a", encoding="utf-8") as stream:
        stream.write("\nassert_never(0)  # expect-error reportArgumentType\n")
    fixtures[path.name] = markers_for(path)
    updated = checked_report()
    for key in ("negative_locations_total", "negative_diagnostics_total"):
        assert updated[key] == baseline[key] + 1
    assert updated["negative_locations_by_fixture"][path.name] == (
        baseline["negative_locations_by_fixture"][path.name] + 1
    )


@pytest.mark.dateutil
@pytest.mark.polars
@pytest.mark.pandas
@pytest.mark.parametrize(
    ("filename", "origin", "version", "drift"),
    [
        ("pydt.py", "https://aresjef.github.io", "1.1.1", True),
        ("parser.pyi", "https://aresjef.github.io", "1.1.1", True),
        ("_pldt/namespaces.py", "https://aresjef.github.io", "1.1.1", True),
        ("_pldt/namespaces.py", "https://AresJef.github.io", "1.1.1", True),
        ("_pldt/namespaces.py", "http://AresJef.GitHub.IO", "1.1.1", True),
        ("_pldt/namespaces.py", "", "1.1.1", True),
        ("_pldt/namespaces.py", "https://AresJef.github.io", None, False),
        ("_pldt/namespaces.py", "http://AresJef.GitHub.IO", None, False),
        ("_pldt/namespaces.py", "", None, False),
        ("_pldt/namespaces.py", "https://example.com", "1.1.1", False),
        ("_pldt/namespaces.py", "https://github.com/AresJef", "1.1.1", False),
    ],
)
def test_public_docs_detects_version_drift(tmp_path, filename, origin, version, drift):
    import rstimes

    script = TOOLS / "check_public_docs.py"
    tool = runpy.run_path(str(script))
    installed = Path(rstimes.__file__).parent
    assert tool["version_link_mismatches"](installed) == []
    package = tmp_path / "rstimes"
    shutil.copytree(installed, package, ignore=shutil.ignore_patterns("__pycache__"))
    path = package / filename
    current = tool["DOCS_VERSION"]
    prefix = f"{origin}/rsTimes/{version or current}/"
    text = path.read_text(encoding="utf-8")
    # Runtime summaries no longer contain guide links. Inject the same target
    # into the installed copy so shadowed .py files remain covered.
    text += f"\n# {prefix}guides/example/\n"
    line = len(text.splitlines())
    path.write_text(text, encoding="utf-8")
    expected = []
    if drift:
        expected.append({"file": filename, "line": line, "expected": current, "actual": version})
    assert tool["audit_public_docs"](package, ())["version_link_mismatches"] == expected
    result = run_isolated_python("-c", """
import runpy
import sys
import rstimes

rstimes.__file__ = sys.argv.pop(1)
sys.argv.pop(0)
runpy.run_path(sys.argv[0], run_name="__main__")
""", str(package / "__init__.py"), str(script), "--evidence-dir", str(tmp_path), cwd=tmp_path)
    assert result.returncode == int(drift), result.stderr
    report = json.loads((tmp_path / "public-docs-audit.json").read_text(encoding="utf-8"))
    assert report["version_link_mismatches"] == expected
    assert not report["missing"] and not report["example_failures"]


def test_docs_link_boundaries(tmp_path):
    tool = runpy.run_path(str(TOOLS / "check_public_docs.py"))
    current = tool["DOCS_VERSION"]
    (tmp_path / "links.py").write_text(
        f"/rsTimes/{current}rc1/ [guide](/rsTimes/old/)\n"
        'href="/rsTimes/older/" https://AresJef.github.io/rstimes/old/\n'
        "https://example.com/path/rsTimes/old/ //example.com/rsTimes/old/\n"
        "[英文文档站](https://aresjef.github.io/rsTimes/)、[项目说明](../README.md)\n"
        "https://evil.example/?next=/rsTimes/1.0.0/a\n"
        '/rsTimes/1.0.0?foo=1 href="https://AresJef.github.io/rsTimes/1.0.1#sec"\n'
        "'/rsTimes/1.0.0#sec' /rsTimes/、../README.md\n",
        encoding="utf-8",
    )
    assert tool["version_link_mismatches"](tmp_path) == [
        {"file": "links.py", "line": line, "expected": current, "actual": version}
        for line, version in [(1, f"{current}rc1"), (1, "old"), (2, "older"),
                              (6, "1.0.0"), (6, "1.0.1"), (7, "1.0.0")]
    ]


def test_docs_link_prose_and_nested_targets(tmp_path):
    tool = runpy.run_path(str(TOOLS / "check_public_docs.py"))
    current = tool["DOCS_VERSION"]
    lines = [
        "https://aresjef.github.io/rsTimes/（详见 ../README.md）",
        "“https://aresjef.github.io/rsTimes/”和 ../README.md",
        f"/rsTimes/{current}/、/rsTimes/1.0.0#sec",
        "[外站](https://example.org/a(b)?next=/rsTimes/1.0.0/a)",
        "[外站](https://example.org/?filters[]=x&next=/rsTimes/1.0.0/a)",
        "[外站](https://[::1]/?next=/rsTimes/1.0.0/a)",
        "[外站](https://example.org/a(b(c))?next=/rsTimes/fake/)（/rsTimes/old）",
        '“/rsTimes/rc1”，说明：/rsTimes/older、href="/rsTimes/1.0.0"',
        "https://aresjef.github.io/rsTimes/中文正文。/rsTimes/old；/rsTimes/rc1！",
    ]
    (tmp_path / "links.py").write_text("\n".join(lines), encoding="utf-8")
    assert tool["version_link_mismatches"](tmp_path) == [
        {"file": "links.py", "line": line, "expected": current, "actual": version}
        for line, version in [
            (3, "1.0.0"), (7, "old"), (8, "rc1"), (8, "older"), (8, "1.0.0"),
            (9, "old"), (9, "rc1"),
        ]
    ]


def test_expr_guide_filenames_and_ambiguous_headings():
    tool = runpy.run_path(str(TOOLS / "generate_pldt_stubs.py"))
    root = tool["LINK_ROOT"]
    pages = {"pldt": "expressions", "pldt-operations": "expressions-operations",
             "pldt-timezones": "expressions-timezones-output",
             "pldt-interop-state": "expressions-timezones-output"}
    args = ast.parse("def f(ambiguous: _ExprAmbiguous): ...").body[0].args
    fragments = {"expr-result": "result", "expr-notes": "notes"}

    def links(names, role):
        return "\n".join(f"{root}{name}.html#reader-{role}-mask" for name in names)

    for label in ("bool", "bool,", "bool, numpy.bool_"):
        sections = {"Examples": links(pages, "series"),
                    "Parameters": f"ambiguous : str, {label} or one-dimensional boolean mask\n    Mask."}
        docs = tool["namespace_doc"](args, "expr", sections, fragments, pages)
        assert docs["Examples"] == links(pages.values(), "expr")
        assert docs["Parameters"].splitlines()[0] == (
            f"ambiguous : str, {label.rstrip(',')}, one-dimensional boolean mask or polars.Expr"
        )
    for invalid in ({}, {"": "expressions"}, {"pldt": ""}, {"pldt": "../escape"},
                    {"pldt.foo": "expressions"}, {"pldt": "expressions"}):
        with pytest.raises(ValueError):
            tool["namespace_doc"](args, "expr", sections, fragments, invalid)


def test_pldt_stub_check_preserves_bytes(tmp_path):
    stub = PACKAGE / "pldt.pyi"
    before = stub.read_bytes()
    run_isolated_python(TOOLS / "generate_pldt_stubs.py", "--check", cwd=tmp_path, check=True)
    assert stub.read_bytes() == before


@pytest.mark.parametrize("filename,before,after,location", [
    ("__init__.pyi", "value: SupportsIndex", "value: SupportsIndex | float", "from_unix_ms.value"),
    ("__init__.pyi", "value: SupportsIndex", "value: SupportsIndex, extra: int", "from_unix_ms.extra"),
    ("pydt.pyi", "seconds: _BinaryNumber", "seconds: _BinaryNumber | str", "Pydt.fromseconds.seconds"),
    ("pddt.pyi", "_DiffScalar | Iterable[_DiffScalar] | _Column",
     "_DiffScalar | _DateCollection", "Pddt.diff.dtobj"),
    ("pldt.pyi", "dtobj: _DiffInput | pl.Expr", "dtobj: _DiffInput", "_ExprNamespace.diff.dtobj"),
    ("pldt.pyi", "data: _DateCollection", "data: _DiffInput", "Pldt.__init__.data"),
    ("pydt.pyi", "absolute: bool | np.bool_", "absolute: bool", "Pydt.diff.absolute"),
    ("parser.pyi", "dtobj: _EpochInput", "dtobj: _EpochDateScalar", "parse_to_epoch.dtobj"),
    ("parser.pyi", "input_unit: _Unit", "input_unit: str", "parse_to_epoch.input_unit"),
    ("parser.pyi", "input_unit: _Unit", 'input_unit: _Unit | Literal["minute"]', "parse_to_epoch.input_unit"),
    ("pydt.pyi", "'ms', 'us'],\n        absolute:", "'ms', 'us', 'ns'],\n        absolute:", "Pydt.diff.unit"),
    ("pddt.pyi", '"ms", "us", "ns"]\ntype _Timespec', '"ms", "us"]\ntype _Timespec', "Pddt.diff.unit"),
    ("pldt.pyi", "start: _RangeEndpoint", "start: _DateCollection", "Pldt.date_range.start"),
    ("pddt.py", "end: _RangeEndpoint", "end: _DateCollection", "Pddt.date_range.end"),
    ("pldt.pyi", "tz: _Zone", "tz: _Zone | _dt.tzinfo", "Pldt.__init__.tz"),
    ("pydt.pyi", "ts: _BinaryNumber", "ts: SupportsFloat", "SupportsFloat"),
    ("pddt.py", "_BinaryNumber = SupportsIndex", "_BinaryNumber = SupportsFloat", "SupportsFloat"),
])
def test_public_parameter_domains_reject_drift(tmp_path, filename, before, after, location):
    from rstimes import _native

    check = runpy.run_path(str(TOOLS / "check_typing.py"))["check_public_slots"]
    package = tmp_path / "rstimes"
    shutil.copytree(PACKAGE, package)
    path = package / filename
    text = path.read_text(encoding="utf-8")
    assert before in text
    path.write_text(text.replace(before, after, 1), encoding="utf-8")
    with pytest.raises(ValueError) as caught:
        check(package, _native)
    assert location in str(caught.value)


@pytest.mark.parametrize("name", ["parse", "parse_str"])
@pytest.mark.parametrize("change", ["missing_position", "missing_keyword", "prefix_name", "default", "kind"])
def test_split_overloads_require_both_call_forms(name, change):
    from rstimes import _native

    tool = runpy.run_path(str(TOOLS / "check_typing.py"))
    tree = ast.parse((PACKAGE / "parser.pyi").read_text(encoding="utf-8"))
    variants = tool["_definition_groups"](tree)[name]
    positional, = [node for node in variants if node.args.posonlyargs]
    keyword, = [node for node in variants if node.args.kwonlyargs]
    if change == "missing_position":
        variants.remove(positional)
    elif change == "missing_keyword":
        variants.remove(keyword)
    elif change == "prefix_name":
        positional.args.posonlyargs[0].arg = "other"
    elif change == "default":
        keyword.args.defaults[-1] = ast.Constant(False)
    else:
        positional.args.args.append(positional.args.posonlyargs.pop())
    with pytest.raises(ValueError, match=name):
        tool["_compare_overloads"](name, getattr(_native, name), variants)


@pytest.mark.pandas
@pytest.mark.polars
def test_raises_gate_rejects_unknown_module_exception(tmp_path):
    audit = runpy.run_path(str(TOOLS / "check_public_docs.py"))["audit_public_docs"]
    package = tmp_path / "rstimes"
    shutil.copytree(PACKAGE, package)
    path = package / "__init__.pyi"
    text = path.read_text(encoding="utf-8")
    assert "ImportError" in ast.get_docstring(ast.parse(text))
    path.write_text(text.replace("ImportError", "ImaginaryError", 1), encoding="utf-8")
    result = audit(package, ("__init__",))
    assert any(name == "__doc__" and "ImaginaryError" in issue for _, name, issue in result["missing"])


@pytest.mark.parametrize("owner_name,method,change", [
    pytest.param("Pddt", "date", "missing", marks=pytest.mark.pandas),
    pytest.param("Pddt", "diff", "missing", marks=pytest.mark.pandas),
    pytest.param("Pddt", "date", "unknown", marks=pytest.mark.pandas),
    pytest.param("Pddt", "date", "not_exception", marks=pytest.mark.pandas),
    pytest.param("Pddt", "date", "heading", marks=pytest.mark.pandas),
    pytest.param("Pddt", "date", "description", marks=pytest.mark.pandas),
    pytest.param("Pddt", "date", "overflow", marks=pytest.mark.pandas),
    pytest.param("Pddt", "datetime", "overflow", marks=pytest.mark.pandas),
    pytest.param("Delta", "__neg__", "missing", marks=pytest.mark.dateutil),
    pytest.param("Delta", "__abs__", "missing", marks=pytest.mark.dateutil),
    ("Pydt", "__replace__", "missing"), ("Pydt", "to_tomorrow", "missing"),
])
def test_raises_gate_checks_active_properties_and_methods(tmp_path, owner_name, method, change):
    audit = runpy.run_path(str(TOOLS / "check_public_docs.py"))["audit_public_docs"]
    package = tmp_path / "rstimes"
    shutil.copytree(PACKAGE, package)
    module = owner_name.lower()
    path = package / f"{module}.pyi"
    text = path.read_text(encoding="utf-8")
    owner = next(node for node in ast.parse(text).body if isinstance(node, ast.ClassDef) and node.name == owner_name)
    node = next(item for item in owner.body if isinstance(item, ast.FunctionDef) and item.name == method)
    doc = ast.get_docstring(node, clean=False)
    start = doc.index("        Raises\n")
    end = doc.find("\n\n", start)
    section = doc[start:] if end < 0 else doc[start:end]
    changed = {
        "missing": "",
        "overflow": section.replace("OverflowError", "ValueError"),
        "unknown": section.replace("OverflowError", "ImaginaryError"),
        "not_exception": section.replace("OverflowError", "int"),
        "heading": section.replace("------", "---"),
        "description": "        Raises\n        ------\n        OverflowError",
    }[change]
    assert changed != section
    path.write_text(text.replace(doc, doc.replace(section, changed), 1), encoding="utf-8")
    result = audit(package, (module,))
    assert any(name == f"{owner_name}.{method}" and "Raises" in issue for _, name, issue in result["missing"])


@pytest.mark.parametrize("reported", [0, 2])
def test_typing_rejects_missing_or_duplicate_diagnostics(tmp_path, monkeypatch, reported):
    tool = runpy.run_path(str(TOOLS / "check_typing.py"))
    installed = tool["_installed"]
    fixture = tmp_path / "sample_invalid.py"
    fixture.write_text('bad(0)  # expect-error reportArgumentType\n', encoding="utf-8")
    issue = {"file": str(fixture), "severity": "error", "rule": "reportArgumentType",
             "message": "bad argument", "range": {"start": {"line": 0}}}
    monkeypatch.setitem(installed.__globals__, "_fixtures", lambda: [fixture])
    monkeypatch.setitem(installed.__globals__, "_run", lambda *args: (1, {"generalDiagnostics": [issue] * reported}))
    with pytest.raises(AssertionError, match="sample_invalid"):
        installed([], tmp_path, {}, "3.13")


@pytest.mark.parametrize("entry", [
    "ValueError\n    Bad input.\nRaises\n------\nTypeError\n    Bad type.",
    "ValueError\n    Bad input.\nValueError\n    Repeated.",
    "",
    "os.error\n    Unknown namespace.",
])
def test_raises_rejects_malformed_sections(entry):
    parse = runpy.run_path(str(TOOLS / "check_public_docs.py"))["_raises_types"]
    with pytest.raises(ValueError):
        parse("Raises\n------\n" + entry)


@pytest.mark.polars
@pytest.mark.parametrize("removed", ["TypeError", "ValueError", "OverflowError", "polars.exceptions.ComputeError"])
def test_expr_is_year_requires_creation_and_evaluation_errors(tmp_path, removed):
    tool = runpy.run_path(str(TOOLS / "check_public_docs.py"))
    tree = ast.parse(tool["pldt_stubs"].render_stub())
    name = "_ExprNamespace.is_year"
    method = dict(tool["public_definitions"](tree, "pldt"))[name]
    doc = ast.get_docstring(method)
    assert {"TypeError", "ValueError", "OverflowError", "polars.exceptions.ComputeError"} <= set(doc.splitlines())
    method.body[0] = ast.Expr(ast.Constant(doc.replace("\n" + removed + "\n", "\nRuntimeError\n")))
    missing = []
    tool["_check_raises"](tmp_path / "pldt.pyi", "pldt", tree, missing)
    assert any(member == name and removed in issue for _, member, issue in missing)


def test_public_module_discovery_includes_new_pairs(tmp_path):
    discover = runpy.run_path(str(TOOLS / "check_public_docs.py"))["discover_public_modules"]
    package = shutil.copytree(PACKAGE, tmp_path / "rstimes")
    baseline = discover(package)
    for filename in ("future.py", "future.pyi", "_private.py"):
        (package / filename).touch()
    assert discover(package) == tuple(sorted((*baseline, "future")))


@pytest.mark.parametrize("change", [
    "extra_pair", "missing_pair", "future.py", "future.pyi", "errors.pyi", "subpkg", "future.so",
    "eager", "lazy",
])
def test_public_docs_rejects_incomplete_inventory_before_import(tmp_path, monkeypatch, change):
    audit = runpy.run_path(str(TOOLS / "check_public_docs.py"))["audit_public_docs"]
    source = shutil.copytree(PACKAGE, tmp_path / "src/rstimes")
    package = shutil.copytree(PACKAGE, tmp_path / "installed")
    monkeypatch.setitem(audit.__globals__, "ROOT", tmp_path)
    if change in ("extra_pair", "missing_pair"):
        directory = package if change == "extra_pair" else source
        for suffix in (".py", ".pyi"):
            (directory / ("future" + suffix)).touch()
    elif change == "subpkg":
        (package / "future").mkdir()
    elif change in ("eager", "lazy"):
        path = source / "__init__.py"
        original = path.read_text(encoding="utf-8")
        target = ".delta" if change == "eager" else ".pldt"
        assert target in original
        path.write_text(original.replace(target, ".future"), encoding="utf-8")
    else:
        (package / change).touch()
    monkeypatch.setitem(audit.__globals__, "import_module", lambda name: pytest.fail(name))
    with pytest.raises(ValueError, match="errors" if change == "errors.pyi" else "future"):
        audit(package)


@pytest.mark.parametrize("binding,call", [
    ("from importlib import import_module", 'import_module(".future", __name__)'),
    ("import importlib", 'importlib.import_module("rstimes.future")'),
    ("from importlib import import_module as load", 'load(".future", package=__package__)'),
    ("import importlib as lib", 'lib.import_module(name=".future", package="rstimes")'),
    ("import importlib as lib", 'lib.import_module("rstimes.future.child")'),
])
def test_lazy_import_inventory(tmp_path, monkeypatch, binding, call):
    tool = runpy.run_path(str(TOOLS / "check_public_docs.py"))
    discover = tool["_public_modules"]
    monkeypatch.setitem(discover.__globals__, "ROOT", tmp_path)
    source = shutil.copytree(PACKAGE, tmp_path / "src/rstimes")
    with (source / "__init__.py").open("a", encoding="utf-8") as stream:
        stream.write(f"\ndef lazy():\n    {binding}\n    return {call}\n")
    package = shutil.copytree(source, tmp_path / "installed")
    with pytest.raises(ValueError, match="future"):
        discover(package)
    assert tool["audit_public_docs"](package, ())["files"] == []
    for directory in (source, package):
        (directory / "future.py").touch()
        (directory / "future.pyi").touch()
    assert "future" in discover(package)


@pytest.mark.parametrize("call", ['load(compute_name(), __name__)', 'load(".future", package=compute_package())'])
def test_dynamic_lazy_import_is_not_executed(tmp_path, monkeypatch, call):
    discover = runpy.run_path(str(TOOLS / "check_public_docs.py"))["_public_modules"]
    monkeypatch.setitem(discover.__globals__, "ROOT", tmp_path)
    source = shutil.copytree(PACKAGE, tmp_path / "src/rstimes")
    with (source / "__init__.py").open("a", encoding="utf-8") as stream:
        stream.write(f"\nfrom importlib import import_module as load\n{call}\n")
    with pytest.raises(ValueError, match="import_module"):
        discover(source)


@pytest.mark.parametrize("annotation", [
    "Final[tuple[str, ...]]", "typing.Final[tuple[str, ...]]", "tuple", "Tuple", "typing.Tuple",
    "Tuple[str, ...]", "typing.Tuple[str, ...]", "Final[tuple[int, ...]]", "Final[tuple]",
    "typing.Final[typing.Tuple[str, ...]]",
])
def test_stub_only_tuple_inventory(tmp_path, annotation):
    from rstimes import _native

    check = runpy.run_path(str(TOOLS / "check_typing.py"))["check_public_slots"]
    package = shutil.copytree(PACKAGE, tmp_path / "rstimes")
    with (package / "_native.pyi").open("a", encoding="utf-8") as stream:
        stream.write(f"\nimport typing\nfrom typing import Final, Tuple\n_FUTURE_CHOICES: {annotation}\n")
    with pytest.raises(ValueError, match="_FUTURE_CHOICES"):
        check(package, _native)


@pytest.mark.parametrize("wrapper", ["Final", "typing.Final"])
def test_final_native_vocabulary(tmp_path, wrapper):
    from rstimes import _native

    check = runpy.run_path(str(TOOLS / "check_typing.py"))["check_public_slots"]
    package = shutil.copytree(PACKAGE, tmp_path / "rstimes")
    path = package / "_native.pyi"
    tree = ast.parse(path.read_bytes())
    declaration, = [node for node in tree.body if isinstance(node, ast.AnnAssign)
                    and ast.unparse(node.target) == "_STORAGE_UNITS"]
    declaration.annotation = ast.parse(f"{wrapper}[tuple[str, ...]]", mode="eval").body
    imports = "import typing\nfrom typing import Final\n"
    path.write_text(imports + ast.unparse(tree) + "\n__PRIVATE: tuple\n", encoding="utf-8")
    native = ModuleType("native")
    vars(native).update(vars(_native), __EXTRA__=(), EXTRA_LIMIT=1, _123=())
    inventory = check(package, native)["native"]
    assert inventory["_STORAGE_UNITS"] > 0
    assert all(inventory.values())


@pytest.mark.parametrize("filename,site,key,change", [
    ("_pddt/input.py", "_UNITS", "_STORAGE_UNITS", "delete"),
    ("_pddt/ops.py", "_from_dates", "_STORAGE_UNITS", "add"),
    ("_pddt/range.py", "_UNIT_QUANTUM", "_STORAGE_UNITS", "replace"),
    ("_pddt/range.py", "mature_units", "_STORAGE_UNITS", "remove_site"),
    ("pddt.py", "_STORAGE_FRACTION_DIGITS", "_STORAGE_UNITS", "reorder"),
    ("_pldt/input.py", "_real_pandas_source", "_STORAGE_UNITS", "replace"),
    ("_pldt/__init__.py", "_UNITS", "_POLARS_STORAGE_UNITS", "duplicate"),
    ("_pldt/input.py", "_range_factory", "_DATE_RANGE_INCLUSIVE", "replace"),
    ("_pldt/tz.py", "_check_policy", "_NONEXISTENT_STRATEGIES", "delete"),
    ("_pldt/tz.py", "_check_policy", "_AMBIGUOUS_STRATEGIES", "replace"),
])
def test_runtime_vocabulary_drift(tmp_path, filename, site, key, change):
    from rstimes import _native

    check = runpy.run_path(str(TOOLS / "check_typing.py"))["check_public_slots"]
    package = shutil.copytree(PACKAGE, tmp_path / "rstimes")
    path = package / filename
    tree = ast.parse(path.read_bytes())
    if filename == "_pddt/input.py":
        # Exercise the same locator after an equivalent multiline rewrite.
        units, = [node for node in tree.body if isinstance(node, ast.AnnAssign)
                  and ast.unparse(node.target) == site]
        source = path.read_text(encoding="utf-8")
        literal = ast.get_source_segment(source, units.value)
        formatted = source.replace(literal, "(\n    " + ", ".join(map(repr, _native._STORAGE_UNITS)) + ",\n)")
        assert ast.dump(tree) == ast.dump(ast.parse(formatted))
        path.write_text(formatted, encoding="utf-8")
        check(package, _native)
        tree = ast.parse(formatted)

    scopes = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == site:
            scopes.append(node)
        elif isinstance(node, ast.AnnAssign) and ast.unparse(node.target) == site:
            scopes.append(node)
        elif isinstance(node, ast.Assign) and any(ast.unparse(target) == site for target in node.targets):
            scopes.append(node)
    scope, = scopes
    matches = []
    for node in ast.walk(scope):
        if isinstance(node, (ast.Tuple, ast.Dict)):
            items = node.keys if isinstance(node, ast.Dict) else node.elts
            if all(isinstance(item, ast.Constant) for item in items):
                if tuple(item.value for item in items) == getattr(_native, key):
                    matches.append(node)
    literal_node, = matches
    items = literal_node.keys if isinstance(literal_node, ast.Dict) else literal_node.elts
    if change == "delete":
        items.pop()
    elif change == "add":
        items.append(ast.Constant("extra"))
    elif change == "reorder":
        items[0], items[1] = items[1], items[0]
    elif change == "duplicate":
        items[1] = items[0]
    elif change == "remove_site":
        assignment, = [node for node in scope.body if isinstance(node, ast.Assign) and node.value is literal_node]
        scope.body.remove(assignment)
    else:
        items[0] = ast.Constant("other")
    path.write_text(ast.unparse(tree), encoding="utf-8")
    with pytest.raises(ValueError, match=key):
        check(package, _native)


@pytest.mark.parametrize("key", ["FUTURE_CHOICES", "_FUTURE_CHOICES"])
@pytest.mark.parametrize("change,value", [
    ("runtime", ("new",)),
    ("stub", None),
    ("both", ("new",)),
    ("empty", ()),
    ("mixed", (1, "new")),
])
def test_unclassified_native_vocabulary(tmp_path, key, change, value):
    from rstimes import _native

    check = runpy.run_path(str(TOOLS / "check_typing.py"))["check_public_slots"]
    package = shutil.copytree(PACKAGE, tmp_path / "rstimes")
    native = ModuleType("native")
    vars(native).update(vars(_native))
    if value is not None:
        setattr(native, key, value)
    if change in ("stub", "both"):
        with (package / "_native.pyi").open("a", encoding="utf-8") as stream:
            stream.write(f"\n{key}: tuple[str, ...]\n")
    with pytest.raises(ValueError, match=key):
        check(package, native)


@pytest.mark.parametrize("change", ["missing", "wrong_type", "bad_item", "empty", "repeat"])
def test_native_vocabulary_inventory(tmp_path, change):
    from rstimes import _native

    check = runpy.run_path(str(TOOLS / "check_typing.py"))["check_public_slots"]
    package = shutil.copytree(PACKAGE, tmp_path / "rstimes")
    native = ModuleType("native")
    vars(native).update(vars(_native))
    path = package / "_native.pyi"
    key = "_STORAGE_UNITS"
    if change == "missing":
        source = path.read_text(encoding="utf-8")
        path.write_text(source.replace("_STORAGE_UNITS: tuple[str, ...]", "_STORAGE_UNITS: int", 1), encoding="utf-8")
    else:
        setattr(native, key, {"wrong_type": 1, "bad_item": (1,), "empty": (), "repeat": ("s", "s")}[change])
    with pytest.raises(ValueError, match=key):
        check(package, native)


def _check_standalone_examples(tmp_path, monkeypatch, examples, *, strict=True):
    import rstimes

    script = TOOLS / "check_public_docs.py"
    main = runpy.run_path(str(script))["main"]
    path = tmp_path / "errors.py"
    source = f'''{examples!r}

class ExampleError(Exception):
    """Synthetic error."""
'''
    path.write_text(source, encoding="utf-8")
    runtime = ModuleType("rstimes.errors")
    exec(compile(source, str(path), "exec"), vars(runtime))
    monkeypatch.setitem(sys.modules, runtime.__name__, runtime)
    monkeypatch.setattr(rstimes, "__file__", str(tmp_path / "__init__.py"))
    monkeypatch.setitem(main.__globals__, "_public_modules", lambda package: ("errors",))
    args = [str(script), "--evidence-dir", str(tmp_path)]
    if strict:
        args.append("--strict-standalone-examples")
    monkeypatch.setattr(sys, "argv", args)
    status = main()
    report = json.loads((tmp_path / "public-docs-audit.json").read_bytes())
    assert report["strict_standalone_examples"] is strict
    assert not report["missing"] and not report["version_link_mismatches"]
    assert status == int(report["example_failures"] > 0)
    return report


@pytest.mark.parametrize("strict, repeat_import, failures", [
    (False, False, 0),
    (True, False, 1),
    (True, True, 0),
])
def test_standalone_example_sections(tmp_path, monkeypatch, strict, repeat_import, failures):
    examples = """Examples
--------
>>> import math
>>> math.isqrt(9)
3

Additional examples
-------------------
"""
    if repeat_import:
        examples += ">>> import math\n"
    examples += ">>> math.isqrt(16)\n4"
    report = _check_standalone_examples(tmp_path, monkeypatch, examples, strict=strict)
    assert report["examples"] == 3 + int(repeat_import)
    assert report["example_blocks"] == (2 if strict else 1)
    assert report["failed_example_blocks"] == report["example_failures"] == failures


@pytest.mark.polars
@pytest.mark.parametrize("register", [False, True])
def test_standalone_accessor_registration(tmp_path, monkeypatch, register):
    import polars as pl
    import rstimes.pldt

    assert hasattr(pl.col("event"), "pldt")
    examples = ">>> import polars as pl\n"
    if register:
        examples += ">>> import rstimes.pldt\n"
    examples += '>>> hasattr(pl.col("event"), "pldt")\nTrue'
    report = _check_standalone_examples(tmp_path, monkeypatch, examples)
    assert report["examples"] == 2 + int(register)
    assert report["example_blocks"] == 1
    assert report["failed_example_blocks"] == report["example_failures"] == int(not register)


def test_wheel_verification_requires_standalone_examples(tmp_path):
    run_lane = runpy.run_path(str(TOOLS / "verify_wheel.py"))["_run_public_docs_lane"]
    matrix = runpy.run_path(str(TOOLS / "distribution_manifest.py"))["release_matrix"]()
    positions = [(row["platform"]["id"], row["python"]["minor"], row["python"]["free_threaded"])
                 for row in matrix["include"]]
    target = ("macos-arm64", "3.13", False)
    assert target in positions
    interpreter = tmp_path / "python"
    commands = []

    def environment(label, requirements):
        assert Path(requirements).resolve() == (ROOT / "requirements-typing.txt").resolve()
        return interpreter

    def capture(label, argv):
        commands.append(list(map(str, argv)))

    for mode in ("full", "pilot", "public", "sdist"):
        for position in [*positions, ("macos-arm64", "3.13", True)]:
            commands.clear()
            selected = run_lane(mode, *position, tmp_path, environment, capture)
            if mode != "full" or position != target:
                assert selected is None
                assert not commands
                continue
            assert selected == interpreter
            command, = commands
            assert command[0] == str(interpreter)
            assert set(command[1:3]) == {"-I", "-B"}
            assert Path(command[3]).samefile(TOOLS / "check_public_docs.py")
            assert "--strict-standalone-examples" in command[4:]
            evidence = command.index("--evidence-dir", 4) + 1
            assert Path(command[evidence]).resolve() == (tmp_path / "public-docs").resolve()
