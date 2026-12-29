"""Read release handoffs, count successful pytest runs and render release evidence."""

import argparse
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
from string import Template
from xml.etree import ElementTree


def load(path: Path) -> dict:
    return json.loads(path.read_bytes())


def pytest_release_counts(path: Path) -> dict[str, int]:
    """Separate ordinary testcase nodes and additional passed calls in a green pytest XML."""
    leaves = [suite for suite in ElementTree.parse(path).iter("testsuite") if suite.find("testsuite") is None]
    if not leaves:
        raise ValueError(f"{path.name} contains no pytest suites")
    cases = skipped = subtests = 0
    for suite in leaves:
        nodes = suite.findall("testcase")
        skip_count = sum(node.find("skipped") is not None for node in nodes)
        tests = int(suite.attrib["tests"])
        failures = int(suite.attrib["failures"])
        errors = int(suite.attrib["errors"])
        if (
            failures
            or errors
            or any(node.find("error") is not None or node.find("failure") is not None for node in nodes)
        ):
            raise ValueError(
                f"{path.name} cannot certify a passing run (failures={failures}, errors={errors})"
            )
        if tests < len(nodes) or skip_count != int(suite.attrib["skipped"]):
            raise ValueError(f"{path.name} suite counters disagree with its testcase nodes")
        cases += len(nodes)
        skipped += skip_count
        # The project pytest reporter increments the suite total for passed subtests
        # without emitting another testcase. Failed suites are handled above.
        subtests += tests - len(nodes)
    if cases <= skipped:
        raise ValueError(f"{path.name} contains no passing ordinary testcases")
    return dict(
        tests=cases + subtests,
        testcase_nodes=cases,
        passed_cases=cases - skipped,
        passed_subtests=subtests,
        skipped=skipped,
        failures=0,
        errors=0,
        passed=cases - skipped + subtests,
    )


def handoff_view(ledger: dict) -> dict:
    """Resolve the actionable state, including ledgers sealed with stale scheduling fields."""
    state = {
        key: ledger.get(key)
        for key in ("phase", "active_step", "next_step", "resume_point", "active_execution_owner")
    }
    history = dict(ledger["handoff"].get("history", {}))
    if state["phase"] == "已完成":
        for field, historical in (
            ("resume_point", "resume_point"),
            ("active_execution_owner", "execution_owner"),
        ):
            if state[field] is not None:
                history[historical] = state[field]
        state.update(active_step=None, next_step=None, resume_point=None, active_execution_owner=None)
    return {**state, "history": history}


def close_handoff(ledger: dict) -> None:
    """Close scheduling pointers once and retain the previous pause and execution owner."""
    ledger["phase"] = "已完成"
    state = handoff_view(ledger)
    ledger["handoff"]["history"] = state.pop("history")
    ledger.update(state)
    ledger["handoff"]["next_action"] = "本次发行已完成"


def elapsed(ms: int) -> str:
    hours, remainder = divmod(ms, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, milliseconds = divmod(remainder, 1_000)
    return f"{hours}:{minutes:02}:{seconds:02}.{milliseconds:03}"


def step_time_label(step: dict, exclusive_ms: dict[str, int]) -> str:
    if step["id"] in exclusive_ms:
        return elapsed(exclusive_ms[step["id"]])
    continuation = step.get("continuation", {})
    if bool(continuation.get("accepted_at")) != bool(continuation.get("last_evidence")):
        raise ValueError(f"{step['id']} has incomplete continuation evidence")
    if continuation.get("accepted_at"):
        return "本轮已复核，耗时计入同段"
    if step.get("earned") != step.get("weight"):
        return "待验收，无单列用时"
    return "沿用原验收"


def _validate_performance_pair(certificate: dict, tagged: dict) -> bool:
    """Check historical receipt integrity without applying today's performance contract."""
    present = (
        "performance" in certificate,
        "performance_sha256" in certificate,
        "performance_sha256" in tagged,
    )
    if not any(present):
        return False
    if not all(present):
        raise ValueError("Incomplete performance receipt or index digest")

    receipt = certificate["performance"]
    if not isinstance(receipt, dict) or not receipt:
        raise ValueError("Expected a non-empty performance receipt")
    cert_digest = certificate["performance_sha256"]
    tag_digest = tagged["performance_sha256"]
    for digest in (cert_digest, tag_digest):
        if not isinstance(digest, str) or len(digest) != 64 or set(digest) - set("0123456789abcdef"):
            raise ValueError("Invalid performance SHA-256")
    if cert_digest != tag_digest:
        raise ValueError("Tag and index performance digests disagree")

    try:
        canonical = json.dumps(receipt, sort_keys=True, separators=(",", ":"), allow_nan=False)
        actual = sha256(canonical.encode()).hexdigest()
    except (TypeError, ValueError) as exc:
        raise ValueError("Invalid performance receipt JSON") from exc
    if actual != cert_digest:
        raise ValueError("Performance receipt differs from its digest")
    return True


def report_sections(phase: Path, ledger_path: Path, destination: Path) -> str:
    """Generate the release-report fields that require independent sources of evidence."""
    tagfile = phase / "R17/remote-tag-object.json"
    identity_path = phase / "release-identity.json"
    local_path = phase / "R11/qualified.json"
    budget_path = phase / "R23/budget-settlement.json"
    tag, index, local, budget = (load(path) for path in (tagfile, identity_path, local_path, budget_path))
    delivery = phase / "R23/delivery.json"
    if delivery.is_file():
        sealed = load(delivery)
        for field, path in (("ledger", ledger_path), ("budget_settlement", budget_path)):
            if sha256(path.read_bytes()).hexdigest() != sealed[field + "_sha256"]:
                raise ValueError(f"{field} differs from the sealed delivery")
    certificate = json.loads(tag["message"])
    version = index["version"]
    tagged = index["r17_tag"]
    if (
        tag["sha"] != tagged["tag_object"]
        or tag["tag"] != f"v{version}"
        or tag["object"]["type"] != "commit"
        or certificate["version"] != version
        or certificate["source_commit"] != tag["object"]["sha"]
        or certificate["source_commit"] != tagged["target"]
        or certificate["manifest_sha256"] != local["manifest_sha256"]
        or str(certificate["ci_run_id"]) != str(local["run"])
        or certificate["ci_attempt"] != local["attempt"]
    ):
        raise ValueError("Tag object, product evidence and release index disagree")
    has_performance = _validate_performance_pair(certificate, tagged)
    preview = index["r16_pages_preview"]
    preview_path = Path(preview["receipt"])
    raw = preview_path.read_bytes()
    approved = json.loads(raw)
    if (
        sha256(raw).hexdigest() != preview["receipt_sha256"]
        or approved["status"] != "PASS"
        or approved["product"] != certificate["source_commit"]
        or (approved["run_id"], approved["attempt"]) != (preview["run"], preview["attempt"])
        or approved["actual_workflow_commit"] != preview["commit"]
        or approved["preview_archive"]["artifact"] != preview["artifact_id"]
        or approved["preview_archive"]["sha256"] != preview["archive_sha256"]
        or datetime.fromisoformat(approved["recorded_at"]) > datetime.fromisoformat(tag["tagger"]["date"])
    ):
        raise ValueError("Pages approval differs from the separately recorded pre-tag preview")
    ledger = load(ledger_path)
    if handoff_view(ledger)["phase"] != "已完成":
        raise ValueError("Release report requires a completed ledger")

    def link(path: Path) -> str:
        return "<" + Path(os.path.relpath(path, destination.parent)).as_posix() + ">"

    test_rows = []
    for abi, recorded in local["pytest"].items():
        xml = Path(recorded["xml"])
        counts = pytest_release_counts(xml)
        if any(
            counts[key] != recorded["regressions"][key]
            for key in ("tests", "skipped", "failures", "errors", "passed")
        ):
            raise ValueError(f"{abi} XML differs from its original release totals")
        test_rows.append(
            f"| [CP{abi.removeprefix('cp')}]({link(xml)}) | {counts['passed_cases']:,} | {counts['passed_subtests']:,} | "
            f"{counts['skipped']:,} | {counts['failures']} | {counts['errors']} | {counts['passed']:,} |"
        )
    exclusive = budget["actual_resumed_segment_by_step_ms"]
    time_rows = []
    for step in ledger["steps"]:
        label = step_time_label(step, exclusive)
        if label.startswith("本轮已复核"):
            files = step["continuation"]["last_evidence"]
            label += "，" + "、".join(f"[复核回执]({link(Path(path))})" for path in files)
        time_rows.append(f"| {step['id']} {step['title']} | {label} |")
    if (
        sum(exclusive.values()) != budget["resumed_effective_ms"]
        or budget["original_effective_ms"] + budget["resumed_effective_ms"] != budget["combined_effective_ms"]
        or budget["resumed_cap_ms"] - budget["resumed_effective_ms"] != budget["resumed_balance_ms"]
    ):
        raise ValueError("Exclusive step times disagree with the release settlement")
    template_path = Path(__file__).with_name("templates") / "release-closeout-zh.md"
    return Template(template_path.read_text(encoding="utf-8")).substitute(
        version=version,
        tag=tag["tag"],
        tag_object=tag["sha"],
        source=certificate["source_commit"],
        full=f"{certificate['ci_run_id']}/{certificate['ci_attempt']}",
        performance_note=" 和性能回执及其摘要" if has_performance else "，本次发行按无性能回执路径签发",
        tag_path=link(tagfile),
        preview_run=f"{preview['run']}/{preview['attempt']}",
        pages_source=preview["commit"],
        artifact=preview["artifact_id"],
        index_path=link(identity_path),
        preview_path=link(preview_path),
        test_rows="\n".join(test_rows),
        time_rows="\n".join(time_rows),
        budget_path=link(budget_path),
        original=elapsed(budget["original_effective_ms"]),
        resumed=elapsed(budget["resumed_effective_ms"]),
        total=elapsed(budget["combined_effective_ms"]),
        remaining=elapsed(budget["resumed_balance_ms"]),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    status = commands.add_parser("status", help="Read the effective handoff without writing the ledger")
    status.add_argument("ledger", type=Path)
    render = commands.add_parser("report", help="Render the tag, Pages, regression and budget sections")
    render.add_argument("phase", type=Path)
    render.add_argument("ledger", type=Path)
    render.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.command == "status":
        print(json.dumps(handoff_view(load(args.ledger)), ensure_ascii=False, indent=2))
    else:
        body = report_sections(args.phase, args.ledger, args.output)
        with args.output.open("x", encoding="utf-8") as dest:
            dest.write(body)


if __name__ == "__main__":
    main()
