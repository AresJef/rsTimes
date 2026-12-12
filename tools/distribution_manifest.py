"""Verify rsTimes release contents and record the exact tested distributions.

This project-specific check reads archives without executing them. The release
jobs consume its SHA256 manifest and the same wheel/sdist files, without rebuild.
"""
import argparse
from email.parser import BytesParser
import hashlib
import itertools
import json
from pathlib import Path, PurePosixPath
import subprocess
import tarfile
import tomllib
from typing import cast
import zipfile

from packaging.utils import canonicalize_name, parse_wheel_filename
from packaging.requirements import Requirement
from packaging.markers import Marker, default_environment
from packaging.version import Version

ROOT = Path(__file__).resolve().parents[1]
MATRIX_FILE = Path(".github/native-matrix.json")
LICENSES = ("LICENSE", "NOTICE", "NOTICE-RUST-STDLIB.html", "NOTICE-CPYTHON.txt",
            "NOTICE-UNICODE.txt", "NOTICE-IANA-TIME-ZONE.txt", "NOTICE-PLDT-DEPENDENCIES.txt")
PLATFORM_IDS = {
    "macos-arm64", "macos-x86_64", "windows-x86_64", "windows-arm64",
    "linux-x86_64", "linux-musl-x86_64", "linux-arm64", "linux-musl-arm64",
}


def release_matrix(profile="full"):
    """Select the approved32 ordinary plus16t ABI positions, or eight pilots."""
    if not __debug__:
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")
    return _release_matrix(profile, (ROOT / MATRIX_FILE).read_bytes())


def _release_matrix(profile, source):
    config = json.loads(source.decode("utf-8"))
    if [row["minor"] for row in config["pythons"]] != ["3.12", "3.13", "3.14", "3.15"]:
        raise AssertionError()
    if [row["minor"] for row in config["free_threaded_pythons"]] != ["3.14", "3.15"]:
        raise AssertionError()
    if len(config["platforms"]) != 8:
        raise AssertionError()
    if {row["id"] for row in config["platforms"]} != PLATFORM_IDS:
        raise AssertionError()
    if profile not in ("full", "pilot"):
        raise AssertionError(profile)
    pythons = []
    for free_threaded, definitions in ((False, config["pythons"]),
                                       (True, config["free_threaded_pythons"])):
        for definition in definitions:
            py = dict(definition, free_threaded=free_threaded)
            py["label"] = py["minor"] + ("t" if free_threaded else "")
            py["interpreter_tag"] = "cp" + py["minor"].replace(".", "")
            py["abi_tag"] = py["interpreter_tag"] + ("t" if free_threaded else "")
            py["linux_python"] = f"/opt/python/{py['interpreter_tag']}-{py['abi_tag']}/bin/python"
            py["linux_interpreter"] = "python" + py["label"]
            pythons.append(py)
    t_pilots = {("3.14t", "macos-arm64"), ("3.14t", "windows-x86_64"),
                ("3.15t", "linux-x86_64"), ("3.15t", "linux-musl-arm64")}
    return {"include": [
        {"python": py, "platform": platform,
         "macos_deployment_target": "14.0" if py["free_threaded"] and platform["id"] == "macos-x86_64" else "11.0"}
        for py, platform in itertools.product(pythons, config["platforms"])
        if profile == "full" or (not py["free_threaded"] and py["minor"] == "3.13" and platform["new"])
        or (py["label"], platform["id"]) in t_pilots
    ]}


def declared_requirements(project):
    """Add extra markers without corrupting dependencies with existing conditions."""
    requirements = [Requirement(item) for item in project["dependencies"]]
    for extra, values in project.get("optional-dependencies", {}).items():
        for value in values:
            requirement = Requirement(value)
            marker = f'extra == "{extra}"'
            if requirement.marker is not None:
                marker = f"({requirement.marker}) and {marker}"
            requirement.marker = Marker(marker)
            requirements.append(requirement)
    return requirements


def marker_environment(row, extra=""):
    """Return the Python and PEP 508 platform identity of a matrix position."""
    platform = row["platform"]
    system = platform["id"].split("-", 1)[0]
    machine = {
        "macos": {"arm64": "arm64", "x64": "x86_64"},
        "linux": {"arm64": "aarch64", "x64": "x86_64"},
        "windows": {"arm64": "ARM64", "x64": "AMD64"},
    }[system][platform["arch"]]
    # The explicit extra is outside packaging's default-environment TypedDict.
    environment = cast(dict[str, str], default_environment())
    environment.update(
        python_version=row["python"]["minor"],
        python_full_version=row["python"]["version"],
        sys_platform={"macos": "darwin", "windows": "win32", "linux": "linux"}[system],
        platform_system={"macos": "Darwin", "windows": "Windows", "linux": "Linux"}[system],
        platform_machine=machine,
        extra=extra,
    )
    return environment


def validate_requirements(project, metadata, *, matrix=None):
    """Compare actual dependency meaning across every supported install environment.

    Maturin normalizes Boolean markers into disjunctive normal form and may use
    python_full_version. Text equality would reject equivalent wheel metadata.
    Dependency identities and every approved platform/Python/extra truth table
    must agree; an omitted or unexpectedly unconditional dependency fails.
    """
    if not __debug__:
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")
    _check_requirements(project, metadata, matrix)


def _check_requirements(project, metadata, matrix):
    expected = declared_requirements(project)
    actual = [Requirement(item) for item in metadata.get_all("Requires-Dist", [])]

    def key(item):
        return canonicalize_name(item.name), frozenset(item.extras), str(item.specifier), item.url

    if {key(item) for item in actual} != {key(item) for item in expected}:
        raise AssertionError()
    extras = set(project.get("optional-dependencies", {}))
    if set(metadata.get_all("Provides-Extra", [])) != extras:
        raise AssertionError()
    rows = (release_matrix() if matrix is None else matrix)["include"]
    for row, extra in itertools.product(rows, ["", *sorted(extras), "unknown"]):
        environment = marker_environment(row, extra)
        selected = lambda values: {key(item) for item in values
                                   if item.marker is None or item.marker.evaluate(environment)}
        if selected(actual) != selected(expected):
            raise AssertionError((row, extra, actual, expected))


def python_payload(package):
    """List source package files without local Python or native build artifacts."""
    return sorted(path for path in package.rglob("*")
                  if path.is_file() and "__pycache__" not in path.relative_to(package).parts
                  and path.suffix not in (".so", ".pyd", ".pyc"))


def production_files():
    """Return all source, resource, metadata and license inputs required to rebuild."""
    if not __debug__:
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")
    files = {ROOT / name for name in (*LICENSES, "Cargo.toml", "Cargo.lock", "build.rs",
                                      "rust-toolchain.toml", "pyproject.toml", "README.md")}
    files.update((ROOT / "rust").rglob("*.rs"))
    files.update((ROOT / "crates").rglob("*.rs"))
    files.update((ROOT / "crates").rglob("Cargo.toml"))
    files.update(python_payload(ROOT / "src/rstimes"))
    return sorted(files)


def archive_paths(names):
    """Reject unsafe paths and directories forbidden in a public distribution."""
    if not __debug__:
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")
    forbidden = {".git", ".local", ".venv", "target", "__pycache__", "experimental", "experiental",
                 "tests", "docs", "tools", "tasks", "evidence", "reference", "benchmarks"}
    for name in names:
        parts = PurePosixPath(name).parts
        if name.startswith("/") or ".." in parts:
            raise AssertionError(name)
        if forbidden.intersection(parts):
            raise AssertionError(name)
        if any(part.startswith(".wheel-test") for part in parts):
            raise AssertionError(name)
        if any(part == ".env" or part.startswith(".env.") for part in parts):
            raise AssertionError(name)


def check_wheel(path, expected_version, *, matrix=None):
    """Check native tags, installed Python payload, metadata and license bytes."""
    if not __debug__:
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")
    name, version, _, tags = parse_wheel_filename(path.name)
    if not (name == "rstimes" and version == expected_version):
        raise AssertionError(path.name)
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        archive_paths(names)
        metadata_path, = [name for name in names if name.endswith(".dist-info/METADATA")]
        metadata_bytes = archive.read(metadata_path)
        metadata = BytesParser().parsebytes(metadata_bytes)
        if canonicalize_name(metadata["Name"]) != "rstimes":
            raise AssertionError()
        if Version(metadata["Version"]) != expected_version:
            raise AssertionError()
        if metadata["Requires-Python"] != ">=3.12":
            raise AssertionError()
        description = metadata_bytes.replace(b"\r\n", b"\n").split(b"\n\n", 1)[1].decode("utf-8")
        if description.strip() != (ROOT / "README.md").read_text(encoding='utf-8').strip():
            raise AssertionError()
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding='utf-8'))["project"]
        validate_requirements(project, metadata, matrix=matrix)
        package = ROOT / "src/rstimes"
        members = set(names)
        for source in python_payload(package):
            name = "rstimes/" + source.relative_to(package).as_posix()
            if not (name in members and archive.read(name) == source.read_bytes()):
                raise AssertionError(name)
        for filename in LICENSES:
            member, = [name for name in names if name.endswith("/licenses/" + filename)]
            if archive.read(member) != (ROOT / filename).read_bytes():
                raise AssertionError(filename)
        native, = [name for name in names if name.startswith("rstimes/_native")
                   and name.endswith((".so", ".pyd"))]
        native_sha = hashlib.sha256(archive.read(native)).hexdigest()
    return {"filename": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "size": path.stat().st_size, "tags": sorted(map(str, tags)),
            "native": native, "native_sha256": native_sha}


def check_sdist(path, sources):
    """Require every production input to match the fixed source tree exactly."""
    if not __debug__:
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")
    with tarfile.open(path, "r:gz") as archive:
        names = archive.getnames()
        archive_paths(names)
        roots = {PurePosixPath(name).parts[0] for name in names}
        prefix, = roots
        members = set(names)
        for source in sources:
            name = prefix + "/" + source.relative_to(ROOT).as_posix()
            if name not in members:
                raise AssertionError(name)
            member = archive.getmember(name)
            if not member.isfile():
                raise AssertionError(name)
            stream = archive.extractfile(member)
            if stream is None:
                raise AssertionError(name)
            with stream:
                if stream.read() != source.read_bytes():
                    raise AssertionError(name)
    return {"filename": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "size": path.stat().st_size, "production_inputs_checked": len(sources)}


def matrix_key(tag):
    """Reduce a supported native wheel tag to its single approved matrix position."""
    if not __debug__:
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")
    return _matrix_key(tag, *_matrix_indexes(release_matrix()))


def _matrix_indexes(matrix):
    rows = matrix["include"]
    allowed = {(row["python"]["interpreter_tag"], row["python"]["abi_tag"])
               for row in rows}
    platforms = [row["platform"] for row in rows if row["python"]["minor"] == "3.13"]
    return allowed, platforms


def _matrix_key(tag, allowed, platforms):
    interpreter, abi, platform = tag.split("-", 2)
    if (interpreter, abi) not in allowed:
        raise AssertionError(tag)
    for row in platforms:
        if row.get("wheel_platform") == platform:
            return abi, row["id"]
        if row.get("wheel_prefix") and platform.startswith(row["wheel_prefix"]) and platform.endswith(row["wheel_suffix"]):
            if abi.endswith("t") and row["id"] == "macos-x86_64":
                major, minor = platform.removeprefix("macosx_").split("_", 2)[:2]
                if not ((int(major), int(minor)) >= (14, 0)):
                    raise AssertionError(tag)
            return abi, row["id"]
    raise AssertionError("Unsupported wheel tag: " + tag)


def validate_matrix(wheel_rows, complete=False, *, matrix=None):
    """Reject unsupported/duplicate wheels and any incomplete release collection."""
    if not __debug__:
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")
    if matrix is None:
        matrix = release_matrix()
    allowed, platforms = _matrix_indexes(matrix)
    actual = []
    for wheel in wheel_rows:
        keys = {_matrix_key(tag, allowed, platforms) for tag in wheel["tags"]}
        key, = keys
        actual.append(key)
    if len(actual) != len(set(actual)):
        raise AssertionError("Duplicate native matrix position")
    if complete or len(actual) != 1:
        expected = {(row["python"]["abi_tag"], row["platform"]["id"])
                    for row in matrix["include"]}
        if not (len(actual) == 48 and set(actual) == expected):
            raise AssertionError((actual, expected))


def validate_cargo_versions(root, version):
    """Check the root and member crate versions against the Python release."""
    if not __debug__:
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")
    if version.local is not None:
        raise AssertionError(f"pyproject.toml: local release version {version}")
    manifests = {"rstimes": Path("Cargo.toml")}
    for crate in ("rstimes-core", "rstimes-polars"):
        manifests[crate] = Path("crates") / crate / "Cargo.toml"
    versions = {}
    for crate, path in manifests.items():
        cargo_version = tomllib.loads((root / path).read_text(encoding="utf-8"))["package"]["version"]
        if Version(cargo_version) != version:
            raise AssertionError(f"{path.as_posix()}: version {cargo_version} does not match pyproject.toml version {version}")
        versions[crate] = cargo_version
    return versions


def main():
    """Validate a job's files, the complete48-wheel bundle, or emit its CI matrix."""
    if not __debug__:
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--print-matrix", choices=("full", "pilot"))
    parser.add_argument("--directory", type=Path)
    parser.add_argument("--wheels", type=int)
    parser.add_argument("--sdists", type=int)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--complete", action="store_true")
    args = parser.parse_args()
    if args.print_matrix:
        print(json.dumps(release_matrix(args.print_matrix), separators=(",", ":")))
        return
    if any(value is None for value in (args.directory, args.wheels, args.sdists, args.output)):
        parser.error("--directory, --wheels, --sdists and --output are required for archive verification")
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding='utf-8'))["project"]
    version = Version(project["version"])
    cargo_versions = validate_cargo_versions(ROOT, version)
    cargo_version = cargo_versions.pop("rstimes")
    wheels = sorted(args.directory.glob("*.whl"))
    sdists = sorted(args.directory.glob("*.tar.gz"))
    if not (len(wheels) == args.wheels and len(sdists) == args.sdists):
        raise AssertionError((
            [path.as_posix() for path in wheels],
            [path.as_posix() for path in sdists],
        ))
    if set(args.directory.iterdir()) != set(wheels + sdists):
        raise AssertionError("Unexpected file in upload directory")
    sources = production_files()
    matrix_path = ROOT / MATRIX_FILE
    matrix_source = matrix_path.read_bytes()
    matrix = _release_matrix("full", matrix_source)
    wheel_rows = [check_wheel(path, version, matrix=matrix) for path in wheels]
    validate_matrix(wheel_rows, args.complete, matrix=matrix)
    result = {"version": str(version), "cargo_version": cargo_version,
              "workspace_crate_versions": cargo_versions,
              "is_prerelease": version.is_prerelease,
              "source_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
              "rust_toolchain": tomllib.loads((ROOT / "rust-toolchain.toml").read_text(encoding='utf-8'))["toolchain"],
              "sources_sha256": {path.relative_to(ROOT).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
                                 for path in sources},
              "wheels": wheel_rows, "sdists": [check_sdist(path, sources) for path in sdists]}
    if matrix_path.read_bytes() != matrix_source:
        raise AssertionError("Native matrix changed during verification")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n")
    checksums = "".join(row["sha256"] + "  dist/" + row["filename"] + "\n"
                        for row in result["wheels"] + result["sdists"])
    args.output.with_name("SHA256SUMS").write_text(checksums)
    print(json.dumps({"version": str(version), "wheels": len(wheels), "sdists": len(sdists),
                      "production_inputs": len(sources), "manifest": str(args.output)}))


if __name__ == "__main__":
    main()
