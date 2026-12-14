"""Transfer verified wheel URL occurrences from full to the site verifier."""
import ast
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import runpy
import sys

URL = re.compile(r"https://aresjef\.github\.io/rsTimes/[^\s<>\x60\"']+")
FIELDS = ("product_version", "wheel_sha256", "native", "payload")


def overload_role(node):
    if not any(ast.unparse(d).split(".")[-1] == "overload" for d in node.decorator_list):
        return None
    for arg in [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]:
        if arg.arg == "dtclass" and isinstance(arg.annotation, ast.Subscript):
            kind = ast.unparse(arg.annotation.value).split(".")[-1]
            if kind in {"type", "Callable"}:
                return kind.lower()
    return ast.unparse(node.args)


def declarations(body, prefix=""):
    for node in body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        name = prefix + node.name
        if ast.get_docstring(node):
            doc = node.body[0]
            yield doc, name, overload_role(node)
        yield from declarations(node.body, name + ".")


def scan(package, identity):
    sources = {}
    occurrences = []
    for path in sorted(package.rglob("*")):
        if path.suffix not in {".py", ".pyi"}:
            continue
        key = path.relative_to(package).as_posix()
        raw = path.read_bytes()
        sources[key] = hashlib.sha256(raw).hexdigest()
        source = raw.decode("utf-8")
        if not URL.search(source):
            continue
        owners = {}
        for doc, name, role in declarations(ast.parse(source, filename=key).body):
            for line in range(doc.lineno, doc.end_lineno + 1):
                owners[line] = (name, role, doc)
        slots = Counter()
        for line, text in enumerate(source.splitlines(), 1):
            for match in URL.finditer(text):
                if line not in owners:
                    raise ValueError(f"URL outside declaration documentation at {key}:{line}")
                name, role, doc = owners[line]
                if (line == doc.end_lineno and len(text[:match.end()].encode()) > doc.end_col_offset
                        or match[0] not in doc.value.value):
                    raise ValueError(f"URL outside docstring at {key}:{line}")
                # Shared implementations document several receivers in the same declaration.
                slots[name, role] += 1
                occurrences.append(dict(file=key, line=line, column=match.start()+1, url=match[0],
                                        declaration=name, overload=role, slot=slots[name, role]))
    if sources != {k: v for k, v in identity["payload"].items() if k.endswith((".py", ".pyi"))}:
        raise ValueError("Installed Python sources differ from full payload")
    return dict(identity={k: identity[k] for k in FIELDS}, sources=sources, occurrences=occurrences)


def validate(manifest, identity, contract, documents, cases):
    if manifest["identity"] != {k: identity[k] for k in FIELDS}:
        raise ValueError("Deep links came from a different wheel")
    sources = {k: v for k, v in identity["payload"].items() if k.endswith((".py", ".pyi"))}
    if manifest["sources"] != sources or not sources:
        raise ValueError("Missing wheel source hashes")
    expected = {item["target"]: item for item in contract["links"]}
    if not expected or len(expected) != len(contract["links"]):
        raise ValueError("Missing or duplicate deep link rules")

    def binding(row, url):
        return row["file"], row["declaration"], row["overload"], row["slot"], url

    required = Counter()
    for url, rule in expected.items():
        if not rule["locations"]:
            raise ValueError(f"Missing declaration for {url}")
        for location in rule["locations"]:
            if location["overload"] != rule.get("overload"):
                raise ValueError(f"Inconsistent overload role for {url}")
            required[binding(location, url)] += 1
    positions = set()
    actual = Counter()
    for row in manifest["occurrences"]:
        position = (row["file"], row["line"], row["column"])
        if position in positions or row["file"] not in sources:
            raise ValueError(f"Invalid or duplicate occurrence {row}")
        positions.add(position)
        actual[binding(row, row["url"])] += 1
    if sum(required.values()) != contract["baseline_occurrences"] or required != actual:
        raise ValueError(f"Declaration mismatch: missing {required - actual}, unexpected {actual - required}")
    for rule in [*expected.values(), *contract.get("page_only", [])]:
        url = rule["target"]
        page, fragment = url.removeprefix("https://aresjef.github.io/rsTimes/").split("#")
        if page not in documents or documents[page].ids.count(fragment) != 1:
            raise ValueError(f"Missing or ambiguous target {url}")
        case = cases.get(fragment, {})
        if case.get("example_link") != page.split("/", 1)[1] + "#" + fragment:
            raise ValueError(f"Wrong receiver case for {url}")
        observed = {(o["entry"], o["receiver"]) for o in case["observations"]
                    if o["effect"] != "operator-candidate" and o.get("phase") == "visible"}
        if not all(tuple(pair) in observed for pair in rule["receivers"]) or not rule["receivers"]:
            raise ValueError(f"Wrong receiver for {url}")
        if role := rule.get("overload"):
            result = {"type": "requested-subclass", "callable": "None"}[role]
            for entry, receiver in rule["receivers"]:
                if not any(event["entry"] == entry and event["receiver"] == receiver
                           and event.get("phase") == "visible" and event["effect"] == "called"
                           and event.get("dtclass") == role and event.get("result") == result
                           for event in case["observations"]):
                    raise ValueError(f"Missing dtclass {role} argument and result for {url}")


if __name__ == "__main__":
    package = runpy.run_path(str(Path(__file__).with_name("installed.py")))["verify"]()
    identity = json.loads(Path(sys.argv[1]).read_text())
    Path(sys.argv[2]).write_text(json.dumps(scan(package, identity), indent=2))
