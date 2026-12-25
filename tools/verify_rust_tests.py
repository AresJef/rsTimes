"""Run each workspace library separately so a green crate cannot hide an empty one."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import tomllib

ROOT = Path(__file__).resolve().parents[1]
PACKAGES = ("rstimes-core", "rstimes-polars", "rstimes")


def packages(root: Path) -> dict[str, dict]:
    workspace = tomllib.loads((root / "Cargo.toml").read_text(encoding="utf-8"))["workspace"]
    folders = {root}
    for pattern in workspace["members"]:
        matches = list(root.glob(pattern))
        if not matches:
            raise ValueError(f"Missing workspace member {pattern}")
        folders.update(matches)
    result = {}
    for folder in sorted(folders):
        manifest = tomllib.loads((folder / "Cargo.toml").read_text(encoding="utf-8"))
        name = manifest["package"]["name"]
        if name in result:
            raise ValueError(f"Duplicate package {name}")
        targets = [folder / "Cargo.toml"] if manifest.get("test") else []
        if manifest["package"].get("autotests", True):
            for pattern in ("tests/*.rs", "tests/*/main.rs"):
                targets.extend(path for path in folder.glob(pattern) if path.is_file())
        library = folder / manifest.get("lib", {}).get("path", "src/lib.rs")
        result[name] = {"targets": targets, "library": library}
    return result


def counts(output: str) -> dict[str, int]:
    running = re.findall(r"^\s*Running unittests .+$", output, re.M)
    summaries = re.findall(r"^test result: .+$", output, re.M)
    if len(running) != 1 or len(summaries) != 1:
        raise ValueError("Expected exactly one library run and one summary")
    match = re.fullmatch(
        r"test result: ok\. (\d+) passed; (\d+) failed; (\d+) ignored; "
        r"\d+ measured; (\d+) filtered out(?:; finished in .+)?", summaries[0])
    if not match:
        raise ValueError(summaries[0])
    passed, failed, ignored, filtered = map(int, match.groups())
    if not passed or failed or ignored or filtered:
        raise ValueError(summaries[0])
    return dict(passed=passed, failed=failed, ignored=ignored, filtered_out=filtered)


def main() -> None:
    if not __debug__ or os.environ.get("PYTHONOPTIMIZE"):
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for flag in ("workspace", "locked", "offline", "release", "lib"):
        parser.add_argument("--" + flag, action="store_true")
    parser.add_argument("--receipt", type=Path)
    args = parser.parse_args()
    if args.receipt:
        args.receipt.unlink(missing_ok=True)
    members = packages(ROOT)
    if set(members) != set(PACKAGES):
        parser.error(f"Review package coverage for {sorted(members)}")
    for package in members.values():
        if package["targets"]:
            parser.error(f"Integration tests require explicit coverage: {package['targets']}")
    flags = ["--" + key for key in ("locked", "offline", "release") if getattr(args, key)]
    receipt = {}
    for name in PACKAGES:
        command = ["cargo", "test", "-p", name, "--lib", *flags]
        result = subprocess.run(command, cwd=ROOT, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, encoding="utf-8")
        print(result.stdout, flush=True)
        result.check_returncode()
        receipt[name] = counts(result.stdout)
    if args.receipt:
        args.receipt.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
