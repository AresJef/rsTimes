"""Scalar scans must release their Configs borrow before Python callbacks."""
import pytest
import copy
from datetime import datetime, timedelta
from rstimes import Configs, errors, parse_str

pytestmark = pytest.mark.core


@pytest.mark.parametrize("region", [False, True])
@pytest.mark.parametrize("custom", [False, True])
def test_scalar_rules_release_before_callbacks(monkeypatch, region, custom):
    cfg = Configs()
    if region:
        cfg.add_tzone("America/New_York")
    if custom:
        cfg.add_month("harvest", 5)
    month = "harvest" if custom else "May"
    suffix = " America/New_York" if region else ""

    def construct(*args, **kwargs):
        cfg.add_month("after", 6)
        return datetime(*args, **kwargs)

    value = parse_str(f"7 {month} 2024{suffix}", cfg=cfg, ignoretz=False, dtclass=construct)
    assert value.replace(tzinfo=None) == datetime(2024, 5, 7)
    assert cfg.month["after"] == 6
    original = errors._preview

    def preview(value, *args):
        if value == "2024-02-31":
            cfg.add_month("later", 7)
        return original(value, *args)

    monkeypatch.setattr(errors, "_preview", preview)
    with pytest.raises(ValueError):
        parse_str("2024-02-31", cfg=cfg, strict=True)
    assert cfg.month["later"] == 7


@pytest.mark.parametrize("suffix", ["", " " * 10000, " 🕐", " \ud800"])
def test_prefix_tail_retains_character_indices(suffix):
    assert parse_str("2024-05-07 15:30" + suffix) == datetime(2024, 5, 7, 15, 30)


def test_regional_epoch_keeps_fraction_and_argument_order():
    from rstimes import parse, parse_to_epoch

    cfg = Configs()
    cfg.add_tzone("America/New_York")
    text = "2024-05-07 15:30:00.123456789 America/New_York"
    seconds = (datetime(2024, 5, 7, 19, 30) - datetime(1970, 1, 1)) // timedelta(seconds=1)
    assert parse_to_epoch(text, cfg=cfg, unit="ns", ignoretz=False) == seconds * 10**9 + 123456789
    with pytest.raises(TypeError, match="cfg"):
        parse(datetime(2024, 5, 7), cfg=object())
    with pytest.raises(TypeError, match="default"):
        parse_str("15:30", default=True, cfg=object())


@pytest.mark.parametrize("word", ["février", "二月", "فبراير", "𐐀𐐁", "ḀḂ"])
def test_configured_unicode_month_keeps_python_letter_semantics(word):
    assert word.isalpha()
    cfg = Configs()
    cfg.add_month(word, 2)
    assert parse_str("29 " + word + " 2024", cfg=cfg) == datetime(2024, 2, 29)


NAMES = ("jump", "pertain", "utc", "tzoffset", "month", "weekday", "hms", "ampm")


def assert_current_sizes(cfg):
    text = repr(cfg)
    for name in NAMES:
        assert f"{name}={len(getattr(cfg, name))}" in text
    return text


def test_summary_tracks_edits_and_independent_copies():
    cfg = Configs()
    assert_current_sizes(cfg)
    original = copy.copy(cfg)
    cfg.add_month("specialmonth", 2)
    cfg.add_jump("specialjump")
    assert_current_sizes(cfg)
    assert_current_sizes(original)
    assert len(cfg.month) == len(original.month) + 1
    assert len(cfg.jump) == len(original.jump) + 1


@pytest.mark.parametrize("yearfirst,dayfirst,order", [
    (True, True, "Y/D/M"), (True, False, "Y/M/D"),
    (False, True, "D/M/Y"), (False, False, "M/D/Y"),
])
def test_summary_uses_current_order_flags(yearfirst, dayfirst, order):
    cfg = Configs(yearfirst=yearfirst, dayfirst=dayfirst)
    text = assert_current_sizes(cfg)
    assert f"({order}: yearfirst={yearfirst} dayfirst={dayfirst}" in text


def test_summary_methods_cannot_be_replaced_on_the_immutable_config_type():
    with pytest.raises(TypeError, match="immutable"):
        setattr(Configs, "order_hint", lambda self: "USER-ORDER")
