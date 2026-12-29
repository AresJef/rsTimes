"""Pin every shared selector, including its Rust enum and byte alias."""
import ast
from hashlib import sha256
from pathlib import Path
import re

import pytest

pytestmark = pytest.mark.core


ROOT = Path(__file__).resolve().parents[1]
RUST = ROOT / "crates/rstimes-core/src/opcodes.rs"
PYTHON = ROOT / "src/rstimes/_core/opcodes.py"
DOMAINS = {"Query", "Output", "Boundary", "Rounding", "Storage", "Operand", "Bucket"}


def _python_codes(source):
    tree = ast.parse(source)
    assert len(tree.body) >= 2 and ast.get_docstring(tree)
    assert ast.unparse(tree.body[1]) == "from typing import Final, Literal"
    codes = {}
    for node in tree.body[2:]:
        assert isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
        assert isinstance(node.value, ast.Constant) and type(node.value.value) is int
        annotation = "Final[int]"
        if node.target.id.startswith("QUERY_"):
            annotation = f"Final[Literal[{node.value.value}]]"
        assert ast.unparse(node.annotation) == annotation
        assert node.target.id not in codes
        codes[node.target.id] = node.value.value
    assert codes
    return codes


# Adapt the Wave 1 guard's lexical rules without importing its runtime dependencies.
# Keep a marker for literals so a stray literal outside the test body still fails.
_TOKEN = re.compile(
    r'//[^\n]*|/\*|[bc]?r(?P<hashes>\#*)".*?"(?P=hashes)'
    r"""|[bc]?"(?:\\.|[^"\\])*"|b?'(?:\\(?:x[0-9a-fA-F]{2}|u\{[\da-fA-F_]+\}|.)|[^'\\\n])'|["']""",
    re.DOTALL,
)
_BLOCK_COMMENT = re.compile(r"/\*|\*/")
_TEST_ATTRIBUTE = re.compile(r"#\s*\[\s*cfg\s*\(\s*test\s*\)\s*\]")


def _rust_structure(source):
    """Hide braces in literals and comments, including nested Rust block comments."""
    pieces = []
    cursor = 0
    while token := _TOKEN.search(source, cursor):
        pieces.append(source[cursor:token.start()])
        cursor = token.end()
        if token[0] == "/*":
            depth = 1
            for boundary in _BLOCK_COMMENT.finditer(source, cursor):
                depth += 1 if boundary[0] == "/*" else -1
                if depth == 0:
                    cursor = boundary.end()
                    break
            assert depth == 0, "unterminated block comment"
            pieces.append(" ")
        elif not token[0].startswith("//"):
            assert token[0] not in {'"', "'"}, "unrecognized Rust literal"
            pieces.append("@")
    pieces.append(source[cursor:])
    return "".join(pieces)


def _production_declarations(source):
    """Only a single complete test module may follow the opcode declarations."""
    structure = _rust_structure(source)
    attribute = _TEST_ATTRIBUTE.search(structure)
    if attribute is None:
        return structure
    assert not _TEST_ATTRIBUTE.search(structure, attribute.end()), "second test attribute"
    module = re.compile(r"\s*mod\s+[A-Za-z_]\w*\s*\{").match(structure, attribute.end())
    assert module, "expected a trailing test module"
    depth = 1
    for pos in range(module.end(), len(structure)):
        if structure[pos] == "{":
            depth += 1
        elif structure[pos] == "}":
            depth -= 1
            if depth == 0:
                assert not structure[pos + 1:].strip(), "item after test module"
                return structure[:attribute.start()]
    raise AssertionError("unterminated test module")


def _rust_codes(source):
    enums = {}
    codes = {}
    domain = None
    previous = None
    for raw in _production_declarations(source).splitlines():
        line = raw.strip()
        if not line:
            continue
        if domain is not None:
            if line == "}":
                assert enums[domain]
                domain = None
            else:
                item = re.fullmatch(r"(\w+) = (\d+),", line)
                assert item, line
                name, number = item.groups()
                assert name not in enums[domain]
                assert 0 <= int(number) <= 255 and int(number) not in enums[domain].values()
                enums[domain][name] = int(number)
        elif declaration := re.fullmatch(r"pub enum (\w+) \{", line):
            domain = declaration[1]
            assert previous == "#[repr(u8)]" and domain not in enums
            enums[domain] = {}
        elif alias := re.fullmatch(r"pub const (\w+): u8 = (\w+)::(\w+) as u8;", line):
            key, owner, variant = alias.groups()
            suffix = re.sub(r"(?<!^)([A-Z])", r"_\1", variant)
            assert key == f"{owner}_{suffix}".upper() and key not in codes
            assert owner in enums and variant in enums[owner], line
            codes[key] = enums[owner][variant]
        else:
            assert line in {"#[repr(u8)]", "#[derive(Clone, Copy)]"}, line
        previous = line
    assert domain is None and set(enums) == DOMAINS
    assert len(codes) == sum(map(len, enums.values()))
    return codes


def _check_alignment(rust, python):
    codes = _rust_codes(rust)
    assert len(codes) == 68
    assert codes == _python_codes(python)
    # Coordinated changes on both sides must still preserve the frozen byte values.
    payload = "".join(f"{key}={value}\n" for key, value in sorted(codes.items()))
    assert sha256(payload.encode()).hexdigest() == "80f83f160bbaf1c6349c893d6d1c732a96afcd1f7d878fd8a28354197b17a437"


def test_shared_opcodes():
    _check_alignment(RUST.read_text(encoding="utf-8"), PYTHON.read_text(encoding="utf-8"))


def test_standalone_test_cannot_hide_a_production_item():
    extra = """#[cfg(test)]
#[test]
fn query_bytes() {
    assert_eq!(QUERY_INDEX_YEAR, 200);
}

/// Byte selector for query extensions.
pub const QUERY_EXTRA: u8 = 204;
"""
    production = _production_declarations(RUST.read_text(encoding="utf-8"))
    with pytest.raises(AssertionError, match="expected a trailing test module"):
        _rust_codes(production + extra)
    with pytest.raises(AssertionError, match="second test attribute"):
        _rust_codes(RUST.read_text(encoding="utf-8").replace("#[cfg(test)]", extra + "#[cfg(test)]", 1))


@pytest.mark.parametrize("suffix", [
    "pub const QUERY_EXTRA: u8 = 204;",
    "#[cfg(test)] mod another {}",
    "/* unterminated",
    '"not a comment"',
    "}",
])
def test_reject_items_after_test_module(suffix):
    with pytest.raises(AssertionError):
        _rust_codes(RUST.read_text(encoding="utf-8") + "\n" + suffix)


def test_only_structural_braces_end_the_test_module():
    production = _production_declarations(RUST.read_text(encoding="utf-8"))
    module = r'''
#[cfg(test)]
mod checks {
    /* } /* { */ } */
    fn nested() {
        let _ = ("escaped \" }", r##" } "# {"##, b"{", '}', b'{');
        // } #[cfg(test)]
    }
} /* { */ // }
'''
    assert _rust_codes(production + module) == _rust_codes(production)
    with pytest.raises(AssertionError, match="item after test module"):
        _rust_codes(production + module + "pub const QUERY_EXTRA: u8 = 204;")
    with pytest.raises(AssertionError, match="unterminated test module"):
        _rust_codes(production + module.replace("} /* { */", "/* { */"))


@pytest.mark.parametrize("extra", [
    "pub static UNKNOWN: u8 = 42;",
    "pub const BUCKET_MONTH: u8 = Bucket::Month as u8;",
])
def test_reject_unknown_or_duplicate_rust_declarations(extra):
    with pytest.raises(AssertionError):
        _rust_codes(_production_declarations(RUST.read_text(encoding="utf-8")) + extra)


@pytest.mark.parametrize("extra", ["UNKNOWN = 42", "BUCKET_MONTH: Final[int] = 2"])
def test_reject_unknown_or_duplicate_python_declarations(extra):
    with pytest.raises(AssertionError):
        _python_codes(PYTHON.read_text(encoding="utf-8") + "\n" + extra)


def test_reject_empty_tables_and_missing_domain():
    with pytest.raises(AssertionError):
        _rust_codes("")
    with pytest.raises(AssertionError):
        _python_codes('"""Empty table."""\nfrom typing import Final, Literal\n')
    with pytest.raises(AssertionError):
        _rust_codes(RUST.read_text(encoding="utf-8").partition("pub enum Bucket")[0])


def test_reject_one_sided_and_coordinated_value_changes():
    rust = RUST.read_text(encoding="utf-8")
    python = PYTHON.read_text(encoding="utf-8")
    changed_rust = rust.replace("IsoYear = 0,", "IsoYear = 99,")
    changed_python = python.replace(
        "QUERY_ISO_YEAR: Final[Literal[0]] = 0", "QUERY_ISO_YEAR: Final[Literal[99]] = 99"
    )
    assert _rust_codes(changed_rust) == _python_codes(changed_python) != _python_codes(python)
    with pytest.raises(AssertionError):
        _check_alignment(changed_rust, python)
    with pytest.raises(AssertionError):
        _check_alignment(changed_rust, changed_python)
