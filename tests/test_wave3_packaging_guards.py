"""Packaging and contributor documentation checks that only need Python."""
import ast
import base64
import csv
from email.message import Message
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import re
import tarfile
import tomllib
from urllib.parse import unquote, urlsplit
import zipfile

from packaging.version import Version
import pytest


ROOT = Path(__file__).resolve().parents[1]


def load_tool(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


manifest = load_tool("distribution_manifest")


def test_maturin_excludes_agent_files():
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    required = {"AGENTS.md", "CLAUDE.md", "**/CLAUDE.local.md", ".claude/**", "**/.claude/**"}
    assert required.issubset(config["tool"]["maturin"]["exclude"])


@pytest.mark.parametrize("prefix", ["", "src/"])
@pytest.mark.parametrize("name", [
    "AGENTS.md", "CLAUDE.md", "CLAUDE.local.md", ".claude", ".claude/settings.local.json",
])
def test_distribution_rejects_agent_files(tmp_path, prefix, name):
    member = prefix + name
    with pytest.raises(AssertionError, match=re.escape(member)):
        manifest.archive_paths([member])

    sdist = tmp_path / f"rstimes-{VERSION}.tar.gz"
    write_sdist(sdist, {member: b"fixture"})
    with pytest.raises(AssertionError, match=re.escape(member)):
        manifest.check_sdist(sdist, [])

    wheel = tmp_path / f"rstimes-{VERSION}-cp313-cp313-macosx_11_0_arm64.whl"
    write_wheel(wheel, {member: b"fixture"})
    with pytest.raises(AssertionError, match=re.escape(member)):
        manifest.check_wheel(wheel, Version(VERSION))


def test_evidence_is_excluded_by_the_packager_and_archive_path_guard():
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    with pytest.raises(AssertionError, match=r"evidence/dummy\.txt"):
        manifest.archive_paths(["evidence/dummy.txt"])
    assert "evidence/**" in config["tool"]["maturin"]["exclude"]


def test_wheel_rejects_evidence(tmp_path):
    wheel = tmp_path / "rstimes-1.1.2-cp315-cp315-macosx_11_0_arm64.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr("evidence/dummy.txt", b"fixture")

    with pytest.raises(AssertionError, match=r"evidence/dummy\.txt"):
        manifest.check_wheel(wheel, Version("1.1.2"))


def test_sdist_rejects_evidence(tmp_path):
    sdist = tmp_path / "rstimes.tar.gz"
    with tarfile.open(sdist, "w:gz") as archive:
        archive.addfile(tarfile.TarInfo("rstimes/evidence/dummy.txt"))

    with pytest.raises(AssertionError, match=r"evidence/dummy\.txt"):
        manifest.check_sdist(sdist, [])


@pytest.mark.parametrize("drifted", ["rstimes-core", "rstimes-polars"])
def test_release_rejects_workspace_crate_version_drift(tmp_path, drifted):
    manifests = {"rstimes": tmp_path / "Cargo.toml"}
    for crate in ("rstimes-core", "rstimes-polars"):
        manifests[crate] = tmp_path / "crates" / crate / "Cargo.toml"
    for crate, path in manifests.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        version = "9.9.9" if crate == drifted else "1.1.2"
        path.write_text(f'[package]\nversion = "{version}"\n', encoding="utf-8")

    with pytest.raises(AssertionError) as error:
        manifest.validate_cargo_versions(tmp_path, Version("1.1.2"))
    assert str(error.value) == (
        f"crates/{drifted}/Cargo.toml: version 9.9.9 does not match pyproject.toml version 1.1.2"
    )


def test_wheel_smoke_checks_all_manifest_licenses():
    source = (ROOT / "tools/wheel_smoke.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    assert any(isinstance(node, ast.ImportFrom) and node.module == "distribution_manifest"
               and any(alias.name == "LICENSES" for alias in node.names)
               for node in ast.walk(tree))
    assert not any(isinstance(node, ast.Name) and node.id == "LICENSES"
                   and isinstance(node.ctx, ast.Store) for node in ast.walk(tree))
    smoke = load_tool("wheel_smoke")
    assert smoke.LICENSES == manifest.LICENSES
    installed = ["licenses/" + name for name in manifest.LICENSES]
    smoke._check_licenses(installed)
    for missing in manifest.LICENSES:
        with pytest.raises(AssertionError) as error:
            smoke._check_licenses([path for path in installed if path != "licenses/" + missing])
        assert error.value.args == (missing,)
    assert "NOTICE-PLDT-DEPENDENCIES.txt" in manifest.LICENSES


def test_production_files_include_workspace_and_python_subpackages():
    inputs = set(manifest.production_files())
    for crate in ("rstimes-core", "rstimes-polars"):
        directory = ROOT / "crates" / crate
        assert directory / "Cargo.toml" in inputs
        assert set(directory.rglob("*.rs")) <= inputs
    for package in ("_core", "_pddt", "_pldt"):
        directory = ROOT / "src/rstimes" / package
        assert directory / "__init__.py" in inputs
        assert set(directory.rglob("*.py")) <= inputs


PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
VERSION = PROJECT["version"]
INFO = f"rstimes-{VERSION}.dist-info"


def package_metadata():
    metadata = Message()
    metadata["Name"] = PROJECT["name"]
    metadata["Version"] = VERSION
    metadata["Requires-Python"] = PROJECT["requires-python"]
    for classifier in PROJECT["classifiers"]:
        metadata["Classifier"] = classifier
    for extra in PROJECT["optional-dependencies"]:
        metadata["Provides-Extra"] = extra
    for requirement in manifest.declared_requirements(PROJECT):
        metadata["Requires-Dist"] = str(requirement)
    metadata.set_payload((ROOT / "README.md").read_text(encoding="utf-8"))
    return metadata.as_string(maxheaderlen=0).encode()


def wheel_payload():
    members = {f"{INFO}/METADATA": package_metadata(), "rstimes/_native.so": b"fixture"}
    for filename in manifest.LICENSES:
        members[f"{INFO}/licenses/{filename}"] = (ROOT / filename).read_bytes()
    package = ROOT / "src/rstimes"
    for source in package.rglob("*"):
        name = source.relative_to(package)
        if source.is_file() and "__pycache__" not in name.parts and source.suffix not in (".so", ".pyd", ".pyc"):
            members["rstimes/" + name.as_posix()] = source.read_bytes()
    return members


def write_wheel(wheel, payload, *, bad_tag=False, bad_record=False):
    tag = "cp312-cp312-win_amd64" if bad_tag else wheel.stem.split("-", 2)[2]
    members = dict(payload)
    members[f"{INFO}/WHEEL"] = f"Wheel-Version: 1.0\nTag: {tag}\n".encode()
    record = io.StringIO(newline="")
    writer = csv.writer(record)
    with zipfile.ZipFile(wheel, "w") as archive:
        for name, data in members.items():
            archive.writestr(name, data)
            digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
            size = len(data) + 1 if bad_record and name == "rstimes/_native.so" else len(data)
            writer.writerow([name, "sha256=" + digest, size])
        writer.writerow([f"{INFO}/RECORD", "", ""])
        archive.writestr(f"{INFO}/RECORD", record.getvalue())


def sdist_payload():
    members = {path.relative_to(ROOT).as_posix(): path.read_bytes() for path in manifest.production_files()}
    members["PKG-INFO"] = package_metadata()
    return members


def write_sdist(sdist, members):
    with tarfile.open(sdist, "w:gz", compresslevel=1) as archive:
        for name, data in members.items():
            info = tarfile.TarInfo(f"rstimes-{VERSION}/{name}")
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))


def damage_member(members, name, damage):
    if damage == "missing":
        del members[name]
    else:
        members[name] = b"changed"


@pytest.mark.parametrize("damage", ["missing", "changed"])
@pytest.mark.parametrize("relative", ["_core/optional.py", "_pddt/buffer.py", "_pldt/state.py"])
def test_wheel_rejects_missing_or_changed_subpackage_files(tmp_path, relative, damage):
    wheel = tmp_path / f"rstimes-{VERSION}-cp315-cp315-macosx_11_0_arm64.whl"
    members = wheel_payload()
    write_wheel(wheel, members)
    manifest.check_wheel(wheel, Version(VERSION))
    damage_member(members, "rstimes/" + relative, damage)
    write_wheel(wheel, members)
    with pytest.raises(AssertionError, match=re.escape(relative)):
        manifest.check_wheel(wheel, Version(VERSION))


@pytest.mark.parametrize("damage", ["missing", "changed"])
@pytest.mark.parametrize("relative", [
    "crates/rstimes-core/Cargo.toml", "crates/rstimes-polars/src/lib.rs", "src/rstimes/_pldt/state.py",
])
def test_sdist_rejects_missing_or_changed_production_files(tmp_path, relative, damage):
    sdist = tmp_path / f"rstimes-{VERSION}.tar.gz"
    sources = manifest.production_files()
    members = sdist_payload()
    write_sdist(sdist, members)
    manifest.check_sdist(sdist, sources)
    damage_member(members, relative, damage)
    write_sdist(sdist, members)
    with pytest.raises(AssertionError, match=re.escape(relative)):
        manifest.check_sdist(sdist, sources)


@pytest.mark.parametrize("damage,reason", [("bad_tag", "WHEEL Tag mismatch"), ("bad_record", "RECORD hash or size")])
def test_wheel_rejects_invalid_metadata(tmp_path, damage, reason):
    wheel = tmp_path / f"rstimes-{VERSION}-cp315-cp315-macosx_11_0_arm64.whl"
    write_wheel(wheel, wheel_payload(), **{damage: True})
    with pytest.raises(AssertionError, match=reason):
        manifest.check_wheel(wheel, Version(VERSION))


def test_sdist_rejects_invalid_pkg_info(tmp_path):
    sdist = tmp_path / f"rstimes-{VERSION}.tar.gz"
    members = sdist_payload()
    members["PKG-INFO"] = members["PKG-INFO"].replace(b"Requires-Python: >=3.13", b"Requires-Python: >=3.12")
    write_sdist(sdist, members)
    with pytest.raises(AssertionError, match="Unexpected Requires-Python"):
        manifest.check_sdist(sdist, manifest.production_files())


def test_localization_output_matches_the_tracked_table():
    output = load_tool("generate_localization").RUST_OUTPUT
    assert output == Path("crates/rstimes-core/src/format/localization_data.rs")
    metadata = json.loads((ROOT / "src/rstimes/_localization_sources.json").read_bytes())
    assert hashlib.sha256((ROOT / output).read_bytes()).hexdigest() == metadata["generated_sha256"]


def private_archive(relative):
    return (
        relative.parent.as_posix().casefold() == "docs"
        and relative.name.casefold().startswith("rstimes-")
        and relative.suffix.casefold() == ".md"
    )


def active_documents(root):
    yield root / "AGENTS.md"
    yield root / "README.md"
    yield root / "demo/README.md"
    docs = root / "docs"
    for page in docs.rglob("*.md"):
        if page.is_relative_to(docs / "releases") or page.is_relative_to(docs / "decisions/origins"):
            continue
        if private_archive(page.relative_to(root)):
            continue
        yield page


public_docs = load_tool("check_public_docs")
PRIVATE = {".local", "tasks", "reference", "evidence", "origins", "sources"}
TOKEN = re.compile(r"\\[\\\[\]]|<((?i:file:)[^\s<>]*)>|^([ \t]*\[)|[\[\]]", re.MULTILINE)
DESTINATION = re.compile(r"\s*(?:<([^>\n]+)>|((?:[^\s()]|\([^()\n]*\))+))")
HEADING = re.compile(r" {0,3}#{1,6}(?: |$)")
QUOTE = re.compile(r" {0,3}> ?")
# Five or more spaces after a marker leave indented code after one separator.
LIST_ITEM = re.compile(r" {0,3}(?:[-*+]|\d+[.)])(?: {1,4}(?! )| )")
FENCE = re.compile(r" {0,3}(`{3,})(?!`)[^`]*$| {0,3}(~{3,})")
CODE_SPAN = re.compile(r"\\[\\`]|(?<!`)(`+)(?!`).*?(?<!`)\1(?!`)", re.DOTALL)


def markdown_paragraphs(text):
    paragraph = []
    fence = None
    containers: list[re.Pattern[str]] = []
    for line in text.expandtabs(4).splitlines():
        # Replay quote markers and list indentation in their original order.
        for level, prefix in enumerate(containers):
            match = prefix.match(line)
            if not match:
                if prefix is not QUOTE and not line.strip():
                    continue
                # Fences end with their container. Prose can continue without
                # the prefix until a block boundary below closes the paragraph.
                del containers[level:]
                fence = None
                break
            line = line[match.end():]
        if fence:
            if fence.fullmatch(line):
                fence = None
            continue

        while marker := QUOTE.match(line) or LIST_ITEM.match(line):
            if paragraph:
                yield "\n".join(paragraph)
                paragraph.clear()
            containers.append(QUOTE if marker.re is QUOTE else re.compile(" " * marker.end()))
            line = line[marker.end():]
        opening = FENCE.match(line)
        heading = HEADING.match(line)
        code = not paragraph and line.startswith("    ")
        if paragraph and (opening or heading or not line.strip()):
            yield "\n".join(paragraph)
            paragraph.clear()
        if opening:
            delimiter = opening[1] or opening[2]
            fence = re.compile(r" {0,3}" + delimiter + delimiter[0] + r"* *")
        elif heading:
            yield line
        elif not code and line.strip():
            paragraph.append(line)
    if paragraph:
        yield "\n".join(paragraph)


def markdown_targets(text):
    for paragraph in markdown_paragraphs(text):
        # Keep the brackets around code-formatted labels, masking just the span.
        visible = CODE_SPAN.sub(lambda m: "code" if m[1] else m[0], paragraph)
        # Each opening bracket records whether it can start a reference definition.
        labels = []
        position = 0
        while token := TOKEN.search(visible, position):
            position = token.end()
            if token[1]:
                yield token[1]
            elif token[2] or token[0] == "[":
                labels.append(bool(token[2]))
            elif token[0] == "]" and labels:
                separators = ("(", ":") if labels.pop() else ("(",)
                if not visible.startswith(separators, position):
                    continue
                destination = DESTINATION.match(visible, position + 1)
                if destination:
                    yield destination[1] or destination[2]
                    position = destination.end()


def check_target(root, page, target):
    if target.startswith("#") or public_docs.docs_version(target) is not None:
        return
    context = f"{page}: {target}"
    assert not re.match(r"(?i)(?:[a-z]:[\\/]|\\\\|file:)", target), context
    url = urlsplit(target)
    if url.scheme in {"http", "https", "mailto"}:
        return
    path = unquote(url.path).replace("\\", "/")
    assert not url.scheme and not url.netloc and not path.startswith("/"), context
    assert not re.match(r"^[A-Za-z]:/", path), context
    assert PRIVATE.isdisjoint(Path(path.casefold()).parts), context
    resolved = (page.parent / path).resolve()
    assert resolved.is_relative_to(root), context
    relative = resolved.relative_to(root)
    assert PRIVATE.isdisjoint(part.casefold() for part in relative.parts), context
    assert not private_archive(relative), context
    assert resolved.exists(), context
    if path.endswith("/"):
        assert resolved.is_dir(), context


def check_links(root):
    for page in active_documents(root):
        for target in markdown_targets(page.read_text(encoding="utf-8")):
            check_target(root, page, target)


def check_pages(root):
    version = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    for page in active_documents(root):
        for found in public_docs.docs_versions(page.read_text(encoding="utf-8")):
            assert found == version, f"{page}: {found} != {version}"


def test_active_documentation_links():
    check_links(ROOT)


def test_active_documentation_pages_version():
    check_pages(ROOT)


@pytest.fixture
def docs_repo(tmp_path):
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "1.1.2"\n', encoding="utf-8")
    (tmp_path / "src/rstimes/_core").mkdir(parents=True)
    for name in ("AGENTS.md", "README.md", "demo/README.md", "docs/sub/guide.md"):
        page = tmp_path / name
        page.parent.mkdir(parents=True, exist_ok=True)
        page.touch()
    return tmp_path


@pytest.mark.parametrize("markdown,target", [
    ("- ```py\n  pass\n  ```\n\n[read](/Users/jef/a)", "/Users/jef/a"),
    ("- ```md\n  [fake](missing.md)\n  ```\n\n[read](missing2.md)", "missing2.md"),
    ("Use \\` to open.\n\n[read](missing.md)\n\nClose with \\`.", "missing.md"),
    ("\\` [read](missing.md) \\`", "missing.md"),
    ("Open `\n\n[read](missing.md)\n\nClose `", "missing.md"),
    ("```[fake](missing.md)```\n\n[real](missing2.md)", "missing2.md"),
    ("    ```md\n    [fake](bad)\n\n[read](missing.md)", "missing.md"),
    ("[read the parsing\nguide](missing.md)", "missing.md"),
    ("[review the latest\nreport](../tasks/)", "../tasks/"),
    ("[local development\nnotes](/Users/jef/notes.md)", "/Users/jef/notes.md"),
    ("> [read][id]\n>\n> [id]: missing.md", "missing.md"),
    ("- [id]: missing.md\n\n[read][id]", "missing.md"),
    ("<file:///Users/jef/local.md>", "file:///Users/jef/local.md"),
    ("- Outer\n    - Child 1\n    - Child 2 [bad](/Users/jef/a)", "/Users/jef/a"),
    ("- Outer\n\t- Child 1\n\t- Child 2 [bad](/Users/jef/a)", "/Users/jef/a"),
    ("- L1\n  - L2\n    - L3a\n    - L3b [bad](missing.md)", "missing.md"),
    ("10. Tenth\n    - Sub1\n    - Sub2 [bad](../tasks/)", "../tasks/"),
    ("- Outer\n    - ```py\n      pass\n      ```\n    - [real](/Users/jef/a)", "/Users/jef/a"),
    ("See the guide\n    [bad](/Users/jef/a)", "/Users/jef/a"),
    ("[review the latest\n    report](../tasks/)", "../tasks/"),
    ("[read][id]\n\n[id]:\n    missing.md", "missing.md"),
    ("[Series[Datetime]](missing.md)", "missing.md"),
    ("[Pldt [ns]](../tasks/)", "../tasks/"),
    (r"[foo \] bar](missing.md)", "missing.md"),
    (r"[foo \[ bar](missing.md)", "missing.md"),
    (r"[foo \\](missing.md)", "missing.md"),
    ("[maintainer\nnotes]: ../tasks/", "../tasks/"),
    ("[local\nref]: missing.md", "missing.md"),
    ("[local\nref]: <missing.md>", "missing.md"),
    ("[nested [label]](missing(v1).md)", "missing(v1).md"),
    ("# [See](missing.md)", "missing.md"),
    ("# Heading\n[real](missing.md)", "missing.md"),
    ("[file](../README.md/)", "../README.md/"),
])
def test_markdown_prose_targets(docs_repo, markdown, target):
    (docs_repo / "tasks").mkdir()
    page = docs_repo / "demo/README.md"
    assert list(markdown_targets(markdown)) == [target]
    page.write_text(markdown, encoding="utf-8")
    with pytest.raises(AssertionError, match=re.escape(target)):
        check_links(docs_repo)

    valid = markdown.replace(target, "../README.md")
    if target.startswith("file:"):
        valid = f"`{markdown}` [read](../README.md)"
    assert list(markdown_targets(valid)) == ["../README.md"]
    page.write_text(valid, encoding="utf-8")
    check_links(docs_repo)


@pytest.mark.parametrize("prefix,continuation", [
    ("> ", ""), ("> ", "> "), ("- ", ""), ("- ", "  "),
    ("- > ", "  "), ("> - ", "> "),
])
@pytest.mark.parametrize("template,images", [
    ("[maintainer\nnotes]: {}\n\n[read][maintainer notes]", []),
    ("See the [Series[Datetime]\nreference]({}).", []),
    ("[![CI](https://example.org/ci.svg)\n]({})", ["https://example.org/ci.svg"]),
])
@pytest.mark.parametrize("target", ["../tasks/", "missing.md"])
def test_container_paragraph_links(docs_repo, prefix, continuation, template, images, target):
    (docs_repo / "tasks").mkdir()
    page = docs_repo / "demo/README.md"
    markdown = prefix + template.replace("\n", "\n" + continuation, 1)
    page.write_text(markdown.format(target), encoding="utf-8")
    assert list(markdown_targets(page.read_text(encoding="utf-8"))) == [*images, target]
    with pytest.raises(AssertionError, match=re.escape(f"{page}: {target}")):
        check_links(docs_repo)

    page.write_text(markdown.format("../README.md"), encoding="utf-8")
    assert list(markdown_targets(page.read_text(encoding="utf-8"))) == [*images, "../README.md"]
    check_links(docs_repo)


@pytest.mark.parametrize("markdown", [
    "> [start\n\nend](fake.md)",
    "- [start\n- end](fake.md)",
    "- [start\n> end](fake.md)",
    "> [start\n# end](fake.md)\n    [fake](fake.md)",
    "> [start\n~~~\n~~~\nend](fake.md)",
    "> text\n\n    [fake](fake.md)",
    "- > ~~~\n  > [fake](fake.md)",
    "- > ~~~\n  > ~~~\n      [fake](fake.md)",
    "~~~\n~~~\n    [fake](fake.md)",
    "> `open\n[fake](fake.md)`",
])
def test_container_block_boundaries(markdown):
    assert list(markdown_targets(markdown + "\n[real](missing.md)")) == ["missing.md"]


def test_indented_quote_continuation():
    assert list(markdown_paragraphs("> para\n    indented")) == ["para\n    indented"]


@pytest.mark.parametrize("prefix", ["", "> ", "- ", "* ", "+ ", "1. ", "1) ", "> 1. ", "- > ", "> - > ", "- > 1. > "])
def test_markdown_fence_containers(prefix):
    continuation = re.sub(r"[-*+1.)]", " ", prefix)
    block = [
        prefix + "~~~~md",
        continuation + "~~~",
        continuation + "> [fake](missing.md)",
        continuation + "[fake](missing.md)",
        continuation + "~~~~~",
        "[read](real.md)",
    ]
    assert list(markdown_targets("\n".join(block))) == ["real.md"]


@pytest.mark.parametrize("image,outer,bad", [
    ("https://example.org/ci.svg", "/Users/name/report.md", "/Users/name/report.md"),
    ("README.md", "missing.md", "missing.md"),
    ("missing.svg", "README.md", "missing.svg"),
    ("README.md", "AGENTS.md", None),
])
def test_clickable_badge(docs_repo, image, outer, bad):
    markdown = f"[![CI]({image})]({outer})"
    assert list(markdown_targets(markdown)) == [image, outer]
    (docs_repo / "README.md").write_text(markdown, encoding="utf-8")
    if bad:
        with pytest.raises(AssertionError, match=re.escape(bad)):
            check_links(docs_repo)
    else:
        check_links(docs_repo)


@pytest.mark.parametrize("markdown", [
    "# Heading\n    [fake](missing.md)",
    "[local\n\nref]: missing.md",
    r"\[escaped](missing.md)",
    "`[![CI](missing.svg)](missing.md)`",
    "- > ~~~\n  > [fake](missing.md)\n  > ~~~",
])
def test_markdown_hidden_targets(markdown):
    assert list(markdown_targets(markdown + "\n\n[real](real.md)")) == ["real.md"]


def test_markdown_paragraph_boundaries():
    assert not list(markdown_targets("Text\n\n    [fake](missing.md)"))
    assert not list(markdown_targets("- Text\n-     [fake](missing.md)"))
    assert not list(markdown_targets("[not a\n\nlink](missing.md)"))
    assert not list(markdown_targets("`multi\n[fake](missing.md)`"))
    assert list(markdown_targets("open `\n~~~\n~~~\n[read](real.md) `")) == ["real.md"]


def test_markdown_links_and_code(docs_repo):
    page = docs_repo / "demo/README.md"
    page.write_text(
        '[`_core/`](../src/rstimes/_core/) [`AGENTS.md`](<../AGENTS.md> "title")\n'
        '[ref]: <../README.md?x=1#top> "title"\n'
        '[here](#top) [site](/rsTimes/1.1.2/guide) [mail](mailto:a@example.org)\n'
        '`[fake](missing.md)`\n  ```py\n[fake](missing.md)\n  ````\n'
        '~~~\n```\n[ref]: missing.md\n~~~~\n',
        encoding="utf-8",
    )
    check_links(docs_repo)
    check_pages(docs_repo)


@pytest.mark.parametrize("link", [
    "[bad](missing.md)", "[`_core/`](missing.md)", "[ref]: missing.md",
    '[ref]: <missing.md> "title"', '[bad](<missing.md> "title")',
    "[bad](../../../)", "[bad](/Users/name)", "[bad](/tmp/)",
    r"[bad](C:\name)", "[bad](C:/name)", r"[bad](\\server\share)",
    "[bad](file:///tmp/)", "[bad](%2Ftmp/)",
])
def test_invalid_documentation_target(docs_repo, link):
    page = docs_repo / "docs/sub/guide.md"
    page.write_text(link, encoding="utf-8")
    with pytest.raises(AssertionError, match="guide.md"):
        check_links(docs_repo)


@pytest.mark.parametrize("directory", [".local", "tasks", "reference", "evidence", "origins", "sources"])
def test_existing_private_directory(docs_repo, directory):
    (docs_repo / directory).mkdir()
    (docs_repo / "README.md").write_text(f"[bad]({directory}/)", encoding="utf-8")
    with pytest.raises(AssertionError, match=re.escape(directory)):
        check_links(docs_repo)


@pytest.mark.parametrize("text", [
    "https://aresjef.github.io/rsTimes/（详见 ../README.md）",
    "“https://aresjef.github.io/rsTimes/”和 ../README.md",
    "https://aresjef.github.io/rsTimes/中文正文",
    "[外站](https://example.org/a(b)?next=/rsTimes/1.0.0/a)",
    "[外站](https://example.org/?filters[]=x&next=/rsTimes/1.0.0/a)",
    "[外站](https://[::1]/?next=/rsTimes/1.0.0/a)",
    "[外站](https://example.org/中文?next=/rsTimes/1.0.0/a)",
    "[外站](https://example.org/O'Reilly?next=/rsTimes/1.0.0/a)",
])
def test_pages_consume_whole_targets(docs_repo, text):
    page = docs_repo / "README.md"
    page.write_text(text, encoding="utf-8")
    check_links(docs_repo)
    check_pages(docs_repo)

    page.write_text(text + "：/rsTimes/old#sec", encoding="utf-8")
    check_links(docs_repo)
    with pytest.raises(AssertionError, match="old !="):
        check_pages(docs_repo)


@pytest.mark.parametrize("text", [
    "/rsTimes/1.1.2/、/rsTimes/1.0.0#sec",
    "/rsTimes/1.1.2/,/rsTimes/1.0.0",
    'href="/rsTimes/1.0.0"',
    "href=/rsTimes/1.0.0?lang=en",
    "（/rsTimes/1.0.0）",
    "“/rsTimes/1.0.0”",
])
def test_pages_stale_version_in_prose(docs_repo, text):
    (docs_repo / "README.md").write_text(text, encoding="utf-8")
    check_links(docs_repo)
    with pytest.raises(AssertionError, match=r"1\.0\.0 !="):
        check_pages(docs_repo)


@pytest.mark.parametrize("url", [
    "https://aresjef.github.io/rsTimes/1.1.1/guide", "/rsTimes/1.0.0/guide",
])
def test_stale_pages_version(docs_repo, url):
    (docs_repo / "AGENTS.md").write_text(f"[guide]({url})", encoding="utf-8")
    check_links(docs_repo)
    with pytest.raises(AssertionError, match="AGENTS.md"):
        check_pages(docs_repo)


def test_private_archives_are_excluded_only_as_sources(docs_repo):
    archives = (
        "docs/rsTimes-1.1.1-private.md", "docs/decisions/origins/old.md",
        "docs/RSTIMES-note.md", "docs/rstimes-draft.md", "docs/rsTIMES-old.MD",
    )
    for name in (*archives, "docs/releases/v1.0.0.md"):
        page = docs_repo / name
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text("[local](/Users/a) [bad](missing.md) [old](/rsTimes/1.0.0/guide)", encoding="utf-8")
    check_links(docs_repo)
    check_pages(docs_repo)
    for name in archives:
        (docs_repo / "README.md").write_text(f"[private]({name})", encoding="utf-8")
        with pytest.raises(AssertionError, match=re.escape(name)):
            check_links(docs_repo)


def test_rust_ci_checks_the_workspace_and_dependency_boundaries():
    workflow = (ROOT / ".github/workflows/build.yml").read_text(encoding="utf-8")
    rust = workflow.split("\n  rust:\n", 1)[1].split("\n  native:\n", 1)[0]
    for command in (
        "cargo fmt --all -- --check",
        "cargo clippy --workspace --all-targets --locked -- -D warnings",
        "cargo test --workspace --locked --lib",
        "cargo test --workspace --release --locked --lib",
        "cargo tree -p rstimes-core --locked --target all",
        "cargo tree -p rstimes-polars --locked --target all",
        "tools/generate_pldt_stubs.py --check",
    ):
        assert command in rust
