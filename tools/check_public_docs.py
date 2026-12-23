"""Check public signatures and run doctests from the installed package."""

from __future__ import annotations

import argparse
import ast
from collections.abc import Iterator
from datetime import date, datetime, time, timedelta, timezone
import doctest
from importlib import import_module
import inspect
import json
from pathlib import Path
import re
import sys
import tomllib
from types import ModuleType
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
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
PUBLIC_MODULES = ("__init__", "delta", "errors", "parser", "pddt", "pldt", "pydt")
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
        if isinstance(target, property):
            target = target.fget
        elif isinstance(target, (classmethod, staticmethod)):
            target = target.__func__
        if member == "isocalendar" or name in NAMESPACES["pldt"]:
            # Only these projections replace the implementation's first line.
            doc = sources[owner.__name__][member or "__doc__"]
        else:
            doc = ast.get_docstring(declarations[name]) or ""
        if target is None or target.__doc__ != doc.partition("\n")[0]:
            missing.append(("pldt.pyi", name, "runtime summary"))


def audit_public_docs(package: Path, modules: tuple[str, ...] = PUBLIC_MODULES) -> dict[str, object]:
    """Check declared public definitions and run examples using the installed package."""
    runner = doctest.DocTestRunner()
    doc_parser = doctest.DocTestParser()
    rows = []
    missing = []
    for module in modules:
        path = package / f"{module}.pyi"
        if not path.is_file():
            path = path.with_suffix(".py")
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        definitions = [(name, path, node) for name, node in public_definitions(tree, module)]
        imported = import_module("rstimes" if module == "__init__" else f"rstimes.{module}")
        expected = runtime_definitions(module, imported)
        if module == "pldt":
            check_pldt_docs(package, tree, expected, missing)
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
        namespace = example_globals(imported, path, tree)
        module_doc = ast.get_docstring(tree)
        if module_doc:
            runner.run(doc_parser.get_doctest(module_doc, namespace, path.name, str(path), 0))
        for name, source, node in definitions:
            filename = source.relative_to(package).as_posix()
            doc = ast.get_docstring(node)
            if (module == "pydt" and isinstance(node, ast.FunctionDef)
                    and expected.get(name) in (imported.Pydt, imported.Pydt.__base__)):
                descriptor = getattr(imported.Pydt, node.name)
                # CPython strips the Argument Clinic header when exposing __doc__.
                summary = (descriptor.__doc__ or "").strip().partition("\n")[0]
                if (node.name not in {"weekday", "isoweekday"}
                        and (not summary or summary != (doc or "").strip().partition("\n")[0])):
                    missing.append((filename, name, "runtime summary"))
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
            runner.run(doc_parser.get_doctest(doc or "", namespace, f"{filename}:{name}",
                                             str(source), node.lineno - 1))
        rows.append({"file": path.name, "definitions": len(definitions),
                     "runtime_definitions": len(expected), "inherited_declarations": inherited})
    summary = runner.summarize()
    return {"version_link_mismatches": version_link_mismatches(package),
            "files": rows, "definitions": sum(row["definitions"] for row in rows),
            "missing": missing, "examples": summary.attempted, "example_failures": summary.failed}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence-dir", type=Path, default=ROOT / "evidence")
    args = parser.parse_args()
    args.evidence_dir.mkdir(parents=True, exist_ok=True)
    import rstimes

    package = Path(str(rstimes.__file__)).resolve().parent
    result = audit_public_docs(package)
    result["native"] = import_module("rstimes._native").__file__
    (args.evidence_dir / "public-docs-audit.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))
    return int(bool(result["missing"] or result["example_failures"] or result["version_link_mismatches"]))


if __name__ == "__main__":
    raise SystemExit(main())
