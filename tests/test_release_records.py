"""Regression checks for release reporting and terminal handoffs."""

from pathlib import Path
import runpy

import pytest

TOOL = Path(__file__).resolve().parents[1] / "tools/release_records.py"


def test_passing_pytest_subtests_do_not_inflate_the_testcase_count(tmp_path):
    xml = tmp_path / "result.xml"
    xml.write_text(
        '<testsuites><testsuite tests="50" failures="0" errors="0" skipped="1">'
        '<testcase name="rounding"/><testcase name="optional"><skipped/></testcase>'
        '</testsuite></testsuites>'
    )
    count = runpy.run_path(str(TOOL))["pytest_release_counts"](xml)
    assert count == dict(
        tests=50,
        testcase_nodes=2,
        passed_cases=1,
        passed_subtests=48,
        skipped=1,
        failures=0,
        errors=0,
        passed=49,
    )


@pytest.mark.parametrize(
    "attrs,body",
    [
        ('tests="1" failures="1" errors="0" skipped="0"', '<testcase><failure/></testcase>'),
        ('tests="1" failures="0" errors="0" skipped="0"', '<testcase><error/></testcase>'),
        ('tests="1" failures="0" errors="0" skipped="0"', '<testcase><skipped/></testcase>'),
        ('tests="0" failures="0" errors="0" skipped="0"', '<testcase/>'),
    ],
)
def test_invalid_or_failed_junit_input_cannot_produce_a_release_pass(tmp_path, attrs, body):
    xml = tmp_path / "result.xml"
    xml.write_text(f"<testsuite {attrs}>{body}</testsuite>")
    with pytest.raises(ValueError):
        runpy.run_path(str(TOOL))["pytest_release_counts"](xml)


def test_closed_ledger_has_no_active_dispatch_and_retains_pause_history():
    mod = runpy.run_path(str(TOOL))
    pause = {"step": "R10", "source_commit": "old"}
    owner = {"role": "release owner"}
    ledger = {
        "phase": "已完成",
        "next_step": "R11",
        "active_step": None,
        "resume_point": pause,
        "active_execution_owner": owner,
        "handoff": {"next_action": "本次发行已完成"},
    }
    view = mod["handoff_view"](ledger)
    assert all(
        view[k] is None for k in ("next_step", "active_step", "resume_point", "active_execution_owner")
    )
    assert view["history"]["resume_point"] == pause
    assert view["history"]["execution_owner"] == owner
    assert ledger["next_step"] == "R11"  # Reading a sealed ledger never writes back.
    mod["close_handoff"](ledger)
    assert ledger["next_step"] is None and ledger["resume_point"] is None
    assert mod["handoff_view"](ledger) == view
    mod["close_handoff"](ledger)
    assert mod["handoff_view"](ledger) == view


def test_valid_pause_can_still_be_resumed():
    ledger = {
        "phase": "暂停",
        "active_step": "R10",
        "next_step": "R11",
        "resume_point": {"step": "R10"},
        "active_execution_owner": None,
        "handoff": {"next_action": "恢复 R10"},
    }
    view = runpy.run_path(str(TOOL))["handoff_view"](ledger)
    for k in ("next_step", "active_step", "resume_point"):
        assert view[k] == ledger[k]


def test_shared_time_distinguishes_prior_acceptance_from_current_verification():
    mod = runpy.run_path(str(TOOL))
    steps = [
        {"id": "R03", "continuation": {}},
        {"id": "R05", "continuation": {"accepted_at": "now", "last_evidence": ["new"]}},
        {"id": "R11", "continuation": {"accepted_at": "now", "last_evidence": ["new"]}},
    ]
    labels = [mod["step_time_label"](s, {"R11": 0}) for s in steps]
    assert labels == ["沿用原验收", "本轮已复核，耗时计入同段", "0:00:00.000"]


def test_untimed_recheck_requires_its_receipt():
    step = {"id": "R08", "continuation": {"accepted_at": "now"}}
    with pytest.raises(ValueError, match="R08"):
        runpy.run_path(str(TOOL))["step_time_label"](step, {})
