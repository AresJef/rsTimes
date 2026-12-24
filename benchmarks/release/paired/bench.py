"""Run the Delta inventory through the release Pddt paired collector."""
import argparse
from hashlib import sha256
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from release.pddt import bench as collector
from release.pldt.bench import acquire
sys.path.pop(0)

paired = collector.paired


def fingerprint():
    files = paired.fingerprint()
    for name in ("pddt/bench.py", "pldt/bench.py", "parser/bench.py",
                 "parser/worker.py", "pydt/worker.py"):
        files[name] = sha256((HERE.parent / name).read_bytes()).hexdigest()
    return files


def main():
    paired.require(sys.flags.isolated and sys.flags.dont_write_bytecode, "require -I -B")
    paired.HERE = collector.HERE = HERE
    collector.fingerprint = fingerprint
    # Share Pldt's 96 ms pilot sizing, keeping the standard thread quality gates.
    paired.acquire = acquire
    parser = argparse.ArgumentParser()
    stages = parser.add_subparsers(dest="stage", required=True)
    setup = stages.add_parser("prepare")
    setup.add_argument("--group", action="append")
    setup.add_argument("--scenario", action="append")
    setup.add_argument("--abi", choices=["cp315", "cp315t"], required=True)
    setup.add_argument("--self-check", action="store_true")
    for side in "AB":
        setup.add_argument("--" + side, nargs=4, required=True,
                           metavar=("PYTHON", "WHEEL", "SHA", "NATIVE_SHA"))
    for stage in (setup, stages.add_parser("run")):
        stage.add_argument("root", type=Path)
    args = parser.parse_args()
    rows = [dict(row, group=row["family"])
            for row in paired.read(HERE / "performance-inputs.json")["rows"]]
    if args.stage == "prepare":
        collector.prepare(args, args.root.resolve(), rows)
    else:
        collector.run(args.root.resolve(), rows)


if __name__ == "__main__":
    main()
