"""Expand the Pldt inventory and use the release Pddt paired collector."""
import argparse
from hashlib import sha256
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from release.pddt import bench as collector
from parser_quality import quality
sys.path.pop(0)

paired = collector.paired
acquire_pairs = paired.acquire
WALL = "polars-parallel-end-to-end-v1"
TARGET_NS = 96_000_000


def batch_quality(sample, config):
    check = quality(sample, config)
    if sample["model"] == WALL:
        check.update(model=WALL, off_cpu_role="diagnostic_only")
        if check["reason"] in ("off-CPU bound exceeded", "off-CPU bound overlaps limit"):
            check.update(status="VALID", reason="parallel wall timing")
    return check


def acquire(workers, path, ids, bounds, cycle, counts):
    if not counts:
        # First use of a plugin can dominate the short sizing batch. Confirm
        # both sides reach the pilot floor twice before freezing a common n.
        estimates = {}
        for key in ids:
            n = 1
            attempts = []
            while True:
                times = [paired.request(worker, [key, n])["T"]
                         for _ in range(2) for worker in workers.values()]
                attempts.append(dict(n=n, times=times))
                if min(times) >= 2_000_000:
                    break
                n *= 4
            counts[key] = max(1, round(n * TARGET_NS / min(times)))
            estimates[key] = attempts
        paired.save(path.parent / "sizing.json", estimates)
    acquire_pairs(workers, path, ids, bounds, cycle, counts)


def fingerprint():
    files = paired.fingerprint()
    for name in ("parser/bench.py", "parser/worker.py", "pddt/bench.py", "pydt/worker.py",
                 "pldt/surface-coverage.json", "pldt/probes.py"):
        files[name] = sha256((HERE.parent / name).read_bytes()).hexdigest()
    return files


def inventory():
    config = paired.read(HERE / "performance-inputs.json")
    surface = paired.read(HERE / "surface-coverage.json")
    for owner, members in surface.items():
        for member, spec in members.items():
            if "functional" in spec:
                continue
            call = spec.get("direct") or spec["protocol"]
            field = "expr" if owner == "_ExprNamespace" else "call"
            scaled = member in config["scale"][owner]
            yield dict(id=f"{owner}.{member}", group=spec["group"], **{field: call}), scaled
    for row in config["extra"]:
        yield row, True


def scenarios():
    config = paired.read(HERE / "performance-inputs.json")
    for entry, scaled in inventory():
        for size in config["sizes"] if scaled else [16]:
            stages = config["stages"] if "expr" in entry else ["eager"]
            for stage in stages:
                key = f"{entry['id']}-{stage}-{size}"
                model = WALL if stage in ("select", "lazy", "streaming") else "thread"
                yield dict(entry, id=key, stage=stage, size=size, model=model)


def main():
    paired.require(sys.flags.isolated and sys.flags.dont_write_bytecode, "require -I -B")
    # Install the Pldt paths and frozen policy only in this CLI process.
    paired.HERE = collector.HERE = HERE
    paired.quality = batch_quality
    paired.acquire = acquire
    collector.fingerprint = fingerprint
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
    rows = list(scenarios())
    if args.stage == "prepare":
        collector.prepare(args, args.root.resolve(), rows)
    else:
        collector.run(args.root.resolve(), rows)


if __name__ == "__main__":
    main()
