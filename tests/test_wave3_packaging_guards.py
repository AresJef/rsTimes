"""Packaging and contributor documentation checks that only need Python."""
import ast
from email.message import Message
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import re
import tarfile
import tomllib
from urllib.parse import unquote, urlsplit
import zipfile

from packaging.version import Version
import pytest


ROOT = Path(__file__).resolve().parents[1]


def load_tool(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


manifest = load_tool("distribution_manifest")


def test_evidence_is_excluded_by_the_packager_and_archive_path_guard():
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    with pytest.raises(AssertionError, match=r"evidence/dummy\.txt"):
        manifest.archive_paths(["evidence/dummy.txt"])
    assert "evidence/**" in config["tool"]["maturin"]["exclude"]


def test_wheel_rejects_evidence(tmp_path):
    wheel = tmp_path / "rstimes-1.1.2-cp315-cp315-macosx_11_0_arm64.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr("evidence/dummy.txt", b"fixture")

    with pytest.raises(AssertionError, match=r"evidence/dummy\.txt"):
        manifest.check_wheel(wheel, Version("1.1.2"))


def test_sdist_rejects_evidence(tmp_path):
    sdist = tmp_path / "rstimes.tar.gz"
    with tarfile.open(sdist, "w:gz") as archive:
        archive.addfile(tarfile.TarInfo("rstimes/evidence/dummy.txt"))

    with pytest.raises(AssertionError, match=r"evidence/dummy\.txt"):
        manifest.check_sdist(sdist, [])


@pytest.mark.parametrize("drifted", ["rstimes-core", "rstimes-polars"])
def test_release_rejects_workspace_crate_version_drift(tmp_path, drifted):
    manifests = {"rstimes": tmp_path / "Cargo.toml"}
    for crate in ("rstimes-core", "rstimes-polars"):
        manifests[crate] = tmp_path / "crates" / crate / "Cargo.toml"
    for crate, path in manifests.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        version = "9.9.9" if crate == drifted else "1.1.2"
        path.write_text(f'[package]\nversion = "{version}"\n', encoding="utf-8")

    with pytest.raises(AssertionError) as error:
        manifest.validate_cargo_versions(tmp_path, Version("1.1.2"))
    assert str(error.value) == (
        f"crates/{drifted}/Cargo.toml: version 9.9.9 does not match pyproject.toml version 1.1.2"
    )


def test_wheel_smoke_checks_all_manifest_licenses():
    source = (ROOT / "tools/wheel_smoke.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    assert any(isinstance(node, ast.ImportFrom) and node.module == "distribution_manifest"
               and any(alias.name == "LICENSES" for alias in node.names)
               for node in ast.walk(tree))
    assert not any(isinstance(node, ast.Name) and node.id == "LICENSES"
                   and isinstance(node.ctx, ast.Store) for node in ast.walk(tree))
    smoke = load_tool("wheel_smoke")
    assert smoke.LICENSES == manifest.LICENSES
    installed = ["licenses/" + name for name in manifest.LICENSES]
    smoke._check_licenses(installed)
    for missing in manifest.LICENSES:
        with pytest.raises(AssertionError) as error:
            smoke._check_licenses([path for path in installed if path != "licenses/" + missing])
        assert error.value.args == (missing,)
    assert "NOTICE-PLDT-DEPENDENCIES.txt" in manifest.LICENSES


def test_production_files_include_workspace_and_python_subpackages():
    inputs = set(manifest.production_files())
    for crate in ("rstimes-core", "rstimes-polars"):
        directory = ROOT / "crates" / crate
        assert directory / "Cargo.toml" in inputs
        assert set(directory.rglob("*.rs")) <= inputs
    for package in ("_core", "_pddt", "_pldt"):
        directory = ROOT / "src/rstimes" / package
        assert directory / "__init__.py" in inputs
        assert set(directory.rglob("*.py")) <= inputs


@pytest.mark.parametrize("damage", ["missing", "changed"])
@pytest.mark.parametrize("relative", ["_core/optional.py", "_pddt/buffer.py", "_pldt/state.py"])
def test_wheel_rejects_missing_or_changed_subpackage_files(tmp_path, relative, damage):
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    version = project["version"]
    wheel = tmp_path / f"rstimes-{version}-cp315-cp315-macosx_11_0_arm64.whl"
    info = f"rstimes-{version}.dist-info"
    metadata = Message()
    metadata["Name"] = project["name"]
    metadata["Version"] = version
    metadata["Requires-Python"] = project["requires-python"]
    for extra in project["optional-dependencies"]:
        metadata["Provides-Extra"] = extra
    for requirement in manifest.declared_requirements(project):
        metadata["Requires-Dist"] = str(requirement)
    metadata.set_payload((ROOT / "README.md").read_text(encoding="utf-8"))
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr(f"{info}/METADATA", metadata.as_string().encode())
        archive.writestr("rstimes/_native.so", b"fixture")
        for filename in manifest.LICENSES:
            archive.write(ROOT / filename, f"{info}/licenses/{filename}")
        package = ROOT / "src/rstimes"
        for source in package.rglob("*"):
            name = source.relative_to(package)
            if not source.is_file() or "__pycache__" in name.parts or source.suffix in (".so", ".pyd", ".pyc"):
                continue
            member = "rstimes/" + name.as_posix()
            if name.as_posix() != relative:
                archive.write(source, member)
            elif damage == "changed":
                archive.writestr(member, b"changed")
    with pytest.raises(AssertionError, match=re.escape(relative)):
        manifest.check_wheel(wheel, Version(version))


@pytest.mark.parametrize("damage", ["missing", "changed"])
@pytest.mark.parametrize("relative", [
    "crates/rstimes-core/Cargo.toml", "crates/rstimes-polars/src/lib.rs", "src/rstimes/_pldt/state.py",
])
def test_sdist_rejects_missing_or_changed_production_files(tmp_path, relative, damage):
    sdist = tmp_path / "rstimes.tar.gz"
    sources = manifest.production_files()
    with tarfile.open(sdist, "w:gz") as archive:
        for source in sources:
            name = source.relative_to(ROOT).as_posix()
            member = "rstimes/" + name
            if name != relative:
                archive.add(source, member, recursive=False)
            elif damage == "changed":
                contents = b"changed"
                info = tarfile.TarInfo(member)
                info.size = len(contents)
                archive.addfile(info, io.BytesIO(contents))
    with pytest.raises(AssertionError, match=re.escape(relative)):
        manifest.check_sdist(sdist, sources)


def test_localization_output_matches_the_tracked_table():
    output = load_tool("generate_localization").RUST_OUTPUT
    assert output == Path("crates/rstimes-core/src/format/localization_data.rs")
    metadata = json.loads((ROOT / "src/rstimes/_localization_sources.json").read_bytes())
    assert hashlib.sha256((ROOT / output).read_bytes()).hexdigest() == metadata["generated_sha256"]


@pytest.mark.parametrize("filename", ["architecture.md", "development.md"])
def test_contributor_documentation_links_exist(filename):
    page = ROOT / "docs" / filename
    for target in re.findall(r"\[[^\]\n]+\]\(([^)\s]+)\)", page.read_text(encoding="utf-8")):
        url = urlsplit(target)
        if not url.scheme and not url.netloc and url.path:
            assert (page.parent / unquote(url.path)).exists(), target


def test_rust_ci_checks_the_workspace_and_dependency_boundaries():
    workflow = (ROOT / ".github/workflows/build.yml").read_text(encoding="utf-8")
    rust = workflow.split("\n  rust:\n", 1)[1].split("\n  native:\n", 1)[0]
    for command in (
        "cargo fmt --all -- --check",
        "cargo clippy --workspace --all-targets --locked -- -D warnings",
        "cargo test --workspace --locked --lib",
        "cargo test --workspace --release --locked --lib",
        "cargo tree -p rstimes-core --locked --target all",
        "cargo tree -p rstimes-polars --locked --target all",
        "tools/generate_pldt_stubs.py --check",
    ):
        assert command in rust
