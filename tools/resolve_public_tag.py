"""Authenticate an rsTimes release before checkout, then use its frozen matrix."""
import argparse
from contextlib import contextmanager
import hashlib
import importlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.error import HTTPError
from urllib.parse import quote
import urllib.request

if __name__ == "__main__" and (not __debug__ or os.environ.get("PYTHONOPTIMIZE")):
    raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import verify_pypi_distribution as pypi
finally:
    sys.path.pop(0)

_REPO = "AresJef/rsTimes"
_JOBS = {"Resolve the already tested CI bundle", "Publish verified files to GitHub",
         "Publish the same verified files with OIDC"}
_EVIDENCE = "public-select-origin.json"


def _guard():
    if not __debug__ or os.environ.get("PYTHONOPTIMIZE"):
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")


def _api(path):
    request = urllib.request.Request(f"https://api.github.com/repos/{_REPO}{path}")
    request.add_unredirected_header("Authorization", "Bearer " + os.environ["GH_TOKEN"])
    with urllib.request.build_opener(pypi._NoRedirect()).open(request, timeout=30) as response:
        return json.load(response)


def _check_tag(tag):
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+(?:(?:a|b|rc)[0-9]+)?", tag):
        raise ValueError("Invalid release tag")


def _workflow_tag():
    trigger = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())["workflow_run"]
    run_id = trigger["id"]
    attempt = trigger["run_attempt"]
    if any(type(value) is not int or value < 1 for value in (run_id, attempt)):
        raise ValueError("Invalid triggering run")
    path = f"/actions/runs/{run_id}"
    current = _api(path)
    for run in (trigger, current):
        if (run.get("path") != ".github/workflows/publish.yml" or run.get("status") != "completed"
                or run["event"] != "push" or run["conclusion"] != "success" or run.get("pull_requests")
                or run["head_repository"]["full_name"] != _REPO):
            raise ValueError("Untrusted triggering workflow")
    if not re.fullmatch("[0-9a-f]{40}", trigger["head_sha"]):
        raise ValueError("Invalid trigger commit")
    if (current["pull_requests"] != []
            or any(current[key] != trigger[key] for key in ("id", "run_attempt", "head_sha", "head_branch"))):
        raise ValueError("Trigger does not match the completed release run")
    tag = current["head_branch"]
    _check_tag(tag)
    names = set()
    page = 1
    while len(names) < len(_JOBS):
        result = _api(f"{path}/attempts/{attempt}/jobs?per_page=100&page={page}")
        if result["total_count"] != len(_JOBS) or not result["jobs"]:
            raise ValueError("Incomplete release jobs")
        for job in result["jobs"]:
            name = job["name"]
            if (name not in _JOBS or name in names or job["status"] != "completed"
                    or job["conclusion"] != "success"):
                raise ValueError(f"Unexpected or unsuccessful release job: {name}")
            names.add(name)
        page += 1
    try:
        _api("/git/ref/heads/" + quote(tag, safe=""))
    except HTTPError as error:
        if error.code != 404:
            raise
    else:
        raise ValueError("Ambiguous branch and release tag")
    return tag, current["head_sha"]


def _digest(value):
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


def _certificate(tag, annotated, head):
    certificate = json.loads(annotated["message"])
    target = annotated["object"]
    if (annotated["tag"] != tag or certificate["schema"] != "rstimes-verified-release-v1"
            or tag != "v" + certificate["version"] or target["type"] != "commit"
            or not re.fullmatch("[0-9a-f]{40}", target["sha"])
            or target["sha"] != certificate["source_commit"]
            or (head is not None and head != target["sha"])):
        raise ValueError("Tag does not certify this release commit")
    for field in ("ci_run_id", "ci_attempt"):
        value = certificate.get(field)
        if type(value) is not int or value <= 0:
            raise ValueError(f"Invalid release certificate field: {field}")
    if ("performance" in certificate) != ("performance_sha256" in certificate):
        raise ValueError("Incomplete performance declaration")
    if "performance" in certificate:
        receipt = certificate["performance"]
        if not isinstance(receipt, dict) or not receipt or _digest(receipt) != certificate["performance_sha256"]:
            raise ValueError("Invalid certified performance receipt")
    return certificate


def _download(tag, bundle, *names):
    command = ["gh", "release", "download", tag, "--repo", _REPO, "--dir", str(bundle)]
    for name in names:
        command.extend(["--pattern", name])
    subprocess.run(command, check=True, timeout=120)


def _manifest(bundle, certificate):
    expected = certificate["manifest_sha256"]
    if not isinstance(expected, str) or not re.fullmatch("[0-9a-f]{64}", expected):
        raise ValueError("Invalid certified manifest digest")
    manifest, _ = pypi._metadata(bundle, manifest_sha256=expected)
    if any(manifest[key] != certificate[key] for key in ("source_commit", "version")):
        raise ValueError("Manifest does not identify the certified source")
    return manifest


def _asset(bundle, certificate):
    receipt = json.loads(pypi._read_file(bundle / "performance-receipt.json"))
    if _digest(receipt) != certificate["performance_sha256"]:
        raise ValueError("Public performance receipt differs from tag")
    return receipt


def _outputs(**values):
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as stream:
        for name, value in values.items():
            encoded = value if isinstance(value, str) else json.dumps(value, separators=(",", ":"))
            print(f"{name}={encoded}", file=stream)


def verify_origin(output_dir, evidence_dir):
    """Use only the event, GitHub read APIs and independently verified public files."""
    _guard()
    if os.environ["GITHUB_REPOSITORY"] != _REPO:
        raise ValueError("Wrong repository")
    event = os.environ["GITHUB_EVENT_NAME"]
    if event == "workflow_run":
        tag, head = _workflow_tag()
    elif event == "workflow_dispatch":
        tag, head = os.environ["RELEASE_TAG"], None
        _check_tag(tag)
    else:
        raise ValueError("Unsupported trigger")
    ref = _api("/git/ref/tags/" + quote(tag, safe=""))["object"]
    if ref["type"] != "tag" or not re.fullmatch("[0-9a-f]{40}", ref["sha"]):
        raise ValueError("Expected an annotated tag")
    annotated = _api("/git/tags/" + ref["sha"])
    if annotated.get("sha", ref["sha"]) != ref["sha"]:
        raise ValueError("Tag object does not match reference")
    certificate = _certificate(tag, annotated, head)
    source = certificate["source_commit"]
    has_performance = "performance" in certificate
    output_dir.mkdir(parents=True, exist_ok=True)
    _download(tag, output_dir, "release-manifest.json", "SHA256SUMS")
    _manifest(output_dir, certificate)
    if has_performance:
        _download(tag, output_dir, "performance-receipt.json")
        _asset(output_dir, certificate)
    readback = pypi.verify_post(output_dir)
    evidence = {"tag": tag, "source_commit": source, "has_performance": has_performance,
                "certificate": certificate, "pypi_readback": readback}
    evidence_dir.mkdir(parents=True, exist_ok=True)
    (evidence_dir / _EVIDENCE).write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    _outputs(source=source, tag=tag, has_performance=has_performance)


@contextmanager
def _historical_tools(target):
    # Older release_candidate modules also import github_release by bare name.
    names = ("distribution_manifest", "release_candidate", "github_release")
    previous = {name: sys.modules.pop(name, None) for name in names}
    sys.path.insert(0, str(target.resolve() / "tools"))
    try:
        yield
    finally:
        sys.path.pop(0)
        for name, module in previous.items():
            sys.modules.pop(name, None)
            if module is not None:
                sys.modules[name] = module


def _group(rows):
    gil = {}
    threaded = []
    for row in rows:
        platform = row["platform"]
        key = platform["id"]
        runner = "macos-arm64-legacy" if platform["runner"] == "macos-14" else key
        common = {"platform_id": key, "runner_key": runner, "platform": platform,
                  "macos_deployment_target": row.get("macos_deployment_target", "11.0")}
        py = row["python"].copy()
        if py.get("free_threaded", False):
            threaded.append(dict(common, python=py))
        else:
            interpreter = "cp" + py["minor"].replace(".", "")
            py.setdefault("free_threaded", False)
            py.setdefault("label", py["minor"])
            py.setdefault("interpreter_tag", interpreter)
            py.setdefault("abi_tag", interpreter)
            py.setdefault("linux_python", f"/opt/python/{interpreter}-{interpreter}/bin/python")
            group = gil.setdefault(key, dict(common, pythons=[]))
            group["pythons"].append(py)
    return {"include": list(gil.values())}, {"include": threaded}


def prepare_matrix(target_source, bundle_dir, evidence_dir):
    """Validate the certified checkout and group the original release positions."""
    _guard()
    if "GH_TOKEN" in os.environ:
        raise ValueError("Remove GH_TOKEN before loading historical code")
    origin = json.loads((evidence_dir / _EVIDENCE).read_bytes())
    certificate = origin["certificate"]
    source = origin["source_commit"]
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=target_source,
                                   text=True, timeout=30).strip()
    if (head != source or source != certificate["source_commit"]
            or origin["has_performance"] is not ("performance" in certificate)):
        raise ValueError("Checkout or receipt declaration differs from verified origin")
    manifest = _manifest(bundle_dir, certificate)
    with _historical_tools(target_source):
        matrix = importlib.import_module("distribution_manifest")
        matrix.validate_matrix(manifest["wheels"], complete=True)
        rows = matrix.release_matrix()["include"]
        if origin["has_performance"]:
            asset = _asset(bundle_dir, certificate)
            candidate = importlib.import_module("release_candidate")
            candidate.validate_performance(asset, certificate, manifest)
    gil, threaded = _group(rows)
    _outputs(gil_matrix=gil, t_matrix=threaded, has_t=bool(threaded["include"]), source=source)


def main():
    _guard()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", required=True, choices=("verify-origin", "prepare-matrix"))
    parser.add_argument("--output-dir", type=Path, default=Path("bundle"))
    parser.add_argument("--evidence-dir", type=Path, default=Path("evidence"))
    parser.add_argument("--bundle-dir", type=Path, default=Path("bundle"))
    parser.add_argument("--target-source", type=Path)
    args = parser.parse_args()
    if args.phase == "verify-origin":
        verify_origin(args.output_dir, args.evidence_dir)
    else:
        if args.target_source is None:
            parser.error("--target-source is required to prepare the matrix")
        prepare_matrix(args.target_source, args.bundle_dir, args.evidence_dir)


if __name__ == "__main__":
    main()
