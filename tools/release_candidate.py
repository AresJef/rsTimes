"""Resolve an annotated rsTimes tag to one already verified CI bundle.

This gate downloads existing files. It never builds, moves a tag or substitutes
another run. The tag may also carry the bounded local performance completion
receipt; full raw measurements remain in the project's audit evidence.
"""
from datetime import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import quote

if __name__ == "__main__" and (not __debug__ or os.environ.get("PYTHONOPTIMIZE")):
    raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")

from packaging.utils import parse_wheel_filename
from packaging.version import Version

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    from distribution_manifest import matrix_key, release_matrix, validate_matrix
finally:
    sys.path.pop(0)

REPOSITORY = "AresJef/rsTimes"
CONTRACT_FILE = Path(__file__).resolve().parents[1] / ".github/release-performance-contract.json"


def digest_json(value):
    """Use one canonical encoding for the performance receipt in an annotated tag."""
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                    allow_nan=False).encode()).hexdigest()


CANCEL = re.compile(
    r"manual|concurren|supersed|newer (?:run|request)|higher priority|"
    r"cancel(?:l?ed|lation)?\s+by\b|user.{0,30}cancel|cancel.{0,30}user", re.I)
CHECK_PREFIX = f"repos/{REPOSITORY}/check-runs/"


def _validate_head(run, certificate):
    for key in ("ci_run_id", "ci_attempt"):
        if type(certificate[key]) is not int or certificate[key] <= 0:
            raise AssertionError(key)
    if (run["repository"]["full_name"] != REPOSITORY
            or run["head_repository"]["full_name"] != REPOSITORY
            or run["path"] != ".github/workflows/ci.yml"
            or run["event"] not in ("push", "workflow_dispatch")
            or run["head_branch"] != "main" or run["head_sha"] != certificate["source_commit"]
            or type(run["run_attempt"]) is not int or type(run["id"]) is not int
            or run["id"] != certificate["ci_run_id"] or run["run_attempt"] != certificate["ci_attempt"]
            or run["status"] != "completed" or run["conclusion"] != "success"):
        raise AssertionError("Expected the latest successful main CI run certified by the tag")


def _check_path(job):
    if (job["status"] != "completed" or job["conclusion"] != "cancelled"
            or job.get("runner_name", False) not in (None, "") or job["steps"] != []):
        return None
    prefix = "https://api.github.com/" + CHECK_PREFIX
    url = job.get("check_run_url") or ""
    if not re.fullmatch(re.escape(prefix) + r"[1-9][0-9]*", url):
        return None
    return url.removeprefix("https://api.github.com/")


def collect_ci_history(certificate, *, api_get, paginated):
    """Fetch immutable attempt views and the two current views for offline replay."""
    if not __debug__ or os.environ.get("PYTHONOPTIMIZE"):
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")
    root = f"repos/{REPOSITORY}"
    path = f"{root}/actions/runs/{certificate['ci_run_id']}"
    run = api_get(path)
    _validate_head(run, certificate)
    if api_get(f"{root}/git/ref/tags/main", missing_ok=True) is not None:
        raise AssertionError("Ambiguous main ref")
    attempts = []
    checks = {}
    annotations = {}
    for number in range(1, run["run_attempt"] + 1):
        endpoint = f"{path}/attempts/{number}"
        attempt = api_get(endpoint)
        pages = paginated(endpoint + "/jobs?per_page=100")
        attempts.append({"run": attempt, "jobs": pages})
        if number < run["run_attempt"]:
            for page in pages:
                for job in page["jobs"]:
                    check = _check_path(job)
                    if check:
                        checks[check] = api_get(check)
                        annotations[check] = paginated(check + "/annotations?per_page=100")
    return run, {"attempts": attempts, "check_runs": checks, "annotations": annotations,
                 "latest_jobs": paginated(path + "/jobs?filter=latest&per_page=100"),
                 "main_tag_ref_absent": True}


def _jobs(pages, run_id, number):
    if not isinstance(pages, list) or not pages:
        raise AssertionError("Missing jobs pages")
    total = pages[0]["total_count"]
    if type(total) is not int or total <= 0:
        raise AssertionError("Empty jobs view")
    result = {}
    for page in pages:
        if page["total_count"] != total or not isinstance(page["jobs"], list):
            raise AssertionError("Inconsistent jobs page")
        for job in page["jobs"]:
            job_id = job["id"]
            if (type(job_id) is not int or job_id <= 0 or job_id in result
                    or type(job["run_attempt"]) is not int or job["run_id"] != run_id or job["run_attempt"] != number
                    or not isinstance(job["steps"], list) or job["status"] != "completed"):
                raise AssertionError(f"Invalid job in attempt {number}")
            result[job_id] = job
    if len(result) != total:
        raise AssertionError("Incomplete job listing")
    return result


def _hosted_cancellation(job, history, source):
    """Return the bounded annotation evidence only for a proven runner shortage."""
    path = _check_path(job)
    if not path:
        return None
    check = history["check_runs"].get(path)
    pages = history["annotations"].get(path)
    if not check or not pages or not all(isinstance(page, list) for page in pages):
        raise AssertionError("Missing check run or annotation pages")
    items = [item for page in pages for item in page]
    count = check["output"]["annotations_count"]
    if type(count) is not int or count != len(items):
        raise AssertionError("Incomplete check annotations")
    if (check.get("head_sha") != source or (check.get("app") or {}).get("slug") != "github-actions"
            or str(check.get("id", path.split("/")[-1])) != path.split("/")[-1]):
        return None
    hosted = None
    for item in items:
        message = item["message"]
        if CANCEL.search(" ".join([message, item.get("title") or "", item.get("raw_details") or ""])):
            return None
        if (item["annotation_level"] == "failure" and item["path"] == ".github"
                and "not acquired by runner of type hosted" in message.lower()):
            hosted = {"check": path, "annotations_count": count, "message": " ".join(message.split())[:200]}
    return hosted


def _execution_time(value):
    if not isinstance(value, str) or not re.fullmatch(
            r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})", value):
        raise AssertionError("Expected a timezone-aware execution time")
    return datetime.fromisoformat(value)


def _verify_final_jobs(jobs):
    rows = release_matrix()["include"]
    version = next(row["python"]["version"] for row in rows if row["python"]["label"] == "3.13")
    expected = {name: [] for name in (
        "verify / Select approved native matrix", "verify / Rust quality",
        "verify / Build canonical source distribution",
        f"verify / Frozen-upstream comparisons / {version} / NumPy 2.5.3",
        "verify / Independent sdist / macos-arm64 / 3.13",
        "verify / Independent sdist / macos-arm64 / 3.14t",
        "verify / Independent sdist / linux-musl-arm64 / 3.15",
        "Verify complete native wheel and sdist bundle",
    )}
    for row in rows:
        python = row["python"]
        group = python["label"] if python["free_threaded"] else "3.13-3.15"
        name = f"verify / CPython {group} / {row['platform']['id']}"
        expected.setdefault(name, []).append("Verify wheel / " + python["label"])
    if len(jobs) != 32 or {job["name"] for job in jobs.values()} != expected.keys():
        raise AssertionError("Expected the exact 32 full CI jobs")
    for job in jobs.values():
        steps = [step for step in job["steps"] if step["name"].startswith("Verify wheel / ")]
        if (job["conclusion"] != "success"
                or sorted(step["name"] for step in steps) != sorted(expected[job["name"]])
                or any(step["status"] != "completed" or step["conclusion"] != "success" for step in steps)):
            raise AssertionError(f"Incomplete CI job: {job['name']}")


def validate_ci(run, history, certificate):
    """Replay every attempt. A latest-only listing cannot authorize a release."""
    if not __debug__ or os.environ.get("PYTHONOPTIMIZE"):
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")
    required = {"attempts", "latest_jobs", "check_runs", "annotations", "main_tag_ref_absent"}
    if (not isinstance(history, dict) or not required <= history.keys()
            or not isinstance(history["attempts"], list) or not isinstance(history["check_runs"], dict)
            or not isinstance(history["annotations"], dict)):
        raise AssertionError("Full CI history is required")
    _validate_head(run, certificate)
    final = certificate["ci_attempt"]
    if history["main_tag_ref_absent"] is not True or len(history["attempts"]) != final:
        raise AssertionError("Ambiguous main ref or incomplete attempt history")
    failures = 0
    prior_ids = set()
    prior_success_signatures = set()
    audit = []
    for number, entry in enumerate(history["attempts"], 1):
        attempt = entry["run"]
        if (type(attempt["run_attempt"]) is not int or attempt["run_attempt"] != number or attempt["id"] != run["id"]
                or attempt["head_sha"] != run["head_sha"] or attempt["status"] != "completed"
                or not attempt["conclusion"] or (attempt["conclusion"] == "success") != (number == final)):
            raise AssertionError(f"Unexpected CI attempt {number}")
        boundary = _execution_time(attempt["run_started_at"])
        jobs = _jobs(entry["jobs"], run["id"], number)
        if not prior_ids.isdisjoint(jobs):
            raise AssertionError("Job ID reused across attempts")
        prior_ids.update(jobs)
        signatures = set()
        failed = []
        for job in jobs.values():
            if job["conclusion"] == "success":
                start = _execution_time(job["started_at"])
                end = _execution_time(job["completed_at"])
                signature = (job["name"], start, end, job["runner_name"])
                if start < boundary or end < start or signature in prior_success_signatures:
                    raise AssertionError(f"Invalid or inherited success in attempt {number}: {job['name']}")
                signatures.add(signature)
            elif job["conclusion"] != "skipped":
                failed.append(job)
        prior_success_signatures.update(signatures)
        cancellations = {}
        exempt = False
        if number < final:
            for job in failed:
                evidence = _hosted_cancellation(job, history, run["head_sha"])
                if evidence:
                    cancellations[job["id"]] = evidence
            exempt = (attempt["conclusion"] in {"failure", "cancelled"}
                      and bool(failed) and len(cancellations) == len(failed))
            if not exempt:
                failures += 1
                if failures > 2:
                    raise AssertionError("More than two non-exempt CI failures")
        else:
            if jobs != _jobs(history["latest_jobs"], run["id"], final):
                raise AssertionError("Latest jobs differ from certified attempt")
            _verify_final_jobs(jobs)
        audit.append({"attempt": number, "conclusion": attempt["conclusion"], "jobs": len(jobs),
                      "run_started_at": attempt["run_started_at"], "exempt": exempt,
                      "failed_jobs": [{"id": job["id"], "name": job["name"],
                                       "conclusion": job["conclusion"],
                                       "hosted_cancellation": cancellations.get(job["id"])}
                                      for job in failed]})
    return {"ci_run_id": run["id"], "source_commit": run["head_sha"], "ci_attempt": final,
            "attempts": audit, "non_exempt_failures": failures}


def validate_performance(receipt, certificate, manifest):
    """Require the complete frozen contract on every actual measured CI ABI.

    A signed-off receipt summarizes independently recomputed raw measurements;
    it is not a replacement for that retained raw evidence. Historical tags
    use the verifier frozen at their own source commit.
    """
    if not __debug__ or os.environ.get("PYTHONOPTIMIZE"):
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


def verify_verification_proofs(bundle, manifest):
    """Bind the target interpreters' individual PASS receipts to the certified bytes."""
    if not __debug__ or os.environ.get("PYTHONOPTIMIZE"):
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")
    evidence = json.loads((bundle / "verification-proofs.json").read_bytes())
    if (evidence.get("schema") != "rstimes-verification-proofs-v1"
            or evidence.get("version") != manifest["version"]
            or evidence.get("source_commit") != manifest["source_commit"]
            or len(evidence["proofs"]) != 40):
        raise AssertionError("Invalid verification proof collection")
    matrix = release_matrix()
    validate_matrix(manifest["wheels"], complete=True, matrix=matrix)
    wheels = {matrix_key(wheel["tags"][0]): wheel for wheel in manifest["wheels"]}
    rows = sorted(matrix["include"], key=lambda row: (row["platform"]["id"], row["python"]["label"]))
    for row, proof in zip(rows, evidence["proofs"], strict=True):
        python = row["python"]
        platform = row["platform"]["id"]
        wheel = wheels[python["abi_tag"], platform]
        expected = {
            "schema": "rstimes-wheel-proof-v1", "platform_id": platform,
            "python_minor": python["minor"], "abi_tag": python["abi_tag"], "label": python["label"],
            "free_threaded": python["free_threaded"], "mode": "full", "status": "PASS",
            "wheel": wheel["filename"], "wheel_sha256": wheel["sha256"],
            "native_sha256": wheel["native_sha256"], "version": manifest["version"],
            "gil": [not python["free_threaded"]] * 3,
        }
        lanes = proof.get("lanes")
        if (any(proof.get(key) != value for key, value in expected.items())
                or proof["free_threaded"] is not python["free_threaded"]
                or any(type(value) is not bool for value in proof["gil"])
                or not isinstance(lanes, list) or lanes != sorted(set(lanes))
                or not {"core", "core-polars", "pd3"}.issubset(lanes)):
            raise AssertionError(f"Invalid verification proof for {wheel['filename']}")


def verify_bundle(bundle, certificate):
    """Reject a changed manifest, payload, source or incomplete matrix."""
    if not __debug__ or os.environ.get("PYTHONOPTIMIZE"):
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
    if not __debug__ or os.environ.get("PYTHONOPTIMIZE"):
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
    if not __debug__ or os.environ.get("PYTHONOPTIMIZE"):
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")
    # The publisher reuses the bundle and certificate validators above.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        from github_release import api, api_paginated, check_pre_write_drift, gh
    finally:
        sys.path.pop(0)
    if os.environ["GITHUB_REPOSITORY"] != REPOSITORY:
        raise AssertionError()
    if os.environ["GITHUB_REF_TYPE"] != "tag":
        raise AssertionError()
    tag = os.environ["GITHUB_REF_NAME"]
    reference = api(f"repos/{REPOSITORY}/git/ref/tags/{quote(tag, safe='')}")
    if reference is None:
        raise AssertionError()
    ref = reference["object"]
    if ref["type"] != "tag" or not re.fullmatch(r"[0-9a-f]{40}", ref["sha"]):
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
    run, history = collect_ci_history(certificate, api_get=api, paginated=api_paginated)
    audit = validate_ci(run, history, certificate)
    evidence = Path("evidence")
    evidence.mkdir(exist_ok=True)
    (evidence / "ci-attempt-audit.json").write_text(json.dumps(audit, indent=2) + "\n")
    bundle = Path("bundle")
    if bundle.exists():
        raise AssertionError("Keep earlier download evidence separate")
    gh("run", "download", str(run_id), "--repo", REPOSITORY,
       "--name", f"release-distributions-{run_id}-{attempt}", "--dir", str(bundle))
    manifest = verify_bundle(bundle, certificate)
    verify_verification_proofs(bundle, manifest)
    rechecked_path = Path("evidence/source-rechecked-manifest.json")
    subprocess.run([sys.executable, "-I", "-B", "tools/distribution_manifest.py", "--directory", "bundle/dist",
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
    current = check_pre_write_drift(REPOSITORY, tag, ref["sha"], run_id, attempt,
                                    certificate["source_commit"], api_get=api)
    _validate_head(current, certificate)
    Path("evidence/release-authorization.json").write_text(json.dumps(certificate, indent=2) + "\n")
    with open(os.environ["GITHUB_OUTPUT"], "a") as output:
        output.write(f"tag_object_sha={ref['sha']}\n")
        for key in ("ci_run_id", "ci_attempt", "source_commit", "manifest_sha256"):
            output.write(f"{key}={certificate[key]}\n")


if __name__ == "__main__":
    main()
