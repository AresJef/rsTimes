"""Extract the public API declarations from an installed wheel for AutoAPI."""
from __future__ import annotations

import argparse
import ast
import copy
import hashlib
import importlib.metadata
import json
import re
import runpy
from pathlib import Path
import rstimes

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--output", type=Path, required=True, help='Generated stub root; the rstimes package directory is created inside it.')
args = parser.parse_args()
args.output = args.output / 'rstimes'
args.output.mkdir(parents=True, exist_ok=True)
package = Path(rstimes.__file__).resolve().parent
present_public_types = runpy.run_path(str(Path(__file__).with_name("public_types.py")))["present"]
public_classes = {"Delta", "Configs", "Pydt", "Pddt", "Pldt", "RstimesError", "ParseError", "ConfigError", "DependencyWarning"}
public_functions = {"parse", "parse_str", "parse_to_epoch", "parse_to_integer", "parse_to_float",
                    "to_unix_ms", "from_unix_ms"}

sections = []

def short_parser_overload(node):
    args = node.args
    first = "dtstr" if node.name == "parse_str" else "dtobj"
    expected = [first, "default", "yearfirst", "dayfirst", "ignoretz", "isoformat", "strict", "cfg", "dtclass"]
    return (node.name in {"parse", "parse_str"} and overloaded(node)
            and [arg.arg for arg in args.posonlyargs] == expected and not args.args and not args.kwonlyargs
            and not args.defaults and not args.vararg and not args.kwarg
            and ast.unparse(node.returns) == "_DT"
            and ast.unparse(args.posonlyargs[-1].annotation) == "type[_DT]")


def for_website(node, module):
    """Use the shipped description with links to standalone website examples."""
    doc = ast.get_docstring(node)
    if not doc:
        return
    lines = doc.splitlines()
    starts = [i for i in range(len(lines) - 1)
              if lines[i].strip() and re.fullmatch(r"-{3,}", lines[i + 1])]
    for position, start in reversed(list(enumerate(starts))):
        if lines[start] not in {"Example", "Examples", "Additional examples"}:
            continue
        end = starts[position + 1] if position + 1 < len(starts) else len(lines)
        line = node.body[0].lineno if isinstance(node, ast.Module) else node.lineno
        sections.append(dict(module=module, owner=getattr(node, "name", "module"),
                             line=line, title=lines[start], text="\n".join(lines[start+2:end])))
        del lines[start:end]
    content = "\n".join(lines).strip()
    if re.search(r"(?m)^\s*(?:>>> |\.\. (?:code|code-block|sourcecode|literalinclude)::|\x60\x60\x60(?:python|pycon))", content):
        raise ValueError(f"Unrouted executable example in {module}.{getattr(node, 'name', 'module')}")
    rendered = []
    for line in content.splitlines():
        if re.match(r"^[\w ,]+ : ", line):
            # Napoleon parses prose unions in type fields.
            rendered.append(line.replace("bool | numpy.bool_", "bool or numpy.bool_"))
        else:
            rendered.append(re.sub(r"(?<![`\w])numpy\.bool_(?![`\w])", "``numpy.bool_``", line))
    content = "\n".join(rendered)
    # reStructuredText requires a blank line before a bullet list.
    content = re.sub(r"(?m):\n(?=- )", ":\n\n", content)
    content = content.replace("copy.replace(value, **changes)", "``copy.replace(value, **changes)``")
    if module == "parser" and getattr(node, "name", None) in ("parse", "parse_str", "parse_to_epoch"):
        if short_parser_overload(node):
            node.positional_dtclass = True
            node.body[0].value.value = content
            return
        headings = list(re.finditer(r"(?m)^Notes\n-----$", content))
        boolean = content.find("Boolean options accept")
        if len(headings) != 1 or content.count("Boolean options accept") != 1 or boolean < headings[0].end():
            raise ValueError(f"Place Boolean options in one Notes section for {node.name}.")
    node.body[0].value.value = content


def parser_description(group):
    # Share the option descriptions and Notes once across all three constructors.
    full = [ast.get_docstring(node) for node in group if not getattr(node, "positional_dtclass", False)]
    if len(full) != 3 or len(group) != 4:
        raise ValueError("Expected one positional dtclass overload")
    default = full[0]
    notes = [doc.split("Boolean options accept", 1)[1].split("\n\n", 1)[0] for doc in full]
    if len(set(notes)) != 1:
        raise ValueError("Inconsistent Boolean options across parser overloads")
    if any(doc.count("dtclass : ") != 1 or doc.count("\nParseError\n") != 1 for doc in full):
        raise ValueError("Missing parser parameter or exception boundary")
    anchor = group[0].name.replace("_", "-")
    options = default.split("Parameters\n----------\n", 1)[1].split("dtclass : ", 1)[0]
    errors = default.split("Raises\n------\n", 1)[1]
    errors = errors.replace("\nParseError\n", "\n    A custom callable returned neither a datetime instance nor None.\nParseError\n")
    intro = ("Parse date or datetime text." if group[0].name == "parse_str"
             else "Convert text or a scalar date/time value.")
    return f"""{intro}

Parameters
----------
{options}dtclass : datetime subclass, callable or None, default None
    Select how to construct the result from the completed fields.
    Exceptions from a supplied class or callable propagate unchanged.

Returns
-------
datetime.datetime
    With dtclass=None or omitted, return a standard-library datetime.
datetime subclass
    With a :ref:`datetime subclass <{anchor}-dtclass-type>`, return an
    instance of that subclass. The subclass handles regional time gaps
    and repeated times.
datetime instance or None
    With a :ref:`custom callable <{anchor}-dtclass-callable>`, return its
    result. The callable receives year, month, day, hour, minute, second,
    microsecond, tzinfo and fold by keyword.

Raises
------
{errors}"""


def normalize_receivers(tree):
    """Keep AutoAPI from leaving a leading slash after it hides self or cls."""
    for owner in ast.walk(tree):
        if not isinstance(owner, ast.ClassDef):
            continue
        for method in owner.body:
            if not isinstance(method, ast.FunctionDef):
                continue
            positional = method.args.posonlyargs
            if len(positional) == 1 and positional[0].arg in {"self", "cls"}:
                method.args.args.insert(0, positional.pop())


def merge_overloads(tree):
    # AutoAPI 3.9 keeps every signature but replaces the group docstring on
    # each declaration. Only the final shadow declaration needs the full text.
    for owner in [tree, *(node for node in tree.body if isinstance(node, ast.ClassDef))]:
        groups = {}
        for node in owner.body:
            if isinstance(node, ast.FunctionDef) and overloaded(node):
                groups.setdefault(node.name, []).append(node)
        for name, group in groups.items():
            if len(group) < 2:
                continue
            if owner is tree and name in {"parse", "parse_str"}:
                content = parser_description(group)
            else:
                branches = []
                for node in group:
                    operand = (node.args.posonlyargs + node.args.args)[-1]
                    heading = f"{ast.unparse(operand.annotation)} → {ast.unparse(node.returns)}"
                    branches.append(f".. rubric:: {heading}\n\n{ast.get_docstring(node)}")
                # Two blank lines close the preceding NumPy section in Napoleon.
                content = "\n\n\n".join(branches)
            group[-1].body[0].value.value = content


wheel_ast = runpy.run_path(str(Path(__file__).with_name("_wheel_ast.py")))
overloaded = wheel_ast["overloaded"]
type_definitions = {}
for name in ("__init__", "delta", "parser", "pydt", "pddt", "pldt", "errors"):
    tree = wheel_ast["declarations"](package / (name + ".pyi"))
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef)):
            for_website(node, name)
    type_definitions[name] = present_public_types(tree)
    normalize_receivers(tree)
    merge_overloads(tree)
    if name == 'pldt':
        namespaces = []
        for cls in (n for n in tree.body if isinstance(n, ast.ClassDef) and n.name in ('_SeriesNamespace', '_ExprNamespace')):
            root = 'polars.Series.pldt' if cls.name == '_SeriesNamespace' else 'polars.Expr.pldt'
            members = []
            for node in cls.body:
                if not isinstance(node, ast.FunctionDef) or node.name.startswith('_'):
                    continue
                method = copy.deepcopy(node)
                method.decorator_list = []
                method.args.args = [a for a in method.args.args if a.arg != 'self']
                signature = ast.unparse(method).splitlines()[0][4:-1]
                members.append({'name': node.name, 'signature': signature, 'property': any(isinstance(d, ast.Name) and d.id == 'property' for d in node.decorator_list), 'docstring': ast.get_docstring(node) or ''})
            namespaces.append({'path': root, 'members': members})
        assert {n['path'] for n in namespaces} == {'polars.Series.pldt', 'polars.Expr.pldt'}
        snapshot = {'stub_sha256': hashlib.sha256((package / 'pldt.pyi').read_bytes()).hexdigest(), 'namespaces': namespaces}
        (args.output / 'namespaces.json').write_text(json.dumps(snapshot, indent=2) + '\n')
    tree.body = [n for n in tree.body if not isinstance(n, ast.ClassDef) or n.name in public_classes]
    tree.body = [n for n in tree.body if not isinstance(n, ast.FunctionDef) or n.name in public_functions]
    (args.output / (name + ".pyi")).write_text(ast.unparse(tree) + "\n")
(args.output / "public-types.json").write_text(json.dumps(type_definitions, indent=2) + "\n")
(args.output / "example-sections.json").write_text(json.dumps(sections, indent=2))
provenance = {
    'product_version': importlib.metadata.version('rstimes'),
    'native': {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in package.iterdir() if p.suffix in ('.so', '.pyd')},
    'stubs': {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in package.glob('*.pyi')},
    'payload': {p.relative_to(package).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in package.rglob('*') if p.is_file() and '__pycache__' not in p.parts and p.suffix != '.pyc'},
}
(args.output / '_provenance.json').write_text(json.dumps(provenance, indent=2) + '\n')
print(f"Extracted seven public stub modules from {package}")
