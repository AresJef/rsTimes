"""Pin every shared selector, including its Rust enum and byte alias."""
import ast
from hashlib import sha256
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
DOMAINS = {"Query", "Output", "Boundary", "Rounding", "Storage", "Operand", "Bucket"}


def _python_codes():
    tree = ast.parse((ROOT / "src/rstimes/_core/opcodes.py").read_text())
    assert ast.get_docstring(tree)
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
    return codes


def _rust_codes():
    source = (ROOT / "crates/rstimes-core/src/opcodes.rs").read_text()
    enums = {}
    codes = {}
    domain = None
    previous = None
    for raw in source.split("#[cfg(test)]", 1)[0].splitlines():
        line = raw.strip()
        if not line or line.startswith("//"):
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
            codes[key] = enums[owner][variant]
        else:
            assert line in {"#[repr(u8)]", "#[derive(Clone, Copy)]"}, line
        previous = line
    assert domain is None and set(enums) == DOMAINS
    assert len(codes) == sum(map(len, enums.values()))
    return codes


def test_shared_opcodes():
    codes = _rust_codes()
    assert codes and codes == _python_codes()
    # Coordinated changes on both sides must still preserve the frozen byte values.
    payload = "".join(f"{key}={value}\n" for key, value in sorted(codes.items()))
    assert sha256(payload.encode()).hexdigest() == "80f83f160bbaf1c6349c893d6d1c732a96afcd1f7d878fd8a28354197b17a437"
