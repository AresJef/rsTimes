"""Transfer verified wheel URL occurrences from full to the site verifier."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import runpy
import sys

URL = re.compile(r"https://aresjef\.github\.io/rsTimes/[^\s<>\x60\"']+")
FIELDS = ("product_version", "wheel_sha256", "native", "payload")


def scan(package, identity):
    sources = {}
    occurrences = []
    for path in sorted(package.rglob("*")):
        if path.suffix not in {".py", ".pyi"}:
            continue
        key = path.relative_to(package).as_posix()
        sources[key] = hashlib.sha256(path.read_bytes()).hexdigest()
        for line, text in enumerate(path.read_text().splitlines(), 1):
            for match in URL.finditer(text):
                occurrences.append(dict(file=key, line=line, column=match.start()+1, url=match[0]))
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
    seen = set()
    positions = set()
    for row in manifest["occurrences"]:
        position = (row["file"], row["line"], row["column"])
        if position in positions or row["file"] not in sources or row["url"] not in expected:
            raise ValueError(f"Unregistered or duplicate occurrence {row}")
        positions.add(position)
        seen.add(row["url"])
    if seen != expected.keys() or not seen:
        raise ValueError("Missing contracted wheel deep links")
    if "baseline_occurrences" in contract:
        required = Counter((location["file"], item["target"])
                           for item in contract["links"] for location in item["locations"])
        actual = Counter((row["file"], row["url"]) for row in manifest["occurrences"])
        if sum(required.values()) != contract["baseline_occurrences"] or required - actual:
            raise ValueError("Missing contracted source occurrences")
    for url, rule in expected.items():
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


if __name__ == "__main__":
    package = runpy.run_path(str(Path(__file__).with_name("installed.py")))["verify"]()
    identity = json.loads(Path(sys.argv[1]).read_text())
    Path(sys.argv[2]).write_text(json.dumps(scan(package, identity), indent=2))
