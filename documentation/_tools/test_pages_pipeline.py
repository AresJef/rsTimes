"""Installed-wheel regression tests for the Pages evidence producers."""
import ast
import hashlib
import json
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import rstimes

TOOLS = Path(__file__).resolve().parent
DATA = TOOLS.parent / "_data"
PACKAGE = Path(rstimes.__file__).resolve().parent


def tool(name):
    return runpy.run_path(str(TOOLS / (name + ".py")))


class Pipeline(unittest.TestCase):
    def test_declarations(self):
        read = tool("_wheel_ast")["declarations"]
        aliases = tool("public_types")["declarations"]
        for module, owner, count in [("pydt", "Pydt", 1), ("pddt", "Pddt", 19)]:
            tree = read(PACKAGE / (module + ".pyi"))
            names = {n.name.id for n in tree.body if isinstance(n, ast.TypeAlias)}
            self.assertEqual(len(names), count)
            self.assertTrue(names <= aliases(tree).keys())
            cls = next(n for n in tree.body if getattr(n, "name", "") == owner)
            members = [n for n in cls.body if isinstance(n, ast.FunctionDef)]
            self.assertNotIn("_UNSET", ast.unparse(cls))
            sentinel_owner = "Pydt" if module == "pydt" else "_PddtNamespace"
            target = next(n for n in tree.body if getattr(n, "name", "") == sentinel_owner)
            replace = next(n for n in target.body if getattr(n, "name", "") == "replace")
            self.assertIn("=...", ast.unparse(replace))
            if module == "pydt":
                self.assertIn("DatetimeLike", names)
                parent = ast.parse((PACKAGE / "_core/pydt_calendar.py").read_bytes())
                methods = {n.name for n in ast.walk(parent) if isinstance(n, ast.FunctionDef)
                           and not n.name.startswith("_")}
                self.assertEqual(len(methods), 20)
                self.assertTrue(methods <= {n.name for n in members})
            required = ["__sub__"] if module == "pydt" else ["__add__", "__sub__", "__radd__"]
            for name in required:
                signatures = [n for n in members if n.name == name]
                self.assertGreater(len(signatures), 1)
                self.assertTrue(all(tool("_wheel_ast")["overloaded"](n) for n in signatures))

    def test_examples(self):
        with TemporaryDirectory() as work:
            old = sys.argv
            try:
                sys.argv = ["extract_stubs.py", "--output", work]
                extractor = tool("extract_stubs")
            finally:
                sys.argv = old
            sections = {s["title"] for s in extractor["sections"]
                        if s["module"] == "pddt" and s["owner"] == "strftime"}
            self.assertEqual(sections, {"Examples", "Additional examples"})
            unknown = ast.parse('"""Unknown\n-------\n>>> 1"""')
            with self.assertRaises(ValueError):
                extractor["for_website"](unknown, "unknown")

    def test_projections(self):
        validate = tool("assemble_evidence")["validate_projection"]
        for profile in ("current", "optional-exports"):
            selected = tool("receiver_evidence")["profile_for"]({"id": "case", "profiles": [profile]})
            self.assertEqual(selected, profile)
            with TemporaryDirectory() as work:
                report = Path(work) / "inventory.json"
                with self.assertRaises(FileNotFoundError):
                    validate(profile, report)
                report.write_text(json.dumps(dict(status="pass", projection="current")))
                validate(profile, report)
                report.write_text(json.dumps(dict(status="pass", projection="full")))
                with self.assertRaises(ValueError):
                    validate(profile, report)

    def test_fixture_groups(self):
        groups = tool("fixtures")["groups"]
        matcher = tool("check_coverage")["CONTRACT"]
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "_data").mkdir()
            (root / "_checks").symlink_to(TOOLS.parent / "_checks")
            files = ["api/inherited-pldt-optional.txt", "api/inherited-pldt-optional-dependencies.txt"]
            (root / "_data/fixture-groups.json").write_text(json.dumps({"host.md": files}))
            first, second = groups(root, "host.md", matcher)
            self.assertTrue(first[1] and second[1])
            self.assertTrue(first[1].keys().isdisjoint(second[1]))

    def test_isolation(self):
        self.assertEqual(tool("installed")["verify"](), PACKAGE)
        with TemporaryDirectory() as work:
            for flags, cwd in [(["-I"], work), (["-B"], work), (["-I", "-B"], TOOLS)]:
                result = subprocess.run([sys.executable, *flags, str(TOOLS / "installed.py")],
                                        cwd=cwd, capture_output=True)
                self.assertNotEqual(result.returncode, 0)

    def test_links(self):
        links = tool("deeplinks")
        payload = {p.relative_to(PACKAGE).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                   for p in PACKAGE.rglob("*") if p.suffix in {".py", ".pyi", ".so", ".pyd"}}
        identity = dict(product_version="1.1.2", wheel_sha256="fixture", payload=payload,
                        native={k: v for k, v in payload.items() if k.endswith((".so", ".pyd"))})
        manifest = links["scan"](PACKAGE, identity)
        rules = json.loads((DATA / "deeplink-1.1.2-contract.json").read_text())
        expected = {rule["source"] for rule in rules["links"]}
        observed = {o["url"] for o in manifest["occurrences"]}
        if observed == expected:
            self.assertEqual(len(manifest["occurrences"]), 174)
        else:
            self.assertEqual(observed, {rule["target"] for rule in rules["links"]})
        self.assertEqual(len(expected), 54)
        self.assertEqual(len({r["target"] for r in rules["links"]}), 58)
        self.assertEqual(sum(len(r["locations"]) for r in rules["links"]), 174)
        rule = rules["links"][0]
        manifest["occurrences"] = [dict(manifest["occurrences"][0], url=rule["target"])]
        page, fragment = rule["target"].split("/rsTimes/")[1].split("#")
        document = tool("check_site")["Document"]()
        document.feed(f'<p id="{fragment}">example</p>')
        trace = dict(example_link=page.split("/", 1)[1] + "#" + fragment,
                     observations=[dict(entry=p, receiver=r, effect="called", phase="visible") for p, r in rule["receivers"]])
        def check():
            links["validate"](manifest, identity, {"links": [rule]}, {page: document}, {fragment: trace})
        check()
        old = trace["observations"]
        trace["observations"] = [dict(o, receiver="wrong") for o in old]
        with self.assertRaises(ValueError):
            check()
        trace["observations"] = old
        document.ids.append(fragment)
        with self.assertRaises(ValueError):
            check()
        document.ids.pop()
        manifest["occurrences"].clear()
        with self.assertRaises(ValueError):
            check()

    def test_expression(self):
        observer = tool("observe_receivers")
        entry = "polars.Expr.pldt.as_unit"
        validate = tool("receiver_evidence")["require_expression"]
        code = """import polars as pl
import rstimes.pldt
frame = pl.DataFrame({"date": pl.Series([1000], dtype=pl.Datetime("ns"))})
expr = pl.col("date").pldt.as_unit("us")
table = frame.select(expr)
"""
        def evidence(source, checks):
            trace = observer["visible"](source, observer["Observer"]([entry]), "test", None, checks)
            self.assertIsNone(trace["exception"])
            return trace["uses"]
        checks = "query = frame.lazy().select(expr)\nquery.collect_schema()\nquery.collect()"
        validate(entry, evidence(code, checks))
        for source, backend in [(code, ""), (code, checks.replace("query.collect_schema()", "")),
                                (code, checks.replace("frame.lazy().select(expr)", "table.lazy()")),
                                ("", code + checks)]:
            with self.assertRaises(ValueError):
                validate(entry, evidence(source, backend))


if __name__ == "__main__":
    unittest.main()
