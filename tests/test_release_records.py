"""Regression checks for release reporting and terminal handoffs."""

import ast
from hashlib import sha256
import json
from pathlib import Path
import runpy
import subprocess
import sys

import pytest

pytestmark = [pytest.mark.core, pytest.mark.heavy]


TOOL = Path(__file__).resolve().parents[1] / "tools/release_records.py"


def test_passing_pytest_subtests_do_not_inflate_the_testcase_count(tmp_path):
    xml = tmp_path / "result.xml"
    xml.write_text(
        '<testsuites><testsuite tests="50" failures="0" errors="0" skipped="1">'
        '<testcase name="rounding"/><testcase name="optional"><skipped/></testcase>'
        '</testsuite></testsuites>',
        encoding="utf-8",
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
        ('tests="0" failures="0" errors="0" skipped="0"', ''),
        ('tests="48" failures="0" errors="0" skipped="0"', ''),
        ('tests="49" failures="0" errors="0" skipped="1"', '<testcase><skipped/></testcase>'),
        ('tests="1" failures="1" errors="0" skipped="0"', '<testcase><failure/></testcase>'),
        ('tests="1" failures="0" errors="0" skipped="0"', '<testcase><error/></testcase>'),
        ('tests="1" failures="0" errors="0" skipped="0"', '<testcase><skipped/></testcase>'),
        ('tests="0" failures="0" errors="0" skipped="0"', '<testcase/>'),
    ],
)
def test_invalid_or_failed_junit_input_cannot_produce_a_release_pass(tmp_path, attrs, body):
    xml = tmp_path / "result.xml"
    xml.write_text(f"<testsuite {attrs}>{body}</testsuite>", encoding="utf-8")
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


@pytest.fixture
def release(tmp_path):
    def write(name, data):
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")
        return sha256(path.read_bytes()).hexdigest()

    xml = tmp_path / "result.xml"
    xml.write_text('<testsuite tests="2" failures="0" errors="0" skipped="0"><testcase/></testsuite>', encoding="utf-8")
    totals = dict(tests=2, passed=2, skipped=0, errors=0, failures=0)
    write("R11/qualified.json", dict(manifest_sha256="manifest", run=12, attempt=1,
                                     pytest={"cp315": dict(xml=str(xml), regressions=totals)}))
    date = "2026-01-01T00:00:00Z"
    preview_hash = write("preview.json", dict(
        status="PASS", product="source", run_id=13, attempt=2, actual_workflow_commit="docs",
        preview_archive=dict(artifact=42, sha256="archive"), recorded_at=date,
    ))
    preview = dict(receipt=str(tmp_path / "preview.json"), receipt_sha256=preview_hash,
                   run=13, attempt=2, commit="docs", artifact_id=42, archive_sha256="archive")
    ledger_hash = write("ledger.json", dict(
        phase="已完成", handoff={}, steps=[dict(id="R11", title="资格")],
    ))
    budget_hash = write("R23/budget-settlement.json", dict(
        actual_resumed_segment_by_step_ms={"R11": 2}, resumed_effective_ms=2,
        original_effective_ms=1, combined_effective_ms=3, resumed_cap_ms=6, resumed_balance_ms=4,
    ))
    write("R23/delivery.json", dict(ledger_sha256=ledger_hash, budget_settlement_sha256=budget_hash))

    def prepare(fields, index_fields):
        certificate = dict(version="1.0", source_commit="source", manifest_sha256="manifest",
                           ci_run_id=12, ci_attempt=1, **fields)
        write("R17/remote-tag-object.json", dict(
            sha="object", tag="v1.0", object=dict(type="commit", sha="source"),
            tagger=dict(date=date), message=json.dumps(certificate),
        ))
        tagged = dict(tag_object="object", target="source", **index_fields)
        write("release-identity.json", dict(version="1.0", r17_tag=tagged, r16_pages_preview=preview))
        return tmp_path, tmp_path / "ledger.json", tmp_path / "report.md"

    return prepare


RECEIPT = {"samples": [1, 2], "legacy": True}
digest_json = runpy.run_path(str(TOOL.with_name("release_candidate.py")))["digest_json"]
DIGEST = digest_json(RECEIPT)
INDEX = {"performance_sha256": DIGEST}
CERT = {"performance": RECEIPT, **INDEX}


@pytest.mark.parametrize("with_receipt", [True, False])
def test_release_report(release, with_receipt):
    args = release(CERT, INDEX) if with_receipt else release({}, {})
    report = runpy.run_path(str(TOOL))["report_sections"](*args)
    if with_receipt:
        assert "分发清单 SHA-256 和性能回执及其摘要。" in report
    else:
        assert "分发清单 SHA-256，本次发行按无性能回执路径签发。" in report
        assert "和性能回执及其摘要" not in report
    assert "注解标签 `v1.0` 的对象为 `object`，目标产品提交为 `source`。标签记录正式 full 运行 `12/1`" in report
    assert "[标签正文](<R17/remote-tag-object.json>)" in report
    assert "对应预览运行 `13/2`，文档提交 `docs`，制品 `42`。" in report
    assert "[发行身份索引](<release-identity.json>) · [预览验收回执](<preview.json>)" in report
    assert "| [CP315](<result.xml>) | 1 | 1 | 0 | 0 | 0 | 2 |" in report
    assert "原段 **0:00:00.001**，续发段 **0:00:00.002**，累计 **0:00:00.003**，续发余额 **0:00:00.004**。" in report
    assert "[发行结算](<R23/budget-settlement.json>)" in report
    assert "| R11 资格 | 0:00:00.002 |" in report
    subprocess.run([sys.executable, "-I", "-B", TOOL, "report", *args], cwd=args[0], check=True, timeout=60)
    assert args[2].read_text(encoding="utf-8") == report


@pytest.mark.parametrize("fields,index", [
    (INDEX, INDEX), ({"performance": RECEIPT}, INDEX), (CERT, {}),
    ({}, INDEX), ({"performance": RECEIPT}, {}), (INDEX, {}),
    (CERT, {"performance_sha256": "0" * 64}),
    ({**CERT, "performance": {"legacy": False}}, INDEX),
    ({**CERT, "performance": {"value": float("nan")}}, INDEX),
    ({**CERT, "performance": {"value": float("inf")}}, INDEX),
])
def test_invalid_performance_pair(release, fields, index):
    with pytest.raises(ValueError, match="(?i)performance"):
        runpy.run_path(str(TOOL))["report_sections"](*release(fields, index))


@pytest.mark.parametrize("value", [None, "", {}, [], 1, True, "A" * 64, "g" * 64, "a" * 63, "a" * 65])
@pytest.mark.parametrize("field", ["receipt", "certificate", "index", "both"])
def test_invalid_performance_fields(release, field, value):
    cert, index = CERT.copy(), INDEX.copy()
    if field == "receipt":
        cert["performance"] = value
    if field in ("certificate", "both"):
        cert["performance_sha256"] = value
    if field in ("index", "both"):
        index["performance_sha256"] = value
    with pytest.raises(ValueError, match="(?i)performance"):
        runpy.run_path(str(TOOL))["report_sections"](*release(cert, index))


@pytest.mark.parametrize("receipt", [
    RECEIPT,
    {"z": [{"b": False, "a": None}], "a": {"嵌套": "值🌏"}},
    {"numbers": [-1, 0.0, 1.25e-10, 2**64], "passed": True},
])
def test_performance_digest_matches_release_candidate(receipt):
    validate = runpy.run_path(str(TOOL))["_validate_performance_pair"]
    index = {"performance_sha256": digest_json(receipt)}
    assert validate({"performance": receipt, **index}, index) is True


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf"), object()])
def test_unserializable_receipt(value):
    validate = runpy.run_path(str(TOOL))["_validate_performance_pair"]
    with pytest.raises(ValueError, match="^Invalid performance receipt JSON$"):
        validate({**CERT, "performance": {"value": value}}, INDEX)


REPORT_PROBE = """
import json
import runpy
import sys

attempts = {"packaging": 0, "rstimes": 0}
if attempts.keys() & sys.modules.keys():
    raise RuntimeError("Blocked package already loaded")

class BlockImports:
    def find_spec(self, fullname, path=None, target=None):
        package = fullname.partition(".")[0]
        if package in attempts:
            attempts[package] += 1
            raise ImportError(fullname)

sys.meta_path.insert(0, BlockImports())
sys.argv = sys.argv[1:]
try:
    runpy.run_path(sys.argv[0], run_name="__main__")
finally:
    print(json.dumps(attempts))
"""


def run_blocked_report(args, optimized):
    flags = ["-O"] if optimized else []
    result = subprocess.run(
        [sys.executable, *flags, "-I", "-B", "-c", REPORT_PROBE, TOOL, "report", *args],
        cwd=args[0], text=True, encoding="utf-8", capture_output=True, timeout=60,
    )
    assert json.loads(result.stdout) == {"packaging": 0, "rstimes": 0}
    return result


@pytest.mark.parametrize("optimized", [False, True])
@pytest.mark.parametrize("with_receipt", [False, True])
def test_standard_library_report(release, optimized, with_receipt):
    args = release(CERT, INDEX) if with_receipt else release({}, {})
    result = run_blocked_report(args, optimized)
    assert result.returncode == 0, result.stderr
    report = args[2].read_text(encoding="utf-8")
    assert ("和性能回执及其摘要。" in report) is with_receipt
    assert ("本次发行按无性能回执路径签发。" in report) is not with_receipt


def test_optimized_report_rejects_tampering(release):
    assert not any(isinstance(node, ast.Assert) for node in ast.walk(ast.parse(TOOL.read_text(encoding="utf-8"))))
    args = release({**CERT, "performance": {"changed": True}}, INDEX)
    result = run_blocked_report(args, optimized=True)
    assert result.returncode != 0
    assert "ValueError: Performance receipt differs from its digest" in result.stderr
    assert not args[2].exists()


DELTA_MODULE = "delta/test_frozen_registration.py"
PEP590 = "test_pep590_empty_names_and_offset"
FRAMES = "test_concurrent_constructor_frames"


@pytest.mark.parametrize("lane", ["fast", "core", "core-polars", "product", "oracle", "public", "arrow", "probe"])
@pytest.mark.parametrize("minor,threaded", [(13, False), (14, False), (14, True), (15, False), (15, True)])
def test_delta_group_eligibility(monkeypatch, lane, minor, threaded):
    from types import SimpleNamespace

    required = runpy.run_path(str(TOOL.with_name("run_release_tests.py")))["required"]
    monkeypatch.setitem(required.__globals__, "sys", SimpleNamespace(version_info=(3, minor)))
    monkeypatch.setitem(required.__globals__, "CORE", [DELTA_MODULE])
    _, groups = required(lane, threaded, "3.0.6")
    core = lane in {"fast", "core", "core-polars", "product", "oracle"}
    assert (f"tests/{DELTA_MODULE}::{PEP590}" in groups) == (core and minor >= 14)
    assert (f"tests/{DELTA_MODULE}::{FRAMES}" in groups) == (core and threaded and lane != "fast")


@pytest.mark.parametrize("lane", ["fast", "core", "core-polars"])
@pytest.mark.parametrize("missing", [PEP590, FRAMES])
def test_delta_group_cannot_be_replaced_by_another_pass(tmp_path, lane, missing):
    import sysconfig
    from rstimes_test_support.subproc import run_isolated_python

    tests = tmp_path / "tests"
    (tests / "delta").mkdir(parents=True)
    (tests / "pldt").mkdir()
    (tmp_path / "pytest.ini").write_text(
        "[pytest]\nmarkers =\n    core\n    pandas\n    heavy\n", encoding="utf-8"
    )
    misplaced = "@pytest.mark.pandas" if missing == PEP590 else ""
    skipped = '@pytest.mark.skip(reason="unavailable frames")' if missing == FRAMES else ""
    (tests / DELTA_MODULE).write_text(f"""
import pytest
pytestmark = pytest.mark.core

def test_other_delta_operation():
    assert sum([1, 2]) == 3

{misplaced}
def {PEP590}():
    assert len(()) == 0

@pytest.mark.heavy
{skipped}
def {FRAMES}():
    assert tuple(range(2)) == (0, 1)
""", encoding="utf-8")
    (tests / "test_free_threaded_contract.py").write_text(
        "import pytest, sys\npytestmark = pytest.mark.core\n"
        "def test_core_import_and_work_keep_unforced_gil_disabled():\n"
        "    assert isinstance(sys._is_gil_enabled(), bool)\n", encoding="utf-8"
    )
    (tests / "test_threaded_host_exports.py").write_text(
        "def test_export():\n    assert bytes([65]) == b'A'\n", encoding="utf-8"
    )
    command = """
from pathlib import Path
import runpy, sys
run = runpy.run_path(sys.argv[1])["run_tests"]
run.__globals__.update(ROOT=Path.cwd(), CORE=[sys.argv[2], "test_free_threaded_contract.py"])
sys.exit(run(["--lane", sys.argv[3], "--junitxml", "result.xml"]))
"""
    result = run_isolated_python(
        "-c", command, TOOL.with_name("run_release_tests.py"), DELTA_MODULE, lane, cwd=tmp_path
    )
    receipt = tmp_path / "result.receipt.json"
    threaded = bool(sysconfig.get_config_var("Py_GIL_DISABLED"))
    mandatory = sys.version_info >= (3, 14) if missing == PEP590 else threaded and lane != "fast"
    if mandatory:
        assert result.returncode != 0
        assert f"Missing required passes for tests/{DELTA_MODULE}::{missing}" in result.stderr
        assert not receipt.exists()
    else:
        assert result.returncode == 0, (result.stdout, result.stderr)
        assert json.loads(receipt.read_bytes())["modules"][f"tests/{DELTA_MODULE}"] > 0
