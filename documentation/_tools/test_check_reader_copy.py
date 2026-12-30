"""Regression tests for signatures and overload descriptions in rendered HTML."""

import ast
from pathlib import Path
import runpy
import unittest

from bs4 import BeautifulSoup


CHECKER = runpy.run_path(str(Path(__file__).with_name("check_reader_copy.py")))


def problems(html):
    page = BeautifulSoup(html, "html.parser")
    return list(CHECKER["signature_problems"](page.select("dt.sig")))


class ReaderCopyTest(unittest.TestCase):
    def test_numeric_type_guide(self):
        definitions = runpy.run_path(str(Path(__file__).with_name("public_types.py")))["NUMBER_TYPES"]
        for name in ("_BinaryNumber", "_FixedAmount"):
            with self.subTest(name=name):
                text = definitions[name]
                self.assertIn("standalone extended-precision floats are excluded", text)
                self.assertNotRegex(text, CHECKER["PRIVATE_TYPE"])
                self.assertNotRegex(text, CHECKER["NUMPY_SCALAR"])

    def test_positional_separator_requires_a_visible_operand(self):
        for signature in ("is_long_year(/)", "frommicroseconds(/, us: datetime.tzinfo | str | None, tz=None)",
                          'f<span class="sig-param">/</span>'):
            with self.subTest(signature=signature):
                self.assertEqual(problems(f'<dt class="sig" id="f">{signature}</dt>'),
                                 [("f", "Leading positional-only separator")])
        self.assertEqual(problems('<dt class="sig">__add__(o: DateResult, /)</dt>'), [])

    def test_rendered_parameters_match_declarations_even_without_a_slash(self):
        tree = ast.parse("""class Pydt:
            @classmethod
            def frommicroseconds(cls, /, us: SupportsIndex, tz: datetime.tzinfo | str | None = None): ...
        """)
        expected = CHECKER["pydt_parameters"](tree)
        valid = ["us: SupportsIndex", "tz: datetime.tzinfo | str | None = None"]
        for params in (valid, valid[::-1], ["us", valid[1]], ["us: datetime.tzinfo | str | None", "tz=None"],
                       [valid[0], "tz: datetime.tzinfo | str | None"]):
            with self.subTest(params=params):
                fields = ", ".join(f'<em class="sig-param">{param}</em>' for param in params)
                html = f'<dt class="sig" id="rstimes.pydt.Pydt.frommicroseconds">frommicroseconds({fields})</dt>'
                tags = BeautifulSoup(html, "html.parser").select("dt.sig")
                errors = list(CHECKER["signature_problems"](tags, expected))
                self.assertEqual(len(errors), 0 if params == valid else 1, errors)

    def test_missing_move_in_rendered_html(self):
        gate = CHECKER["REGIONAL"]

        method = "to_monday"
        reason = "A date outside the supported range of a named time zone fails during select or collect."
        page = "api/polars-expressions.html"
        html = f"""<main><dl><dt id="polars.Expr.pldt.{method}"></dt><dd>
        <dl class="field-list"><dt>Raises</dt><dd><p><strong>polars.exceptions.ComputeError</strong> – {reason}</p>
        </dd></dl></dd></dl></main>"""
        for markup, valid in [(html, True), (html.replace(reason, ""), False)]:
            rows = gate["check_api_page"](BeautifulSoup(markup, "html.parser").main, page)
            row, = [item for item in rows if item["entry"].endswith("." + method)]
            self.assertEqual(not row["problems"], valid)

    def test_recursive_type_guide(self):
        html = """<main><dt class="sig">f(x: <a href="#type-date">Date</a>)</dt>
        <section id="signature-type-guide"><dl><dt id="type-date">Date</dt>
        <dd>str | <a href="#type-number">Number</a></dd>
        <dt id="type-number">Number</dt><dd>int | float</dd></dl></section></main>"""
        for value, problem in [("int | float", None), ("_UnknownAlias", "Private type"),
                               ("numpy.float16 | numpy.float32 | numpy.float64", "Internal NumPy scalar"),
                               ("np.<span>float32</span>", "Internal NumPy scalar")]:
            with self.subTest(value=value):
                main = BeautifulSoup(html.replace("int | float", value), "html.parser").main
                errors = [reason for _, reason in CHECKER["type_problems"](main)]
                if problem:
                    self.assertEqual(len(errors), 1)
                    self.assertIn(problem, errors[0])
                else:
                    self.assertEqual(errors, [])

    def test_nested_datetime_across_tags(self):
        for name in ("datetime", "timedelta", "date", "time", "tzinfo"):
            with self.subTest(name=name):
                html = f'<dl><dt class="sig" id="dst">datetime.datetime.<span>{name}</span></dt></dl>'
                self.assertEqual(problems(html), [("dst", "Nested datetime class in signature")])

    def test_tail_only_description(self):
        html = """<dl><dt class="sig" id="rstimes.pydt.Pydt.__sub__">date → timedelta</dt>
            <dt class="sig">timedelta → Self</dt><dd>
            <p class="rubric">timedelta → Self</p>
            <dl class="field-list"><dt>Returns</dt><dd>Self</dd></dl></dd></dl>"""
        self.assertEqual(problems(html), [("rstimes.pydt.Pydt.__sub__",
                                           "Expected one operand and result description per overload")])

    def test_operator_needs_returns_in_each_field_list(self):
        html = """<dl><dt class="sig" id="rstimes.pydt.Pydt.__sub__">date → timedelta</dt>
            <dt class="sig">timedelta → Self</dt><dd>
            <p class="rubric">date → timedelta</p>
            <dl class="field-list"><dt>Parameters</dt><dd>date</dd>
            <dt>Returns</dt><dd>timedelta</dd></dl>
            <p class="rubric">timedelta → Self</p>
            <dl class="field-list"><dt>Parameters</dt><dd>timedelta</dd>
            <dt>Returns</dt><dd>Self</dd><dt>Return type</dt><dd>Self</dd></dl></dd></dl>"""
        self.assertEqual(problems(html), [])
        missing = html.replace("<dt>Returns</dt><dd>Self</dd>", "")
        self.assertEqual(problems(missing), [("rstimes.pydt.Pydt.__sub__",
                                              "Expected one operand and result description per overload")])

    def test_missing_parser_result_branch(self):
        branches = (
            "<li><p><code>datetime.datetime</code> – With dtclass=None or omitted, "
            "return a standard-library datetime.</p></li>",
            "<li><p><code>datetime subclass</code> – With a <a>datetime subclass</a>, "
            "return an instance of that subclass.</p></li>",
            "<li><p><code>datetime instance</code> or <code>None</code> – "
            "With a <a>custom callable</a>, return its result.</p></li>",
        )
        returns = ('<dt>Returns<span class="colon">:</span></dt>'
                   '<dd><p><ul class="simple">' + "".join(branches) + '</ul></p></dd>')
        for entry in ("rstimes.parser.parse", "rstimes.parser.parse_str"):
            html = f"""<dl><dt class="sig" id="{entry}">dtclass=None</dt>
                <dt class="sig">dtclass=type</dt><dt class="sig">dtclass=callable</dt>
                <dd><dl class="field-list simple">
                <dt>Parameters<span class="colon">:</span></dt>
                <dd><ul><li><strong>dtclass</strong> (datetime subclass, callable or None)</li></ul></dd>
                {returns}
                <dt>Raises<span class="colon">:</span></dt>
                <dd><ul><li><strong>TypeError</strong> – A custom callable returned neither a datetime instance nor None.</li></ul></dd>
                </dl><p class="rubric">Notes</p><p>Boolean options accept bool.</p></dd></dl>"""
            with self.subTest(entry=entry, complete=True):
                self.assertEqual(problems(html), [])
            for missing in (*branches, returns):
                with self.subTest(entry=entry, missing=missing):
                    self.assertEqual(problems(html.replace(missing, "")),
                                     [(entry, "Missing dtclass result branch")])


if __name__ == "__main__":
    unittest.main()
