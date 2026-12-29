"""Reverse-map the installed surface and reject semantic and artifact mutations."""
import ast
from datetime import UTC, datetime, timedelta, timezone
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from bench import paired
from worker import Pydt, canonical, failure, identity
sys.path.pop(0)


def coverage():
    names = {name for name in dir(Pydt) if not name.startswith("_")}
    declared = {name for cls in Pydt.__mro__ if cls.__module__.startswith("rstimes.")
                for name in vars(cls) if not name.startswith("_")}
    index = {name: [] for name in sorted(names)}
    for row in paired.read(HERE / "performance-inputs.json")["rows"]:
        paired.require(row["role"] in ("core", "guard", "diagnostic") and row["family"], row["id"])
        attrs = {node.attr for node in ast.walk(ast.parse(row["expression"], mode="eval"))
                 if isinstance(node, ast.Attribute) and node.attr in names}
        if row["family"] in ("Pddt", "Pldt"):
            attrs.clear()  # Their tz_convert belongs to the container.
        paired.require(sorted(attrs) == row["members"], "wrong members " + row["id"])
        for name in attrs:
            index[name].append(row["id"])
    missing = [name for name, rows in index.items() if not rows]
    paired.require(len(declared) == 108 and declared <= names and not missing, f"{len(declared)} members, missing {missing}")
    return ({name: index[name] for name in sorted(declared)},
            {name: index[name] for name in sorted(names - declared)})


def rejection(call):
    try:
        call()
    except ValueError as error:
        return str(error)
    raise AssertionError("mutation escaped")


def probe(root):
    plan = paired.read(root / "plan.json")
    spec = plan["sides"]["A"]
    info = identity(Path(spec["wheel"]))
    paired.verify(info, spec, plan["abi"])
    outputs = paired.read(root / "equivalence.json")["outputs"]
    evidence = {}

    def reject(key, left, right):
        evidence[key] = rejection(lambda: paired.compare(key, left, right))

    utc = Pydt(2024, 5, 7, 4, tzinfo=UTC)
    paired.compare("W05", outputs["W05"], canonical(utc))
    reject("type", outputs["W05"], canonical(datetime(2024, 5, 7, 4, tzinfo=UTC)))
    reject("utc", outputs["W05"], canonical(utc.replace(tzinfo=timezone(timedelta(0), "UTC"))))
    reject("fold", outputs["W05"], canonical(utc.replace(fold=1)))
    reject("zero", canonical(-0.0), canonical(0.0))
    try:
        utc.replace(month=13)
    except ValueError as exc:
        paired.compare("E01", outputs["E01"], failure(exc))
        exc.__notes__.clear()
        reject("entry_note", outputs["E01"], failure(exc))
    else:
        raise AssertionError("missing invalid month error")
    error = ValueError("invalid")
    error.add_note("field")
    original = failure(error)
    other = TypeError("invalid")
    other.add_note("field")
    reject("exception", original, failure(other))
    error.__cause__ = TypeError("cause")
    reject("cause", original, failure(error))
    error.__cause__ = None
    error.__notes__.clear()
    reject("note", original, failure(error))
    for key in ("abi", "wheel_sha256", "native_sha256"):
        changed = {**info, key: "wrong"}
        evidence[key] = rejection(lambda: paired.verify(changed, spec, plan["abi"]))
    return evidence


if __name__ == "__main__":
    index, inherited = coverage()
    result = dict(count=len(index), members=index, inherited=inherited)
    if len(sys.argv) > 1:
        result["rejected"] = probe(Path(sys.argv[1]))
    print(json.dumps(result, indent=2))
