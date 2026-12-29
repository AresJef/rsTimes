"""Exercise the Python producers against the installed Rust plugin."""
import ast
from datetime import date, datetime, time, timezone
from inspect import signature
import os
from pathlib import Path
import re
from typing import get_type_hints

import polars as pl
import pytest
from polars.testing import assert_frame_equal

from rstimes import Delta, Pldt
from rstimes._pldt import _WIRE_VERSION, _bindings, output, period, transform

pytestmark = pytest.mark.polars


def test_wire_contract_and_explicit_bindings():
    root = Path(__file__).resolve().parents[2]
    wire = root / "crates/rstimes-polars/src/wire.rs"
    version, = re.findall(r"pub const VERSION: u8 = (\d+);", wire.read_text(encoding="utf-8"))
    assert _WIRE_VERSION == int(version)
    package = root / "src/rstimes"
    for path in [package / "pldt.py", *(package / "_pldt").glob("*.py")]:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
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


def test_all_wire_producers_execute_with_nullable_inputs():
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
        (text.parse(unit="us"), "text", us, [stamp, None]),
        (pl.col("seconds").pldt.fromseconds(unit="us"), "seconds", us, [stamp, None]),
        (text.fromisoformat(unit="us"), "text", us, [stamp, None]),
        (day.fromdate(unit="us"), "day", us, [stamp, None]),
        (day.combine(time(12), unit="us"), "day", us, [stamp.replace(hour=12), None]),
        (pl.col("year").pldt.fromisocalendar(1, 1), "year", us, [stamp, None]),
        (dt.as_unit("ns"), "dt", pl.Datetime("ns"), [stamp, None]),
        (dt.toordinal(), "dt", pl.Int64, [stamp.toordinal(), None]),
        (dt.strftime("%Y-%m"), "dt", pl.String, ["2024-01", None]),
        (dt.to_end_of("D"), "dt", us, [datetime(2024, 1, 1, 23, 59, 59, 999999), None]),
        (dt.diff(stamp, "D"), "dt", pl.Int64, [0, None]),
        (dt.is_month(1), "dt", pl.Boolean, [True, False]),
        (dt.add(days=1), "dt", us, [stamp.replace(day=2), None]),
        (dt.add_delta(Delta(hours=1)), "dt", us, [stamp.replace(hour=1), None]),
        (dt.tz_localize("UTC"), "dt", pl.Datetime("us", "UTC"), [stamp.replace(tzinfo=timezone.utc), None]),
    ]
    for expr, name, dtype, values in cases:
        expected = pl.Series(name, values, dtype=dtype).to_frame()
        query = frame.lazy().select(expr)
        assert query.collect_schema() == expected.schema
        assert_frame_equal(frame.select(expr), expected)
        assert_frame_equal(query.collect(), expected)
        assert_frame_equal(query.collect(engine="streaming"), expected)


@pytest.mark.parametrize(("module", "plugin", "produce"), [
    (output, "pldt_output", lambda dt: dt.toordinal()),
    (output, "pldt_strftime", lambda dt: dt.strftime("%Y-%m")),
    (period, "pldt_period", lambda dt: dt.to_end_of("D")),
])
def test_prepared_plugin_rejects_version_mismatch(monkeypatch, module, plugin, produce):
    register = module.register_plugin_function

    def wrong_version(*, function_name, kwargs, **options):
        assert function_name == plugin
        prepared = kwargs["prepared"]
        assert prepared["version"] == _WIRE_VERSION
        changed = dict(prepared, version=_WIRE_VERSION + 1)
        return register(function_name=function_name, kwargs=dict(kwargs, prepared=changed), **options)

    monkeypatch.setattr(module, "register_plugin_function", wrong_version)
    expr = produce(pl.col("dt").pldt)
    frame = pl.LazyFrame(schema={"dt": pl.Datetime("us")})
    with pytest.raises(pl.exceptions.ComputeError, match="preparation version"):
        frame.select(expr).collect_schema()


def test_formatted_null_plugin_infers_unit_without_python_defaults():
    from polars.plugins import register_plugin_function
    from rstimes import _native

    plan = _native._pldt_prepare_format(_native._strptime_compile("%Y"))
    expr = register_plugin_function(
        plugin_path=Path(_native.__file__), function_name="pldt_parse", args=[pl.col("text")],
        kwargs={"version": _WIRE_VERSION, **plan.plugin_kwargs()}, is_elementwise=True,
    )
    frame = pl.DataFrame({"text": pl.Series([None, None], dtype=pl.Null)})
    query = frame.lazy().select(expr)
    expected = pl.DataFrame({"text": pl.Series([None, None], dtype=pl.Datetime("us"))})
    assert query.collect_schema() == expected.schema
    for result in (frame.select(expr), query.collect(), query.collect(engine="streaming")):
        assert_frame_equal(result, expected)


def test_independent_plugin_rejects_invalid_payloads_during_planning():
    from polars.plugins import register_plugin_function
    from rstimes import _native

    policy = _native._pldt_policies("raise", "raise").plugin_kwargs()
    prepared = _native._pldt_prepare_text().plugin_kwargs()
    missing_unit = {"target": None, "policy": policy, "mask_scalar": False}
    zone = {"operation": "localize", "base": None, "target": None, "policy": policy,
            "naive": False, "mask_scalar": False}
    frame = pl.LazyFrame(schema={"text": pl.String, "number": pl.Float32,
                                 "time": pl.Datetime("us"), "mask": pl.Int64,
                                 "choice": pl.Boolean, "year": pl.Int32})
    for plugin, entry, columns, options in (
        ("parse", "parse", ["text"], {"prepared": dict(prepared, unknown=1)}),
        ("iso", "fromisoformat", ["text"], missing_unit),
        ("numbers", "fromseconds", ["number"], dict(missing_unit, operation="seconds", local=None)),
        ("timezone", "tz_localize", ["time", "choice", "choice"], zone),
        ("transform", "is_year", ["time", "year"], {
            "entry": "Pldt.is_year", "kind": "is_year", "scalars": [False],
            "replace_zone": False, "mask_scalar": False,
        }),
    ):
        expr = register_plugin_function(
            plugin_path=Path(_native.__file__), function_name="pldt_" + plugin,
            args=[pl.col(column) for column in columns],
            kwargs={"version": _WIRE_VERSION, **options}, is_elementwise=False,
        )
        with pytest.raises(pl.exceptions.ComputeError, match=rf"Expr\.pldt\.{entry}:") as caught:
            frame.select(expr).collect_schema()
        if plugin == "timezone":
            assert "at most one mask" in str(caught.value)
        if plugin == "transform":
            assert "query" in str(caught.value)
    with pytest.raises(pl.exceptions.ComputeError, match=r"Expr\.pldt\.tz_localize: .*Boolean"):
        frame.select(pl.col("time").pldt.tz_localize("UTC", ambiguous=pl.col("mask"))).collect_schema()


def test_independent_plugin_checks_zone_and_reference_at_execution():
    from rstimes_test_support.subproc import run_isolated_python

    # Only regional rules trigger the seconds range check. Local rules are cached per process.
    env = os.environ.copy()
    env["TZ"] = "America/New_York"
    child = run_isolated_python(Path(__file__).resolve(), env=env)
    assert child.returncode == 0, child.stdout + child.stderr


def _check_zone_and_reference_at_execution():
    from polars.plugins import register_plugin_function
    from rstimes import _native

    policy = _native._pldt_policies("raise", "raise").plugin_kwargs()
    invalid = {"key": "UTC", "data": b"", "fixed_seconds": 86400}
    convert = dict(operation="convert", target=invalid, base=None, policy=policy,
                   naive=False, mask_scalar=False)
    past = dict(code=107, scalar=False, reference=(-(1 << 63), 0), entry="Pldt.is_past")
    for plugin, zone, options, dtype, reason in (
        ("timezone", "UTC", convert, pl.Datetime("us", "UTC"), "target timezone data"),
        ("query", None, past, pl.Boolean, r"regional timestamp exceeds .*seconds"),
    ):
        source = pl.Series("time", [0], dtype=pl.Datetime("us", zone))
        expr = register_plugin_function(
            plugin_path=Path(_native.__file__), function_name="pldt_" + plugin,
            args=[pl.col("time")], kwargs={"version": _WIRE_VERSION, **options},
            is_elementwise=False,
        )
        query = source.to_frame().lazy().select(expr)
        assert query.collect_schema()["time"] == dtype
        with pytest.raises(pl.exceptions.ComputeError, match=reason):
            query.collect()


if __name__ == "__main__":
    _check_zone_and_reference_at_execution()
