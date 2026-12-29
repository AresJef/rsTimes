"""Compare upstream and focused scan strings with the pinned parser oracle."""
import json
import pytest
from datetime import date, datetime
from pathlib import Path
from rstimes.parser import Configs, parse_str as parse
from rstimes_test_support.parser_oracle import expected_parse, load_cases, outcomes_equal, error_category

pytestmark = pytest.mark.oracle


reference = pytest.importorskip("cytimes.parser")

HERE = Path(__file__).resolve().parent
DATA = json.loads((HERE / "data" / "upstream_datetimes.json").read_text(encoding='utf-8'))
cases = load_cases()


@pytest.fixture(scope="module")
def configurations():
    """Give each implementation the upstream test's ten timezone aliases."""
    return cases.configured(reference.Configs), cases.configured(Configs)


@pytest.mark.parametrize("row", DATA["rows"], ids=[f"upstream-{i:03}" for i in range(len(DATA["rows"]))])
@pytest.mark.parametrize(
    "isoformat,ignoretz,configured", DATA["matrix"],
    ids=["iso-naive-config", "iso-aware-config", "general-naive-config",
         "general-aware-config", "iso-naive-default", "general-naive-default"],
)
def test_upstream_datetime_matches_approved_contract(row, isoformat, ignoretz, configured, configurations):
    """Require matching type, calendar fields, timezone details and fold."""
    original_cfg, rust_cfg = configurations
    kwargs = dict(default=date(1, 1, 1), yearfirst=False,
                  isoformat=isoformat, ignoretz=ignoretz)
    expected = cases.outcome(lambda: expected_parse(
        row[0], cfg=original_cfg if configured else None, **kwargs))
    actual = cases.outcome(lambda: parse(
        row[0], cfg=rust_cfg if configured else None, **kwargs))
    assert outcomes_equal(actual, expected), (row[0], kwargs, actual, expected)


DEFAULT = datetime(2001, 2, 3, 4, 5, 6, 7)

# ISO success, partial ISO continuations, and each generic handler share the
# exact same public call. Fixed dates avoid current-day and year-window drift.
INPUTS = [
    "2024-02-29", "20240229", "2024-060", "2024060", "2023-366",
    "2020-W53-7", "2021-W53-7", "2020W537", "2020W53-7", "2024-W05",
    "2024W05x", "2024/02/29", "2024.02.29", "2024-02-30",
    "2024-02-29T12:34:56", "20240229t123456", "2024-02-29 12:34:56.123456789",
    "2024-02-29T12:34:56,5Z", "2024-02-29T12:34:56+0530",
    "2024-02-29T12:34:56-05:30", "2024-02-29T12:34",
    "2024-02-29T12:34:56. UTC", "2024-02-29 12:34:56 PM",
    "2024-02-29 12:34:56Z Monday", "2024-02-29T12:34:56 xyz 99",
    "Feb 29 2024", "29-Feb-2024", "Feb-29-2024", "February, 2024",
    "Feb of 2024", "2024 W05-3", "2024 W53-7", "240229", "20240229123456",
    "2024-02-29 1234", "2024-02-29 123456.1234567", "12h04m05.5s",
    "12.5h", "12.5m", "12.5s", "12,5h", "12 AM", "12pm", "0 PM",
    "Feb 29 2024 12:34:56 UTC+3", "Feb 29 2024 12:34:56 GMT-0230",
    "Feb 29 2024 12:34:56 CET+03", "Feb 29 2024 12:34:56 +24:00",
    "\t\nFeb\t29  2024\r", "Feb\u00a029\u00a02024", "年月 Feb 29 2024",
    "𐐀 Feb 29 2024", "\ud800 Feb 29 2024", "Feb.29.2024", "a.1 Feb 29 2024",
]


def outcome(fn, text, isoformat, ignoretz, cfg=None):
    try:
        return ("value", fn(text, default=DEFAULT, isoformat=isoformat, ignoretz=ignoretz, cfg=cfg))
    except Exception as exc:
        # Public failure category and causal category are contractual. Native
        # arithmetic overflow deliberately replaces the oracle's wraparound.
        cause = exc.__cause__
        return ("error", error_category({"type": type(exc).__name__, "message": str(exc), "cause": {"type": type(cause).__name__, "message": str(cause)} if cause else None}, legacy=fn is expected_parse))


@pytest.mark.parametrize("text", INPUTS)
@pytest.mark.parametrize("isoformat", [False, True])
@pytest.mark.parametrize("ignoretz", [False, True])
def test_scan_matches_approved_behavior(text, isoformat, ignoretz):
    assert outcome(parse, text, isoformat, ignoretz) == outcome(expected_parse, text, isoformat, ignoretz)
