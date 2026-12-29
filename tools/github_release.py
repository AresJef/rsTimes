"""Publish only the exact rsTimes bundle that passed the release workflow.

An interrupted upload can add missing original files. Existing release files,
notes and tags are verified and never overwritten or moved.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from urllib.parse import quote

if __name__ == "__main__" and (not __debug__ or os.environ.get("PYTHONOPTIMIZE")):
    raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    from release_candidate import digest_json, validate_optional_performance, verify_bundle
finally:
    sys.path.pop(0)


def gh(*args):
    """Run the authenticated GitHub CLI without exposing its credentials."""
    if not __debug__ or os.environ.get("PYTHONOPTIMIZE"):
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")
    return subprocess.check_output(["gh", *args], text=True)


def api(path, missing_ok=False):
    """Read GitHub JSON; only a real404 may mean an absent release."""
    if not __debug__ or os.environ.get("PYTHONOPTIMIZE"):
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")
    result = subprocess.run(["gh", "api", path], text=True, capture_output=True, check=False)
    if result.returncode:
        if missing_ok and "HTTP 404" in result.stderr:
            return None
        raise RuntimeError(result.stderr)
    return json.loads(result.stdout)


def api_paginated(path):
    """Retain page boundaries for total-count and completeness checks."""
    if not __debug__ or os.environ.get("PYTHONOPTIMIZE"):
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")
    pages = json.loads(gh("api", "--hostname", "github.com", "--method", "GET",
                          "--paginate", "--slurp", path))
    if not isinstance(pages, list) or not pages:
        raise AssertionError(f"Missing API pages for {path}")
    return pages


def check_pre_write_drift(repo, tag, expected_tag_object_sha, expected_ci_run_id,
                          expected_ci_attempt, expected_source_commit, *, api_get=api):
    """Re-read both mutable references immediately before publication."""
    if not __debug__ or os.environ.get("PYTHONOPTIMIZE"):
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")
    root = f"repos/{repo}"
    reference = api_get(f"{root}/git/ref/tags/{quote(tag, safe='')}")
    if (not reference or reference["object"]["type"] != "tag"
            or reference["object"]["sha"] != expected_tag_object_sha):
        raise AssertionError("Annotated tag reference changed")
    annotated = api_get(f"{root}/git/tags/{expected_tag_object_sha}")
    if (not annotated or annotated["object"]["type"] != "commit"
            or annotated["object"]["sha"] != expected_source_commit):
        raise AssertionError("Annotated tag target changed")
    run = api_get(f"{root}/actions/runs/{expected_ci_run_id}")
    if (not run or type(run.get("id")) is not int or run["id"] != expected_ci_run_id
            or type(run.get("run_attempt")) is not int or run["run_attempt"] != expected_ci_attempt
            or run["status"] != "completed" or run["conclusion"] != "success"
            or run["head_sha"] != expected_source_commit
            or run["path"] != ".github/workflows/ci.yml" or run["head_branch"] != "main"):
        raise AssertionError("Certified CI run changed")
    return run


def verify_remote_files(repository, tag, expected, names):
    """Download existing uploaded assets and compare their actual SHA256 bytes."""
    if not __debug__ or os.environ.get("PYTHONOPTIMIZE"):
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")
    if not names:
        return
    with tempfile.TemporaryDirectory() as temporary:
        gh("release", "download", tag, "--repo", repository, "--dir", temporary)
        actual = {path.name for path in Path(temporary).iterdir()}
        if actual != names:
            raise AssertionError((actual, names))
        for name in names:
            if hashlib.sha256((Path(temporary) / name).read_bytes()).hexdigest() != expected[name]:
                raise AssertionError(name)


def verify_release_metadata(release, tag, version, prerelease, notes):
    """Require the expected release state before any asset upload or receipt."""
    if not __debug__ or os.environ.get("PYTHONOPTIMIZE"):
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")
    if not (release["tag_name"] == tag and release["name"] == "rsTimes " + version):
        raise AssertionError()
    if not (release["draft"] is False and release["prerelease"] is prerelease):
        raise AssertionError()
    if release["body"].rstrip("\n") != notes.rstrip("\n"):
        raise AssertionError()


def main():
    """Create or finish the approved tag release, preserving the tested bundle."""
    if not __debug__ or os.environ.get("PYTHONOPTIMIZE"):
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")
    if os.environ["GITHUB_REF_TYPE"] != "tag":
        raise AssertionError()
    repository = os.environ["GITHUB_REPOSITORY"]
    if repository != "AresJef/rsTimes":
        raise AssertionError()
    bundle = Path("bundle")
    tag = os.environ["GITHUB_REF_NAME"]
    reference = api(f"repos/{repository}/git/ref/tags/{tag}")
    if reference is None or reference["object"]["type"] != "tag":
        raise AssertionError("Release requires an annotated tag")
    annotated = api(f"repos/{repository}/git/tags/{reference['object']['sha']}")
    if annotated is None or annotated["object"]["type"] != "commit":
        raise AssertionError()
    certificate = json.loads(annotated["message"])
    if certificate["schema"] != "rstimes-verified-release-v1" or tag != "v" + certificate["version"]:
        raise AssertionError()
    if not (annotated["object"]["sha"] == certificate["source_commit"] == os.environ["GITHUB_SHA"]):
        raise AssertionError()
    expected = {
        "EXPECTED_TAG_OBJECT_SHA": reference["object"]["sha"],
        "EXPECTED_CI_RUN_ID": str(certificate["ci_run_id"]),
        "EXPECTED_CI_ATTEMPT": str(certificate["ci_attempt"]),
        "EXPECTED_SOURCE_COMMIT": certificate["source_commit"],
        "EXPECTED_MANIFEST_SHA256": certificate["manifest_sha256"],
    }
    if any(os.environ.get(key) != value for key, value in expected.items()):
        raise AssertionError("Publication inputs differ from the authorized bundle")

    def recheck():
        check_pre_write_drift(repository, tag, reference["object"]["sha"], certificate["ci_run_id"],
                              certificate["ci_attempt"], certificate["source_commit"], api_get=api)

    manifest = verify_bundle(bundle, certificate)
    version = manifest["version"]
    notes_file = Path("docs/releases") / (tag + ".md")
    notes = notes_file.read_text(encoding='utf-8')
    rows = manifest["wheels"] + manifest["sdists"]
    files = {row["filename"]: bundle / "dist" / row["filename"] for row in rows}
    if len(files) != len(rows):
        raise AssertionError("Duplicate distribution filename")
    expected = {row["filename"]: row["sha256"] for row in rows}
    metadata = ["release-manifest.json", "SHA256SUMS"]
    receipt = validate_optional_performance(certificate, manifest)
    receipt_path = bundle / "performance-receipt.json"
    if receipt is not None:
        if not receipt_path.is_file():
            raise AssertionError("Missing performance receipt")
        if digest_json(json.loads(receipt_path.read_bytes())) != certificate["performance_sha256"]:
            raise AssertionError("Changed performance receipt")
        metadata.append(receipt_path.name)
    elif receipt_path.exists():
        raise AssertionError("Undeclared performance receipt")
    for name in metadata:
        files[name] = bundle / name
        expected[name] = hashlib.sha256(files[name].read_bytes()).hexdigest()
    endpoint = f"repos/{repository}/releases/tags/{tag}"
    release = api(endpoint, missing_ok=True)
    if release is None:
        arguments = ["release", "create", tag, "--repo", repository, "--verify-tag",
                     "--target", manifest["source_commit"], "--title", "rsTimes " + version,
                     "--notes-file", str(notes_file)]
        if manifest["is_prerelease"]:
            arguments.append("--prerelease")
        else:
            arguments.append("--latest")
        recheck()
        gh(*arguments, *(str(path) for path in files.values()))
    else:
        verify_release_metadata(release, tag, version, manifest["is_prerelease"], notes)
        present = {asset["name"] for asset in release["assets"]}
        if not (present <= files.keys()):
            raise AssertionError(present)
        verify_remote_files(repository, tag, expected, present)
        missing = files.keys() - present
        if missing:
            recheck()
            gh("release", "upload", tag, "--repo", repository, *(str(files[name]) for name in sorted(missing)))
    release = api(endpoint)
    if release is None:
        raise AssertionError()
    verify_release_metadata(release, tag, version, manifest["is_prerelease"], notes)
    present = {asset["name"] for asset in release["assets"]}
    if present != files.keys():
        raise AssertionError(present)
    verify_remote_files(repository, tag, expected, present)
    receipt = {"url": release["html_url"], "tag": tag, "source_commit": manifest["source_commit"],
               "files_sha256": expected}
    evidence = Path("evidence")
    evidence.mkdir(exist_ok=True)
    (evidence / "github-release.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(json.dumps(receipt))


if __name__ == "__main__":
    main()
