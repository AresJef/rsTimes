"""Check reader-visible API copy after Sphinx has rendered it."""

import argparse
import ast
import copy
import json
from pathlib import Path
import re
import runpy

from bs4 import BeautifulSoup


REGIONAL = runpy.run_path(str(Path(__file__).with_name("check_regional_raises.py")))
PRIVATE_TYPE = re.compile(r"\b_[a-zA-Z]\w*\b")
NUMPY_SCALAR = re.compile(r"\b(?:numpy|np)\s*\.\s*float(?:16|32|64)\b")
KNOWN_BAD_COPY = re.compile(
    r"\b(?:curr|prev)\s+calendar\b|\bA Int64\b|\botherwise0\b|\bcore17\b|\bversion[12]\b",
    re.IGNORECASE,
)
MODULE_OPENING = re.compile(
    r"^(?:type hints for|type information for|public type information for|public home of)\b",
    re.IGNORECASE,
)
BACKTICKS = chr(96) * 2
CHOICES = {
    "to_first_of": {"unit": "Y Q M W"},
    "to_last_of": {"unit": "Y Q M W"},
    "to_start_of": {"unit": "Y Q M W D h m s ms us"},
    "to_end_of": {"unit": "Y Q M W D h m s ms us"},
    "is_first_of": {"unit": "Y Q M W"},
    "is_last_of": {"unit": "Y Q M W"},
    "is_start_of": {"unit": "Y Q M W D h m s ms us"},
    "is_end_of": {"unit": "Y Q M W D h m s ms us"},
    "round": {"freq": "D h m min s ms us ns"},
    "ceil": {"freq": "D h m min s ms us ns"},
    "floor": {"freq": "D h m min s ms us ns"},
    "diff": {"unit": "Y Q M W D h m min s ms us", "inclusive": "one both neither"},
}
READER_GUIDES = json.loads((Path(__file__).resolve().parents[1] / "_data/reader_guides.json").read_text())
TIMEDF_FIELDS = {
    "tm_year", "tm_mon", "tm_mday", "tm_hour", "tm_min", "tm_sec", "tm_wday", "tm_yday", "tm_isdst",
}
PLDT_QUERY_PAGES = {
    "api/reference/rstimes/pldt/index.html": "rstimes.pldt.Pldt",
    "api/polars-series.html": "polars.Series.pldt",
    "api/polars-expressions.html": "polars.Expr.pldt",
}
CONFIG_INDEX_SETTERS = ("set_tzoffset", "set_month", "set_weekday", "set_hms", "set_ampm")
NARROW_DICT = re.compile(r"\bdict\s*\[\s*str\s*,\s*(?:typing\.)?SupportsIndex\s*\]")


def visible(node):
    return node.get_text(" ", strip=True)


def parameters(description):
    for field in description.select(":scope > dl.field-list > dt"):
        if visible(field).removesuffix(":").strip() != "Parameters":
            continue
        body = field.find_next_sibling("dd")
        for item in (*body.find_all("p", recursive=False), *body.select(":scope > ul > li")):
            name = item.find("strong")
            if name:
                yield visible(name), item


def owner(node):
    for panel in node.find_parents("dl"):
        head = panel.select_one(":scope > dt.sig[id]")
        if head:
            return head["id"]
    return ""


def method_description(find_id, entry):
    head = find_id(entry)
    return head.find_next_sibling("dd") if head else None


def field_body(fields, name):
    for label in fields.find_all("dt", recursive=False):
        if visible(label).removesuffix(":").strip() == name:
            body = label.find_next_sibling()
            if body and body.name == "dd" and visible(body):
                return body
    return None


def parser_results_complete(fields):
    returns = field_body(fields, "Returns")
    if returns is None:
        return False
    # Napoleon renders one list item per result. Never borrow words from
    # Parameters, Raises, or another result in the list.
    items = returns.select(":scope > ul > li, :scope > p > ul > li")
    results = [" ".join(visible(item).split()) for item in items]
    required = (
        ("datetime.datetime", "dtclass=None"),
        ("datetime subclass", "instance of that subclass"),
        ("datetime instance or None", "custom callable"),
    )
    for result_type, description in required:
        if not any(text.startswith(result_type) and description in text for text in results):
            return False
    return True


def pydt_parameters(tree):
    """Read the public call shapes independently of AutoAPI's receiver removal."""
    cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "Pydt")
    expected = {}
    for method in cls.body:
        if not isinstance(method, ast.FunctionDef):
            continue
        args = copy.deepcopy(method.args)
        positional = args.posonlyargs or args.args
        if positional and positional[0].arg in {"self", "cls"}:
            positional.pop(0)
        entry = "rstimes.pydt.Pydt." + method.name
        expected.setdefault(entry, []).append(ast.unparse(args))
    return expected


def signature_problems(signatures, expected=None):
    seen = {}
    for tag in signatures:
        entry = tag.get("id") or owner(tag)
        params = [item.get_text().strip() for item in tag.select(".sig-param")]
        if re.search(r"\(\s*/", tag.get_text()) or params[:1] == ["/"]:
            yield entry, "Leading positional-only separator"
        if expected and entry in expected:
            # AutoAPI expands these imported Pydt annotations to their qualified names.
            text = ", ".join(params)
            for name in ("rstimes.parser.Configs", "rstimes.delta.Delta", "dateutil.relativedelta.relativedelta"):
                text = text.replace(name, name.rsplit(".", 1)[1])
            try:
                actual = ast.unparse(ast.parse(f"def f({text}): ...").body[0].args)
            except SyntaxError:
                actual = text
            seen.setdefault(entry, []).append(actual)
        if re.search(r"\bdatetime\.datetime\.(?:datetime|timedelta|date|time|tzinfo)\b",
                     tag.get_text(strip=True)):
            yield entry, "Nested datetime class in signature"
        if not tag.get("id"):
            continue
        panel = tag.parent
        count = len(panel.find_all("dt", class_="sig", recursive=False))
        if count < 2:
            continue
        body = panel.find("dd", recursive=False)
        fields = body.select(":scope > dl.field-list") if body else []
        if entry in {"rstimes.parser.parse", "rstimes.parser.parse_str"}:
            if not any(parser_results_complete(group) for group in fields):
                yield entry, "Missing dtclass result branch"
        elif body is None:
            yield entry, "Missing overload descriptions"
        else:
            headings = [visible(item) for item in body.select(":scope > p.rubric")
                        if "→" in visible(item)]
            complete = all(field_body(group, "Parameters") and field_body(group, "Returns")
                           for group in fields)
            if len(set(headings)) != count or len(fields) != count or not complete:
                yield entry, "Expected one operand and result description per overload"

    for entry, shapes in (expected or {}).items():
        if seen.get(entry) != shapes:
            yield entry, f"Expected parameters {shapes!r}, found {seen.get(entry, [])!r}"


def type_problems(main):
    # The guide includes every transitively referenced definition, even if its
    # label does not appear directly in a signature.
    for tag in main.select("dt.sig, dl.field-list, #signature-type-guide"):
        body = visible(tag)
        if private := PRIVATE_TYPE.search(body):
            yield tag, f"Private type {private[0]}"
        if scalar := NUMPY_SCALAR.search(body):
            yield tag, f"Internal NumPy scalar {scalar[0]}"
        if BACKTICKS in body:
            yield tag, "Unrendered backticks"


def check(html, stubs=None):
    tools = Path(__file__).resolve().parent
    if stubs is None and not (tools.parent / "_stubs").exists():
        # Local checks can run directly against the installed wheel outside the build tree.
        import rstimes

        tree = runpy.run_path(str(tools / "_wheel_ast.py"))["declarations"](
            Path(rstimes.__file__).parent / "pydt.pyi")
        runpy.run_path(str(tools / "public_types.py"))["present"](tree)
    else:
        tree = ast.parse(((stubs or tools.parent / "_stubs") / "rstimes/pydt.pyi").read_bytes())
    pydt_contract = pydt_parameters(tree)
    pages = set((html / "api").rglob("*.html"))
    pages.update(html / path for path in REGIONAL["API_PAGES"])
    problems, fields, notes_seen, page_records = [], [], [], {}
    query_fields, dict_fields = {}, {}
    regional_raises = []
    guide_contracts = {}
    root = html / "api/reference/rstimes"
    pages.add(root / "pydt/index.html")

    def fail(path, entry, field, reason):
        problems.append(dict(page=path.relative_to(html).as_posix(), entry=entry, field=field, reason=reason))

    for path in sorted([*pages, *(html / name for name in READER_GUIDES)]):
        if not path.is_file():
            fail(path, "", "", "Missing public page")
            continue
        markup = BeautifulSoup(path.read_bytes(), "html.parser")
        main = markup.find("main")
        if main is None:
            fail(path, "", "", "Missing main content")
            continue
        relative = path.relative_to(html).as_posix()
        ids = [node["id"] for node in main.find_all(id=True)]
        if len(ids) != len(set(ids)):
            fail(path, "", "", "Duplicate target ID")
        type_links = main.select('a[href^="#type-"]')
        if len(type_links) > 1 or relative in REGIONAL["API_PAGES"] or path in (
            root / "pydt/index.html", root / "parser/index.html"
        ):
            anchors = {}
            for node in main.find_all(id=True):
                anchors.setdefault(node["id"], node)
            find_id = anchors.get
        else:
            def find_id(entry):
                return main.find(id=entry)
        signatures = main.select("dt.sig")
        contract = pydt_contract if path == root / "pydt/index.html" else None
        for entry, reason in signature_problems(signatures, contract):
            fail(path, entry, "signature", reason)
        for tag, reason in type_problems(main):
            fail(path, tag.get("id", "") or owner(tag), "type", reason)
        for ref in type_links:
            if find_id(ref["href"][1:]) is None:
                fail(path, owner(ref), "type", "Missing same-page definition for " + visible(ref))
        for tag in main.find_all(["p", "li"]):
            if tag.find_parent(["pre", "code"]) is not None:
                continue
            if error := KNOWN_BAD_COPY.search(visible(tag)):
                fail(path, owner(tag), "", "Stale reader wording " + error[0])
        if path.parent.parent == root and path.parent.name in {"delta", "parser", "pydt", "pddt"}:
            section = main.find("section")
            opening = section.find("p", recursive=False) if section else None
            if opening is None or MODULE_OPENING.search(visible(opening)):
                fail(path, path.parent.name, "module", "Missing reader-oriented module introduction")
        if path == root / "pydt/index.html":
            for method, expected in CHOICES.items():
                entry = f"rstimes.pydt.Pydt.{method}"
                description = method_description(find_id, entry)
                actual = dict(parameters(description)) if description else {}
                for field, choices in expected.items():
                    tag = actual.get(field)
                    terms = re.findall(r"\w+", visible(tag)) if tag else []
                    if tag is None or not set(choices.split()) <= set(terms) or BACKTICKS in visible(tag):
                        fail(path, entry, field, "Missing or broken literal choices")
                    else:
                        fields.append([entry, field, choices.split()])
            entry = "rstimes.pydt.Pydt.fromisoformat"
            description = method_description(find_id, entry)
            literal = dict(parameters(description)).get("dtstr") if description else None
            if literal is None or literal.find("dl") or "stored text" not in visible(literal):
                fail(path, entry, "dtstr", "Expected one plain parameter description")
        if path == root / "parser/index.html":
            for name in CONFIG_INDEX_SETTERS:
                entry = "rstimes.parser.Configs." + name
                description = method_description(find_id, entry)
                field = dict(parameters(description)).get("mapping") if description else None
                text = visible(field) if field else ""
                if NARROW_DICT.search(text) or not all(word in text for word in ("string keys", "integer values")):
                    fail(path, entry, "mapping", "Describe string keys and integer values without narrowing the generic dict")
                else:
                    dict_fields[entry] = text
            for name in ("parse", "parse_str", "parse_to_epoch"):
                entry = "rstimes.parser." + name
                description = method_description(find_id, entry)
                headings = [] if not description else [
                    tag for tag in description.find_all("p", class_="rubric", recursive=False)
                    if visible(tag) == "Notes"
                ]
                if (len(headings) != 1 or visible(description).count("Boolean options accept") != 1
                        or not any("Boolean options accept" in visible(p) for p in headings[0].find_next_siblings("p"))):
                    fail(path, entry, "Notes", "Expected one Boolean options paragraph under Notes")
                else:
                    notes_seen.append(entry)
        if namespace := PLDT_QUERY_PAGES.get(relative):
            entry = namespace + ".timedf"
            description = method_description(find_id, entry)
            text = visible(description) if description else ""
            if (not TIMEDF_FIELDS <= set(re.findall(r"\btm_[a-z]+\b", text))
                    or "whole second" not in text or "including fractional seconds and fold" in text):
                fail(path, entry, "time fields", "Expected nine named fields with tm_sec as a whole second")
            else:
                query_fields[entry] = text
        for receiver, route in REGIONAL["ISO_GUIDES"].items():
            page, anchor = route.split("#")
            if page != relative:
                continue
            example = find_id(anchor)
            expected = {"year": {"Int64"}, "week": {"UInt32"}, "day": {"UInt32"}}
            if example is None or REGIONAL["iso_fields"](visible(main)) != expected:
                fail(path, REGIONAL["NAMESPACES"][receiver] + ".isocalendar", "guide",
                     "Show the example and describe the signed year and the unsigned week and day")
            else:
                guide_contracts[receiver] = route
        if relative == "compatibility/migration.html":
            note = next((visible(p) for p in main.find_all("p")
                         if "result schema yourself" in visible(p) and "isocalendar()" in visible(p)), "")
            if (REGIONAL["iso_fields"](note) != {"year": {"Int64"}, "week": {"UInt32"}, "day": {"UInt32"}}
                    or "change year to Int64" not in note):
                fail(path, "isocalendar", "upgrade", "Explain changing only the year field to Int64")
            else:
                guide_contracts["upgrade"] = note
        for row in REGIONAL["check_api_page"](main, relative, find_id=find_id):
            regional_raises.append(row)
            for reason in row["problems"]:
                fail(path, row["entry"], "Returns" if reason.startswith("Returns ") else "description", reason)
                problems[-1].update(receiver=row["receiver"], carrier=row["carrier"], line=row["line"])
        page_records[relative] = {
            "signatures": len(signatures),
            "type_links": len(type_links),
        }
    return dict(status="fail" if problems else "pass", pages=page_records,
                api_pages=len(pages), literal_fields=fields, parser_notes=notes_seen,
                timedf_and_iso_fields=query_fields, config_index_fields=dict_fields,
                regional_year_raises=regional_raises, iso_guides=guide_contracts, problems=problems)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--html", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--stubs", type=Path, help="Extracted stub root used for this Sphinx build.")
    args = parser.parse_args()
    receipt = check(args.html, args.stubs)
    args.output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({key: receipt[key] for key in ("status", "api_pages", "problems")}, ensure_ascii=False))
    return bool(receipt["problems"])


if __name__ == "__main__":
    raise SystemExit(main())

