"""Offline checks for the repository's block-style Actions workflows and composites."""
from collections import Counter
import json
from pathlib import Path
import re
import runpy
from textwrap import dedent

import pytest


pytestmark = pytest.mark.core
ROOT = Path(__file__).resolve().parents[2]
GITHUB = ROOT / ".github"
FULL = "inputs.profile == 'full'"
TRANSIT = ("stage-", "publication-", "public-verification-metadata-")

RUN_SUFFIX = "${{ github.run_id }}-${{ github.run_attempt }}"
REPORTS = (
    "release-distributions-", "release-metadata-", "evidence-", "release-gate-",
    "github-release-receipt-", "pypi-readback-receipt-", "public-select-receipt-",
    "public-verification-",
)

# Keep write signals separate from job/step names. A workflow_run subscription
# must name the publisher, but must never grant the subscriber write access.
JS_WRITE = r"\.\s*(?:create|update|delete(?!Artifact\b)|cancel|reRun|add|upload|dispatch|merge)\w*\s*\("
WRITE = re.compile(
    r"\bpermissions\s*:\s*write-all\b|"
    r"\b(?:contents|id-token|packages|deployments|pages|issues|pull-requests|checks|"
    r"statuses|discussions|security-events|attestations|repository-projects)\s*:\s*write\b|"
    r"\benvironment\s*:\s*(?:\{?\s*name\s*:\s*)?[^\n]*(?:pypi|prod|release|crates|npm)|"
    r"\bgit\s+(?:-[^\n;&|]*?\s+)?(?:push\b|[$])|"
    r"\b(?:twine|uv|poetry|maturin|cargo|npm|pnpm|yarn)\s+(?:upload|publish)\b|"
    r"\bgh\s+release\s+(?:create|upload|edit|delete)\b|"
    r"\b(?:docker\s+push|terraform\s+apply|pulumi\s+up|helm\s+upgrade|"
    r"kubectl\s+apply|wrangler\s+deploy|flyctl\s+deploy)\b|"
    r"publish[-_a-z0-9]*\.(?:py|sh|js|ts|rb)\b|"
    r"\b(?:pypi-publish|action-gh-release|release-action|deploy-pages)\b|"
    r"\buses\s*:[^\n]*(?:publish|deploy|release|push-to-registry)|"
    r"\b(?:fetch|axios|execSync|require)\s*\(|\bgithub\.(?:request|graphql)\b|"
    rf"\b(?:github|octokit|rest|actions)(?:\s*\.\s*\w+)*\s*{JS_WRITE}|"
    r"\b(?:curl|wget)\b[^\n]*(?:-X\s*(?:POST|PUT|PATCH|DELETE)|--data|-d\s)",
    re.I)
STRONG_NAME = re.compile(
    r"\b(?:publish\w*|deploy\w*|upload (?:release|assets?|to (?:pypi|npm))|"
    r"(?:push|create|upload) (?:git |docker )?(?:tags?|images?|releases?)|"
    r"git push|docker push|release (?:create|upload|assets?|publish|to)|"
    r"gh release|twine upload|terraform apply|pulumi up|helm upgrade|kubectl apply)\b|^release$", re.I)


def workflow_text(text):
    """Strip YAML comments without editing script bodies or quoted values."""
    lines = []
    scalar_indent = None
    for line in text.splitlines():
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip())
        if scalar_indent is not None and indent > scalar_indent:
            lines.append(line)
            continue
        scalar_indent = None
        if line.lstrip().startswith("#"):
            continue
        if not any(quote in line for quote in ("'", '"')):
            line = re.split(r"[ \t]+#", line, maxsplit=1)[0]
        quoted = re.match(r"""^ *(?:- +)?(['"])(.*?)\1 *:""", line)
        assert not quoted, f"quoted key {quoted[2]}"
        if re.search(r": +[|>][-+]? *$", line):
            scalar_indent = indent + (2 if line.lstrip().startswith("- ") else 0)
        lines.append(line.rstrip())
    return "\n".join(lines) + "\n"


def member(text, key):
    """Bind a direct key to its complete value, including indented lines."""
    matches = re.findall(rf"^{key} *:[ \t]*(.*)\n((?: .*\n)*)", text.rstrip() + "\n", re.M)
    assert len(matches) <= 1, f"duplicate {key}"
    return matches[0] if matches else None


def field(text, key):
    value = member(text, key)
    if value is None:
        return ""
    scalar, children = value
    assert scalar and not children and scalar[0] not in "|>&*", f"single-line {key}"
    return scalar


def block(text, key):
    value = member(text, key)
    assert value and not value[0] and value[1], f"missing block {key}"
    return dedent(value[1])


def jobs(text):
    body = block(text, "jobs")
    names = re.findall(r"^([\w-]+):$", body, re.M)
    assert names and len(names) == len(re.findall(r"^\S", body, re.M)) == len(set(names)), "jobs"
    return {name: block(body, name) for name in names}


def sequence(body):
    """Every top-level entry must be a block mapping, including its first key."""
    assert body.startswith("- ") and not re.search(r"^(?!- )\S", body, re.M), "sequence"
    entries = []
    for item in re.split(r"^- ", body, flags=re.M)[1:]:
        entry = dedent("  " + item)
        assert re.match(r"^[\w-]+ *:", entry), "block mapping required"
        entries.append(entry)
    return entries


def steps(job):
    return sequence(block(job, "steps"))


def downloads(job):
    return [block(item, "with") for item in steps(job)
            if field(item, "uses").startswith("actions/download-artifact@")]


def check_cleanup(ci):
    ignored = json.loads(field(block(block(ci, "on"), "push"), "paths-ignore") or "[]")
    assert "CLAUDE.md" in ignored and "README.md" not in ignored, "push paths-ignore"
    concurrency = block(ci, "concurrency")
    assert field(concurrency, "group") == (
        "${{ github.event_name == 'pull_request' && format('ci-pr-{0}', github.event.pull_request.number) "
        "|| format('ci-{0}-{1}', github.event_name, github.run_id) }}"
    ), "PR concurrency group"
    assert field(concurrency, "cancel-in-progress") == "${{ github.event_name == 'pull_request' }}", (
        "PR cancellation"
    )
    graph = jobs(ci)
    assert set(graph) == {"verify", "bundle"}, "terminal bundle"
    assert block(ci, "permissions").strip() == "contents: read", "CI permissions"
    assert re.findall(r"""^ *['"]?needs['"]? *: *(.*)$""", ci, re.M) == ["verify"], "single-line needs"
    bundle = graph["bundle"]
    assert field(bundle, "needs") == "verify", "terminal bundle needs"
    assert field(bundle, "permissions") == "{ contents: read, actions: write }", "bundle permissions"
    assert len(re.findall(r"\bpermissions:", ci)) == 2, "extra permissions"
    assert ci.count("deleteArtifact") == 1, "single cleanup"
    *prior, last = steps(bundle)
    assert field(bundle, "runs-on") == "ubuntu-24.04", "bundle runs-on"
    for item in prior:
        assert not field(item, "if") and not field(item, "continue-on-error"), "required bundle step"
    uploads = [i for i, item in enumerate(prior) if field(item, "uses").startswith("actions/upload-artifact@")]
    assert uploads == [len(prior) - 2, len(prior) - 1], "required bundle uploads"
    for index, prefix in zip(uploads, ("release-distributions-", "release-metadata-")):
        params = block(prior[index], "with")
        assert field(params, "name") == prefix + RUN_SUFFIX, "required bundle output"
        assert field(params, "if-no-files-found") == "error", "required bundle files"
    groups = [params for params in downloads(bundle) if field(params, "pattern") == "stage-dist-" + RUN_SUFFIX + "-*"]
    assert len(groups) == 1 and field(groups[0], "merge-multiple") == "false", "stage merge-multiple"
    command = ("python -I -B tools/distribution_manifest.py --directory bundle/dist "
               "--sdists 1 --complete --output bundle/release-manifest.json")
    scripts = [run[1] for item in prior[:-2] if (run := member(item, "run")) and run[0] == "|"]
    assert any(command in dedent(script).splitlines() for script in scripts), "bundle verification"

    assert re.fullmatch(r"actions/github-script@[0-9a-f]{40}", field(last, "uses")), "last cleanup"
    assert not field(last, "if"), "cleanup requires success"
    assert field(last, "continue-on-error") == "true", "cleanup continue-on-error"
    # Match the entire restricted program, including the negative filter and
    # the binding between the selected artifact and the deleted ID.
    params = block(last, "with")
    assert params.startswith("script: |\n"), "cleanup script"
    expected = """
        const actions = github.rest.actions
        const {data} = await actions.listWorkflowRunArtifacts({...context.repo, run_id: context.runId})
        for (const a of data.artifacts) {
          if (!a.name.startsWith('stage-')) continue
          try {
            await actions.deleteArtifact({...context.repo, artifact_id: a.id})
          } catch (error) { core.warning(error.message) }
        }
    """
    assert params.partition("\n")[2].split() == expected.split(), "restricted stage- cleanup"


def check_publication(publish, public):
    assert block(publish, "on").strip() == 'push:\n  tags: ["v*"]', "tag-only publisher"
    title = field(publish, "name")
    subscription = block(block(public, "on"), "workflow_run")
    assert field(subscription, "types") == "[completed]", "workflow_run event"
    assert title == "Publish verified native distributions" and json.loads(
        field(subscription, "workflows")
    ) == [title], "workflow_run publisher"
    graph = jobs(publish)
    expected = {
        "verify": "Resolve the already tested CI bundle",
        "github-release": "Publish verified files to GitHub",
        "pypi": "Publish the same verified files with OIDC",
    }
    assert {key: field(job, "name") for key, job in graph.items()} == expected, "REST job names"
    assert field(graph["github-release"], "needs") == "verify"
    assert field(graph["pypi"], "needs") == "github-release"
    assert field(graph["pypi"], "environment") == "pypi", "OIDC environment"
    assert "actions/checkout" not in graph["pypi"].lower(), "OIDC checkout"
    permissions = {
        "verify": ["contents: read", "actions: read", "checks: read"],
        "github-release": ["contents: write", "actions: read"],
        "pypi": ["contents: read", "id-token: write", "actions: read"],
    }
    for key, expected in permissions.items():
        assert sorted(block(graph[key], "permissions").splitlines()) == sorted(expected), f"{key} permissions"

    assert field(block(graph["github-release"], "outputs"), "bundle-name") == (
        "${{ needs.verify.outputs.bundle-name }}"
    ), "bundle output forwarding"
    installs = jobs(public)
    for job, producer, output in (
        (graph["github-release"], "verify", "bundle-name"),
        (graph["pypi"], "github-release", "bundle-name"),
        (installs["public-install-gil"], "select", "metadata-name"),
        (installs["public-install-t"], "select", "metadata-name"),
    ):
        names = [field(params, "name") for params in downloads(job)]
        assert names == ["${{ needs." + producer + ".outputs." + output + " }}"], "download output"
    assert field(installs["public-install-t"], "if") == "needs.select.outputs.has-t == 'true'", "has-t gate"
    environments = [block(item, "env") for item in steps(installs["public-install-gil"])
                    if member(item, "env") and member(item, "run")]
    for minor in ("312", "313", "314", "315"):
        key = "PY" + minor + "_OUTCOME"
        values = [field(env, key) for env in environments if member(env, key)]
        assert values == ["${{ steps.py" + minor + ".outcome }}"], f"{key} setup outcome"


def check_actions(name, text):
    composite = name.endswith("/action.yml")
    graph = {"runs": block(text, "runs")} if composite else jobs(text)
    if name != "publish":
        commands = re.sub(r"\\\r?\n[ \t]*", " ", text)
        signal = WRITE.search(commands)
        assert signal is None, f"{name} write signal {signal[0]}"
        writes = re.findall(r"""['"]?([\w-]+)['"]?\s*:\s*['"]?write\b""", text, re.I)
        assert writes == (["actions"] if name == "ci" else []), f"{name} write permissions"
        if name != "ci":
            assert "deleteArtifact" not in text, f"{name} cleanup"
        assert "github_release.py" not in text, f"{name} publication tool"
        if not composite:
            assert block(text, "permissions").strip() == "contents: read", f"{name} permissions"
    seen = Counter()
    stages = Counter()
    for key, job in graph.items():
        items = [] if field(job, "uses") else steps(job)
        if name != "publish":
            labels = [field(job, "name") or key, *(field(item, "name") for item in items)]
            for label in labels:
                assert not STRONG_NAME.search(re.sub("[-_]+", " ", label.strip("'\""))), (
                    f"{name}/{key} write name {label}"
                )
        for item in items:
            action = field(item, "uses").strip("'\"").partition("@")[0].lower()
            seen[action] += 1
            if action == "actions/checkout":
                assert field(block(item, "with"), "persist-credentials") == "false", (
                    f"{name}/{key} persist-credentials"
                )
            if action != "actions/upload-artifact":
                continue
            params = block(item, "with")
            artifact = field(params, "name").strip("'\"")
            prefix, separator, _ = artifact.partition(RUN_SUFFIX)
            assert separator and prefix in REPORTS + (
                "stage-dist-", "stage-source-", "stage-polars-", "publication-",
                "public-verification-metadata-",
            ), f"{name}/{key} artifact name"
            days = field(params, "retention-days")
            limits = range(1, 4) if artifact.startswith(TRANSIT) else range(3, 8)
            assert days in map(str, limits), f"{name}/{key} {artifact} retention-days {days}"
            if artifact.startswith("stage-"):
                assert name == "build" and FULL in (field(job, "if"), field(item, "if")), (
                    f"{key} pilot stage upload"
                )
                stages[key] += 1
    if name == "build":
        assert stages == {
            "source": 1, "native-linux-x86_64-gil": 1, "native-gil": 1,
            "native-macos-arm64-314t": 2, "native-t": 1,
        }, "stage producers"
    for action in ("actions/checkout", "actions/upload-artifact"):
        assert seen[action] == text.lower().count(action + "@"), f"{name} unparsed {action}"


def check_runners(build, public, platforms):
    runners = {row["id"]: row["runner"] for row in platforms}
    assert len(runners) == len(platforms) == 8
    assert set(runners.values()) == {
        "macos-15", "macos-15-intel", "windows-2025", "windows-11-arm",
        "ubuntu-24.04", "ubuntu-24.04-arm",
    }, "hosted runners"
    for graph, prefix, index, choices in (
        (build, "native-", "platform_id", runners),
        (public, "public-install-", "runner_key", {**runners, "macos-arm64-legacy": "macos-14"}),
    ):
        for key, job in graph.items():
            if key not in {prefix + "gil", prefix + "t", "sdist"}:
                assert field(job, "runs-on") in runners.values(), f"{key} runs-on"
        for suffix in ("gil", "t"):
            key = prefix + suffix
            expression = field(graph[key], "runs-on")
            match = re.fullmatch(r"\$\{\{ fromJSON\('([^']+)'\)\[matrix\.(\w+)\] \}\}", expression)
            assert match and match[2] == index and json.loads(match[1]) == choices, f"{key} runs-on"
            strategy = block(graph[key], "strategy")
            assert field(strategy, "fail-fast") == "false", f"{key} fail-fast"
            output = "matrix.outputs." + suffix if graph is build else "select.outputs." + suffix + "-matrix"
            assert field(strategy, "matrix") == "${{ fromJSON(needs." + output + ") }}", key
    strategy = block(build["sdist"], "strategy")
    assert field(strategy, "fail-fast") == "false", "sdist fail-fast"
    assert field(build["sdist"], "runs-on") == "${{ matrix.platform.runner }}"
    matrix = block(strategy, "matrix")
    assert re.findall(r"^\S.*", matrix, re.M) == ["include:"], "sdist dimensions"
    rows = sequence(block(matrix, "include"))
    assert len(rows) == 2, "sdist matrix size"
    for row in rows:
        platform = block(row, "platform")
        key = field(platform, "id")
        assert key in runners and field(platform, "runner") == runners[key], "sdist runs-on"
    return len(rows)


def check_producer(job):
    outputs = block(job, "outputs")
    for group in ("gil", "t"):
        assert field(outputs, group) == "${{ steps.matrix.outputs." + group + " }}", "matrix outputs"
    hygiene = [item for item in steps(job)
               if member(item, "run") == ("python -I -B -S tools/check_test_hygiene.py", "")]
    assert len(hygiene) == 1, "matrix hygiene command"
    assert not field(hygiene[0], "if") and not field(hygiene[0], "continue-on-error"), "required hygiene"
    producers = [item for item in steps(job) if field(item, "id") == "matrix"]
    assert len(producers) == 1, "matrix producer"
    producer = producers[0]
    assert not field(producer, "if") and not field(producer, "continue-on-error"), "matrix producer"
    environment = block(producer, "env")
    assert field(environment, "VERIFICATION_PROFILE") == "${{ inputs.profile }}", "matrix profile"
    commands = [line.strip() for line in producer.splitlines() if "--print-schedule" in line]
    assert commands == [
        'python -I -B tools/distribution_manifest.py --print-schedule "$VERIFICATION_PROFILE" > schedule.json'
    ], "schedule profile"
    assert 'for group in ("gil", "t"):' in producer, "schedule groups"
    assert "json.dumps(schedule[group]" in producer and 'os.environ["GITHUB_OUTPUT"]' in producer, "schedule output"


def check_schedule(build, ci, profile, sdist_count):
    manifest = runpy.run_path(str(ROOT / "tools/distribution_manifest.py"))
    schedule = manifest["schedule_matrix"](profile)
    full = profile == "full"
    assert not field(ci["verify"], "if"), "verify profile"
    assert field(ci["verify"], "uses") == "./.github/workflows/build.yml"
    selector = "inputs.profile || (github.event_name == 'pull_request' && 'pilot' || 'full')"
    assert field(block(ci["verify"], "with"), "profile") == "${{ " + selector + " }}"
    assert field(ci["bundle"], "if") == f"({selector}) == 'full'"
    for key in ("rust", "native-gil", "native-t", "native-macos-arm64-314t", "source"):
        assert field(build[key], "needs") == "matrix", f"{key} needs matrix"
    assert field(build["oracle"], "needs") == "native-linux-x86_64-gil", "oracle needs"
    assert field(build["sdist"], "needs") == "[matrix, source]", "sdist needs"
    assert field(build["sdist-macos-arm64-314t"], "needs") == "[source, native-macos-arm64-314t]", "mac sdist needs"
    linux = "native-linux-x86_64-gil"
    mac = "native-macos-arm64-314t"
    assert not re.search(r"\bmatrix\s*(?:\.|\[)", build[linux], re.I), "Linux dedicated job reads matrix"
    full_only = {"source", linux, "oracle", "sdist", "sdist-macos-arm64-314t"}
    assert set(build) == full_only | {"matrix", "rust", "native-gil", "native-t", mac}
    wheel_jobs = {
        "native-gil": schedule["gil"]["include"],
        "native-t": schedule["t"]["include"],
        linux: [{"platform_id": "linux-x86_64"}],
        mac: [{"platform_id": "macos-arm64"}],
    }
    jobs_run = int(full)  # The caller's terminal bundle.
    positions = []
    for key, job in build.items():
        assert field(job, "if") == (FULL if key in full_only else ""), f"{key} profile"
        if not full and key in full_only:
            continue
        assert ("strategy:" in job) == (key in {"native-gil", "native-t", "sdist"}), key
        if key == "sdist":
            jobs_run += sdist_count
            continue
        rows = wheel_jobs.get(key, [{}])
        jobs_run += len(rows)
        prepared = False
        for item in steps(job):
            if key in (linux, "native-gil") and field(item, "id") == "prepare":
                assert not prepared and not field(item, "if") and not field(item, "continue-on-error"), (
                    f"{key} prepare"
                )
                prepared = True
            title = field(item, "name")
            if not title.startswith("Verify wheel / "):
                continue
            label = title.removeprefix("Verify wheel / ")
            if key in (linux, "native-gil"):
                assert prepared, f"{key} prepare"
                guard = "!cancelled() && steps.prepare.outcome == 'success'"
                if key == "native-gil":
                    guard += f" && contains(matrix.python_minors, '{label}')"
                assert field(item, "if") == "${{ " + guard + " }}", f"{key} {label} condition"
                assert field(item, "uses") == "./.github/actions/build-verify-gil-abi"
                assert field(block(item, "with"), "python-minor").strip('"') == label, title
            else:
                assert key in (mac, "native-t") and not field(item, "if"), title
                assert "tools/verify_wheel.py" in item and "--free-threaded" in item, title
            for row in rows:
                if key == "native-gil" and label not in row["python_minors"]:
                    continue
                actual = row["python"]["label"] if label == "${{ matrix.python.label }}" else label
                positions.append((row["platform_id"], actual))
    expected = [(row["platform"]["id"], row["python"]["label"])
                for row in manifest["release_matrix"](profile)["include"]]
    assert jobs_run == (32 if full else 10), f"{profile} jobs"
    assert len(positions) == (40 if full else 8), f"{profile} wheel count"
    assert Counter(positions) == Counter(expected), f"{profile} wheel positions"


@pytest.fixture(scope="module")
def sources():
    files = {path.stem: path.read_text(encoding="utf-8")
             for path in (GITHUB / "workflows").glob("*.y*ml")}
    assert set(files) == {"ci", "build", "publish", "verify-published"}
    actions = {path.parent.name + "/" + path.name: path.read_text(encoding="utf-8")
               for path in (GITHUB / "actions").glob("*/action.y*ml")}
    assert set(actions) == {"build-verify-gil-abi/action.yml", "internal-polars-runtime/action.yml"}
    return files | actions


def check_workflows(sources):
    sources = {name: workflow_text(text) for name, text in sources.items()}
    check_publication(sources["publish"], sources["verify-published"])
    for name, text in sources.items():
        check_actions(name, text)
    check_cleanup(sources["ci"])
    platforms = json.loads((GITHUB / "native-matrix.json").read_bytes())["platforms"]
    build = jobs(sources["build"])
    ci = jobs(sources["ci"])
    check_producer(build["matrix"])
    sdist_count = check_runners(build, jobs(sources["verify-published"]), platforms)
    for profile in ("full", "pilot"):
        check_schedule(build, ci, profile, sdist_count)


def test_workflow_boundaries(sources):
    check_workflows(sources)
    tools = ROOT / "tools"
    assert not [path for path in tools.rglob("*") if WRITE.search(path.name) and path.is_file()]


def mutate(text, job, old, new):
    """Replace one occurrence within the requested job or document."""
    start = text.index(f"\n  {job}:\n") if job else 0
    stop = len(text)
    if job:
        following = re.search(r"\n  [\w-]+:\n", text[start + 1:])
        if following:
            stop = start + 1 + following.start()
    index = text.index(old, start, stop)
    return text[:index] + new + text[index + len(old):]


@pytest.mark.parametrize(("name", "old", "new", "reason"), [
    ("ci", '"CLAUDE.md"', '"other.md"', "push paths-ignore"),
    ("ci", '"CLAUDE.md"', '"CLAUDE.md", "README.md"', "push paths-ignore"),
    ("ci", "github.event.pull_request.number", "github.run_id", "PR concurrency group"),
    ("ci", "cancel-in-progress: ${{ github.event_name == 'pull_request' }}", "cancel-in-progress: true", "PR cancellation"),
    ("ci:bundle", "merge-multiple: false", "merge-multiple: true", "stage merge-multiple"),
    ("ci:bundle", "python -I -B tools/distribution_manifest.py", "# python -I -B tools/distribution_manifest.py",
     "bundle verification"),
    ("build:matrix", "run: python -I -B -S", "continue-on-error: true\n        run: python -I -B -S", "required hygiene"),
    ("build:matrix", "run: python -I -B -S", "if: false\n        run: python -I -B -S", "required hygiene"),
    ("build:source", "needs: matrix", "", "source needs matrix"),
    ("build:oracle", "needs: native-linux-x86_64-gil", "needs: matrix", "oracle needs"),
    ("build:sdist", "needs: [matrix, source]", "needs: source", "sdist needs"),
    ("build:sdist-macos-arm64-314t", "needs: [source, native-macos-arm64-314t]", "needs: source", "mac sdist needs"),
    ("publish:verify", "checks: read", "checks: write", "verify permissions"),
    ("publish:github-release", "actions: read", "actions: write", "github-release permissions"),
    ("publish:pypi", "id-token: write", "id-token: read", "pypi permissions"),
    ("publish:github-release", "bundle-name: ${{ needs.verify.outputs.bundle-name }}", "bundle-name: publication-" + RUN_SUFFIX,
     "bundle output forwarding"),
    ("publish:github-release", "          name: ${{ needs.verify.outputs.bundle-name }}", "          name: publication-" + RUN_SUFFIX,
     "download output"),
    ("publish:pypi", "name: ${{ needs.github-release.outputs.bundle-name }}", "name: publication-" + RUN_SUFFIX,
     "download output"),
    ("verify-published:public-install-gil", "needs.select.outputs.metadata-name", "github.run_attempt", "download output"),
    ("verify-published:public-install-t", "needs.select.outputs.metadata-name", "github.run_attempt", "download output"),
    ("verify-published:public-install-gil", "steps.py312.outcome", "steps.py312.conclusion", "setup outcome"),
    ("verify-published:public-install-t", "if: needs.select.outputs.has-t == 'true'", "if: always()", "has-t gate"),
    ("ci", "continue-on-error: true", "", "continue-on-error"),
    ("ci", "continue-on-error: true", "if: always()\n        continue-on-error: true", "requires success"),
    ("ci", "!a.name.startsWith", "a.name.startsWith", "restricted stage-"),
    ("ci", "needs: verify", "needs:\n      - verify", "single-line needs"),
    ("ci", "permissions:\n  contents: read", "permissions:\n  id-token: write", "write signal"),
    ("ci", "actions/github-script@", "actions/github-script@v7 # ", "last cleanup"),
    ("ci", "persist-credentials: false", "persist-credentials: true", "persist-credentials"),
    ("ci", "retention-days: 7", "retention-days: 8", "retention-days"),
    ("build", "retention-days: 2", "", "retention-days"),
    ("build", "retention-days: 2", "retention-days: 4", "retention-days"),
    ("build", "contents: read", "actions: write", "write permissions"),
    ("build:native-gil", "- if: inputs.profile == 'full'", "- if: always()", "pilot stage upload"),
    ("build", "fail-fast: false", "", "native-gil fail-fast"),
    ("build", "needs: matrix", "", "rust needs matrix"),
    ("build", "!cancelled()", "matrix.label && !cancelled()", "reads matrix"),
    ("build", "Verify wheel / 3.13", "Skipped wheel / 3.13", "wheel count"),
    ("verify-published", "macos-14", "self-hosted", "public-install-gil runs-on"),
    ("verify-published", "Publish verified native distributions", "Unrelated", "workflow_run publisher"),
    ("publish", 'tags: ["v*"]', "branches: [main]", "tag-only"),
    ("publish", "Publish the same verified files with OIDC", "PyPI", "REST job names"),
    ("publish", "id: precheck", "id: precheck\n        uses: actions/checkout@v4", "OIDC checkout"),
    ("build-verify-gil-abi/action.yml", "- name:", "- name: Publish to PyPI\n      run: echo ok\n    - name:", "write name"),
    ("internal-polars-runtime/action.yml", "run: python", "run: twine upload", "write signal"),
    ("build:native-gil", "- if: " + FULL, "- if: " + FULL + "\n          || inputs.profile == 'pilot'", "single-line if"),
    ("build:native-macos-arm64-314t", "- if: " + FULL, "- if: " + FULL + "\n          || github.event_name == 'pull_request'",
     "single-line if"),
    ("publish", 'tags: ["v*"]', 'tags: ["v*"]\n# another trigger\n  workflow_dispatch:', "tag-only"),
    ("publish:verify", "tested CI bundle", "tested CI bundle\n      before release", "single-line name"),
    ("build:rust", "name: Rust quality", "name: >-\n      Publish to PyPI", "single-line name"),
    ("ci:bundle", "name: Verify", '"name": Publish to PyPI # Verify', "quoted key name"),
    ("build:rust", "steps:", "steps:\n      - { name: Publish to PyPI, run: echo ok }", "block mapping"),
    ("build:rust", "needs: matrix", "'if': false\n    needs: matrix", "quoted key if"),
    ("build:native-macos-arm64-314t", "Verify wheel / 3.14t", 'Verify wheel / 3.14t\n        "if": false',
     "quoted key if"),
    ("build:native-gil", "name: evidence-", "name: ${{ format('stage-evidence-{0}', github.run_id) }}-",
     "artifact name"),
    ("build:matrix", "steps:", "steps:\n      - run: |\n          gh release \\\n          upload v1.2.0 test.whl", "write signal"),
    ("build:matrix", "steps:", "steps:\n      - run: |\n          python -m twine \\\n          upload dist/*", "write signal"),
    ("build:sdist", "include:", "extra: [1, 2]\n        include:", "sdist dimensions"),
    ("build:sdist", "runner: macos-15", "runner: self-hosted", "sdist runs-on"),
    ("build:native-linux-x86_64-gil", "id: prepare", "id: setup", "linux-x86_64-gil prepare"),
    ("build:native-gil", "id: prepare", "id: prepare\n        continue-on-error: true", "native-gil prepare"),
    ("build:matrix", '--print-schedule "$VERIFICATION_PROFILE"', "--print-schedule full", "schedule profile"),
    ("build:matrix", "VERIFICATION_PROFILE: ${{ inputs.profile }}", "VERIFICATION_PROFILE: full", "matrix profile"),
    ("build:native-gil", "needs: matrix", "needs: [matrix, source]", "native-gil needs matrix"),
    ("ci:bundle", "- uses: actions/upload-artifact@", "- continue-on-error: true\n        uses: actions/upload-artifact@",
     "required bundle step"),
    ("ci:bundle", "- uses: actions/checkout@", '- run: |\n          echo ok\n        "if": false\n      - uses: actions/checkout@',
     "quoted key if"),
    ("ci:bundle", "run: |", "if: false\n        run: |", "required bundle step"),
    ("ci:bundle", "name: release-metadata-", "name: evidence-", "required bundle output"),
    ("ci:bundle", "runs-on: ubuntu-24.04", "runs-on: self-hosted", "bundle runs-on"),
])
def test_workflow_violation_is_detected(sources, name, old, new, reason):
    name, _, job = name.partition(":")
    changed = mutate(sources[name], job, old, new)
    with pytest.raises(AssertionError, match=reason):
        check_workflows({**sources, name: changed})


@pytest.mark.parametrize(("runner", "detailed"), [
    ("self-hosted", False), ("macos-15", True), ("self-hosted", True),
])
def test_extra_platform_first_sdist_row_is_rejected(sources, runner, detailed):
    platform = f"id: macos-arm64, runner: {runner}"
    python = 'minor: "3.14", label: "3.14"'
    if detailed:
        platform += ', arch: arm64, target: aarch64-apple-darwin, container: "off", manylinux: "off"'
        python += ', version: "3.14.10", free_threaded: false, linux_interpreter: "python3.14"'
    extra = f"include:\n          - platform: {{ {platform} }}\n            python: {{ {python} }}"
    changed = mutate(sources["build"], "sdist", "include:", extra)
    with pytest.raises(AssertionError, match="sdist matrix size"):
        check_workflows({**sources, "build": changed})


def test_read_only_continuation_and_yaml_comments(sources):
    replacement = "steps:\n      - run: |\n          gh release \\\n          view v1.2.0"
    changed = mutate(sources["build"], "matrix", "steps:", replacement)
    changed = mutate(changed, "rust", "name: Rust quality", "name: Rust quality # avoid twine upload")
    check_workflows({**sources, "build": changed})
    assert workflow_text('name: "a # b"') == 'name: "a # b"\n'
