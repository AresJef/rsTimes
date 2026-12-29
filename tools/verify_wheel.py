"""Verify this project's actual wheel in isolated provider environments.

Called on the native desktop runner or inside the matching Linux libc image.
This orchestrates existing smoke, regression and documentation commands; it
does not provide another testing engine or compile a replacement release wheel.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import struct
import subprocess
import sys
import sysconfig
import time
import tomllib
import venv
import xml.etree.ElementTree as ET
import zipfile

if __name__ == "__main__" and (not __debug__ or os.environ.get("PYTHONOPTIMIZE")):
    raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
try:
    import _test_receipt as receipts
    from run_release_tests import required
finally:
    sys.path.pop(0)

ARROW_TEST_TARGETS = receipts.ARROW_TEST_TARGETS
_ARROW_IMPORT_GUARD = """
from pathlib import Path
import sys
import rstimes

if not Path(rstimes.__file__).resolve().is_relative_to(Path(sys.prefix).resolve()):
    raise AssertionError(rstimes.__file__)
loaded = {"pyarrow", "pandas", "polars", "dateutil", "pytz"}.intersection(sys.modules)
if loaded:
    raise AssertionError(loaded)
"""


def _should_run_arrow_lane(mode: str, platform_id: str, python_minor: str, free_threaded: bool) -> bool:
    return mode == "full" and not free_threaded and platform_id == "linux-x86_64" and python_minor == "3.13"


def _run_public_docs_lane(mode: str, platform_id: str, python_minor: str, free_threaded: bool,
                          output: Path, environment, run) -> Path | None:
    """Check examples in the typing environment and reuse it for the remaining checks."""
    if mode != "full" or platform_id != "macos-arm64" or python_minor != "3.13" or free_threaded:
        return None
    typing = environment("typing", ROOT / "requirements-typing.txt")
    run("public-docs", [typing, "-I", "-B", ROOT / "tools/check_public_docs.py",
                        "--strict-standalone-examples", "--evidence-dir", output / "public-docs"])
    return typing


def _expected_arrow_version(path: Path) -> str:
    pins = [line.partition("#")[0].strip() for line in path.read_text(encoding="utf-8").splitlines()
            if re.match(r"\s*pyarrow\b", line, re.IGNORECASE)]
    if len(pins) != 1:
        raise AssertionError(f"Expected one PyArrow requirement in {path}, got {pins}")
    match = re.fullmatch(r"pyarrow\s*==\s*(\d+(?:\.\d+)+)", pins[0], re.IGNORECASE)
    if not match:
        raise AssertionError(f"Expected one exact PyArrow pin in {path}, got {pins}")
    return match.group(1)


def _verify_arrow_junit(path: Path) -> dict[str, object]:
    root = ET.parse(path).getroot()
    suites = list(root.iter("testsuite"))
    if len(suites) != 1:
        raise AssertionError(f"Expected one pytest suite in {path}")
    suite = suites[0]
    nodes = suite.findall("testcase")
    counts = {key: int(suite.attrib[key]) for key in ("tests", "failures", "errors", "skipped")}
    if counts["tests"] != len(nodes) or counts["failures"] or counts["errors"] or counts["skipped"]:
        raise AssertionError((counts, len(nodes)))
    for node in nodes:
        if any(child.tag in {"skipped", "failure", "error"} for child in node):
            raise AssertionError(node.attrib)
    modules = {target.partition("::")[0].removesuffix(".py").replace("/", ".") for target in ARROW_TEST_TARGETS}
    missing = modules.difference(node.get("classname", "") for node in nodes)
    if missing:
        raise AssertionError(f"No passing PyArrow tests for {sorted(missing)}")
    return {**counts, "passed": len(nodes)}


def main():
    """Run explicit installed-package lanes and retain every command and timing."""
    if not __debug__ or os.environ.get("PYTHONOPTIMIZE"):
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=Path("dist"))
    parser.add_argument("--platform-id", required=True)
    parser.add_argument("--python-minor", required=True)
    parser.add_argument("--free-threaded", action="store_true")
    parser.add_argument("--internal-polars", type=Path,
                        help="Internal official-runtime build directory, required only for t validation")
    parser.add_argument("--mode", choices=("pilot", "full", "sdist", "public"), default="full")
    parser.add_argument("--proof-output", type=Path)
    parser.add_argument("--evidence", type=Path, default=Path("evidence"))
    args = parser.parse_args()
    if not (struct.calcsize("P") == 8 and sys.implementation.name == "cpython"):
        raise AssertionError()
    if sys.version_info < (3, 13) or args.python_minor != f"{sys.version_info.major}.{sys.version_info.minor}":
        parser.error("expected Python >= 3.13 matching --python-minor")
    free_threaded = bool(sysconfig.get_config_var("Py_GIL_DISABLED"))
    if free_threaded is not args.free_threaded:
        raise AssertionError("interpreter ABI differs from the selected matrix lane")
    matrix = json.loads((ROOT / ".github/native-matrix.json").read_bytes())
    languages = tuple(row["minor"] for row in matrix["pythons"])
    if languages != ("3.13", "3.14", "3.15"):
        parser.error("unexpected ordinary Python matrix")
    versions = matrix["free_threaded_pythons"] if free_threaded else matrix["pythons"]
    if (sum(row["minor"] == args.python_minor for row in versions) != 1
            or sum(row["id"] == args.platform_id for row in matrix["platforms"]) != 1):
        parser.error("expected exactly one approved matrix position")
    host = {"macos": "darwin", "windows": "win32", "linux": "linux"}
    if host.get(args.platform_id.partition("-")[0]) != sys.platform:
        parser.error("platform ID differs from host OS")
    if free_threaded:
        if "PYTHON_GIL" in os.environ or "gil" in sys._xoptions:
            raise AssertionError("validation must not force the GIL state")
        if sys._is_gil_enabled() is not False:
            raise AssertionError("validation interpreter already enabled the GIL")
        if args.internal_polars is None:
            raise AssertionError("t integration needs the qualified official runtime")
        runtime_wheel, = args.internal_polars.resolve().glob("*.whl")
    else:
        if args.internal_polars is not None:
            raise AssertionError("ordinary lanes use their published upstream dependency profile")
        runtime_wheel = None
    machine = platform.machine().lower()
    if machine not in ({"aarch64", "arm64"} if args.platform_id.endswith("arm64") else {"amd64", "x86_64"}):
        raise AssertionError()
    ldd = subprocess.run(["ldd", "--version"], capture_output=True, text=True) if sys.platform == "linux" else None
    if ldd is not None:
        libc_text = ldd.stdout + ldd.stderr
        if ("musl" in libc_text.lower()) != ("musl" in args.platform_id):
            raise AssertionError(libc_text)
    output = args.evidence.resolve()
    output.mkdir(parents=True, exist_ok=True)
    if (output / "verification.json").exists():
        parser.error("Choose a new --evidence directory; previous attempts must be retained")
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    package_version = project["version"]
    wheels = list(args.directory.resolve().glob("*.whl"))
    if len(wheels) != 1:
        raise AssertionError(wheels)
    wheel = wheels[0]
    with zipfile.ZipFile(wheel) as archive:
        native, = [name for name in archive.namelist() if name.startswith("rstimes/_native")
                   and name.endswith((".so", ".pyd"))]
        native_sha256 = hashlib.sha256(archive.read(native)).hexdigest()
    receipt = {
        "started_at": datetime.now(timezone.utc).isoformat(),
        "mode": args.mode, "platform_id": args.platform_id,
        "python": sys.version, "executable": sys.executable,
        "free_threaded_build": free_threaded,
        "internal_polars_runtime": None if runtime_wheel is None else {
            "filename": runtime_wheel.name,
            "sha256": hashlib.sha256(runtime_wheel.read_bytes()).hexdigest(),
            "user_distribution": False,
        },
        "pointer_bits": struct.calcsize("P") * 8, "machine": machine,
        "libc": platform.libc_ver(),
        "ldd": None if ldd is None else ldd.stdout + ldd.stderr,
        "wheel": wheel.name, "wheel_sha256": hashlib.sha256(wheel.read_bytes()).hexdigest(),
        "native_sha256": native_sha256,
        "version": package_version, "commands": [], "status": "RUNNING",
    }

    def save():
        (output / "verification.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")

    def run(name, command):
        log = output / (name + ".log")
        before = time.monotonic()
        print("VERIFY", args.platform_id, args.python_minor, name, flush=True)
        with log.open("w", encoding="utf-8") as stream:
            result = subprocess.run([str(value) for value in command], cwd=ROOT,
                                    stdout=stream, stderr=subprocess.STDOUT, check=False)
        receipt["commands"].append({
            "name": name, "argv": [str(value) for value in command],
            "seconds": time.monotonic() - before, "exit": result.returncode,
            "log": log.name,
        })
        save()
        if result.returncode:
            print(log.read_text(errors="replace", encoding="utf-8")[-16000:], flush=True)
            raise subprocess.CalledProcessError(result.returncode, command)

    def environment(label, requirements, *, with_polars=False):
        folder = ROOT / ".local/wheel-verification" / args.mode / args.python_minor / label
        # Only these tool-owned scratch environments are replaced on a new attempt.
        venv.EnvBuilder(with_pip=True, clear=True).create(folder)
        py = folder / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        run(label + "-pip", [py, "-m", "pip", "install", "--index-url", "https://pypi.org/simple",
                            "--no-cache-dir", "pip==26.2.2"])
        run(label + "-install", [py, "-m", "pip", "install", "--index-url", "https://pypi.org/simple",
                                "--no-cache-dir", "--only-binary=:all:", "-r", requirements, wheel,
                                *([runtime_wheel] if with_polars and runtime_wheel is not None else [])])
        return py

    def inspect(py, label, absent=()):
        run(label + "-dependencies", [py, "-I", "-c",
            "import json,importlib.metadata as m;"
            "v={d.metadata['Name'].lower().replace('_','-'):d.version for d in m.distributions()};"
            f"\nif set({list(absent)!r}).intersection(v): raise AssertionError(v)\n"
            "print(json.dumps(v,sort_keys=True))"])
        run(label + "-pip-check", [py, "-m", "pip", "check"])

    def smoke(py, label, *flags):
        run(label + "-smoke", [py, "-I", "-B", ROOT / "tools/wheel_smoke.py",
                              "--expect-version", package_version, *flags])
        installed = json.loads((output / (label + "-smoke.log")).read_text(encoding="utf-8"))
        if installed["native_sha256"] != native_sha256:
            raise AssertionError((label, installed))

    def regress(py, label):
        lane = label if label in ("core", "core-polars", "arrow") else "product"
        if label == "pd3" and args.mode == "public":
            lane = "public"
        report = output / (label + "-tests.xml")
        receipts.prepare(report)
        run(label + "-tests", [py, "-I", "-B", ROOT / "tools/run_release_tests.py",
                              "--lane", lane, "--junitxml", report])
        verified = receipts.read(report, lane)
        if verified["free_threaded"] != free_threaded:
            raise AssertionError("Test receipt ABI differs from wheel")
        dependencies = json.loads((output / (label + "-dependencies.log")).read_bytes())
        pandas = dependencies.get("pandas", "")
        if verified.get("pandas", "") != pandas:
            raise AssertionError("Test receipt pandas version differs from installed view")
        modules, groups = required(lane, free_threaded, pandas)
        if modules.difference(verified["modules"]) or groups != set(verified["required"]):
            raise AssertionError("Incomplete test receipt for " + label)
        receipt.setdefault("tests", {})[label] = verified
        save()

    try:
        save()
        if args.mode != "sdist":
            core = environment("core", ROOT / "requirements-core-test.txt")
            inspect(core, "core", absent=("python-dateutil", "pandas", "polars", "pyarrow"))
            smoke(core, "core", "--without-dateutil")
            regress(core, "core")
            run("core-polars-install", [core, "-m", "pip", "install", "--index-url",
                "https://pypi.org/simple", "--no-cache-dir", "--only-binary=:all:",
                "polars==2.1.0" if free_threaded else "polars==2.0.0",
                *([runtime_wheel] if runtime_wheel is not None else [])])
            inspect(core, "core-polars", absent=("python-dateutil", "pandas", "pyarrow"))
            smoke(core, "core-polars", "--without-dateutil", "--with-polars")
            regress(core, "core-polars")

        full = environment("pd3", ROOT / ("requirements-free-threaded-test.txt" if free_threaded
                                          else "requirements-test.txt"), with_polars=True)
        inspect(full, "pd3", absent=("pyarrow",))
        smoke(full, "pd3", "--with-dateutil", "--with-pandas", "--with-polars")
        regress(full, "pd3")
        if args.mode == "full":
            if not free_threaded and args.python_minor != "3.15" and args.platform_id != "windows-arm64":
                compatible = environment("pd2", ROOT / "requirements-pandas2-test.txt", with_polars=True)
                inspect(compatible, "pd2", absent=("pyarrow",))
                smoke(compatible, "pd2", "--with-dateutil", "--with-pandas", "--with-polars")
                regress(compatible, "pd2")
            if args.python_minor == "3.15":
                latest = environment("latest", ROOT / "requirements-latest-test.txt", with_polars=True)
                inspect(latest, "latest", absent=("pyarrow",))
                smoke(latest, "latest", "--with-dateutil", "--with-pandas", "--with-polars")
                regress(latest, "latest")
            if _should_run_arrow_lane(args.mode, args.platform_id, args.python_minor, free_threaded):
                requirements = ROOT / "requirements-arrow-test.txt"
                arrow = environment("arrow", requirements, with_polars=True)
                inspect(arrow, "arrow")
                dependencies = json.loads((output / "arrow-dependencies.log").read_text(encoding="utf-8"))
                if dependencies.get("pyarrow") != _expected_arrow_version(requirements):
                    raise AssertionError(dependencies)
                run("arrow-import-guard", [arrow, "-I", "-B", "-c", _ARROW_IMPORT_GUARD])
                smoke(arrow, "arrow", "--with-dateutil", "--with-pandas", "--with-polars")
                report = output / "arrow-tests.xml"
                regress(arrow, "arrow")
                receipt["arrow"] = _verify_arrow_junit(report)
                save()

        typing = _run_public_docs_lane(args.mode, args.platform_id, args.python_minor, free_threaded,
                                       output, environment, run)
        if typing is not None:
            # Only read the frozen upstream symbols. Its pandas<3 binary is
            # never installed in the pandas3 product or typing environments.
            oracle = ROOT / ".local/typing-oracle"
            oracle.mkdir(parents=True, exist_ok=True)
            run("typing-oracle-download", [typing, "-m", "pip", "download", "--index-url",
                "https://pypi.org/simple", "--only-binary=:all:", "--no-deps",
                "--dest", oracle, "cytimes==3.1.0"])
            original, = oracle.glob("*.whl")
            with zipfile.ZipFile(original) as archive:
                for name in archive.namelist():
                    path = Path(name)
                    if path.parent.as_posix() == "cytimes" and (path.suffix == ".pyi"
                            or path.name in ("__init__.py", "errors.py")):
                        target = oracle / path
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_bytes(archive.read(name))
            for language in languages:
                run("public-typing-" + language, [typing, "-I", "-B", ROOT / "tools/check_typing.py",
                    "--full", "--python-version", language, "--oracle-package", oracle / "cytimes",
                    "--evidence-dir", output / ("typing-" + language)])
            run("demo-manifest", [full, ROOT / "tools/distribution_manifest.py",
                "--directory", args.directory.resolve(), "--wheels", "1",
                "--sdists", str(len(list(args.directory.glob("*.tar.gz")))),
                "--output", output / "demo-distributions.json"])
            # Explicit CI-only runtime selection; never modify caller processes.
            runtime = ROOT / "demo/runtime.json"
            original_bytes = runtime.read_bytes() if runtime.exists() else None
            try:
                runtime.write_text(json.dumps({
                    "environment": str(full.parent.parent.relative_to(ROOT)),
                    "version": package_version,
                    "release_manifest": str((output / "demo-distributions.json").relative_to(ROOT)),
                    "selection": "ci_installed_wheel",
                }), encoding="utf-8")
                run("pddt-demo", [full, "-I", "-B", ROOT / "demo/pddt.py"])
            finally:
                if original_bytes is None:
                    runtime.unlink(missing_ok=True)
                else:
                    runtime.write_bytes(original_bytes)
        tests = receipt["tests"]
        gil = tests["pd3"]["gil"]
        expected_gil = not free_threaded
        if any(lane["gil"] != gil or len(lane["gil"]) != 3
               or any(value is not expected_gil for value in lane["gil"])
               for lane in tests.values()):
            raise AssertionError("Inconsistent test lane GIL observations")
        receipt["status"] = "PASS"
        if args.proof_output is not None:
            label = args.python_minor + ("t" if free_threaded else "")
            proof = {key: receipt[key] for key in (
                "platform_id", "mode", "status", "wheel", "wheel_sha256", "native_sha256", "version")}
            proof.update(schema="rstimes-wheel-proof-v1", python_minor=args.python_minor,
                         abi_tag="cp" + label.replace(".", ""), label=label,
                         free_threaded=free_threaded, gil=gil, lanes=sorted(tests))
            args.proof_output.parent.mkdir(parents=True, exist_ok=True)
            with args.proof_output.open("x", encoding="utf-8") as stream:
                stream.write(json.dumps(proof, indent=2) + "\n")
    except BaseException:
        receipt["status"] = "FAIL"
        raise
    finally:
        receipt["completed_at"] = datetime.now(timezone.utc).isoformat()
        save()


if __name__ == "__main__":
    main()
