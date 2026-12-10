"""Explicit Wave 1 acceptance guards for the installed rsTimes build."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
from threading import Barrier, Event
import tomllib
from zoneinfo import ZoneInfo

import numpy as np
import polars as pl
from polars.plugins import register_plugin_function
import pytest

from rstimes import Configs, Pddt, Pldt, Pydt, _native
from rstimes.errors import _own_error
from rstimes.pldt import _PLUGIN_PATH

ROOT = Path(__file__).resolve().parents[2]
CARGO = ROOT / ".local/toolchains/rust-1.99.0/bin/cargo"

_RUST_TOKEN = re.compile(
    r'(?P<comment>//[^\n]*|/\*)|(?:[bc]?r(?P<hashes>\#*)".*?"(?P=hashes))'
    r"""|[bc]?"(?:\\.|[^"\\])*"|b?'(?:\\.|[^'\\\n])'|(?:r\#)?[A-Za-z_]\w*|::|\S""",
    re.S,
)


def _rust_tokens(path):
    """Keep string literals intact and remove Rust comments, including nested blocks."""
    source = path.read_text(encoding="utf-8")
    tokens = []
    cursor = 0
    while match := _RUST_TOKEN.search(source, cursor):
        cursor = match.end()
        if match[0] == "/*":
            depth = 1
            for boundary in re.finditer(r"/\*|\*/", source[cursor:]):
                depth += 1 if boundary[0] == "/*" else -1
                if depth == 0:
                    cursor += boundary.end()
                    break
            assert depth == 0, f"unterminated Rust comment in {path}"
        elif match["comment"] is None:
            tokens.append(match[0])
    return tokens


def _rust_imports(tokens):
    return dict(
        imported
        for index, token in enumerate(tokens)
        if token == "use" and index + 1 < len(tokens)
        if tokens[index + 1].isidentifier() or tokens[index + 1] in ("::", "{")
        for imported in _import_paths(tokens[index + 1:tokens.index(";", index + 1)])
    )


def _workspace_packages(root):
    """Use Cargo's member and dependency identities, including inferred members."""
    result = subprocess.run(
        [
            str(CARGO) if CARGO.is_file() else "cargo",
            "metadata", "--locked", "--offline", "--no-deps", "--format-version", "1",
            "--manifest-path", str(root / "Cargo.toml"),
        ],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if result.returncode:
        pytest.fail(f"Cargo could not inspect the workspace: {result.stderr.strip()}")
    metadata = json.loads(result.stdout)
    assert Path(metadata["workspace_root"]).resolve() == root.resolve()
    members = set(metadata["workspace_members"])
    return {
        Path(package["manifest_path"]).resolve(): package
        for package in metadata["packages"]
        if package["id"] in members
    }


def test_w1_01_workspace_zero_pyo3_isolation():
    root_manifest = ROOT / "Cargo.toml"
    manifest = tomllib.loads(root_manifest.read_text(encoding="utf-8"))
    violations = []
    if "workspace" not in manifest:
        violations.append("Cargo.toml has no [workspace]")
    members = _workspace_packages(ROOT)
    root_package = members.get(root_manifest.resolve())
    if root_package is None:
        violations.append("root extension is not a Cargo workspace member")
    for crate, forbidden in (("rstimes-core", ("pyo3", "polars")), ("rstimes-polars", ("pyo3",))):
        path = ROOT / "crates" / crate / "Cargo.toml"
        member = members.get(path.resolve())
        if member is None or member["name"] != crate:
            violations.append(f"{path.relative_to(ROOT)} is not a workspace member named {crate}")
        if root_package is not None and not any(
            dep["kind"] is None and dep["name"] == crate and dep.get("path")
            and Path(dep["path"]).resolve() == path.parent.resolve()
            for dep in root_package["dependencies"]
        ):
            violations.append(f"root extension has no normal path dependency on {crate}")
        if member is None:
            continue
        dependencies = {dep["name"].replace("_", "-") for dep in member["dependencies"]}
        for name in sorted(dependencies):
            if any(name == prefix or name.startswith(prefix + "-") for prefix in forbidden):
                violations.append(f"{path.relative_to(ROOT)} depends on {name}")

    lib = " ".join(token for token in _rust_tokens(ROOT / "rust/lib.rs") if '"' not in token)
    unsafe_allow = r"\ballow\s*\([^)]*\bunsafe_op_in_unsafe_fn\b"
    crate_attributes = re.match(r"\s*(?:#\s*!\s*\[[^\]]+\]\s*)*", lib)[0]
    if re.search(unsafe_allow, crate_attributes):
        violations.append("rust/lib.rs allows unsafe_op_in_unsafe_fn for the entire crate")
    attributes = re.search(
        r"((?:#\s*\[[^\]]+\]\s*)+)(?:pub(?:\s*\([^)]*\))?\s+)?mod\s+pldt\s*[;{]",
        lib,
    )
    if attributes and re.search(unsafe_allow, attributes[1]):
        violations.append("rust/lib.rs allows unsafe_op_in_unsafe_fn for all of mod pldt")

    polars_sources = sorted((ROOT / "crates/rstimes-polars/src").rglob("*.rs"))
    if not polars_sources:
        violations.append("crates/rstimes-polars/src has no Rust source files")
    # The old tree may retain plugin macro shims. A shim may register a
    # function but must not attach Python or use Python-facing error/epoch code.
    old_sources = sorted((ROOT / "rust/pldt").rglob("*.rs"))
    old_module = ROOT / "rust/pldt.rs"
    if old_module.is_file():
        old_sources.append(old_module)
    for path in (*polars_sources, *old_sources):
        tokens = _rust_tokens(path)
        code = " ".join(token for token in tokens if '"' not in token)
        python_names = {"Python"} | {
            alias for alias, source in _rust_imports(tokens).items()
            if source[0] == "pyo3" and source[-1] == "Python"
        }
        python_type = "|".join(map(re.escape, sorted(python_names)))
        for pattern, label in (
            (rf"\b(?:{python_type})(?:\s*>)?\s*::\s*attach\b", "Python::attach"),
            (r"\berror_context\b", "error_context"),
            (r"\bnative_datetime_ticks\b", "epoch::native_datetime_ticks"),
        ):
            if re.search(pattern, code):
                violations.append(f"{path.relative_to(ROOT)} uses {label}")
    assert not violations, "\n".join(violations)


@pytest.mark.parametrize("entry", ["numpy-check", "eager-diff", "lazy-diff"])
def test_w1_01_expr_diff_wide_numpy_overflow_no_python_attach(entry):
    target = np.array([np.iinfo(np.int64).max], dtype="datetime64[1000000Y]")
    source = pl.Series("event", [0], dtype=pl.Datetime("us"))
    overflow = r"(?i)(?:overflow|capacity|out of range|too (?:large|wide))"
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
        monitoring = sys.monitoring
        for tool_id in range(5, -1, -1):
            try:
                monitoring.use_tool_id(tool_id, "rstimes lazy diff guard")
            except ValueError:  # Another tool owns this interpreter-wide slot.
                continue
            break
        else:
            pytest.fail("sys.monitoring has no free tool ID")
        own_error_code = _own_error.__code__
        python_entries = []

        def on_start(code, _offset):
            if code is own_error_code:
                python_entries.append(code.co_name)

        try:
            start = monitoring.events.PY_START
            monitoring.register_callback(tool_id, start, on_start)
            monitoring.set_local_events(tool_id, own_error_code, start)
            with pytest.raises(pl.exceptions.ComputeError, match=overflow):
                query.collect()
        finally:
            monitoring.set_local_events(tool_id, own_error_code, 0)
            monitoring.register_callback(tool_id, monitoring.events.PY_START, None)
            monitoring.free_tool_id(tool_id)
        assert not python_entries, f"lazy diff collect entered Python: {python_entries}"


@pytest.mark.parametrize("entry", ["eager", "expr"])
@pytest.mark.parametrize("editing", [False, True], ids=["shared-read", "active-edit"])
def test_w1_02_nogil_configs_concurrent_edit_strptime(entry, editing):
    free_threaded = _native._free_threaded_build()
    assert sys._is_gil_enabled() is not free_threaded
    cfg = Configs()
    cfg.add_month("harvest", 2)
    source = pl.Series("text", ["14 harvest 2024"], dtype=pl.String)
    fmt = "%d %b %Y"
    expected = [datetime(2024, 2, 14)]

    def prepare():
        if entry == "eager":
            return Pldt.strptime(source, fmt, cfg=cfg)
        return pl.col("text").pldt.strptime(fmt, cfg=cfg)

    def parse():
        prepared = prepare()
        if entry == "eager":
            return prepared.to_list()
        return pl.LazyFrame({"text": source}).select(prepared).collect()["text"].to_list()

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
        editor = pool.submit(cfg.add_month, "harvest", BlockingMonth())
        try:
            assert entered.wait(timeout=10), "Configs edit never reached its __index__ callback"
            if free_threaded:
                with pytest.raises(RuntimeError, match=r"(?i)Configs.*(?:edit|overlap|conflict)"):
                    prepare()
            else:
                reference = Pydt.strptime("14 harvest 2024", fmt, cfg=cfg)
                assert parse() == [reference] == expected
            assert not editor.done(), "Configs edit ended before the strptime check"
        finally:
            release.set()
            assert editor.result(timeout=10) is True
            assert cfg.month["harvest"] == 3
            assert parse() == [datetime(2024, 3, 14)]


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
    format_error = r"(?i)(?:invalid prepared format|(?:unknown|unsupported|invalid).*(?:directive|field))"
    try:
        schema = invalid.collect_schema()
    except pl.exceptions.PolarsError as error:
        schema_error = str(error)
    else:
        schema_error = None

    with pytest.raises(pl.exceptions.PolarsError, match=format_error):
        invalid.collect()
    if schema_error is None:
        assert schema["text"] == pl.Datetime("us")
    else:
        assert re.search(format_error, schema_error), schema_error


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


def _split_rust(tokens, separator, grouping="([{"):
    """Split at separators outside nested groups."""
    closing = grouping.translate(str.maketrans("([{", ")]}"))
    depth = start = 0
    for index, token in enumerate(tokens):
        if len(token) == 1 and token in grouping:
            depth += 1
        elif len(token) == 1 and token in closing:
            depth -= 1
        elif token == separator and depth == 0:
            yield tokens[start:index]
            start = index + 1
    yield tokens[start:]


def _import_paths(tokens, prefix=()):
    if not tokens:
        return
    if tokens[0] == "{":
        for branch in _split_rust(tokens[1:-1], ","):
            yield from _import_paths(branch, prefix)
    elif tokens[0] == "::":
        yield from _import_paths(tokens[1:], prefix)
    elif tokens[1:2] == ["::"]:
        yield from _import_paths(tokens[2:], (*prefix, tokens[0]))
    elif tokens == ["*"] and prefix == ("std", "process"):
        yield "Command", (*prefix, "Command")
    else:
        path = prefix if tokens[0] == "self" else (*prefix, tokens[0])
        if path and tokens[0] != "*":
            yield tokens[-1] if tokens[1:2] == ["as"] else path[-1], path


def _rust_call_args(tokens, opening):
    depth = 1
    for index in range(opening + 1, len(tokens)):
        if tokens[index] == "(":
            depth += 1
        elif tokens[index] == ")":
            depth -= 1
            if depth == 0:
                args = list(_split_rust(tokens[opening + 1:index], ","))
                if not args[-1]:
                    args.pop()
                return args, index + 1
    raise AssertionError("unbalanced Rust call")


def _build_subprocesses(tokens):
    """Tie process checks to std::process::Command and its local arguments."""
    imports = {"process": ("std", "process"), "fs": ("std", "fs"), **_rust_imports(tokens)}

    def resolve_path(path):
        seen = set()
        while path[0] in imports and path[0] not in seen:
            seen.add(path[0])
            path = (*imports[path[0]], *path[1:])
        return path

    def calls(statement, path):
        for opening, token in enumerate(statement):
            if token != "(" or opening == 0:
                continue
            start = opening - 1
            if not statement[start].isidentifier():
                continue
            while start >= 2 and statement[start - 1] == "::" and statement[start - 2].isidentifier():
                start -= 2
            if resolve_path(tuple(statement[start:opening:2])) == path:
                yield _rust_call_args(statement, opening)

    def chained_calls(statement, index):
        while statement[index:index + 1] == ["."] and statement[index + 2:index + 3] == ["("]:
            method = statement[index + 1]
            args, index = _rust_call_args(statement, index + 2)
            yield method, args

    bindings = {}
    commands = {}
    process_outputs = set()
    python_name = re.compile(r"(?:pythonw?|pypy)(?:\d+(?:\.\d+)*)?t?(?:\.exe)?", re.I)

    def expands(expression):
        # Resolve aliases as each value is bound, so expansion is finite.
        return [value for token in expression for value in bindings.get(token, (token,))]

    def literals(expression):
        return [
            token[token.index('"') + 1:token.rindex('"')]
            for token in expands(expression)
            if token.count('"') >= 2
        ]

    def artifact(paths):
        return any(
            re.fullmatch(r"(?:python_)?unicode_(?:letters|bits|tables|data)\.rs", Path(path).name)
            for path in paths
        )

    def launch_target(names, arguments):
        if "env" in names:
            # Ignore leading env settings and options that don't take a value.
            remaining = iter(arguments)
            for argument in remaining:
                if argument in ("-u", "--unset", "-C", "--chdir"):
                    next(remaining, None)
                    continue
                if not argument.startswith("-") and "=" not in argument:
                    return argument
        if names.intersection({"sh", "bash", "zsh"}):
            for flag, command in zip(arguments, arguments[1:]):
                if not re.fullmatch(r"-[a-z]*c[a-z]*", flag):
                    continue
                try:
                    words = shlex.split(command)
                except ValueError:
                    return None
                if words[:1] == ["exec"]:
                    words = words[1:]
                return words[0] if words else None
        return None

    def inspect_command(program, methods):
        executable = literals(program)
        names = {Path(path).name for path in executable}
        source = expands(program)
        pyo3_interpreter = "pyo3_build_config" in source and "executable" in source
        if any(python_name.fullmatch(name) for name in names) or names.intersection(
            {"PYO3_PYTHON", "PYTHON", "PYTHON_EXECUTABLE"}
        ) or pyo3_interpreter:
            yield f"Python executable {' '.join(program)}"
        arguments = [
            value for method, args in methods if method in ("arg", "args")
            for arg in args for value in literals(arg)
        ]
        if artifact(arguments):
            yield "Unicode table destination passed to an external command"
        launched = launch_target(names, arguments)
        if launched is not None and python_name.fullmatch(Path(launched).name):
            yield f"Python executable through a launcher: {launched}"

    for statement in _split_rust(tokens, ";", grouping="(["):
        if "type" in statement and "=" in statement:
            alias = statement.index("type") + 1
            assignment = statement.index("=")
            source = statement[assignment + 1:]
            if alias + 1 == assignment and source and all(
                token == "::" or token.isidentifier() for token in source
            ):
                imports[statement[alias]] = tuple(token for token in source if token != "::")
        binding = None
        for index, token in enumerate(statement[:-1]):
            if token not in ("let", "const", "static"):
                continue
            declaration = index + (2 if statement[index + 1] == "mut" else 1)
            if declaration < len(statement) and statement[declaration].isidentifier() and (
                "=" in statement[declaration + 1:]
            ):
                binding = statement[declaration]
                break
        constructors = [
            (args[0], list(chained_calls(statement, after_args)))
            for args, after_args in calls(statement, ("std", "process", "Command", "new"))
            if args
        ]
        bound_calls = [
            (name, list(chained_calls(statement, index + 1)))
            for index, name in enumerate(statement)
            if name in commands and statement[index + 1:index + 2] == ["."]
        ]
        for name, methods in bound_calls:
            program, previous = commands[name]
            previous.extend(methods)
            yield from inspect_command(program, previous)
            if binding and any(method == "output" for method, _ in methods):
                process_outputs.add(binding)
        for program, methods in constructors:
            yield from inspect_command(program, methods)
            if binding and any(method == "output" for method, _ in methods):
                process_outputs.add(binding)
        for args, _ in calls(statement, ("std", "fs", "write")):
            if len(args) != 2 or not artifact(literals(args[0])):
                continue
            contents = expands(args[1])
            if any(
                output in process_outputs and contents[index + 1:index + 3] == [".", "stdout"]
                for index, output in enumerate(contents)
            ):
                yield "external command stdout written to a Unicode table"
        if binding:
            if binding in process_outputs:
                bindings.pop(binding, None)
            else:
                bindings[binding] = expands(statement[statement.index("=", declaration) + 1:])
            if constructors and not any(
                method in ("output", "status", "spawn") for method, _ in constructors[0][1]
            ):
                commands[binding] = constructors[0]


def test_handrolled_build_rs_no_python_subprocess():
    build = ROOT / "build.rs"
    if not build.is_file():
        return
    violations = list(dict.fromkeys(_build_subprocesses(_rust_tokens(build))))
    assert not violations, "build.rs launches external Python or a Unicode generator: " + "; ".join(violations)
