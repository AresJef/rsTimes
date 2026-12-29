"""Release-gate negatives and dependency policy, independent of candidate speed."""
from email.message import Message
import importlib.util
import json
import re
from textwrap import dedent
from pathlib import Path
import sys
import tomllib

from packaging.requirements import Requirement
import pytest


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("_release_manifest_tests", ROOT / "tools/distribution_manifest.py")
manifest = importlib.util.module_from_spec(spec)
spec.loader.exec_module(manifest)


def wheel_rows():
    """Build tags from the explicitly approved ABI/platform definition."""
    result = []
    for row in manifest.release_matrix()["include"]:
        py = row["python"]["interpreter_tag"]
        abi = row["python"]["abi_tag"]
        platform = row["platform"]
        tag = platform.get("wheel_platform")
        if tag is None:
            tag = "macosx_" + row["macos_deployment_target"].replace(".", "_") + platform["wheel_suffix"]
        result.append({"tags": [f"{py}-{abi}-{tag}"]})
    return result


def test_full_matrix_has_40_positions_and_eight_pilots():
    rows = wheel_rows()
    assert len(rows) == 40
    selected = manifest.release_matrix()["include"]
    assert sum(not row["python"]["free_threaded"] for row in selected) == 24
    assert sum(row["python"]["free_threaded"] for row in selected) == 16
    pilots = manifest.release_matrix("pilot")["include"]
    assert len(pilots) == 8
    assert sum(not row["python"]["free_threaded"] for row in pilots) == 4
    manifest.validate_matrix(rows, complete=True)


@pytest.mark.parametrize("tag", [
    "cp311-cp311-win_amd64", "cp312-cp312-win_amd64", "cp313-cp313-win32",
    "cp313-cp313t-win_amd64", "cp315-cp315-linux_aarch64",
    "cp314-cp314t-macosx_11_0_x86_64",
    "cp313-cp313-manylinux_2_17_x86_64", "cp313-cp313-macosx_11_0_universal2",
])
def test_unsupported_release_tags_are_rejected(tag):
    with pytest.raises(AssertionError):
        manifest.matrix_key(tag)


@pytest.mark.parametrize("kind", ["missing", "duplicate", "old16", "empty"])
def test_incomplete_or_duplicate_bundle_cannot_pass_by_count(kind):
    rows = wheel_rows()
    rows = {"missing": rows[:-1], "duplicate": rows[:-1] + rows[:1],
            "old16": rows[:16], "empty": []}[kind]
    with pytest.raises(AssertionError):
        manifest.validate_matrix(rows, complete=True)
    with pytest.raises(AssertionError):
        manifest.validate_matrix(rows)


def test_free_threaded_wheels_are_distinct_from_same_minor_ordinary_wheels():
    assert manifest.matrix_key("cp314-cp314-win_amd64") == ("cp314", "windows-x86_64")
    assert manifest.matrix_key("cp314-cp314t-win_amd64") == ("cp314t", "windows-x86_64")
    assert manifest.matrix_key("cp315-cp315t-musllinux_1_2_aarch64") == ("cp315t", "linux-musl-arm64")
    ordinary = [row for row in wheel_rows() if "t-" not in row["tags"][0]]
    with pytest.raises(AssertionError):
        manifest.validate_matrix(ordinary, complete=True)


def test_free_threaded_interpreters_keep_actual_abi_and_dependency_floor():
    rows = manifest.release_matrix()["include"]
    for row in rows:
        py = row["python"]
        assert py["linux_python"] == f"/opt/python/{py['interpreter_tag']}-{py['abi_tag']}/bin/python"
        assert py["free_threaded"] is py["label"].endswith("t")
        assert py["linux_interpreter"] == "python" + py["label"]
        if py["free_threaded"] and row["platform"]["id"] == "macos-x86_64":
            assert row["macos_deployment_target"] == "14.0"


def test_dependency_policy_matches_approved_platform_boundaries():
    from rstimes._core.optional import _minimum_dependency_version

    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["dependencies"] == [
        "numpy>=2.5.3", "packaging>=22.0", "tzdata>=2026.5; sys_platform == 'win32'",
    ]
    assert project["optional-dependencies"]["dateutil"] == ["python-dateutil>=2.9"]
    assert project["optional-dependencies"]["polars"] == ["polars>=2.0.0"]
    assert len(dependency_warning_matrix(
        manifest.declared_requirements(project), _minimum_dependency_version,
    )) == 40


def test_dependency_policy_rejects_a_unix_intel_only_conflict():
    from rstimes._core.optional import _minimum_dependency_version

    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    requirements = manifest.declared_requirements(project)
    conflict = Requirement('pandas>=9.9; extra == "pandas" and platform_machine == "x86_64"')
    unix_intel = {"macos-x86_64", "linux-x86_64", "linux-musl-x86_64"}

    with pytest.raises(AssertionError, match=r">=9\.9"):
        dependency_warning_matrix([*requirements, conflict], _minimum_dependency_version)

    rows = dependency_warning_matrix(requirements, _minimum_dependency_version)
    matches = {(row["platform"], row["abi"]) for row in rows
               if conflict.marker.evaluate(dict(row["environment"], extra="pandas"))}
    abis = ("cp313", "cp314", "cp314t", "cp315", "cp315t")
    assert matches == {(platform, abi) for platform in unix_intel for abi in abis}
    assert len(matches) == 15 and len(rows) - len(matches) == 25


def dependency_warning_matrix(requirements, minimum):
    """Compare installer and adapter floors in every approved release position."""
    rows = []
    for row in manifest.release_matrix()["include"]:
        platform = row["platform"]
        environment = manifest.marker_environment(row)
        default_dependencies = {
            rule.name: str(rule.specifier) for rule in requirements
            if rule.marker is None or rule.marker.evaluate(environment)
        }
        assert "pandas" not in default_dependencies and "polars" not in default_dependencies
        assert default_dependencies["packaging"] == ">=22.0"

        position = {"abi": row["python"]["abi_tag"], "platform": platform["id"]}
        floors = {}
        pandas3 = environment["python_version"] == "3.15" or platform["id"] == "windows-arm64"
        python_version = tuple(map(int, environment["python_version"].split(".")))
        for package, expected in (("pandas", "3.0.6" if pandas3 else "2.3.3"), ("polars", "2.0.0")):
            environment["extra"] = package
            chosen = [
                str(rule.specifier) for rule in requirements if rule.name == package
                and (rule.marker is None or rule.marker.evaluate(environment))
            ]
            actual = minimum(package, python_version, environment["sys_platform"], environment["platform_machine"])
            assert chosen == [f">={expected}"] and actual == expected, {
                **position, "dependency": package, "metadata": chosen,
                "runtime": actual, "expected": expected,
            }
            floors[package] = {"metadata": chosen[0], "runtime": actual}
        rows.append({**position, "environment": dict(environment, extra=""), "floors": floors})
    return rows


def test_normalized_markers_are_compared_by_meaning_and_not_text():
    project = {
        "dependencies": ["numpy>=2.5.3"],
        "optional-dependencies": {
            "pandas": ["pandas>=3.0.6; python_version >= '3.15' or sys_platform == 'win32'"],
        },
    }
    metadata = Message()
    metadata["Provides-Extra"] = "pandas"
    metadata["Requires-Dist"] = "numpy>=2.5.3"
    metadata["Requires-Dist"] = (
        "pandas>=3.0.6; (extra == 'pandas' and python_full_version >= '3.15')"
        " or (sys_platform == 'win32' and extra == 'pandas')"
    )
    manifest.validate_requirements(project, metadata)
    del metadata["Requires-Dist"]
    metadata["Requires-Dist"] = "numpy>=2.5.3"
    metadata["Requires-Dist"] = "pandas>=3.0.6"
    with pytest.raises(AssertionError):
        manifest.validate_requirements(project, metadata)


@pytest.mark.parametrize("machine,should_reject", [("aarch64", True), ("arm64", False)])
def test_release_checker_uses_linux_arm64_marker_spelling(machine, should_reject):
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    metadata = Message()
    for extra in project["optional-dependencies"]:
        metadata["Provides-Extra"] = extra
    for rule in manifest.declared_requirements(project):
        metadata["Requires-Dist"] = str(rule)
    manifest.validate_requirements(project, metadata)
    metadata["Requires-Dist"] = (
        'polars>=2.0.0; sys_platform == "linux" and '
        f'platform_machine == "{machine}" and extra == ""'
    )
    if should_reject:
        with pytest.raises(AssertionError):
            manifest.validate_requirements(project, metadata)
    else:
        manifest.validate_requirements(project, metadata)


def test_release_marker_environment_covers_approved_platform_identities():
    expected = {
        "linux-arm64": ("linux", "aarch64"),
        "linux-musl-arm64": ("linux", "aarch64"),
        "linux-x86_64": ("linux", "x86_64"),
        "linux-musl-x86_64": ("linux", "x86_64"),
        "macos-arm64": ("darwin", "arm64"),
        "macos-x86_64": ("darwin", "x86_64"),
        "windows-arm64": ("win32", "ARM64"),
        "windows-x86_64": ("win32", "AMD64"),
    }
    positions = {}
    for row in manifest.release_matrix()["include"]:
        label = row["platform"]["id"], row["python"]["abi_tag"]
        environment = manifest.marker_environment(row)
        assert label not in positions
        positions[label] = environment["sys_platform"], environment["platform_machine"]
    abis = ("cp313", "cp314", "cp314t", "cp315", "cp315t")
    assert positions == {(platform, abi): identity for platform, identity in expected.items() for abi in abis}


def test_1_1_1_release_note_limits_the_fsp_no_scan_path():
    notes = (ROOT / "docs/releases/v1.1.1.md").read_text(encoding="utf-8")
    bullet, = (line for line in notes.splitlines() if line.startswith("- `Pddt.fsp`"))
    assert bullet == (
        "- `Pddt.fsp` can return the input without scanning when all three conditions hold: "
        "the instance's type is `Pddt` itself, it has no time zone, "
        "and its storage unit already satisfies the requested precision. "
        "Subclasses and timezone-aware indexes use the existing path at lower precisions. "
        "The separate, existing direct return for any valid `precision >= 9` also applies "
        "to subclasses and timezone-aware indexes."
    )


def test_pilot_rejects_crossed_abi_and_platform():
    pilot = manifest.release_matrix("pilot")
    for tag in ("cp314-cp314t-manylinux_2_28_x86_64", "cp315-cp315t-win_amd64"):
        manifest.validate_matrix([{"tags": [tag]}])
        with pytest.raises(AssertionError, match="Unapproved native matrix position"):
            manifest.validate_matrix([{"tags": [tag]}], matrix=pilot)


@pytest.mark.parametrize("group", ["pythons", "free_threaded_pythons"])
def test_patch_must_match_minor(group):
    matrix = json.loads((ROOT / manifest.MATRIX_FILE).read_bytes())
    matrix[group][0]["version"] = "3.12.10"
    with pytest.raises(AssertionError, match="patch version does not match minor"):
        manifest._release_matrix("full", json.dumps(matrix).encode())


def test_complete_derives_count_and_rejects_old_override(tmp_path, monkeypatch):
    args = ["manifest", "--directory", str(tmp_path), "--sdists", "0",
            "--complete", "--output", str(tmp_path / "result.json")]
    monkeypatch.setattr(sys, "argv", args + ["--wheels", "48"])
    with pytest.raises(AssertionError, match="Expected 40 wheels, requested 48"):
        manifest.main()
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    tags = {}
    for row in wheel_rows():
        path = tmp_path / f"rstimes-{version}-{row['tags'][0]}.whl"
        path.touch()
        tags[path] = dict(row, filename=path.name, sha256="0" * 64)
    monkeypatch.setattr(sys, "argv", args)
    monkeypatch.setattr(manifest, "check_wheel", lambda path, version, matrix: tags[path])
    monkeypatch.setattr(manifest.subprocess, "check_output", lambda *args, **kwargs: "a" * 40)
    manifest.main()
    assert len(json.loads((tmp_path / "result.json").read_bytes())["wheels"]) == 40


def test_explicit_sdist_jobs_match_native_matrix():
    workflow = (ROOT / ".github/workflows/build.yml").read_text(encoding="utf-8")
    section = workflow.split("\n  sdist:\n")[1].split("\n    env:")[0]
    jobs = section.split("          - python: ")[1:]
    expected = {("3.13", "macos-arm64"), ("3.15", "linux-musl-arm64")}
    assert len(jobs) == len(expected)
    for job in jobs:
        python, platform = job.split("            platform:\n")
        # These inline mappings contain only quoted strings and booleans.
        fields = json.loads(re.sub(r"(\w+): ", r'"\1": ', python))
        host = dict(line.strip().split(": ", 1) for line in platform.splitlines())
        expected.remove((fields["label"], host["id"]))
        row, = [row for row in manifest.release_matrix()["include"]
                if row["python"]["label"] == fields["label"] and row["platform"]["id"] == host["id"]]
        assert {"label", "minor", "version", "free_threaded"} <= fields.keys()
        assert fields.items() <= row["python"].items()
        assert {key: value.strip('"') for key, value in host.items()} == {
            key: row["platform"][key] for key in ("id", "runner", "arch", "target", "container", "manylinux")
        }

    dedicated = workflow.split("\n  sdist-macos-arm64-314t:\n")[1]
    row, = [row for row in manifest.release_matrix()["include"]
            if row["python"]["label"] == "3.14t" and row["platform"]["id"] == "macos-arm64"]
    for key, value in (("runs-on", row["platform"]["runner"]), ("python-version", row["python"]["version"]),
                       ("architecture", row["platform"]["arch"]), ("freethreaded", "true"),
                       ("MACOSX_DEPLOYMENT_TARGET", row["macos_deployment_target"]),
                       *[(field, row["platform"][field]) for field in ("target", "manylinux", "container")]):
        assert re.search(rf'^ +{key}: "?{re.escape(value)}"?$', dedicated, re.M)
    assert '--platform-id "macos-arm64" --python-minor "3.14" --mode sdist --free-threaded' in dedicated


def test_internal_runtime_fingerprint(tmp_path, monkeypatch):
    action = (ROOT / ".github/actions/internal-polars-runtime/action.yml").read_text(encoding="utf-8")
    step, cache = action.split("      id: fingerprint\n")[1].split("      id: cache\n")
    key = cache.split("        key: ")[1].splitlines()[0]
    assert key == ("internal-polars-v3-${{ steps.fingerprint.outputs.sha256 }}-"
                   "${{ hashFiles('.github/polars-upstream.json', '.github/actions/internal-polars-runtime/action.yml', "
                   "'tools/prepare_polars_ci.py') }}")
    code = dedent(step.split("<<'PYCODE'\n")[1].split("        PYCODE")[0])
    assert "${{" not in code
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))

    def fingerprint(values):
        output.write_text("", encoding="utf-8")
        for name, value in values.items():
            monkeypatch.setenv(name, value)
        exec(code, {})
        line = output.read_text(encoding="utf-8").strip()
        assert re.fullmatch("sha256=[a-f0-9]{64}", line)
        return line

    def inputs(source):
        for row in manifest._release_matrix("full", source)["include"]:
            py, host = row["python"], row["platform"]
            if not py["free_threaded"]:
                continue
            os_name = {"linux": "Linux", "windows": "Windows", "macos": "macOS"}[host["id"].split("-")[0]]
            interpreter = {"Linux": py["linux_interpreter"], "Windows": r"C:\Users\runner\python.exe",
                           "macOS": "/opt/python/bin/python"}[os_name]
            yield dict(PLATFORM_ID=host["id"], PYTHON_VERSION=py["version"], ABI_TAG=py["abi_tag"],
                       INTERPRETER=interpreter, TARGET=host["target"], MANYLINUX=host["manylinux"],
                       CONTAINER=host["container"], DEPLOYMENT_TARGET=row["macos_deployment_target"],
                       HOST_OS=os_name, HOST_ARCH=host["arch"].upper())

    source = (ROOT / manifest.MATRIX_FILE).read_bytes()
    values = list(inputs(source))
    hashes = [fingerprint(row) for row in values]
    assert len(set(hashes)) == len(hashes) == 16
    matrix = json.loads(source)
    matrix["pythons"][0]["version"] = "3.13.99"
    assert hashes == [fingerprint(row) for row in inputs(json.dumps(matrix).encode())]
    linux = next(row for row in values if row["HOST_OS"] == "Linux")
    mac = next(row for row in values if row["HOST_OS"] == "macOS")
    assert mac["MANYLINUX"] == mac["CONTAINER"] == "off"
    assert fingerprint(linux) != fingerprint(dict(linux, CONTAINER=linux["CONTAINER"][:-64] + "0" * 64))
    assert fingerprint(mac) != fingerprint(dict(mac, DEPLOYMENT_TARGET="15.0"))
    fingerprint(dict(linux, DEPLOYMENT_TARGET=""))
    for field in mac:
        with pytest.raises(SystemExit, match=field):
            fingerprint(dict(mac, **{field: ""}))

    bindings = {field: "inputs." + field.lower().replace("_", "-") for field in mac}
    bindings.update(DEPLOYMENT_TARGET="env.MACOSX_DEPLOYMENT_TARGET", HOST_OS="runner.os", HOST_ARCH="runner.arch")
    assert dict(re.findall(r"^        (\w+): \$\{\{ (.*?) \}\}$", step, re.M)) == bindings
    action_call = "uses: ./.github/actions/internal-polars-runtime\n"
    for name, jobs in (("build.yml", ["native-macos-arm64-314t", "native-t"]),
                       ("verify-published.yml", ["public-install-t"]), ("publish.yml", [])):
        workflow = (ROOT / ".github/workflows" / name).read_text(encoding="utf-8")
        assert workflow.count(action_call) == len(jobs)
        for job in jobs:
            section = workflow.split(f"\n  {job}:\n")[1]
            section = re.split(r"^  [\w-]+:", section, maxsplit=1, flags=re.M)[0]
            before, after = section.split(action_call)
            call = after.split("\n      - ", 1)[0]
            if job == "native-macos-arm64-314t":
                row, = [row for row in manifest.release_matrix()["include"]
                        if row["python"]["label"] == "3.14t" and row["platform"]["id"] == "macos-arm64"]
                platform = row["platform"]
                assert f'MACOSX_DEPLOYMENT_TARGET: "{row["macos_deployment_target"]}"' in before
                assert dict(re.findall(r'^          ([\w-]+): "?([^"\n]+)"?$', call, re.M)) == {
                    "platform-id": platform["id"], "python-version": row["python"]["version"],
                    "abi-tag": row["python"]["abi_tag"], "target": platform["target"],
                    "manylinux": platform["manylinux"], "container": platform["container"],
                    "interpreter": "${{ steps.python.outputs.python-path }}",
                }
                continue
            assert "MACOSX_DEPLOYMENT_TARGET: ${{ matrix.macos_deployment_target }}" in before
            assert re.search(r"matrix: .*outputs\.t(?:-matrix)?\)", before)
            assert dict(re.findall(r"^          ([\w-]+): \$\{\{ (.*?) \}\}$", call, re.M)) == {
                "platform-id": "matrix.platform.id", "python-version": "matrix.python.version",
                "abi-tag": "matrix.python.abi_tag", "target": "matrix.platform.target",
                "manylinux": "matrix.platform.manylinux", "container": "matrix.platform.container",
                "interpreter": "runner.os == 'Linux' && matrix.python.linux_interpreter || steps.python.outputs.python-path",
            }


pytestmark = pytest.mark.core
