"""Pydt release comparisons using the Parser process and quality protocol."""
import argparse
from contextlib import ExitStack
from hashlib import sha256
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from release.parser import bench as paired
sys.path.pop(0)


def main():
    # The Parser driver resolves its worker and fingerprints relative to HERE.
    # Bind it only in this dedicated CLI process.
    paired.HERE = HERE
    code = paired.fingerprint()
    code["parser/bench.py"] = sha256(Path(paired.__file__).read_bytes()).hexdigest()
    code["parser/worker.py"] = sha256((HERE.parent / "parser/worker.py").read_bytes()).hexdigest()
    parser = argparse.ArgumentParser()
    parser.add_argument("stage", choices=["prepare", "pilot", "collect", "report"])
    parser.add_argument("root", type=Path)
    parser.add_argument("--ids", help="comma-separated row IDs")
    parser.add_argument("--abi", choices=["cp315", "cp315t"])
    parser.add_argument("--cycles", type=int, default=paired.MIN_CYCLES)
    parser.add_argument("--self-check", action="store_true")
    for side in "AB":
        parser.add_argument("--" + side, nargs=4, metavar=("PYTHON", "WHEEL", "SHA", "NATIVE_SHA"))
    args = parser.parse_args()
    root = args.root.resolve()
    rows = paired.read(HERE / "performance-inputs.json")["rows"]
    index = {row["id"]: row for row in rows}
    paired.require(len(index) == len(rows), "duplicate ID")
    if args.stage == "prepare":
        ids = args.ids.split(",") if args.ids else list(index)
        paired.require(len(set(ids)) == len(ids) and set(ids) <= index.keys(), "invalid selection")
        paired.require(args.abi and args.A and args.B, "missing identities")
        sides = {}
        for side in "AB":
            python, wheel, digest, native = getattr(args, side)
            sides[side] = dict(python=str(Path(python).absolute()), wheel=str(Path(wheel).resolve()),
                               wheel_sha256=digest, native_sha256=native)
        if args.self_check:
            paired.require(args.A[2:] == args.B[2:], "different self-check artifacts")
        plan = dict(sides=sides, abi=args.abi, ids=ids, code=code,
                    cycles=args.cycles, self_check=args.self_check)
        root.mkdir(parents=True, exist_ok=True)
    else:
        plan = paired.read(root / "plan.json")
        paired.require(plan["code"] == code, "runner changed")
        ids = plan["ids"]
        paired.require(not args.ids or args.ids.split(",") == ids, "selection changed")
    paired.require(plan["cycles"] >= paired.MIN_CYCLES and plan["cycles"] % 2 == 0,
                   "require an even number of cycles >= 4")
    if args.stage == "report":
        return paired.report(root, ids, plan)
    selected = [index[key] for key in ids]
    pilot = args.stage == "pilot"
    counts = paired.read(root / "pilot.json") if args.stage == "collect" else {}
    seen = set()
    for cycle in range(plan["cycles"] if args.stage == "collect" else 1):
        with ExitStack() as stack:
            workers, proof = paired.start(stack, plan, selected, paired.orders(cycle)[0])
            if args.stage == "prepare":
                paired.save(root / "equivalence.json", proof)
                paired.save(root / "plan.json", plan)
                return
            paired.compare("prepared installation and outputs", proof, paired.read(root / "equivalence.json"))
            folder = root / ("pilot" if pilot else f"cycle-{cycle}")
            folder.mkdir()
            pids = {s: w.pid for s, w in workers.items()}
            paired.validate_pids(pids, seen)
            paired.save(folder / "pids.json", pids)
            paired.save(folder / "identities.json", proof["identities"])
            bounds = {}
            for side, worker in workers.items():
                bound, clock = paired.request(worker, "clock")
                paired.save(folder / f"{side}.json", clock)
                bounds[side] = bound
            paired.acquire(workers, folder / "pairs.jsonl", ids, bounds, cycle, counts)
    if pilot:
        paired.save(root / "pilot.json", counts)


if __name__ == "__main__":
    main()
