"""Atomic namespace updates and formatted code-point matching."""
from datetime import datetime
import pickle

from dateutil.parser import parserinfo
import pytest

from rstimes import Configs, Pydt
from rstimes._core import formatting
from rstimes.errors import ConfigError

pytestmark = pytest.mark.dateutil


def test_replace_checks_live_peers_after_index_callback():
    cfg = Configs()
    before = cfg.month
    calls = []

    class EditPeer:
        def __index__(self):
            calls.append(cfg.add_weekday("harvest", 2))
            return 10

    with pytest.raises(ConfigError, match="month conflicts with weekday"):
        cfg.set_month({"firstalias": 1, "harvest": EditPeer()})
    assert calls == [True]
    assert cfg.month == before
    assert cfg.weekday["harvest"] == 2
    assert cfg.add_month("firstalias", 1)


def test_pickle_loads_rejects_cross_table_conflict():
    class InvalidSnapshot:
        def __reduce__(self):
            restore, args, state = Configs().__reduce__()
            state[4][4]["harvest"] = 10
            state[4][5]["HARVEST"] = 2
            return restore, args, state

    payload = pickle.dumps(InvalidSnapshot())
    with pytest.raises(ConfigError, match="weekday conflicts with month"):
        pickle.loads(payload)


def test_parserinfo_conflict_precedes_later_callbacks():
    class Unreachable(list):
        def __iter__(self):
            raise AssertionError("conflict should stop import before HMS")

    info = parserinfo()
    info.MONTHS = ["harvest"]
    info.WEEKDAYS = ["HARVEST"]
    info.HMS = Unreachable()
    with pytest.raises(ConfigError, match="weekday conflicts with month"):
        Configs.from_parserinfo(info)


@pytest.mark.parametrize("code,word,invalid", [
    ("b", "Jan", "J\ud800an"),
    ("a", "Mon", "M\udfffon"),
    ("b", "i\u0307", "\u0130\ud800"),
    ("a", "i\u0307", "\u0130\udfff"),
])
def test_system_words_never_skip_surrogates(monkeypatch, code, word, invalid):
    templates = {"c": f"%{code} %d %Y"}
    words = {code: [(word, int(code == "b"))]}
    monkeypatch.setattr(formatting, "_locale_data", lambda current: (templates, words))
    formatting._with_locale.cache_clear()
    try:
        assert Pydt.strptime(f"{word} 01 2024", "%c") == datetime(2024, 1, 1)
        with pytest.raises(ValueError):
            Pydt.strptime(f"{invalid} 01 2024", "%c")
    finally:
        formatting._with_locale.cache_clear()


def test_formatted_whitespace_matches_python_in_format_and_input():
    expected = datetime(2024, 1, 1)
    for point in range(0x110000):
        char = chr(point)
        if char.isspace():
            assert Pydt.strptime(f"2024{char}01", "%Y %m") == expected
            assert Pydt.strptime("2024 01", f"%Y{char}%m") == expected
    for char in ("\0", "\x7f", "\u180e", "\u200b", "\ufeff"):
        with pytest.raises(ValueError):
            Pydt.strptime(f"2024{char}01", "%Y %m")
        with pytest.raises(ValueError):
            Pydt.strptime("2024 01", f"%Y{char}%m")
