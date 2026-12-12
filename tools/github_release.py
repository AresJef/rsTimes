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

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    from distribution_manifest import release_matrix
finally:
    sys.path.pop(0)


def gh(*args):
    """Run the authenticated GitHub CLI without exposing its credentials."""
    if not __debug__:
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")
    return subprocess.check_output(["gh", *args], text=True)


def api(path, missing_ok=False):
    """Read GitHub JSON; only a real404 may mean an absent release."""
    if not __debug__:
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")
    result = subprocess.run(["gh", "api", path], text=True, capture_output=True, check=False)
    if result.returncode:
        if missing_ok and "HTTP 404" in result.stderr:
            return None
        raise RuntimeError(result.stderr)
    return json.loads(result.stdout)


def verify_remote_files(repository, tag, expected, names):
    """Download existing uploaded assets and compare their actual SHA256 bytes."""
    if not __debug__:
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
    if not __debug__:
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")
    if not (release["tag_name"] == tag and release["name"] == "rsTimes " + version):
        raise AssertionError()
    if not (release["draft"] is False and release["prerelease"] is prerelease):
        raise AssertionError()
    if release["body"].rstrip("\n") != notes.rstrip("\n"):
        raise AssertionError()


def main():
    """Create or finish the approved tag release, preserving the tested bundle."""
    if not __debug__:
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")
    if os.environ["GITHUB_REF_TYPE"] != "tag":
        raise AssertionError()
    repository = os.environ["GITHUB_REPOSITORY"]
    if repository != "AresJef/rsTimes":
        raise AssertionError()
    bundle = Path("bundle")
    manifest = json.loads((bundle / "release-manifest.json").read_text(encoding='utf-8'))
    if not (len(manifest["wheels"]) == len(release_matrix()["include"]) and len(manifest["sdists"]) == 1):
        raise AssertionError()
    if manifest["source_commit"] != os.environ["GITHUB_SHA"]:
        raise AssertionError()
    version = manifest["version"]
    tag = "v" + version
    if os.environ["GITHUB_REF_NAME"] != tag:
        raise AssertionError()
    notes_file = Path("docs/releases") / (tag + ".md")
    notes = notes_file.read_text(encoding='utf-8')
    files = {row["filename"]: bundle / "dist" / row["filename"]
             for row in manifest["wheels"] + manifest["sdists"]}
    expected = {row["filename"]: row["sha256"] for row in manifest["wheels"] + manifest["sdists"]}
    for name, path in files.items():
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected[name]:
            raise AssertionError(name)
    for name in ("release-manifest.json", "SHA256SUMS", "performance-receipt.json"):
        files[name] = bundle / name
        expected[name] = hashlib.sha256(files[name].read_bytes()).hexdigest()
    reference = api(f"repos/{repository}/git/ref/tags/{tag}")
    if reference is None:
        raise AssertionError()
    ref = reference["object"]
    if ref["type"] == "tag":
        annotated = api(f"repos/{repository}/git/tags/{ref['sha']}")
        if annotated is None:
            raise AssertionError()
        ref = annotated["object"]
    if not (ref["type"] == "commit" and ref["sha"] == manifest["source_commit"]):
        raise AssertionError()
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
        gh(*arguments, *(str(path) for path in files.values()))
    else:
        verify_release_metadata(release, tag, version, manifest["is_prerelease"], notes)
        present = {asset["name"] for asset in release["assets"]}
        if not (present <= files.keys()):
            raise AssertionError(present)
        verify_remote_files(repository, tag, expected, present)
        missing = files.keys() - present
        if missing:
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
