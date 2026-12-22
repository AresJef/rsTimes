"""Same-library paired Parser runner. See README.md for the artifact contract."""
import argparse
from contextlib import ExitStack
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from parser_quality import quality, clock_bound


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


def start(stack, plan, rows):
    workers = {}
    identities = {}
    results = {}
    for side, spec in plan["sides"].items():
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


def acquire(workers, path, ids, bounds, cycles, counts):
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
            for cycle in range(cycles):
                for order in ("AB", "BA"):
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


def report(root, ids, plan):
    counts = read(root / "pilot.json")
    bounds = {s: clock_bound(read(root / f"collect-{s}.json")) for s in "AB"}
    groups = {key: [] for key in ids}
    attempts = 0
    pids = read(root / "collect-pids.json")
    for line in (root / "collect.jsonl").read_text().splitlines():
        record = json.loads(line)
        attempts += 1
        key = record["id"]
        pair = record["pair"]
        require(all(v["pid"] == pids[v["side"]] for v in pair), "worker identity")
        order = "".join(sample["side"] for sample in pair)
        require(order == record["order"] and pair[0]["pid"] != pair[1]["pid"], "process pairing")
        require(check_pair(pair, bounds, counts[key]) == record["valid"], "quality mismatch")
        if record["valid"]:
            slot = len(groups[key])
            require(record["cycle"] == slot // 2 and order == ("AB", "BA")[slot % 2], "slot")
            groups[key].append(pair)
    rows = {}
    accepted = []
    for key, pairs in groups.items():
        require(len(pairs) == 2 * plan["cycles"], "missing pairs " + key)
        samples = [item for pair in pairs for item in pair]
        accepted.extend(samples)
        ratios = []
        for pair in pairs:
            times = {item["side"]: item["T"] for item in pair}
            ratios.append(times["A"] / times["B"])
        rows[key] = dict(n=counts[key], ratios=ratios, median_ratio=median(ratios),
                         AB=median(ratios[::2]), BA=median(ratios[1::2]),
                         range_ratio=[min(ratios), max(ratios)],
                         ns={s: median(v["T"] / v["n"] for v in samples if v["side"] == s)
                             for s in "AB"})
    center = median(row["median_ratio"] for row in rows.values())
    summary = dict(rows=len(rows), attempts=attempts, accepted_pairs=len(accepted) // 2,
                   min_ns=min(v["T"] for v in accepted),
                   max_boundary=max(v["boundary"] / v["T"] for v in accepted),
                   max_off_cpu=max(v["quality"]["q"] + v["quality"]["e"] for v in accepted),
                   median_ratio=center,
                   AB=median(row["AB"] for row in rows.values()),
                   BA=median(row["BA"] for row in rows.values()))
    print(json.dumps(summary))
    if plan["self_check"]:
        require(abs(center - 1) <= 0.02, "systematic self-comparison bias")
    save(root / "report.json", dict(summary=summary, rows=rows))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("stage", choices=["prepare", "pilot", "collect", "report"])
    parser.add_argument("root", type=Path)
    parser.add_argument("--ids", help="comma-separated row IDs")
    parser.add_argument("--abi", choices=["cp315", "cp315t"])
    parser.add_argument("--cycles", type=int, default=3)
    parser.add_argument("--self-check", action="store_true")
    for side in "AB":
        parser.add_argument("--" + side, nargs=4, metavar=("PYTHON", "WHEEL", "SHA", "NATIVE_SHA"))
    args = parser.parse_args()
    root = args.root.resolve()
    manifest = read(HERE / "performance-inputs.json")
    index = {r["id"]: r for r in manifest}
    ids = args.ids.split(",") if args.ids else list(index)
    if args.stage == "prepare":
        require(args.abi and args.A and args.B and args.cycles > 0, "missing identity or cycles")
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
        require(not args.ids or ids == plan["ids"], "selection changed")
        ids = plan["ids"]
    if args.stage == "report":
        return report(root, ids, plan)
    with ExitStack() as stack:
        workers, proof = start(stack, plan, [index[key] for key in ids])
        if args.stage == "prepare":
            save(root / "equivalence.json", proof)
            save(root / "plan.json", plan)
            return
        require(proof == read(root / "equivalence.json"), "installation or results changed")
        save(root / f"{args.stage}-pids.json", {s: w.pid for s, w in workers.items()})
        bounds = {}
        for side, worker in workers.items():
            bound, proof = request(worker, "clock")
            save(root / f"{args.stage}-{side}.json", proof)
            bounds[side] = bound
        pilot = args.stage == "pilot"
        counts = {} if pilot else read(root / "pilot.json")
        acquire(workers, root / f"{args.stage}.jsonl", ids, bounds,
                1 if pilot else plan["cycles"], counts)
        if pilot:
            save(root / "pilot.json", counts)


if __name__ == "__main__":
    main()
