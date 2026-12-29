"""Check public signatures and run doctests from the installed package."""

from __future__ import annotations

import argparse
import ast
from collections.abc import Iterator
from datetime import date, datetime, time, timedelta, timezone
import doctest
import hashlib
from importlib import import_module
from importlib.util import resolve_name
import inspect
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tomllib
from types import BuiltinFunctionType, ModuleType, WrapperDescriptorType
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

if __name__ == "__main__" and (not __debug__ or os.environ.get("PYTHONOPTIMIZE")):
    raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    from _test_receipt import check_docs, require_debug
    from check_typing import check_pydt_signature
    import generate_pldt_stubs as pldt_stubs
finally:
    sys.path.pop(0)

ROOT = Path(__file__).resolve().parents[1]
DOCS_VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
# A bare path can start at a prose boundary or in an unquoted href. Do not
# treat arbitrary query assignments as fresh links after a non-URI character.
LINK_START = re.compile(
    r"(?<![A-Za-z0-9+.-])[A-Za-z][A-Za-z0-9+.-]*://"
    r"|(?:(?<![A-Za-z0-9._~%+/#?&=-])|(?i:(?<=href=)))(?://|/rsTimes/)"
)
# ASCII URI characters, with quotes reserved for surrounding markup.
URI_CHAR = re.compile(r"[A-Za-z0-9._~:/?#@!$&*+,;=%()\[\]-]")
CLOSING = {"(": ")", "[": "]"}
# Polars and pandas register these class bodies as public accessors.
NAMESPACES = {"pddt": {"_PddtNamespace"}, "pldt": {"_SeriesNamespace", "_ExprNamespace"}}
PUBLIC_PROTOCOLS = {
    "__new__", "__init__", "__add__", "__radd__", "__sub__", "__rsub__", "__neg__", "__abs__",
    "__eq__", "__ne__", "__bool__", "__repr__", "__hash__", "__format__", "__replace__",
    "__array__", "__array_ufunc__", "__array_function__", "__copy__", "__deepcopy__",
    "__getstate__", "__setstate__", "__reduce__", "__reduce_ex__",
}
Function = ast.FunctionDef | ast.AsyncFunctionDef
Definition = ast.ClassDef | Function


def public_definitions(tree: ast.Module, module: str) -> Iterator[tuple[str, Definition]]:
    """Collect declarations on the module and class API surfaces."""
    def members(body: list[ast.stmt], prefix: str = "") -> Iterator[tuple[str, Definition]]:
        for node in body:
            if isinstance(node, ast.If) and ast.unparse(node.test) in {"TYPE_CHECKING", "typing.TYPE_CHECKING"}:
                yield from members(node.body, prefix)
            elif isinstance(node, ast.ClassDef):
                if node.name.startswith("_") and (prefix or node.name not in NAMESPACES.get(module, set())):
                    continue
                yield prefix + node.name, node
                yield from members(node.body, prefix + node.name + ".")
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if not node.name.startswith("_") or (prefix and node.name in PUBLIC_PROTOCOLS):
                    yield prefix + node.name, node

    yield from members(tree.body)


def runtime_definitions(module: str, imported: ModuleType) -> dict[str, type | None]:
    """Inventory rsTimes-owned runtime entries, including registered accessors."""
    exports = getattr(imported, "__all__", None)
    if exports is None:
        exports = [name for name, value in vars(imported).items()
                   if not name.startswith("_") and getattr(value, "__module__", None) == imported.__name__]
    roots = {name: getattr(imported, name) for name in exports}
    attached = {}
    if module == "pldt":
        polars = import_module("polars")
        for receiver in (polars.Series(), polars.col("event")):
            namespace = type(receiver.pldt)
            attached[namespace.__name__] = namespace
    elif module == "pddt":
        namespace = type(imported.Pddt([]).pddt)
        attached[namespace.__name__] = namespace
    if attached.keys() != NAMESPACES.get(module, set()):
        raise ValueError(f"{module}: unexpected registered namespaces {sorted(attached)}")
    roots.update(attached)

    expected: dict[str, type | None] = {name: None for name in roots}
    if module == "__init__":
        # Re-exported classes and functions are documented in their owning modules.
        return expected
    base = import_module("rstimes._native")._PydtBase
    for name, value in roots.items():
        if not isinstance(value, type):
            continue
        for owner in value.__mro__:
            if not owner.__module__.startswith("rstimes."):
                continue  # Host APIs are inherited.
            for member, descriptor in vars(owner).items():
                if owner is base:
                    if member in {"__hash__", "__eq__", "__ne__", "__lt__", "__le__", "__gt__", "__ge__"}:
                        continue
                elif member.startswith("_") and member not in PUBLIC_PROTOCOLS:
                    continue
                if (inspect.isroutine(descriptor) or inspect.isgetsetdescriptor(descriptor)
                        or isinstance(descriptor, (property, classmethod, staticmethod))):
                    expected.setdefault(f"{name}.{member}", owner)
    if module == "pldt":
        expected.update(roots)
        if type(imported.Pldt([]).pldt) is not attached["_SeriesNamespace"]:
            raise ValueError("Pldt.pldt is missing its registered Series namespace")
        expected["Pldt.pldt"] = roots["Pldt"]
    return expected


def inherited_definition(package: Path, owner: type, member: str) -> Iterator[tuple[Path, Definition]]:
    """Read the declaration from the package-local class that owns the method."""
    relative = owner.__module__.removeprefix("rstimes.").replace(".", "/")
    path = package / f"{relative}.py"
    if not path.is_file():
        return
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == owner.__name__:
            for definition in node.body:
                if isinstance(definition, (ast.FunctionDef, ast.AsyncFunctionDef)) and definition.name == member:
                    yield path, definition


def example_globals(imported: ModuleType, path: Path, tree: ast.Module) -> dict[str, object]:
    """Resolve example globals from the installed implementation and stub imports."""
    # Match the established example context, including builtin date/time classes.
    namespace = dict(vars(import_module("rstimes")), date=date, datetime=datetime, time=time, timedelta=timedelta,
                     timezone=timezone, ZoneInfo=ZoneInfo)
    namespace.update({name: value for name, value in vars(imported).items() if not name.startswith("_")})
    if path.suffix == ".py":
        return namespace
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module == "typing":
            # type_check_only is a typing-only stub marker.
            node = ast.copy_location(ast.ImportFrom(module="typing", level=0, names=[
                alias for alias in node.names if alias.name != "type_check_only"
            ]), node)
            if not node.names:
                continue
        if isinstance(node, (ast.Import, ast.ImportFrom)) and not getattr(node, "level", 0):
            exec(compile(ast.Module(body=[node], type_ignores=[]), str(path), "exec"), namespace)
    return namespace


def docs_version(target: str) -> str | None:
    """Return the first Pages path segment, leaving the site root unversioned."""
    url = urlsplit(target)
    if url.scheme or target.startswith("//"):
        if url.scheme not in ("", "http", "https") or url.hostname != "aresjef.github.io":
            return None
    if not url.path.startswith("/rsTimes/"):
        return None
    return url.path.removeprefix("/rsTimes/").partition("/")[0] or None


def docs_versions(text: str) -> Iterator[str]:
    """Consume each target once, keeping nested delimiters inside the URI."""
    cursor = 0
    while match := LINK_START.search(text, cursor):
        cursor = match.end()
        closing = []
        in_query_or_fragment = False
        while URI_CHAR.match(text, cursor):
            char = text[cursor]
            if char in "?#":
                in_query_or_fragment = True
            elif char in ",;:" and not closing and not in_query_or_fragment:
                if LINK_START.match(text, cursor + 1):
                    break
            elif char in CLOSING:
                closing.append(CLOSING[char])
            elif char in ")]":
                if not closing or closing[-1] != char:
                    break  # End of the enclosing Markdown link or prose.
                closing.pop()
            cursor += 1
        target = text[match.start():cursor].rstrip(".,;:!")
        if version := docs_version(target):
            yield version


def version_link_mismatches(package: Path) -> list[dict[str, object]]:
    """Check every guide link, including implementations shadowed by stubs."""
    mismatches = []
    for path in sorted(package.rglob("*")):
        relative = path.relative_to(package)
        if (path.suffix not in {".py", ".pyi"} or "__pycache__" in relative.parts
                or not path.is_file()):
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for version in docs_versions(line):
                if version != DOCS_VERSION:
                    mismatches.append({"file": relative.as_posix(), "line": number,
                                       "expected": DOCS_VERSION, "actual": version})
    return mismatches


def _rust_methods(root: Path) -> dict[tuple[str, str], list[list[str]]]:
    """Index adjacent docs in formatted impls, including macro-supplied methods."""
    methods: dict[tuple[str, str], list[list[str]]] = {}
    blocks = re.compile(r"^(?:impl (\w+)|macro_rules! (\w+)) \{(.*?)^\}", re.M | re.S)
    function = re.compile(r"^(?:pub(?:\([^)]+\))?\s+)?fn (\w+)\b")
    for path in root.rglob("*.rs"):
        source = path.read_text(encoding="utf-8")
        for owner, macro, body in blocks.findall(source):
            if macro:
                # The config macro inserts its methods token tree into an impl.
                target = re.search(r"impl (\w+) \{\s*\$\(\$methods\)\*", body)
                if not target:
                    continue
                owner = target[1]
                body = "\n".join(re.findall(rf"^{macro}! \{{(.*?)^\}}", source, re.M | re.S))
            docs: list[str] = []
            constructor = False
            for line in body.splitlines():
                line = line.lstrip()
                # Blank lines and ordinary comments do not detach outer attributes.
                if not line or line.startswith("//"):
                    if line.startswith("///") and not line.startswith("////"):
                        docs.append(line[3:].removeprefix(" "))
                    continue
                if line.startswith("#["):
                    constructor |= line.startswith("#[new]")
                    if re.match(r"#\[\s*doc\b", line):
                        docs.append(line)
                    continue
                if (match := function.match(line)) and match[1] != "__new__":
                    key = "__new__" if constructor else match[1]
                    methods.setdefault((owner, key), []).append(docs)
                docs = []
                constructor = False
    return methods


def _is_slot(owner: type, member: str, raw: object) -> bool:
    return (isinstance(raw, WrapperDescriptorType) and raw.__objclass__ is owner and raw.__name__ == member
            or member == "__new__" and isinstance(raw, BuiltinFunctionType)
            and getattr(raw, "__self__", None) is owner and raw.__name__ == "__new__")


def _host_alias(owner: type, member: str, raw: object) -> bool:
    return raw is not None and any(
        not base.__module__.startswith("rstimes.") and raw is getattr(base, member, None)
        for base in owner.__mro__[1:]
    )


def _summary(doc: str | None) -> str:
    return (doc or "").partition("\n")[0]


def _check_summaries(imported: ModuleType, tree: ast.Module, module: str,
                     expected: dict[str, type | None], missing: list[tuple[str, str, str]]) -> None:
    filename = f"{module}.pyi"
    groups: dict[str, list[Definition]] = {}
    for name, node in public_definitions(tree, module):
        groups.setdefault(name, []).append(node)
    rust = None
    for name, variants in groups.items():
        root, _, member = name.partition(".")
        if member:
            owner = expected.get(name)
            if owner is None:
                # A typing-only inherited declaration has no local descriptor.
                owner = getattr(imported, root)
                raw = getattr(owner, member, None)
            else:
                raw = vars(owner)[member]
            if _host_alias(owner, member, raw):
                continue
            if _is_slot(owner, member, raw):
                if rust is None:
                    rust = _rust_methods(ROOT / "rust")
                docs = rust.get((owner.__name__, member))
                if any(docs != [[_summary(ast.get_docstring(node, clean=False))]] for node in variants):
                    missing.append((filename, name, "Rust slot summary"))
                continue
        else:
            raw = getattr(imported, root, None)
        if isinstance(raw, (classmethod, staticmethod)):
            raw = raw.__func__
        last = variants[-1]
        if (len(variants) > 1 and isinstance(last, ast.FunctionDef)
                and any(ast.unparse(d) == "overload" for d in last.decorator_list)
                and len(last.args.args) == 2 and isinstance(other := last.args.args[1].annotation, ast.Name)
                and other.id in {"Any", "object"}):
            variants = [last]
        if raw is None or any(raw.__doc__ != _summary(ast.get_docstring(node, clean=False)) for node in variants):
            missing.append((filename, name, "runtime summary"))


def check_pldt_docs(package: Path, stub: ast.Module, expected: dict[str, type | None],
                    missing: list[tuple[str, str, str]]) -> None:
    """Check installed projections, including narrow overloads and injected accessors."""
    modules = pldt_stubs.runtime_modules(package)
    pldt_stubs.check_surfaces(stub, modules)
    # Compare every projection in full, including the distinct namespace class
    # and isocalendar summaries and all narrow arithmetic documentation.
    if (package / "pldt.pyi").read_bytes() != pldt_stubs.render_stub(modules).encode("utf-8"):
        missing.append(("pldt.pyi", "Pldt", "generated documentation"))

    # check_surfaces fixes the order and count of the 2/2/3 arithmetic
    # overloads. The last declaration is always the general implementation.
    declarations = dict(public_definitions(stub, "pldt"))
    sources = pldt_stubs.read_template("pldt_sources.toml")
    for name, owner in expected.items():
        if name == "Pldt.pldt":
            continue  # runtime_definitions already exercised the injected accessor.
        _, _, member = name.partition(".")
        if owner is None:
            missing.append(("pldt.pyi", name, "runtime owner"))
            continue
        target = vars(owner)[member] if member else owner
        if isinstance(target, (classmethod, staticmethod)):
            target = target.__func__
        if member == "isocalendar" or name in NAMESPACES["pldt"]:
            # Only these projections replace the implementation's first line.
            doc = sources[owner.__name__][member or "__doc__"]
        else:
            doc = ast.get_docstring(declarations[name], clean=False) or ""
        if target is None or target.__doc__ != _summary(doc):
            missing.append(("pldt.pyi", name, "runtime summary"))


def _raises_types(doc: str) -> set[str]:
    """Parse NumPy-style exception headings and their indented descriptions."""
    lines = doc.splitlines()
    headers = [i for i, line in enumerate(lines) if line.strip().rstrip(":").lower() == "raises"]
    if not headers:
        return set()
    start = headers[0]
    if len(headers) != 1 or lines[start:start + 2] != ["Raises", "------"]:
        raise ValueError("malformed Raises heading")
    names = set()
    index = start + 2
    while index < len(lines):
        if not lines[index].strip():
            index += 1
            continue
        if index + 1 < len(lines) and re.fullmatch("-+", lines[index + 1]):
            break
        name = lines[index]
        if not re.fullmatch(r"(?:[A-Za-z_]\w*\.)*[A-Za-z_]\w*", name) or name in names:
            raise ValueError(f"invalid Raises entry {name!r}")
        module, _, symbol = name.rpartition(".")
        if not module:
            module = "builtins" if hasattr(import_module("builtins"), symbol) else "rstimes.errors"
        if module not in {"builtins", "rstimes", "rstimes.errors", "polars", "polars.exceptions"}:
            raise ValueError(f"unknown Raises namespace {module}")
        error = getattr(import_module(module), symbol, None)
        if not isinstance(error, type) or not issubclass(error, BaseException):
            raise ValueError(f"unknown Raises exception {name}")
        names.add(name)
        index += 1
        if index == len(lines) or not lines[index].startswith("    ") or not lines[index].strip():
            raise ValueError(f"missing Raises description for {name}")
        while index < len(lines) and lines[index].startswith("    "):
            index += 1
    if not names:
        raise ValueError("empty Raises section")
    return names


def _check_raises(path: Path, module: str, tree: ast.Module,
                  missing: list[tuple[str, str, str]]) -> None:
    """Check explicit Python failures and input contracts, including native methods."""
    try:
        _raises_types(ast.get_docstring(tree) or "")
    except ValueError as error:
        missing.append((path.name, "__doc__", str(error)))

    implementation = path.with_suffix(".py")
    active = set()
    date_exports = {"Pddt.date", "Pddt.datetime"}
    active.update(date_exports)
    if implementation.is_file():
        source = ast.parse(implementation.read_text(encoding="utf-8"))
        for name, node in public_definitions(source, module):
            if isinstance(node, ast.ClassDef):
                continue
            for item in ast.walk(node):
                if (isinstance(item, ast.Raise) and isinstance(item.exc, ast.Call)
                        and ast.unparse(item.exc.func) != "_external_error"):
                    active.add(name)
                if isinstance(item, ast.Call) and isinstance(item.func, ast.Name) and item.func.id == "_object_export":
                    active.add(name)
                    if any(isinstance(arg, ast.Name) and arg.id in {"_OBJECT_DATE", "_OBJECT_DATETIME"}
                           for arg in item.args):
                        date_exports.add(name)
    declared = set()
    definitions = list(public_definitions(tree, module))
    names = {name for name, _ in definitions}
    for name, node in definitions:
        try:
            exceptions = _raises_types(ast.get_docstring(node) or "")
        except ValueError as error:
            missing.append((path.name, name, str(error)))
            continue
        if exceptions:
            declared.add(name)
        if name == "_ExprNamespace.is_year":
            required = {"TypeError", "ValueError", "OverflowError", "polars.exceptions.ComputeError"}
            for error_name in sorted(required - exceptions):
                missing.append((path.name, name, f"Raises must cover {error_name}"))
        if name in date_exports and exceptions and "OverflowError" not in exceptions:
            missing.append((path.name, name, "Raises must cover OverflowError at Python date export"))
        if isinstance(node, ast.ClassDef) or path.suffix != ".pyi":
            continue
        owner, _, method = name.rpartition(".")
        parameters = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
        inputs = (node.args.vararg is not None or node.args.kwarg is not None
                  or any(arg.arg not in {"self", "cls"} for arg in parameters))
        # The scalar calendar ends on Friday, 9999-12-31. Only the weekend
        # projections can leave its range within the same ISO week.
        if (method.startswith(("to_next_", "to_prev_"))
                or method in {"to_yesterday", "to_tomorrow", "to_saturday", "to_sunday"}
                or owner != "Pydt" and method in {
                    "to_monday", "to_tuesday", "to_wednesday", "to_thursday", "to_friday", "normalize",
                }
                or owner == "Delta" and method in {"__abs__", "__neg__"}):
            active.add(name)
        # Namespace wrappers and post-__new__ initializers only bind their receiver.
        constructor = method == "__init__" and not owner.startswith("_") and f"{owner}.__new__" not in names
        validates_inputs = method in {
            "__new__", "__setstate__", "__format__", "__add__", "__radd__", "__sub__", "__rsub__",
            "__replace__", "__array__",
        }
        if inputs and (not method.startswith("_") or validates_inputs or constructor):
            active.add(name)
    # Overloads describe one entry. A positional projection can share its
    # exception contract with the corresponding keyword declaration.
    for name in sorted(active.intersection(names) - declared):
        missing.append((path.name, name, "missing Raises"))


def discover_public_modules(directory: Path) -> tuple[str, ...]:
    """Require a documented carrier for every top-level public module."""
    names = set()
    for path in directory.iterdir():
        if path.name == "py.typed" or path.name.startswith("_") and path.stem != "__init__":
            continue
        if not path.is_file() or path.suffix not in {".py", ".pyi"} or not path.stem.isidentifier():
            raise ValueError(f"unsupported public carrier: {path}")
        names.add(path.stem)
    for name in sorted(names | {"__init__"}):
        if not (directory / f"{name}.py").is_file():
            raise ValueError(f"{name}.py: missing public implementation")
        stub = directory / f"{name}.pyi"
        if name == "errors":
            if stub.exists():
                raise ValueError("errors.pyi must not shadow errors.py")
        elif not stub.is_file():
            raise ValueError(f"{stub.name}: missing public stub")
    return tuple(sorted(names))


def _public_modules(package: Path) -> tuple[str, ...]:
    source = ROOT / "src/rstimes"
    modules = discover_public_modules(source)
    installed = discover_public_modules(package)
    if installed != modules:
        raise ValueError(f"public modules differ: {sorted(set(modules) ^ set(installed))}")

    # Walk nested imports too: optional exports are loaded inside __getattr__.
    tree = ast.parse((source / "__init__.py").read_text(encoding="utf-8"))
    loaders = {"import_module", "importlib.import_module"}
    targets = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if not node.level and node.module == "importlib":
                loaders.update(alias.asname or alias.name for alias in node.names if alias.name == "import_module")
            if node.level == 1 or node.module == "rstimes":
                if node.level and node.module:
                    targets.add(node.module.split(".")[0])
                else:
                    targets.update(alias.name for alias in node.names)
            elif node.module and node.module.startswith("rstimes."):
                targets.add(node.module.split(".")[1])
        elif isinstance(node, ast.Import):
            targets.update(alias.name.split(".")[1] for alias in node.names if alias.name.startswith("rstimes."))
            loaders.update(f"{alias.asname}.import_module" for alias in node.names
                           if alias.name == "importlib" and alias.asname)

    # Collect aliases before calls, including imports inside lazy branches.
    for call in ast.walk(tree):
        if not isinstance(call, ast.Call) or ast.unparse(call.func) not in loaders:
            continue
        keywords = {arg.arg: arg.value for arg in call.keywords}
        name_arg = call.args[0] if call.args else keywords.get("name")
        if not isinstance(name_arg, ast.Constant) or not isinstance(name_arg.value, str):
            raise ValueError(f"__init__.py:{call.lineno}: dynamic import_module target")
        name = name_arg.value
        if name.startswith("."):
            anchor = call.args[1] if len(call.args) > 1 else keywords.get("package")
            if isinstance(anchor, ast.Name) and anchor.id in {"__name__", "__package__"}:
                base = "rstimes"
            elif isinstance(anchor, ast.Constant) and isinstance(anchor.value, str):
                base = anchor.value
            else:
                raise ValueError(f"__init__.py:{call.lineno}: dynamic import_module package for {name}")
            name = resolve_name(name, base)
        if name.startswith("rstimes."):
            targets.add(name.split(".")[1])
    uncovered = {name for name in targets if not name.startswith("_")} - set(modules)
    if uncovered:
        raise ValueError(f"uncovered public imports: {sorted(uncovered)}")
    return modules


# Each block gets a clean interpreter as well as empty globals. Importing
# rstimes.pldt even once would register accessors for all subsequent blocks.
_STANDALONE = """
import doctest
import json
import sys

if "rstimes" in sys.modules or "rstimes.pldt" in sys.modules:
    raise RuntimeError("Standalone example interpreter preloaded rstimes")
text, name, filename, line = json.load(sys.stdin)
test = doctest.DocTestParser().get_doctest(text, {}, name, filename, line)
result = doctest.DocTestRunner().run(test, out=sys.stderr.write)
print(json.dumps([result.attempted, result.failed]))
"""


def _standalone_blocks(doc: str) -> Iterator[tuple[int, str]]:
    """Yield paragraphs containing prompts, retaining source offsets for diagnostics."""
    lines = doc.splitlines()
    start = 0
    for index, line in enumerate([*lines, ""]):
        if line.strip():
            continue
        block = "\n".join(lines[start:index])
        if doctest.DocTestParser().get_examples(block):
            yield start, block
        start = index + 1


def audit_public_docs(package: Path, modules: tuple[str, ...] | None = None, *,
                      strict_standalone_examples: bool = False) -> dict[str, object]:
    """Check declared public definitions and run examples using the installed package."""
    if modules is None:
        modules = _public_modules(package)
    runner = doctest.DocTestRunner()
    doc_parser = doctest.DocTestParser()
    examples = failures = blocks = failed_blocks = 0

    def run_examples(doc: str, name: str, source: Path, line: int) -> None:
        nonlocal examples, failures, blocks, failed_blocks
        if strict_standalone_examples:
            for offset, block in _standalone_blocks(doc):
                output = subprocess.check_output(
                    [sys.executable, "-I", "-B", "-c", _STANDALONE],
                    input=json.dumps([block, name, str(source), line + offset]), text=True,
                )
                attempted, failed = json.loads(output)
                examples += attempted
                failures += failed
                blocks += 1
                failed_blocks += int(failed > 0)
        else:
            test = doc_parser.get_doctest(doc, namespace, name, str(source), line)
            result = runner.run(test)
            blocks += int(bool(test.examples))
            failed_blocks += int(result.failed > 0)

    rows = []
    missing = []
    for module in modules:
        path = package / f"{module}.pyi"
        if module == "errors":
            if path.exists():
                raise ValueError("errors.pyi must not shadow errors.py")
            path = path.with_suffix(".py")
        elif not path.is_file():
            raise ValueError(f"{path.name}: missing public stub")
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        _check_raises(path, module, tree, missing)
        definitions = [(name, path, node) for name, node in public_definitions(tree, module)]
        imported = import_module("rstimes" if module == "__init__" else f"rstimes.{module}")
        expected = runtime_definitions(module, imported)
        module_doc = ast.get_docstring(tree)
        if path.suffix == ".pyi":
            summary = _summary(ast.get_docstring(tree, clean=False))
            if not summary or imported.__doc__ != summary:
                missing.append((path.name, "__doc__", "runtime summary"))
            if module == "pldt":
                check_pldt_docs(package, tree, expected, missing)
            else:
                _check_summaries(imported, tree, module, expected, missing)
        declared = {name for name, _, _ in definitions}
        if module == "__init__":
            declared.update(alias.name for node in tree.body
                            if isinstance(node, ast.ImportFrom) and node.level == 1
                            for alias in node.names if alias.asname == alias.name)
        inherited = 0
        for name in sorted(expected.keys() - declared):
            owner = expected[name]
            matches = []
            if owner is not None and path.suffix == ".py" and owner.__module__ != imported.__name__:
                matches = [(name, source, node) for source, node in inherited_definition(
                    package, owner, name.rsplit(".", 1)[1])]
                definitions.extend(matches)
                inherited += len(matches)
            if not matches:
                missing.append((path.name, name, "public declaration"))
        namespace = {} if strict_standalone_examples else example_globals(imported, path, tree)
        if module_doc:
            run_examples(module_doc, path.name, path, 0)
        for name, source, node in definitions:
            filename = source.relative_to(package).as_posix()
            doc = ast.get_docstring(node)
            if (module == "pydt" and isinstance(node, ast.FunctionDef)
                    and expected.get(name) in (imported.Pydt, imported.Pydt.__base__)):
                check_pydt_signature(node, imported.Pydt)
            if not doc:
                missing.append((filename, name, "docstring"))
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if node.returns is None:
                    missing.append((filename, name, "return annotation"))
                arguments = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
                arguments.extend(arg for arg in (node.args.vararg, node.args.kwarg) if arg is not None)
                for argument in arguments:
                    if argument.arg not in ("self", "cls") and argument.annotation is None:
                        missing.append((filename, name, argument.arg))
            run_examples(doc or "", f"{filename}:{name}", source, node.lineno - 1)
        rows.append({"file": path.name, "definitions": len(definitions),
                     "runtime_definitions": len(expected), "inherited_declarations": inherited})
    if not strict_standalone_examples:
        summary = runner.summarize()
        examples, failures = summary.attempted, summary.failed
    return {"version_link_mismatches": version_link_mismatches(package),
            "files": rows, "definitions": sum(row["definitions"] for row in rows),
            "missing": missing, "examples": examples, "example_failures": failures,
            "strict_standalone_examples": strict_standalone_examples,
            "example_blocks": blocks, "failed_example_blocks": failed_blocks}


def main() -> int:
    require_debug()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence-dir", type=Path, default=ROOT / "evidence")
    parser.add_argument("--strict-standalone-examples", action="store_true",
                        help="Run each blank-line-separated doctest block in a fresh isolated interpreter")
    args = parser.parse_args()
    args.evidence_dir.mkdir(parents=True, exist_ok=True)
    import rstimes

    package = Path(str(rstimes.__file__)).resolve().parent
    modules = _public_modules(package)
    result = audit_public_docs(package, modules, strict_standalone_examples=args.strict_standalone_examples)
    native = Path(str(import_module("rstimes._native").__file__)).resolve()
    result["package"] = str(package)
    result["native"] = str(native)
    result["native_sha256"] = hashlib.sha256(native.read_bytes()).hexdigest()
    result["stub_sha256"] = {
        path.relative_to(package).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(package.rglob("*.pyi"))
    }
    (args.evidence_dir / "public-docs-audit.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result))
    check_docs(result, modules)
    return int(bool(result["missing"] or result["example_failures"] or result["version_link_mismatches"]))


if __name__ == "__main__":
    raise SystemExit(main())
