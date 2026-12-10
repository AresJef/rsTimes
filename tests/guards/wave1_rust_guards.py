"""Explicit Wave 1 acceptance guards for the installed rsTimes build."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from threading import Barrier, Event
import tomllib
from zoneinfo import ZoneInfo

import numpy as np
import polars as pl
from polars.plugins import register_plugin_function
import pytest

from rstimes import Configs, Pddt, Pldt, Pydt, _native
from rstimes.pldt import _PLUGIN_PATH

ROOT = Path(__file__).resolve().parents[2]


def _rust_code(path):
    return re.sub(r"/\*.*?\*/|//[^\n]*", "", path.read_text(encoding="utf-8"), flags=re.S)


def _manifest_dependencies(manifest, workspace_dependencies):
    for table in (manifest, *manifest.get("target", {}).values()):
        for key in ("dependencies", "dev-dependencies", "build-dependencies"):
            for name, specification in table.get(key, {}).items():
                if isinstance(specification, dict) and specification.get("workspace"):
                    specification = workspace_dependencies.get(name, specification)
                package = specification.get("package", name) if isinstance(specification, dict) else name
                yield package.replace("_", "-")


def test_w1_01_workspace_zero_pyo3_isolation():
    manifest = tomllib.loads((ROOT / "Cargo.toml").read_text(encoding="utf-8"))
    workspace = manifest.get("workspace")
    violations = []
    if workspace is None:
        violations.append("Cargo.toml has no [workspace]")
    inherited = (workspace or {}).get("dependencies", {})
    for crate, forbidden in (("rstimes-core", ("pyo3", "polars")), ("rstimes-polars", ("pyo3",))):
        path = ROOT / "crates" / crate / "Cargo.toml"
        if not path.is_file():
            violations.append(f"missing {path.relative_to(ROOT)}")
            continue
        dependencies = _manifest_dependencies(
            tomllib.loads(path.read_text(encoding="utf-8")), inherited
        )
        for name in sorted(set(dependencies)):
            if any(name == prefix or name.startswith(prefix + "-") for prefix in forbidden):
                violations.append(f"{path.relative_to(ROOT)} depends on {name}")

    lib = _rust_code(ROOT / "rust/lib.rs")
    attributes = re.search(
        r"((?:#\s*\[[^\]]+\]\s*)*)(?:pub(?:\([^)]*\))?\s+)?mod\s+pldt\s*;",
        lib,
    )
    if attributes and re.search(r"\ballow\s*\([^)]*\bunsafe_op_in_unsafe_fn\b", attributes[1]):
        violations.append("rust/lib.rs allows unsafe_op_in_unsafe_fn for all of mod pldt")

    polars_sources = sorted((ROOT / "crates/rstimes-polars/src").rglob("*.rs"))
    if not polars_sources:
        violations.append("crates/rstimes-polars/src has no Rust source files")
    for path in polars_sources:
        code = _rust_code(path)
        for pattern, label in (
            (r"\bPython\s*::\s*attach\b", "Python::attach"),
            (r"\berror_context\b", "error_context"),
        ):
            if re.search(pattern, code):
                violations.append(f"{path.relative_to(ROOT)} uses {label}")
    assert not violations, "\n".join(violations)


@pytest.mark.parametrize("entry", ["numpy-check", "eager-diff", "lazy-diff"])
def test_w1_01_expr_diff_wide_numpy_overflow_no_python_attach(entry):
    target = np.array([np.iinfo(np.int64).max], dtype="datetime64[1000000Y]")
    source = pl.Series("event", [0], dtype=pl.Datetime("us"))
    overflow = r"NumPy (?:datetime epoch|year|datetime multiplier) overflow"
    if entry == "numpy-check":
        with pytest.raises(OverflowError, match=overflow):
            _native._pldt_check_numpy(source, pl.Series(target.view(np.int64)), (0, 1_000_000))
    elif entry == "eager-diff":
        with pytest.raises(OverflowError, match=overflow):
            Pldt(source).pldt.diff(target, unit="ns")
    else:
        expr = pl.col("event").pldt.diff(target, unit="ns")
        query = pl.LazyFrame({"event": source}).select(expr)
        assert query.collect_schema()["event"] == pl.Int64
        with pytest.raises(pl.exceptions.ComputeError, match=overflow):
            query.collect()


@pytest.mark.parametrize("entry", ["eager", "expr"])
@pytest.mark.parametrize("editing", [False, True], ids=["shared-read", "active-edit"])
def test_w1_02_nogil_configs_concurrent_edit_strptime(entry, editing):
    cfg = Configs()
    cfg.add_month("harvest", 2)
    source = pl.Series("text", ["14 harvest 2024"], dtype=pl.String)
    fmt = "%d %b %Y"
    expected = [datetime(2024, 2, 14)]

    def parse():
        if entry == "eager":
            return Pldt.strptime(source, fmt, cfg=cfg).to_list()
        expr = pl.col("text").pldt.strptime(fmt, cfg=cfg)
        return pl.LazyFrame({"text": source}).select(expr).collect()["text"].to_list()

    assert parse() == expected

    if not editing:
        start = Barrier(3)

        def reader():
            start.wait(timeout=10)
            return parse()

        with ThreadPoolExecutor(max_workers=3) as pool:
            readers = [pool.submit(reader) for _ in range(3)]
            assert [future.result(timeout=10) for future in readers] == [expected] * 3
        return

    entered = Event()
    release = Event()

    class BlockingMonth:
        def __index__(self):
            entered.set()
            assert release.wait(timeout=10), "test did not release the Configs edit"
            return 3

    with ThreadPoolExecutor(max_workers=1) as pool:
        editor = pool.submit(cfg.add_month, "newword", BlockingMonth())
        try:
            assert entered.wait(timeout=10), "Configs edit never reached its __index__ callback"
            with pytest.raises(RuntimeError, match=r"(?i)Configs.*(?:edit|overlap|conflict)"):
                parse()
            assert not editor.done(), "Configs edit ended before the strptime check"
        finally:
            release.set()
        assert editor.result(timeout=10) is True
    assert cfg.month["newword"] == 3
    assert parse() == expected


@pytest.mark.parametrize("text", [[], ["2024-01-02"]], ids=["empty-string-column", "matching-row"])
def test_w1_03_standalone_expr_format_payload_validation(text):
    compiled = _native._strptime_compile("%Y-%m-%d")
    kwargs = {"version": 1, "unit": "us", **_native._pldt_prepare_format(compiled).plugin_kwargs()}
    frame = pl.LazyFrame({"text": pl.Series("text", text, dtype=pl.String)})

    def query(options):
        expr = register_plugin_function(
            plugin_path=_PLUGIN_PATH,
            function_name="pldt_parse",
            args=[pl.col("text")],
            kwargs=options,
            is_elementwise=True,
        )
        return frame.select(expr)

    valid = query(kwargs)
    assert valid.collect_schema()["text"] == pl.Datetime("us")
    assert valid.collect()["text"].to_list() == [datetime(2024, 1, 2)] * len(text)

    payload = json.loads(kwargs["format"])
    # An extra unknown directive used to be silently ignored without consuming input.
    payload["steps"].append({"Field": {"code": "K", "system": False, "tail": 0}})
    invalid = query({**kwargs, "format": json.dumps(payload).encode("utf-8")})
    with pytest.raises(
        pl.exceptions.PolarsError,
        match=r"(?i)(?:invalid prepared format|(?:unknown|unsupported|invalid).*(?:directive|field))",
    ):
        invalid.collect_schema()
        invalid.collect()


@pytest.mark.parametrize(
    "wall,fold,operation,kwargs,expected_utc",
    [
        pytest.param((2024, 3, 10, 1, 30), 0, "ceil", {"freq": "h"}, (2024, 3, 10, 7), id="gap-ceil"),
        pytest.param((2024, 3, 9, 2, 30), 0, "add", {"days": 1}, (2024, 3, 10, 7, 30), id="gap-add-day"),
        pytest.param((2024, 11, 3, 1, 30), 0, "floor", {"freq": "h"}, (2024, 11, 3, 5), id="early-fold-floor"),
        pytest.param((2024, 11, 3, 1, 30), 1, "floor", {"freq": "h"}, (2024, 11, 3, 6), id="late-fold-floor"),
        pytest.param((2024, 11, 2, 1, 30), 0, "add", {"days": 1}, (2024, 11, 3, 5, 30), id="fold-add-day"),
        pytest.param((2024, 11, 3, 1, 30), 0, "round", {"freq": "h"}, (2024, 11, 3, 7), id="tie-round-up"),
        pytest.param((2024, 3, 10, 4, 30), 0, "round", {"freq": "h"}, (2024, 3, 10, 8), id="tie-round-down"),
    ],
)
def test_w1_04_three_way_dst_consistency(wall, fold, operation, kwargs, expected_utc):
    zone = ZoneInfo("America/New_York")
    source = datetime(*wall, tzinfo=zone, fold=fold)
    expected = datetime(*expected_utc, tzinfo=timezone.utc)
    series = Pldt([source], unit="us", name="event")
    expr = getattr(pl.col("event").pldt, operation)(**kwargs)
    query = pl.LazyFrame({"event": pl.Series(series)}).select(expr)
    assert query.collect_schema()["event"] == pl.Datetime("us", zone.key)
    results = {
        "Pydt": getattr(Pydt.fromdatetime(source), operation)(**kwargs),
        "Pddt": getattr(Pddt([source], unit="us"), operation)(**kwargs)[0],
        "Pldt": getattr(series.pldt, operation)(**kwargs)[0],
        "Expr": query.collect()["event"][0],
    }
    for entry, actual in results.items():
        assert actual.tzinfo is not None, entry
        assert actual.astimezone(timezone.utc) == expected, entry
        assert actual.isoformat() == expected.astimezone(zone).isoformat(), entry


def test_handrolled_build_rs_no_python_subprocess():
    build = ROOT / "build.rs"
    if not build.is_file():
        return
    code = _rust_code(build)
    commands = re.findall(r"\bCommand\s*::\s*new\s*\(\s*([^\n]+)", code)
    python_commands = [command for command in commands if "python" in command.lower()]
    generates_unicode = any(
        marker in code for marker in ("python_unicode_letters.rs", "LETTER_BITS", "DECIMAL_STARTS")
    )
    assert not (commands and (python_commands or generates_unicode)), (
        "build.rs still invokes an external command to produce Python Unicode tables"
    )
