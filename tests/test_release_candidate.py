"""Check the exact-source, exact-artifact publication gate."""
from copy import deepcopy
import hashlib
import io
import json
import shutil
import subprocess
from pathlib import Path, PurePosixPath, PureWindowsPath
import sys
from textwrap import dedent
import tomllib
from urllib.error import HTTPError
import urllib.request

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
try:
    import github_release as publisher
    from github_release import verify_release_metadata
    import release_candidate as gate
finally:
    sys.path.pop(0)


HISTORICAL = ROOT / "docs/releases/1.1.1/records/performance-contract.json"
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]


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
    names = [f"CPython {row['python']['label']} / {row['platform']['id']}"
             for row in gate.release_matrix()["include"]]
    names += ["Select approved native matrix", "Rust quality",
              "Independent sdist / macos-arm64 / 3.13", "Independent sdist / linux-musl-arm64 / 3.15",
              "Independent sdist / macos-arm64 / 3.14t",
              "Verify complete native wheel and sdist bundle",
              "Frozen-upstream comparisons / 3.13.17 / NumPy 2.5.3"]
    return run, {"total_count": len(names), "jobs": [
        {"name": "verify / " + name, "status": "completed", "conclusion": "success"} for name in names]}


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
        gate.validate_ci(run, jobs, certificate())
    else:
        with pytest.raises((AssertionError, ValueError)):
            gate.validate_ci(run, jobs, certificate())


@pytest.mark.parametrize("minor", ["3.14t", "3.15t"])
def test_ci_gate_does_not_substitute_an_ordinary_job_for_a_t_job(minor):
    run, jobs = successful_ci()
    name = f"verify / CPython {minor} / windows-x86_64"
    jobs["jobs"] = [job for job in jobs["jobs"] if job["name"] != name]
    jobs["total_count"] -= 1
    with pytest.raises((AssertionError, ValueError)):
        gate.validate_ci(run, jobs, certificate())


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
    original.write_text(json.dumps(manifest))
    cert = certificate()
    cert.update(schema="rstimes-verified-release-v1", version=manifest["version"])
    cert["manifest_sha256"] = hashlib.sha256(original.read_bytes()).hexdigest()
    (tmp_path / "SHA256SUMS").write_text("".join(
        row["sha256"] + "  dist/" + row["filename"] + "\n" for row in rows))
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
        original.write_text(original.read_text() + " ")
    if change is None:
        assert gate.verify_bundle(tmp_path, cert) == manifest
    else:
        with pytest.raises(AssertionError):
            gate.verify_bundle(tmp_path, cert)


def test_occupied_pypi_version_must_contain_only_identical_files(tmp_path, monkeypatch):
    workflow = ROOT / ".github/workflows/publish.yml"
    step = "      - name: Verify downloaded and any existing PyPI files\n"
    source = workflow.read_text()
    assert source.count(step) == 1, "Find the verification step in the actual workflow"
    shell = source.split(step, 1)[1].split("\n      - ", 1)[0] + "\n"
    start = "          python3 - <<'PYCODE'\n"
    finish = "          PYCODE\n"
    assert shell.count(start) == shell.count(finish) == 1
    assert shell.index("sha256sum --check SHA256SUMS") < shell.index(start)
    body = dedent(shell.split(start, 1)[1].split(finish, 1)[0])
    program = compile(body, str(workflow), "exec")

    manifest = {"version": VERSION,
                "wheels": [{"filename": "wheel.whl", "sha256": "a" * 64}],
                "sdists": [{"filename": "sdist.tar.gz", "sha256": "b" * 64}]}
    monkeypatch.chdir(tmp_path)
    (tmp_path / "release-manifest.json").write_text(json.dumps(manifest))
    url = "https://pypi.org/pypi/rsTimes/" + VERSION + "/json"

    def verify(files=(), status=None):
        def respond(request):
            assert request == url
            if status:
                raise HTTPError(request, status, "offline test", None, None)
            content = {"urls": [{"filename": name, "digests": {"sha256": sha}}
                                for name, sha in files]}
            return io.BytesIO(json.dumps(content).encode())

        monkeypatch.setattr(urllib.request, "urlopen", respond)
        exec(program, {})

    verify((("wheel.whl", "a" * 64), ("sdist.tar.gz", "b" * 64)))
    verify((("wheel.whl", "a" * 64),))
    verify(status=404)
    for name, sha in (("wheel.whl", "b" * 64), ("other.whl", "a" * 64)):
        with pytest.raises(AssertionError, match=name):
            verify(((name, sha),))
    with pytest.raises(HTTPError) as observed:
        verify(status=500)
    assert observed.value.code == 500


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


@pytest.mark.parametrize("stage", ["candidate", "github", "public"])
@pytest.mark.parametrize("change", [
    "absent", "complete", "receipt-only", "digest-only", "wrong-digest", "bad-measurement",
    "null-receipt", "empty-receipt", "null-digest", "empty-digest",
    "wrong-schema", "wrong-source", "wrong-sums", "missing-wheel", "changed-manifest",
])
def test_tag_performance_policy(tmp_path, monkeypatch, stage, change, archives):
    bundle = archives if stage == "candidate" and change in ("absent", "complete") else None
    run_release_stage(tmp_path, monkeypatch, stage, change, bundle)


@pytest.mark.parametrize("stage", ["github", "public"])
@pytest.mark.parametrize("change", ["missing-asset", "changed-asset"])
def test_certified_assets_required(tmp_path, monkeypatch, stage, change):
    run_release_stage(tmp_path, monkeypatch, stage, change)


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
        (incoming / "release-manifest.json").write_text("{}")
    elif change == "wrong-schema":
        cert["schema"] = "other"
    elif change == "wrong-source":
        cert["source_commit"] = "b" * 40
    elif change == "wrong-sums":
        (incoming / "SHA256SUMS").write_text("")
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


def run_release_stage(tmp_path, monkeypatch, stage, change, archives=None, *, real_recheck=False):
    """Run real gates with local files and simulated GitHub transport."""
    monkeypatch.chdir(tmp_path)
    incoming = tmp_path / "incoming"
    declared = change == "complete" or (archives is None and change not in ("absent", "undeclared-asset", "extra-remote"))
    contract = tmp_path / "contract.json"
    monkeypatch.setattr(gate, "CONTRACT_FILE", contract)
    if declared:
        contract.write_text(json.dumps(current_contract()))
    cert, manifest = prepare_release(incoming, declared, change, archives)
    version = manifest["version"]
    receipt = cert.get("performance")
    asset = "performance-receipt.json"
    if stage != "candidate" and declared and change != "missing-asset":
        (incoming / asset).write_text(json.dumps({} if change == "changed-asset" else receipt))
    if change == "undeclared-asset":
        (incoming / asset).write_text("{}")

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
        jobs["jobs"].append(dict(jobs["jobs"][-1], name="verify / Frozen-upstream comparisons / 3.12.10 / NumPy 2.5.3"))
        jobs["total_count"] += 1
    responses = iter([{"object": {"type": "tag", "sha": "b" * 40}},
                      {"object": {"type": "commit", "sha": source}, "message": json.dumps(cert)},
                      *((run, jobs) if stage == "candidate" else (None, release))])
    monkeypatch.setattr(publisher, "api", lambda *args, **kwargs: next(responses))
    monkeypatch.setattr(subprocess, "check_output", lambda *args, **kwargs: source)
    bundle = tmp_path / "bundle"
    downloads = []

    def transport(*args):
        if args[:2] == ("run", "download"):
            shutil.copytree(incoming, bundle)
        elif args[:2] == ("release", "create"):
            uploaded = uploaded_names(args)
            assert uploaded == names - {"extra"}
        elif args[:2] == ("release", "download"):
            destination = Path(args[args.index("--dir") + 1])
            destination.mkdir(exist_ok=True)
            patterns = [args[i + 1] for i, arg in enumerate(args) if arg == "--pattern"]
            downloads.append(patterns)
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
            assert check and command[1] == "tools/distribution_manifest.py"
            if not real_recheck:
                Path(command[command.index("--output") + 1]).write_text(json.dumps(manifest))
            else:
                run_manifest(monkeypatch, command[2:])

        monkeypatch.setattr(subprocess, "run", recheck)
        execute = gate.main
    elif stage == "github":
        shutil.copytree(incoming, bundle)
        Path("docs/releases").mkdir(parents=True)
        Path(f"docs/releases/{tag}.md").write_text("notes")
        execute = publisher.main
    else:
        workflow = ROOT / ".github/workflows/verify-published.yml"
        body = workflow.read_text().split("python - <<'PYCODE'\n", 1)[1].split("          PYCODE", 1)[0]
        program = compile(dedent(body), str(workflow), "exec")
        monkeypatch.setattr(sys, "path", sys.path.copy())

        def execute():
            exec(program, {})

    if change not in ("absent", "complete"):
        error = FileNotFoundError if stage == "public" and change == "missing-asset" else AssertionError
        reason = None
        if archives is not None:
            reason = {"tag-conflict": "Wheel filename and tags disagree",
                      "old-job": "Unexpected CI job count"}.get(change, "Source-rechecked manifest differs")
        with pytest.raises(error, match=reason):
            execute()
        assert not output.exists()
        assert not Path("evidence/release-authorization.json").exists()
        return
    execute()
    if stage == "candidate":
        assert json.loads(Path("evidence/release-authorization.json").read_bytes()) == cert
        assert json.loads(Path("evidence/source-rechecked-manifest.json").read_bytes()) == manifest
    if stage == "github":
        evidence = json.loads(Path("evidence/github-release.json").read_text())
        assert set(evidence["files_sha256"]) == names
        assert len(names) == (44 if declared else 43)
    else:
        assert len(json.loads(output.read_text().splitlines()[0].removeprefix("matrix="))["include"]) == 40
        assert (bundle / asset).exists() == declared
        if declared:
            assert json.loads((bundle / asset).read_text()) == receipt
        if stage == "public":
            assert downloads == [["release-manifest.json", "SHA256SUMS"]] + ([[asset]] if declared else [])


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
    from test_wave3_packaging_guards import manifest

    with monkeypatch.context() as patch:
        patch.setattr(sys, "argv", [manifest.__file__, *arguments])
        patch.setattr(subprocess, "check_output", lambda *args, **kwargs: "a" * 40)
        manifest.main()


@pytest.fixture(scope="module")
def archives(tmp_path_factory):
    from test_wave3_packaging_guards import wheel_payload, write_wheel, sdist_payload, write_sdist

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
    "absent", "complete", "missing-field", "source-hash", "native-path", "native-digest", "tag-conflict", "old-job",
])
def test_candidate_rechecks_complete_archives(tmp_path, monkeypatch, archives, change):
    run_release_stage(tmp_path, monkeypatch, "candidate", change, archives, real_recheck=True)
