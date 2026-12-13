"""Resolve physical doctest files in registration order without sharing globals."""
import json
from pathlib import Path


def groups(root, page, pattern):
    mapping = json.loads((root / "_data/fixture-groups.json").read_text())
    seen = set()
    for filename in mapping.get(page, []):
        path = root / "_checks" / filename
        text = path.read_text(encoding="utf-8")
        matches = pattern.findall(text)
        bodies = dict(matches)
        if len(matches) != len(bodies) or seen.intersection(bodies):
            raise ValueError(f"Duplicate contract in {path}")
        seen.update(bodies)
        yield text, bodies
