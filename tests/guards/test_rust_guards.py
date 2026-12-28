"""Explicit Wave 1 acceptance guards for the installed rsTimes build."""

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
from threading import Barrier, Event
import tomllib
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import numpy as np
import polars as pl
from polars.plugins import register_plugin_function
import pytest

from rstimes import Configs, Pddt, Pldt, Pydt, _native
from rstimes.errors import _own_error
from rstimes._pldt import _PLUGIN_PATH

pytestmark = [pytest.mark.pandas, pytest.mark.polars]


ROOT = Path(__file__).resolve().parents[2]
_ISOLATED_CRATES = {"rstimes-core": ("pyo3", "polars"), "rstimes-polars": ("pyo3",)}

_RUST_TOKEN = re.compile(
    r'(?P<comment>//[^\n]*|/\*)|(?:[bc]?r(?P<hashes>\#*)".*?"(?P=hashes))'
    r"""|[bc]?"(?:\\.|[^"\\])*"|b?'(?:\\.|[^'\\\n])'|(?:r\#)?[A-Za-z_]\w*|::|\S""",
    re.S,
)


class _ExternToken(str):
    """Keep source positions for FFI diagnostics through test-module filtering."""

    line: int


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
        elif match[0] == "extern":
            token = _ExternToken(match[0])
            token.line = source.count("\n", 0, match.start()) + 1
            tokens.append(token)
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


def _strict_cargo_workspace():
    """Keep the installed-wheel guard independent of host tools by default."""
    return os.environ.get("RSTIMES_VERIFY_CARGO_WORKSPACE", "").strip().lower() in ("1", "true", "yes")


def _cargo_executable(root):
    locked = root / ".local/toolchains/rust-1.99.0/bin/cargo"
    return str(locked) if locked.is_file() else shutil.which("cargo")


def _workspace_directories(root, patterns, *, members=False):
    paths = set()
    for pattern in patterns:
        if any(char in pattern for char in "*?["):
            paths.update(
                directory.resolve() for directory in root.glob(pattern)
                if directory.is_dir() and (not members or (directory / "Cargo.toml").is_file())
            )
        else:
            paths.add((root / pattern).resolve())
    return paths


def _manifest_dependencies(manifest, directory, root, inherited):
    tables = [manifest, *manifest.get("target", {}).values()]
    kinds = ((None, "dependencies"), ("dev", "dev-dependencies"), ("build", "build-dependencies"))
    for table in tables:
        for kind, key in kinds:
            for alias, spec in table.get(key, {}).items():
                options = {} if isinstance(spec, str) else spec
                features = options.get("features", [])
                origin = directory
                if options.get("workspace") is True:
                    spec = inherited[alias]
                    options = {} if isinstance(spec, str) else spec
                    features = [*options.get("features", []), *features]
                    origin = root
                path = options.get("path")
                yield {
                    "name": options.get("package", alias),
                    "kind": kind,
                    "path": str((origin / path).resolve()) if path is not None else None,
                    "features": features,
                }


def _workspace_packages_from_manifests(root):
    """Discover explicit members and follow in-workspace local path dependencies."""
    root = root.resolve()
    root_path = root / "Cargo.toml"
    root_manifest = tomllib.loads(root_path.read_text(encoding="utf-8"))
    workspace = root_manifest.get("workspace", {})
    inherited = workspace.get("dependencies", {})
    excluded = _workspace_directories(root, workspace.get("exclude", []))

    def is_excluded(directory):
        return any(directory.is_relative_to(parent) for parent in excluded)

    explicit = {
        directory / "Cargo.toml"
        for directory in _workspace_directories(root, workspace.get("members", []), members=True)
        if not is_excluded(directory)
    }
    pending = {
        path: tomllib.loads(path.read_text(encoding="utf-8"))
        for path in sorted(explicit - {root_path})
    }
    if "package" in root_manifest:
        pending[root_path] = root_manifest

    members = {}
    while pending:
        path, manifest = pending.popitem()
        package = manifest["package"]
        version = package.get("version", "0.0.0")
        if isinstance(version, dict):
            assert version.get("workspace") is True, (path, version)
            version = workspace["package"]["version"]
        dependencies = list(_manifest_dependencies(manifest, path.parent, root, inherited))
        members[path] = {
            "name": package["name"],
            "version": version,
            "dependencies": dependencies,
            "features": manifest.get("features", {}),
        }
        for dependency in dependencies:
            if dependency["path"] is None:
                continue
            target = Path(dependency["path"]) / "Cargo.toml"
            if (not target.is_relative_to(root) or is_excluded(target.parent)
                    or target in members or target in pending):
                continue
            candidate = tomllib.loads(target.read_text(encoding="utf-8"))
            if "workspace" not in candidate:
                pending[target] = candidate
    return members


def _points_into_shared_cache(home, shared_cache):
    home_paths = (Path(os.path.abspath(home)), home.resolve())
    shared_paths = (Path(os.path.abspath(shared_cache)), shared_cache.resolve())
    if any(path.is_relative_to(shared) for path in home_paths for shared in shared_paths):
        return True

    try:
        shared_stat = shared_cache.stat()  # Follow the shared entry to its target.
    except (FileNotFoundError, NotADirectoryError):
        return False

    # Case aliases can name the same directory without matching path components.
    # Walk up through missing components because Cargo can create a new home.
    for path in set(home_paths):
        for ancestor in (path, *path.parents):
            try:
                if os.path.samestat(ancestor.stat(), shared_stat):
                    return True
            except (FileNotFoundError, NotADirectoryError):
                continue
    return False


def _cargo_output(root, cargo, *args):
    env = os.environ.copy()
    shared_cache = root / ".local/cache/cargo"
    if shared_cache.exists() or shared_cache.is_symlink():
        guidance = "Prepare a private CARGO_HOME with cp -RH as described in docs/development.md."
        cargo_home = env.get("CARGO_HOME")
        if not cargo_home or not cargo_home.strip():
            pytest.fail(f"Strict Cargo verification requires CARGO_HOME in this worktree. {guidance}")
        # Cargo interprets relative paths from the subprocess cwd.
        if _points_into_shared_cache(root / cargo_home, shared_cache):
            pytest.fail(f"CARGO_HOME {cargo_home!r} points into the shared Cargo cache. {guidance}")
    result = subprocess.run(
        [cargo, *args, "--manifest-path", str(root / "Cargo.toml")],
        cwd=root,
        env=env,
        capture_output=True,
        text=True, encoding="utf-8",
        timeout=30,
    )
    if result.returncode:
        pytest.fail(f"cargo {' '.join(args)} failed ({result.returncode}): {result.stderr.strip()}")
    return result.stdout


@pytest.mark.parametrize(("linked", "home"), [
    (False, None),
    (False, ""),
    (False, "   "),
    (False, "\t\n"),
    (False, ".local/cache/./cargo"),
    (False, ".local/cache/cargo/"),
    (False, ".local/cache/cargo/registry"),
    (True, ".local/cache/cargo"),
    (True, "../shared-cargo"),
    (True, "../shared-cargo/registry"),
    (True, "../cargo-alias"),
    (True, "../cargo-alias-2/registry/new/nested/"),
])
def test_cargo_rejects_shared_cache_before_launch(tmp_path, monkeypatch, linked, home):
    root = tmp_path / "project"
    shared_cache = root / ".local/cache/cargo"
    shared_cache.parent.mkdir(parents=True)
    if linked:
        target = tmp_path / "shared-cargo"
        target.mkdir()
        (target / "registry").mkdir()
        shared_cache.symlink_to(target, target_is_directory=True)
        alias = tmp_path / "cargo-alias"
        alias.symlink_to(target, target_is_directory=True)
        (tmp_path / "cargo-alias-2").symlink_to(alias, target_is_directory=True)
    else:
        shared_cache.mkdir()

    if home is None:
        monkeypatch.delenv("CARGO_HOME", raising=False)
    else:
        monkeypatch.setenv("CARGO_HOME", home)
    run = Mock(return_value=subprocess.CompletedProcess([], 0, stdout="metadata"))
    monkeypatch.setattr(subprocess, "run", run)

    with pytest.raises(pytest.fail.Exception, match=r"private CARGO_HOME.*cp -RH.*docs/development\.md"):
        _cargo_output(root, "cargo", "metadata")
    run.assert_not_called()


@pytest.mark.parametrize(("linked", "home"), [
    (True, "../SHARED-CARGO"),
    (True, "{base}/SHARED-CARGO/"),
    (True, "../SHARED-CARGO/registry"),
    (True, "../SHARED-CARGO/registry/new/nested/"),
    (True, "../cased-target-link"),
    (False, ".LOCAL/CACHE/CARGO/"),
    (False, ".LOCAL/CACHE/CARGO/new/nested/"),
])
def test_cargo_home_case_aliases_follow_filesystem_identity(tmp_path, monkeypatch, linked, home):
    root = tmp_path / "project"
    shared_cache = root / ".local/cache/cargo"
    shared_cache.parent.mkdir(parents=True)
    if linked:
        target = tmp_path / "shared-cargo"
        cased_target = tmp_path / "SHARED-CARGO"
        shared_cache.symlink_to(target, target_is_directory=True)
        (tmp_path / "cased-target-link").symlink_to(cased_target, target_is_directory=True)
    else:
        target = shared_cache
        cased_target = root / ".LOCAL/CACHE/CARGO"
    (target / "registry").mkdir(parents=True)
    # On case-sensitive filesystems the second spelling is an independent home.
    (cased_target / "registry").mkdir(parents=True, exist_ok=True)
    cargo_home = home.format(base=tmp_path)
    monkeypatch.setenv("CARGO_HOME", cargo_home)
    run = Mock(return_value=subprocess.CompletedProcess([], 0, stdout="metadata"))
    monkeypatch.setattr(subprocess, "run", run)

    if cased_target.samefile(target):
        with pytest.raises(pytest.fail.Exception, match=r"shared Cargo cache.*cp -RH.*docs/development\.md"):
            _cargo_output(root, "cargo", "metadata")
        run.assert_not_called()
    else:
        assert _cargo_output(root, "cargo", "metadata") == "metadata"
        run.assert_called_once()
        assert run.call_args.kwargs["env"]["CARGO_HOME"] == cargo_home


@pytest.mark.parametrize("home", [None, "{base}/private-cargo", "../my cargo", " private cargo "])
def test_cargo_allows_private_or_standard_home(tmp_path, monkeypatch, home):
    root = tmp_path / "project"
    root.mkdir()
    if home is None:
        cargo_home = None
        monkeypatch.delenv("CARGO_HOME", raising=False)
    else:
        cargo_home = home.format(base=tmp_path)
        shared_cache = root / ".local/cache/cargo"
        shared_cache.mkdir(parents=True)
        shutil.copytree(shared_cache, root / cargo_home)
        monkeypatch.setenv("CARGO_HOME", cargo_home)
    run = Mock(return_value=subprocess.CompletedProcess([], 0, stdout="metadata"))
    monkeypatch.setattr(subprocess, "run", run)

    assert _cargo_output(root, "cargo", "metadata") == "metadata"
    run.assert_called_once()
    assert run.call_args.kwargs["cwd"] == root
    assert run.call_args.kwargs["env"].get("CARGO_HOME") == cargo_home


def test_default_workspace_guard_runs_no_subprocess(tmp_path, monkeypatch):
    monkeypatch.delenv("RSTIMES_VERIFY_CARGO_WORKSPACE", raising=False)
    run = Mock()
    monkeypatch.setattr(subprocess, "run", run)

    assert _verify_cargo_workspace(tmp_path, {}) == []
    run.assert_not_called()


def _workspace_packages_via_cargo(root, cargo):
    """Read Cargo's member and dependency identities on hosts with Cargo."""
    metadata = json.loads(_cargo_output(
        root, cargo, "metadata", "--locked", "--offline", "--no-deps", "--format-version", "1",
    ))
    assert Path(metadata["workspace_root"]).resolve() == root.resolve()
    members = set(metadata["workspace_members"])
    return {
        Path(package["manifest_path"]).resolve(): package
        for package in metadata["packages"]
        if package["id"] in members
    }


def _workspace_signature(members):
    return {
        manifest: (
            package["name"],
            {
                (dep["name"].replace("_", "-"), dep["kind"],
                 Path(path).resolve() if (path := dep.get("path")) is not None else None)
                for dep in package["dependencies"]
            },
        )
        for manifest, package in members.items()
    }


def _verify_cargo_workspace(root, members):
    """Cross-check the manifests and resolved trees only in explicit strict mode."""
    if not _strict_cargo_workspace():
        return []
    cargo = _cargo_executable(root)
    if cargo is None:
        pytest.fail("RSTIMES_VERIFY_CARGO_WORKSPACE requires Cargo, but no executable was found")
    actual = _workspace_signature(_workspace_packages_via_cargo(root, cargo))
    expected = _workspace_signature(members)
    assert actual.keys() == expected.keys(), (
        f"workspace membership differs: Cargo only {actual.keys() - expected.keys()}, "
        f"manifests only {expected.keys() - actual.keys()}"
    )
    for manifest in expected:
        assert actual[manifest] == expected[manifest], (
            f"workspace package differs for {manifest}: "
            f"Cargo {actual[manifest]}, manifests {expected[manifest]}"
        )
    return _cargo_tree_violations(root, cargo)


def _forbidden_dependency(name, prefixes):
    return name.replace("_", "-").startswith(prefixes)


def _python_features(features):
    forbidden = set()
    for feature in features:
        parts = (part.removeprefix("dep:").rstrip("?") for part in feature.split("/"))
        if any(part == "python" or _forbidden_dependency(part, ("pyo3",)) for part in parts):
            forbidden.add(feature)
    return forbidden


def _cargo_tree_violations(root, cargo):
    violations = []
    for crate, forbidden in _ISOLATED_CRATES.items():
        tree = _cargo_output(
            root, cargo, "tree", "-p", crate, "--locked", "--offline", "--target", "all",
            "--prefix", "none", "--format", "{p}",
        )
        names = {line.split()[0] for line in tree.splitlines() if line.strip()}
        for name in sorted(names):
            if _forbidden_dependency(name, forbidden):
                violations.append(f"cargo tree for {crate} includes {name}")
    return violations


def _workspace_lock_violations(root, members):
    """Check local identities and walk lock edges attributable to each crate."""
    path = root / "Cargo.lock"
    if not path.is_file():
        return ["Cargo.lock is missing"]
    entries = tomllib.loads(path.read_text(encoding="utf-8")).get("package", [])
    graph = {}
    by_name = defaultdict(list)
    violations = []
    for entry in entries:
        identity = entry["name"], entry["version"], entry.get("source")
        if identity in graph:
            violations.append(f"Cargo.lock has duplicate package {identity}")
            continue
        graph[identity] = entry.get("dependencies", [])
        by_name[identity[0]].append(identity)

    local = {(member["name"], member["version"], None) for member in members.values()}
    for identity in sorted(local):
        if identity not in graph:
            violations.append(f"Cargo.lock has no local package {identity[0]} {identity[1]}")

    reference = re.compile(r"([^\s]+)(?: ([^\s]+)(?: \((.+)\))?)?")
    for member in members.values():
        name = member["name"]
        forbidden = _ISOLATED_CRATES.get(name)
        identity = name, member["version"], None
        if forbidden is None or identity not in graph:
            continue
        pending: list[tuple[tuple[str, str, str | None], tuple[str, ...]]] = [(identity, (name,))]
        visited = {identity}
        while pending:
            package, chain = pending.pop()
            for dependency in graph[package]:
                match = reference.fullmatch(dependency)
                if match is None:
                    violations.append(f"Cargo.lock has an invalid dependency {dependency!r} in {package[0]}")
                    continue
                dep_name, version, source = match.groups()
                candidates = [
                    candidate for candidate in by_name[dep_name]
                    if (version is None or candidate[1] == version)
                    and (source is None or candidate[2] == source)
                ]
                if len(candidates) != 1:
                    violations.append(f"Cargo.lock cannot resolve {dependency!r} for {' -> '.join(chain)}")
                    continue
                target = candidates[0]
                if target in visited:
                    continue
                visited.add(target)
                trace = (*chain, dep_name)
                if _forbidden_dependency(dep_name, forbidden):
                    violations.append(f"Cargo.lock forbidden dependency: {' -> '.join(trace)}")
                # Cargo.lock unifies the Polars registry features of the Python
                # adapter and the native crate. Only the isolated Cargo tree
                # can attribute that part of the graph to rstimes-polars.
                if name == "rstimes-core" or target in local:
                    pending.append((target, trace))
    return violations


def _rust_groups(tokens):
    """Map Rust delimiters outside comments and literals to their closing indices."""
    stack = []
    groups = {}
    for index, token in enumerate(tokens):
        if token in ("(", "[", "{"):
            stack.append(index)
        elif token in (")", "]", "}"):
            opening = stack.pop()
            assert (tokens[opening], token) in (("(", ")"), ("[", "]"), ("{", "}"))
            groups[opening] = index
    assert not stack, "unbalanced Rust delimiters"
    return groups


def _production_tokens(tokens):
    """Exclude only inline modules compiled exclusively for Rust unit tests."""
    groups = _rust_groups(tokens)
    index = 0
    while index < len(tokens):
        if (tokens[index:index + 8] == ["#", "[", "cfg", "(", "test", ")", "]", "mod"]
                and tokens[index + 9:index + 10] == ["{"]):
            index = groups[index + 9] + 1
        else:
            yield tokens[index]
            index += 1


def test_attach_isolation_keeps_production_code_around_test_modules(tmp_path):
    source = tmp_path / "lib.rs"
    source.write_text("""
        fn before() { Python::attach(first); }
        #[cfg(test)] mod example { fn probe() { Python::attach(test_only); } }
        #[cfg(not(test))] mod adapter { fn after() { Python::attach(last); } }
    """, encoding="utf-8")
    tokens = list(_production_tokens(_rust_tokens(source)))
    assert "test_only" not in tokens
    assert {"first", "last"}.issubset(tokens)
    assert tokens.count("attach") == 2


def _rust_module_functions(tokens):
    """Yield free functions grouped by their file or inline mod."""
    groups = _rust_groups(tokens)

    def read_module(start, stop, scope):
        attributes = []
        functions = defaultdict(list)
        index = start
        while index < stop:
            token = tokens[index]
            if token == "#" and tokens[index + 1:index + 2] == ["["]:
                close = groups[index + 1]
                attributes.append(tokens[index + 2:close])
                index = close + 1
                continue
            if token == "mod" and tokens[index + 2:index + 3] == ["{"]:
                close = groups[index + 2]
                yield from read_module(index + 3, close, (*scope, tokens[index + 1]))
                attributes = []
                index = close + 1
                continue
            if token == "fn" and tokens[index + 1].isidentifier():
                end = index + 2
                while tokens[end] not in ("{", ";"):
                    end = groups.get(end, end) + 1
                if tokens[end] == "{":
                    close = groups[end]
                    functions[tokens[index + 1]].append((attributes, tokens[end + 1:close]))
                    end = close
                attributes = []
                index = end + 1
                continue
            if token in (";", "{"):
                attributes = []
            index = groups.get(index, index) + 1
        yield scope, functions

    yield from read_module(0, len(tokens), ())


def _ffi_definitions(tokens):
    """Include macro templates and local items, but skip bare function pointer types."""
    groups = _rust_groups(tokens)
    modules = [
        (i + 2, groups[i + 2], tokens[i + 1])
        for i, token in enumerate(tokens)
        if token == "mod" and tokens[i + 2:i + 3] == ["{"]
    ]
    for i, token in enumerate(tokens):
        if token != "extern" or tokens[i + 1:i + 3] != ['"C"', "fn"]:
            continue
        start = i + 3
        if tokens[start] == "(":
            continue
        end = start + 2 if tokens[start] == "$" else start + 1
        name = "".join(tokens[start:end])
        while tokens[end] not in ("{", ";"):
            end = groups.get(end, end) + 1
        if tokens[end] == "{":
            scope = tuple(module for left, right, module in modules if left < i < right)
            yield token.line, name, scope, tokens[end + 1:groups[end]]


def _unwind_calls(body):
    for i, token in enumerate(body):
        if token == "catch_unwind" and body[i + 1:i + 2] == ["("]:
            args, _ = _rust_call_args(body, i + 1)
            yield from args


def _drops_owner(argument):
    """Inspect the closure passed directly or through AssertUnwindSafe."""
    if "AssertUnwindSafe" in argument:
        opening = argument.index("AssertUnwindSafe") + 1
        if _rust_groups(argument).get(opening) != len(argument) - 1:
            return False
        argument = argument[opening + 1:-1]
    if argument[:1] == ["move"]:
        argument = argument[1:]
    if argument[:2] != ["|", "|"]:
        return False
    body = argument[2:]
    if body[:1] == ["{"]:
        body = body[1:_rust_groups(body)[0]]
    return any(body[i:i + 4] == ["drop", "(", "owner", ")"] for i in range(len(body)))


def _guarded_helper(body, functions, hops):
    if not hops:
        return False
    if hops == 1:
        # A second hop must wrap the whole operation. A catch in an error
        # recovery arm cannot protect the computation that precedes it.
        statements = [part for part in _split_rust(body, ";") if part]
        if len(statements) == 2:
            setup = statements[0]
            if setup[:1] == ["let"] and setup[2:] == [
                "=", "unsafe", "{", "Python", "::", "assume_attached", "(", ")", "}",
            ]:
                statements = statements[1:]
        if len(statements) != 1:
            return False
        body = statements[0]
        if body[0] == "return":
            body = body[1:]
    for i, name in enumerate(body):
        if name not in functions or (i and body[i - 1] in (".", "::")):
            continue
        opening = i + 1
        if body[opening:opening + 2] == ["::", "<"]:
            opening = body.index(">", opening) + 1
        if body[opening:opening + 1] != ["("]:
            continue
        if hops == 1:
            if i != 0 or _rust_groups(body)[opening] != len(body) - 1:
                continue
            # Eager arguments execute before the guard. Only forward values
            # or defer computation in a closure.
            args, _ = _rust_call_args(body, opening)
            if any(len(arg) > 1 and arg[0] not in ("|", "move") for arg in args):
                continue
        for _, helper in functions[name]:
            if any(_unwind_calls(helper)) or _guarded_helper(helper, functions, hops - 1):
                return True
    return False


def _ffi_violations(path):
    tokens = list(_production_tokens(_rust_tokens(path)))
    if "extern" not in tokens:
        return []
    modules = dict(_rust_module_functions(tokens))
    violations = []
    for line, name, scope, body in _ffi_definitions(tokens):
        catches = list(_unwind_calls(body))
        if path.parts[-2:] == ("pldt", "export.rs") and name == "release_capsule":
            protected = any(_drops_owner(arg) for arg in catches)
        else:
            trampoline = ["pyo3", "::", "get_trampoline_function", "!", "("]
            protected = (
                body == ["0"] or bool(catches)
                or any(body[i:i + 5] == trampoline for i in range(len(body)))
                or _guarded_helper(body, modules.get(scope, {}), 2)
            )
        if not protected:
            violations.append(f"{path}:{line} {name}")
    return violations


def test_rust_ffi_unwind_boundaries():
    paths = sorted((ROOT / "rust").rglob("*.rs"))
    assert paths
    assert not [error for path in paths for error in _ffi_violations(path)]


def test_ffi_macro_delegation_and_pointer_types(tmp_path):
    path = tmp_path / "lib.rs"
    path.write_text(r'''
        type Callback = unsafe extern "C" fn() -> u32;
        const TEXT: &str = r#"extern "C" fn fake() { panic!() }"#;
        #[cfg(test)] mod tests { extern "C" fn probe() {} }
        fn checked() { std::panic::catch_unwind(|| work()); }
        fn dispatch<const FLAG: bool>() { checked() }
        macro_rules! callback { ($name:ident) => {
            unsafe extern "C" fn $name() { dispatch::<true>() }
        }; }
        extern "C" fn zero() -> i32 { 0 }
        extern "C" fn bind() { pyo3::get_trampoline_function!(fastcall, f); }
    ''', encoding="utf-8")
    definitions = _ffi_definitions(list(_production_tokens(_rust_tokens(path))))
    assert [(line, name) for line, name, _, _ in definitions] == [
        (8, "$name"), (10, "zero"), (11, "bind"),
    ]
    assert not _ffi_violations(path)


@pytest.mark.parametrize(("source", "name"), [
    ('extern "C" fn direct() { /* catch_unwind(work) */ work() }', "direct"),
    ('macro_rules! m { ($name:ident) => { extern "C" fn $name() { work() } }; }', "$name"),
    ('fn helper() { work() } extern "C" fn call() { helper() }', "call"),
    ('fn helper() { catch_unwind(work) } mod inner { extern "C" fn call() { helper() } }', "call"),
    ('fn a() { b() } fn b() { c() } fn c() { catch_unwind(work) } extern "C" fn call() { a() }', "call"),
    ('extern "C" fn noop_init() -> i32 { work(); 0 }', "noop_init"),
    ('extern "C" fn release_capsule() { catch_unwind(|| work()); drop(owner) }', "release_capsule"),
    ('extern "C" fn release_capsule() { catch_unwind(move || { work(); }) }', "release_capsule"),
])
def test_ffi_rejects_unprotected_entries(tmp_path, source, name):
    path = tmp_path / "pldt" / "export.rs"
    path.parent.mkdir()
    path.write_text("\n" + source, encoding="utf-8")
    assert _ffi_violations(path) == [f"{path}:2 {name}"]


@pytest.mark.parametrize("closure", ["|| drop(owner)", "|| { drop(owner); }", "move || { drop(owner); }"])
def test_capsule_catches_owner_release(tmp_path, closure):
    path = tmp_path / "pldt" / "export.rs"
    path.parent.mkdir()
    path.write_text(f"""
        extern "C" fn release_capsule() {{
            std::panic::catch_unwind(std::panic::AssertUnwindSafe({closure}));
        }}
    """, encoding="utf-8")
    assert not _ffi_violations(path)


@pytest.mark.parametrize("operation", [
    "match work() { Ok(value) => value, Err(error) => restore(error) }",
    "let result = work(); if failed(result) { return restore(result); } result",
    "let result = work(); restore(result)",
    "restore(work())",
])
def test_ffi_recovery_does_not_guard_the_main_operation(tmp_path, operation):
    path = tmp_path / "lib.rs"
    path.write_text(f"""extern "C" fn call() -> i32 {{ compute() }}
        fn compute() -> i32 {{ {operation} }}
        fn restore(error: i32) -> i32 {{ catch_unwind(|| handle(error)).unwrap_or(0) }}
    """, encoding="utf-8")
    assert _ffi_violations(path) == [f"{path}:1 call"]


def _deserialize_items(tokens):
    """Bind outer attributes to just the following item, across visibility and generics."""
    groups = _rust_groups(tokens)
    attributes = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if tokens[index:index + 2] == ["#", "["]:
            end = groups[index + 1]
            attributes.append(tokens[index + 2:end])
            index = end + 1
            continue
        if token == "pub":
            index += 1
            if tokens[index] == "(":
                index = groups[index] + 1
            continue
        if token in ("struct", "enum") and any(
            attr[:2] == ["derive", "("] and "Deserialize" in attr for attr in attributes
        ):
            serde = {
                option[0] for attr in attributes if attr[:2] == ["serde", "("]
                for option in _split_rust(attr[2:-1], ",") if len(option) == 1
            }
            name = tokens[index + 1]
            start = index + 2
            depth = 0
            in_where = False
            while depth or tokens[start] not in ("{", ";"):
                if tokens[start] == "where":
                    in_where = True
                elif tokens[start] == "(" and not depth and not in_where:
                    break
                elif tokens[start] == "<":
                    depth += 1
                elif tokens[start] == ">" and tokens[start - 1] != "-":
                    depth -= 1
                start = groups.get(start, start) + 1
            if tokens[start] != ";":
                yield token, name, serde, tokens[start], tokens[start + 1:groups[start]]
        attributes = []
        index += 1


_SCALAR_PAYLOAD = re.compile(
    r"(?:(?:std|core)::(?:primitive::)?)?(?:bool|char|str|[iu](?:8|16|32|64|128|size)|f32|f64)"
    r"|(?:(?:std|alloc)::(?:string::)?)?String"
)


def _payload_violations(paths):
    """Check records directly and resolve transparent and untagged wire wrappers."""
    records = set()
    references = []
    violations = []
    for path in paths:
        tokens = list(_production_tokens(_rust_tokens(path)))
        if "Deserialize" not in tokens:
            continue
        imports = _rust_imports(tokens)
        for kind, name, serde, opening, fields in _deserialize_items(tokens):
            location = f"{path} {name}"
            if kind == "struct" and opening == "{":
                records.add((path.stem, name))
                if "deny_unknown_fields" not in serde:
                    violations.append(location)
                continue
            if kind == "struct" and "transparent" in serde:
                payloads = [fields]
            elif kind == "enum" and "untagged" in serde:
                payloads = []
                for variant in _split_rust(fields, ","):
                    if variant and variant[-1] == ")":
                        for opening, end in _rust_groups(variant).items():
                            if end == len(variant) - 1:
                                payloads.append(variant[opening + 1:end])
            else:
                # Ordinary enums and hand-written byte protocols are not records.
                continue
            for payload in payloads:
                if payload[-1] == ",":
                    payload = payload[:-1]
                if kind == "enum":
                    scalar = "".join(payload).removeprefix("::")
                    if len(payload) == 1 and scalar in imports:
                        scalar = "::".join(imports[scalar])
                    if _SCALAR_PAYLOAD.fullmatch(scalar):
                        continue
                if "<" in payload:
                    payload = payload[:payload.index("<")]
                inner = payload[-1]
                if payload[-2:-1] == ["::"]:
                    target = (payload[-3], inner)
                else:
                    target = imports.get(inner, (path.stem, inner))
                references.append((location, target))
    for location, target in references:
        if target[-2:] not in records:
            violations.append(f"{location} -> {'::'.join(target)}")
    return violations


def test_polars_deserialize_records_deny_unknown_fields():
    paths = []
    for crate in ("rstimes-polars", "rstimes-core"):
        sources = sorted((ROOT / "crates" / crate / "src").rglob("*.rs"))
        assert sources
        paths.extend(sources)
    assert not _payload_violations(paths)


@pytest.mark.parametrize("attribute", [
    "", "// #[serde(deny_unknown_fields)]",
    "#[serde(deny_unknown_fields)] struct Neighbor { value: u8 }",
])
def test_deserialize_requires_own_attribute(tmp_path, attribute):
    path = tmp_path / "wire.rs"
    path.write_text(attribute + """
        #[derive(Clone,
                 serde::Deserialize)]
        #[allow(dead_code)]
        pub(crate) struct BadPayload<T = u8> { value: T }
    """, encoding="utf-8")
    assert _payload_violations([path]) == [f"{path} BadPayload"]


@pytest.mark.parametrize("bounds", ["(T, U): Copy", "T: Copy, U: Copy", "T: Fn(U) -> (U, U)"])
def test_deserialize_where_bounds_are_not_tuple_fields(tmp_path, bounds):
    path = tmp_path / "wire.rs"
    source = f"""
        #[derive(serde::Deserialize, Debug)]
        pub struct BadPayload<T, U> where {bounds}, {{ pub range: (T, U) }}
    """
    path.write_text(source, encoding="utf-8")
    assert _payload_violations([path]) == [f"{path} BadPayload"]
    path.write_text(source.replace("pub struct", "#[serde(deny_unknown_fields)] pub struct"), encoding="utf-8")
    assert not _payload_violations([path])


@pytest.mark.parametrize("missing", ["", "Policies", "First", "Second"])
def test_deserialize_wire_wrappers(tmp_path, missing):
    core = tmp_path / "policies.rs"
    plugin = tmp_path / "plugin.rs"

    def record(name):
        deny = "" if name == missing else "#[serde(deny_unknown_fields)]"
        return f"#[derive(Deserialize)] {deny} pub struct {name} {{ field: u8 }}"

    core.write_text(record("Policies"), encoding="utf-8")
    plugin.write_text("""
        use rstimes_core::zone::policies::Policies as CorePolicies;
        #[derive(Deserialize)] #[serde(transparent)] struct Policies(pub CorePolicies,);
        #[derive(Deserialize)] #[serde(untagged)] enum Options {
            A(First), B(Second), Count(u8), Text(String), Flag(bool), Letter(char),
            Offset(core::primitive::isize), Ratio(std::primitive::f64), Label(alloc::string::String), Empty
        }
        #[derive(Deserialize)] enum Unit { Day, Week }
    """ + record("First") + record("Second"), encoding="utf-8")
    expected = core if missing == "Policies" else plugin
    assert _payload_violations([plugin, core]) == ([f"{expected} {missing}"] if missing else [])


def test_deserialize_rejects_unresolved_wire_records(tmp_path):
    path = tmp_path / "wire.rs"
    path.write_text("""
        #[derive(Deserialize)] #[serde(transparent)] struct Wrapper(Unknown);
        #[derive(Deserialize)] #[serde(untagged)] enum Choice { A(Known), B(Other), C(custom::String) }
        #[derive(Deserialize)] #[serde(deny_unknown_fields)] struct Known { field: u8 }
    """, encoding="utf-8")
    assert _payload_violations([path]) == [
        f"{path} Wrapper -> wire::Unknown", f"{path} Choice -> wire::Other",
        f"{path} Choice -> custom::String",
    ]


def _polars_attributes(attribute, macro_names):
    opening = attribute.index("(") if "(" in attribute else len(attribute)
    path = attribute[:opening]
    if path and path[-1] in macro_names:
        yield attribute[opening + 1:-1]
    elif path == ["cfg_attr"]:
        options = list(_split_rust(attribute[opening + 1:-1], ","))
        for attribute in options[1:]:
            yield from _polars_attributes(attribute, macro_names)


def _python_boundary_uses(tokens, imports):
    code = " ".join(token for token in tokens if '"' not in token)
    python_names = {"Python"} | {
        alias for alias, source in imports.items()
        if source[0] == "pyo3" and source[-1] == "Python"
    }
    python_type = "|".join(map(re.escape, sorted(python_names)))
    for pattern, label in (
        (rf"\b(?:{python_type})(?:\s*>)?\s*::\s*attach\b", "Python::attach"),
        (r"\berror_context\b", "error_context"),
        (r"\bnative_datetime_ticks\b", "epoch::native_datetime_ticks"),
    ):
        # A module alias or imported function can hide the original call path.
        if label == "Python::attach":
            aliases = {
                alias for alias, source in imports.items()
                if source[-2:] == ("Python", "attach")
            }
        else:
            aliases = {alias for alias, source in imports.items() if label.split("::")[-1] in source}
        if re.search(pattern, code) or aliases.intersection(tokens):
            yield label


def _expr_boundaries(root_tokens):
    """Inspect annotated entries, schema callbacks, and reachable local helpers."""
    modules = defaultdict(list)
    for file, tokens in root_tokens.items():
        imports = _rust_imports(tokens)
        file_module = file.parts[1:-1]
        if file.name not in ("lib.rs", "mod.rs"):
            file_module = (*file_module, file.stem)
        for scope, functions in _rust_module_functions(tokens):
            modules[("crate", *file_module, *scope)].append((file, imports, functions))

    def absolute(path, module):
        if path[0] == "crate":
            return path
        if path[0] == "super":
            return absolute(path[1:], module[:-1])
        return module + (path[1:] if path[0] == "self" else path)

    def helper_calls(body, module, imports, functions):
        for index, token in enumerate(body):
            if body[index + 1:index + 2] != ["("] and body[index + 1:index + 3] != ["::", "<"]:
                continue
            if index and body[index - 1] == ".":
                continue
            start = index
            while start >= 2 and body[start - 1] == "::" and body[start - 2].isidentifier():
                start -= 2
            path = tuple(body[start:index + 1:2])
            if len(path) == 1:
                path = imports.get(token, path)
            target = absolute(path, module)
            if target[:-1] == module and target[-1] in functions:
                yield target[-1]

    def visit_entries(module, file, imports, functions):
        macro_names = {"polars_expr"} | {
            alias for alias, source in imports.items()
            if source[0] == "pyo3_polars" and source[-1] == "polars_expr"
        }
        for name, variants in functions.items():
            entries = (
                (options, body)
                for attributes, body in variants
                for attribute in attributes
                for options in _polars_attributes(attribute, macro_names)
            )
            for options, body in entries:
                # The derive uses identifiers for output_type_func* callbacks.
                schemas = (
                    value for key, equals, value in zip(options, options[1:], options[2:])
                    if key in ("output_type_func", "output_type_func_with_kwargs") and equals == "="
                )
                pending = [(module, file, imports, functions, name, body)]
                for schema in schemas:
                    target = absolute(imports.get(schema, (schema,)), module)
                    schema_module, schema_name = target[:-1], target[-1]
                    for schema_file, schema_imports, schema_functions in modules.get(schema_module, ()):
                        pending.extend(
                            (schema_module, schema_file, schema_imports, schema_functions, schema_name, body)
                            for _, body in schema_functions.get(schema_name, ())
                        )
                visited = set()
                while pending:
                    location, source, source_imports, source_functions, function, body = pending.pop()
                    if id(body) in visited:
                        continue
                    visited.add(id(body))
                    body_imports = {**source_imports, **_rust_imports(body)}
                    yield file, name, source, function, tuple(_python_boundary_uses(body, body_imports))
                    for helper in helper_calls(body, location, body_imports, source_functions):
                        pending.extend(
                            (location, source, source_imports, source_functions, helper, body)
                            for _, body in source_functions[helper]
                        )

    for module, members in modules.items():
        for file, imports, functions in members:
            yield from visit_entries(module, file, imports, functions)


def _python_cfgs(tokens):
    groups = _rust_groups(tokens)
    for index, token in enumerate(tokens):
        token = token.removeprefix("r#")
        if token not in ("cfg", "cfg_attr"):
            continue
        if token == "cfg" and index + 2 in groups and tokens[index + 1] == "!":
            opening = index + 2
        elif index and tokens[index - 1] in ("[", ",") and index + 1 in groups:
            opening = index + 1
        else:
            continue
        condition = next(_split_rust(tokens[opening + 1:groups[opening]], ","))
        for name in condition:
            name = name.removeprefix("r#")
            if name.startswith("Py_"):
                yield name


def _adapter_violations(tokens):
    for index, token in enumerate(tokens):
        token = token.removeprefix("r#")
        if token == "PyListObject":
            yield token
        if token != "get_or_try_init":
            continue
        cursor = index + 1
        if tokens[cursor:cursor + 2] == ["::", "<"]:
            # Skip nested type arguments, ignoring comparisons in const blocks and ->.
            groups = _rust_groups(tokens)
            cursor += 2
            depth = 1
            while cursor < len(tokens) and depth:
                if tokens[cursor] == "<":
                    depth += 1
                elif tokens[cursor] == ">" and tokens[cursor - 1] != "-":
                    depth -= 1
                cursor = groups.get(cursor, cursor) + 1
        if tokens[cursor:cursor + 1] == ["("]:
            yield "get_or_try_init"


def test_rust_boundary_tokens(tmp_path):
    path = tmp_path / "sample.rs"
    path.write_text('''// #[cfg(Py_DEBUG)] PyListObject
        /* cfg!(Py_DEBUG) */ let s = r#"PyListObject get_or_try_init( cfg!(Py_DEBUG)"#;
        // lock.get_or_try_init::<_, PyErr>(f)
        /* lock.get_or_try_init::<Py<PyModule>, PyErr>(f) */
        let text = "get_or_try_init::<_, PyErr>(";
        let raw = r#"get_or_try_init::<Py<PyModule>, PyErr>("#;
        let method = PyOnceLock::get_or_try_init::<_, PyErr>;
        task.run::<Py<PyModule>>(); lock.get_or_try_init_other::<_, PyErr>();
        cfg != other; self.cfg != other.cfg; assert!(cfg != 0); stringify!(cfg!);
        macro_rules! yes { (cfg ! unix) => { true } }
        #[cfg_attr(unix, allow(Py_name))] fn ok() { task.run(); obj.cfg(Py_value); }
    ''', encoding="utf-8")
    tokens = _rust_tokens(path)
    assert not list(_python_cfgs(tokens))
    assert not list(_adapter_violations(tokens))
    path.write_text("""#[cfg(Py_GIL_DISABLED)] #[cfg_attr(not(Py_3_13), inline)]
        fn f() { cfg!(Py_LIMITED_API); lock.get_or_try_init /* gap */ (f); }
        type List = ffi::PyListObject;
    """, encoding="utf-8")
    tokens = _rust_tokens(path)
    assert list(_python_cfgs(tokens)) == ["Py_GIL_DISABLED", "Py_3_13", "Py_LIMITED_API"]
    assert list(_adapter_violations(tokens)) == ["get_or_try_init", "PyListObject"]

    path.write_text("""#[cfg(r#Py_GIL_DISABLED)] #[r#cfg_attr(r#Py_DEBUG, inline)]
        fn f() { cfg!(r#Py_3_15); r#cfg![Py_A]; cfg!{Py_B} ::core::cfg!(Py_C); }
        type List = ::pyo3::ffi::r#PyListObject;
    """, encoding="utf-8")
    tokens = _rust_tokens(path)
    assert list(_python_cfgs(tokens)) == ["Py_GIL_DISABLED", "Py_DEBUG", "Py_3_15", "Py_A", "Py_B", "Py_C"]
    assert list(_adapter_violations(tokens)) == ["PyListObject"]

    for call in (
        "lock.get_or_try_init(py, f)",
        "MODULE.get_or_try_init::<_, PyErr>(py, f)",
        "lock.get_or_try_init /* gap */ ::\n<Py<PyModule>, PyErr> /* gap */ (py, f)",
        "PyOnceLock::get_or_try_init(&MODULE, py, f)",
        "PyOnceLock::get_or_try_init::<_, PyErr>(&MODULE, py, f)",
        "lock.r#get_or_try_init::<fn() -> Result<T, E>, E>(py, f)",
    ):
        path.write_text(call, encoding="utf-8")
        assert list(_adapter_violations(_rust_tokens(path))) == ["get_or_try_init"], call


def _production_json_violations(root, members):
    for path, member in members.items():
        if member["name"] in _ISOLATED_CRATES:
            for dep in member["dependencies"]:
                if dep["kind"] is None and dep["name"] == "serde_json":
                    yield f"{path.relative_to(root).as_posix()} depends on serde_json in production"


@pytest.mark.parametrize("crate", _ISOLATED_CRATES)
def test_isolated_crates_reject_production_serde_json(tmp_path, crate):
    (tmp_path / "Cargo.toml").write_text('[workspace]\nmembers = ["crates/*"]\n', encoding="utf-8")
    manifest = tmp_path / "crates" / crate / "Cargo.toml"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(f'[package]\nname = "{crate}"\n[dev-dependencies]\nserde_json = "=1.0.154"\n', encoding="utf-8")
    assert not list(_production_json_violations(tmp_path, _workspace_packages_from_manifests(tmp_path)))
    with manifest.open("a", encoding="utf-8") as stream:
        stream.write('[dependencies]\nserde_json = "=1.0.154"\n')
    members = _workspace_packages_from_manifests(tmp_path)
    assert list(_production_json_violations(tmp_path, members)) == [
        f"crates/{crate}/Cargo.toml depends on serde_json in production"
    ]


def test_w1_01_workspace_zero_pyo3_isolation():
    root_manifest = ROOT / "Cargo.toml"
    manifest = tomllib.loads(root_manifest.read_text(encoding="utf-8"))
    violations = []
    if "workspace" not in manifest:
        violations.append("Cargo.toml has no [workspace]")
    members = _workspace_packages_from_manifests(ROOT)
    root_package = members.get(root_manifest.resolve())
    if root_package is None:
        violations.append("root extension is not a Cargo workspace member")
    for crate in _ISOLATED_CRATES:
        path = ROOT / "crates" / crate / "Cargo.toml"
        member = members.get(path.resolve())
        if member is None or member["name"] != crate:
            violations.append(f"{path.relative_to(ROOT).as_posix()} is not a workspace member named {crate}")
        if root_package is not None and not any(
            dep["kind"] is None and dep["name"] == crate and dep.get("path")
            and Path(dep["path"]).resolve() == path.parent.resolve()
            for dep in root_package["dependencies"]
        ):
            violations.append(f"root extension has no normal path dependency on {crate}")
    for path, member in members.items():
        if path == root_manifest.resolve():
            continue
        # The root adapter owns PyO3, including when new members are inferred.
        forbidden = _ISOLATED_CRATES.get(member["name"], ("pyo3",))
        relative = path.relative_to(ROOT, walk_up=True)
        for dependency in member["dependencies"]:
            name = dependency["name"]
            if _forbidden_dependency(name, forbidden):
                violations.append(f"{relative} depends on {name}")
            if member["name"] == "rstimes-polars":
                for feature in sorted(_python_features(dependency["features"])):
                    violations.append(f"{relative} enables Python feature {feature} on {name}")
        if member["name"] == "rstimes-polars":
            for key, features in member["features"].items():
                for feature in sorted(_python_features(features)):
                    violations.append(f"{relative} enables Python feature {feature} in [features].{key}")
    violations.extend(_production_json_violations(ROOT, members))
    violations.extend(_workspace_lock_violations(ROOT, members))
    violations.extend(_verify_cargo_workspace(ROOT, members))

    root_tokens = {path.relative_to(ROOT): _rust_tokens(path) for path in sorted((ROOT / "rust").rglob("*.rs"))}
    assert root_tokens, ROOT / "rust"
    unsafe_allow = r"\b(?:allow|expect)\s*\([^)]*\bunsafe_op_in_unsafe_fn\b"
    for name in ("rust/lib.rs", "rust/pldt.rs", "rust/pldt/mod.rs"):
        code = " ".join(token for token in root_tokens.get(Path(name), ()) if '"' not in token)
        inner_attributes = re.match(r"\s*(?:#\s*!\s*\[[^\]]+\]\s*)*", code)[0]
        if re.search(unsafe_allow, inner_attributes):
            scope = "the entire crate" if name == "rust/lib.rs" else "all of mod pldt"
            violations.append(f"{name} suppresses unsafe_op_in_unsafe_fn for {scope}")
    attributes = re.search(
        r"((?:#\s*\[[^\]]+\]\s*)+)(?:pub(?:\s*\([^)]*\))?\s+)?mod\s+pldt\s*[;{]",
        " ".join(root_tokens[Path("rust/lib.rs")]),
    )
    if attributes and re.search(unsafe_allow, attributes[1]):
        violations.append("rust/lib.rs allows unsafe_op_in_unsafe_fn for all of mod pldt")

    for crate in ("rstimes-core", "rstimes-polars"):
        source = Path("crates") / crate / "src"
        tokens = _rust_tokens(ROOT / source / "lib.rs")
        assert "# ! [ forbid ( unsafe_code ) ]" in " ".join(tokens), source
    sources = sorted((ROOT / "crates").rglob("*.rs"))
    assert sources, ROOT / "crates"
    for path in sources:
        tokens = _rust_tokens(path)
        for use in _python_boundary_uses(tokens, _rust_imports(tokens)):
            violations.append(f"{path.relative_to(ROOT).as_posix()} uses {use}")
        violations.extend(f"{path.relative_to(ROOT).as_posix()} uses cfg {name}" for name in _python_cfgs(tokens))

    for path, tokens in root_tokens.items():
        violations.extend(f"{path} uses {name}" for name in _adapter_violations(tokens))
        for forbidden in {"argument_extraction_error", "PyNumber_Float", "has_float"}.intersection(tokens):
            violations.append(f"{path} uses {forbidden}")
        if any("Pldt.pldt." in token for token in tokens):
            violations.append(f"{path} uses the wrong Polars namespace")
        if path == Path("rust/pldt.rs") or path.is_relative_to("rust/pldt"):
            production = list(_production_tokens(tokens))
            for use in _python_boundary_uses(production, _rust_imports(production)):
                if use != "error_context":
                    violations.append(f"{path} uses {use}")
    found_expr = False
    for path, expr, source, function, uses in _expr_boundaries(root_tokens):
        found_expr = True
        location = function if source == path else f"{source}::{function}"
        for use in uses:
            violations.append(f"{path} #[polars_expr] {expr} reaches {location}, which uses {use}")
    if not found_expr:
        violations.append("rust/ has no #[polars_expr] entry functions")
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


def _format_query(text, options):
    frame = pl.LazyFrame({"text": pl.Series("text", text, dtype=pl.String)})

    expr = register_plugin_function(
        plugin_path=_PLUGIN_PATH,
        function_name="pldt_parse",
        args=[pl.col("text")],
        kwargs=options,
        is_elementwise=True,
    )
    return frame.select(expr)


@pytest.mark.parametrize("text", [[], ["2024-01-02"]], ids=["empty-string-column", "matching-row"])
@pytest.mark.parametrize("code", ["K", "\0"], ids=["unknown-directive", "nul-directive"])
def test_w1_03_standalone_expr_format_payload_validation(text, code):
    compiled = _native._strptime_compile("%Y-%m-%d")
    kwargs = {"version": 1, "unit": "us", **_native._pldt_prepare_format(compiled).plugin_kwargs()}

    def query(options):
        return _format_query(text, options)

    payload = kwargs["format"]
    assert isinstance(payload, bytes) and payload.startswith(b"RSTF\x01")
    valid = query(kwargs)
    assert valid.collect_schema()["text"] == pl.Datetime("us")
    assert valid.collect()["text"].to_list() == [datetime(2024, 1, 2)] * len(text)

    # Append a field before the empty vocabulary, keeping the matching prefix.
    count_pos = 10 + 4 * len("%Y-%m-%d")
    assert int.from_bytes(payload[count_pos:count_pos + 4], "little") == 5
    assert payload[-4:] == bytes(4)
    bad = bytearray(payload)
    bad[count_pos:count_pos + 4] = (6).to_bytes(4, "little")
    bad[-4:-4] = bytes([2, ord(code), 0]) + bytes(4)
    invalid_options = {**kwargs, "format": bytes(bad)}
    directive = r"\0" if code == "\0" else code
    format_error = re.escape(f"invalid prepared format: unsupported strptime directive %{directive}")
    for stage in ("collect_schema", "collect"):
        with pytest.raises(pl.exceptions.PolarsError, match=format_error) as error:
            getattr(query(invalid_options), stage)()
        assert "\0" not in str(error.value)
    old = {"steps": [], "label": [], "locale": False, "system_words": {}}
    for malformed in (old, list(payload), json.dumps(old).encode(), b"", payload[:-1], payload + b"x"):
        diagnostic = "invalid prepared format"
        if isinstance(malformed, (dict, list)):
            diagnostic = r"Expr\.pldt\.parse: .*strptime bytes"
        for stage in ("collect_schema", "collect"):
            with pytest.raises(pl.exceptions.PolarsError, match=diagnostic):
                getattr(query({**kwargs, "format": malformed}), stage)()
    assert query(kwargs).collect()["text"].to_list() == [datetime(2024, 1, 2)] * len(text)


@pytest.mark.parametrize("text", [[], [None, None], ["11 PM"]], ids=["empty", "null", "pm"])
def test_w1_03_standalone_expr_locale_word_domains(text):
    compiled = _native._strptime_compile("%r", {"r": "%I %p"}, {"p": [("AM", 0), ("PM", 1)]})
    kwargs = {"version": 1, "unit": "us", **_native._pldt_prepare_format(compiled).plugin_kwargs()}
    payload = kwargs["format"]
    # The final group contains two words with two lowercase code points each.
    key = len(payload) - 8 - 2 * 20
    assert payload[key:key + 4] == "p".encode("utf-32-le")
    assert payload[-4:] == (1).to_bytes(4, "little")
    for code, value in [("p", 2), ("p", -1), ("x", 1), ("Z", 1), ("a", 7), ("B", 0)]:
        bad = bytearray(payload)
        bad[key:key + 4] = code.encode("utf-32-le")
        bad[-4:] = value.to_bytes(4, "little", signed=True)
        for stage in ("collect_schema", "collect"):
            query = _format_query(text, {**kwargs, "format": bytes(bad)})
            with pytest.raises(pl.exceptions.PolarsError, match="invalid prepared format"):
                getattr(query, stage)()

    valid = _format_query(text, kwargs)
    assert valid.collect_schema()["text"] == pl.Datetime("us")
    expected = [None if item is None else datetime(1900, 1, 1, 23) for item in text]
    assert valid.collect()["text"].to_list() == expected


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


def _conditional_let_bindings(tokens):
    """Find the executable value behind an if-let Some/Ok binding in its block."""
    groups = _rust_groups(tokens)
    for index, token in enumerate(tokens):
        if token not in ("if", "while") or tokens[index + 1:index + 2] != ["let"]:
            continue
        pattern = index + 2
        while tokens[pattern + 1:pattern + 2] == ["::"]:
            pattern += 2
        if tokens[pattern] not in ("Some", "Ok") or tokens[pattern + 1] != "(":
            continue
        close = groups[pattern + 1]
        names = tokens[pattern + 2:close]
        if names[:1] == ["mut"]:
            names = names[1:]
        if len(names) != 1 or not names[0].isidentifier() or tokens[close + 1] != "=":
            continue
        start = end = close + 2
        while tokens[end] != "{":
            end = groups.get(end, end) + 1
        yield end, groups[end], names[0], tokens[start:end]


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

    block_bindings = list(_conditional_let_bindings(tokens))

    def expand_in_block(expression, location):
        matching = {
            name: value for start, end, name, value in block_bindings
            if start < location < end
        }
        return [part for token in expression for part in matching.get(token, (token,))]

    statement_start = 0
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
            if index and statement[index - 1] in ("if", "while"):
                continue
            declaration = index + (2 if statement[index + 1] == "mut" else 1)
            if declaration < len(statement) and statement[declaration].isidentifier() and (
                "=" in statement[declaration + 1:]
            ):
                binding = statement[declaration]
                break
        constructors = [
            (
                expand_in_block(args[0], statement_start + after_args - 1),
                list(chained_calls(statement, after_args)),
            )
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
                value = statement.index("=", declaration) + 1
                bindings[binding] = expands(expand_in_block(statement[value:], statement_start + value))
            if constructors and not any(
                method in ("output", "status", "spawn") for method, _ in constructors[0][1]
            ):
                commands[binding] = constructors[0]
        statement_start += len(statement) + 1


def test_handrolled_build_rs_no_python_subprocess():
    build = ROOT / "build.rs"
    assert build.is_file(), "missing workspace build.rs"
    violations = list(dict.fromkeys(_build_subprocesses(_rust_tokens(build))))
    assert not violations, "build.rs launches external Python or a Unicode generator: " + "; ".join(violations)


def test_inline_errors_are_not_shadowed_by_a_stub():
    assert not (ROOT / "src/rstimes/errors.pyi").exists()
