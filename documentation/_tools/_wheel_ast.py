"""Read public declarations from installed stubs and inline modules."""
import ast
import importlib
import inspect
from pathlib import Path


def declarations(path):
    if not path.exists() and path.suffix == ".pyi":
        path = path.with_suffix(".py")
    tree = ast.parse(path.read_bytes(), filename=str(path))
    if path.suffix == ".pyi":
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                clean_defaults(node)
            elif isinstance(node, ast.ClassDef) and node.name == "Pydt":
                node.bases = [ast.parse("datetime.datetime", mode="eval").body]
            elif isinstance(node, ast.ClassDef) and node.name == "Pddt":
                node.body = [item for item in node.body if not (
                    isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name)
                    and item.target.id == "_data"
                )]
        tree.body = [node for node in tree.body if not (
            isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
            and node.target.id == "_UNSET"
        )]
        return tree
    keep = []
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            if node.name.startswith("_") and node.name not in {"_PddtNamespace", "_ReplaceFields"}:
                continue
            if node.name == "Pydt":
                cls = importlib.import_module("rstimes.pydt").Pydt
                for base in cls.__mro__[1:]:
                    if not base.__module__.startswith("rstimes."):
                        continue
                    source = Path(inspect.getfile(base))
                    if source.suffix != ".py":
                        continue
                    parent = next(c for c in ast.parse(source.read_bytes()).body
                                  if isinstance(c, ast.ClassDef) and c.name == base.__name__)
                    existing = {getattr(n, "name", None) for n in node.body}
                    for member in parent.body:
                        if (isinstance(member, ast.FunctionDef) and not member.name.startswith("_")
                                and member.name not in existing):
                            member.declaration_file = source.relative_to(path.parent).as_posix()
                            node.body.append(member)
                node.bases = [ast.parse("datetime.datetime", mode="eval").body]
            clean_class(node)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                node.names = [item for item in node.names if not item.name.startswith("_")]
                if not node.names or (node.module or "").startswith("_"):
                    continue
        elif isinstance(node, ast.Assign):
            if not (isinstance(node.value, ast.Call) and ast.unparse(node.value.func) == "TypeVar"):
                continue
        elif not isinstance(node, (ast.Import, ast.TypeAlias, ast.AnnAssign)):
            if node is not tree.body[0] or not ast.get_docstring(tree):
                continue
        keep.append(node)
    tree.body = keep
    return tree


def overloaded(method):
    return any(ast.unparse(d) in {"overload", "typing.overload"} for d in method.decorator_list)


def clean_class(cls):
    members = []
    for node in cls.body:
        if isinstance(node, ast.If) and ast.unparse(node.test) in {"TYPE_CHECKING", "typing.TYPE_CHECKING"}:
            members.extend(node.body)
        else:
            members.append(node)
    overloads = {n.name for n in members if isinstance(n, ast.FunctionDef) and overloaded(n)}
    body = cls.body[:1] if ast.get_docstring(cls) else []
    for node in members:
        if isinstance(node, ast.AnnAssign):
            if isinstance(node.target, ast.Name) and not node.target.id.startswith("_"):
                body.append(node)
        if not isinstance(node, ast.FunctionDef):
            continue
        if node.name.startswith("_") and not node.name.endswith("__"):
            continue
        if node.name in overloads and not overloaded(node):
            continue
        node.body = (node.body[:1] if ast.get_docstring(node) else []) + [ast.Expr(ast.Constant(Ellipsis))]
        clean_defaults(node)
        body.append(node)
    cls.body = body or [ast.Expr(ast.Constant(Ellipsis))]


def clean_defaults(node):
    for defaults in (node.args.defaults, node.args.kw_defaults):
        for index, value in enumerate(defaults):
            if value and any(isinstance(n, ast.Name) and n.id == "_UNSET" for n in ast.walk(value)):
                defaults[index] = ast.Constant(Ellipsis)
