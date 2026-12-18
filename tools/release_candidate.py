"""Resolve an annotated rsTimes tag to one already verified CI bundle.

This gate downloads existing files. It never builds, moves a tag or substitutes
another run. The tag may also carry the bounded local performance completion
receipt; full raw measurements remain in the project's audit evidence.
"""
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys

from packaging.utils import parse_wheel_filename
from packaging.version import Version

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    from distribution_manifest import release_matrix, validate_matrix
finally:
    sys.path.pop(0)

REPOSITORY = "AresJef/rsTimes"
CONTRACT_FILE = Path(__file__).resolve().parents[1] / ".github/release-performance-contract.json"


def digest_json(value):
    """Use one canonical encoding for the performance receipt in an annotated tag."""
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                    allow_nan=False).encode()).hexdigest()


def validate_ci(run, jobs, certificate):
    """Require a full successful attempt from this repository and exact source."""
    if not __debug__:
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")
    if run["repository"]["full_name"] != REPOSITORY:
        raise AssertionError()
    if run["head_repository"]["full_name"] != REPOSITORY:
        raise AssertionError()
    if run["path"] != ".github/workflows/ci.yml":
        raise AssertionError()
    if run["event"] not in ("push", "workflow_dispatch"):
        raise AssertionError()
    if run["head_branch"] != "main":
        raise AssertionError("Release qualification must use the frozen main commit")
    if run["head_sha"] != certificate["source_commit"]:
        raise AssertionError()
    if run["id"] != certificate["ci_run_id"]:
        raise AssertionError()
    if run["run_attempt"] != certificate["ci_attempt"]:
        raise AssertionError()
    if not (run["status"] == "completed" and run["conclusion"] == "success"):
        raise AssertionError()
    if jobs["total_count"] != len(jobs["jobs"]):
        raise AssertionError("Incomplete job listing")
    rows = release_matrix()["include"]
    expected = {f"CPython {row['python']['label']} / {row['platform']['id']}"
                for row in rows}
    expected.update({"Select approved native matrix", "Rust quality",
                     "Independent sdist / macos-arm64 / 3.13",
                     "Independent sdist / macos-arm64 / 3.14t",
                     "Independent sdist / linux-musl-arm64 / 3.15",
                     "Verify complete native wheel and sdist bundle"})
    pythons = {row["python"]["minor"]: row["python"]["version"]
               for row in rows}
    expected.add(f"Frozen-upstream comparisons / {pythons['3.13']} / NumPy 2.5.3")
    if len(jobs["jobs"]) != len(expected):
        raise AssertionError("Unexpected CI job count for the approved release matrix")
    for name in expected:
        matching = [job for job in jobs["jobs"]
                    if job["name"] == name or job["name"].endswith(" / " + name)]
        job, = matching
        if not (job["status"] == "completed" and job["conclusion"] == "success"):
            raise AssertionError(name)


def validate_performance(receipt, certificate, manifest):
    """Require the complete frozen contract on every actual measured CI ABI.

    A signed-off receipt summarizes independently recomputed raw measurements;
    it is not a replacement for that retained raw evidence. Historical tags
    use the verifier frozen at their own source commit.
    """
    if not __debug__:
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")
    _check_performance(receipt, certificate, manifest)


def _check_performance(receipt, certificate, manifest):
    if not CONTRACT_FILE.is_file():
        raise AssertionError(f"No active release performance contract frozen at {CONTRACT_FILE}")
    if digest_json(receipt) != certificate["performance_sha256"]:
        raise AssertionError()
    contract = json.loads(CONTRACT_FILE.read_text(encoding="utf-8"))
    if contract["schema"] != "rstimes-release-performance-contract-v1":
        raise AssertionError()
    if contract["limits_pct"] != {"precision_pct": 3, "stability_pct": 5, "max_increase_pct": 5}:
        raise AssertionError()
    if not (contract["pairs_per_case"] == 216 and contract["workers_per_case"] == 36):
        raise AssertionError()
    if contract["rounds"] != 2:
        raise AssertionError()
    if receipt.get("schema") != "rstimes-performance-completion-v2":
        raise AssertionError()
    if receipt["source_commit"] != manifest["source_commit"]:
        raise AssertionError()
    if not (receipt["version"] == manifest["version"] == contract["version"]):
        raise AssertionError()
    if receipt["baseline"] != contract["baseline"]:
        raise AssertionError()
    if receipt["baseline_artifacts"] != contract["baseline_artifacts"]:
        raise AssertionError()
    if receipt["contract_sha256"] != digest_json(contract):
        raise AssertionError()
    if receipt["raw_recomputation_passed"] is not True:
        raise AssertionError()
    if receipt["rounds"] != contract["rounds"]:
        raise AssertionError()
    for name in ("case_manifest_sha256", "raw_evidence_sha256", "raw_audit_sha256"):
        value = receipt[name]
        if not (isinstance(value, str) and len(value) == 64):
            raise AssertionError()
        if not (set(value) <= set("0123456789abcdef")):
            raise AssertionError(name)
    actual = {}
    for wheel in manifest["wheels"]:
        matching = [tag.split("-")[1] for tag in wheel["tags"]
                    if tag.split("-")[2].startswith("macosx_") and tag.endswith("_arm64")]
        if matching:
            abi, = matching
            if abi in actual:
                raise AssertionError(abi)
            actual[abi] = {"filename": wheel["filename"], "wheel_sha256": wheel["sha256"],
                           "native_sha256": wheel["native_sha256"]}
    if set(actual) != set(contract["baseline_artifacts"]):
        raise AssertionError()
    if receipt["artifacts"] != actual:
        raise AssertionError()
    rows = receipt["items"]
    expected = {(row["group"], row["id"]): row["abi"] for row in contract["required_cases"]}
    if not (expected and len(expected) == len(contract["required_cases"])):
        raise AssertionError()
    if len(rows) != len(expected):
        raise AssertionError()
    if {(row["group"], row["id"]): row["abi"] for row in rows} != expected:
        raise AssertionError()
    if receipt["selected_pairs"] != len(expected) * contract["pairs_per_case"]:
        raise AssertionError()
    for row in rows:
        if row["status"] != "PASS":
            raise AssertionError(row)
        if not (row["pairs"] == 216 and row["workers"] == 36):
            raise AssertionError(row)
        for field, limit in contract["limits_pct"].items():
            value = row[field]
            if not (type(value) in (int, float) and math.isfinite(value) and value <= limit):
                raise AssertionError((field, row))
            if field != "max_increase_pct":
                if not (value >= 0):
                    raise AssertionError((field, row))


def verify_bundle(bundle, certificate):
    """Reject a changed manifest, payload, source or incomplete matrix."""
    if not __debug__:
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")
    manifest_path = bundle / "release-manifest.json"
    if hashlib.sha256(manifest_path.read_bytes()).hexdigest() != certificate["manifest_sha256"]:
        raise AssertionError()
    manifest = json.loads(manifest_path.read_text())
    if manifest["source_commit"] != certificate["source_commit"]:
        raise AssertionError()
    if manifest["version"] != certificate["version"]:
        raise AssertionError()
    if manifest.get("is_prerelease") is not Version(certificate["version"]).is_prerelease:
        raise AssertionError()
    for wheel in manifest["wheels"]:
        name, version, _, tags = parse_wheel_filename(wheel["filename"])
        if name != "rstimes" or version != Version(manifest["version"]):
            raise AssertionError(wheel["filename"])
        if sorted(map(str, tags)) != sorted(wheel["tags"]):
            raise AssertionError(f"Wheel filename and tags disagree: {wheel['filename']}")
    validate_matrix(manifest["wheels"], complete=True)
    if len(manifest["sdists"]) != 1:
        raise AssertionError()
    rows = manifest["wheels"] + manifest["sdists"]
    if {path.name for path in (bundle / "dist").iterdir()} != {row["filename"] for row in rows}:
        raise AssertionError()
    for row in rows:
        if hashlib.sha256((bundle / "dist" / row["filename"]).read_bytes()).hexdigest() != row["sha256"]:
            raise AssertionError()
    expected_sums = "".join(row["sha256"] + "  dist/" + row["filename"] + "\n" for row in rows)
    if (bundle / "SHA256SUMS").read_text() != expected_sums:
        raise AssertionError()
    return manifest


def validate_optional_performance(certificate, manifest):
    """Return the validated receipt, or None only when both fields are absent."""
    if not __debug__:
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")
    if "performance" not in certificate and "performance_sha256" not in certificate:
        return None
    receipt = certificate.get("performance")
    digest = certificate.get("performance_sha256")
    if not (isinstance(receipt, dict) and receipt and isinstance(digest, str) and digest):
        raise AssertionError("Expected both performance and performance_sha256")
    validate_performance(receipt, certificate, manifest)
    return receipt


def main():
    """Download and validate the exact previous run authorized by this tag."""
    if not __debug__:
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")
    # The publisher reuses the bundle and certificate validators above.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        from github_release import api, gh
    finally:
        sys.path.pop(0)
    if os.environ["GITHUB_REPOSITORY"] != REPOSITORY:
        raise AssertionError()
    if os.environ["GITHUB_REF_TYPE"] != "tag":
        raise AssertionError()
    tag = os.environ["GITHUB_REF_NAME"]
    reference = api(f"repos/{REPOSITORY}/git/ref/tags/{tag}")
    if reference is None:
        raise AssertionError()
    ref = reference["object"]
    if ref["type"] != "tag":
        raise AssertionError("Release requires an annotated tag")
    annotated = api(f"repos/{REPOSITORY}/git/tags/{ref['sha']}")
    if annotated is None:
        raise AssertionError()
    certificate = json.loads(annotated["message"])
    if certificate["schema"] != "rstimes-verified-release-v1":
        raise AssertionError()
    if annotated["object"]["type"] != "commit":
        raise AssertionError()
    if annotated["object"]["sha"] != certificate["source_commit"]:
        raise AssertionError()
    if certificate["source_commit"] != subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip():
        raise AssertionError()
    if tag != "v" + certificate["version"]:
        raise AssertionError()
    run_id, attempt = certificate["ci_run_id"], certificate["ci_attempt"]
    if not (type(run_id) is int and run_id > 0 and type(attempt) is int and attempt > 0):
        raise AssertionError()
    run = api(f"repos/{REPOSITORY}/actions/runs/{run_id}/attempts/{attempt}")
    jobs = api(f"repos/{REPOSITORY}/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100")
    validate_ci(run, jobs, certificate)
    bundle = Path("bundle")
    if bundle.exists():
        raise AssertionError("Keep earlier download evidence separate")
    gh("run", "download", str(run_id), "--repo", REPOSITORY,
       "--name", f"release-distributions-{run_id}-{attempt}", "--dir", str(bundle))
    manifest = verify_bundle(bundle, certificate)
    rechecked_path = Path("evidence/source-rechecked-manifest.json")
    subprocess.run(["python3", "tools/distribution_manifest.py", "--directory", "bundle/dist",
                    "--wheels", str(len(release_matrix()["include"])), "--sdists", "1", "--complete", "--output",
                    str(rechecked_path)], check=True)
    rechecked = json.loads(rechecked_path.read_text(encoding="utf-8"))
    if digest_json(rechecked) != digest_json(manifest):
        raise AssertionError("Source-rechecked manifest differs from certified manifest")
    receipt = validate_optional_performance(certificate, manifest)
    receipt_path = bundle / "performance-receipt.json"
    if receipt_path.exists():
        raise AssertionError("Unexpected performance receipt in CI bundle")
    if receipt is not None:
        receipt_path.write_text(json.dumps(receipt, indent=2) + "\n")
    Path("evidence/release-authorization.json").write_text(json.dumps(certificate, indent=2) + "\n")
    with open(os.environ["GITHUB_OUTPUT"], "a") as output:
        output.write("matrix=" + json.dumps(release_matrix(), separators=(",", ":")) + "\n")


if __name__ == "__main__":
    main()
