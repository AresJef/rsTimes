"""Check public signatures and run doctests from the installed package."""

from __future__ import annotations

import argparse
import ast
from collections.abc import Iterator
from datetime import date, datetime, time, timedelta, timezone
import doctest
from importlib import import_module
import json
from pathlib import Path
from zoneinfo import ZoneInfo

import rstimes

ROOT = Path(__file__).resolve().parents[1]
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
            if isinstance(node, ast.ClassDef):
                if node.name.startswith("_") and (prefix or node.name not in NAMESPACES.get(module, set())):
                    continue
                yield prefix + node.name, node
                yield from members(node.body, prefix + node.name + ".")
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if not node.name.startswith("_") or (prefix and node.name in PUBLIC_PROTOCOLS):
                    yield prefix + node.name, node

    yield from members(tree.body)


def example_globals(module: str, path: Path, tree: ast.Module) -> dict[str, object]:
    """Resolve example globals from the installed implementation and stub imports."""
    imported = rstimes if module == "__init__" else import_module(f"rstimes.{module}")
    # Match the established example context, including builtin date/time classes.
    namespace = dict(vars(rstimes), date=date, datetime=datetime, time=time, timedelta=timedelta,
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
        definitions = list(public_definitions(tree, module))
        namespace = example_globals(module, path, tree)
        module_doc = ast.get_docstring(tree)
        if module_doc:
            runner.run(doc_parser.get_doctest(module_doc, namespace, path.name, str(path), 0))
        for name, node in definitions:
            doc = ast.get_docstring(node)
            if not doc:
                missing.append((path.name, name, "docstring"))
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if node.returns is None:
                    missing.append((path.name, name, "return annotation"))
                arguments = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
                arguments.extend(arg for arg in (node.args.vararg, node.args.kwarg) if arg is not None)
                for argument in arguments:
                    if argument.arg not in ("self", "cls") and argument.annotation is None:
                        missing.append((path.name, name, argument.arg))
            runner.run(doc_parser.get_doctest(doc or "", namespace, f"{path.name}:{name}",
                                             str(path), node.lineno - 1))
        rows.append({"file": path.name, "definitions": len(definitions)})
    summary = runner.summarize()
    return {"files": rows, "definitions": sum(row["definitions"] for row in rows),
            "missing": missing, "examples": summary.attempted, "example_failures": summary.failed}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence-dir", type=Path, default=ROOT / "evidence")
    args = parser.parse_args()
    args.evidence_dir.mkdir(parents=True, exist_ok=True)
    package = Path(str(rstimes.__file__)).resolve().parent
    result = audit_public_docs(package)
    result["native"] = import_module("rstimes._native").__file__
    (args.evidence_dir / "public-docs-audit.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))
    return int(bool(result["missing"] or result["example_failures"]))


if __name__ == "__main__":
    raise SystemExit(main())
