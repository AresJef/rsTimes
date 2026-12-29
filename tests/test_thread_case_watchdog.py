"""DCR05: fault controls prove deadlines, diagnostics and later progress."""
from pathlib import Path
import json
import os
import stat
import time
from types import SimpleNamespace

import pytest

from rstimes_test_support import watchdog
from rstimes_test_support.watchdog import run_case

pytestmark = [pytest.mark.core, pytest.mark.heavy]


CASES = Path(__file__).with_name("_thread_watchdog_cases.py")


@pytest.mark.parametrize("workers", (1, 2, 4))
def test_normal_thread_case_retains_arguments_and_reaps_its_child(workers):
    result = run_case(CASES, "passes", kwargs={"workers": workers})
    assert result["status"] == "passed" and result["returncode"] == 0
    assert result["reaped"] is True and result["timed_out"] is False
    assert result["stage"] == "test body finished"


@pytest.mark.parametrize("status, phase, limit", [
    ("startup", "startup", 7),
    ("running", "execution", 11),
    ("passed", "cleanup", 13),
])
def test_phase_deadlines(monkeypatch, status, phase, limit):
    now = 100
    polls = []

    class BlockedChild:
        pid = 1
        returncode = None

        def __init__(self, command, **kwargs):
            Path(command[-1]).write_text(json.dumps({"status": status}) + "\n", encoding="utf-8")

        def poll(self):
            polls.append(now)
            return self.returncode

        def terminate(self):
            self.returncode = -1

        def wait(self, timeout):
            assert timeout == 13 / 2
            return self.returncode

    def advance(seconds):
        nonlocal now
        now += 1
        assert now <= 113

    monkeypatch.delenv("RSTIMES_THREAD_CASE_EVIDENCE", raising=False)
    monkeypatch.setattr(watchdog, "time", SimpleNamespace(monotonic=lambda: now, sleep=advance))
    monkeypatch.setattr(watchdog, "subprocess", SimpleNamespace(Popen=BlockedChild, STDOUT=watchdog.subprocess.STDOUT))
    result = run_case(CASES, "unused", startup=7, execution=11, cleanup=13)
    assert result["status"] == "timeout" and result["timeout_phase"] == phase
    assert polls[-1] == 100 + limit and result["reaped"]


@pytest.mark.parametrize("line, code, expected", [
    ('{"status":"passed"}\n', 0, "passed"),
    ('{"status":"skipped","reason":"optional"}\n', 0, "skipped"),
    ('{"status":"passed"}\n', 1, "failed"),
    ('{"status":"running"}\n', 0, "failed"),
    ("", 0, "failed"),
    ("broken\n", 0, "failed"),
    ('broken\n{"status":"passed"}\n', 0, "failed"),
    ('{"status":"passed"}', 0, "failed"),
])
def test_exit_between_read_and_poll(monkeypatch, line, code, expected):
    class ExitingChild:
        pid = 1
        returncode = None

        def __init__(self, command, **kwargs):
            self.progress = Path(command[-1])

        def poll(self):
            if self.returncode is None:
                self.progress.write_text(line, encoding="utf-8")
                self.returncode = code
            return self.returncode

    monkeypatch.delenv("RSTIMES_THREAD_CASE_EVIDENCE", raising=False)
    monkeypatch.setattr(watchdog, "subprocess", SimpleNamespace(Popen=ExitingChild, STDOUT=watchdog.subprocess.STDOUT))
    result = run_case(CASES, "unused")
    assert result["status"] == expected and result["reaped"]
    if expected == "skipped":
        assert result["reason"] == "optional"


def test_child_does_not_cache_imported_test_module(tmp_path):
    module = tmp_path / "owned_cases.py"
    module.write_text(CASES.read_text(encoding="utf-8"), encoding="utf-8")
    result = run_case(module, "passes")
    assert result["status"] == "passed"
    assert not list(tmp_path.rglob("*.pyc"))


def test_block_after_barrier_is_bounded_and_next_case_still_runs():
    result = run_case(CASES, "hangs_after_barrier", case_id="controlled-after-barrier",
                      startup=30, execution=5, cleanup=5)
    assert result["status"] == "timeout" and result["timeout_phase"] == "execution"
    assert result["case_id"] == "controlled-after-barrier"
    assert result["stage"] == "callback passed barrier and is blocked"
    assert result["reaped"] is True and result["returncode"] != 0
    assert result["elapsed_seconds"] < 45
    assert "Timeout" in result["output"] and "hangs_after_barrier" in result["output"]
    following = run_case(CASES, "passes")
    assert following["status"] == "passed" and following["reaped"] is True


def test_startup_hang_is_bounded_separately_from_case_execution():
    module = Path(__file__).with_name("_thread_watchdog_import_hang.py")
    result = run_case(module, "unused", startup=5, execution=30, cleanup=5)
    assert result["status"] == "timeout" and result["timeout_phase"] == "startup"
    assert result["stage"] == "importing test and installed native"
    assert result["elapsed_seconds"] < 15 and result["reaped"] is True
    assert "Timeout" in result["output"] and "_thread_watchdog_import_hang" in result["output"]


@pytest.mark.parametrize("now, expected", [(91, 8), (99, 0.5), (101, 0.001)])
def test_diagnostic_reserves_time_before_absolute_deadline(monkeypatch, now, expected):
    scheduled = []
    monkeypatch.setattr(watchdog, "time", SimpleNamespace(monotonic=lambda: now))
    monkeypatch.setattr(watchdog.faulthandler, "dump_traceback_later", scheduled.append)
    watchdog._arm_diagnostic(100)
    assert scheduled == [expected]


def test_startup_diagnostic_deadline_includes_child_bootstrap(tmp_path, monkeypatch):
    helper = Path(watchdog.__file__)
    delayed = tmp_path / "delayed_watchdog.py"
    source = helper.read_text(encoding="utf-8")
    original = '    raise SystemExit(_child(Path(sys.argv[2]), Path(sys.argv[3])))'
    assert source.count(original) == 1
    # Keep enough real bootstrap/diagnostic headroom on slow free-threaded
    # runners. A relative five-second arm after this two-second delay would
    # still miss the parent's absolute deadline, so the negative control is
    # preserved without relying on a subsecond scheduling window.
    delayed.write_text(source.replace(original, '    time.sleep(2.0)\n' + original), encoding="utf-8")
    monkeypatch.setattr(watchdog, "__file__", str(delayed))
    module = Path(__file__).with_name("_thread_watchdog_import_hang.py")
    result = run_case(module, "unused", startup=5.0, execution=30, cleanup=3)
    assert result["status"] == "timeout" and result["timeout_phase"] == "startup"
    assert result["reaped"] is True and result["elapsed_seconds"] < 10
    assert "Timeout" in result["output"] and "_thread_watchdog_import_hang" in result["output"]


def test_diagnostics_survive_a_delayed_native_timer(tmp_path, monkeypatch):
    helper = Path(watchdog.__file__)
    delayed = tmp_path / "delayed_native_timer_watchdog.py"
    source = helper.read_text(encoding="utf-8")
    original = '    faulthandler.enable(all_threads=True)'
    assert source.count(original) == 1
    injected = original + '\n    original_dump = faulthandler.dump_traceback_later\n    faulthandler.dump_traceback_later = lambda delay: original_dump(delay + 0.2)'
    delayed.write_text(source.replace(original, injected), encoding="utf-8")
    monkeypatch.setattr(watchdog, "__file__", str(delayed))
    # Synchronize on the actual worker stage and the completed traceback.
    # Bound the wait independently if a regression loses either event.
    read = watchdog._read_progress
    diagnostic_seen = False

    def observe(path, previous, *, final=False):
        nonlocal diagnostic_seen
        record = read(path, previous, final=final)
        if not final and not diagnostic_seen and record["stage"] == "callback passed barrier and is blocked":
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                output = path.with_name("output.txt").read_text(encoding="utf-8", errors="replace")
                if "Timeout" in output and "hangs_after_barrier" in output:
                    diagnostic_seen = True
                    break
                time.sleep(0.02)
            assert diagnostic_seen, "delayed traceback never reached disk"
        return record

    monkeypatch.setattr(watchdog, "_read_progress", observe)
    result = run_case(CASES, "hangs_after_barrier", startup=30, execution=5, cleanup=5)
    assert diagnostic_seen and result["reaped"] and result["elapsed_seconds"] < 60
    assert result["status"] == "timeout" and result["timeout_phase"] == "execution"
    assert "Timeout" in result["output"] and "hangs_after_barrier" in result["output"]


def test_original_failure_and_skip_are_not_reclassified_as_pass():
    failure = run_case(CASES, "raises")
    assert failure["status"] == "failed" and failure["returncode"] != 0
    assert "controlled test-body failure" in failure["output"] and failure["reaped"] is True
    skipped = run_case(CASES, "skips")
    assert skipped["status"] == "skipped"
    assert skipped["reason"] == "controlled optional-dependency skip"


def test_saved_evidence_is_readable_by_the_host_artifact_collector(tmp_path, monkeypatch):
    monkeypatch.setenv("RSTIMES_THREAD_CASE_EVIDENCE", str(tmp_path))
    result = run_case(CASES, "passes")
    assert result["status"] == "passed" and result["reaped"] is True
    receipt, = tmp_path.glob("thread-case-*.json")
    assert json.loads(receipt.read_text(encoding="utf-8"))["child_pid"] == result["child_pid"]
    if os.name != "nt":
        assert stat.S_IMODE(receipt.stat().st_mode) == 0o644
