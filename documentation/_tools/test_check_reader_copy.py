"""Regression tests for signatures and overload descriptions in rendered HTML."""

from pathlib import Path
import runpy
import unittest

from bs4 import BeautifulSoup


CHECKER = runpy.run_path(str(Path(__file__).with_name("check_reader_copy.py")))


def problems(html):
    page = BeautifulSoup(html, "html.parser")
    return list(CHECKER["signature_problems"](page.select("dt.sig")))


class ReaderCopyTest(unittest.TestCase):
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

    def test_missing_parser_result_branch(self):
        branches = ("dtclass=None returns datetime", "return an instance of that subclass",
                    "a custom callable returns datetime or None")
        for entry in ("rstimes.parser.parse", "rstimes.parser.parse_str"):
            signatures = f"""<dt class="sig" id="{entry}">dtclass=None</dt>
                <dt class="sig">dtclass=type</dt><dt class="sig">dtclass=callable</dt>"""
            for missing in branches:
                with self.subTest(entry=entry, missing=missing):
                    body = " ".join(branch for branch in branches if branch != missing)
                    html = f"<dl>{signatures}<dd>{body}</dd></dl>"
                    self.assertEqual(problems(html), [(entry, "Missing dtclass result branch")])


if __name__ == "__main__":
    unittest.main()
