"""Scalar scans must release their Configs borrow before Python callbacks."""

from datetime import datetime, timedelta

import pytest

from rstimes import Configs, errors, parse_str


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
