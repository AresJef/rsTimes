"""Exercise the Python producers against the installed Rust plugin."""
import ast
from datetime import date, datetime, time, timezone
from inspect import signature
from pathlib import Path
import re
from typing import get_type_hints

import polars as pl
from polars.testing import assert_frame_equal

from rstimes import Delta, Pldt
from rstimes._pldt import _WIRE_VERSION, _bindings, transform


def test_wire_contract_and_explicit_bindings():
    root = Path(__file__).resolve().parents[2]
    wire = root / "crates/rstimes-polars/src/wire.rs"
    version, = re.findall(r"pub const VERSION: u8 = (\d+);", wire.read_text())
    assert _WIRE_VERSION == int(version)
    package = root / "src/rstimes"
    for path in [package / "pldt.py", *(package / "_pldt").glob("*.py")]:
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Dict):
                for key, value in zip(node.keys, node.values):
                    if isinstance(key, ast.Constant) and key.value == "version":
                        assert isinstance(value, ast.Name) and value.id == "_WIRE_VERSION", path
            if isinstance(node, ast.Attribute) and node.attr == "update":
                receiver = node.value
                if isinstance(receiver, ast.Call) and isinstance(receiver.func, ast.Name):
                    assert receiver.func.id != "vars", path

    assert _bindings.public is Pldt
    assert _bindings.series is type(pl.Series([1]).pldt)
    assert _bindings.expr is type(pl.col("dt").pldt)
    for namespace in (_bindings.series, _bindings.expr):
        assert signature(namespace.replace).parameters["tzinfo"].default is transform._UNCHANGED_ZONE
    for method in (Pldt.normalize, Pldt.add):
        assert get_type_hints(method)["return"] == Pldt | pl.Expr


def test_all_wire_producers_execute_and_preserve_nulls():
    stamp = datetime(2024, 1, 1)
    frame = pl.DataFrame({
        "dt": [stamp, None],
        "text": ["2024-01-01", None],
        "day": [date(2024, 1, 1), None],
        "seconds": [1704067200, None],
        "year": [2024, None],
    })
    dt = pl.col("dt").pldt
    text = pl.col("text").pldt
    day = pl.col("day").pldt
    us = pl.Datetime("us")
    cases = [
        (text.parse(unit="us"), us, stamp),
        (pl.col("seconds").pldt.fromseconds(unit="us"), us, stamp),
        (text.fromisoformat(unit="us"), us, stamp),
        (day.fromdate(unit="us"), us, stamp),
        (day.combine(time(12), unit="us"), us, stamp.replace(hour=12)),
        (pl.col("year").pldt.fromisocalendar(1, 1), us, stamp),
        (dt.as_unit("ns"), pl.Datetime("ns"), stamp),
        (dt.diff(stamp, "D"), pl.Int64, 0),
        (dt.is_month(1), pl.Boolean, True),
        (dt.add(days=1), us, stamp.replace(day=2)),
        (dt.add_delta(Delta(hours=1)), us, stamp.replace(hour=1)),
        (dt.tz_localize("UTC"), pl.Datetime("us", "UTC"), stamp.replace(tzinfo=timezone.utc)),
    ]
    for expr, dtype, value in cases:
        name = expr.meta.root_names()[0]
        expected = pl.Series(name, [value, None], dtype=dtype).to_frame()
        query = frame.lazy().select(expr)
        assert query.collect_schema() == expected.schema
        assert_frame_equal(frame.select(expr), expected)
        assert_frame_equal(query.collect(), expected)
        assert_frame_equal(query.collect(engine="streaming"), expected)
