"""Installed-wheel regression tests for the Pages evidence producers."""
import ast
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import rstimes

TOOLS = Path(__file__).resolve().parent
DATA = TOOLS.parent / "_data"
PACKAGE = Path(rstimes.__file__).resolve().parent


def tool(name):
    return runpy.run_path(str(TOOLS / (name + ".py")))


class Pipeline(unittest.TestCase):
    def test_publication_stage(self):
        check = tool("check_site")["check_publication_stage"]
        target = json.loads((TOOLS.parent / "target.json").read_text())
        self.assertEqual(target["publication_stage"], "redirect")
        check(target, "redirect")
        check({"publication_stage": "preserve"}, "preserve")
        for configured, built in [("preserve", "redirect"), ("redirect", "preserve")]:
            with self.assertRaisesRegex(ValueError, "require redirect"):
                check(dict(target, publication_stage=configured), built)

    def test_datetime_shadow(self):
        tree = ast.parse("import datetime as _dt\nfrom datetime import datetime, date as _date")
        tool("public_types")["present"](tree)
        self.assertEqual(ast.unparse(tree), "import datetime as _dt\nfrom datetime import date as _date")

    def test_extracted_overload_descriptions(self):
        wheel = tool("_wheel_ast")

        def groups(tree):
            result = defaultdict(list)
            owners = [tree, *(node for node in tree.body if isinstance(node, ast.ClassDef))]
            for owner in owners:
                for node in owner.body:
                    if isinstance(node, ast.FunctionDef) and wheel["overloaded"](node):
                        result[getattr(owner, "name", None), node.name].append(node)
            return result

        with TemporaryDirectory() as work, patch.object(sys, "argv", ["extract_stubs.py", "--output", work]):
            extractor = tool("extract_stubs")
            sizes = []
            for path in (Path(work) / "rstimes").glob("*.pyi"):
                original = groups(wheel["declarations"](PACKAGE / path.name))
                shadow = groups(ast.parse(path.read_bytes()))
                for key, branches in shadow.items():
                    if len(branches) < 2:
                        continue
                    with self.subTest(module=path.stem, declaration=key):
                        sizes.append(len(branches))
                        self.assertEqual(len(branches), len(original[key]))
                        # AutoAPI uses the last declaration's body for the entire group.
                        body = ast.get_docstring(branches[-1])
                        if path.stem == "parser":
                            anchor = key[1].replace("_", "-")
                            for phrase in ("dtclass=None", "instance of that subclass",
                                           "datetime instance or None", "custom callable",
                                           f"{anchor}-dtclass-type", f"{anchor}-dtclass-callable"):
                                self.assertIn(phrase, body)
                        else:
                            self.assertEqual(body.count(".. rubric:: "), len(branches))
                            for source in original[key]:
                                extractor["for_website"](source, path.stem)
                                self.assertIn(ast.get_docstring(source), body)
            self.assertEqual((len(sizes), sum(sizes)), (12, 31))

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
        profiles = set(json.loads((DATA / "profiles.json").read_text())["profiles"])
        producers = profiles | {"inventory314", "inventory315"}
        self.assertEqual(len(producers), 12)
        projections = tool("ci_profile")["projections"]
        self.assertEqual(set(projections), producers - {"public-install"})
        self.assertEqual(projections["inventory314"], "314")
        self.assertEqual(projections["inventory315"], "315")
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

    def parser_events(self, name, mode):
        source = f"""from datetime import datetime
from rstimes import {name}

class Custom(datetime):
    pass

def discard(*args, **kwargs):
    return None

def fail(*args, **kwargs):
    raise RuntimeError("constructor failed")

class Broken(datetime):
    __new__ = staticmethod(fail)
"""
        arguments = {"type": ", dtclass=Custom", "callable": ", dtclass=discard",
                     "broken-type": ", dtclass=Broken", "broken-callback": ", dtclass=fail",
                     "plain": "", "base": ", dtclass=datetime",
                     "other": ", dtclass=lambda *args, **kwargs: datetime(2020, 1, 1)"}
        source += f'result = {name}("2020-01-01"{arguments[mode]})'
        observer = tool("observe_receivers")
        trace = observer["visible"](source, observer["Observer"](["rstimes." + name]), "parser", None)
        if mode.startswith("broken-"):
            self.assertEqual(trace["exception"], "RuntimeError")
            event, = trace["uses"]
            self.assertEqual((event["effect"], event["exception"]), ("raises", "RuntimeError"))
        else:
            self.assertIsNone(trace["exception"])
        return trace["uses"]

    def test_parser_raises(self):
        observer = tool("observe_receivers")
        receiver = tool("receiver_evidence")
        for name in ("parse", "parse_str"):
            path = "rstimes." + name
            with self.subTest(function=name):
                code = f'from rstimes import {name}\n{name}("2024-02-30", strict=True)'
                trace = observer["visible"](code, observer["Observer"]([path]), "case", "ParseError")
                self.assertEqual(trace["exception"], "ParseError")
                self.assertEqual(trace["uses"], [dict(entry=path, receiver="rstimes", effect="raises",
                                                     line=2, exception="ParseError", phase="visible")])
                case = "invalid-date"
                row = dict(path=path, examples=[case], rendered_example_links=[dict(id=case)])
                index = {case: dict(format="python", observations=trace["uses"])}
                self.assertEqual(receiver["add_reader_evidence"]([row], index), {"verified-reader-link": 1})
                self.assertEqual(row["reader_witnesses"], [case])

                original = RuntimeError("callback failed")

                def fail(*args, **kwargs):
                    raise original

                audit = observer["Observer"]([path])
                wrapped = audit.callable(getattr(rstimes, name), 3)
                with self.assertRaises(RuntimeError) as raised:
                    wrapped("2024-02-29", dtclass=fail)
                self.assertIs(raised.exception, original)
                event, = audit.observations()
                self.assertEqual((event["effect"], event["exception"]), ("raises", "RuntimeError"))

    def test_links(self):
        links = tool("deeplinks")
        target = json.loads((TOOLS.parent / "target.json").read_text())
        load_contract = tool("check_site")["load_deeplink_contract"]
        contract = load_contract(target)
        self.assertEqual(contract["version"], target["version"])
        with self.assertRaisesRegex(ValueError, "Missing deep link contract for 0.0.0"):
            load_contract({"version": "0.0.0"})
        rules = contract["links"]
        self.assertEqual(len({r["source"] for r in rules}), 54)
        self.assertEqual(len({r["target"] for r in rules}), 56)
        self.assertEqual(len(contract["page_only"]), 2)
        self.assertTrue(all(r["locations"] for r in rules))
        self.assertEqual(sum(len(r["locations"]) for r in rules), 174)
        documents, cases, targets = {}, {}, {}
        document = tool("check_site")["Document"]
        for rule in [*rules, *contract["page_only"]]:
            page, fragment = rule["target"].split("/rsTimes/")[1].split("#")
            documents.setdefault(page, document()).feed(f'<p id="{fragment}">example</p>')
            events = [dict(entry=p, receiver=r, effect="called", phase="visible") for p, r in rule["receivers"]]
            if "overload" in rule:
                events = self.parser_events(rule["locations"][0]["declaration"], rule["overload"])
            cases[fragment] = dict(example_link=page.split("/", 1)[1] + "#" + fragment, observations=events)
            for location in rule.get("locations", []):
                key = (location["file"], location["declaration"], location["overload"], location["slot"])
                self.assertNotIn(key, targets)
                targets[key] = rule

        def identity(root):
            payload = {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                       for p in root.rglob("*") if p.suffix in {".py", ".pyi", ".so", ".pyd"}}
            return dict(product_version=target["version"], wheel_sha256="fixture", payload=payload,
                        native={k: v for k, v in payload.items() if k.endswith((".so", ".pyd"))})

        baseline = links["scan"](PACKAGE, identity(PACKAGE))
        self.assertEqual(len(baseline["occurrences"]), 174)
        self.assertCountEqual(baseline["occurrences"], [row for rule in rules for row in rule["locations"]])
        for rule in [*rules, *contract["page_only"]]:
            self.assertTrue(rule["target"].startswith(f"https://aresjef.github.io/rsTimes/{target['version']}/"))
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for file in baseline["sources"]:
            path = root / file
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes((PACKAGE / file).read_bytes())
        by_file = defaultdict(list)
        for row in baseline["occurrences"]:
            key = (row["file"], row["declaration"], row["overload"], row["slot"])
            rule = targets[key]
            self.assertIn(row["url"], (rule["source"], rule["target"]))
            by_file[row["file"]].append((row, rule["target"]))
        for file, changes in by_file.items():
            path = root / file
            lines = path.read_text().splitlines(keepends=True)
            for row, url in reversed(changes):
                i, j = row["line"] - 1, row["column"] - 1
                lines[i] = lines[i][:j] + url + lines[i][j + len(row["url"]):]
            path.write_text("\n" + "".join(lines))  # Declaration identity survives line drift.

        def check():
            wheel = identity(root)
            manifest = links["scan"](root, wheel)
            links["validate"](manifest, wheel, contract, documents, cases)
            return manifest, wheel

        manifest, wheel = check()
        validate = links["validate"]
        page_only = contract["page_only"][0]["target"].split("#")[1]
        event = cases[page_only]["observations"][0]
        with patch.dict(event, receiver="wrong"), self.assertRaisesRegex(ValueError, "Wrong receiver for"):
            validate(manifest, wheel, contract, documents, cases)
        for rows in ([], manifest["occurrences"][1:]):
            with self.assertRaises(ValueError):
                validate(dict(manifest, occurrences=rows), wheel, contract, documents, cases)
        with self.assertRaises(ValueError):
            validate(manifest, dict(wheel, wheel_sha256="other"), contract, documents, cases)
        with self.assertRaises(ValueError):
            validate(dict(manifest, sources={}), wheel, contract, documents, cases)

        def swap(file, first, second):
            path = root / file
            original = path.read_text()
            lines = original.splitlines(keepends=True)
            a, b = first["line"] - 1, second["line"] - 1
            lines[a] = lines[a].replace(first["url"], second["url"])
            lines[b] = lines[b].replace(second["url"], first["url"])
            path.write_text("".join(lines))
            try:
                with self.assertRaisesRegex(ValueError, "Declaration mismatch"):
                    check()
            finally:
                path.write_text(original)

        rows = manifest["occurrences"]
        pair = [r for r in rows if r["file"] == "pldt.pyi" and r["declaration"] in
                {"_SeriesNamespace.fromisoformat", "_ExprNamespace.fromisoformat"}]
        swap("pldt.pyi", *pair)
        shared = next(r for r in rows if r["slot"] > 1)
        sibling = next(r for r in rows if r["file"] == shared["file"]
                       and r["declaration"] == shared["declaration"] and r["slot"] == 1)
        swap(shared["file"], sibling, shared)
        for name in ("parse_str", "parse"):
            pair = [r for r in rows if r["file"] == "parser.pyi" and r["declaration"] == name]
            swap("parser.pyi", *pair)
            for row in pair:
                case = cases[row["url"].split("#")[1]]
                for mode in ("plain", "type", "callable", "other", "base", "broken-type", "broken-callback"):
                    if mode == row["overload"]:
                        continue
                    with self.subTest(name=name, role=row["overload"], supplied=mode):
                        with patch.dict(case, observations=self.parser_events(name, mode)):
                            with self.assertRaisesRegex(ValueError, "Missing dtclass"):
                                validate(manifest, wheel, contract, documents, cases)
        page, fragment = rules[0]["target"].split("/rsTimes/")[1].split("#")
        with patch.dict(cases[fragment]["observations"][0], receiver="wrong"):
            with self.assertRaisesRegex(ValueError, "Wrong receiver"):
                validate(manifest, wheel, contract, documents, cases)
        documents[page].ids.append(fragment)
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            validate(manifest, wheel, contract, documents, cases)

    def test_expression(self):
        observer = tool("observe_receivers")
        entry = "polars.Expr.pldt.as_unit"
        validate = tool("receiver_evidence")["require_expression"]
        code = """import polars as pl
import rstimes.pldt
frame = pl.DataFrame({"date": pl.Series([1001], dtype=pl.Datetime("ns"))})
expr = pl.col("date").pldt.as_unit("us")
table = frame.select(expr)
assert table.to_series().to_physical().to_list() == [1]
"""
        def evidence(source, checks):
            trace = observer["visible"](source, observer["Observer"]([entry]), "test", None, checks)
            self.assertIsNone(trace["exception"])
            return trace["uses"]

        checks = "query = frame.lazy().select(expr)\nquery.collect_schema()\nquery.collect()"
        validate(entry, evidence(code, checks))
        other = 'other = pl.col("date").pldt.as_unit("ms")'
        lazy = checks.replace("select(expr)", "select(other)").replace(
            "query.collect()", "assert query.collect().to_series().to_physical().to_list() == [0]")
        generated = code.replace('expr = pl.col("date").pldt.as_unit("us")',
                                 'expr, other = (pl.col("date").pldt.as_unit(unit) for unit in ["us", "ms"])')
        for source, backend in [(code, ""), (code, checks.replace("query.collect_schema()", "")),
                                (code, checks.replace("query.collect()", "")),
                                (code.split("table =")[0], checks),
                                (code, checks.replace("frame.lazy().select(expr)", "table.lazy()")),
                                (code, "\n\n\n" + other + "\n" + lazy),
                                (generated, lazy), ("", code + checks)]:
            events = evidence(source, backend)
            with self.subTest(source=source, checks=backend), self.assertRaises(ValueError):
                validate(entry, events)

    def test_unlinked_examples(self):
        receiver = tool("receiver_evidence")
        coverage = tool("check_coverage")
        observer = tool("observe_receivers")
        entry = "polars.Expr.pldt.parse"
        main, other = "getting-started-polars-parse-null", "expr-parse-aware-text-utc"
        row = dict(path=entry, kind="method", examples=[main, other], rendered_example_links=[dict(id=main)])
        registry = receiver["registrations"]()
        source = """import polars as pl
import rstimes.pldt
frame = pl.DataFrame({"date": ["2020-01-01"]})
expr = pl.col("date").pldt.parse(unit="us")
frame.lazy().select(expr).collect()
"""
        checks = "frame.lazy().select(expr).collect_schema()\nframe.select(expr)"

        def trace(code, backend):
            result = observer["visible"](code, observer["Observer"]([entry]), "case", None, backend)
            self.assertIsNone(result["exception"])
            return dict(format="python", observations=result["uses"])

        index = {main: trace(source, checks)}
        for code, backend in [(source, ""), ("", source + checks)]:
            index[other] = trace(code, backend)
            with self.assertRaisesRegex(ValueError, other):
                receiver["add_reader_evidence"]([row], index)
            self.assertIn(other, coverage["expression_problems"](row, registry, index)[0])
        index[other] = trace(source, checks)
        self.assertEqual(receiver["add_reader_evidence"]([row], index), {"verified-reader-link": 1})
        self.assertEqual(coverage["expression_problems"](row, registry, index), [])

    def test_exception_and_recipe(self):
        receiver = tool("receiver_evidence")
        observer = tool("observe_receivers")
        entry = "polars.Expr.pldt.as_unit"
        code = 'import polars as pl\nimport rstimes.pldt\npl.col("date").pldt.as_unit("bad")'
        trace = observer["visible"](code, observer["Observer"]([entry]), "case", "ValueError")
        self.assertEqual(trace["exception"], "ValueError")
        receiver["require_expression"](entry, trace["uses"], "ValueError")
        with self.assertRaises(ValueError):
            receiver["require_expression"](entry, trace["uses"], "TypeError")
        entry = "polars.Expr.pldt.parse"
        source = """import polars as pl
import rstimes.pldt
frame = pl.DataFrame({"raw": ["2024-02-30"]})
expr = pl.col("raw").pldt.parse(unit="us", strict=True)
"""
        for action, stage in [("frame.select(expr)", "select-raises"),
                              ("frame.lazy().select(expr).collect()", "collect-raises")]:
            trace = observer["visible"](source + action, observer["Observer"]([entry]), "case", "ComputeError")
            self.assertEqual(trace["exception"], "ComputeError")
            self.assertIn(stage, {event["effect"] for event in trace["uses"]})
            receiver["require_expression"](entry, trace["uses"], "ComputeError")

        case = receiver["registrations"]()[receiver["RECIPE"]]
        groups = tool("fixtures")["groups"](DATA.parent, case["page"], tool("check_coverage")["CONTRACT"])
        bodies = next(group for _, group in groups if case["id"] in group)
        result = observer["contracts"](bodies, observer["Observer"](case["covers"]), case["page"])
        self.assertEqual(result[case["id"]]["failures"], 0)
        recipe = result[case["id"]]["uses"]
        receiver["check_recipe"](recipe)
        with self.assertRaises(ValueError):
            receiver["check_recipe"](recipe + [dict(entry="polars.Expr.pldt.parse", effect="select")])


if __name__ == "__main__":
    unittest.main()
