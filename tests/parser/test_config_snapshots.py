"""Rule bindings, parserinfo collection order and lazy configuration state."""

import copy
import pickle
import sysconfig
import zoneinfo
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from threading import Barrier, Event

import polars as pl
import pytest
from dateutil.parser import parserinfo

from rstimes import Configs, Pldt, _native, parse_str

pytestmark = [pytest.mark.polars, pytest.mark.dateutil]


def imported(**changes):
    info = parserinfo()
    vars(info).update(changes)
    return Configs.from_parserinfo(info)


def test_exact_duplicates_keep_first_position_and_last_row():
    class Word(str):
        def __hash__(self):
            raise AssertionError("virtual hash")

        def lower(self):
            raise AssertionError("virtual lower")

    cfg = imported(MONTHS=[Word("Crop"), (), "grain", Word("Crop")])
    assert list(cfg.month.items()) == [("crop", 4), ("grain", 3)]
    # Crop stays before CROP, so CROP wins when both become "crop".
    assert imported(MONTHS=["Crop", "CROP", Word("Crop")]).month == {"crop": 2}
    assert imported(JUMP=[Word("Skip"), "Skip"]).jump == {"skip"}
    with pytest.raises(ValueError, match="STRASSE.*conflicting values"):
        imported(MONTHS=["Straße", "STRASSE", Word("Straße")])


@pytest.mark.parametrize("mapping_type", [dict, type("Offsets", (dict,), {})])
def test_offset_duplicate_skips_overwritten_index(mapping_type):
    class Key(str):
        def __hash__(self):
            if frozen:
                raise AssertionError("hash during import")
            return self.code

    class Overwritten:
        def __index__(self):
            raise AssertionError("overwritten value converted")

    frozen = False
    first, second = Key("QZT"), Key("QZT")
    first.code, second.code = 1, 2
    source = mapping_type({first: Overwritten(), "QTT": 3, second: 3600})
    frozen = True
    assert list(imported(TZOFFSET=source).tzoffset.items()) == [("qzt", 3600), ("qtt", 3)]


def test_unhashable_stops_collection_at_insertion():
    consumed = []

    def row():
        yield []
        consumed.append(True)

    with pytest.raises(TypeError, match=r"info\.MONTHS"):
        imported(MONTHS=[row()])
    assert consumed == []


def test_hashable_invalid_token_waits_for_collection():
    failure = LookupError("late iterator failure")

    def row():
        yield 42
        raise failure

    with pytest.raises(LookupError) as caught:
        imported(MONTHS=[row()])
    assert caught.value is failure
    with pytest.raises(TypeError, match="token for month must be a str"):
        imported(MONTHS=[(42, ""), iter(())])
    with pytest.raises(ValueError, match="empty string"):
        imported(MONTHS=[("", 42)])


def test_empty_zone_deletion_still_validates():
    cfg = Configs()
    with pytest.raises(TypeError):
        cfg.del_tzone(1)
    assert cfg.del_tzone("NOPE") is False
    assert cfg.tzone == set()


def test_unavailable_single_segment_regions_survive_summary_and_deletion(monkeypatch):
    def missing(key):
        raise zoneinfo.ZoneInfoNotFoundError(key)

    monkeypatch.setattr(zoneinfo, "ZoneInfo", missing)
    cfg = Configs()
    keys = {"A", "~edge", "étoile", "語" * 70000, "remove"}
    state = (*cfg.__reduce__()[2][:5], keys)
    with pytest.warns(RuntimeWarning, match="unavailable"):
        cfg.__setstate__(state)
    frozen = copy.copy(cfg)
    assert cfg.del_tzone("remove")
    assert frozen.tzone == keys
    for key in keys - {"remove"}:
        with pytest.raises(ValueError, match="unavailable"):
            parse_str(f"2024-01-02 {key}", cfg=cfg, ignoretz=False)


def tables(cfg):
    return _native._pldt_prepare_text(cfg=cfg).plugin_kwargs()["rules"]["tables"]


NAMES = ("jump", "pertain", "utc", "tzoffset", "month", "weekday", "hms", "ampm")


@pytest.mark.parametrize("slot,name", list(enumerate(NAMES)))
def test_default_and_empty_bindings(slot, name):
    cfg = Configs()
    assert tables(cfg) == [None] * 8
    default = getattr(cfg, name)
    assert getattr(pickle.loads(pickle.dumps(cfg)), name) == default
    setter = getattr(cfg, "set_" + name)
    setter(set() if slot < 3 else {})
    assert tables(cfg)[slot] == []
    restored = pickle.loads(pickle.dumps(cfg))
    assert tables(restored)[slot] == []
    setter(default)
    assert tables(cfg)[slot] is not None
    setter()
    assert tables(cfg) == [None] * 8


def test_masked_default_month_and_frozen_expression():
    cfg = Configs()
    cfg.set_month({})
    cfg.set_weekday({"May": 1})
    default = datetime(2024, 1, 1)
    assert parse_str("May", default=default, cfg=cfg) == datetime(2024, 1, 2)
    assert Pldt.parse(["May"], cfg=cfg, default=default).to_list() == [datetime(2024, 1, 2)]
    frame = pl.DataFrame({"text": ["May", None]})
    expr = pl.col("text").pldt.parse(cfg=cfg, default=default, unit="us")
    cfg.reset_settings()
    plan = frame.lazy().select(expr)
    assert plan.collect_schema() == pl.Schema({"text": pl.Datetime("us")})
    for result in (frame.select(expr), plan.collect(), plan.collect(engine="streaming")):
        assert result.columns == ["text"]
        assert result["text"].dtype == pl.Datetime("us")
        assert result["text"].to_list() == [datetime(2024, 1, 2), None]


@pytest.mark.skipif(not sysconfig.get_config_var("Py_GIL_DISABLED"), reason="free threading")
def test_cold_reads_first_reset_and_overlapping_edit():
    cfg = Configs()
    gate = Barrier(4)

    def reader(_):
        gate.wait(timeout=15)
        for _ in range(30):
            assert parse_str("7 May 2024", cfg=cfg) == datetime(2024, 5, 7)

    entered, release = Event(), Event()

    class Index:
        def __index__(self):
            entered.set()
            assert release.wait(15)
            return 8

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(reader, range(4)))
        assert cfg.reset_settings()
        independent = copy.copy(cfg)
        writer = pool.submit(cfg.add_month, "crop", Index())
        try:
            assert entered.wait(15)
            with pytest.raises(RuntimeError, match="concurrent business"):
                parse_str("7 May 2024", cfg=cfg)
            with pytest.raises(RuntimeError, match="concurrent business"):
                cfg.reset_settings()
            with pytest.raises(RuntimeError, match="concurrent business"):
                cfg.del_tzone(1)
            assert independent.reset_settings()
        finally:
            release.set()
        assert writer.result(timeout=15)
    assert cfg.month["crop"] == 8
