"""Same-library paired Parser runner. See README.md for the artifact contract."""
import argparse
from contextlib import ExitStack
from hashlib import sha256
import json
from pathlib import Path
from statistics import geometric_mean, mean, median, pstdev
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from parser_quality import quality, clock_bound
sys.path.pop(0)

MIN_CYCLES = 4
RESOLUTION = 0.05
BIAS = 0.02


def require(ok, message):
    if not ok:
        raise ValueError(message)


def save(path, value):
    with path.open("x") as file:
        json.dump(value, file, ensure_ascii=False, indent=2)


def read(path):
    return json.loads(path.read_bytes())


def fingerprint():
    files = [HERE / name for name in ("bench.py", "worker.py", "performance-inputs.json")]
    files.extend(HERE.parents[1] / name for name in ("parser_timing.py", "parser_quality.py"))
    return {path.name: sha256(path.read_bytes()).hexdigest() for path in files}


def request(process, value):
    print("clock" if value == "clock" else json.dumps(value), file=process.stdin, flush=True)
    return json.loads(process.stdout.readline())


def verify(info, spec, abi):
    require(info["abi"] == abi, "ABI mismatch")
    for key in ("wheel_sha256", "native_sha256"):
        require(info[key] == spec[key], key + " mismatch")


def compare(key, left, right):
    require(json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True),
            "output mismatch " + key)


def start(stack, plan, rows, order):
    workers = {}
    identities = {}
    results = {}
    for side in order:
        spec = plan["sides"][side]
        command = [spec["python"], "-I", "-B", str(HERE / "worker.py"), spec["wheel"]]
        worker = stack.enter_context(subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True))
        workers[side] = worker
        info, outputs = request(worker, rows)
        verify(info, spec, plan["abi"])
        identities[side] = info
        results[side] = outputs
    for key in ("python", "dependencies", "gil"):
        require(identities["A"][key] == identities["B"][key], key + " mismatch")
    for row in rows:
        key = row["id"]
        compare(key, results["A"][key], results["B"][key])
    return workers, dict(identities=identities, outputs=results["A"])


def check_pair(pair, bounds, n):
    span = pair[-1]["end"] - pair[0]["start"]
    valid = 0 < span <= 500_000_000 and pair[0]["end"] <= pair[1]["start"]
    for sample in pair:
        require(sample["n"] == n, "wrong workload")
        sample["ns_per_call"] = sample["T"] / n
        config = dict(clock_uncertainty_ns=bounds[sample["side"]])
        check = quality(sample, config)
        require(check["status"] != "ERROR", check["reason"])
        sample["quality"] = check
        valid &= check["status"] == "VALID"
    return valid


def acquire(workers, path, ids, bounds, cycle, counts):
    with path.open("x") as log:
        for key in ids:
            if key not in counts:
                n = 1
                while True:
                    times = [request(w, [key, n])["T"] for w in workers.values()]
                    if min(times) >= 2_000_000:
                        break
                    n *= 4
                counts[key] = max(1, round(n * 12_000_000 / min(times)))
            n = counts[key]
            for worker in workers.values():
                request(worker, [key, n])
            for order in orders(cycle):
                deadline = time.monotonic() + 10
                while True:
                    pair = []
                    for side in order:
                        sample = request(workers[side], [key, n])
                        pair.append(dict(sample, side=side, pid=workers[side].pid))
                    valid = check_pair(pair, bounds, n)
                    record = dict(id=key, cycle=cycle, order=order, pair=pair, valid=valid)
                    print(json.dumps(record), file=log, flush=True)
                    if valid:
                        break
                    require(time.monotonic() < deadline, f"quality timeout {key} {order}")


def orders(cycle):
    return ("AB", "BA") if cycle % 2 == 0 else ("BA", "AB")


def validate_pids(pids, seen):
    require(set(pids) == set("AB") and len(set(pids.values())) == 2, "invalid PID pair")
    require(seen.isdisjoint(pids.values()), "reused worker PID")
    seen.update(pids.values())


def summarize(pairs, n, self_check):
    ratios = {"AB": [], "BA": []}
    times = {"A": [], "B": []}
    for pair in pairs:
        order = "".join(item["side"] for item in pair)
        elapsed = {item["side"]: item["T"] for item in pair}
        ratios[order].append(elapsed["A"] / elapsed["B"])
        for side in "AB":
            times[side].append(elapsed[side] / n)
    cycles = [geometric_mean(pair) for pair in zip(ratios["AB"], ratios["BA"], strict=True)]
    low, high = min(cycles), max(cycles)
    center = median(cycles)
    spread = high / low - 1
    reasons = []
    if spread >= RESOLUTION:
        reasons.append("cycle spread")
    if self_check:
        if abs(center - 1) > BIAS or max(abs(low - 1), abs(high - 1)) >= RESOLUTION:
            reasons.append("self bias")
    else:
        if low <= 1 <= high:
            reasons.append("direction unresolved")
        if low < 1 + RESOLUTION <= high:
            reasons.append("5% threshold unresolved")
    stats = {side: dict(median=median(values), mean=mean(values), sd=pstdev(values),
                        minimum=min(values), maximum=max(values))
             for side, values in times.items()}
    return dict(n=n, coverage=dict(cycles=len(cycles), pairs=len(pairs)), quality="VALID",
                ratios=ratios, cycle_ratios=cycles, range_ratio=[low, high], median_ratio=center,
                spread=spread, stable=spread < RESOLUTION, ns=stats, reasons=reasons,
                status="INCONCLUSIVE" if reasons else "COMPARABLE")


def report(root, ids, plan):
    counts = read(root / "pilot.json")
    groups = {key: [] for key in ids}
    seen = set()
    attempts = 0
    processes = []
    expected = read(root / "equivalence.json")["identities"]
    for cycle in range(plan["cycles"]):
        folder = root / f"cycle-{cycle}"
        pids = read(folder / "pids.json")
        validate_pids(pids, seen)
        compare("cycle identities", read(folder / "identities.json"), expected)
        processes.append(pids)
        bounds = {s: clock_bound(read(folder / f"{s}.json")) for s in "AB"}
        slots = [(key, order) for key in ids for order in orders(cycle)]
        slot = 0
        for line in (folder / "pairs.jsonl").read_text().splitlines():
            record = json.loads(line)
            attempts += 1
            key = record["id"]
            pair = record["pair"]
            order = "".join(v["side"] for v in pair)
            require(record["cycle"] == cycle and order == record["order"], "cycle or order")
            require(slot < len(slots) and slots[slot] == (key, order), "wrong slot")
            require(all(v["pid"] == pids[v["side"]] for v in pair), "worker identity")
            require(check_pair(pair, bounds, counts[key]) == record["valid"], "quality mismatch")
            if record["valid"]:
                groups[key].append(pair)
                slot += 1
        require(slot == len(slots), f"incomplete cycle {cycle}")
    rows = {key: summarize(groups[key], counts[key], plan["self_check"]) for key in ids}
    accepted = [v for pairs in groups.values() for pair in pairs for v in pair]
    center = median(row["median_ratio"] for row in rows.values())
    unresolved = [key for key in ids if rows[key]["status"] == "INCONCLUSIVE"]
    summary = dict(rows=len(rows), attempts=attempts, accepted_pairs=len(accepted) // 2,
                   min_ns=min(v["T"] for v in accepted),
                   max_boundary=max(v["boundary"] / v["T"] for v in accepted),
                   max_off_cpu=max(v["quality"]["q"] + v["quality"]["e"] for v in accepted),
                   median_ratio=center, inconclusive=unresolved,
                   AB=median(median(row["ratios"]["AB"]) for row in rows.values()),
                   BA=median(median(row["ratios"]["BA"]) for row in rows.values()))
    print(json.dumps(summary))
    save(root / "report.json", dict(summary=summary, processes=processes, rows=rows))
    if plan["self_check"]:
        require(abs(center - 1) <= BIAS, "systematic self-comparison bias")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("stage", choices=["prepare", "pilot", "collect", "report"])
    parser.add_argument("root", type=Path)
    parser.add_argument("--ids", help="comma-separated row IDs")
    parser.add_argument("--abi", choices=["cp315", "cp315t"])
    parser.add_argument("--cycles", type=int, default=MIN_CYCLES)
    parser.add_argument("--self-check", action="store_true")
    for side in "AB":
        parser.add_argument("--" + side, nargs=4, metavar=("PYTHON", "WHEEL", "SHA", "NATIVE_SHA"))
    args = parser.parse_args()
    root = args.root.resolve()
    manifest = read(HERE / "performance-inputs.json")
    index = {r["id"]: r for r in manifest}
    ids = args.ids.split(",") if args.ids else list(index)
    if args.stage == "prepare":
        require(args.abi and args.A and args.B and args.cycles >= MIN_CYCLES and args.cycles % 2 == 0,
                "require both identities and an even number of cycles >= 4")
        require(len(set(ids)) == len(ids) and set(ids) <= index.keys(), "invalid selection")
        sides = {}
        for side in "AB":
            python, wheel, digest, native = getattr(args, side)
            sides[side] = dict(python=str(Path(python).absolute()), wheel=str(Path(wheel).resolve()),
                               wheel_sha256=digest, native_sha256=native)
        if args.self_check:
            require(args.A[2:] == args.B[2:], "different self-check artifacts")
        plan = dict(sides=sides, abi=args.abi, ids=ids, code=fingerprint(),
                    cycles=args.cycles, self_check=args.self_check)
        root.mkdir(parents=True, exist_ok=True)
    else:
        plan = read(root / "plan.json")
        require(plan["code"] == fingerprint(), "runner changed")
        require(plan["cycles"] >= MIN_CYCLES and plan["cycles"] % 2 == 0, "invalid cycles")
        require(not args.ids or ids == plan["ids"], "selection changed")
        ids = plan["ids"]
    if args.stage == "report":
        return report(root, ids, plan)
    rows = [index[key] for key in ids]
    pilot = args.stage == "pilot"
    counts = read(root / "pilot.json") if args.stage == "collect" else {}
    seen = set()
    for cycle in range(plan["cycles"] if args.stage == "collect" else 1):
        with ExitStack() as stack:
            workers, proof = start(stack, plan, rows, orders(cycle)[0])
            if args.stage == "prepare":
                save(root / "equivalence.json", proof)
                save(root / "plan.json", plan)
                return
            compare("prepared installation and outputs", proof, read(root / "equivalence.json"))
            folder = root / ("pilot" if pilot else f"cycle-{cycle}")
            folder.mkdir()
            pids = {s: w.pid for s, w in workers.items()}
            validate_pids(pids, seen)
            save(folder / "pids.json", pids)
            save(folder / "identities.json", proof["identities"])
            bounds = {}
            for side, worker in workers.items():
                bound, clock = request(worker, "clock")
                save(folder / f"{side}.json", clock)
                bounds[side] = bound
            acquire(workers, folder / "pairs.jsonl", ids, bounds, cycle, counts)
    if pilot:
        save(root / "pilot.json", counts)


if __name__ == "__main__":
    main()
