"""Installed-wheel regression tests for the Pages evidence producers."""
import argparse
import ast
from collections import defaultdict
import hashlib
from io import StringIO
import json
from pathlib import Path
import runpy
import shutil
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


def test_rendered_pydt_signatures(tmp_path):
    """Exercise the combined wheel and Sphinx environments in the integration suite."""
    from bs4 import BeautifulSoup

    docs = tmp_path / "documentation"
    shutil.copytree(TOOLS.parent, docs, ignore=shutil.ignore_patterns("_stubs", "_migration"))
    shutil.copyfile(TOOLS.parents[1] / "requirements-docs.txt", tmp_path / "requirements-docs.txt")
    python = [sys.executable, "-I", "-B"]
    subprocess.run([*python, TOOLS / "extract_stubs.py", "--output", docs / "_stubs"], check=True)
    html = tmp_path / "html"
    subprocess.run([*python, "-m", "sphinx", "-E", "-a", "-W", "-d", tmp_path / "doctrees",
                    "-b", "html", docs, html], check=True)
    page = html / "api/reference/rstimes/pydt/index.html"
    signatures = BeautifulSoup(page.read_bytes(), "html.parser").select("dt.sig")
    source = tool("_wheel_ast")["declarations"](PACKAGE / "pydt.pyi")
    tool("public_types")["present"](source)
    checker = tool("check_reader_copy")
    expected = checker["pydt_parameters"](source)
    assert len(signatures) == 120
    assert not list(checker["signature_problems"](signatures, expected))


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

    def test_extracted_positional_receivers(self):
        with TemporaryDirectory() as work, patch.object(sys, "argv", ["extract_stubs.py", "--output", work]):
            tool("extract_stubs")
            root = Path(work) / "rstimes"
            pydt = ast.parse((root / "pydt.pyi").read_bytes())
            delta = ast.parse((root / "delta.pyi").read_bytes())
            parser = ast.parse((root / "parser.pyi").read_bytes())

        methods = {node.name: node.args for node in ast.walk(pydt) if isinstance(node, ast.FunctionDef)}
        for method, receiver in (("is_long_year", "self"), ("frommicroseconds", "cls")):
            self.assertFalse(methods[method].posonlyargs)
            self.assertEqual(methods[method].args[0].arg, receiver)
        additions = [node.args for node in ast.walk(delta) if isinstance(node, ast.FunctionDef)
                     and node.name == "__add__"]
        self.assertTrue(additions)
        for args in additions:
            self.assertEqual([arg.arg for arg in args.posonlyargs], ["self", "o"])
        short = [node.name for node in parser.body if isinstance(node, ast.FunctionDef)
                 and len(node.args.posonlyargs) == 9 and not node.args.args
                 and node.args.posonlyargs[-1].arg == "dtclass"]
        self.assertCountEqual(short, ["parse", "parse_str"])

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
            self.assertEqual((len(sizes), sum(sizes)), (12, 33))

    def test_parser_overload_guards(self):
        with TemporaryDirectory() as work, patch.object(sys, "argv", ["extract_stubs.py", "--output", work]):
            extractor = tool("extract_stubs")
        tree = ast.parse((PACKAGE / "parser.pyi").read_bytes())
        for name in ("parse_str", "parse"):
            group = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == name]
            for node in group:
                extractor["for_website"](node, "parser")
            extractor["parser_description"](group)
            for node in group:
                if node.args.posonlyargs:
                    node.args.posonlyargs.pop(0)
                    with self.assertRaisesRegex(ValueError, "Boolean options"):
                        extractor["for_website"](node, "parser")
                    continue
                doc = node.body[0].value
                for original, replacement in [("Boolean options accept", "Boolean options accept only"),
                                              ("dtclass : ", "other : "), ("\nParseError\n", "\nOtherError\n")]:
                    with self.subTest(name=name, branch=node.lineno, original=original):
                        changed = doc.value.replace(original, replacement)
                        self.assertNotEqual(changed, doc.value)
                        with patch.object(doc, "value", changed), self.assertRaises(ValueError):
                            extractor["parser_description"](group)
        epoch, = [node for node in tree.body if getattr(node, "name", "") == "parse_to_epoch"]
        epoch.body[0].value.value = ast.get_docstring(epoch).replace("Boolean options accept", "Options accept")
        with self.assertRaisesRegex(ValueError, "Boolean options"):
            extractor["for_website"](epoch, "parser")

    def test_declarations(self):
        read = tool("_wheel_ast")["declarations"]
        aliases = tool("public_types")["declarations"]
        for module, owner, count in [("pydt", "Pydt", 2), ("pddt", "Pddt", 28)]:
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
                self.assertEqual(ast.unparse(cls.bases[0]), "datetime.datetime")
                methods = set("""
                    day_of_month day_of_quarter days_bf_month days_bf_quarter days_bf_year
                    days_in_quarter days_in_year is_day is_long_year is_month is_quarter
                    is_weekday is_year isoweek isoyear leap_bt_year millisecond month_name
                    quarter weekday_name
                """.split())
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
            self.assertTrue(any(s["module"] == "delta" and s["owner"] == "module"
                                and s["title"] == "Examples" and s["line"] > 0 for s in extractor["sections"]))
            unknown = ast.parse('"""Unknown\n-------\n>>> 1"""')
            with self.assertRaises(ValueError):
                extractor["for_website"](unknown, "unknown")

    def test_stub_audit_export(self):
        expected = dict(strict_standalone_examples=True, examples=3, missing=[],
                        example_failures=0, failed_example_blocks=0, native_sha256="digest")
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / "public-docs-audit.json"
            destination = Path(tmp) / "stub-audit.json"
            source.write_text(json.dumps(dict(expected, native="/host/rstimes/native.so",
                                              package="/host/rstimes")))
            tool("ci_profile")["export_stub_audit"](source, destination)
            self.assertEqual(json.loads(destination.read_text()), expected)

    def test_stub_audit_validation(self):
        validate = tool("assemble_evidence")["validate_stub_audit"]
        parser = argparse.ArgumentParser()
        audit = dict(examples=3, missing=[], example_failures=0, failed_example_blocks=0)
        strict = dict(audit, strict_standalone_examples=True)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "stub-audit.json"
            for blocks in (0, []):
                with self.subTest(failed_example_blocks=blocks):
                    path.write_text(json.dumps(dict(strict, failed_example_blocks=blocks)))
                    validate(parser, path)
            for invalid, message in (
                (audit, "strict standalone mode"),
                (dict(strict, strict_standalone_examples=False), "strict standalone mode"),
                (dict(strict, strict_standalone_examples=1), "strict standalone mode"),
                (dict(strict, failed_example_blocks=1), "example blocks failed"),
                (dict(strict, failed_example_blocks=["case"]), "example blocks failed"),
            ):
                with self.subTest(invalid=invalid), patch("sys.stderr", new_callable=StringIO) as errors:
                    path.write_text(json.dumps(invalid))
                    with self.assertRaises(SystemExit) as error:
                        validate(parser, path)
                    self.assertEqual(error.exception.code, 2)
                    self.assertIn(message, errors.getvalue())

    def test_numeric_type_guide(self):
        definitions = tool("public_types")["NUMBER_TYPES"]
        checker = tool("check_reader_copy")
        for name in ("_BinaryNumber", "_FixedAmount"):
            with self.subTest(name=name):
                text = definitions[name]
                self.assertIn("standalone extended-precision floats are excluded", text)
                self.assertNotRegex(text, checker["PRIVATE_TYPE"])
                self.assertNotRegex(text, checker["NUMPY_SCALAR"])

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

    def test_native_operator_dispatch(self):
        import pandas as pd
        from rstimes import Delta, Pydt

        start = Pydt(2024, 1, 2)
        paths = ["rstimes.Pydt.__sub__", "rstimes.Pydt.__add__", "rstimes.Delta.__radd__"]
        observer = tool("observe_receivers")["Observer"]
        for kind, other, expected, winner in [
            ("Sub", pd.Timestamp("2024-01-01"), pd.Timedelta(days=1), paths[0]),
            ("Add", Delta(days=1), Pydt(2024, 1, 3), paths[2]),
        ]:
            with self.subTest(kind=kind):
                audit = observer(paths)
                self.assertEqual(audit.binary(start, other, kind, 1), expected)
                winners = [e["entry"] for e in audit.observations() if e["effect"] == "operator"]
                self.assertEqual(winners, [winner])

        class Reflected(Pydt):
            def __rsub__(self, other):
                return "reflected"

        audit = observer(paths + ["rstimes.Pydt.__rsub__"])
        self.assertEqual(audit.binary(start, Reflected(2024, 1, 1), "Sub", 1), "reflected")
        with self.assertRaises(TypeError):
            audit.binary(start, object(), "Add", 2)
        self.assertFalse(any(e["effect"] == "operator" and e["line"] == 2 for e in audit.observations()))

    def test_operator_timezone_callbacks_run_once(self):
        from datetime import datetime, timedelta, timezone, tzinfo
        import traceback
        from rstimes import Delta, Pydt

        observer = tool("observe_receivers")["Observer"]
        forward = "rstimes.Pydt.__sub__"
        paths = [forward, "rstimes.Pydt.__add__", "rstimes.Delta.__radd__"]

        def run(right, failure, audit):
            calls = []
            error = failure() if failure else None

            class Local(tzinfo):
                def utcoffset(self, when):
                    calls.append(when.year)
                    if error and (failure is RuntimeError or len(calls) == 1):
                        raise error
                    return timedelta(0)

                def dst(self, when):
                    return timedelta(0)

            left = Pydt(2024, 1, 2, tzinfo=Local())
            calls.clear()
            try:
                if isinstance(right, Delta):
                    result = left + right if audit is None else audit.binary(left, right, "Add", 1)
                    return result.day, calls
                result = left - right if audit is None else audit.binary(left, right, "Sub", 1)
            except (ValueError, RuntimeError) as caught:
                self.assertIs(caught, error)
                frames = [frame.name for frame in traceback.extract_tb(caught.__traceback__)]
                self.assertNotIn("probe_native", frames)
                self.assertEqual(frames.count("utcoffset"), 1)
                return type(caught), calls
            return result.days, calls

        for cls in (Pydt, datetime):
            right = cls(2024, 1, 1, tzinfo=timezone.utc)
            for failure in (None, ValueError, RuntimeError):
                with self.subTest(cls=cls, failure=failure):
                    audit = observer(paths)
                    expected = run(right, failure, None)
                    self.assertEqual(expected, (failure or 1, [2024]))
                    self.assertEqual(run(right, failure, audit), expected)
                    self.assertEqual([e["entry"] for e in audit.observations()
                                      if e["effect"] == "operator"], [forward])

        shift = Delta(days=1)
        audit = observer(paths)
        self.assertEqual(run(shift, None, audit), run(shift, None, None))
        self.assertEqual([e["entry"] for e in audit.observations()
                          if e["effect"] == "operator"], ["rstimes.Delta.__radd__"])

        audit = observer(paths)
        with self.assertRaises(TypeError):
            audit.binary(Pydt(2024, 1, 2), datetime(2024, 1, 1, tzinfo=timezone.utc), "Sub", 1)
        self.assertEqual([e["entry"] for e in audit.observations() if e["effect"] == "operator"], [forward])

    def test_relative_calendar_operator_ownership(self):
        import operator
        from dateutil.relativedelta import relativedelta
        from rstimes import Delta, Pydt

        observer = tool("observe_receivers")["Observer"]
        inventory = [row["path"] for row in json.loads((DATA / "public-api.json").read_text())["entries"]]
        start = Pydt(2024, 1, 31)
        month = relativedelta(months=1)
        day = Delta(days=1)
        for left, kind, right, expected in [
            (start, "Add", month, ["rstimes.Pydt.__add__"]),
            (start, "Sub", month, ["rstimes.Pydt.__sub__"]),
            (month, "Add", start, []),
            (month, "Sub", start, []),
            (day, "Add", month, ["rstimes.Delta.__add__"]),
            (day, "Sub", month, ["rstimes.Delta.__sub__"]),
            (month, "Add", day, ["rstimes.Delta.__radd__"]),
            (month, "Sub", day, ["rstimes.Delta.__rsub__"]),
        ]:
            with self.subTest(left=type(left), kind=kind, right=type(right)):
                audit = observer(inventory)
                execute = operator.add if kind == "Add" else operator.sub
                if left is month and right is start and kind == "Sub":
                    with self.assertRaises(TypeError):
                        execute(left, right)
                    with self.assertRaises(TypeError):
                        audit.binary(left, right, kind, 1)
                else:
                    direct = execute(left, right)
                    actual = audit.binary(left, right, kind, 1)
                    self.assertIs(type(actual), type(direct))
                    self.assertEqual(actual, direct)
                self.assertEqual([e["entry"] for e in audit.observations()
                                  if e["effect"] == "operator"], expected)

    def test_variadic_operator_operands(self):
        from datetime import timedelta
        from rstimes import Pydt

        observer = tool("observe_receivers")["Observer"]
        forward, reverse = "rstimes.Pydt.__sub__", "rstimes.Pydt.__rsub__"
        left = Pydt(2024, 1, 1)
        calls = []

        def respond(receiver, other):
            calls.append((receiver, other))
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        def bound(self, *args):
            return respond(self, *args)

        def with_option(self, *args, flag=True):
            return respond(self, *args)

        def variadic(*args, flag=True, **kwargs):
            return respond(*args)

        for method in (bound, with_option, variadic):
            class Reflected(Pydt):
                __rsub__ = method

            right = Reflected(2024, 1, 2)
            for outcome in (42, NotImplemented, ValueError()):
                with self.subTest(method=method.__name__, outcome=outcome):
                    calls.clear()
                    audit = observer([forward, reverse])
                    if isinstance(outcome, Exception):
                        with self.assertRaises(ValueError) as raised:
                            audit.binary(left, right, "Sub", 1)
                        self.assertIs(raised.exception, outcome)
                    else:
                        result = audit.binary(left, right, "Sub", 1)
                        self.assertEqual(result, timedelta(days=-1) if outcome is NotImplemented else 42)
                    self.assertEqual(calls, [(right, left)])
                    winner = forward if outcome is NotImplemented else reverse
                    self.assertEqual([e["entry"] for e in audit.observations()
                                      if e["effect"] == "operator"], [winner])

    def test_decorated_reflected_operator(self):
        from datetime import timedelta
        from functools import wraps
        from rstimes import Pydt

        observer = tool("observe_receivers")["Observer"]
        forward, reverse = "rstimes.Pydt.__sub__", "rstimes.Pydt.__rsub__"
        calls = []

        def traced(fn):
            @wraps(fn)
            def wrapper(*args, **kwargs):
                calls.append(args[0])
                return fn(*args, **kwargs)
            return wrapper

        class Reflected(Pydt):
            @traced
            def __rsub__(self, other):
                if isinstance(outcome, Exception):
                    raise outcome
                return outcome

        left, right = Pydt(2024, 1, 1), Reflected(2024, 1, 2)
        for outcome, winner in [(42, reverse), (NotImplemented, forward), (ValueError(), reverse)]:
            with self.subTest(outcome=outcome):
                calls.clear()
                audit = observer([forward, reverse])
                if isinstance(outcome, Exception):
                    with self.assertRaises(ValueError) as raised:
                        audit.binary(left, right, "Sub", 1)
                    self.assertIs(raised.exception, outcome)
                else:
                    result = audit.binary(left, right, "Sub", 1)
                    self.assertEqual(result, timedelta(days=-1) if outcome is NotImplemented else 42)
                self.assertEqual(calls, [right])
                self.assertEqual([e["entry"] for e in audit.observations()
                                  if e["effect"] == "operator"], [winner])

        class Opaque(Pydt):
            __rsub__ = staticmethod(lambda other: 17)

        audit = observer([forward, reverse])
        self.assertEqual(audit.binary(left, Opaque(2024, 1, 2), "Sub", 1), 17)
        self.assertFalse(any(e["effect"] == "operator" and e["entry"] == forward
                             for e in audit.observations()))

    def test_native_operator_foreign_operands(self):
        from datetime import timedelta
        import operator
        import numpy as np
        import pandas as pd
        from rstimes import Delta, Pydt

        class Right:
            __radd__ = staticmethod(lambda other: 42)

            @staticmethod
            def __rsub__(other):
                raise ValueError("reflected failure")

        class CustomDelta(Delta):
            __radd__ = staticmethod(lambda other: 42)

        class CustomDuration(timedelta):
            __add__ = staticmethod(lambda other: 42)

        day = Pydt(2024, 1, 2)
        change = Delta(days=1)
        duration = pd.Timedelta(days=1)
        dates = np.array([np.datetime64("2024-01-01", "D")])
        inventory = [row["path"] for row in json.loads((DATA / "public-api.json").read_text())["entries"]]
        observer = tool("observe_receivers")["Observer"]
        for left, kind, right, expected in [
            (day, "Add", pd.offsets.MonthEnd(), []),
            (day, "Sub", pd.DateOffset(days=1), []),
            (day, "Add", pd.NaT, []),
            (day, "Add", dates, []),
            (change, "Add", dates, []),
            (day, "Add", Right(), []),
            (day, "Sub", Right(), []),
            (day, "Add", CustomDelta(), []),
            (duration, "Add", change, ["rstimes.Delta.__radd__"]),
            (duration, "Sub", change, ["rstimes.Delta.__rsub__"]),
            (duration, "Add", day, []),
            (CustomDuration(days=1), "Add", change, []),
            (day, "Sub", pd.NaT, ["rstimes.Pydt.__sub__"]),
            (change, "Sub", pd.NaT, ["rstimes.Delta.__sub__"]),
        ]:
            with self.subTest(left=type(left), kind=kind, right=type(right)):
                audit = observer(inventory)
                execute = operator.add if kind == "Add" else operator.sub
                try:
                    direct = execute(left, right)
                except (TypeError, ValueError) as error:
                    with self.assertRaises(type(error)):
                        audit.binary(left, right, kind, 1)
                else:
                    result = audit.binary(left, right, kind, 1)
                    self.assertIs(type(result), type(direct))
                    if direct is pd.NaT:
                        self.assertIs(result, direct)
                    else:
                        self.assertEqual(result, direct)
                self.assertEqual([e["entry"] for e in audit.observations()
                                  if e["effect"] == "operator"], expected)

    def test_delta_has_no_scaling_slots(self):
        import numpy as np
        from rstimes import Delta

        observer = tool("observe_receivers")
        change = Delta(days=1)
        for kind in ("Mul", "TrueDiv", "FloorDiv"):
            name, execute = observer["OPERATORS"][kind]
            paths = ["rstimes.Delta." + name, "rstimes.Delta.__r" + name[2:]]
            for operand in (2, True, 1.5, np.array([2]), object()):
                for left, right in ((change, operand), (operand, change)):
                    with self.subTest(kind=kind, left=type(left), right=type(right)):
                        audit = observer["Observer"](paths)
                        with self.assertRaises(TypeError):
                            execute(left, right)
                        with self.assertRaises(TypeError):
                            audit.binary(left, right, kind, 1)
                        self.assertFalse(any(e["effect"] == "operator" for e in audit.observations()))

    def test_true_division_in_visible_code(self):
        observer = tool("observe_receivers")
        for expression, method in [("dates / 2", "__truediv__"), ("2 / dates", "__rtruediv__")]:
            with self.subTest(expression=expression):
                path = "rstimes.Pldt." + method
                source = "from rstimes import Pldt\ndates = Pldt([1], unit='us')\n" + expression
                trace = observer["visible"](source, observer["Observer"]([path]), "division", "TypeError")
                self.assertEqual(trace["exception"], "TypeError")
                self.assertEqual([e["entry"] for e in trace["uses"] if e["effect"] == "operator"], [path])

    def test_numpy_delta_operator_results(self):
        from datetime import date, datetime

        import numpy as np
        from rstimes import Delta

        day = np.datetime64("2024-01-01", "D")
        shift = Delta(days=1)
        observer = tool("observe_receivers")["Observer"]
        paths = ["rstimes.Delta.__radd__", "rstimes.Delta.__add__", "rstimes.Delta.__rsub__"]
        for left, right, kind, expected, winner in [
            (day, shift, "Add", date(2024, 1, 2), paths[0]),
            (shift, day, "Add", datetime(2024, 1, 2), paths[1]),
            (np.datetime64(0, "D"), shift, "Sub", date(1969, 12, 31), paths[2]),
        ]:
            with self.subTest(winner=winner):
                audit = observer(paths)
                result = audit.binary(left, right, kind, 1)
                self.assertIs(type(result), type(expected))
                self.assertEqual(result, expected)
                self.assertEqual([event["entry"] for event in audit.observations()
                                  if event["effect"] == "operator"], [winner])

    def test_operator_probe_preserves_dispatch(self):
        import numpy as np
        import pandas as pd
        from rstimes import Delta, Pydt

        observer = tool("observe_receivers")["Observer"]
        start = Pydt(2024, 1, 1)
        stamp = pd.Timestamp("2024-01-02")
        audit = observer(["rstimes.Pydt.__rsub__"])
        result = audit.binary(stamp, start, "Sub", 1)
        self.assertIs(type(result), pd.Timedelta)
        self.assertEqual(result, stamp - start)
        self.assertFalse(any(event["effect"] == "operator" for event in audit.observations()))

        path = "rstimes.Delta.__add__"
        audit = observer([path])
        with self.assertRaises(ValueError):
            audit.binary(Delta(), np.datetime64("NaT", "D"), "Add", 1)
        self.assertEqual([event["entry"] for event in audit.observations()
                          if event["effect"] == "operator"], [path])

        calls = []
        original = OverflowError()

        class Reflected(Pydt):
            def __rsub__(self, other):
                calls.append(other)
                raise original

        audit = observer(["rstimes.Pydt.__sub__", "rstimes.Pydt.__rsub__"])
        with self.assertRaises(OverflowError) as raised:
            audit.binary(start, Reflected(2024, 1, 2), "Sub", 1)
        self.assertIs(raised.exception, original)
        self.assertEqual(calls, [start])
        self.assertEqual([event["entry"] for event in audit.observations()
                          if event["effect"] == "operator"], ["rstimes.Pydt.__rsub__"])

    def test_link_slots_distinguish_two_urls_in_one_declaration(self):
        links = tool("deeplinks")
        with TemporaryDirectory() as directory:
            root = Path(directory)
            file = root / "example.pyi"
            base = "https://aresjef.github.io/rsTimes/2.0.0/example.html#"
            file.write_text(f'def example():\n    """{base}one\n    {base}two"""\n')
            identity = dict(product_version="2.0.0", wheel_sha256="fixture", native={},
                            payload={file.name: hashlib.sha256(file.read_bytes()).hexdigest()})
            manifest = links["scan"](root, identity)
            first, second = manifest["occurrences"]
            self.assertEqual((first["slot"], second["slot"]), (1, 2))
            rules = [dict(target=row["url"], locations=[row], receivers=[["example", "module"]])
                     for row in (first, second)]
            contract = dict(links=rules, baseline_occurrences=2)
            page = tool("check_site")["Document"]()
            page.feed('<p id="one"></p><p id="two"></p>')
            documents = {"2.0.0/example.html": page}
            cases = {key: dict(example_link="example.html#" + key, observations=[
                dict(entry="example", receiver="module", phase="visible", effect="called")
            ]) for key in ("one", "two")}
            links["validate"](manifest, identity, contract, documents, cases)
            swapped = [dict(first, url=second["url"]), dict(second, url=first["url"])]
            with self.assertRaisesRegex(ValueError, "Declaration mismatch"):
                links["validate"](dict(manifest, occurrences=swapped), identity, contract, documents, cases)

    def test_links(self):
        links = tool("deeplinks")
        target = json.loads((TOOLS.parent / "target.json").read_text())
        load_contract = tool("check_site")["load_deeplink_contract"]
        contract = load_contract(target)
        self.assertEqual(contract["version"], target["version"])
        with self.assertRaisesRegex(ValueError, "Missing deep link contract for 0.0.0"):
            load_contract({"version": "0.0.0"})
        rules = contract["links"]
        self.assertEqual(len({r["source"] for r in rules}), 56)
        self.assertEqual(len({r["target"] for r in rules}), 56)
        self.assertEqual(len(contract["page_only"]), 2)
        self.assertTrue(all(r["locations"] for r in rules))
        self.assertEqual(sum(len(r["locations"]) for r in rules), 109)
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
        self.assertEqual(len(baseline["occurrences"]), 109)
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

        planning = source.replace('["2024-02-30"]', '[True]') + "frame.lazy().select(expr).collect_schema()"
        trace = observer["visible"](planning, observer["Observer"]([entry]), "case", "ComputeError")
        self.assertEqual(trace["exception"], "ComputeError")
        self.assertIn("collect_schema-raises", {event["effect"] for event in trace["uses"]})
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
