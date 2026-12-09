"""Rebuild the published 1.1.1 Pages site locally from its recorded stage B workers."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
RELEASE = ROOT / ".local/releases/1.1.1"
RECORDS = ROOT / "docs/releases/1.1.1/records"
PAGES = ROOT / ".local/worktrees/pages"


def rebuild(output, pages_source=PAGES):
    output.mkdir(parents=True, exist_ok=False)
    doc = output / "documentation"
    shutil.copytree(pages_source / "documentation", doc, ignore=shutil.ignore_patterns(
        "_stubs", "_build", "__pycache__", "*.pyc", ".DS_Store"))
    shutil.copy2(pages_source / "requirements-docs.txt", output / "requirements-docs.txt")
    producers = output / "producers"
    inputs = json.loads((RECORDS / "origins/artifact-digests.json").read_bytes())
    for name, expected in inputs.items():
        path = Path(name)
        if path.parent.as_posix() != "pages/B/workers" or not path.name.startswith("docs-evidence-"):
            continue
        archive = RELEASE / path
        if hashlib.sha256(archive.read_bytes()).hexdigest() != expected:
            raise ValueError(f"Worker archive changed: {archive.name}")
        with ZipFile(archive) as worker:
            for member in worker.namelist():
                if Path(member).is_absolute() or ".." in Path(member).parts:
                    raise ValueError(f"Invalid archive member: {member}")
            worker.extractall(producers / path.stem)
    context = json.loads((producers / "docs-evidence-full/context.json").read_bytes())
    maintenance = json.loads((RECORDS / "origins/postrelease/acceptance.json").read_bytes())["integration"]["Pages"]
    if context["commit"] != maintenance["base"]:
        raise ValueError("The archived workers do not describe the published stage B site.")
    subprocess.run(["git", "--no-optional-locks", "-C", pages_source, "diff", "--quiet",
                    maintenance["commit"], "--", "documentation", "requirements-docs.txt"], check=True)
    untracked = subprocess.check_output(["git", "--no-optional-locks", "-C", pages_source, "ls-files",
                                         "--others", "--exclude-standard", "--", "documentation"])
    if untracked:
        raise ValueError("The documentation worktree contains new sources. Use a separate checkout to replay stage B.")
    python = ROOT / ".local/dev/1.1.1/docs/bin/python"
    receipts = output / "receipts"
    html = output / "html"
    site = output / "site"

    def run(script, *args):
        command = [python, "-I", "-B", doc / "_tools" / script, *args]
        subprocess.run(command, cwd=output, check=True)

    run("check_published_source.py", "--tag-repository", ROOT, "--output", output / "source-tag.json")
    run("check_published_source.py", "--sdist", RELEASE / "dist/rstimes-1.1.1.tar.gz",
        "--output", output / "source-sdist.json")
    run("assemble_evidence.py", "--input", producers, "--output", receipts, "--repository", context["repository"],
        "--commit", context["commit"], "--run-id", str(context["run_id"]), "--run-attempt", str(context["run_attempt"]))
    subprocess.run([python, "-I", "-B", "-m", "sphinx", "-d", output / "doctrees", "-b", "html",
                    "-E", "-W", "--keep-going", doc, html], cwd=output, check=True)
    run("check_reader_copy.py", "--html", html, "--output", output / "reader-copy.json")
    run("check_rendered_examples.py", "--html", html, "--output", output / "rendered.json")
    run("check_coverage.py", "--reports", receipts / "reports", "--identity", receipts / "identity.json",
        "--html-dir", html, "--rendered-examples", output / "rendered.json", "--output", output / "coverage.json")
    run_url = f"https://github.com/{context['repository']}/actions/runs/{context['run_id']}"
    run("prepare_pages.py", "--html", html, "--coverage", output / "coverage.json", "--reports", receipts / "reports",
        "--identity", receipts / "identity.json", "--receivers", receipts / "receivers.json", "--counts",
        receipts / "counts.json", "--output", site, "--commit", context["commit"], "--run-url", run_url,
        "--run-attempt", str(context["run_attempt"]))
    run("check_site.py", "--site", site, "--producers", producers, "--output", output / "site-check.json")
    print(site)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New local directory for this replay.")
    parser.add_argument("--pages-source", type=Path, default=PAGES,
                        help="Use a clean checkout of the recorded publication source for an archive replay.")
    args = parser.parse_args()
    rebuild(args.output.resolve(), args.pages_source.resolve())
