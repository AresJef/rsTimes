"""Inline lexical boundaries, live vocabulary edits and detached plugin rules."""

import copy
import sysconfig
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Barrier, Event

import polars as pl
import pytest
from polars.plugins import register_plugin_function

from rstimes import Configs, Pldt, Pydt, _native, parse_str

pytestmark = pytest.mark.polars


@pytest.mark.parametrize("count", [32, 33])
def test_token_boundary(count):
    # Five tokens in the date and one distinct punctuation token per '!'.
    text = "!" * (count - 5) + "7 May 2024"
    assert parse_str(text) == datetime(2024, 5, 7)
    assert Pldt.parse([text, "8 Jun 2025"]).to_list() == [
        datetime(2024, 5, 7), datetime(2025, 6, 8)
    ]


@pytest.mark.parametrize("count", [64, 65])
def test_normalized_codepoint_boundary(count):
    word = "é" * (count - len("7  2024"))
    cfg = Configs()
    cfg.add_month(word, 10)
    text = f"7 {word} 2024"
    assert len(text) == count
    assert parse_str(text, cfg=cfg) == datetime(2024, 10, 7)


def test_wide_fraction_followed_by_ampm_and_reused_short_row():
    text = "Feb 29 2024 01:34:56.123456789" + "8" * 65536 + " PM"
    assert parse_str(text) == datetime(2024, 2, 29, 13, 34, 56, 123456)
    rows = [text, "1 Jan 1970", None, "2 Jan 1970"]
    expected = [1709213696123456789, 0, None, 86400000000000]
    assert Pldt.parse(rows, unit="ns").to_physical().to_list() == expected
    frame = pl.DataFrame({"text": rows})
    expr = pl.col("text").pldt.parse(unit="ns")
    plan = frame.lazy().select(expr)
    assert plan.collect_schema()["text"] == pl.Datetime("ns")
    for result in (frame.select(expr), plan.collect(), plan.collect(engine="streaming")):
        assert result["text"].to_physical().to_list() == expected


@pytest.mark.parametrize("text,month", [
    ("14 août 2026", 8), ("14 février 2026", 2), ("14 März 2026", 3),
    ("14 Oktober 2026", 10), ("2026年10月14日", 10),
    ("14\xa0août\xa02026", 8), ("14\x85août\x852026", 8),
])
def test_multilingual_and_latin1(text, month):
    expected = datetime(2026, month, 14)
    assert parse_str(text) == expected
    assert Pldt.parse([text]).to_list() == [expected]


def test_alias_deletion_reset_and_recovery():
    cfg = Configs()
    cfg.add_month("harvest", 10)
    assert parse_str("14 harvest 2026", cfg=cfg) == datetime(2026, 10, 14)
    cfg.del_month("harvest")
    with pytest.raises(ValueError):
        parse_str("14 harvest 2026", cfg=cfg, strict=True)
    assert parse_str("14 Oct 2026", cfg=cfg) == datetime(2026, 10, 14)
    cfg.clear_settings()
    with pytest.raises(ValueError):
        parse_str("14 Oct 2026", cfg=cfg, strict=True)
    cfg.reset_settings()
    assert parse_str("14 Oct 2026", cfg=cfg) == datetime(2026, 10, 14)


@pytest.mark.parametrize("table,key,code,text,expected", [
    ("jump", "!", None, "7!pm", datetime(2024, 1, 1, 19)),
    ("pertain", "x", None, "May x 24", datetime(2024, 5, 1)),
    ("utc", "x", None, "2024-01-02 12:00 x", datetime(2024, 1, 2, 12, tzinfo=timezone.utc)),
    ("tzoffset", "x", 3600, "2024-01-02 12:00 x", datetime(2024, 1, 2, 11, tzinfo=timezone.utc)),
    ("month", "x", 10, "14 x 2024", datetime(2024, 10, 14)),
    ("weekday", "x", 1, "x", datetime(2024, 1, 2)),
    ("hms", "x", 0, "7x", datetime(2024, 1, 1, 7)),
    ("ampm", "x", 1, "7:00 x", datetime(2024, 1, 1, 19)),
])
def test_each_live_owner_replaced_and_restored(table, key, code, text, expected):
    cfg = Configs()
    cfg.add_month("harvest", 10)  # Warm a non-default fused index.
    original = getattr(cfg, table)

    def read():
        try:
            return parse_str(text, cfg=cfg, default=datetime(2024, 1, 1), ignoretz=False)
        except ValueError:
            if table != "weekday":
                raise
            return None

    before = read()
    assert before != expected
    if table == "tzoffset":
        cfg.add_tzoffset(key, seconds=code)
    elif code is None:
        getattr(cfg, "add_" + table)(key)
    else:
        getattr(cfg, "add_" + table)(key, code)
    assert read() == expected
    changed = getattr(cfg, table)
    getattr(cfg, "del_" + table)(key)
    assert read() == before
    setter = getattr(cfg, "set_" + table)
    setter(changed)
    assert read() == expected
    setter(original)
    assert read() == before


def test_digit_suffix_unknown_region_and_independent_formatted_prefix():
    cfg = Configs()
    text = "2024-01-02 12:00 Etc/GMT-8"
    fmt = "%Y-%m-%d %H:%M %Z"
    for zone in ("Etc/GMT-8", "Unknown/Region8"):
        with pytest.raises(ValueError, match="not registered"):
            parse_str("2024-01-02 12:00 " + zone, cfg=cfg, ignoretz=False)
    cfg.add_tzone("Etc/GMT-8")
    assert parse_str(text, cfg=cfg, ignoretz=False).utcoffset() == timedelta(hours=8)
    assert Pydt.strptime(text, fmt, cfg=cfg).utcoffset() == timedelta(hours=8)
    cfg.add_month("harvest", 10)
    assert Pydt.strptime(text, fmt, cfg=cfg).utcoffset() == timedelta(hours=8)
    cfg.del_tzone("Etc/GMT-8")
    with pytest.raises(ValueError, match="not registered"):
        parse_str(text, cfg=cfg, ignoretz=False)
    with pytest.raises(ValueError):
        Pydt.strptime(text, fmt, cfg=cfg)
    cfg.set_tzone({"Asia/Shanghai"})
    assert Pydt.strptime(text.replace("Etc/GMT-8", "Asia/Shanghai"), fmt, cfg=cfg).utcoffset() == timedelta(hours=8)
    assert parse_str("2024-01-02 12:00 LCL", cfg=cfg, ignoretz=False) == datetime(2024, 1, 2, 12)


@pytest.mark.parametrize("jump,hour,day", [(0, 0, 7), (1, 19, 1)])
def test_independent_plugin_kwargs_jump_value_and_overlap(jump, hour, day):
    prepared = _native._pldt_prepare_text(cfg=Configs(), default=datetime(2024, 1, 1)).plugin_kwargs()
    tables = prepared["rules"]["tables"]
    tables[0] = [([ord("!")], jump), ([32], 1)]
    tables[4] = [([ord("x")], 10)]
    tables[5] = [([ord("x")], 1)]
    expr = register_plugin_function(
        plugin_path=Path(_native.__file__), function_name="pldt_parse",
        args=[pl.col("text")], kwargs={"version": 1, "unit": "us", "prepared": prepared},
        is_elementwise=True,
    )
    frame = pl.DataFrame({"text": ["7!pm", "14 x 2024", None]})
    plan = frame.lazy().select(expr)
    assert plan.collect_schema()["text"] == pl.Datetime("us")
    for result in (frame.select(expr), plan.collect()):
        assert result["text"].to_list() == [datetime(2024, 1, day, hour), datetime(2024, 10, 14), None]


def test_simultaneous_cold_reads_and_copy_on_write():
    shared = Configs()
    shared.add_month("harvest", 10)
    gate = Barrier(4)

    def worker(index):
        gate.wait(timeout=30)
        for _ in range(40):
            assert parse_str("14 harvest 2026", cfg=shared) == datetime(2026, 10, 14)
        local = copy.copy(shared)
        gate.wait(timeout=30)
        for month in (index + 1, index + 5, 11):
            local.add_month("harvest", month)
            assert parse_str("14 harvest 2026", cfg=local) == datetime(2026, month, 14)
            assert parse_str("14 harvest 2026", cfg=shared) == datetime(2026, 10, 14)

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(worker, range(4)))


def test_hot_display_properties_during_same_instance_edit():
    cfg = Configs()
    names = ("jump", "pertain", "utc", "tzoffset", "month", "weekday", "hms", "ampm")
    before = {name: getattr(cfg, name) for name in names}
    entered, release = Event(), Event()

    class MonthIndex:
        def __index__(self):
            entered.set()
            assert release.wait(10)
            return 10

    with ThreadPoolExecutor(max_workers=1) as pool:
        writer = pool.submit(cfg.set_month, {"harvest": MonthIndex()})
        try:
            assert entered.wait(10)
            for name in names:
                if sysconfig.get_config_var("Py_GIL_DISABLED"):
                    with pytest.raises(RuntimeError, match="concurrent business editing/reading"):
                        getattr(cfg, name)
                else:
                    assert getattr(cfg, name) == before[name]
        finally:
            release.set()
        assert writer.result(timeout=10) is True

    assert {name: getattr(cfg, name) for name in names} == {
        **before, "month": {"harvest": 10}
    }
