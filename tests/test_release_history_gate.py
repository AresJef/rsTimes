"""Replay release authorization from GitHub REST responses and target ABI receipts."""
from collections import namedtuple
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from packaging.version import Version
import re
import shutil
import subprocess
import sys
from types import SimpleNamespace
import zipfile

import pytest

from rstimes_test_support.packaging import ROOT, VERSION, gate, manifest, sdist_payload, write_sdist
from rstimes_test_support.subproc import run_isolated_python

sys.path.insert(0, str(ROOT / "tools"))
try:
    import github_release as publisher
    import verify_wheel
finally:
    sys.path.pop(0)

pytestmark = [pytest.mark.core, pytest.mark.heavy]
REPO = "AresJef/rsTimes"
BASE = f"repos/{REPO}"
RUN = BASE + "/actions/runs/123"
LATEST = RUN + "/jobs?filter=latest&per_page=100"
SOURCE = "a" * 40
TAG_SHA = "b" * 40
PLATFORMS = ("linux-x86_64", "linux-arm64", "linux-musl-x86_64", "linux-musl-arm64",
             "windows-x86_64", "windows-arm64", "macos-arm64", "macos-x86_64")
HOSTED = {"path": ".github", "annotation_level": "failure",
          "message": "The job was not acquired by runner of type hosted"}


def job(number, index, name, conclusion="success", labels=()):
    return {"id": number * 1000 + index, "name": name, "run_id": 123, "run_attempt": number,
            "status": "completed", "conclusion": conclusion, "runner_name": "runner",
            "started_at": f"2026-12-0{number}T01:00:00Z", "completed_at": f"2026-12-0{number}T02:00:00Z",
            "steps": [{"name": "Verify wheel / " + label, "status": "completed", "conclusion": "success"}
                      for label in labels]}


def successful_jobs(number):
    names = ["verify / Select approved native matrix", "verify / Rust quality",
             "verify / Build canonical source distribution",
             "verify / Frozen-upstream comparisons / 3.13.17 / NumPy 2.5.3",
             "verify / Independent sdist / macos-arm64 / 3.13",
             "verify / Independent sdist / macos-arm64 / 3.14t",
             "verify / Independent sdist / linux-musl-arm64 / 3.15",
             "Verify complete native wheel and sdist bundle"]
    jobs = [job(number, index, name) for index, name in enumerate(names)]
    for platform in PLATFORMS:
        for group, labels in [("3.13-3.15", ["3.13", "3.14", "3.15"]),
                              ("3.14t", ["3.14t"]), ("3.15t", ["3.15t"])]:
            jobs.append(job(number, len(jobs), f"verify / CPython {group} / {platform}", labels=labels))
    return jobs


def responses(*failures):
    final = len(failures) + 1
    certificate = {"ci_run_id": 123, "ci_attempt": final, "source_commit": SOURCE}
    run = {"repository": {"full_name": REPO}, "head_repository": {"full_name": REPO},
           "path": ".github/workflows/ci.yml", "event": "push", "head_branch": "main",
           "head_sha": SOURCE, "id": 123, "run_attempt": final, "status": "completed",
           "conclusion": "success", "run_started_at": f"2026-12-0{final}T00:00:00Z"}
    routes = {("GET", RUN): run, ("GET", BASE + "/git/ref/tags/main"): None}
    for number, conclusion in enumerate((*failures, "success"), 1):
        path = f"{RUN}/attempts/{number}"
        routes["GET", path] = dict(run, run_attempt=number, conclusion=conclusion,
                                    run_started_at=f"2026-12-0{number}T00:00:00Z")
        jobs = successful_jobs(number) if number == final else [job(number, 0, "build", conclusion)]
        if conclusion == "cancelled":
            check = f"{BASE}/check-runs/{number}"
            jobs[0].update(runner_name=None, check_run_url="https://api.github.com/" + check)
            routes["GET", check] = {"id": number, "head_sha": SOURCE, "app": {"slug": "github-actions"},
                                    "output": {"annotations_count": 1}}
            routes["GET", check + "/annotations?per_page=100"] = [[dict(HOSTED)]]
        routes["GET", path + "/jobs?per_page=100"] = [{"total_count": len(jobs), "jobs": jobs}]
    routes["GET", LATEST] = deepcopy(routes["GET", path + "/jobs?per_page=100"])
    return certificate, routes


def transport(routes):
    def get(path, missing_ok=False):
        result = routes["GET", path]
        if isinstance(result, Exception):
            raise result
        if result is None and not missing_ok:
            raise RuntimeError("HTTP 404")
        return deepcopy(result)
    return get


def replay(certificate, routes):
    get = transport(routes)
    run, history = gate.collect_ci_history(certificate, api_get=get, paginated=get)
    return gate.validate_ci(run, history, certificate)


def page(routes, number):
    return routes["GET", f"{RUN}/attempts/{number}/jobs?per_page=100"][0]


@pytest.mark.parametrize("failures,count", [
    ((), 0), (("failure", "timed_out"), 2), (("cancelled",) * 3, 0),
    (("failure", "cancelled", "failure"), 2),
])
def test_only_proven_hosted_cancellations_preserve_budget(failures, count):
    cert, routes = responses(*failures)
    audit = replay(cert, routes)
    assert audit["non_exempt_failures"] == count
    assert [row["exempt"] for row in audit["attempts"]] == [x == "cancelled" for x in failures] + [False]
    assert audit["attempts"][-1]["jobs"] == 32


@pytest.mark.parametrize("reason", ["failure", "timed_out", "mixed", "manual", "concurrency",
                                   "superseded", "assigned", "missing-runner", "started", "foreign",
                                   "wrong-head", "wrong-app", "wrong-level", "wrong-path", "no-match"])
def test_third_chargeable_failure_blocks_release(reason):
    cert, routes = responses("failure", "failure", reason if reason in ("failure", "timed_out") else "cancelled")
    failed = page(routes, 3)
    cancelled = failed["jobs"][0]
    if reason == "mixed":
        failed["jobs"].append(job(3, 1, "quality", "failure"))
        failed["total_count"] += 1
    elif reason == "assigned":
        cancelled["runner_name"] = "mac"
    elif reason == "missing-runner":
        del cancelled["runner_name"]
    elif reason == "started":
        cancelled["steps"].append({"name": "checkout"})
    elif reason == "foreign":
        cancelled["check_run_url"] = "https://api.github.com/repos/fork/project/check-runs/3"
    elif reason not in ("failure", "timed_out"):
        path = BASE + "/check-runs/3"
        check = routes["GET", path]
        annotation = routes["GET", path + "/annotations?per_page=100"][0][0]
        if reason == "wrong-head":
            check["head_sha"] = "c" * 40
        elif reason == "wrong-app":
            check["app"]["slug"] = "external"
        elif reason == "wrong-level":
            annotation["annotation_level"] = "notice"
        elif reason == "wrong-path":
            annotation["path"] = "README.md"
        elif reason == "no-match":
            annotation["message"] = "No capacity"
        else:
            annotation["title"] = reason
    with pytest.raises(AssertionError):
        replay(cert, routes)


def test_hosted_cancellation_cannot_exempt_a_timed_out_attempt():
    cert, routes = responses("failure", "failure", "cancelled")
    attempt = routes["GET", RUN + "/attempts/3"]
    attempt["conclusion"] = "failure"
    assert replay(cert, routes)["non_exempt_failures"] == 2
    attempt["conclusion"] = "timed_out"
    with pytest.raises(AssertionError):
        replay(cert, routes)


@pytest.mark.parametrize("case", ["100", "101", "veto", "count", "missing", "403", "500"])
def test_every_annotation_page_participates(case):
    cert, routes = responses("failure", "failure", "cancelled")
    check = BASE + "/check-runs/3"
    endpoint = check + "/annotations?per_page=100"
    count = 100 if case == "100" else 101
    routes["GET", check]["output"]["annotations_count"] = count
    items = [dict(HOSTED, message="queued") for _ in range(count - 1)] + [HOSTED]
    pages = [items[:100]]
    if count > 100:
        pages.append(items[100:])
    routes["GET", endpoint] = pages
    if case == "veto":
        items[0]["raw_details"] = "Cancelled by user"
    elif case == "count":
        routes["GET", check]["output"]["annotations_count"] = 102
    elif case == "missing":
        pages.pop()
    elif case in ("403", "500"):
        routes["GET", endpoint] = RuntimeError("HTTP " + case)
    if case in ("100", "101"):
        audit = replay(cert, routes)
        assert audit["non_exempt_failures"] == 2
        evidence = audit["attempts"][2]["failed_jobs"][0]["hosted_cancellation"]
        assert evidence == {"check": check, "annotations_count": count, "message": HOSTED["message"]}
    else:
        with pytest.raises(RuntimeError if case in ("403", "500") else AssertionError):
            replay(cert, routes)


@pytest.mark.parametrize("case", ["green", "new-attempt", "ambiguous", "unfinished", "missing-page",
                                  "latest-id", "latest-step", "latest-only", "wrong-repo", "wrong-event"])
def test_inconsistent_attempt_views_stop_review(case):
    cert, routes = responses("failure")
    if case == "green":
        routes["GET", RUN + "/attempts/1"]["conclusion"] = "success"
    elif case == "new-attempt":
        routes["GET", RUN]["run_attempt"] += 1
    elif case == "ambiguous":
        routes["GET", BASE + "/git/ref/tags/main"] = {"ref": "refs/tags/main"}
    elif case == "unfinished":
        routes["GET", RUN + "/attempts/1"]["status"] = "queued"
    elif case == "missing-page":
        page(routes, 1)["total_count"] += 1
    elif case == "latest-id":
        routes["GET", LATEST][0]["jobs"][0]["id"] += 100
    elif case == "latest-step":
        routes["GET", LATEST][0]["jobs"][8]["steps"][0]["conclusion"] = "skipped"
    elif case == "wrong-repo":
        routes["GET", RUN]["head_repository"]["full_name"] = "fork/project"
    elif case == "wrong-event":
        routes["GET", RUN]["event"] = "pull_request"
    with pytest.raises(AssertionError):
        if case == "latest-only":
            gate.validate_ci(routes["GET", RUN], page(routes, 2), cert)
        else:
            replay(cert, routes)


@pytest.mark.parametrize("case", ["intermediate", "same-id", "new-id", "early", "naive"])
def test_success_must_have_executed_in_its_own_attempt(case):
    cert, routes = responses("failure", "failure")
    prior = page(routes, 1)
    original = job(1, 100, "verify / Rust quality")
    prior["jobs"].append(original)
    prior["total_count"] += 1
    number = 2 if case == "intermediate" else 3
    target = page(routes, number)
    if number == 2:
        target["jobs"].append(job(2, 1, original["name"]))
        target["total_count"] += 1
    carried = target["jobs"][1]
    if case == "same-id":
        carried["id"] = original["id"]
    elif case == "naive":
        carried["started_at"] = "2026-12-03T01:00:00"
    else:
        carried.update(started_at=original["started_at"], completed_at=original["completed_at"])
        if case != "early":
            routes["GET", f"{RUN}/attempts/{number}"]["run_started_at"] = original["started_at"]
    routes["GET", LATEST] = [deepcopy(page(routes, 3))]
    with pytest.raises(AssertionError):
        replay(cert, routes)


@pytest.mark.parametrize("change", ["missing", "extra", "suffix", "skipped-job", "missing-step",
                                    "skipped-step", "duplicate-step", "wrong-label"])
def test_exact_jobs_and_top_level_wheel_steps(change):
    cert, routes = responses()
    view = page(routes, 1)
    jobs = view["jobs"]
    assert len(jobs) == 32 and sum(len(row["steps"]) for row in jobs) == 40
    steps = jobs[8]["steps"]
    if change == "missing":
        jobs.pop()
    elif change == "extra":
        jobs.append(job(1, 90, "extra"))
    elif change == "suffix":
        jobs[0]["name"] = "other / " + jobs[0]["name"]
    elif change == "skipped-job":
        jobs[0]["conclusion"] = "skipped"
    elif change == "missing-step":
        steps.pop()
    elif change == "skipped-step":
        steps[0]["conclusion"] = "skipped"
    elif change == "duplicate-step":
        steps.append(steps[0])
    else:
        steps[0]["name"] = "Verify wheel / 3.14t"
    view["total_count"] = len(jobs)
    routes["GET", LATEST] = [deepcopy(view)]
    with pytest.raises(AssertionError):
        replay(cert, routes)


def proof_bundle():
    wheels = []
    proofs = []
    for row in manifest.release_matrix()["include"]:
        python = row["python"]
        platform = row["platform"]
        target = platform.get("wheel_platform")
        if target is None:
            target = "macosx_14_0" + platform["wheel_suffix"]
        tag = f"{python['interpreter_tag']}-{python['abi_tag']}-{target}"
        wheel = f"rstimes-{VERSION}-{tag}.whl"
        digest = hashlib.sha256(wheel.encode()).hexdigest()
        native = hashlib.sha256(tag.encode()).hexdigest()
        wheels.append({"filename": wheel, "tags": [tag], "sha256": digest, "native_sha256": native})
        proofs.append({"schema": "rstimes-wheel-proof-v1", "platform_id": platform["id"],
                       "label": python["label"], "abi_tag": python["abi_tag"], "python_minor": python["minor"],
                       "version": VERSION, "status": "PASS", "mode": "full", "wheel": wheel,
                       "wheel_sha256": digest, "native_sha256": native, "free_threaded": python["free_threaded"],
                       "gil": [not python["free_threaded"]] * 3, "lanes": ["core", "core-polars", "pd3"]})
    proofs.sort(key=lambda item: (item["platform_id"], item["label"]))
    return ({"wheels": wheels, "source_commit": SOURCE, "version": VERSION},
            {"schema": "rstimes-verification-proofs-v1", "proofs": proofs,
             "source_commit": SOURCE, "version": VERSION})


@pytest.mark.parametrize("change", ["missing", "duplicate", "source_commit", "wheel", "wheel_sha256",
                                    "native_sha256", "platform_id", "abi_tag", "gil", "mode", "status"])
def test_each_verified_position_is_bound_to_the_manifest(tmp_path, change):
    release, evidence = proof_bundle()
    path = tmp_path / "verification-proofs.json"
    path.write_text(json.dumps(evidence))
    gate.verify_verification_proofs(tmp_path, release)
    proofs = evidence["proofs"]
    if change == "missing":
        proofs.pop()
    elif change == "duplicate":
        proofs[0] = proofs[1]
    elif change == "source_commit":
        evidence[change] = "d" * 40
    elif change == "gil":
        proofs[0][change] = [True, False, True]
    else:
        proofs[0][change] = "changed"
    path.write_text(json.dumps(evidence))
    with pytest.raises(AssertionError):
        gate.verify_verification_proofs(tmp_path, release)


@pytest.mark.parametrize("change", ["reference", "commit", "run_attempt", "status", "conclusion",
                                    "head_sha", "head_branch", "path"])
def test_pre_write_rechecks_both_mutable_references(change):
    _, routes = responses()
    reference = {"type": "tag", "sha": TAG_SHA}
    target = {"type": "commit", "sha": SOURCE}
    routes["GET", BASE + "/git/ref/tags/v1"] = {"object": reference}
    routes["GET", BASE + "/git/tags/" + TAG_SHA] = {"object": target}
    get = transport(routes)
    assert publisher.check_pre_write_drift(REPO, "v1", TAG_SHA, 123, 1, SOURCE, api_get=get) == routes["GET", RUN]
    if change == "reference":
        reference["sha"] = "e" * 40
    elif change == "commit":
        target["sha"] = "e" * 40
    else:
        routes["GET", RUN][change] = 2 if change == "run_attempt" else "changed"
    with pytest.raises(AssertionError):
        publisher.check_pre_write_drift(REPO, "v1", TAG_SHA, 123, 1, SOURCE, api_get=get)


@pytest.mark.parametrize("existing", [True, False])
@pytest.mark.parametrize("drift", [{"run_attempt": 2}, {"id": 456}, {"id": 123.0}])
def test_drift_after_release_lookup_blocks_creation_and_upload(tmp_path, monkeypatch, existing, drift):
    monkeypatch.chdir(tmp_path)
    cert, routes = responses()
    tag = "v" + VERSION
    cert.update(schema="rstimes-verified-release-v1", version=VERSION, manifest_sha256="d" * 64)
    for name, value in {"GITHUB_REF_TYPE": "tag", "GITHUB_REPOSITORY": REPO, "GITHUB_REF_NAME": tag,
                        "GITHUB_SHA": SOURCE, "EXPECTED_SOURCE_COMMIT": SOURCE,
                        "EXPECTED_TAG_OBJECT_SHA": TAG_SHA, "EXPECTED_CI_RUN_ID": "123",
                        "EXPECTED_CI_ATTEMPT": "1", "EXPECTED_MANIFEST_SHA256": cert["manifest_sha256"]}.items():
        monkeypatch.setenv(name, value)
    routes["GET", BASE + "/git/ref/tags/" + tag] = {"object": {"type": "tag", "sha": TAG_SHA}}
    routes["GET", BASE + "/git/tags/" + TAG_SHA] = {
        "object": {"type": "commit", "sha": SOURCE}, "message": json.dumps(cert)}
    endpoint = BASE + "/releases/tags/" + tag
    routes["GET", endpoint] = ({"tag_name": tag, "name": "rsTimes " + VERSION, "body": "notes",
                                "prerelease": False, "draft": False, "assets": []} if existing else None)
    calls = []

    def get(path, missing_ok=False):
        calls.append(path)
        if path == endpoint:
            routes["GET", RUN].update(drift)
        return transport(routes)(path, missing_ok)

    monkeypatch.setattr(publisher, "api", get)
    monkeypatch.setattr(publisher, "gh", lambda *args: pytest.fail(f"Unexpected write {args}"))
    monkeypatch.setattr(publisher, "verify_bundle", lambda *args: {
        "version": VERSION, "wheels": [], "sdists": [], "source_commit": SOURCE, "is_prerelease": False})
    Path("docs/releases").mkdir(parents=True)
    Path(f"docs/releases/{tag}.md").write_text("notes")
    Path("bundle").mkdir()
    for name in ("release-manifest.json", "SHA256SUMS"):
        Path("bundle", name).write_text("metadata")
    with pytest.raises(AssertionError):
        publisher.main()
    assert calls.index(endpoint) < calls.index(RUN)


@pytest.mark.parametrize("profile", ["full", "pilot"])
def test_schedule_partitions_the_approved_matrix(profile):
    schedule = manifest.schedule_matrix(profile)
    result = run_isolated_python(ROOT / "tools/distribution_manifest.py", "--print-schedule", profile)
    assert result.returncode == 0 and result.stdout == json.dumps(schedule, separators=(",", ":")) + "\n"
    groups = schedule["gil"]["include"]
    threaded = schedule["t"]["include"]
    assert (len(groups), len(threaded)) == ((7, 15) if profile == "full" else (4, 3))
    expected = set(PLATFORMS) - {"linux-x86_64"} if profile == "full" else {
        "windows-arm64", "linux-musl-x86_64", "linux-arm64", "linux-musl-arm64"}
    assert {row["platform_id"] for row in groups} == expected
    for row in groups:
        assert row["platform"]["id"] == row["platform_id"]
        assert row["label"] == ("3.13-3.15" if profile == "full" else "3.13")
        assert row["python_minors"] == (["3.13", "3.14", "3.15"] if profile == "full" else ["3.13"])
        assert [python["minor"] for python in row["pythons"]] == row["python_minors"]
        assert row["macos_deployment_target"] == "11.0"
    assert threaded == [dict(row, platform_id=row["platform"]["id"])
                        for row in manifest.release_matrix(profile)["include"]
                        if row["python"]["free_threaded"]
                        and (row["platform"]["id"], row["python"]["label"]) != ("macos-arm64", "3.14t")]


def test_build_wheel_steps_match_the_certified_job_view():
    workflow = (ROOT / ".github/workflows/build.yml").read_text(encoding="utf-8")
    schedule = manifest.schedule_matrix("full")
    actual = {}

    def expand(job, rows):
        section = workflow.split(f"\n  {job}:\n")[1]
        section = re.split(r"^  [\w-]+:", section, maxsplit=1, flags=re.M)[0]
        template, = re.findall(r"^    name: (.+)$", section, re.M)
        steps = re.findall(r"^      - name: (Verify wheel / .+)\n((?:        .*\n)+)", section, re.M)
        assert steps
        for row in rows:
            def render(value):
                return (value.replace("${{ matrix.platform_id }}", row["platform_id"])
                        .replace("${{ matrix.label }}", row.get("label", ""))
                        .replace("${{ matrix.python.label }}", row.get("python", {}).get("label", "")))

            name = "verify / " + render(template)
            assert name not in actual
            actual[name] = []
            for step, body in steps:
                if job in ("native-linux-x86_64-gil", "native-gil"):
                    minor = step.removeprefix("Verify wheel / ")
                    assert "steps.prepare.outcome == 'success'" in body and "!cancelled()" in body
                    if job == "native-gil":
                        assert f"contains(matrix.python_minors, '{minor}')" in body
                        assert minor in row["python_minors"]
                    else:
                        assert "matrix.python_minors" not in body
                actual[name].append(render(step))

    expand("native-linux-x86_64-gil", [{"platform_id": "linux-x86_64"}])
    expand("native-gil", schedule["gil"]["include"])
    expand("native-macos-arm64-314t", [{"platform_id": "macos-arm64"}])
    expand("native-t", schedule["t"]["include"])
    expected = {job["name"]: [step["name"] for step in job["steps"]]
                for job in successful_jobs(1) if job["steps"]}
    assert sum(map(len, actual.values())) == 40
    assert actual == expected


def test_source_only_mode_validates_the_archive_without_weakening_matrix(tmp_path, monkeypatch):
    # Product tests also run in source archives and containers with a host-owned checkout.
    def read_head(command, *, cwd, text):
        if command != ["git", "rev-parse", "HEAD"] or cwd != ROOT or text is not True:
            pytest.fail(f"Unexpected source lookup: {command} in {cwd}")
        return SOURCE + "\n"

    monkeypatch.setattr(manifest, "subprocess", SimpleNamespace(check_output=read_head))
    dist = tmp_path / "dist"
    dist.mkdir()
    source = dist / f"rstimes-{VERSION}.tar.gz"
    payload = sdist_payload()
    write_sdist(source, payload)
    output = tmp_path / "source.json"
    args = ["distribution_manifest.py", "--directory", str(dist), "--wheels", "0",
            "--sdists", "1", "--output", str(output)]
    monkeypatch.setattr(sys, "argv", args)
    manifest.main()
    release = json.loads(output.read_bytes())
    assert release["source_commit"] == SOURCE
    assert release["wheels"] == [] and len(release["sdists"]) == 1
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    assert (tmp_path / "SHA256SUMS").read_text() == f"{digest}  dist/{source.name}\n"
    with pytest.raises(AssertionError):
        manifest.validate_matrix([])
    monkeypatch.setattr(sys, "argv", [*args, "--complete"])
    with pytest.raises(AssertionError):
        manifest.main()
    monkeypatch.setattr(sys, "argv", args)
    payload["Cargo.toml"] = b"changed"
    write_sdist(source, payload)
    with pytest.raises(AssertionError, match=r"Cargo\.toml"):
        manifest.main()


@pytest.mark.parametrize("minor,original,failure", [
    ("3.13", b"original\r\n", None), ("3.13", None, None),
    ("3.13", b"original\r\n", "demo"), ("3.13", None, "demo"),
    ("3.14", None, None), ("3.14t", None, None), ("3.15", None, "gil"), ("3.15", None, "cache-tag"),
])
def test_target_interpreter_proof_and_scratch_isolation(tmp_path, monkeypatch, minor, original, failure):
    label = minor
    threaded = label.endswith("t")
    minor = label.removesuffix("t")
    for name in (".github/native-matrix.json", "pyproject.toml"):
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, target)
    runtime = tmp_path / "demo/runtime.json"
    runtime.parent.mkdir()
    if original is not None:
        runtime.write_bytes(original)
    wheel = tmp_path / "fixture.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr("rstimes/_native.so", b"native")
    native = hashlib.sha256(b"native").hexdigest()
    proof = tmp_path / "proofs/result.json"
    output = tmp_path / "evidence"
    argv = ["verify_wheel", "--platform-id", "macos-arm64", "--python-minor", minor,
            "--directory", str(tmp_path), "--evidence", str(output), "--proof-output", str(proof)]
    if threaded:
        internal = tmp_path / "internal"
        internal.mkdir()
        (internal / "polars.whl").write_bytes(b"test runtime")
        argv.extend(["--free-threaded", "--internal-polars", str(internal)])
        monkeypatch.delenv("PYTHON_GIL", raising=False)
    version = namedtuple("Version", "major minor")(3, int(minor.split(".")[1]))
    monkeypatch.setattr(sys, "argv", argv)
    monkeypatch.setattr(verify_wheel, "ROOT", tmp_path)
    monkeypatch.setattr(verify_wheel, "sys", SimpleNamespace(
        _is_gil_enabled=lambda: not threaded, _xoptions={}, version_info=version, platform="darwin", implementation=sys.implementation,
        version=sys.version, executable=sys.executable))
    monkeypatch.setattr(verify_wheel, "sysconfig", SimpleNamespace(get_config_var=lambda key: int(threaded)))
    monkeypatch.setattr(verify_wheel, "platform", SimpleNamespace(machine=lambda: "arm64", libc_ver=lambda: ()))
    monkeypatch.setattr(verify_wheel, "required", lambda *args: ({"suite"}, {"group"}))
    folders = []
    monkeypatch.setattr(verify_wheel, "venv", SimpleNamespace(
        EnvBuilder=lambda **kwargs: SimpleNamespace(create=folders.append)))
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    monkeypatch.delenv("PYTEST_PLUGINS", raising=False)
    demos = []

    def run(command, *, stdout, **kwargs):
        name = Path(stdout.name).stem
        if name.endswith("-dependencies"):
            stdout.write("{}")
        elif name.endswith("-smoke"):
            stdout.write(json.dumps({"native_sha256": native}))
        elif name.endswith("-tests"):
            report = Path(command[-1])
            report.write_text('<testsuite tests="1" failures="0" skipped="0" errors="0"><testcase/></testsuite>')
            receipt = dict(verify_wheel.receipts.xml_counts(report), lane=command[command.index("--lane") + 1],
                           free_threaded=threaded, python=sys.implementation.cache_tag,
                           xml_sha256=hashlib.sha256(report.read_bytes()).hexdigest(),
                           modules={"suite": 1}, required={"group": 1}, gil=[not threaded] * 3)
            if name == "core-tests" and failure == "gil":
                receipt["gil"][1] = False
            if name == "core-tests" and failure == "cache-tag":
                receipt["python"] = "other"
            report.with_suffix(".receipt.json").write_text(json.dumps(receipt))
        elif name == "typing-oracle-download":
            with zipfile.ZipFile(tmp_path / ".local/typing-oracle/oracle.whl", "w") as archive:
                archive.writestr("cytimes/api.pyi", b"")
        elif name == "pddt-demo":
            demos.append(json.loads(runtime.read_bytes())["selection"])
            if failure == "demo":
                return SimpleNamespace(returncode=1)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(verify_wheel, "subprocess", SimpleNamespace(
        run=run, STDOUT=subprocess.STDOUT, CalledProcessError=subprocess.CalledProcessError))
    if failure:
        with pytest.raises(subprocess.CalledProcessError if failure == "demo" else ValueError):
            verify_wheel.main()
        assert not proof.exists()
        assert json.loads((output / "verification.json").read_bytes())["status"] == "FAIL"
    else:
        verify_wheel.main()
        assert json.loads(proof.read_bytes()) == {
            "schema": "rstimes-wheel-proof-v1", "platform_id": "macos-arm64", "python_minor": minor,
            "abi_tag": "cp" + label.replace(".", ""), "label": label, "free_threaded": threaded,
            "mode": "full", "status": "PASS", "wheel": wheel.name,
            "wheel_sha256": hashlib.sha256(wheel.read_bytes()).hexdigest(), "native_sha256": native,
            "version": VERSION, "gil": [not threaded] * 3,
            "lanes": ["core", "core-polars", "pd3"] if threaded else ["core", "core-polars", "pd2", "pd3"]}
    assert folders and {folder.parent for folder in folders} == {tmp_path / ".local/wheel-verification/full" / minor}
    assert demos == (["ci_installed_wheel"] if minor == "3.13" else [])
    assert (runtime.read_bytes() if runtime.exists() else None) == original


@pytest.mark.parametrize("drift", [None, "tag", "attempt"])
def test_candidate_authorizes_only_after_download_and_final_recheck(tmp_path, monkeypatch, drift):
    monkeypatch.chdir(tmp_path)
    cert, routes = responses("cancelled")
    release, proofs = proof_bundle()
    source_name = f"rstimes-{VERSION}.tar.gz"
    release.update(is_prerelease=Version(VERSION).is_prerelease,
                   sdists=[{"filename": source_name, "sha256": hashlib.sha256(source_name.encode()).hexdigest()}])
    encoded = json.dumps(release).encode()
    cert.update(schema="rstimes-verified-release-v1", version=VERSION,
                manifest_sha256=hashlib.sha256(encoded).hexdigest())
    tag = "v" + VERSION
    ref_path = BASE + "/git/ref/tags/" + tag
    routes["GET", ref_path] = {"object": {"type": "tag", "sha": TAG_SHA}}
    routes["GET", BASE + "/git/tags/" + TAG_SHA] = {
        "object": {"type": "commit", "sha": SOURCE}, "message": json.dumps(cert)}
    output = tmp_path / "outputs"
    for key, value in {"GITHUB_REPOSITORY": REPO, "GITHUB_REF_TYPE": "tag", "GITHUB_REF_NAME": tag,
                       "GITHUB_OUTPUT": str(output)}.items():
        monkeypatch.setenv(key, value)
    get = transport(routes)
    monkeypatch.setattr(publisher, "api", get)

    def gh(*args):
        if args[0] == "api":
            assert args[1:-1] == ("--hostname", "github.com", "--method", "GET", "--paginate", "--slurp")
            return json.dumps(get(args[-1]))
        assert args == ("run", "download", "123", "--repo", REPO, "--name", "release-distributions-123-2",
                        "--dir", "bundle")
        bundle = Path("bundle")
        (bundle / "dist").mkdir(parents=True)
        (bundle / "release-manifest.json").write_bytes(encoded)
        (bundle / "verification-proofs.json").write_text(json.dumps(proofs))
        sums = []
        for row in release["wheels"] + release["sdists"]:
            name = row["filename"]
            (bundle / "dist" / name).write_bytes(name.encode())
            sums.append(f"{row['sha256']}  dist/{name}\n")
        (bundle / "SHA256SUMS").write_text("".join(sums))

    def recheck(command, *, check):
        assert check and "--complete" in command and "bundle/dist" in command
        Path(command[command.index("--output") + 1]).write_bytes(encoded)
        if drift == "tag":
            routes["GET", ref_path]["object"]["sha"] = "f" * 40
        elif drift == "attempt":
            routes["GET", RUN]["run_attempt"] += 1

    monkeypatch.setattr(publisher, "gh", gh)
    monkeypatch.setattr(gate, "subprocess", SimpleNamespace(
        check_output=lambda *args, **kwargs: SOURCE, run=recheck))
    authorization = Path("evidence/release-authorization.json")
    if drift:
        with pytest.raises(AssertionError):
            gate.main()
        assert not output.exists() and not authorization.exists()
    else:
        gate.main()
        assert json.loads(authorization.read_bytes()) == cert
        assert dict(line.split("=") for line in output.read_text().splitlines()) == {
            "tag_object_sha": TAG_SHA, "ci_run_id": "123", "ci_attempt": "2",
            "source_commit": SOURCE, "manifest_sha256": cert["manifest_sha256"]}
    audit = json.loads(Path("evidence/ci-attempt-audit.json").read_bytes())
    assert audit["non_exempt_failures"] == 0 and audit["attempts"][0]["exempt"] is True
