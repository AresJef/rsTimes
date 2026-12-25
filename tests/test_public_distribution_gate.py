"""Offline checks for public package identity and trusted release selection."""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from textwrap import dedent
import time
from urllib.error import HTTPError, URLError
import urllib.request

import pytest

from rstimes_test_support.packaging import HISTORICAL, VERSION, complete_performance_receipt
from rstimes_test_support.subproc import run_isolated_python

pytestmark = [pytest.mark.core, pytest.mark.heavy]
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
try:
    import github_release as publisher
    import verify_pypi_distribution as index
    import resolve_public_tag as selector
finally:
    sys.path.pop(0)

SOURCE = "a" * 40
TAG = "v1.2.0"
REPO = "AresJef/rsTimes"
SDIST = "rstimes-1.2.0.tar.gz"
DATA = b"public source bytes"
URL = "https://files.pythonhosted.org/packages/" + SDIST
PYPI = "https://pypi.org/pypi/rsTimes/1.2.0/json"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def write_metadata(bundle, manifest):
    (bundle / "release-manifest.json").write_text(json.dumps(manifest))
    rows = manifest["wheels"] + manifest["sdists"]
    sums = "".join(f"{row['sha256']}  dist/{row['filename']}\n" for row in rows)
    (bundle / "SHA256SUMS").write_bytes(sums.encode())


@pytest.fixture
def distributions(tmp_path):
    dist = tmp_path / "dist"
    dist.mkdir()
    rows = []
    urls = []
    for number in range(41):
        name = SDIST if number == 40 else f"rstimes-1.2.0-{number}.whl"
        data = DATA if name == SDIST else name.encode()
        (dist / name).write_bytes(data)
        rows.append({"filename": name, "sha256": digest(data), "size": len(data)})
        urls.append({"filename": name, "digests": {"sha256": digest(data)}, "size": len(data),
                     "url": URL if name == SDIST else URL + ".whl", "yanked": False,
                     "packagetype": "sdist" if name == SDIST else "bdist_wheel"})
    write_metadata(tmp_path, {"source_commit": SOURCE, "version": "1.2.0",
                              "wheels": rows[:-1], "sdists": rows[-1:]})
    return urls


def http_error(code):
    return HTTPError(PYPI, code, "offline", {}, None)


def responses(*values, version="1.2.0"):
    pending = iter(values)

    def open_url(url, *, timeout):
        value = next(pending)
        if isinstance(value, Exception):
            raise value
        if isinstance(value, bytes):
            assert url == URL
            return io.BytesIO(value)
        assert url == f"https://pypi.org/pypi/rsTimes/{version}/json"
        return io.BytesIO(json.dumps({"urls": value}).encode())

    return open_url


@pytest.mark.parametrize("count", [0, 2, 41])
def test_preflight_reports_exact_upload_gap(tmp_path, distributions, count):
    remote = distributions[:count] if count else http_error(404)
    result = index.verify_pre(tmp_path, opener=responses(remote))
    names = [row["filename"] for row in distributions]
    assert result == {"stage": "pre", "version": "1.2.0", "all_present": count == 41,
                      "present": sorted(names[:count]), "missing": sorted(names[count:])}


@pytest.mark.parametrize("change", ["extra", "tampered", "traversal", "link", "sums"])
def test_preflight_rejects_local_changes_before_request(tmp_path, distributions, change):
    dist = tmp_path / "dist"
    if change == "extra":
        (dist / "other").touch()
    elif change == "tampered":
        (dist / SDIST).write_bytes(b"wrong")
    elif change == "link":
        (dist / SDIST).rename(tmp_path / SDIST)
        (dist / SDIST).symlink_to(tmp_path / SDIST)
    elif change == "traversal":
        manifest = json.loads((tmp_path / "release-manifest.json").read_bytes())
        manifest["sdists"][0]["filename"] = "../" + SDIST
        write_metadata(tmp_path, manifest)
    else:
        (tmp_path / "SHA256SUMS").write_bytes(b"")
    with pytest.raises(ValueError):
        index.verify_pre(tmp_path, opener=responses())


@pytest.mark.parametrize("change", ["extra", "sha", "size", "yanked", "duplicate", "host", "auth", "http"])
def test_remote_conflicts_are_terminal(tmp_path, distributions, change):
    source = distributions[-1]
    if change == "extra":
        distributions.append(dict(source, filename="unexpected.tar.gz"))
    elif change == "duplicate":
        distributions.append(source)
    elif change == "sha":
        source["digests"]["sha256"] = "0" * 64
    elif change == "size":
        source["size"] += 1
    elif change == "yanked":
        source["yanked"] = True
    else:
        source["url"] = {"host": URL.replace(".org", ".org.invalid"),
                         "auth": "https://user@files.pythonhosted.org/file",
                         "http": URL.replace("https:", "http:")}[change]
    if change in ("extra", "sha", "yanked", "duplicate"):
        with pytest.raises(ValueError):
            index.verify_pre(tmp_path, opener=responses(distributions))
    with pytest.raises(ValueError):
        index.verify_post(tmp_path, opener=responses(distributions), sleep=pytest.fail)


def test_readback_retries_only_transient_failures(tmp_path, distributions):
    delays = []
    opener = responses(http_error(404), distributions[:-1], URLError(TimeoutError()),
                       http_error(503), distributions, TimeoutError(), distributions, DATA)
    result = index.verify_post(tmp_path, opener=opener, sleep=delays.append)
    assert delays == [15.0] * 5
    assert result["files_verified"] == 41 and result["attempts"] == 6
    assert result["sdist"] == {"filename": SDIST, "size": len(DATA), "sha256": digest(DATA)}


def test_readback_exhaustion_and_permanent_failures(tmp_path, distributions):
    delays = []
    with pytest.raises(RuntimeError):
        index.verify_post(tmp_path, opener=responses([], []), sleep=delays.append, max_attempts=2)
    assert delays == [15.0]
    with pytest.raises(ValueError):
        index.verify_post(tmp_path, opener=responses(distributions, b"x" * len(DATA)), sleep=pytest.fail)
    with pytest.raises(HTTPError):
        index.verify_pre(tmp_path, opener=responses(http_error(403)))
    with pytest.raises(HTTPError):
        index.verify_post(tmp_path, opener=responses(http_error(403)), sleep=pytest.fail)


@pytest.fixture
def origin(tmp_path, distributions, monkeypatch):
    run = {"id": 23, "run_attempt": 2, "head_branch": TAG, "head_sha": SOURCE,
           "head_repository": {"full_name": REPO}, "path": ".github/workflows/publish.yml",
           "event": "push", "status": "completed", "conclusion": "success", "pull_requests": []}
    event = tmp_path / "event"
    event.write_text(json.dumps({"workflow_run": run}))
    output = tmp_path / "outputs"
    for key, value in {"GITHUB_EVENT_NAME": "workflow_run", "GITHUB_REPOSITORY": REPO,
                       "GITHUB_EVENT_PATH": str(event), "RELEASE_TAG": TAG,
                       "GITHUB_OUTPUT": str(output)}.items():
        monkeypatch.setenv(key, value)
    certificate = {"schema": "rstimes-verified-release-v1", "version": "1.2.0",
                   "source_commit": SOURCE, "ci_run_id": 1, "ci_attempt": 2,
                   "manifest_sha256": digest((tmp_path / "release-manifest.json").read_bytes())}
    jobs = [{"name": name, "status": "completed", "conclusion": "success"} for name in (
        "Resolve the already tested CI bundle", "Publish verified files to GitHub",
        "Publish the same verified files with OIDC")]
    downloads = []
    state = {"run": run, "jobs": jobs, "branch": False, "certificate": certificate,
             "downloads": downloads, "asset": None}

    def api(path):
        if path == "/actions/runs/23":
            return run
        if path.startswith("/actions/runs/23/attempts/2/jobs?per_page=100"):
            page = 2 if path.endswith("&page=2") else 1
            return {"total_count": len(jobs), "jobs": jobs[:2] if page == 1 else jobs[2:]}
        if path == "/git/ref/heads/" + TAG:
            if state["branch"]:
                return {"object": {"type": "commit", "sha": SOURCE}}
            raise http_error(404)
        if path == "/git/ref/tags/" + TAG:
            return {"object": {"type": "tag", "sha": "b" * 40}}
        if path == "/git/tags/" + "b" * 40:
            return {"tag": TAG, "message": json.dumps(certificate),
                    "object": {"type": "commit", "sha": SOURCE}}
        pytest.fail(path)

    def download(command, *, check, timeout):
        assert command[:6] == ["gh", "release", "download", TAG, "--repo", REPO]
        directory = Path(command[command.index("--dir") + 1])
        for pos, arg in enumerate(command):
            if arg == "--pattern":
                name = command[pos + 1]
                downloads.append(name)
                if name == "performance-receipt.json":
                    if state["asset"] is not None:
                        (directory / name).write_text(json.dumps(state["asset"]))
                else:
                    (directory / name).write_bytes((tmp_path / name).read_bytes())

    verify = index.verify_post
    monkeypatch.setattr(selector, "_api", api)
    monkeypatch.setattr(subprocess, "run", download)
    monkeypatch.setattr(index, "verify_post", lambda path: verify(path, opener=responses(distributions, DATA)))
    return state


@pytest.mark.parametrize("change", ["path", "trigger-path", "trigger-status", "fork", "pr", "pulls", "branch", "attempt", "sha",
                                    "missing", "skipped", "extra", "duplicate", "wrong-name"])
def test_rejects_untrusted_automatic_origin(tmp_path, origin, change):
    run = origin["run"]
    jobs = origin["jobs"]
    if change in ("trigger-path", "trigger-status"):
        field = change.removeprefix("trigger-")
        (tmp_path / "event").write_text(json.dumps({"workflow_run": dict(run, **{field: "invalid"})}))
    elif change == "path":
        run["path"] = ".github/workflows/ci.yml"
    elif change == "fork":
        run["head_repository"]["full_name"] = "fork/rsTimes"
    elif change == "pr":
        run["event"] = "pull_request"
    elif change == "pulls":
        run["pull_requests"] = [{"number": 1}]
    elif change == "branch":
        origin["branch"] = True
    elif change == "attempt":
        run["run_attempt"] += 1
    elif change == "sha":
        run["head_sha"] = "c" * 40
    elif change == "missing":
        jobs.pop()
    elif change == "skipped":
        jobs[-1]["conclusion"] = "skipped"
    elif change == "extra":
        jobs.append(dict(jobs[0], name="extra"))
    elif change == "duplicate":
        jobs[-1] = jobs[0]
    else:
        jobs[-1]["name"] = "pypi"
    with pytest.raises(ValueError):
        selector.verify_origin(tmp_path / "bundle", tmp_path)
    assert not origin["downloads"] and not (tmp_path / "outputs").exists()


@pytest.mark.parametrize("event", ["workflow_run", "workflow_dispatch"])
@pytest.mark.parametrize("field", ["ci_run_id", "ci_attempt"])
@pytest.mark.parametrize("value", [pytest.param(..., id="missing"), True, 0, -1, 1.0, "1", None])
def test_invalid_ci_certificate_stops_before_download(tmp_path, origin, monkeypatch, event, field, value):
    monkeypatch.setenv("GITHUB_EVENT_NAME", event)
    certificate = origin["certificate"]
    if value is ...:
        del certificate[field]
    else:
        certificate[field] = value
    with pytest.raises(ValueError):
        selector.verify_origin(tmp_path / "bundle", tmp_path)
    if origin["downloads"]:
        pytest.fail(f"Downloaded files with invalid {field}: {origin['downloads']}")


@pytest.mark.parametrize("manual", [False, True])
def test_verified_origin_requires_public_receipt_only_when_declared(tmp_path, origin, manual, monkeypatch):
    expected = ["release-manifest.json", "SHA256SUMS"]
    if manual:
        monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
        origin["asset"] = {"b": 1, "a": 2}
        origin["certificate"].update(performance=origin["asset"], performance_sha256=digest(b'{"a":2,"b":1}'))
        expected.append("performance-receipt.json")
    monkeypatch.setattr(sys, "argv", ["resolve_public_tag.py", "--phase", "verify-origin",
                                     "--output-dir", str(tmp_path / "bundle"), "--evidence-dir", str(tmp_path)])
    selector.main()
    evidence = json.loads((tmp_path / "public-select-origin.json").read_bytes())
    assert evidence["certificate"] == origin["certificate"]
    assert evidence["pypi_readback"]["sdist"]["sha256"] == digest(DATA)
    assert evidence["has_performance"] is manual
    assert origin["downloads"] == expected
    assert (tmp_path / "outputs").read_text().splitlines() == [
        f"source={SOURCE}", f"tag={TAG}", f"has_performance={str(manual).lower()}"]


@pytest.mark.parametrize("change", [
    "missing", "tampered", "performance", "performance_sha256", "digest",
    "null-receipt", "empty-receipt", "null-digest", "empty-digest",
])
def test_public_receipt_cannot_be_substituted(tmp_path, origin, change):
    cert = origin["certificate"]
    cert.update(performance={"ok": True}, performance_sha256=digest(b'{"ok":true}'))
    if change in ("performance", "performance_sha256"):
        del cert[change]
    elif change in ("null-receipt", "empty-receipt"):
        cert["performance"] = None if change == "null-receipt" else {}
    elif change in ("null-digest", "empty-digest"):
        cert["performance_sha256"] = None if change == "null-digest" else ""
    elif change == "digest":
        cert["performance_sha256"] = "0" * 64
    elif change == "tampered":
        origin["asset"] = {"ok": False}
    with pytest.raises((ValueError, FileNotFoundError)):
        selector.verify_origin(tmp_path / "bundle", tmp_path)
    assert not (tmp_path / "public-select-origin.json").exists()
    if change in ("missing", "tampered"):
        assert origin["downloads"][-1] == "performance-receipt.json"
    else:
        assert not origin["downloads"]


@pytest.mark.parametrize("tag", ["main", SOURCE, "v1.2.0/other", "v1..2.0", "v1.2.0\n"])
def test_dispatch_accepts_only_release_tags(tmp_path, origin, monkeypatch, tag):
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
    monkeypatch.setenv("RELEASE_TAG", tag)
    with pytest.raises(ValueError):
        selector.verify_origin(tmp_path / "bundle", tmp_path)
    assert not origin["downloads"]


# Pin the objects before executing any historical Python, independently of local refs.
HISTORY = {
    "v0.2.0b1": "f8a24199540989b94cb933d0e4ebb3db1ea7c494",
    "v0.2.0b2": "96a10864a985a2c645dac476fc94b9e7720359fe",
    "v0.2.0b3": "57c9590fe163065bdfc93f7981400a67806fd80f",
    "v1.0.0": "915480e175d8d41dab7c4ba050e72e1e409550b2",
    "v1.1.0": "c370da6e31ffb06ec7bddc8f0260752c67492745",
    "v1.1.1": "0a496e563cb6d21e98c3acdc5f7d03caf12d3d1b",
    "v1.1.2": "3e67ef1b278dd880e5ca1d6b4a98ce4d7160b323",
    "v1.2.0": "1c646ea86bf21b22dd38878fe03b0e17d4d20236",
}

HISTORY_FILES = ("tools/distribution_manifest.py", "tools/release_candidate.py",
                 "tools/github_release.py", ".github/native-matrix.json")


def history_paths(tag):
    if tag == "v0.2.0b1":
        return ()
    if tag in ("v0.2.0b2", "v1.1.2", "v1.2.0"):
        return HISTORY_FILES
    return (*HISTORY_FILES, ".github/release-performance-contract.json")


OFFLINE_GIT = """
import os
from pathlib import Path
import subprocess
import sys

os.environ["GIT_NO_LAZY_FETCH"] = "1"
os.environ["GIT_ALLOW_PROTOCOL"] = ""
"""

SNAPSHOT = OFFLINE_GIT + """
def git(*args):
    return subprocess.check_output(["git", *args], timeout=10)

tag, pinned, directory, *paths = sys.argv[1:]
if git("rev-parse", "refs/tags/" + tag).decode().strip() != pinned:
    raise ValueError(tag)
print(git("cat-file", "tag", pinned).decode())
for path in paths:
    target = Path(directory, path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(git("cat-file", "blob", pinned + ":" + path))
"""


def read_snapshot(root, tag, pinned, target):
    return run_isolated_python("-c", SNAPSHOT, tag, pinned, target, *history_paths(tag), cwd=root)


def historical_wheels(config, certificate):
    receipt = certificate.get("performance", {})
    wheels = []
    for group in ("pythons", "free_threaded_pythons"):
        for py in config.get(group, []):
            interpreter = "cp" + py["minor"].replace(".", "")
            abi = interpreter + ("t" if group == "free_threaded_pythons" else "")
            for platform in config["platforms"]:
                target = platform.get("wheel_platform")
                if not target:
                    target = "macosx_11_0" + platform["wheel_suffix"]
                    if abi.endswith("t") and platform["id"] == "macos-x86_64":
                        target = "macosx_14_0_x86_64"
                tag = f"{interpreter}-{abi}-{target}"
                filename = f"rstimes-{certificate['version']}-{tag}.whl"
                artifact = {}
                if platform["id"] == "macos-arm64":
                    artifact = receipt.get("artifacts", {}).get(abi, {})
                    if abi == "cp313" and certificate["version"] == "0.2.0b2":
                        artifact = receipt
                wheels.append({"filename": filename, "tags": [tag], "size": len(filename.encode()),
                               "sha256": artifact.get("wheel_sha256", digest(filename.encode())),
                               "native_sha256": artifact.get("native_sha256", "0" * 64)})
    return wheels


def check_positions(tag, gil, threaded):
    legacy = tag == "v0.2.0b2"
    minors = ["3.13", "3.14", "3.15"]
    if tag != "v1.2.0":
        minors.insert(0, "3.12")
    platforms = {"macos-arm64", "macos-x86_64", "windows-arm64", "windows-x86_64",
                 "linux-x86_64", "linux-arm64", "linux-musl-x86_64", "linux-musl-arm64"}
    assert len(gil) == 8 and {row["platform_id"] for row in gil} == platforms
    for row in gil:
        key = row["platform_id"]
        assert row["runner_key"] == ("macos-arm64-legacy" if legacy and key == "macos-arm64" else key)
        assert row["platform"]["id"] == key and row["macos_deployment_target"]
        assert {"arch", "container"} <= row["platform"].keys()
        assert [py["label"] for py in row["pythons"]] == minors
        for py in row["pythons"]:
            assert py["version"].startswith(py["minor"] + ".")
            abi = "cp" + py["minor"].replace(".", "")
            assert py["linux_python"] == f"/opt/python/{abi}-{abi}/bin/python"
            assert py["abi_tag"] == abi and py["free_threaded"] is False
    assert len(threaded) == (0 if legacy else 16)
    assert {(row["platform_id"], row["python"]["label"]) for row in threaded} == {
        (key, label) for key in platforms for label in ([] if legacy else ["3.14t", "3.15t"])}
    for row in threaded:
        assert row["runner_key"] == row["platform_id"] == row["platform"]["id"]
        assert {"arch", "container", "manylinux", "target"} <= row["platform"].keys()
        assert {"version", "minor", "abi_tag", "linux_interpreter", "linux_python"} <= row["python"].keys()
        assert row["macos_deployment_target"]
    total = sum(len(row["pythons"]) for row in gil) + len(threaded)
    assert total == (32 if legacy else 40 if tag == "v1.2.0" else 48)


def matrix_fixture(tag):
    config = json.loads((ROOT / ".github/native-matrix.json").read_bytes())
    if tag != TAG:
        config["pythons"].insert(0, {"minor": "3.12", "version": "3.12.10"})
    if tag == "v0.2.0b2":
        del config["free_threaded_pythons"]
        for platform in config["platforms"]:
            if platform["id"] == "macos-arm64":
                platform["runner"] = "macos-14"
    rows = [{"platform": platform, "python": py}
            for py in config["pythons"] for platform in config["platforms"]]
    for py in config.get("free_threaded_pythons", []):
        for platform in config["platforms"]:
            rows.append({"platform": platform,
                         "python": dict(py, free_threaded=True, label=py["minor"] + "t")})
    for row in rows:
        py = row["python"]
        if py.get("free_threaded"):
            interpreter = "cp" + py["minor"].replace(".", "")
            py.update(abi_tag=interpreter + "t", linux_interpreter="python" + py["label"],
                      linux_python=f"/opt/python/{interpreter}-{interpreter}t/bin/python")
    gil, threaded = selector._group(rows)
    check_positions(tag, gil["include"], threaded["include"])


@pytest.mark.parametrize("case", ["no-performance", "valid-performance", "missing-wheel",
                                  "bad-measurement", "changed-asset"])
def test_current_release_prepare_matrix(tmp_path, monkeypatch, case):
    target = tmp_path / "target"
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    for relative in ("tools/distribution_manifest.py", "tools/release_candidate.py", ".github/native-matrix.json"):
        path = target / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / relative, path)

    cert = {"version": VERSION, "source_commit": SOURCE, "ci_run_id": 1, "ci_attempt": 2}
    declared = case not in ("no-performance", "missing-wheel")
    if declared:
        # Project the frozen contract onto the five ABIs in the current matrix.
        contract = json.loads(HISTORICAL.read_bytes())
        contract["version"] = VERSION
        del contract["baseline_artifacts"]["cp312"]
        contract["required_cases"] = [row for row in contract["required_cases"] if row["abi"] != "cp312"]
        (target / ".github/release-performance-contract.json").write_text(json.dumps(contract))
        receipt, _, _ = complete_performance_receipt(contract)
        if case == "bad-measurement":
            receipt["items"][0]["precision_pct"] = contract["limits_pct"]["precision_pct"] + 1
        encoded = json.dumps(receipt, sort_keys=True, separators=(",", ":")).encode()
        cert.update(performance=receipt, performance_sha256=digest(encoded))
        (bundle / "performance-receipt.json").write_bytes(b"{}" if case == "changed-asset" else encoded)

    config = json.loads((target / ".github/native-matrix.json").read_bytes())
    wheels = historical_wheels(config, cert)
    assert len(wheels) == 40
    if case == "missing-wheel":
        wheels.pop()
    write_metadata(bundle, {"source_commit": SOURCE, "version": VERSION, "wheels": wheels,
                            "sdists": [{"filename": SDIST, "sha256": digest(DATA), "size": len(DATA)}]})
    cert["manifest_sha256"] = digest((bundle / "release-manifest.json").read_bytes())
    origin = {"source_commit": SOURCE, "certificate": cert, "has_performance": declared}
    (tmp_path / "public-select-origin.json").write_text(json.dumps(origin))
    output = tmp_path / "outputs"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.delenv("GH_TOKEN", raising=False)

    def read_head(command, *, cwd, text, timeout):
        if command != ["git", "rev-parse", "HEAD"] or cwd != target:
            pytest.fail("Unexpected checkout query")
        return SOURCE + "\n"

    monkeypatch.setattr(subprocess, "check_output", read_head)
    monkeypatch.setattr(sys, "argv", ["resolve_public_tag.py", "--phase", "prepare-matrix",
                                     "--target-source", str(target), "--bundle-dir", str(bundle),
                                     "--evidence-dir", str(tmp_path)])
    if case in ("missing-wheel", "bad-measurement", "changed-asset"):
        with pytest.raises(ValueError if case == "changed-asset" else AssertionError):
            selector.main()
        assert not output.exists()
        return
    selector.main()
    values = dict(line.split("=", 1) for line in output.read_text().splitlines())
    assert values["source"] == SOURCE and values["has_t"] == "true"
    check_positions(TAG, json.loads(values["gil_matrix"])["include"], json.loads(values["t_matrix"])["include"])


# A source archive can be nested inside a different checkout. Probe the actual
# root and object store without fetching or relaxing Git's ownership checks.
HISTORY_PROBE = OFFLINE_GIT + """
def git(*args, data=None):
    return subprocess.check_output(["git", *args], input=data, text=True, timeout=10).splitlines()


try:
    root, shallow = git("rev-parse", "--show-toplevel", "--is-shallow-repository")
    if Path(root).resolve() != Path.cwd() or shallow != "false":
        sys.exit(2)
    objects = git("cat-file", "--batch-check=%(objecttype)", data="\\n".join(sys.argv[1:]) + "\\n")
except (FileNotFoundError, subprocess.CalledProcessError):
    sys.exit(2)
if any(result.endswith(" missing") for result in objects):
    sys.exit(2)
for spec, actual in zip(sys.argv[1:], objects, strict=True):
    expected = "blob" if ":" in spec else "tag"
    if actual != expected:
        sys.exit(f"{spec}: got {actual}, expected {expected}")
"""


def matrix_cases(root, history):
    cases = [pytest.param(tag, False, id=f"layout-{tag}")
             for tag in ("v0.2.0b2", "v0.2.0b3", "v1.2.0")]
    refs = [f"refs/tags/{tag}" for tag in history]
    blobs = [f"{pinned}:{path}" for tag, pinned in history.items() for path in history_paths(tag)]
    probe = run_isolated_python("-c", HISTORY_PROBE, *refs, *history.values(), *blobs, cwd=root)
    if probe.returncode == 2:
        return cases
    if probe.returncode:
        print(probe.stderr, file=sys.stderr)
        probe.check_returncode()
    cases.extend(pytest.param(tag, True, id=f"git-{tag}") for tag in history)
    return cases


def annotated_tag(tag, snapshot):
    assert snapshot.returncode == 0, snapshot.stderr
    headers, message = snapshot.stdout.split("\n\n", 1)
    source = headers.splitlines()[0].removeprefix("object ")
    assert f"tag {tag}" in headers.splitlines()
    annotated = {"tag": tag, "message": message, "object": {"type": "commit", "sha": source}}
    return source, annotated


def test_non_shallow_partial_clone_stays_offline(tmp_path, monkeypatch):
    # Build a tiny local origin even when pytest itself runs from a source archive.
    monkeypatch.delenv("GIT_TEST_ASSUME_DIFFERENT_OWNER", raising=False)
    monkeypatch.delenv("GIT_NO_LAZY_FETCH", raising=False)
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    origin = tmp_path / "origin"
    clone = tmp_path / "partial"
    origin.mkdir()
    for path in history_paths(TAG):
        file = origin / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(path)
    setup = run_isolated_python("-c", """
from pathlib import Path
import subprocess
import sys

def git(*args):
    return subprocess.check_output(["git", *args], text=True, timeout=10).strip()

git("init", "-q")
git("config", "user.name", "Fixture")
git("config", "user.email", "fixture@example.org")
git("config", "uploadpack.allowFilter", "true")
git("add", ".")
git("commit", "-qm", "fixture")
git("tag", "-a", sys.argv[1], "-m", "invalid certificate")
git("tag", "-a", "other", "-m", "different tag")
git("clone", "--filter=blob:none", "--no-checkout", Path.cwd().as_uri(), sys.argv[2])
assert git("-C", sys.argv[2], "rev-parse", "--is-shallow-repository") == "false"
print(git("rev-parse", sys.argv[1], "other"))
""", TAG, clone, cwd=origin)
    assert setup.returncode == 0, setup.stderr
    pinned, other = setup.stdout.splitlines()
    layouts = ["layout-v0.2.0b2", "layout-v0.2.0b3", "layout-v1.2.0"]
    assert [case.id for case in matrix_cases(origin, {TAG: other})] == [*layouts, f"git-{TAG}"]
    source, annotated = annotated_tag(TAG, read_snapshot(origin, TAG, pinned, tmp_path / "invalid"))
    with pytest.raises(json.JSONDecodeError):
        selector._certificate(TAG, annotated, source)
    mismatch = read_snapshot(origin, TAG, other, tmp_path / "wrong")
    assert mismatch.returncode != 0 and f"ValueError: {TAG}" in mismatch.stderr

    # Keep the pinned annotation and its files, but point the ref at the same commit.
    run_isolated_python("-c", """
import subprocess
import sys
subprocess.run(["git", "tag", "-f", *sys.argv[1:]], check=True, timeout=10)
""", TAG, source, cwd=origin, check=True)
    with pytest.raises(subprocess.CalledProcessError) as lightweight:
        matrix_cases(origin, {TAG: pinned})
    assert lightweight.value.returncode != 2
    assert f"refs/tags/{TAG}" in lightweight.value.stderr
    assert "commit" in lightweight.value.stderr and "tag" in lightweight.value.stderr.split()

    trace = tmp_path / "git.trace"
    monkeypatch.setenv("GIT_TRACE", str(trace))
    objects = clone / ".git/objects"
    before = set(objects.rglob("*"))
    assert [case.id for case in matrix_cases(clone, {TAG: pinned})] == layouts
    missing = read_snapshot(clone, TAG, pinned, tmp_path / "missing")
    assert missing.returncode != 0 and history_paths(TAG)[0] in missing.stderr
    log = trace.read_text()
    assert "--batch-check=%(objecttype)" in log and "cat-file blob" in log
    assert not re.search(r"\bgit\b.*\bfetch\b", log)
    assert set(objects.rglob("*")) == before


@pytest.mark.parametrize("tag, replay", matrix_cases(ROOT, HISTORY))
def test_release_matrix_compatibility(tag, replay, tmp_path, monkeypatch):
    if not replay:
        matrix_fixture(tag)
        return
    target = tmp_path / "target"
    snapshot = read_snapshot(ROOT, tag, HISTORY[tag], target)
    source, annotated = annotated_tag(tag, snapshot)
    if tag == "v0.2.0b1":
        with pytest.raises(ValueError):
            selector._certificate(tag, annotated, source)
        return
    cert = selector._certificate(tag, annotated, source)
    config = json.loads((target / ".github/native-matrix.json").read_bytes())
    manifest = {"source_commit": source, "version": tag[1:], "wheels": historical_wheels(config, cert),
                "sdists": [{"filename": f"rstimes-{tag[1:]}.tar.gz", "sha256": digest(DATA), "size": len(DATA)}]}
    write_metadata(tmp_path, manifest)
    remote = [{"filename": wheel["filename"], "digests": {"sha256": wheel["sha256"]},
               "size": wheel["size"], "yanked": False, "packagetype": "bdist_wheel"} for wheel in manifest["wheels"]]
    remote.append({"filename": manifest["sdists"][0]["filename"], "digests": {"sha256": digest(DATA)},
                   "size": len(DATA), "yanked": False, "packagetype": "sdist", "url": URL})
    readback = index.verify_post(tmp_path, opener=responses(remote, DATA, version=tag[1:]))
    assert readback["files_verified"] == len(manifest["wheels"]) + 1
    # Release archives live outside Git. Bind the offline manifest only after
    # checking the original annotated certificate and its performance digest.
    cert["manifest_sha256"] = digest((tmp_path / "release-manifest.json").read_bytes())
    origin = {"source_commit": source, "certificate": cert, "has_performance": "performance" in cert}
    (tmp_path / "public-select-origin.json").write_text(json.dumps(origin))
    if "performance" in cert:
        (tmp_path / "performance-receipt.json").write_text(json.dumps(cert["performance"]))
    output = tmp_path / "outputs"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.delenv("GH_TOKEN", raising=False)

    def snapshot_head(command, *, cwd, text, timeout):
        assert command == ["git", "rev-parse", "HEAD"] and cwd == target
        return source + "\n"

    monkeypatch.setattr(subprocess, "check_output", snapshot_head)
    monkeypatch.setattr(sys, "argv", ["resolve_public_tag.py", "--phase", "prepare-matrix",
                                     "--target-source", str(target), "--bundle-dir", str(tmp_path),
                                     "--evidence-dir", str(tmp_path)])
    selector.main()
    values = dict(line.split("=", 1) for line in output.read_text().splitlines())
    assert values["source"] == source
    assert values["has_t"] == ("false" if tag == "v0.2.0b2" else "true")
    check_positions(tag, json.loads(values["gil_matrix"])["include"], json.loads(values["t_matrix"])["include"])
    output.rename(tmp_path / "verified-outputs")
    if tag == "v1.2.0":
        manifest["wheels"].pop()
        write_metadata(tmp_path, manifest)
        cert["manifest_sha256"] = digest((tmp_path / "release-manifest.json").read_bytes())
        (tmp_path / "public-select-origin.json").write_text(json.dumps(origin))
        with pytest.raises(AssertionError):
            selector.prepare_matrix(target, tmp_path, tmp_path)
        assert not output.exists()
    if tag == "v1.1.1":
        receipt = cert["performance"]
        receipt["items"][0]["precision_pct"] = 5.1
        cert["performance_sha256"] = digest(json.dumps(receipt, sort_keys=True, separators=(",", ":")).encode())
        (tmp_path / "public-select-origin.json").write_text(json.dumps(origin))
        (tmp_path / "performance-receipt.json").write_text(json.dumps(receipt))
        with pytest.raises(AssertionError):
            selector.prepare_matrix(target, tmp_path, tmp_path)
        assert not output.exists()
    if "performance" in cert:
        (tmp_path / "performance-receipt.json").write_text("{}")
        with pytest.raises(ValueError):
            selector.prepare_matrix(target, tmp_path, tmp_path)


@pytest.mark.parametrize("change", ["wrong-repo", "lightweight", "schema", "source", "version", "manifest", "checksums"])
def test_release_metadata_must_match_certified_source(tmp_path, origin, monkeypatch, change):
    if change == "wrong-repo":
        monkeypatch.setenv("GITHUB_REPOSITORY", "other/rsTimes")
    elif change == "lightweight":
        monkeypatch.setattr(selector, "_api", lambda path: {"object": {"type": "commit", "sha": SOURCE}})
        monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
    elif change == "schema":
        origin["certificate"]["schema"] = "other"
    elif change == "source":
        origin["certificate"]["source_commit"] = "d" * 40
    elif change == "version":
        origin["certificate"]["version"] = "2.0.0"
    elif change == "manifest":
        origin["certificate"]["manifest_sha256"] = "0" * 64
    else:
        (tmp_path / "SHA256SUMS").write_bytes(b"")
    with pytest.raises(ValueError):
        selector.verify_origin(tmp_path / "bundle", tmp_path)
    assert not (tmp_path / "outputs").exists()


def test_checkout_mismatch_stops_before_loading_target(tmp_path, monkeypatch):
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.setattr(subprocess, "check_output", lambda *args, **kwargs: "f" * 40)
    evidence = {"source_commit": SOURCE, "certificate": {"source_commit": SOURCE}, "has_performance": False}
    (tmp_path / "public-select-origin.json").write_text(json.dumps(evidence))
    with pytest.raises(ValueError):
        selector.prepare_matrix(tmp_path, tmp_path, tmp_path)


def test_readback_rejects_redirect_without_forwarding_credentials(tmp_path, distributions, monkeypatch):
    requested = []

    def offline_https(handler, request):
        requested.append(request.full_url)
        assert not request.has_header("Authorization")
        if request.full_url == PYPI:
            response = io.BytesIO(json.dumps({"urls": distributions}).encode())
            response.code = 200
            response.msg = "OK"
            response.info = lambda: {}
        else:
            response = io.BytesIO()
            response.code = 302
            response.msg = "Redirect"
            response.info = lambda: {"location": "https://other.invalid/file"}
        return response

    monkeypatch.setattr(urllib.request.HTTPSHandler, "https_open", offline_https)
    with pytest.raises(ValueError):
        index.verify_post(tmp_path, sleep=pytest.fail)
    assert requested == [PYPI, URL]


@pytest.mark.parametrize("name", ["release-manifest.json", "SHA256SUMS"])
def test_local_metadata_cannot_escape_bundle(tmp_path, distributions, name):
    path = tmp_path / name
    path.rename(tmp_path / "outside")
    path.symlink_to(tmp_path / "outside")
    with pytest.raises(ValueError):
        index.verify_pre(tmp_path, opener=responses())


def test_cli_writes_metadata_only_receipt_when_explicitly_requested(tmp_path, distributions, monkeypatch):
    output = tmp_path / "evidence" / "receipt.json"
    monkeypatch.setattr(sys, "argv", ["verify_pypi_distribution.py", "--stage", "post",
                                     "--bundle-dir", str(tmp_path), "--output", str(output),
                                     "--max-attempts", "1", "--skip-sdist-download"])
    monkeypatch.setattr(index, "_open", lambda opener, url: responses(distributions)(url, timeout=30))
    index.main()
    result = json.loads(output.read_bytes())
    assert result["sdist"] is None and result["files_verified"] == 41


@pytest.fixture(scope="module")
def publish_programs():
    path = ROOT / ".github/workflows/publish.yml"
    job = path.read_text(encoding="utf-8").split("\n  pypi:\n", 1)[1]
    job = re.split(r"^  [\w-]+:", job, maxsplit=1, flags=re.M)[0]
    before, after = job.split("uses: pypa/gh-action-pypi-publish@")
    programs = {}
    for stage, section in (("pre", before), ("post", after)):
        body, = re.findall(r"<<'PYCODE'\n(.*?)^ +PYCODE$", section, re.M | re.S)
        programs[stage] = compile(dedent(body), str(path), "exec")
    return programs


@pytest.fixture
def publication(tmp_path, distributions, monkeypatch):
    work = tmp_path / "publish"
    work.mkdir()
    bundle = work / "bundle"
    bundle.mkdir()
    for name in ("dist", "release-manifest.json", "SHA256SUMS"):
        (tmp_path / name).rename(bundle / name)
    monkeypatch.chdir(work)
    tag_sha = "b" * 40
    for key, value in {
        "EXPECTED_MANIFEST_SHA256": digest((bundle / "release-manifest.json").read_bytes()),
        "EXPECTED_SOURCE_COMMIT": SOURCE, "EXPECTED_TAG_OBJECT_SHA": tag_sha,
        "EXPECTED_CI_RUN_ID": "1", "EXPECTED_CI_ATTEMPT": "2", "GITHUB_REPOSITORY": REPO,
        "GITHUB_REF_NAME": TAG, "GH_TOKEN": "offline", "GITHUB_OUTPUT": str(work / "output"),
    }.items():
        monkeypatch.setenv(key, value)
    root = f"repos/{REPO}/"
    routes = {
        root + "git/ref/tags/" + TAG: {"object": {"type": "tag", "sha": tag_sha}},
        root + "git/tags/" + tag_sha: {"object": {"type": "commit", "sha": SOURCE}},
        root + "actions/runs/1": {"id": 1, "run_attempt": 2, "head_sha": SOURCE, "head_branch": "main",
                                  "path": ".github/workflows/ci.yml", "status": "completed", "conclusion": "success"},
    }
    return distributions, routes


def offline_publish(monkeypatch, routes, urls, *, errors=(), archive=DATA, redirect=None):
    requests = []
    delays = []
    pending = iter(errors)

    def https(handler, request):
        url = request.full_url
        requests.append(url)
        if url.startswith("https://api.github.com/"):
            assert request.get_header("Authorization") == "Bearer offline"
            data = json.dumps(routes[url.removeprefix("https://api.github.com/")]).encode()
        else:
            assert not request.has_header("Authorization")
            if url == PYPI:
                error = next(pending, None)
                if error:
                    raise error
                data = json.dumps({"urls": urls}).encode()
            else:
                assert url == URL
                data = archive
        response = io.BytesIO(data)
        response.code = 302 if url == redirect else 200
        response.msg = "offline"
        response.info = lambda: {"location": "https://invalid.example/file"} if url == redirect else {}
        return response

    monkeypatch.setattr(urllib.request.HTTPSHandler, "https_open", https)
    monkeypatch.setattr(time, "sleep", delays.append)
    return requests, delays


@pytest.mark.parametrize("stage", ["pre", "post"])
@pytest.mark.parametrize("group", ["wheels", "sdists"])
@pytest.mark.parametrize("case", ["missing", "boolean", "negative", "remote-conflict"])
def test_publish_size_matches_tool(publish_programs, publication, monkeypatch, stage, group, case):
    urls, routes = publication
    path = Path("bundle/release-manifest.json")
    manifest = json.loads(path.read_bytes())
    row = manifest[group][0]
    if case == "remote-conflict":
        remote = next(item for item in urls if item["filename"] == row["filename"])
        remote["size"] += 1
    else:
        if case == "missing":
            del row["size"]
        else:
            row["size"] = True if case == "boolean" else -1
        path.write_text(json.dumps(manifest))
        monkeypatch.setenv("EXPECTED_MANIFEST_SHA256", digest(path.read_bytes()))

    for inline in (False, True):
        requests, delays = offline_publish(monkeypatch, routes, urls)
        if inline:
            with pytest.raises(KeyError if case == "missing" else SystemExit):
                exec(publish_programs[stage], {})
        else:
            with pytest.raises(ValueError):
                if stage == "pre":
                    index.verify_pre("bundle")
                else:
                    index.verify_post("bundle", sleep=delays.append)
        if requests.count(PYPI) != int(case == "remote-conflict") or URL in requests or delays:
            pytest.fail(f"Unexpected requests or retries: {requests}, {delays}")
        if Path("output").exists():
            pytest.fail("Invalid distribution size allowed upload")


@pytest.mark.parametrize("stage", ["pre", "post"])
@pytest.mark.parametrize("case", [
    "complete", "subset", "404", "500", "403", "sha", "size", "duplicate", "extra", "yanked",
    "sums", "redirect", "local-sha", "local-size", "invalid-list",
])
def test_publish_index_matches_tool(publish_programs, publication, monkeypatch, stage, case):
    urls, routes = publication
    source = urls[-1]
    errors = []
    if case == "subset":
        urls = urls[:2]
    elif case.isdigit():
        errors = [http_error(int(case)) for _ in range(10)]
    elif case == "sha":
        source["digests"]["sha256"] = "0" * 64
    elif case == "size":
        source["size"] += 1
    elif case == "duplicate":
        urls.append(source)
    elif case == "extra":
        urls.append(dict(source, filename="other.whl"))
    elif case == "yanked":
        source["yanked"] = True
    elif case == "sums":
        Path("bundle/SHA256SUMS").write_bytes(b"")
    elif case.startswith("local-"):
        Path("bundle/dist", SDIST).write_bytes(b"x" * len(DATA) if case == "local-sha" else b"x")
    elif case == "invalid-list":
        urls = {}
    success = (case == "complete" or (stage == "pre" and case in ("404", "subset"))
               or (stage == "post" and case.startswith("local-")))
    attempts = 10 if stage == "post" and case in ("404", "500", "subset") else 1
    if case == "sums" or (stage == "pre" and case.startswith("local-")):
        attempts = 0
    for inline in (False, True):
        requests, delays = offline_publish(monkeypatch, routes, urls, errors=errors,
                                            redirect=PYPI if case == "redirect" else None)

        def execute():
            if inline:
                exec(publish_programs[stage], {})
            elif stage == "pre":
                return index.verify_pre("bundle")
            else:
                return index.verify_post("bundle", sleep=delays.append)

        if success:
            result = execute()
            if stage == "pre":
                if inline:
                    assert Path("output").read_text().splitlines() == [f"skip_upload={str(case == 'complete').lower()}"]
                else:
                    assert result["all_present"] is (case == "complete")
            elif inline:
                receipt = json.loads(Path("evidence/pypi-readback.json").read_bytes())
                assert receipt["status"] == "PASS" and receipt["files"] == sorted(row["filename"] for row in urls)
            else:
                assert result["files_verified"] == 41
        else:
            with pytest.raises((SystemExit, HTTPError) if inline else (ValueError, RuntimeError, HTTPError)) as caught:
                execute()
            if case == "403" or (case == "500" and stage == "pre"):
                assert isinstance(caught.value, HTTPError) and caught.value.code == int(case)
            assert not Path("output").exists()
        assert requests.count(PYPI) == attempts
        assert requests.count(URL) == int(success and stage == "post")
        assert delays == [15] * max(0, attempts - 1)


@pytest.mark.parametrize("case", [
    "host", "http", "control", "wheel-host", "package-type", "redirect", "short", "long", "corrupt",
    "transient", "permanent",
])
def test_publish_archive_and_retry_match_tool(publish_programs, publication, monkeypatch, case):
    urls, routes = publication
    source = urls[-1]
    archive = DATA
    errors = []
    if case == "host":
        source["url"] = URL.replace(".org", ".org.invalid")
    elif case == "http":
        source["url"] = URL.replace("https:", "http:")
    elif case == "control":
        source["url"] = URL + "\t"
    elif case == "wheel-host":
        urls[0]["url"] = "https://invalid.example/wheel"
    elif case == "package-type":
        source["packagetype"] = "bdist_wheel"
    elif case in ("short", "long", "corrupt"):
        archive = {"short": DATA[:-1], "long": DATA + b"x", "corrupt": b"x" * len(DATA)}[case]
    elif case == "transient":
        errors = [http_error(404), http_error(503), URLError(TimeoutError()), TimeoutError()]
    elif case == "permanent":
        errors = [URLError("permanent")]
    for inline in (False, True):
        requests, delays = offline_publish(monkeypatch, routes, urls, errors=errors, archive=archive,
                                            redirect=URL if case == "redirect" else None)

        def execute():
            if inline:
                exec(publish_programs["post"], {})
                return json.loads(Path("evidence/pypi-readback.json").read_bytes())
            return index.verify_post("bundle", sleep=delays.append)

        if case == "transient":
            result = execute()
            assert delays == [15] * 4 and requests == [PYPI] * 5 + [URL]
            if inline:
                assert result["status"] == "PASS" and result["attempt"] == 5
                assert result["sdist"] == SDIST
            else:
                assert result["attempts"] == 5
                result = result["sdist"]
            assert result["size"] == len(DATA) and result["sha256"] == digest(DATA)
        else:
            error = URLError if case == "permanent" else (SystemExit if inline else ValueError)
            with pytest.raises(error):
                execute()
            assert not delays
            assert requests == ([PYPI, URL] if case in ("redirect", "short", "long", "corrupt") else [PYPI])


@pytest.mark.parametrize("change", [
    "tag", "target", "id", "boolean-id", "float-attempt", "run_attempt", "head_sha", "head_branch", "path", "status", "conclusion",
])
def test_publish_preflight_and_github_refuse_drift(publish_programs, publication, monkeypatch, change):
    urls, routes = publication
    reference, annotated, run = routes.values()
    if change == "tag":
        reference["object"]["sha"] = "c" * 40
    elif change == "target":
        annotated["object"]["sha"] = "c" * 40
    elif change == "boolean-id":
        run["id"] = True
    elif change == "float-attempt":
        run["run_attempt"] = 2.0
    else:
        run[change] = 3 if change in ("id", "run_attempt") else "changed"
    requests, delays = offline_publish(monkeypatch, routes, urls)
    assert index.verify_pre("bundle")["all_present"]
    with pytest.raises(AssertionError):
        publisher.check_pre_write_drift(REPO, TAG, "b" * 40, 1, 2, SOURCE, api_get=routes.__getitem__)
    with pytest.raises(SystemExit):
        exec(publish_programs["pre"], {})
    assert requests[:2] == [PYPI, PYPI] and not delays
    assert not Path("output").exists()
