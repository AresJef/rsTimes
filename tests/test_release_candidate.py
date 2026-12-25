"""Check the exact-source, exact-artifact publication gate."""
from copy import deepcopy
import hashlib
import json
import shutil
import subprocess
from pathlib import Path, PurePosixPath, PureWindowsPath
import sys
from textwrap import dedent

import pytest

from rstimes_test_support.packaging import (
    HISTORICAL, ROOT, VERSION, complete_performance_receipt, gate, manifest,
    sdist_payload, wheel_payload, write_sdist, write_wheel,
)

pytestmark = [pytest.mark.core, pytest.mark.heavy]


sys.path.insert(0, str(ROOT / "tools"))
try:
    import github_release as publisher
    from github_release import verify_release_metadata
finally:
    sys.path.pop(0)


def current_contract():
    contract = json.loads(HISTORICAL.read_bytes())
    contract["version"] = VERSION
    del contract["baseline_artifacts"]["cp312"]
    contract["required_cases"] = [row for row in contract["required_cases"] if row["abi"] != "cp312"]
    assert len(contract["baseline_artifacts"]) == 5
    return contract


def certificate():
    return {"source_commit": "a" * 40, "version": VERSION, "ci_run_id": 123, "ci_attempt": 1}


def successful_ci():
    run = {"repository": {"full_name": gate.REPOSITORY}, "head_repository": {"full_name": gate.REPOSITORY},
           "path": ".github/workflows/ci.yml", "event": "push", "head_branch": "main", "head_sha": "a" * 40,
           "id": 123, "run_attempt": 1, "status": "completed", "conclusion": "success"}
    run["run_started_at"] = "2026-12-01T00:00:00Z"
    groups = {"verify / " + name: [] for name in (
        "Select approved native matrix", "Rust quality", "Build canonical source distribution",
        "Independent sdist / macos-arm64 / 3.13", "Independent sdist / linux-musl-arm64 / 3.15",
        "Independent sdist / macos-arm64 / 3.14t", "Frozen-upstream comparisons / 3.13.17 / NumPy 2.5.3")}
    groups["Verify complete native wheel and sdist bundle"] = []
    for row in gate.release_matrix()["include"]:
        python = row["python"]
        label = python["label"]
        group = label if python["free_threaded"] else "3.13-3.15"
        name = f"verify / CPython {group} / {row['platform']['id']}"
        groups.setdefault(name, []).append({"name": "Verify wheel / " + label,
                                            "status": "completed", "conclusion": "success"})
    jobs = [{"id": number, "run_id": 123, "run_attempt": 1, "name": name, "steps": steps,
             "status": "completed", "conclusion": "success", "runner_name": "hosted",
             "started_at": "2026-12-01T01:00:00Z", "completed_at": "2026-12-01T02:00:00Z"}
            for number, (name, steps) in enumerate(groups.items(), 1)]
    assert len(jobs) == 32 and sum(len(job["steps"]) for job in jobs) == 40
    return run, {"total_count": len(jobs), "jobs": jobs}


def validate_attempt(run, jobs):
    history = {"attempts": [{"run": run, "jobs": [jobs]}], "latest_jobs": [deepcopy(jobs)],
               "main_tag_ref_absent": True, "check_runs": {}, "annotations": {}}
    gate.validate_ci(run, history, certificate())


@pytest.mark.parametrize("change", [None, "failed-run", "wrong-source", "wrong-branch", "fork", "wrong-workflow",
                                          "wrong-attempt", "failed-job", "missing-job"])
def test_ci_gate_requires_same_successful_complete_attempt(change):
    run, jobs = successful_ci()
    if change == "failed-run":
        run["conclusion"] = "failure"
    elif change == "wrong-source":
        run["head_sha"] = "b" * 40
    elif change == "wrong-branch":
        run["head_branch"] = "unmerged-research"
    elif change == "fork":
        run["head_repository"]["full_name"] = "someone/rsTimes"
    elif change == "wrong-workflow":
        run["path"] = ".github/workflows/publish.yml"
    elif change == "wrong-attempt":
        run["run_attempt"] = 2
    elif change == "failed-job":
        jobs["jobs"][4]["conclusion"] = "failure"
    elif change == "missing-job":
        jobs["jobs"].pop()
        jobs["total_count"] -= 1
    if change is None:
        validate_attempt(run, jobs)
    else:
        with pytest.raises((AssertionError, ValueError)):
            validate_attempt(run, jobs)


@pytest.mark.parametrize("minor", ["3.14t", "3.15t"])
def test_ci_gate_does_not_substitute_an_ordinary_job_for_a_t_job(minor):
    run, jobs = successful_ci()
    name = f"verify / CPython {minor} / windows-x86_64"
    jobs["jobs"] = [job for job in jobs["jobs"] if job["name"] != name]
    jobs["total_count"] -= 1
    with pytest.raises((AssertionError, ValueError)):
        validate_attempt(run, jobs)


def make_manifest(tmp_path, version):
    dist = tmp_path / "dist"
    dist.mkdir()
    rows = []
    for position in gate.release_matrix()["include"]:
        py = position["python"]["interpreter_tag"]
        abi = position["python"]["abi_tag"]
        platform = position["platform"]
        macos = "macosx_" + position["macos_deployment_target"].replace(".", "_")
        tag = platform.get("wheel_platform", macos + platform.get("wheel_suffix", ""))
        name = f"rstimes-{version}-{py}-{abi}-{tag}.whl"
        content = name.encode()
        (dist / name).write_bytes(content)
        rows.append({"filename": name, "tags": [f"{py}-{abi}-{tag}"],
                     "sha256": hashlib.sha256(content).hexdigest()})
    sdist = {"filename": f"rstimes-{version}.tar.gz", "sha256": hashlib.sha256(b"sdist").hexdigest()}
    (dist / sdist["filename"]).write_bytes(b"sdist")
    manifest = {"version": version, "is_prerelease": False, "source_commit": "a" * 40,
                "wheels": rows, "sdists": [sdist]}
    return manifest


def seal_bundle(tmp_path, manifest):
    rows = manifest["wheels"] + manifest["sdists"]
    original = tmp_path / "release-manifest.json"
    original.write_text(json.dumps(manifest), encoding="utf-8")
    cert = certificate()
    cert.update(schema="rstimes-verified-release-v1", version=manifest["version"])
    cert["manifest_sha256"] = hashlib.sha256(original.read_bytes()).hexdigest()
    (tmp_path / "SHA256SUMS").write_text("".join(
        row["sha256"] + "  dist/" + row["filename"] + "\n" for row in rows), encoding="utf-8")
    return cert


@pytest.mark.parametrize("change", [
    None, "wrong-manifest", "changed-wheel", "wrong-source", "missing-wheel", "wrong-abi",
    "wrong-version", "marked-prerelease", "missing-stability",
])
def test_payload_gate_rejects_mixed_source_or_missing_files(tmp_path, change):
    manifest = make_manifest(tmp_path, VERSION)
    dist = tmp_path / "dist"
    rows = manifest["wheels"]
    if change == "changed-wheel":
        (dist / rows[0]["filename"]).write_bytes(b"changed")
    elif change == "wrong-source":
        manifest["source_commit"] = "b" * 40
    elif change == "missing-wheel":
        (dist / rows[0]["filename"]).unlink()
    elif change == "wrong-abi":
        rows[0]["tags"] = ["cp312-cp312t-win_amd64"]
    elif change == "wrong-version":
        manifest["version"] = "0.2.0"
    elif change == "marked-prerelease":
        manifest["is_prerelease"] = True
    elif change == "missing-stability":
        del manifest["is_prerelease"]
    cert = seal_bundle(tmp_path, manifest)
    # Keep the authorized version independent of the freshly hashed manifest.
    cert["version"] = VERSION
    original = tmp_path / "release-manifest.json"
    if change == "wrong-manifest":
        original.write_text(original.read_text(encoding="utf-8") + " ", encoding="utf-8")
    if change is None:
        assert gate.verify_bundle(tmp_path, cert) == manifest
    else:
        with pytest.raises(AssertionError):
            gate.verify_bundle(tmp_path, cert)


@pytest.mark.parametrize("change", [
    None, "speed", "precision", "stability", "samples", "identity", "receipt",
    "missing-workday", "inconclusive", "old-version",
])
def test_performance_completion_is_same_final_wheel_and_original_gates(change, monkeypatch):
    monkeypatch.setattr(gate, "CONTRACT_FILE", HISTORICAL)
    receipt, cert, manifest = complete_performance_receipt()
    if change in ("speed", "precision", "stability"):
        receipt["items"][0][{"speed": "max_increase_pct", "precision": "precision_pct", "stability": "stability_pct"}[change]] = 5.1
    elif change == "samples":
        receipt["items"][0]["pairs"] = 215
    elif change == "identity":
        receipt["artifacts"]["cp313"]["native_sha256"] = "f" * 64
    elif change == "missing-workday":
        missing = next(row for row in receipt["items"] if row["group"].startswith("workday-forward-"))
        receipt["items"].remove(missing)
        receipt["selected_pairs"] -= 216
    elif change == "inconclusive":
        receipt["items"][0]["status"] = "INCONCLUSIVE"
    elif change == "old-version":
        receipt["version"] = "0.2.0b3"
    cert = {"performance_sha256": gate.digest_json(receipt)}
    if change == "receipt":
        receipt["items"][0]["precision_pct"] = 2.8
    if change is None:
        gate.validate_performance(receipt, cert, manifest)
    else:
        with pytest.raises(AssertionError):
            gate.validate_performance(receipt, cert, manifest)


@pytest.mark.parametrize("change", [None, "draft", "prerelease", "body", "tag_name", "name"])
def test_github_stable_release_metadata_matches_committed_notes(change):
    tag = "v" + VERSION
    notes = "# Release notes\n\nCalendar changes.\n"
    release = {"tag_name": tag, "name": "rsTimes " + VERSION, "body": notes,
               "draft": False, "prerelease": False}
    if change is None:
        verify_release_metadata(release, tag, VERSION, False, notes)
    else:
        release[change] = True if change in {"draft", "prerelease"} else "different"
        with pytest.raises(AssertionError):
            verify_release_metadata(release, tag, VERSION, False, notes)


@pytest.mark.parametrize("stage", ["candidate", "github"])
@pytest.mark.parametrize("change", [
    "absent", "complete", "receipt-only", "digest-only", "wrong-digest", "bad-measurement",
    "null-receipt", "empty-receipt", "null-digest", "empty-digest",
    "wrong-schema", "wrong-source", "wrong-sums", "missing-wheel", "changed-manifest",
])
def test_tag_performance_policy(tmp_path, monkeypatch, stage, change, archives):
    bundle = archives if stage == "candidate" else None
    run_release_stage(tmp_path, monkeypatch, stage, change, bundle)


@pytest.mark.parametrize("change", ["missing-asset", "changed-asset"])
def test_certified_assets_required(tmp_path, monkeypatch, change):
    run_release_stage(tmp_path, monkeypatch, "github", change)


@pytest.mark.parametrize("change", ["undeclared-asset", "extra-remote"])
def test_no_extra_github_assets(tmp_path, monkeypatch, change):
    run_release_stage(tmp_path, monkeypatch, "github", change)


def prepare_release(incoming, declared, change, archives):
    """Bind the five measured artifacts to their rows in a complete CI manifest."""
    if archives is None:
        incoming.mkdir()
        manifest = make_manifest(incoming, VERSION)
    else:
        shutil.copytree(archives, incoming)
        manifest = json.loads((incoming / "release-manifest.json").read_bytes())
        wheel = manifest["wheels"][0]
        if change == "missing-field":
            del manifest["workspace_crate_versions"]
        elif change == "source-hash":
            manifest["sources_sha256"]["README.md"] = "0" * 64
        elif change == "native-path":
            wheel["native"] = "rstimes/_native.other.so"
        elif change == "native-digest":
            wheel["native_sha256"] = "0" * 64
        elif change == "tag-conflict":
            wheel["tags"], manifest["wheels"][1]["tags"] = manifest["wheels"][1]["tags"], wheel["tags"]
    if declared:
        receipt, _, _ = complete_performance_receipt(current_contract())
        for row in manifest["wheels"]:
            if row["tags"][0].endswith("macosx_11_0_arm64"):
                abi = row["tags"][0].split("-")[1]
                artifact = receipt["artifacts"][abi]
                row.setdefault("native_sha256", artifact["native_sha256"])
                artifact.update(filename=row["filename"], wheel_sha256=row["sha256"],
                                native_sha256=row["native_sha256"])
        if change == "bad-measurement":
            receipt["items"][0]["precision_pct"] = 5.1
    for row in manifest["wheels"]:
        row.setdefault("native_sha256", hashlib.sha256(row["filename"].encode()).hexdigest())
    if change == "missing-wheel":
        manifest["wheels"].pop()
    cert = seal_bundle(incoming, manifest)
    if declared:
        cert.update(performance=receipt, performance_sha256=gate.digest_json(receipt))
        if change == "receipt-only":
            del cert["performance_sha256"]
        elif change == "digest-only":
            del cert["performance"]
        elif change == "wrong-digest":
            cert["performance_sha256"] = "0" * 64
        elif change in ("null-receipt", "empty-receipt"):
            cert["performance"] = None if change == "null-receipt" else {}
        elif change in ("null-digest", "empty-digest"):
            cert["performance_sha256"] = None if change == "null-digest" else ""
    if change == "changed-manifest":
        (incoming / "release-manifest.json").write_text("{}", encoding="utf-8")
    elif change == "wrong-schema":
        cert["schema"] = "other"
    elif change == "wrong-source":
        cert["source_commit"] = "b" * 40
    elif change == "wrong-sums":
        (incoming / "SHA256SUMS").write_text("", encoding="utf-8")
    return cert, manifest


def uploaded_names(args, path_type=Path):
    return {path.name for path in map(path_type, args) if path.parts[:1] == ("bundle",)}


@pytest.mark.parametrize("path_type, wheel, sums, notes", [
    (PurePosixPath, "bundle/dist/a.whl", "bundle/SHA256SUMS", "docs/releases/v1.1.2.md"),
    (PureWindowsPath, r"bundle\dist\a.whl", r"bundle\SHA256SUMS", r"docs\releases\v1.1.2.md"),
])
def test_uploaded_names(path_type, wheel, sums, notes):
    args = ["release", "create", "--notes-file", notes, "--latest", "bundle-old/b.whl", wheel, sums]
    assert uploaded_names(args, path_type) == {"a.whl", "SHA256SUMS"}


def wheel_proofs(release):
    positions = {(row["python"]["abi_tag"], row["platform"]["id"]): row["python"]
                 for row in gate.release_matrix()["include"]}
    proofs = []
    for wheel in release["wheels"]:
        abi, platform = gate.matrix_key(wheel["tags"][0])
        python = positions[abi, platform]
        proofs.append({"schema": "rstimes-wheel-proof-v1", "platform_id": platform, "abi_tag": abi,
                       "label": python["label"], "python_minor": python["minor"],
                       "free_threaded": python["free_threaded"], "gil": [not python["free_threaded"]] * 3,
                       "lanes": ["core", "core-polars", "pd3"], "status": "PASS", "mode": "full",
                       "wheel": wheel["filename"], "wheel_sha256": wheel["sha256"],
                       "native_sha256": wheel["native_sha256"], "version": release["version"]})
    return sorted(proofs, key=lambda proof: (proof["platform_id"], proof["label"]))


def test_ci_bundle_proofs_authorize_the_rechecked_archives(tmp_path, archives, monkeypatch):
    release = json.loads((archives / "release-manifest.json").read_bytes())
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GITHUB_RUN_ID", "123")
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "1")
    monkeypatch.setenv("GITHUB_SHA", release["source_commit"])
    monkeypatch.setattr(sys, "path", sys.path.copy())
    shutil.copyfile(ROOT / "pyproject.toml", "pyproject.toml")
    source = release["sdists"][0]["filename"]
    Path("staged-source/dist").mkdir(parents=True)
    shutil.copyfile(archives / "dist" / source, Path("staged-source/dist") / source)
    for proof in wheel_proofs(release):
        platform, label = proof["platform_id"], proof["label"]
        group = label if proof["free_threaded"] else "gil"
        stage = Path("staged-dist") / f"stage-dist-123-1-{platform}-{group}"
        dist = stage / "dist" / label
        dist.mkdir(parents=True)
        shutil.copyfile(archives / "dist" / proof["wheel"], dist / proof["wheel"])
        (stage / "proofs").mkdir(exist_ok=True)
        (stage / "proofs" / f"{platform}-{label}.json").write_text(json.dumps(proof))
    workflow = ROOT / ".github/workflows/ci.yml"
    body = workflow.read_text().split("<<'PYCODE'\n")[1].split("          PYCODE")[0]
    exec(compile(dedent(body), str(workflow), "exec"), {})
    bundle = Path("bundle")
    assert len(list((bundle / "dist").iterdir())) == 41
    gate.verify_verification_proofs(bundle, release)


def run_release_stage(tmp_path, monkeypatch, stage, change, archives=None):
    """Run real gates with local files and simulated GitHub transport."""
    monkeypatch.chdir(tmp_path)
    incoming = tmp_path / "incoming"
    declared = change not in {
        "absent", "undeclared-asset", "extra-remote", "missing-field", "source-hash",
        "native-path", "native-digest", "tag-conflict", "old-job",
    }
    contract = tmp_path / "contract.json"
    monkeypatch.setattr(gate, "CONTRACT_FILE", contract)
    if declared:
        contract.write_text(json.dumps(current_contract()), encoding="utf-8")
    cert, manifest = prepare_release(incoming, declared, change, archives)
    version = manifest["version"]
    receipt = cert.get("performance")
    asset = "performance-receipt.json"
    if stage != "candidate" and declared and change != "missing-asset":
        (incoming / asset).write_text(json.dumps({} if change == "changed-asset" else receipt), encoding="utf-8")
    if change == "undeclared-asset":
        (incoming / asset).write_text("{}", encoding="utf-8")

    tag = "v" + version
    source = manifest["source_commit"]
    output = tmp_path / "output"
    for key, value in {"GITHUB_REPOSITORY": gate.REPOSITORY, "GITHUB_REF_TYPE": "tag",
                       "GITHUB_REF_NAME": tag, "RELEASE_TAG": tag, "GITHUB_SHA": source,
                       "GITHUB_OUTPUT": str(output)}.items():
        monkeypatch.setenv(key, value)
    names = {row["filename"] for row in manifest["wheels"] + manifest["sdists"]}
    if change in ("absent", "complete"):
        assert len(names) == 41
    names.update(("release-manifest.json", "SHA256SUMS"))
    if change in ("absent", "complete"):
        assert len(names) == 43 and len(manifest["wheels"]) == 40
        assert len({row["tags"][0].split("-")[1] for row in manifest["wheels"]}) == 5
    if declared:
        names.add(asset)
    if change == "extra-remote":
        names.add("extra")
    release = {"tag_name": tag, "name": "rsTimes " + version, "body": "notes", "html_url": "url",
               "draft": False, "prerelease": False, "assets": [{"name": name} for name in names]}
    run, jobs = successful_ci()
    if change == "old-job":
        jobs["jobs"].append(dict(jobs["jobs"][-1], id=99, name="verify / Frozen-upstream comparisons / 3.12.10 / NumPy 2.5.3"))
        jobs["total_count"] += 1
    root = f"repos/{gate.REPOSITORY}"
    run_path = root + "/actions/runs/123"
    releases = iter([None, release])
    routes = {
        root + "/git/ref/tags/" + tag: {"object": {"type": "tag", "sha": "b" * 40}},
        root + "/git/tags/" + "b" * 40: {"object": {"type": "commit", "sha": source},
                                       "message": json.dumps(cert)},
        root + "/git/ref/tags/main": None,
        run_path: run, run_path + "/attempts/1": run,
        run_path + "/attempts/1/jobs?per_page=100": [jobs],
        run_path + "/jobs?filter=latest&per_page=100": [deepcopy(jobs)],
    }

    def api(path, missing_ok=False):
        if path == root + "/releases/tags/" + tag:
            return next(releases)
        return routes[path]

    monkeypatch.setattr(publisher, "api", api)
    monkeypatch.setattr(publisher, "api_paginated", api)
    expected = {"tag_object_sha": "b" * 40, "ci_run_id": "123", "ci_attempt": "1",
                "source_commit": source, "manifest_sha256": cert["manifest_sha256"]}
    for key, value in expected.items():
        monkeypatch.setenv("EXPECTED_" + key.upper(), value)
    monkeypatch.setattr(subprocess, "check_output", lambda *args, **kwargs: source)
    bundle = tmp_path / "bundle"

    def transport(*args):
        if args[:2] == ("run", "download"):
            assert args[args.index("--name") + 1] == "release-distributions-123-1"
            shutil.copytree(incoming, bundle)
            proofs = wheel_proofs(manifest)
            evidence = {"schema": "rstimes-verification-proofs-v1", "version": version,
                        "source_commit": source, "proofs": proofs}
            (bundle / "verification-proofs.json").write_text(json.dumps(evidence))
        elif args[:2] == ("release", "create"):
            uploaded = uploaded_names(args)
            assert uploaded == names - {"extra"}
        elif args[:2] == ("release", "download"):
            destination = Path(args[args.index("--dir") + 1])
            destination.mkdir(exist_ok=True)
            patterns = [args[i + 1] for i, arg in enumerate(args) if arg == "--pattern"]
            for name in patterns or names:
                path = incoming / name
                shutil.copyfile(path if path.exists() else incoming / "dist" / name, destination / name)
        else:
            pytest.fail(str(args))

    monkeypatch.setattr(publisher, "gh", transport)
    if not declared:
        def unexpected_validation(*args):
            pytest.fail("No performance declaration to validate")

        monkeypatch.setattr(gate, "validate_performance", unexpected_validation)
    if stage == "candidate":
        Path("evidence").mkdir()

        def recheck(command, *, check):
            assert check and command[1:4] == ["-I", "-B", "tools/distribution_manifest.py"]
            run_manifest(monkeypatch, command[4:])

        monkeypatch.setattr(subprocess, "run", recheck)
        execute = gate.main
    else:
        shutil.copytree(incoming, bundle)
        Path("docs/releases").mkdir(parents=True)
        Path(f"docs/releases/{tag}.md").write_text("notes", encoding="utf-8")
        execute = publisher.main
    if change not in ("absent", "complete"):
        with pytest.raises(AssertionError):
            execute()
        if change in ("missing-field", "source-hash", "native-path", "native-digest"):
            rechecked = json.loads(Path("evidence/source-rechecked-manifest.json").read_bytes())
            assert rechecked == json.loads((archives / "release-manifest.json").read_bytes())
            assert rechecked != manifest
        if change == "tag-conflict":
            assert bundle.exists() and not Path("evidence/source-rechecked-manifest.json").exists()
        if change == "old-job":
            assert not bundle.exists() and not Path("evidence/ci-attempt-audit.json").exists()
        assert not output.exists()
        assert not Path("evidence/release-authorization.json").exists()
        return
    execute()
    if stage == "candidate":
        assert json.loads(Path("evidence/release-authorization.json").read_bytes()) == cert
        assert json.loads(Path("evidence/source-rechecked-manifest.json").read_bytes()) == manifest
        assert dict(line.split("=", 1) for line in output.read_text().splitlines()) == expected
        assert json.loads(Path("evidence/ci-attempt-audit.json").read_bytes())["attempts"][0]["jobs"] == 32
        assert (bundle / asset).exists() == declared
        if declared:
            assert json.loads((bundle / asset).read_text(encoding="utf-8")) == receipt
    else:
        evidence = json.loads(Path("evidence/github-release.json").read_text(encoding="utf-8"))
        assert set(evidence["files_sha256"]) == names
        assert len(names) == (44 if declared else 43)


def test_missing_and_historical_contracts_cannot_authorize_current_release(tmp_path, monkeypatch):
    receipt, cert, historical = complete_performance_receipt()
    assert len(historical["wheels"]) == 6
    monkeypatch.setattr(gate, "CONTRACT_FILE", tmp_path / "missing.json")
    with pytest.raises(AssertionError, match="No active release performance contract frozen"):
        gate.validate_performance(receipt, cert, historical)
    monkeypatch.setattr(gate, "CONTRACT_FILE", HISTORICAL)
    gate.validate_performance(receipt, cert, historical)
    with pytest.raises(AssertionError):
        gate.validate_performance(receipt, cert, make_manifest(tmp_path, VERSION))


def run_manifest(monkeypatch, arguments):
    with monkeypatch.context() as patch:
        patch.setattr(sys, "argv", [manifest.__file__, *arguments])
        patch.setattr(subprocess, "check_output", lambda *args, **kwargs: "a" * 40)
        manifest.main()


@pytest.fixture(scope="module")
def archives(tmp_path_factory):
    directory = tmp_path_factory.mktemp("archives")
    rows = make_manifest(directory, VERSION)
    payload = wheel_payload()
    for wheel in rows["wheels"]:
        write_wheel(directory / "dist" / wheel["filename"], payload)
    write_sdist(directory / "dist" / rows["sdists"][0]["filename"], sdist_payload())
    with pytest.MonkeyPatch.context() as patch:
        run_manifest(patch, ["--directory", str(directory / "dist"), "--sdists", "1",
                             "--complete", "--output", str(directory / "release-manifest.json")])
    return directory


@pytest.mark.parametrize("change", [
    "missing-field", "source-hash", "native-path", "native-digest", "tag-conflict", "old-job",
])
def test_candidate_rechecks_complete_archives(tmp_path, monkeypatch, archives, change):
    run_release_stage(tmp_path, monkeypatch, "candidate", change, archives)
