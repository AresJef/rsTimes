"""Build fresh release receipts and distribution archives for gate tests."""
import base64
from copy import deepcopy
import csv
from email.message import Message
import hashlib
import io
import json
from pathlib import Path
import sys
import tarfile
import tomllib
import zipfile

ROOT = Path(__file__).resolve().parents[3]
HISTORICAL = ROOT / "docs/releases/1.1.1/records/performance-contract.json"

# Use the same modules as the release scripts, including the license tuple.
sys.path.insert(0, str(ROOT / "tools"))
try:
    import distribution_manifest as manifest
    import release_candidate as gate
finally:
    sys.path.pop(0)


def project_metadata():
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]


VERSION = project_metadata()["version"]
INFO = f"rstimes-{VERSION}.dist-info"


def package_metadata():
    project = project_metadata()
    metadata = Message()
    metadata["Name"] = project["name"]
    metadata["Version"] = VERSION
    metadata["Requires-Python"] = project["requires-python"]
    for classifier in project["classifiers"]:
        metadata["Classifier"] = classifier
    for extra in project["optional-dependencies"]:
        metadata["Provides-Extra"] = extra
    for requirement in manifest.declared_requirements(project):
        metadata["Requires-Dist"] = str(requirement)
    metadata.set_payload((ROOT / "README.md").read_text(encoding="utf-8"))
    return metadata.as_string(maxheaderlen=0).encode()


def wheel_payload():
    members = {f"{INFO}/METADATA": package_metadata(), "rstimes/_native.so": b"fixture"}
    for filename in manifest.LICENSES:
        members[f"{INFO}/licenses/{filename}"] = (ROOT / filename).read_bytes()
    package = ROOT / "src/rstimes"
    for source in package.rglob("*"):
        name = source.relative_to(package)
        if source.is_file() and "__pycache__" not in name.parts and source.suffix not in (".so", ".pyd", ".pyc"):
            members["rstimes/" + name.as_posix()] = source.read_bytes()
    return members


def write_wheel(wheel, payload, *, bad_tag=False, bad_record=False):
    tag = "cp312-cp312-win_amd64" if bad_tag else wheel.stem.split("-", 2)[2]
    members = dict(payload)
    members[f"{INFO}/WHEEL"] = f"Wheel-Version: 1.0\nTag: {tag}\n".encode()
    record = io.StringIO(newline="")
    writer = csv.writer(record)
    with zipfile.ZipFile(wheel, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
        for name, data in members.items():
            archive.writestr(name, data)
            digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
            size = len(data) + 1 if bad_record and name == "rstimes/_native.so" else len(data)
            writer.writerow([name, "sha256=" + digest, size])
        writer.writerow([f"{INFO}/RECORD", "", ""])
        archive.writestr(f"{INFO}/RECORD", record.getvalue())


def sdist_payload():
    members = {path.relative_to(ROOT).as_posix(): path.read_bytes() for path in manifest.production_files()}
    members["PKG-INFO"] = package_metadata()
    return members


def write_sdist(sdist, members):
    with tarfile.open(sdist, "w:gz", compresslevel=1) as archive:
        for name, data in members.items():
            info = tarfile.TarInfo(f"rstimes-{VERSION}/{name}")
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))


def complete_performance_receipt(contract=None):
    """Independent complete fixture for the explicitly frozen release contract."""
    contract = json.loads(HISTORICAL.read_bytes()) if contract is None else deepcopy(contract)
    version = contract["version"]
    wheels = [{"filename": f"rstimes-{version}-{abi.rstrip('t')}-{abi}-macosx_11_0_arm64.whl",
               "tags": [f"{abi.rstrip('t')}-{abi}-macosx_11_0_arm64"],
               "sha256": hashlib.sha256((abi + "wheel").encode()).hexdigest(),
               "native_sha256": hashlib.sha256((abi + "native").encode()).hexdigest()}
              for abi in contract["baseline_artifacts"]]
    artifacts = {row["tags"][0].split("-")[1]: {
        "filename": row["filename"], "wheel_sha256": row["sha256"],
        "native_sha256": row["native_sha256"]} for row in wheels}
    receipt = {"schema": "rstimes-performance-completion-v2", "source_commit": "a" * 40,
               "version": version, "baseline": contract["baseline"],
               "contract_sha256": gate.digest_json(contract),
               "baseline_artifacts": contract["baseline_artifacts"], "artifacts": artifacts,
               "case_manifest_sha256": "c" * 64, "raw_evidence_sha256": "d" * 64,
               "raw_audit_sha256": "e" * 64, "raw_recomputation_passed": True,
               "selected_pairs": len(contract["required_cases"]) * 216, "rounds": 2,
               "items": [{"id": row["id"], "group": row["group"], "abi": row["abi"],
                          "status": "PASS", "pairs": 216, "workers": 36,
                          "precision_pct": 2.9, "stability_pct": 4.9, "max_increase_pct": 4.9}
                         for row in contract["required_cases"]]}
    cert = {"performance_sha256": gate.digest_json(receipt)}
    manifest = {"source_commit": "a" * 40, "version": version, "wheels": wheels}
    return receipt, cert, manifest
