"""Pddt release pairs using the Parser quality gates and cycle statistics."""
import argparse
from collections import Counter
from contextlib import ExitStack
from hashlib import sha256
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from release.parser import bench as paired
sys.path.pop(0)


def fingerprint():
    code = paired.fingerprint()
    for path in ("parser/bench.py", "parser/worker.py", "pydt/worker.py", "pddt/probes.py"):
        code[path] = sha256((HERE.parent / path).read_bytes()).hexdigest()
    return code


def prepare(args, root, rows):
    groups = set(args.group or [])
    scenarios = set(args.scenario or [])
    paired.require(groups <= {row["group"] for row in rows}, "unknown group")
    selected = [row for row in rows if not groups or row["group"] in groups]
    paired.require(scenarios <= {row["id"] for row in selected}, "unknown scenario in selection")
    if scenarios:
        selected = [row for row in selected if row["id"] in scenarios]
    ids = [row["id"] for row in selected]
    paired.require(ids and len(ids) == len(set(ids)), "empty or duplicate IDs")
    sides = {}
    for side in "AB":
        python, wheel, digest, native = getattr(args, side)
        sides[side] = dict(python=str(Path(python).absolute()), wheel=str(Path(wheel).resolve()),
                           wheel_sha256=digest, native_sha256=native)
    if args.self_check:
        paired.require(args.A[2:] == args.B[2:], "different self-check artifacts")
    plan = dict(sides=sides, abi=args.abi, ids=ids, code=fingerprint(), cycles=paired.MIN_CYCLES,
                self_check=args.self_check, max_retests=2)
    root.mkdir(parents=True)
    with ExitStack() as stack:
        _, proof = paired.start(stack, plan, selected, "AB")
        paired.save(root / "equivalence.json", proof)
        paired.save(root / "plan.json", plan)
    paired.compare("readback", proof, paired.read(root / "equivalence.json"))


def collect(folder, plan, rows, expected, seen):
    counts = {}
    ids = plan["ids"]
    folder.mkdir()
    paired.save(folder / "plan.json", plan)
    paired.save(folder / "equivalence.json", expected)
    for cycle in range(-1, plan["cycles"]):
        pilot = cycle == -1
        order = paired.orders(max(cycle, 0))[0]
        with ExitStack() as stack:
            workers, proof = paired.start(stack, plan, rows, order)
            paired.compare("prepared installation and outputs", proof, expected)
            path = folder / ("pilot" if pilot else f"cycle-{cycle}")
            path.mkdir()
            pids = {side: worker.pid for side, worker in workers.items()}
            paired.validate_pids(pids, seen)
            paired.save(path / "pids.json", pids)
            paired.save(path / "identities.json", proof["identities"])
            bounds = {}
            for side, worker in workers.items():
                bounds[side], clock = paired.request(worker, "clock")
                paired.save(path / f"{side}.json", clock)
            paired.acquire(workers, path / "pairs.jsonl", ids, bounds, max(cycle, 0), counts)
            if pilot:
                paired.save(folder / "pilot.json", counts)
    try:
        paired.report(folder, ids, plan)
    except ValueError as error:
        # The full manifest gates systematic bias. A selected retest subset can
        # be a single noisy row. Keep its strict failure and finish the ledger.
        if str(error) != "systematic self-comparison bias" or folder.name == "round-0":
            raise
        paired.save(folder / "subset-bias.json", dict(error=str(error)))
    return paired.read(folder / "report.json")


def run(root, rows):
    plan = paired.read(root / "plan.json")
    paired.require(plan["code"] == fingerprint(), "runner changed")
    paired.require(plan["max_retests"] == 2 and plan["cycles"] == paired.MIN_CYCLES,
                   "protocol changed")
    proof = paired.read(root / "equivalence.json")
    index = {row["id"]: row for row in rows}
    ids = plan["ids"]
    paired.require(ids == list(proof["outputs"]), "selection changed")
    history = {key: [] for key in ids}
    seen = set()
    for attempt in range(1 + plan["max_retests"]):
        expected = dict(identities=proof["identities"],
                        outputs={key: proof["outputs"][key] for key in ids})
        report = collect(root / f"round-{attempt}", dict(plan, ids=ids),
                         [index[key] for key in ids], expected, seen)
        for key, stats in report["rows"].items():
            history[key].append(stats)
        ids = report["summary"]["inconclusive"]
        if not ids:
            break
    summary = dict(rows=len(history), retests=Counter(len(v) - 1 for v in history.values()),
                   unresolved_last=ids, history=history)
    paired.save(root / "summary.json", summary)
    with (root / "raw.sha256").open("x") as manifest:
        for path in sorted(root.rglob("*.json*")):
            print(sha256(path.read_bytes()).hexdigest(), path.relative_to(root), sep="  ", file=manifest)


def main():
    paired.HERE = HERE
    paired.require(sys.flags.isolated and sys.flags.dont_write_bytecode, "require -I -B")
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
    rows = paired.read(HERE / "performance-inputs.json")["rows"]
    if args.stage == "prepare":
        prepare(args, args.root.resolve(), rows)
    else:
        run(args.root.resolve(), rows)


if __name__ == "__main__":
    main()
