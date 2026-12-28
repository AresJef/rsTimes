"""Check installed contracts and active Python code with pinned Pyright only.

The default gate checks native signatures, direct FFI calls and the installed
public type surface. Full mode also checks the active source, tools and demos
against the recorded diagnostic and exception manifests.
"""
from __future__ import annotations

import argparse
import ast
from collections import Counter
from collections.abc import Callable, Sequence
from datetime import date, datetime, timedelta
import hashlib
from importlib import import_module
from importlib.util import find_spec
import inspect
import io
from itertools import product
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import tokenize
from types import ClassMethodDescriptorType, ModuleType
from typing import NotRequired, TypedDict, cast

ROOT = Path(__file__).resolve().parents[1]
PYRIGHT_VERSION = "1.1.414"
NODE_VERSION = "v26.7.0"


def _fixture_expectations(source: Path) -> dict[int, tuple[list[str], str]]:
    """Bind each trailing marker to a real statement in this fixture."""
    text = source.read_text(encoding="utf-8")
    statements = {node.lineno for node in ast.walk(ast.parse(text)) if isinstance(node, ast.stmt)}
    expected = {}
    for token in tokenize.generate_tokens(io.StringIO(text).readline):
        if token.type != tokenize.COMMENT or not token.string.startswith("# expect-error"):
            continue
        line = token.start[0]
        marker = re.fullmatch(r"# expect-error (report\w+(?:,report\w+)*)(?: (.+))?", token.string)
        if not marker or line not in statements:
            raise ValueError(f"{source}:{line}: invalid diagnostic marker")
        expected[line] = (marker[1].split(","), marker[2] or "")
    if bool(expected) != source.name.endswith("_invalid.py"):
        raise ValueError(f"{source}: negative fixtures require markers and positives forbid them")
    return expected


def _fixtures() -> list[Path]:
    directory = ROOT / "tests/typing"
    positives = sorted(directory.glob("*_valid.py"))
    negatives = sorted(directory.glob("*_invalid.py"))
    if not positives or [p.name.replace("_valid.", "_invalid.") for p in positives] != [
        p.name for p in negatives
    ]:
        raise ValueError("expected paired positive and negative typing fixtures")
    return positives + negatives


# PyO3 publishes these wrapped Rust defaults as Ellipsis in its signature.
_RUST_DEFAULTS = {
    "_pldt_as_unit": {"round_ok"},
    "_pldt_native": {"copy", "round_ok"},
    "_pldt_objects": {"isoformat", "strict"},
    "_pldt_policies": {"expression_mask"},
    "_pldt_prepare_text": {"isoformat", "strict", "expression"},
}
# These overloads use an ellipsis because None is not in their narrowed
# annotation. The actual omitted dtclass value is None.
_DTCLASS_OVERLOADS = {
    ("Callable[..., _DT | None]", "_DT | None"),
}


class _Position(TypedDict):
    """A zero-based position emitted by the pinned checker."""

    line: int
    character: int


class _Range(TypedDict):
    """The source span of one located diagnostic."""

    start: _Position
    end: _Position


class _Diagnostic(TypedDict):
    """One raw diagnostic; startup errors need not have a source position."""

    file: str
    severity: str
    message: str
    rule: NotRequired[str]
    range: NotRequired[_Range]


class _TypeCompleteness(TypedDict):
    """The installed package identity and public completeness evidence."""

    packageRootDirectory: str
    exportedSymbolCounts: dict[str, int]
    completenessScore: float


class _Report(TypedDict):
    """The JSON boundary of a completed Pyright invocation."""

    version: str
    generalDiagnostics: list[_Diagnostic]
    summary: dict[str, int | float]
    typeCompleteness: NotRequired[_TypeCompleteness]


class _NativeReport(TypedDict):
    """Runtime coverage and identity of the extension under inspection."""

    functions: int
    classes: dict[str, dict[str, int]]
    opaque_type_only_classes: list[str]
    opaque_class_members: dict[str, dict[str, int]]
    call_sites: int
    native: str
    native_sha256: str


def _require_debug() -> None:
    if not __debug__:
        raise RuntimeError("check_typing requires unoptimized Python (disable -O and PYTHONOPTIMIZE)")


def _digest(path: Path) -> str:
    """Identify the exact checked source or installed payload."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _run(command: Sequence[str], output: Path, env: dict[str, str]) -> tuple[int, _Report]:
    """Retain raw diagnostics from the pinned executable, including failures."""
    _require_debug()
    result = subprocess.run(command, cwd=tempfile.gettempdir(), env=env,
                            text=True, capture_output=True, check=False)
    output.with_suffix(".stderr.txt").write_text(result.stderr)
    output.write_text(result.stdout)
    if result.returncode not in (0, 1):
        raise RuntimeError(f"Pyright could not complete: {result.returncode}: {result.stderr}")
    report = cast(_Report, json.loads(result.stdout))
    if report["version"] != PYRIGHT_VERSION:
        raise AssertionError(report.get("version"))
    return result.returncode, report


def _errors(report: _Report) -> list[_Diagnostic]:
    """Keep the engine's actual error diagnostics; warnings remain in raw JSON."""
    return [item for item in report["generalDiagnostics"] if item["severity"] == "error"]



def _read_ast(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _literal_default(node: ast.expr | None) -> object:
    if node is None:
        return inspect.Parameter.empty
    if isinstance(node, ast.Name) and node.id == "_UNSET":
        return import_module("rstimes.pydt")._UNSET
    if isinstance(node, ast.Name) and node.id == "Ellipsis":
        return Ellipsis
    try:
        return ast.literal_eval(node)
    except ValueError as error:
        raise ValueError(f"unsupported native default {ast.unparse(node)}") from error


def _declared_signature(args: ast.arguments,
                        resolve: Callable[[ast.expr | None], object] = _literal_default) -> inspect.Signature:
    """Preserve argument kinds and requiredness without evaluating annotations."""
    parameter = inspect.Parameter
    positional = [*args.posonlyargs, *args.args]
    defaults = [None] * (len(positional) - len(args.defaults)) + args.defaults
    parameters = [
        parameter(arg.arg,
                  parameter.POSITIONAL_ONLY if index < len(args.posonlyargs)
                  else parameter.POSITIONAL_OR_KEYWORD,
                  default=resolve(defaults[index]))
        for index, arg in enumerate(positional)
    ]
    if args.vararg:
        parameters.append(parameter(args.vararg.arg, parameter.VAR_POSITIONAL))
    parameters.extend(parameter(arg.arg, parameter.KEYWORD_ONLY,
                                default=resolve(default))
                      for arg, default in zip(args.kwonlyargs, args.kw_defaults))
    if args.kwarg:
        parameters.append(parameter(args.kwarg.arg, parameter.VAR_KEYWORD))
    return inspect.Signature(parameters)


def _runtime_signature(location: str, value: object) -> inspect.Signature:
    try:
        return inspect.signature(cast(Callable[..., object], value))
    except (TypeError, ValueError) as error:
        text = getattr(value, "__text_signature__", None)
        # PyO3 exposes a Rust parameter named "class" as a keyword-capable
        # argument. Python cannot spell that keyword in a call or a def. The
        # stubs use cls and make the prefix positional-only to express this.
        if isinstance(text, str) and (match := re.search(r"(?<=[(,]) *class(?=[=,)])", text)):
            end = text.find(",", match.end())
            if end == -1:
                end = text.rindex(")")
                suffix = ", /)"
            else:
                suffix = ", /" + text[end:]
            declaration = ast.parse(f"def f{text[:match.start()]} cls{text[match.end():end]}{suffix}: ...")
            node = declaration.body[0]
            if not isinstance(node, ast.FunctionDef):
                raise AssertionError(f"{location}: invalid signature declaration")
            return _declared_signature(node.args)
        raise ValueError(f"{location}: no usable runtime signature ({text!r})") from error


def _default_identity(value: object) -> object:
    if value is inspect.Parameter.empty:
        return value
    # Bool and int compare equal in Python, as do positive and negative zero.
    return type(value), value.hex() if isinstance(value, float) else value


def _signature_shape(signature: inspect.Signature, *, receiver: bool = False) -> inspect.Signature:
    parameters = list(signature.parameters.values())[int(receiver):]
    return inspect.Signature([
        parameter.replace(
            name=f"positional_{index}" if parameter.kind == parameter.POSITIONAL_ONLY else parameter.name,
            default=_default_identity(parameter.default),
            annotation=parameter.empty,
        )
        for index, parameter in enumerate(parameters)
    ])


def _compare_signature(location: str, value: object, declaration: ast.FunctionDef,
                       *, runtime_receiver: bool = False, stub_receiver: bool = False) -> None:
    actual = _runtime_signature(location, value)
    if location == "Delta.__reduce_ex__":
        # The implementation exposes the internal keyword _protocol. The
        # public protocol declares one positional argument, as used by pickle.
        parameters = list(actual.parameters.values())
        if (len(parameters) == 2 and parameters[1].name == "_protocol"
                and parameters[1].kind == inspect.Parameter.POSITIONAL_OR_KEYWORD):
            parameters[1] = parameters[1].replace(kind=inspect.Parameter.POSITIONAL_ONLY)
            actual = actual.replace(parameters=parameters)
    expected = _declared_signature(declaration.args)
    actual_parameters = list(actual.parameters.values())[int(runtime_receiver):]
    expected_parameters = list(expected.parameters.values())[int(stub_receiver):]
    for runtime_arg, stub_arg in zip(actual_parameters, expected_parameters):
        if runtime_arg.default is not Ellipsis and stub_arg.default is not Ellipsis:
            continue
        if (runtime_arg.default is Ellipsis and stub_arg.default is Ellipsis
                and runtime_arg.name in _RUST_DEFAULTS.get(location, set())
                and stub_arg.name == runtime_arg.name):
            continue
        if (location in {"parse", "parse_str"} and stub_arg.name == runtime_arg.name == "dtclass"
                and stub_arg.default is Ellipsis and runtime_arg.default is None
                and declaration.returns is not None and any(
                    arg.arg == "dtclass" and arg.annotation is not None
                    and (ast.unparse(arg.annotation), ast.unparse(declaration.returns)) in _DTCLASS_OVERLOADS
                    for arg in declaration.args.args)):
            expected = expected.replace(parameters=[
                param.replace(default=None) if param.name == "dtclass" else param
                for param in expected.parameters.values()
            ])
            continue
        raise ValueError(f"{location}.{stub_arg.name}: unexpected ellipsis default "
                         f"(stub {stub_arg.default!r}, runtime {runtime_arg.default!r})")
    if _signature_shape(actual, receiver=runtime_receiver) != _signature_shape(expected, receiver=stub_receiver):
        raise ValueError(f"{location}: stub signature {expected} differs from runtime {actual}")


def _compare_overloads(name: str, value: object, variants: list[ast.FunctionDef]) -> None:
    """A required final dtclass can be supplied positionally or by keyword."""
    if name not in {"parse", "parse_str"}:
        for node in variants:
            _compare_signature(name, value, node)
        return

    runtime = list(_runtime_signature(name, value).parameters.values())
    parameter = inspect.Parameter
    if (len(runtime) != 9 or runtime[-1].name != "dtclass" or runtime[-1].default is not None
            or any(arg.kind != parameter.POSITIONAL_OR_KEYWORD for arg in runtime)):
        raise ValueError(f"{name}: unexpected runtime dtclass signature")
    positional = [arg.replace(kind=parameter.POSITIONAL_ONLY, default=parameter.empty) for arg in runtime]
    keyword = [*runtime[:-1], runtime[-1].replace(kind=parameter.KEYWORD_ONLY, default=parameter.empty)]
    remaining = {"positional": positional, "keyword": keyword}
    complete = {"None": "datetime.datetime", "Callable[..., _DT | None]": "_DT | None"}
    annotations = set()
    for node in variants:
        if not any(ast.unparse(decorator) == "overload" for decorator in node.decorator_list):
            raise ValueError(f"{name}: missing overload decorator")
        args = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
        if not args or args[-1].arg != "dtclass" or node.returns is None:
            raise ValueError(f"{name}: missing dtclass or return annotation")
        kind = ast.unparse(args[-1].annotation) if args[-1].annotation else ""
        result = ast.unparse(node.returns)
        annotations.add(tuple(ast.unparse(arg) for arg in args[:-1]))
        if kind != "type[_DT]":
            if complete.pop(kind, None) != result:
                raise ValueError(f"{name}: unexpected dtclass overload")
            _compare_signature(name, value, node)
            continue
        declared = _declared_signature(node.args)
        mode = "keyword" if node.args.kwonlyargs else "positional"
        expected = remaining.pop(mode, None)
        if (expected is None or result != "_DT" or list(declared.parameters) != [arg.name for arg in runtime]
                or _signature_shape(declared) != _signature_shape(inspect.Signature(expected))):
            raise ValueError(f"{name}: inconsistent {mode} dtclass overload {declared}")
    if remaining or complete or len(annotations) != 1:
        raise ValueError(f"{name}: incomplete or inconsistent dtclass overload coverage")


def _definition_groups(tree: ast.Module | ast.ClassDef) -> dict[str, list[ast.FunctionDef]]:
    groups: dict[str, list[ast.FunctionDef]] = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            groups.setdefault(node.name, []).append(node)
    return groups


def _stub_binding(node: ast.FunctionDef) -> str:
    decorators = {ast.unparse(decorator) for decorator in node.decorator_list}
    binding = decorators & {"classmethod", "staticmethod", "property"}
    if len(binding) > 1:
        raise ValueError(f"{node.name}: conflicting binding decorators {sorted(binding)}")
    return next(iter(binding), "method")


def _slot_matches_base(location: str, value: object, base: type, key: str) -> bool:
    reference = getattr(base, key)
    return (_signature_shape(_runtime_signature(location, value))
            == _signature_shape(_runtime_signature(f"{base.__name__}.{key}", reference)))


def check_pydt_signature(node: ast.FunctionDef, public: type) -> None:
    """Check the raw descriptor and the signature exposed after binding."""
    key = node.name
    location = f"Pydt.{key}"
    expected = _declared_signature(node.args)
    if key == "replace":
        sentinel = import_module("rstimes.pydt")._UNSET
        actual = _runtime_signature(location, public.replace)
        if (expected.parameters["tzinfo"].default is not sentinel
                or actual.parameters["tzinfo"].default is not sentinel):
            raise ValueError("Pydt.replace.tzinfo must default to _UNSET")

    if key in vars(public):
        descriptor = vars(public)[key]
        binding = _stub_binding(node)
        if isinstance(descriptor, property):
            if (binding != "property" or descriptor.fget is None
                    or descriptor.fset is not None or descriptor.fdel is not None
                    or str(expected) != "(self)"):
                raise ValueError(f"{location}: expected a read-only property")
            return
        if key in {"weekday", "isoweekday"}:
            # datetime exposes self as positional-only, unlike the public stub.
            if (descriptor is not getattr(datetime, key) or binding != "method"
                    or str(expected) not in {"(self)", "(self, /)"}
                    or str(_runtime_signature(location, descriptor)) != "(self, /)"):
                raise ValueError(f"{location}: expected datetime method with only self")
        else:
            # Python implicitly wraps an undecorated __new__ in staticmethod.
            if key == "__new__":
                if not isinstance(descriptor, staticmethod) or binding != "method":
                    raise ValueError(f"{location}: expected implicit staticmethod")
            elif isinstance(descriptor, classmethod):
                if binding != "classmethod":
                    raise ValueError(f"{location}: expected classmethod")
            elif not inspect.isfunction(descriptor) or binding != "method":
                raise ValueError(f"{location}: expected {binding}")
            method = descriptor.__func__ if isinstance(descriptor, (classmethod, staticmethod)) else descriptor
            _compare_signature(location, method, node)
        _compare_signature(location, getattr(public(2024, 1, 1), key), node, stub_receiver=key != "__new__")
        return

    descriptor = vars(public.__base__)[key]
    class_method = isinstance(descriptor, ClassMethodDescriptorType)
    receiver = "cls" if class_method else "self"
    if not node.args.posonlyargs or node.args.posonlyargs[0].arg != receiver:
        raise ValueError(f"{location}: expected positional-only {receiver}")
    if inspect.isgetsetdescriptor(descriptor):
        if _stub_binding(node) != "property" or len(expected.parameters) != 1:
            raise ValueError(f"{location}: expected a property")
        return
    raw = _runtime_signature(location, descriptor)
    parameters = list(raw.parameters.values())
    if (parameters[0].kind != inspect.Parameter.POSITIONAL_ONLY
            or parameters[0].name != ("type" if class_method else "self")
            or list(raw.parameters)[1:] != list(expected.parameters)[1:]):
        raise ValueError(f"{location}: unexpected receiver or business parameters {raw}")
    _compare_signature(location, descriptor, node)
    _compare_signature(location, getattr(public(2024, 1, 1), key), node, stub_receiver=True)


def _check_native_class(name: str, value: type, declaration: ast.ClassDef) -> dict[str, int]:
    definitions = _definition_groups(declaration)
    # Extension constructors use generated tp_new/tp_init descriptors with
    # generic *args/**kwargs. inspect.signature(type) is PyO3's advertised API.
    constructors = [node for name in ("__new__", "__init__") for node in definitions.pop(name, [])]
    for node in constructors:
        _compare_signature(f"{name} constructor", value, node, stub_receiver=True)
    properties = {key for key, variants in definitions.items()
                  if all(_stub_binding(node) == "property" for node in variants)}
    descriptors = vars(value)
    actual_properties = {key for key, obj in descriptors.items()
                         if inspect.isgetsetdescriptor(obj) or isinstance(obj, property)}
    # CPython adds these structural getsets where supported.
    actual_properties -= {"__dict__", "__weakref__"}
    if actual_properties != properties:
        raise ValueError(f"{name}: native properties missing from stub {sorted(actual_properties - properties)}"
                         f"; missing from runtime {sorted(properties - actual_properties)}")
    for key in properties:
        getter, = definitions.pop(key)
        parameters = tuple(_declared_signature(getter.args).parameters.values())
        if (len(parameters) != 1 or parameters[0].kind not in (
                inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
                or parameters[0].default is not inspect.Parameter.empty):
            raise ValueError(f"{name}.{key}: property must declare exactly one required receiver")
    actual_methods = {
        key: obj for key, obj in descriptors.items()
        if (inspect.ismethoddescriptor(obj) or inspect.isbuiltin(obj)
            or isinstance(obj, (classmethod, staticmethod)))
        and key not in ("__new__", "__init__")
    }
    inherited_slots = set()
    constructor_inherits_datetime = name == "_PydtBase"
    if constructor_inherits_datetime:
        # The stub inherits datetime’s constructor and public slot signatures.
        if value.__bases__ != (datetime,) or "__new__" in descriptors or "__init__" in descriptors:
            raise ValueError(f"{name}: expected the inherited datetime constructor")
        # datetime.__text_signature__ can be None on 3.13/3.14. It is available
        # from 3.15. Remove this guard when the minimum Python is >= 3.15.
        if getattr(datetime, "__text_signature__", None) and (
            _signature_shape(_runtime_signature(name, value))
            != _signature_shape(_runtime_signature("datetime", datetime))
        ):
            raise ValueError(f"{name}: inherited datetime constructor signature changed")
        for key in ("__hash__", "__lt__", "__le__", "__eq__", "__ne__", "__gt__", "__ge__"):
            if not _slot_matches_base(f"{name}.{key}", actual_methods[key], datetime, key):
                raise ValueError(f"{name}.{key}: inherited datetime signature changed")
            inherited_slots.add(key)
            del actual_methods[key]
    if name == "Delta":
        # The rich-comparison slot installs all six descriptors, including the
        # four generated ordering placeholders that return NotImplemented.
        for key in ("__lt__", "__le__", "__gt__", "__ge__"):
            if inspect.ismethoddescriptor(actual_methods.get(key)) and key not in definitions:
                if not _slot_matches_base(f"{name}.{key}", actual_methods[key], object, key):
                    raise ValueError(f"{name}.{key}: generated ordering signature changed")
                inherited_slots.add(key)
                del actual_methods[key]
    if actual_methods.keys() != definitions.keys():
        raise ValueError(f"{name}: native methods missing from stub {sorted(actual_methods.keys() - definitions.keys())}"
                         f"; missing from runtime {sorted(definitions.keys() - actual_methods.keys())}")
    for key, variants in definitions.items():
        obj = actual_methods[key]
        method = obj.__func__ if isinstance(obj, (classmethod, staticmethod)) else obj
        if isinstance(obj, (classmethod, ClassMethodDescriptorType)):
            binding = "classmethod"
        elif isinstance(obj, staticmethod):
            binding = "staticmethod"
        else:
            binding = "method"
        receiver = binding != "staticmethod"
        for node in variants:
            if _stub_binding(node) != binding:
                raise ValueError(f"{name}.{key}: stub binding {_stub_binding(node)} differs from runtime {binding}")
            _compare_signature(f"{name}.{key}", method, node, runtime_receiver=receiver, stub_receiver=receiver)
    return {"methods": len(actual_methods), "properties": len(properties),
            "inherited_or_generated_slots": len(inherited_slots),
            "constructor_declarations": len(constructors)}


def _native_imports(tree: ast.Module) -> dict[str, str]:
    """Resolve the package's direct native imports and their local aliases."""
    imports = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if (node.level and node.module == "_native") or node.module == "rstimes._native":
                imports.update((alias.asname or alias.name, alias.name) for alias in node.names)
            elif (node.level and node.module is None) or node.module == "rstimes":
                imports.update((alias.asname or alias.name, "") for alias in node.names if alias.name == "_native")
        elif isinstance(node, ast.Import):
            imports.update((alias.asname or "rstimes._native", "")
                           for alias in node.names if alias.name == "rstimes._native")
    if "*" in imports:
        raise ValueError("wildcard _native imports cannot be checked")
    return imports


def _keyword_options(value: ast.expr, owners: dict[ast.AST, ast.AST]) -> list[dict[str, ast.expr]]:
    """Recover literal keyword layouts, including branch-assigned local dicts."""
    candidates: list[ast.expr] = [value]
    if isinstance(value, ast.Name):
        scope: ast.AST = value
        while scope in owners and not isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):
            scope = owners[scope]
        if not isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):
            raise ValueError(f"dynamic keyword mapping {value.id}")
        candidates = []
        for node in ast.walk(scope):
            if not isinstance(node, ast.Name) or node.id != value.id or node is value:
                continue
            assignment = owners[node]
            if (isinstance(node.ctx, ast.Store) and isinstance(assignment, (ast.Assign, ast.AnnAssign))
                    and isinstance(assignment.value, ast.Dict) and assignment.lineno < value.lineno):
                candidates.append(assignment.value)
            else:
                raise ValueError(f"dynamic keyword mapping {value.id}")
    results = []
    for candidate in candidates:
        if not isinstance(candidate, ast.Dict):
            raise ValueError("cannot statically bind expanded keywords")
        options = {}
        for key, item in zip(candidate.keys, candidate.values):
            if not isinstance(key, ast.Constant) or not isinstance(key.value, str):
                raise ValueError("cannot statically bind non-literal keyword")
            options[key.value] = item
        results.append(options)
    if not results:
        raise ValueError("no local literal keyword layout")
    return results


def _bind_native_calls(package: Path, signatures: dict[str, list[inspect.Signature]]) -> int:
    """Bind each direct call through a native symbol or module import."""
    count = 0
    for path in sorted(package.rglob("*.py")):
        tree = _read_ast(path)
        imports = _native_imports(tree)
        if not imports:
            continue
        owners = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
        for call in ast.walk(tree):
            if not isinstance(call, ast.Call):
                continue
            parts = ast.unparse(call.func).split(".")
            name = None
            for index in range(1, len(parts) + 1):
                alias = ".".join(parts[:index])
                if alias in imports:
                    name = ".".join(part for part in (imports[alias], *parts[index:]) if part)
                    break
            if not name:
                continue
            location = f"{path.relative_to(package)}:{call.lineno}: {name}"
            try:
                if any(isinstance(arg, ast.Starred) for arg in call.args):
                    raise ValueError("cannot statically bind starred arguments")
                alternatives = [_keyword_options(keyword.value, owners) if keyword.arg is None
                                else [{keyword.arg: keyword.value}] for keyword in call.keywords]
                for layout in product(*alternatives):
                    kwargs = {}
                    for group in layout:
                        if kwargs.keys() & group.keys():
                            raise ValueError("duplicate keyword across arguments")
                        kwargs.update(group)
                    errors = []
                    for signature in signatures.get(name, []):
                        try:
                            signature.bind(*call.args, **kwargs)
                        except TypeError as error:
                            errors.append(str(error))
                        else:
                            break
                    else:
                        raise ValueError("; ".join(errors) or "missing callable stub declaration")
            except ValueError as error:
                raise ValueError(f"{location}: {error}") from error
            count += 1
    return count


def _opaque_native_classes(native: ModuleType) -> dict[str, type]:
    """Obtain the non-exported carrier classes from their actual native factories."""
    epoch = date(1970, 1, 1)
    pddt_policy = native._pddt_policies("raise", "raise")
    pldt_policy = native._pldt_policies("raise", "raise")
    instances = {
        "_PddtIntegers": native._pddt_integers(1, False, "Pddt", "day"),
        "_PddtParts": native._pddt_parts(epoch, str, False, False, "Pddt.combine"),
        "_PddtOperand": native._pddt_operand(timedelta(days=1), False, 1, "Pddt.__add__"),
        "_PddtRangeEndpoints": native._pddt_range_endpoints("1970-01-01", None, pddt_policy),
        "_PldtOperand": native._pldt_operand_objects(
            native.Delta(days=1), False, False, False, False, "Pldt.__add__"),
        "_PldtParts": native._pldt_parts_objects(epoch, str, False, False, False),
        "_PldtRangeEndpoints": native._pldt_range_endpoints(
            "1970-01-01", None, pldt_policy, None, None, None, False, None, None, None, True, False, None),
        "_PldtOutputContext": native._pldt_output_prepare(0, False, "T", "auto", None, "Pldt.toordinal"),
        "_PldtPeriodContext": native._pldt_period_prepare("fsp", None, 1, 0, False, "Pldt.fsp"),
        "_RangeFrequency": native._pldt_frequency("1h"),
        "_StrftimeContext": native._strftime_prepare("%Y"),
        "_StrptimeFormat": native._strptime_compile("%Y"),
    }
    classes = {name: type(value) for name, value in instances.items()}
    for name, cls in classes.items():
        if cls.__name__ != name:
            raise ValueError(f"{name}: native factory returned {cls.__name__}")
    return classes


def _pddt_members(tree: ast.Module, name: str, *, stub: bool) -> dict[str, list[ast.FunctionDef]]:
    """Account for every class statement before comparing callable members."""
    owner, = [node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == name]
    body: list[ast.stmt] = []
    for node in owner.body:
        if (isinstance(node, ast.If) and not node.orelse
                and ast.unparse(node.test) in {"TYPE_CHECKING", "typing.TYPE_CHECKING"}):
            body.extend(node.body)
        else:
            body.append(node)

    methods: dict[str, list[ast.FunctionDef]] = {}
    fields = []
    slots = []
    for node in body:
        if node is owner.body[0] and ast.get_docstring(owner, clean=False) is not None:
            continue
        if isinstance(node, ast.FunctionDef):
            if node.type_params:
                raise ValueError(f"{name}.{node.name}: unsupported method type parameters")
            methods.setdefault(node.name, []).append(node)
        elif isinstance(node, ast.AnnAssign) and name == "Pddt":
            fields.append(ast.unparse(node))
        elif isinstance(node, ast.Assign) and name == "_PddtNamespace" and not stub:
            slots.append(ast.unparse(node))
        else:
            raise ValueError(f"{name}:{node.lineno}: unsupported class statement {type(node).__name__}")
    if name == "Pddt" and fields != ["_data: _PandasDateTicks"]:
        raise ValueError("Pddt._data: expected static pandas storage declaration")
    if name == "_PddtNamespace" and not stub and slots != ["__slots__ = ('_index',)"]:
        raise ValueError(f"{name}: unsupported class assignment or missing private storage")
    return methods


def _pddt_sentinel(implementation: ast.arguments, stub: ast.arguments) -> None:
    """Validate both spellings before normalizing the cast for AST comparison."""
    for args in (implementation, stub):
        if not args.defaults or not args.args or args.args[-1].arg != "tzinfo":
            raise ValueError("_PddtNamespace.replace.tzinfo: missing default")
    default = implementation.defaults[-1]
    sentinel = stub.defaults[-1]
    if not (isinstance(sentinel, ast.Name) and sentinel.id == "_UNSET"
            and isinstance(default, ast.Call) and isinstance(default.func, ast.Name)
            and default.func.id == "cast" and len(default.args) == 2 and not default.keywords
            and ast.dump(default.args[1]) == ast.dump(sentinel)):
        raise ValueError("_PddtNamespace.replace.tzinfo: expected cast of _UNSET and stub _UNSET")
    implementation.defaults[-1] = sentinel


def _check_pddt_runtime(owner: type, node: ast.FunctionDef, sentinel: object) -> None:
    location = f"{owner.__name__}.{node.name}"
    raw = vars(owner).get(node.name)
    binding = _stub_binding(node)
    if isinstance(raw, property) and raw.fset is None and raw.fdel is None:
        actual_binding, method = "property", raw.fget
    elif isinstance(raw, classmethod):
        actual_binding, method = "classmethod", raw.__func__
    elif node.name == "__new__":
        if not isinstance(raw, staticmethod):
            raise ValueError(f"{location}: expected implicit staticmethod")
        actual_binding, method = "method", raw.__func__
    else:
        actual_binding, method = "method", raw
    if binding != actual_binding or not inspect.isfunction(method):
        raise ValueError(f"{location}: expected {binding}")

    def resolve(default: ast.expr | None) -> object:
        if isinstance(default, ast.Name) and default.id == "_UNSET":
            return sentinel
        return _literal_default(default)

    expected = _declared_signature(node.args, resolve)
    actual = _runtime_signature(location, method)
    if location == "_PddtNamespace.replace" and (
            "tzinfo" not in actual.parameters or actual.parameters["tzinfo"].default is not sentinel):
        raise ValueError(f"{location}.tzinfo: expected _UNSET identity")
    if (list(actual.parameters) != list(expected.parameters)
            or _signature_shape(actual) != _signature_shape(expected)):
        raise ValueError(f"{location}: stub signature {expected} differs from runtime {actual}")
    # The implementation uses postponed annotations on every supported Python.
    annotations = {arg.arg: ast.unparse(arg.annotation) for arg in ast.walk(node.args)
                   if isinstance(arg, ast.arg) and arg.annotation is not None}
    if (node.returns is None or actual.return_annotation != ast.unparse(node.returns)
            or any(param.annotation != annotations.get(key, inspect.Parameter.empty)
                   for key, param in actual.parameters.items())):
        raise ValueError(f"{location}: runtime annotations differ from stub")


def check_pddt_stub(package: Path) -> None:
    """Check the installed pair even in core wheels with no pandas runtime."""
    _require_debug()
    for filename in ("pddt.py", "pddt.pyi"):
        if (package / filename).read_bytes() != (ROOT / "src/rstimes" / filename).read_bytes():
            raise ValueError(f"{filename}: installed bytes differ from source")
    implementation = _read_ast(package / "pddt.py")
    stub = _read_ast(package / "pddt.pyi")
    aliases = [[ast.dump(node) for node in tree.body if isinstance(node, ast.TypeAlias)]
               for tree in (implementation, stub)]
    if aliases[0] != aliases[1]:
        raise ValueError("Pddt: type aliases differ")

    runtime_members: list[tuple[str, ast.FunctionDef]] = []
    arithmetic = {"__add__", "__radd__", "__sub__"}
    for name in ("Pddt", "_PddtNamespace"):
        methods = _pddt_members(implementation, name, stub=False)
        declarations = _pddt_members(stub, name, stub=True)
        if methods.keys() != declarations.keys():
            raise ValueError(f"{name}: differing members {sorted(methods.keys() ^ declarations.keys())}")
        if name == "Pddt":
            if "asi8" not in methods or _stub_binding(methods["asi8"][0]) != "property":
                raise ValueError("Pddt.asi8: expected inherited property")
            if not arithmetic <= methods.keys():
                raise ValueError("Pddt: missing arithmetic overload group")
        elif "replace" not in methods:
            raise ValueError("_PddtNamespace.replace: missing method")
        for key, variants in declarations.items():
            location = f"{name}.{key}"
            method, = methods[key]
            broad = variants[-1]
            if location == "_PddtNamespace.replace":
                _pddt_sentinel(method.args, broad.args)
            if key in arithmetic:
                if (len(variants) != (3 if key == "__sub__" else 2) or method.decorator_list
                        or ast.unparse(broad.args) != "self, other: object"):
                    raise ValueError(f"{location}: invalid overload group or fallback")
                for variant in variants:
                    if ([ast.unparse(d) for d in variant.decorator_list] != ["overload"]
                            or _declared_signature(variant.args) != _declared_signature(method.args)
                            or variant.args.args[-1].annotation is None or variant.returns is None):
                        raise ValueError(f"{location}: invalid overload declaration")
            elif (len(variants) != 1 or [ast.dump(d) for d in method.decorator_list]
                  != [ast.dump(d) for d in broad.decorator_list]):
                raise ValueError(f"{location}: differing decorators or duplicate declarations")
            if (ast.dump(method.args) != ast.dump(broad.args) or method.returns is None
                    or broad.returns is None or ast.dump(method.returns) != ast.dump(broad.returns)):
                raise ValueError(f"{location}: differing arguments or return annotation")
            if location != "Pddt.asi8":
                runtime_members.append((name, broad))

    if find_spec("pandas") is None:
        return
    pandas = import_module("pandas")
    runtime = import_module("rstimes.pddt")
    if runtime.Pddt.asi8 is not pandas.DatetimeIndex.asi8 or "asi8" in vars(runtime.Pddt):
        raise ValueError("Pddt.asi8: expected inherited pandas property")
    if runtime._UNSET is not import_module("rstimes._pddt.ops")._UNSET:
        raise ValueError("rstimes.pddt._UNSET differs from ops._UNSET")
    for name, declaration in runtime_members:
        _check_pddt_runtime(getattr(runtime, name), declaration, runtime._UNSET)


def _aliases(tree: ast.Module) -> dict[str, ast.expr]:
    aliases = {}
    declarations = list(tree.body)
    for item in tree.body:
        if isinstance(item, ast.If) and ast.unparse(item.test) == "TYPE_CHECKING":
            declarations.extend(item.body)
    for node in declarations:
        if isinstance(node, ast.TypeAlias):
            aliases[node.name.id] = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value:
            if ast.unparse(node.annotation) in {"TypeAlias", "typing.TypeAlias"}:
                aliases[node.target.id] = node.value
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            aliases[node.targets[0].id] = node.value
    return aliases


def _branches(node: ast.expr, aliases: dict[str, ast.expr],
              seen: frozenset[str] = frozenset()) -> set[str]:
    """Flatten union members while keeping literal values distinct from open types."""
    if isinstance(node, ast.Name) and node.id in aliases:
        if node.id in seen:
            raise ValueError(f"recursive argument alias {node.id}")
        return _branches(aliases[node.id], aliases, seen | {node.id})
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return _branches(node.left, aliases, seen) | _branches(node.right, aliases, seen)
    if isinstance(node, ast.Subscript):
        kind = ast.unparse(node.value).removeprefix("typing.")
        items = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
        if kind == "Literal":
            return {ast.unparse(item) for item in items}
        if kind == "Iterable":
            elements = _branches(node.slice, aliases, seen)
            return {"Iterable[" + " | ".join(sorted(elements)) + "]"}
        if kind in {"Optional", "Union"}:
            result = {"None"} if kind == "Optional" else set()
            for item in items:
                result.update(_branches(item, aliases, seen))
            return result
    return {ast.unparse(node)}


def _public_inputs(owner: str, stub: bool) -> dict[str, list[dict[str, str]]]:
    """Independent input contracts, grouped by entry and overload in declaration order.

    Plain expressions describe types. Native vocabulary names stand for their
    literal branches. Shared Polars mixins accept Expr before eager projection.
    """
    entries: dict[str, list[dict[str, str]]] = {}

    def bind(methods: str, **fields: str) -> None:
        for method in methods.split():
            entries.setdefault(method, []).append(fields)

    integer = "SupportsIndex"
    number = "SupportsIndex | float | np.float16 | np.float32 | np.float64"
    boolean = "bool | np.bool_"
    optional = "SupportsIndex | None"
    epoch = f"str | _dt.date | np.datetime64 | {number}"
    parse = dict(default=epoch + " | None", yearfirst=boolean + " | None", dayfirst=boolean + " | None",
                 isoformat=boolean, strict=boolean, cfg="Configs | None")
    clock = "hour minute second microsecond"
    fixed = "weeks days hours minutes seconds milliseconds microseconds"
    if not owner:
        bind("to_unix_ms", value="datetime")
        bind("from_unix_ms", value=integer)
        epoch = epoch.replace("_dt.date", "datetime.date")
        parse.update(default=epoch + " | None", ignoretz=boolean)
        for factory in ("None", "type[_DT]", "type[_DT]", "Callable[..., _DT | None]"):
            bind("parse", dtobj=epoch, dtclass=factory, **parse)
            bind("parse_str", dtstr="str", dtclass=factory, **parse)
        bind("parse_to_epoch", dtobj=epoch + " | _PolarsSeries", unit="_STORAGE_UNITS",
             input_unit="_STORAGE_UNITS", **parse)
        bind("parse_to_integer parse_to_float", token="str", strict=boolean, allow_grouping=boolean)
        return entries

    if owner not in {"Configs", "Delta", "Pydt", "Pddt", "Pldt", "_PddtNamespace",
                     "_SeriesNamespace", "_ExprNamespace", "_TransformMethods", "_PeriodMethods",
                     "_QueryMethods", "_OutputMethods"}:
        return entries
    bind("__reduce_ex__", protocol=integer)
    if owner == "Configs":
        bind("__new__ __init__", yearfirst=boolean, dayfirst=boolean)
        bind("__deepcopy__", memo="dict[int, Any]")
        bind("__setstate__", state="tuple[Any, ...]")
        bind("from_parserinfo", info="parserinfo")
        bind("add_tzone del_tzone", key="str")
        bind("set_tzone", keys="set[str] | None")
        for name in ("jump", "pertain", "utc"):
            bind(f"add_{name} del_{name}", token="str")
            bind(f"set_{name}", tokens="set[str] | None")
        for name, fields in (("tzoffset", "hours minutes seconds"), ("month", "month"),
                             ("weekday", "weekday"), ("hms", "flag"), ("ampm", "flag")):
            bind(f"add_{name}", token="str", **dict.fromkeys(fields.split(), integer))
            bind(f"del_{name}", token="str")
            bind(f"set_{name}", mapping="dict[str, _MapValue] | None")
        return entries
    if owner == "Delta":
        fields = "year month day weekday hour minute second millisecond microsecond nanosecond"
        bind("__new__ __init__", years=integer, quarters=integer, months=integer,
             **dict.fromkeys((fixed + " nanoseconds").split(), number), **dict.fromkeys(fields.split(), optional))
        bind("from_relativedelta", rd="relativedelta")
        bind("to_timedelta", start="date | datetime | None")
        bind("apply_many", values="Iterable[object]")
        bind("__eq__ __ne__", o="object")
        bind("__setstate__", state="object")
        duration = "timedelta | relativedelta | np.timedelta64"
        bind("__add__ __radd__ __rsub__", o="TypeVar('_DateT', bound=date)")
        bind("__add__ __sub__", o=duration + " | Delta")
        bind("__radd__ __rsub__", o=duration)
        bind("__add__ __radd__ __rsub__", o="np.datetime64")
        return entries

    scalar = owner == "Pydt"
    pandas = owner in {"Pddt", "_PddtNamespace"}
    expr = owner in {"_ExprNamespace", "_TransformMethods", "_QueryMethods"}
    namespace = owner in {"_SeriesNamespace", "_ExprNamespace"}
    projection = " | pl.Expr" if expr else ""
    series = "_PolarsSeries" if pandas else "pl.Series"
    columns = f"np.ndarray | pd.Series | pd.Index | pd.api.extensions.ExtensionArray | {series}"
    missing = "None | _NAType | _NaTType"

    def batch(element: str, carriers: str) -> str:
        return f"{element} | Iterable[{element}] | {carriers}{projection}"

    def factory_input(element: str) -> str:
        return element if scalar else batch(f"{element} | {missing}", columns)

    def argument(element: str) -> str:
        return element if scalar else batch(element, columns if pandas else "np.ndarray | pl.Series")

    zone = "str | _dt.tzinfo | None" if scalar or pandas else "str | _dt.timezone | ZoneInfo | None"
    policies: dict[str, str] = {}
    if not scalar:
        mask = batch(boolean, columns)
        policies = dict(ambiguous=f"_AMBIGUOUS_STRATEGIES | {mask}",
                        nonexistent="_NONEXISTENT_STRATEGIES | _dt.timedelta")
        clock += " nanosecond"
        fixed += " nanoseconds"
    date_fields = dict.fromkeys(["year", "month", "day"], argument(optional))
    time_fields = dict.fromkeys(clock.split(), argument(optional))
    bind("replace", **date_fields, **time_fields, tzinfo=zone,
         **({"fold": optional + " | np.bool_"} if scalar else policies))
    if owner == "_PddtNamespace":
        bind("__init__", index="TypeVar('_PddtT', bound=Pddt)")
        return entries

    bind("to_date", **date_fields)
    bind("to_time", **time_fields)
    bind("to_datetime", **date_fields, **time_fields)
    bind("add sub", **dict.fromkeys(("years quarters months " + fixed).split(), argument(integer)))
    bind("to_day", offset=argument(integer))
    for period in ("year", "quarter", "month", "weekday"):
        selection = {}
        if period != "weekday":
            selection["day"] = argument(optional)
        if period in {"year", "weekday"}:
            selection["month" if period == "year" else "weekday"] = argument(optional + " | str")
        if period == "quarter":
            selection["month"] = argument(optional)
        bind(f"to_{period}", offset=argument(integer), **selection)
        bind(f"to_curr_{period} to_next_{period} to_prev_{period}", **selection)
    for field in ("year", "quarter", "day", "month", "weekday"):
        role = integer + " | str" if field in {"month", "weekday"} else integer
        bind(f"is_{field}", **{field: argument(role)})
    bind("leap_bt_year", year=argument(integer))
    bind("fsp", precision=integer)
    bind("snap to_first_of to_last_of to_start_of to_end_of is_first_of is_last_of is_start_of is_end_of", unit="str")
    bind("month_name weekday_name", locale="str | None")
    bind("tomicroseconds toseconds", utc=boolean)
    bind("strftime", format="str")
    bind("isoformat", sep="str", timespec="_ISO_TIMESPECS")
    bind("diff", dtobj=factory_input(epoch), unit="_PYDT_DIFF_UNITS" if scalar else "_DIFF_UNITS",
         absolute=boolean, inclusive="_DIFF_INCLUSIVE")
    frequency = "str | _dt.timedelta | pd.DateOffset"
    rounding = "str | _dt.timedelta | Day | Hour | Minute | Second | Milli | Micro | Nano"
    bind("round ceil floor", freq="_PYDT_ROUND_FREQS" if scalar else frequency if pandas else rounding)
    bind("tz_convert", tz=zone)
    bind("astimezone tz_localize", tz=zone, **policies)
    bind("tz_switch", targ_tz=zone, base_tz=zone, naive=boolean, **policies)

    options: dict[str, str] = {}
    duration = "Delta | _dt.timedelta | np.timedelta64"
    if scalar:
        bind("__new__", **dict.fromkeys(("year month day " + clock).split(), integer),
             tzinfo=zone, fold="SupportsIndex | np.bool_")
        bind("__replace__", changes="Unpack[_ReplaceFields]")
        bind("__format__", fmt="str")
        bind("parse", dtobj=epoch, ignoretz=boolean, **parse)
        bind("now", tz=zone)
        bind("fromdate", date="_dt.date", tz=zone)
        bind("fromisoformat", dtstr="str")
        bind("strptime", dtstr="str", fmt="str", cfg="Configs | None")
        bind("combine", date=epoch + " | None", time=epoch + " | _dt.time | None", tz=zone)
        bind("__setstate__", state="dict[str, object] | tuple[dict[str, object] | None, dict[str, object] | None] | None")
        bind("__sub__", other="_dt.datetime | _dt.date | str | np.datetime64")
        bind("__add__ __radd__ __sub__", other=duration + " | relativedelta")
    else:
        unit = "_STORAGE_UNITS" if pandas else "_POLARS_STORAGE_UNITS"
        options["unit"] = unit + " | None"
        if owner != "_ExprNamespace":
            options["name"] = "Hashable | None" if pandas else "str | None"
        bind("as_unit", unit=unit, round_ok=boolean)
        bind("add_delta sub_delta", delta="Delta | Iterable[Delta] | np.ndarray | pl.Series")
        if namespace:
            bind("__init__", **({"expr": "pl.Expr"} if expr else {"series": "pl.Series"}))
        else:
            tick = f"str | _dt.date | np.datetime64 | SupportsIndex | {missing}"
            bind("today utcnow", size=integer, **options)
            bind("now", size=integer, tz=zone, **options)
            endpoint = "str | _dt.date | np.datetime64 | SupportsIndex | None"
            bind("date_range", start=endpoint, end=endpoint, periods=optional, freq=frequency + " | None",
                 tz=zone, normalize=boolean, inclusive="_DATE_RANGE_INCLUSIVE", **options, **policies,
                 **parse)
            parse["data"] = f"Iterable[{tick}] | {columns}"
            if pandas:
                parse["freq"] = "object"
            bind("copy", name=options["name"], deep=boolean)
            bind("__deepcopy__", memo="dict[int, object]" if pandas else "dict[int, Any] | None")
            bind("__setstate__", state="object")
            if stub:
                bind("__add__ __radd__ __sub__", other=duration)
                dates = "_dt.date | np.datetime64 | pd.DatetimeIndex"
                bind("__sub__", other=dates if pandas else dates + " | Pldt")
            bind("__add__ __radd__ __sub__", other="object" if pandas else "Any")
            if not pandas:
                bind("to_numpy", writable=boolean, allow_copy=boolean, allow_nat_collision=boolean)
                bind("to_pandas", use_pyarrow_extension_array=boolean, allow_nat_collision=boolean, kwargs="Any")
                bind("__array__", dtype="Any", copy="bool | None")
                bind("__array_ufunc__", ufunc="Any", method="Any", inputs="Any", kwargs="Any")
        if not expr:
            parse["copy"] = boolean
        constructor = "__new__" if pandas else "__init__"
        bind("parse" if namespace else f"parse {constructor}", tz=zone, **parse, **options, **policies)

    # Namespace factories take their first operand from the receiver.
    if not scalar and not namespace:
        options["size"] = optional
    stamp = {} if namespace else {"ts": factory_input(number)}
    bind("utcfromtimestamp", **stamp, **options)
    bind("fromtimestamp", tz=zone, **stamp, **options)
    options.update(tz=zone, **policies)
    for method, field, role in (("fromseconds", "seconds", number), ("frommicroseconds", "us", integer),
                                ("fromdatetime", "dt", "_dt.datetime")):
        bind(method, **options, **({} if namespace else {field: factory_input(role)}))
    if not namespace:
        numpy_date = factory_input("np.datetime64")
        if owner == "Pldt":
            numpy_date = batch(f"np.datetime64 | {missing}", "np.ndarray")
        bind("fromdatetime64", dt64=numpy_date, **options)
    if not scalar:
        bind("fromdate", **options, **({} if namespace else {"dt": factory_input("_dt.date")}))
        text = {} if namespace else {"dtstr": factory_input("str")}
        bind("fromisoformat", **text, **options)
        bind("strptime", fmt="str", cfg="Configs | None", **text, **options)
        bind("combine", time=factory_input(epoch + " | _dt.time"), **options,
             **({} if namespace else {"date": factory_input(epoch)}))
        if not pandas:
            options["unit"] = "_POLARS_STORAGE_UNITS"
    calendar = factory_input(integer)
    bind("fromordinal", **options, **({} if namespace else {"ordinal": calendar}))
    year = {} if namespace else {"year": calendar}
    bind("fromisocalendar", week=calendar, weekday=calendar, **year, **options)
    bind("fromdayofyear", doy=calendar, **year, **options)
    return entries


def _check_runtime_vocabularies(package: Path, native: ModuleType) -> None:
    """Read only the closed runtime domains, excluding open frequency fast paths."""
    sites = {
        "_pddt/input.py": {("", "_UNITS"): "_STORAGE_UNITS"},
        "_pddt/ops.py": {("_from_dates", "source in"): "_STORAGE_UNITS"},
        "_pddt/range.py": {
            ("", "_UNIT_QUANTUM"): "_STORAGE_UNITS",
            ("mature_units", "units"): "_STORAGE_UNITS",
        },
        "pddt.py": {("", "_STORAGE_FRACTION_DIGITS"): "_STORAGE_UNITS"},
        "_pldt/__init__.py": {("", "_UNITS"): "_POLARS_STORAGE_UNITS"},
        "_pldt/input.py": {
            ("_real_pandas_source", "factor"): "_STORAGE_UNITS",
            ("_range_factory", "inclusive not in"): "_DATE_RANGE_INCLUSIVE",
        },
        "_pldt/tz.py": {
            ("_check_policy", "str.__str__(nonexistent) not in"): "_NONEXISTENT_STRATEGIES",
            ("_check_policy", "str.__str__(ambiguous) not in"): "_AMBIGUOUS_STRATEGIES",
        },
    }
    for filename, bindings in sites.items():
        tree = _read_ast(package / filename)
        for (scope, target), key in bindings.items():
            nodes: Sequence[ast.AST] = tree.body
            if scope:
                nodes = [node for func in tree.body if isinstance(func, ast.FunctionDef) and func.name == scope
                         for node in ast.walk(func)]
            matches: list[ast.expr | None] = []
            for node in nodes:
                if isinstance(node, ast.Assign) and any(ast.unparse(item) == target for item in node.targets):
                    matches.append(node.value)
                elif isinstance(node, ast.AnnAssign) and ast.unparse(node.target) == target:
                    matches.append(node.value)
                elif (isinstance(node, ast.Compare) and len(node.ops) == 1
                      and isinstance(node.ops[0], (ast.In, ast.NotIn))):
                    operator = "in" if isinstance(node.ops[0], ast.In) else "not in"
                    if f"{ast.unparse(node.left)} {operator}" == target:
                        matches.append(node.comparators[0])
            location = f"{filename}:{scope}.{target} ({key})"
            if len(matches) != 1:
                raise ValueError(f"{location}: expected one runtime vocabulary")
            value = matches[0]
            if isinstance(value, ast.Subscript) and isinstance(value.value, ast.Dict):
                value = value.value
            if isinstance(value, ast.Dict):
                items = value.keys
            elif isinstance(value, ast.Tuple):
                items = value.elts
            else:
                raise ValueError(f"{location}: expected literal tuple or dictionary")
            if (not all(isinstance(item, ast.Constant) and isinstance(item.value, str) for item in items)
                    or tuple(item.value for item in items if isinstance(item, ast.Constant)) != vars(native)[key]):
                raise ValueError(f"{location}: runtime vocabulary differs from native")


def check_public_slots(package: Path, native: ModuleType) -> dict[str, object]:
    """Audit stubs and their Python implementations, including Polars projections."""
    counts: Counter[str] = Counter()
    totals: Counter[str] = Counter()
    adapters: set[tuple[str, str, str]] = set()
    checked_stubs: set[tuple[str, str, str]] = set()
    vocabularies: dict[str, set[str]] = {}
    classified = {"_PYDT_DIFF_UNITS", "_DIFF_UNITS", "_POLARS_STORAGE_UNITS", "_STORAGE_UNITS",
                  "_DATE_RANGE_INCLUSIVE", "_DIFF_INCLUSIVE", "_ISO_TIMESPECS", "_PYDT_ROUND_FREQS",
                  "_NONEXISTENT_STRATEGIES", "_AMBIGUOUS_STRATEGIES"}
    pattern = re.compile(r"(?:_[0-9_]*)?[A-Z][A-Z0-9_]*")
    runtime = {name for name, value in vars(native).items()
               if pattern.fullmatch(name) and not name.startswith("__") and isinstance(value, tuple)}
    declared = set()
    for node in _read_ast(package / "_native.pyi").body:
        if not isinstance(node, ast.AnnAssign) or not isinstance(node.target, ast.Name):
            continue
        name = node.target.id
        if not pattern.fullmatch(name) or name.startswith("__"):
            continue
        annotation = node.annotation
        if isinstance(annotation, ast.Subscript) and ast.unparse(annotation.value) in {"Final", "typing.Final"}:
            annotation = annotation.slice
        origin = annotation.value if isinstance(annotation, ast.Subscript) else annotation
        if ast.unparse(origin) in {"tuple", "Tuple", "typing.Tuple"}:
            if ast.unparse(annotation) != "tuple[str, ...]" or name in declared:
                raise ValueError(f"invalid native vocabulary declaration {name}")
            declared.add(name)
    for key in sorted(runtime | declared | classified):
        values = vars(native).get(key)
        if (key not in runtime or key not in declared or key not in classified
                or not values or not all(isinstance(value, str) for value in values)
                or len(set(values)) != len(values)):
            raise ValueError(f"invalid native vocabulary {key}")
        vocabularies[key] = {repr(value) for value in values}
    _check_runtime_vocabularies(package, native)
    shared = _aliases(_read_ast(package / "_pldt/__init__.py"))
    paths = [*package.glob("*.pyi"), *package.glob("*.py"), *(package / "_pldt").glob("*.py")]
    for path in sorted(paths):
        if path.parent == package and path.stem.startswith("_") and path.stem != "__init__":
            continue
        tree = _read_ast(path)
        polars = path.stem == "pldt" or path.parent.name == "_pldt"
        aliases = _aliases(tree)
        if polars and path.suffix == ".py":
            aliases = shared | aliases
        for item in ast.walk(tree):
            if (isinstance(item, ast.Name) and item.id == "SupportsFloat"
                    or isinstance(item, ast.Attribute) and item.attr == "SupportsFloat"
                    or isinstance(item, ast.alias) and item.name == "SupportsFloat"):
                raise ValueError(f"{path.name}:{item.lineno}: SupportsFloat is not a public numeric input")
            # Forward references can conceal a type inside a quoted annotation.
            annotation = None
            if isinstance(item, (ast.arg, ast.AnnAssign)):
                annotation = item.annotation
            elif isinstance(item, ast.FunctionDef):
                annotation = item.returns
            if annotation is not None and re.search(r"\bSupportsFloat\b", ast.unparse(annotation)):
                raise ValueError(f"{path.name}:{annotation.lineno}: SupportsFloat is not a public numeric input")
        if path.name == "parser.pyi":
            for variable, bound in (("_MapValue", "SupportsIndex"), ("_DT", "datetime.datetime")):
                declaration = aliases.get(variable)
                if not isinstance(declaration, ast.Call) or not any(
                        arg.arg == "bound" and ast.unparse(arg.value) == bound for arg in declaration.keywords):
                    raise ValueError(f"{path.name}: expected {variable} bound to {bound}")
        if path.name == "pydt.pyi":
            # Unpack exposes the TypedDict fields as individual keyword inputs.
            replacements = _public_inputs("Pydt", True)["replace"][0]
            declared = {field.target.id: field.annotation for item in tree.body
                        if isinstance(item, ast.ClassDef) and item.name == "_ReplaceFields"
                        for field in item.body if isinstance(field, ast.AnnAssign) and isinstance(field.target, ast.Name)}
            if declared.keys() != replacements.keys():
                raise ValueError("Pydt.__replace__: keyword fields differ from replace")
            for name, role in replacements.items():
                if _branches(declared[name], aliases) != _branches(ast.parse(role, mode="eval").body, {}):
                    raise ValueError(f"Pydt.__replace__.{name}: incorrect keyword domain")
                totals["controlled"] += 1

        # Module helpers in the private Polars package are not public entries.
        scopes: list[ast.Module | ast.ClassDef] = [] if path.parent.name == "_pldt" else [tree]
        scopes.extend(node for node in tree.body if isinstance(node, ast.ClassDef))
        for scope in scopes:
            owner = scope.name if isinstance(scope, ast.ClassDef) else ""
            if owner.startswith("_") and not owner.endswith(("Namespace", "Methods", "Metadata")):
                continue
            contracts = _public_inputs(owner, path.suffix == ".pyi")
            variants: Counter[str] = Counter()
            for node in scope.body:
                if not isinstance(node, ast.FunctionDef) or node.name.startswith("_") and not node.name.startswith("__"):
                    continue
                if not owner and node.name == "__getattr__":
                    continue
                args = node.args
                positional = [*args.posonlyargs, *args.args]
                if owner and positional and positional[0].arg in {"self", "cls"}:
                    positional.pop(0)
                parameters = positional + args.kwonlyargs
                parameters.extend(arg for arg in (args.vararg, args.kwarg) if arg is not None)
                location = f"{path.name}:{node.lineno} {owner}.{node.name}"
                signatures = contracts.get(node.name, [])
                index = variants[node.name]
                if not parameters and not signatures:
                    continue
                if index >= len(signatures):
                    raise ValueError(f"{location}: unclassified inputs {[arg.arg for arg in parameters]}")
                variants[node.name] += 1
                fields = signatures[index]
                absent = fields.keys() - {arg.arg for arg in parameters}
                if absent:
                    raise ValueError(f"{location}: missing slots {sorted(absent)}")
                for arg in parameters:
                    slot = f"{location}.{arg.arg}"
                    if arg.arg not in fields:
                        raise ValueError(f"{slot}: unclassified input")
                    # These unannotated Python adapters have a public stub contract.
                    if (path.suffix == ".py" and owner == "Pydt" and arg.annotation is None
                            and node.name in {"__replace__", "__format__", "__reduce_ex__", "__setstate__", "strptime"}):
                        adapters.add((owner, node.name, arg.arg))
                        continue
                    expected = _branches(ast.parse(fields[arg.arg], mode="eval").body, {})
                    for key in expected.intersection(vocabularies):
                        expected.remove(key)
                        expected.update(vocabularies[key])
                        counts[key] += 1
                    actual = _branches(arg.annotation, aliases) if arg.annotation else set()
                    if actual != expected:
                        raise ValueError(f"{slot}: missing {sorted(expected - actual)}, "
                                         f"unexpected {sorted(actual - expected)}")
                    if path.suffix == ".pyi":
                        checked_stubs.add((owner, node.name, arg.arg))
                    is_open = fields[arg.arg] in {"object", "Any", "Iterable[object]"}
                    totals["open" if is_open else "controlled"] += 1
            for method, count in variants.items():
                if count != len(contracts[method]):
                    raise ValueError(f"{owner}.{method}: incomplete input overloads")
    if adapters - checked_stubs:
        raise ValueError(f"unbound adapter inputs: {sorted(adapters - checked_stubs)}")
    totals["stub_only"] = len(adapters)
    if counts.keys() != vocabularies.keys():
        raise ValueError(f"incomplete native vocabulary coverage: {sorted(vocabularies.keys() - counts.keys())}")
    return {"native": dict(counts), **totals}


def check_native(package: Path, native: ModuleType) -> _NativeReport:
    """Check installed functions/classes in both directions and bind Python calls."""
    _require_debug()
    stub = _read_ast(package / "_native.pyi")
    functions = _definition_groups(stub)
    classes = {node.name: node for node in stub.body if isinstance(node, ast.ClassDef)}
    type_only = {name for name, node in classes.items() if any(
        isinstance(decorator, ast.Name) and decorator.id == "type_check_only"
        for decorator in node.decorator_list
    )}
    for module in ("delta", "parser", "__init__"):
        expected_module = None if module == "__init__" else module
        public = _read_ast(package / f"{module}.pyi")
        # The native stub re-exports these public declarations by explicit alias.
        for node in stub.body:
            if not isinstance(node, ast.ImportFrom) or node.level != 1 or node.module != expected_module:
                continue
            for alias in node.names:
                name = alias.asname or alias.name
                variants = [entry for entry in public.body if isinstance(entry, (ast.ClassDef, ast.FunctionDef))
                            and entry.name == alias.name]
                if not variants:
                    raise ValueError(f"{name}: unresolved native re-export from {module}.pyi")
                for entry in variants:
                    if isinstance(entry, ast.ClassDef):
                        classes[name] = entry
                    else:
                        functions.setdefault(name, []).append(entry)
    objects = {name: getattr(native, name) for name in dir(native)}
    runtime_functions = {name for name, value in objects.items() if inspect.isbuiltin(value)}
    runtime_classes = {name for name, value in objects.items() if isinstance(value, type)}
    # _PldtField is both an exported class and a type-only import in Python.
    opaque = _opaque_native_classes(native)
    declared_opaque = type_only - runtime_classes
    if opaque.keys() != declared_opaque:
        raise ValueError(f"opaque native classes missing from stub: {sorted(opaque.keys() - declared_opaque)}"
                         f"; missing from native factories: {sorted(declared_opaque - opaque.keys())}")
    for kind, runtime, declared in (("functions", runtime_functions, set(functions)),
                                    ("classes", runtime_classes, classes.keys() - opaque.keys())):
        if runtime != declared:
            raise ValueError(f"native {kind} missing from _native.pyi: {sorted(runtime - declared)}"
                             f"; missing from runtime: {sorted(declared - runtime)}")
    for name, defaults in _RUST_DEFAULTS.items():
        if name not in runtime_functions:
            raise ValueError(f"{name}: Rust default table refers to a missing native function")
        parameters = _runtime_signature(name, objects[name]).parameters
        for parameter in defaults:
            if parameter not in parameters or parameters[parameter].default is not Ellipsis:
                raise ValueError(f"{name}.{parameter}: stale Rust default entry")
    for name, variants in sorted(functions.items()):
        _compare_overloads(name, objects[name], variants)
    # Validate the entire private stub before projecting public descriptors onto it.
    base = classes["_PydtBase"]
    if (len(base.bases) != 1 or not isinstance(base.bases[0], ast.Name)
            or base.bases[0].id != "datetime" or base.keywords):
        raise ValueError("_PydtBase must inherit only datetime in _native.pyi")
    for index, node in enumerate(base.body):
        if index == 0 and ast.get_docstring(base) is not None:
            continue
        if isinstance(node, ast.Pass) or (
            isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
            and node.value.value is Ellipsis
        ):
            continue
        raise ValueError(f"_PydtBase public declarations belong only in pydt.pyi: {ast.unparse(node)}")
    public = import_module("rstimes.pydt").Pydt
    if public.__base__ is not objects["_PydtBase"]:
        raise ValueError("Pydt no longer inherits the installed native base")
    pydt = next(node for node in _read_ast(package / "pydt.pyi").body
                if isinstance(node, ast.ClassDef) and node.name == "Pydt")
    groups = _definition_groups(pydt)
    owned = {key for key, value in vars(public).items()
             if inspect.isroutine(value) or isinstance(value, (property, classmethod, staticmethod))}
    declared = groups.keys() - vars(public.__base__).keys()
    if owned != declared:
        raise ValueError(f"Pydt: members missing from stub {sorted(owned - declared)}"
                         f"; missing from runtime {sorted(declared - owned)}")
    base.body = [node for key, variants in groups.items() if key not in vars(public)
                 for node in variants]
    class_results = {name: _check_native_class(name, objects[name], classes[name])
                     for name in sorted(runtime_classes)}
    for member in base.body:
        if isinstance(member, ast.FunctionDef):
            check_pydt_signature(member, public)
    for key in sorted(owned):
        member, = groups[key]
        check_pydt_signature(member, public)
    opaque_results = {}
    for name, cls in opaque.items():
        declaration = classes[name]
        for node in declaration.body:
            if not isinstance(node, (ast.FunctionDef, ast.Pass)) and not (
                isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
                and (isinstance(node.value.value, str) or node.value.value is Ellipsis)
            ):
                raise ValueError(f"{name}: unsupported carrier member {ast.unparse(node)}")
        opaque_results[name] = _check_native_class(name, cls, declaration)
    signatures = {name: [_declared_signature(node.args) for node in variants]
                  for name, variants in functions.items()}
    for name in sorted(runtime_classes):
        members = _definition_groups(classes[name])
        constructors = [_declared_signature(node.args) for key in ("__new__", "__init__")
                        for node in members.get(key, [])]
        signatures[name] = [signature.replace(parameters=list(signature.parameters.values())[1:])
                            for signature in constructors]
        for key, variants in members.items():
            for node in variants:
                signature = _declared_signature(node.args)
                if any(isinstance(decorator, ast.Name) and decorator.id == "classmethod"
                       for decorator in node.decorator_list):
                    signature = signature.replace(parameters=list(signature.parameters.values())[1:])
                signatures.setdefault(f"{name}.{key}", []).append(signature)
        # datetime.__text_signature__ can be None on 3.13/3.14. It is available
        # from 3.15. Remove this guard when the minimum Python is >= 3.15.
        if name == "_PydtBase" and getattr(datetime, "__text_signature__", None):
            signatures[name] = [_runtime_signature(name, objects[name])]
    native_file = native.__file__
    if not native_file:
        raise ValueError("Native extension has no installed file")
    check_pddt_stub(Path(native_file).parent)
    return {"functions": len(functions), "classes": class_results,
            "opaque_type_only_classes": sorted(opaque), "opaque_class_members": opaque_results,
            "call_sites": _bind_native_calls(package, signatures),
            "native": native_file, "native_sha256": _digest(Path(native_file))}


def _installed(command: list[str], output: Path, env: dict[str, str], language: str) -> dict[str, object]:
    """Require every original/new positive and negative location and known exports."""
    _require_debug()
    config = output / "installed.pyright.json"
    config.write_text(json.dumps({
        "typeCheckingMode": "standard", "pythonVersion": language,
        "extraPaths": [], "include": [],
        "enableTypeIgnoreComments": False,
        "reportUnnecessaryTypeIgnoreComment": "error",
    }, indent=2) + "\n")
    rows = []
    for source in _fixtures():
        filename = source.name
        markers = _fixture_expectations(source)
        expected = Counter((line, rule) for line, (rules, _) in markers.items() for rule in rules)
        status, report = _run(command + ["--project", str(config), "--outputjson", str(source)],
                              output / (filename + ".pyright.json"), env)
        errors = _errors(report)
        warnings = [item for item in report["generalDiagnostics"] if item["severity"] == "warning"]
        if warnings:
            raise AssertionError((filename, warnings))
        actual: Counter[tuple[int, str]] = Counter()
        for item in errors:
            if "range" not in item or Path(item["file"]).resolve() != source.resolve():
                raise AssertionError((filename, item))
            line = item["range"]["start"]["line"] + 1
            actual[line, item.get("rule", "")] += 1
            if line in markers and markers[line][1] not in item["message"]:
                raise AssertionError((filename, line, item))
        if status != (1 if expected else 0):
            raise AssertionError((filename, status, errors))
        if actual != expected:
            raise AssertionError((filename, actual - expected, expected - actual, errors))
        rows.append({"file": filename, "source_sha256": _digest(source),
                     "error_lines": sorted(markers), "diagnostics": len(errors), "engine_exit": status})
    status, report = _run(command + ["--project", str(config), "--verifytypes", "rstimes",
                                     "--ignoreexternal", "--outputjson"],
                          output / "verifytypes.json", env)
    if "typeCompleteness" not in report:
        raise AssertionError(report)
    completeness = report["typeCompleteness"]
    package = Path(completeness["packageRootDirectory"]).resolve()
    if not package.is_relative_to(Path(sys.prefix).resolve()):
        raise AssertionError(package)
    if status != 0 or _errors(report):
        raise AssertionError(report["generalDiagnostics"])
    if completeness["exportedSymbolCounts"]["withUnknownType"] != 0:
        raise AssertionError(completeness)
    if completeness["exportedSymbolCounts"]["withAmbiguousType"] != 0:
        raise AssertionError(completeness)
    if completeness["completenessScore"] != 1:
        raise AssertionError(completeness)
    payload = {}
    for path in package.rglob("*"):
        relative = path.relative_to(package)
        if path.is_file() and "__pycache__" not in relative.parts:
            if path.suffix in (".py", ".pyi", ".so", ".pyd") or path.name == "py.typed":
                payload[relative.as_posix()] = _digest(path)
    counts = {row["file"]: len(row["error_lines"]) for row in rows}
    return {"fixtures": rows, "package": str(package),
            "negative_locations_total": sum(counts.values()),
            "negative_diagnostics_total": sum(row["diagnostics"] for row in rows),
            "negative_locations_by_fixture": counts,
            "public_types": completeness["exportedSymbolCounts"],
            "installed_payload": dict(sorted(payload.items()))}


def _statement_lines(path: Path, statement: str) -> list[int]:
    """Locate an unchanged reviewed statement without freezing incidental line numbers."""
    return [index + 1 for index, line in enumerate(path.read_text().splitlines())
            if line.split("# pyright:", 1)[0].strip() == statement]


def _exceptions() -> int:
    """Reject unrecorded line suppressions and all legacy/file-wide ignore switches."""
    _require_debug()
    manifest = json.loads((ROOT / "tests/typing/pyright_exceptions.json").read_text())
    expected = set()
    for item in manifest["entries"]:
        path = ROOT / item["file"]
        # Identical calls can occur in different, independently narrowed branches.
        # Match the single reviewed ID, rather than suppressing every equal line.
        lines = [index + 1 for index, line in enumerate(path.read_text().splitlines())
                 if line.split("# pyright:", 1)[0].strip() == item["statement"]
                 and f"-- {item['id']};" in line]
        if len(lines) != 1:
            raise AssertionError(item)
        expected.add((item["file"], lines[0], tuple(sorted(set(item["rules"])))))
    actual = set()
    scope = json.loads((ROOT / "pyrightconfig.json").read_text())["include"]
    paths = []
    for name in scope:
        path = ROOT / name
        paths.extend([*path.rglob("*.py"), *path.rglob("*.pyi")] if path.is_dir() else [path])
    for path in paths:
        text = path.read_text()
        for token in tokenize.generate_tokens(io.StringIO(text).readline):
            if token.type != tokenize.COMMENT:
                continue
            comment = token.string
            if comment.startswith("# type: ignore"):
                raise AssertionError((path, token.start))
            if not comment.startswith("# pyright:"):
                continue
            if not comment.startswith("# pyright: ignore["):
                raise AssertionError((path, token.start, comment))
            rules = comment.split("[", 1)[1].split("]", 1)[0]
            actual.add((path.relative_to(ROOT).as_posix(), token.start[0],
                        tuple(sorted(rule.strip() for rule in rules.split(",")))))
    if actual != expected:
        raise AssertionError({"unrecorded": sorted(actual - expected),
                              "stale": sorted(expected - actual)})
    return len(actual)


def _full(command: list[str], output: Path, env: dict[str, str], oracle: Path,
          language: str) -> dict[str, object]:
    """Check all active code with original upstream symbols and exact demo diagnostics."""
    _require_debug()
    if not (oracle.is_dir() and (oracle / "delta.pyi").is_file()):
        raise AssertionError(oracle)
    symbols = output / "oracle-symbols/cytimes"
    symbols.mkdir(parents=True, exist_ok=True)
    inputs = {}
    # This is a read-only typing view, not an oracle install in the pandas3 lane.
    for source in oracle.iterdir():
        if source.suffix == ".pyi" or source.name in ("__init__.py", "errors.py"):
            shutil.copyfile(source, symbols / source.name)
            inputs[source.name] = _digest(source)
    config = output / "full.pyright.json"
    config.write_text(json.dumps({"extends": str(ROOT / "pyrightconfig.json"),
        "pythonVersion": language,
        "extraPaths": [str(ROOT / "src"), str(ROOT / "demo"), str(ROOT / "tools"), str(symbols.parent)]}, indent=2) + "\n")
    status, report = _run(command + ["--project", str(config), "--outputjson"],
                          output / "full-source.json", env)
    expected: Counter[tuple[str, int, str]] = Counter()
    items = json.loads((ROOT / "tests/typing/demo_diagnostics.json").read_text())["entries"]
    for item in items:
        lines = _statement_lines(ROOT / item["file"], item["statement"])
        line = lines[item["occurrence"]]
        for rule, count in item["expected_rules"].items():
            expected[(item["file"], line, rule)] += count
    actual: Counter[tuple[str, int, str]] = Counter()
    for item in _errors(report):
        if "range" not in item:
            raise AssertionError(item)
        key = (Path(item["file"]).resolve().relative_to(ROOT).as_posix(),
               item["range"]["start"]["line"] + 1, item.get("rule", ""))
        actual[key] += 1
    if actual != expected:
        raise AssertionError({"unexpected": list((actual - expected).items()),
                              "missing": list((expected - actual).items())})
    if status != (1 if expected else 0):
        raise AssertionError(status)
    return {"files_analyzed": report["summary"]["filesAnalyzed"],
            "expected_demo_diagnostics": sum(expected.values()), "unexpected_errors": 0,
            "engine_exit": status, "documented_line_exceptions": _exceptions(),
            "oracle_symbol_source": str(oracle), "oracle_symbol_sha256": inputs}


def main() -> None:
    """Run installed parity by default; full mode adds every active implementation/tool/demo."""
    _require_debug()
    if sys.version_info < (3, 13):
        raise SystemExit("check_typing requires Python >= 3.13")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--full", action="store_true")
    parser.add_argument("--oracle-package", type=Path)
    parser.add_argument("--python-version", choices=("3.13", "3.14", "3.15"), default="3.13")
    parser.add_argument("--evidence-dir", type=Path, default=ROOT / "evidence/typing-pyright")
    args = parser.parse_args()
    subprocess.run([sys.executable, "-I", "-B", str(ROOT / "tools/generate_pldt_stubs.py"),
                    "--check"], check=True)
    output = args.evidence_dir.resolve()
    output.mkdir(parents=True, exist_ok=True)
    native = import_module("rstimes._native")
    if not native.__file__ or not Path(native.__file__).resolve().is_relative_to(Path(sys.prefix).resolve()):
        raise ValueError(f"Native extension is outside the checked environment: {native.__file__}")
    slots = check_public_slots(ROOT / "src/rstimes", native)
    ffi = check_native(ROOT / "src/rstimes", native)
    (output / "native-signatures.json").write_text(json.dumps(ffi, indent=2) + "\n")
    print(f"Native signatures: {ffi['functions']} functions, {len(ffi['classes'])} exported classes, "
          f"{ffi['call_sites']} directly bound Python calls.")
    executable = ROOT / "tools/typing/node_modules/pyright/index.js"
    if not executable.is_file():
        raise AssertionError("Install the pinned checker: npm --prefix tools/typing ci --ignore-scripts --omit=optional")
    node = shutil.which("node")
    if node is None:
        raise AssertionError(f"Install Node {NODE_VERSION}")
    version = subprocess.check_output([node, "--version"], text=True).strip()
    if version != NODE_VERSION:
        raise AssertionError((version, NODE_VERSION))
    env = dict(os.environ, VIRTUAL_ENV=sys.prefix)
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
    command = [node, str(executable), "--pythonpath", sys.executable]
    result = {"checker": PYRIGHT_VERSION, "node": version, "python_version": args.python_version,
              "native_ffi": ffi, "public_slots": slots, "installed": _installed(command, output, env, args.python_version)}
    if args.full:
        if args.oracle_package is None:
            raise AssertionError("Full mode needs the existing frozen cyTimes oracle package directory")
        result["full"] = _full(command, output, env, args.oracle_package.resolve(), args.python_version)
    (output / "typing.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
