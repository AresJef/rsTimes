"""Create a local development environment from the selected verified wheels."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
RECORDS = ROOT / "docs/releases/1.1.1/records"


def load_profiles(runtime):
    profiles = json.loads((RECORDS / "local-environments.json").read_bytes())
    if "local_adoption" not in runtime:
        return profiles
    adoption = json.loads((ROOT / runtime["local_adoption"]).read_bytes())
    if adoption["version"] != runtime["version"]:
        raise ValueError("Local adoption version differs from the runtime selection")
    wheels = {Path(row["path"]).name: row for row in adoption["wheels"]}
    for profile in profiles.values():
        original = profile["wheels"]["rsTimes"]
        selected = wheels[Path(original["path"]).name]
        profile["wheels"]["rsTimes"] = {
            "version": adoption["version"],
            "path": selected["path"],
            "sha256": selected["wheel_sha256"],
        }
        profile["native_sha256"] = selected["native_sha256"]
        profile["environment"] = str(Path(adoption["environment_root"]) / Path(profile["environment"]).name)
    return profiles


def provision(name, profile):
    target = ROOT / profile["environment"]
    framework = profile["framework"]
    env = dict(os.environ)
    env.pop("PYTHON_GIL", None)
    env.pop("PYTHONPATH", None)
    if framework:
        env["DYLD_FRAMEWORK_PATH"] = str(ROOT / framework)
    interpreter = Path(profile["interpreter"])
    if not interpreter.is_absolute():
        interpreter = ROOT / interpreter
    wheels = []
    for record in profile["wheels"].values():
        wheel = ROOT / record["path"]
        if hashlib.sha256(wheel.read_bytes()).hexdigest() != record["sha256"]:
            raise ValueError(f"Unexpected distribution bytes for {wheel.name}")
        wheels.append(wheel)
    subprocess.run([interpreter, "-I", "-B", "-m", "venv", "--without-pip", target], env=env, check=True)
    py = target / "bin/python"
    command = ["uv", "--no-config", "--no-cache", "pip", "install", "--offline", "--no-index",
               "--no-deps", "--reinstall", "--link-mode", "clone", "--python", py]
    subprocess.run([*command, *wheels], env=env, check=True)
    subprocess.run(["uv", "--no-config", "--no-cache", "pip", "check", "--python", py], env=env, check=True)
    code = ("import hashlib, sys; from pathlib import Path; from importlib import metadata as m; "
            "import rstimes._native as native; "
            "assert Path(native.__file__).is_relative_to(Path(sys.prefix)); "
            "assert len([d for d in m.distributions() if d.metadata['Name'].lower() == 'rstimes']) == 1; "
            "assert m.version('rstimes') == '1.1.1'; "
            "assert hashlib.sha256(Path(native.__file__).read_bytes()).hexdigest() == sys.argv[1]")
    subprocess.run([py, "-I", "-B", "-c", code, profile["native_sha256"]], env=env, check=True)
    print(f"{name} ready", flush=True)


def main():
    runtime = json.loads((ROOT / "demo/runtime.json").read_bytes())
    profiles = load_profiles(runtime)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=[*profiles, "all"])
    parser.add_argument("--environment", type=Path, help="Install a single profile into a new directory.")
    args = parser.parse_args()
    if args.environment is not None:
        if args.profile == "all" or args.environment.exists() or args.environment.is_symlink():
            parser.error("--environment requires a single profile and a new directory")
        profiles[args.profile]["environment"] = str(args.environment.resolve())
    for name, profile in profiles.items():
        if args.profile in ("all", name):
            provision(name, profile)


if __name__ == "__main__":
    main()

