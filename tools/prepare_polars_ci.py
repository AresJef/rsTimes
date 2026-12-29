"""Qualify pinned, unmodified official Polars sources for internal t-lane CI.

This prepares build inputs and records source/wheel identities. The existing
Maturin Action builds the official default features. No upstream source is
patched, and no Polars wheel is included in rsTimes distribution artifacts.
"""
from __future__ import annotations

import argparse
import ast
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sysconfig
import tarfile
import urllib.request
import zipfile

if __name__ == "__main__" and (not __debug__ or os.environ.get("PYTHONOPTIMIZE")):
    raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")

from packaging.utils import parse_wheel_filename

ROOT = Path(__file__).resolve().parents[1]
GENERATED_FLAGS = Path("py-polars/runtime/polars-runtime-32/_polars_runtime_32/build_feature_flags.py")


def digest(path: Path) -> str:
    """Return the identity of one actual build input or output."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source_files(source: Path) -> dict[str, str]:
    """Hash source inputs, separating the one official build.rs Python output."""
    if not __debug__ or os.environ.get("PYTHONOPTIMIZE"):
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")
    result = {}
    for directory, children, names in source.walk():
        children[:] = [name for name in children if name not in ("target", "__pycache__")]
        for name in sorted(names):
            path = directory / name
            if path.suffix != ".pyc" and path.relative_to(source) != GENERATED_FLAGS:
                value = digest(path)
                if path.is_symlink():
                    value = "symlink:" + path.readlink().as_posix() + ":sha256:" + value
                result[path.relative_to(source).as_posix()] = value
    return result


def main() -> None:
    """Prepare once or prove the same official source remained unchanged."""
    if not __debug__ or os.environ.get("PYTHONOPTIMIZE"):
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("prepare", "check"))
    parser.add_argument("--wheel-directory", type=Path, default=ROOT / ".local/internal-polars-wheels")
    args = parser.parse_args()
    spec = json.loads((ROOT / ".github/polars-upstream.json").read_text())
    work = ROOT / ".local/ci-polars-source"
    source = work / ("polars-" + spec["commit"])
    receipt = ROOT / "evidence/polars-internal-source.json"
    receipt.parent.mkdir(parents=True, exist_ok=True)
    if args.command == "prepare":
        if source.exists() or receipt.exists():
            raise AssertionError("Preserve prior evidence; use a fresh CI checkout")
        work.mkdir(parents=True, exist_ok=True)
        archive = work / (spec["commit"] + ".tar.gz")
        urllib.request.urlretrieve(spec["source_url"], archive)
        if digest(archive) != spec["source_sha256"]:
            raise AssertionError("Official source archive identity mismatch")
        with tarfile.open(archive) as tar:
            roots = {Path(name).parts[0] for name in tar.getnames()}
            if roots != {source.name}:
                raise AssertionError(roots)
            tar.extractall(work, filter="data")
        toolchain = (source / "rust-toolchain.toml").read_text()
        if spec["rust_toolchain"] not in toolchain:
            raise AssertionError(toolchain)
        payload = {"started_utc": datetime.now(timezone.utc).isoformat(),
                   "official_source": spec, "source_directory": str(source),
                   "source_sha256": source_files(source), "upstream_patches": [],
                   "generated_build_output": GENERATED_FLAGS.as_posix(),
                   "default_upstream_features": True, "user_distribution": False,
                   "status": "PREPARED"}
        receipt.write_text(json.dumps(payload, indent=2) + "\n")
    else:
        payload = json.loads(receipt.read_text())
        if payload["official_source"] != spec:
            raise AssertionError()
        current = source_files(source)
        before = payload["source_sha256"]
        differences = {"added": sorted(current.keys() - before.keys()),
                       "removed": sorted(before.keys() - current.keys()),
                       "changed": sorted(key for key in before.keys() & current.keys() if before[key] != current[key])}
        payload["source_readback"] = differences
        if any(differences.values()):
            payload["status"] = "SOURCE_CHANGED"
            receipt.write_text(json.dumps(payload, indent=2) + "\n")
            raise AssertionError(f"Upstream source changed during the build: {differences}")
        wheel, = args.wheel_directory.glob("*.whl")
        name, version, _, tags = parse_wheel_filename(wheel.name)
        abi = "cp" + str(sysconfig.get_config_var("py_version_nodot")) + "t"
        if not sysconfig.get_config_var("Py_GIL_DISABLED"):
            raise AssertionError()
        if not (name == "polars-runtime-32" and str(version) == spec["version"]):
            raise AssertionError()
        if {tag.abi for tag in tags} != {abi}:
            raise AssertionError(tags)
        with zipfile.ZipFile(wheel) as archive:
            generated = archive.read("_polars_runtime_32/build_feature_flags.py")
        statement, = ast.parse(generated).body
        if not (isinstance(statement, ast.Assign) and len(statement.targets) == 1):
            raise AssertionError()
        target, = statement.targets
        if not (isinstance(target, ast.Name) and target.id == "BUILD_FEATURE_FLAGS"):
            raise AssertionError()
        if not (isinstance(statement.value, ast.Constant) and isinstance(statement.value.value, str)):
            raise AssertionError()
        generated_output = {"path": GENERATED_FLAGS.as_posix(),
                            "sha256": hashlib.sha256(generated).hexdigest(),
                            "build_feature_flags": statement.value.value}
        proof = args.wheel_directory / "build-proof.json"
        internal_wheel = {"filename": wheel.name, "sha256": digest(wheel), "tags": sorted(map(str, tags))}
        cached = proof.is_file()
        if cached:
            original = json.loads(proof.read_text())
            if original["official_source"] != spec:
                raise AssertionError()
            if original["source_sha256"] != payload["source_sha256"]:
                raise AssertionError()
            if original["internal_wheel"] != internal_wheel:
                raise AssertionError()
            if not (original["upstream_patches"] == [] and original["default_upstream_features"] is True):
                raise AssertionError()
            if original["generated_output"] != generated_output:
                raise AssertionError()
        else:
            if (source / GENERATED_FLAGS).read_bytes() != generated:
                raise AssertionError("Generated source/wheel flags differ")
        payload.update(status="SOURCE_UNCHANGED", checked_utc=datetime.now(timezone.utc).isoformat(),
                       internal_wheel=internal_wheel, exact_internal_cache_reused=cached,
                       generated_output=generated_output)
        if not cached:
            proof.write_text(json.dumps(payload, indent=2) + "\n")
        receipt.write_text(json.dumps(payload, indent=2) + "\n")
    print(json.dumps({"source": str(source), "receipt": str(receipt), "status": payload["status"]}))


if __name__ == "__main__":
    main()
