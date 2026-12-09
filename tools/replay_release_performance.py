"""Replay release statistics from selected raw evidence and prepare the tag receipt."""

import argparse
from collections import Counter
from copy import deepcopy
from hashlib import sha256
import json
from math import isclose
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / ".local/releases/1.1.1"
RECORDS = ROOT / "docs/releases/1.1.1/records"
EVIDENCE = RECORDS / "origins/release/resume"
sys.path.insert(0, str(ROOT / "tools"))
from _release_performance_stats import ORIGINAL_MEASUREMENTS, calculate_source, digest, read
from release_candidate import digest_json, validate_ci, validate_performance, verify_bundle


def write(path, value):
    with path.open("x") as result:
        json.dump(value, result, indent=2, ensure_ascii=False, allow_nan=False)
        result.write("\n")


def replay_all(binding, selected, contract):
    axes = {axis["axis"]: axis for axis in binding["axes"]}
    controls = set()
    workers = set()
    attempted = []
    raw = {}
    total = 0
    for source in selected:
        axis = axes[source["axis"]]
        assert source["ids"] and set(source["ids"]) <= set(axis["ids"])
        config_path = Path(source["config"])
        folder = Path(source["folder"])
        assert config_path.is_relative_to(ORIGINAL_MEASUREMENTS) and folder.is_relative_to(ORIGINAL_MEASUREMENTS)
        assert folder.name == "formal"
        config = read(config_path)
        assert config["status"] == "FROZEN_READY" and config["rounds"] == ["main", "independent"]
        assert config["cycles_per_round"] == 9 and config["groups_per_cycle"] == 12
        config_digest = digest(config_path)
        raw[str(config_path)] = config_digest
        for case in source["ids"]:
            prepare = config["control_provenance"][case]
            control_path = Path(prepare["path"])
            assert control_path.is_relative_to(ORIGINAL_MEASUREMENTS)
            raw[str(control_path)] = digest(control_path)
            raw[str(control_path.with_name("controls.jsonl"))] = digest(control_path.with_name("controls.jsonl"))
            control = read(control_path)
            for role in "AB":
                for field in ("native_sha256", "python", "dependencies", "runtime", "observed", "preparation"):
                    assert control["identity"][role][field] == config["identity"][role][field]
            assert control["programs"] == config["programs"]
        parameters = dict(config=str(config_path), config_sha256=config_digest,
                          input=axis["input"], abi=axis["abi"], source_axis=axis["group"],
                          folder=str(folder), ids=source["ids"])
        stats, pairs = calculate_source(parameters, binding, workers, controls)
        report_path = folder / "report.json"
        report = read(report_path)
        assert report["config_sha256"] == config_digest
        assert digest(Path(axis["input"])) == axis["input_sha256"]
        raw[str(report_path)] = digest(report_path)
        for phase in ("main", "independent"):
            for cycle in range(9):
                for suffix in (".json", ".clock.json", ".jsonl"):
                    path = folder / phase / f"cycle-{cycle}{suffix}"
                    raw[str(path)] = digest(path)
        for item in stats:
            counter = report["rows"][item["id"]]
            metrics = list(counter["rounds"].values())
            stability = max(counter["cross_spread"], *(round_[key] for round_ in metrics
                                                       for key in ("group_spread", "order_spread")))
            increase = 1 / min(round_["conservative"] for round_ in metrics) - 1
            assert item["status"] == {"INCONCLUSIVE": "INC"}.get(counter["status"], counter["status"])
            assert isclose(item["precision_pct"], 100 * counter["precision"], abs_tol=1e-9)
            assert isclose(item["stability_pct"], 100 * stability, abs_tol=1e-9)
            assert isclose(item["max_increase_pct"], 100 * increase, abs_tol=1e-9)
            for name, value in item["round_conservative_ab"].items():
                assert isclose(value, counter["rounds"][name]["conservative"], abs_tol=1e-12)
            attempted.append(dict(**item, pairs=216, workers=36, source_axis=axis["axis"],
                                  evidence_folder=str(folder), control_config=str(config_path),
                                  round_observation=metrics))
        total += pairs
    expected = {(item["group"], item["id"], item["abi"]) for item in contract["required_cases"]}
    observed = [(item["group"], item["id"], item["abi"]) for item in attempted]
    assert len(observed) == len(set(observed)) and set(observed) <= expected
    assert total == 216 * len(observed) and len(controls) == 18 * len(observed)
    return dict(items=attempted, selected_pairs=total, distinct_worker_pids=len(workers),
                exact_controls=len(controls), uncovered=sorted(expected - set(observed)),
                strict_status=dict(Counter(item["status"] for item in attempted))), raw


def primary_targets(items, contract):
    quantities = contract["primary_targets"]
    floor = quantities["min_conservative_baseline_over_candidate_exclusive"]
    assert floor == 1 and quantities["per_round"]
    results = {}
    for name in quantities["cases"]:
        matches = [r for r in items if (r["group"], r["id"], r["abi"]) == ("targeted", name, "cp313")]
        if not matches:
            results[name] = {"status": "INCOMPLETE"}
            continue
        row, = matches
        ratios = row["round_conservative_ab"]
        assert set(ratios) == {"main", "independent"}
        status = ("PASS" if all(ratio > floor for ratio in ratios.values()) else "FAIL")
        results[name] = {"status": status if row["status"] == "PASS" else row["status"], "ratios": ratios}
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path, help="New directory for the reconstructed records.")
    args = parser.parse_args()
    if not __debug__:
        parser.error("Run without -O so every release check is active.")
    case_manifest = EVIDENCE / "R13/case-manifest.json"
    binding = read(case_manifest)
    contract = read(ROOT / ".github/release-performance-contract.json")
    selected = read(EVIDENCE / "R15/initial-complete-selection.json")["sources"]
    stats, raw = replay_all(binding, selected, contract)
    workload = read(EVIDENCE.parent / "R06/frozen-workloads.json")
    assert workload["contract_sha256"] == digest_json(contract)
    stats["primary_targets"] = primary_targets(stats["items"], contract)
    stats["targeted_map"] = {row["id"]: row["measured_as"] for row in workload["targeted"]}
    assert len(stats["targeted_map"]) == 40
    args.output.mkdir()
    evidence_path = args.output / "selected-raw-sha256.json"
    audit_path = args.output / "independent-audit.json"
    write(evidence_path, raw)
    write(audit_path, stats)
    print(json.dumps({key: value for key, value in stats.items() if key != "items"}))
    if (stats["strict_status"] != {"PASS": len(contract["required_cases"])}
            or not all(r["status"] == "PASS" for r in stats["primary_targets"].values())):
        return 1

    items = [{field: row[field] for field in (
        "group", "id", "abi", "status", "pairs", "workers", "precision_pct", "stability_pct", "max_increase_pct"
    )} for row in stats["items"]]
    completion = dict(schema="rstimes-performance-completion-v2", version=binding["version"],
                      source_commit=binding["source_commit"], contract_sha256=digest_json(contract),
                      baseline=binding["baseline"], baseline_artifacts=binding["baseline_artifacts"],
                      artifacts=binding["artifacts"], rounds=2, selected_pairs=stats["selected_pairs"],
                      raw_recomputation_passed=True, case_manifest_sha256=digest(case_manifest),
                      raw_evidence_sha256=sha256(evidence_path.read_bytes()).hexdigest(),
                      raw_audit_sha256=sha256(audit_path.read_bytes()).hexdigest(), items=items)
    sealed = read(EVIDENCE / "R11/sealed-ci.json")
    certificate = {field: sealed[field] for field in (
        "version", "source_commit", "ci_run_id", "ci_attempt", "manifest_sha256"
    )}
    certificate.update(schema="rstimes-verified-release-v1",
                       performance_sha256=digest_json(completion), performance=completion)
    qualified_run = read(EVIDENCE / "R10/full-45274210873-1" / "run.json")
    qualified_jobs = read(EVIDENCE / "R10/full-45274210873-1" / "jobs.json")
    validate_ci(qualified_run, qualified_jobs, certificate)
    manifest = verify_bundle(LOCAL, certificate)
    validate_performance(completion, certificate, manifest)
    negatives = {}
    for kind in ("wrong-wheel", "wrong-baseline", "missing-case", "inc", "inc-as-passed"):
        altered = deepcopy(completion)
        if kind == "missing-case":
            altered["items"].pop()
        elif kind == "inc":
            altered["items"][0]["status"] = "INC"
        elif kind == "inc-as-passed":
            assert altered["items"][0]["status"] == "PASS"
            altered["items"][0]["stability_pct"] = contract["limits_pct"]["stability_pct"] + 0.1
        elif kind == "wrong-wheel":
            altered["artifacts"]["cp313"]["wheel_sha256"] = "0" * 64
        else:
            altered["baseline_artifacts"]["cp313"]["native_sha256"] = "0" * 64
        try:
            validate_performance(altered, dict(certificate, performance_sha256=digest_json(altered)), manifest)
        except AssertionError:
            negatives[kind] = "rejected with internally consistent receipt digest"
        else:
            raise AssertionError(kind)
    old_run = read(EVIDENCE / "R01/old-product-run-api.json")
    assert old_run["id"] == 45028517212 and old_run["head_sha"] != certificate["source_commit"]
    try:
        validate_ci(old_run, qualified_jobs, certificate)
    except AssertionError:
        negatives["superseded-full-ci"] = "old main run rejected by the release source gate"
    else:
        raise AssertionError("superseded-full-ci")
    poor_primary = deepcopy(stats["items"])
    row = next(r for r in poor_primary if r["group"] == "targeted" and r["id"] == "O1-main")
    row["round_conservative_ab"]["independent"] = 1
    assert primary_targets(poor_primary, contract)["O1-main"]["status"] == "FAIL"
    negatives["primary-tie-in-one-round"] = "rejected by the independent primary target check"
    write(args.output / "gate-negative-controls.json", negatives)
    write(args.output / "performance-receipt.json", completion)
    write(args.output / "tag-certificate.json", certificate)
    original = EVIDENCE / "R15/first-complete-audit"
    for filename in ("selected-raw-sha256.json", "independent-audit.json", "gate-negative-controls.json",
                     "performance-receipt.json", "tag-certificate.json"):
        if (args.output / filename).read_bytes() != (original / filename).read_bytes():
            raise ValueError(f"Reconstructed record differs from the original: {filename}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
