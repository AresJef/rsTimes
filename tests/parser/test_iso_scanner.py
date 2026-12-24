"""Shared scalar and worker scanner boundaries, checked against calendar values."""

from datetime import datetime, timedelta
from pathlib import Path
import zoneinfo

import polars as pl
from polars.plugins import register_plugin_function
import pytest

from rstimes import Configs, _native, parse, parse_str, parse_to_epoch

pytestmark = pytest.mark.polars


@pytest.mark.parametrize("isoformat", [True, False])
@pytest.mark.parametrize("text, month", [
    ("14\x85février\xa02024", 2),
    ("14 märz 2024", 3),
    ("² 14 février 2024", 2),
    pytest.param("14 février 2024 " + "é" * 8192, 2, id="long-latin1"),
])
def test_latin1_scan(text, month, isoformat):
    expected = datetime(2024, month, 14)
    assert parse_str(text, isoformat=isoformat) == expected
    assert parse(text, isoformat=isoformat, cfg=Configs()) == expected
    assert parse_to_epoch(text, "s", isoformat=isoformat) == (expected - datetime(1970, 1, 1)).days * 86400


@pytest.mark.parametrize("key, hours", [("UTC", 0), ("EST", -5), ("America/New_York", -5)])
def test_whole_region_key_and_truncated_latin1_input(key, hours):
    cfg = Configs()
    cfg.add_tzone(key)
    for suffix in [key, f"[{key}]"]:
        text = "14 février 2024" + " " * 8192 + suffix
        result = parse_str(text, cfg=cfg, ignoretz=False)
        assert result.replace(tzinfo=None) == datetime(2024, 2, 14)
        assert result.tzinfo.key == key
        assert result.utcoffset() == timedelta(hours=hours)


def test_conservative_region_summary(monkeypatch):
    def unavailable(key):
        raise zoneinfo.ZoneInfoNotFoundError(key)

    monkeypatch.setattr(zoneinfo, "ZoneInfo", unavailable)
    cfg = Configs()
    keys = {"Single", "Été", "Årea/North_West", "Z" * 70000}
    with pytest.warns(RuntimeWarning, match="unavailable"):
        cfg.__setstate__((*cfg.__reduce__()[2][:5], keys))
    for key in keys:
        text = f"2024-02-14 {key}"
        with pytest.raises(ValueError, match="unavailable"):
            parse_str(text, cfg=cfg, ignoretz=False)
        assert parse_str(text, cfg=cfg, ignoretz=True) == datetime(2024, 2, 14)
    with pytest.raises(ValueError, match="not registered"):
        parse_str("2024-02-14 Unknown/Region", cfg=cfg, ignoretz=False)


@pytest.mark.parametrize("isoformat", [True, False])
@pytest.mark.parametrize("year, week, day", [
    (1, 1, 1), (2020, 1, 1), (2020, 53, 7), (2021, 52, 7), (9999, 52, 5),
])
def test_iso_week_boundaries(year, week, day, isoformat):
    expected = datetime.fromisocalendar(year, week, day)
    for marker in "Ww":
        text = f"{year:04}-{marker}{week:02}-{day}"
        assert parse_str(text, strict=True, isoformat=isoformat) == expected


@pytest.mark.parametrize("isoformat", [True, False])
def test_week_and_offset_fallback(isoformat):
    with pytest.raises(ValueError, match="ISO week"):
        parse_str("2021-W53-1", strict=True, isoformat=isoformat)
    for sign, direction in [("+", 1), ("-", -1)]:
        text = f"1970-01-01 00:00:00{sign}01:30"
        assert parse_to_epoch(text, "s", isoformat=isoformat) == -direction * 5400


def test_custom_jump_and_month_overlap():
    cfg = Configs()
    cfg.add_jump("harvest")
    cfg.add_month("harvest", 10)
    assert parse("14 harvest 2024", cfg=cfg) == datetime(2024, 10, 14)
    assert parse("12:34", default="14 harvest 2024", cfg=cfg) == datetime(2024, 10, 14, 12, 34)


def test_worker_ambiguous_word_prefers_month_over_weekday_and_utc():
    # Configs rejects non-jump overlaps, but independent plugin tables allow them.
    prepared = _native._pldt_prepare_text(cfg=Configs()).plugin_kwargs()
    tables = prepared["rules"]["tables"]
    key = list(map(ord, "harvest"))
    tables[2] = [(key, 1)]
    tables[4] = [(key, 10)]
    tables[5] = [(key, 1)]
    expr = register_plugin_function(
        plugin_path=Path(_native.__file__), function_name="pldt_parse",
        args=[pl.col("text")], kwargs={"version": 1, "unit": "us", "prepared": prepared},
        is_elementwise=True,
    )
    frame = pl.DataFrame({"text": ["14 harvest 2024", None]})
    plan = frame.lazy().select(expr)
    assert plan.collect_schema()["text"] == pl.Datetime("us")
    for result in (frame.select(expr), plan.collect()):
        assert result.columns == ["text"]
        assert result["text"].dtype == pl.Datetime("us")
        assert result["text"].to_list() == [datetime(2024, 10, 14), None]


@pytest.mark.parametrize("suffix, time", [("", (0, 0, 0)), ("1234", (12, 34, 0)), ("123456", (12, 34, 56))])
def test_compact_fields(suffix, time):
    assert parse_str("20240229" + suffix) == datetime(2024, 2, 29, *time)


def test_compact_length_and_numeric_overflow_are_distinct():
    for text in ("202402291234567", "9223372036854775807"):
        with pytest.raises(ValueError, match="Unsupported compact calendar length"):
            parse_str(text)
    for text in ("9223372036854775808", "9" * 20, "9" * 70000):
        with pytest.raises(OverflowError, match="integer overflow parsing numeric token"):
            parse_str(text)
    with pytest.raises(ValueError, match="month"):
        parse_str("20241301", strict=True)


def test_validation_order_and_numeric_defaults():
    bad = object()
    with pytest.raises(TypeError, match="dtstr"):
        parse_str(bad, default=True, cfg=bad)
    with pytest.raises(TypeError, match="boolean"):
        parse_str("12:34", default=True, cfg=bad)
    with pytest.raises(TypeError, match="cfg"):
        parse_str("12:34", default=-1, cfg=bad)
    with pytest.raises(TypeError, match="cfg"):
        parse(bad, default=True, cfg=bad)
    for entry in (parse, parse_str):
        assert entry("12:34", default=-1) == datetime(1969, 12, 31, 12, 34)
        assert entry("12:34", default=-0.25) == datetime(1969, 12, 31, 12, 34)
        assert entry("12:34", default=86400) == datetime(1970, 1, 2, 12, 34)
        with pytest.raises(TypeError, match="boolean"):
            entry("12:34", default=False)
        with pytest.raises(OverflowError, match="numeric epoch is too large"):
            entry("12:34", default=2**126)
