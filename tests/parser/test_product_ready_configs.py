"""Canonical Configs state and public edits retain their separate value roles."""
import pytest

from rstimes import Configs, parse_str

pytestmark = pytest.mark.core


def state_with_month(mapping):
    namespaces = (set(), set(), set(), {}, mapping, {}, {}, {})
    return ("rstimes.Configs", 2, True, False, namespaces, set())


def test_canonical_restore_rejects_index_object_without_calling_it():
    calls = []

    class Number:
        def __index__(self):
            calls.append("index")
            return 2

    cfg = Configs()
    before = cfg.__reduce__()[2]
    with pytest.raises(TypeError, match="state.month"):
        cfg.__setstate__(state_with_month({"rolemonth": Number()}))
    assert calls == [] and cfg.__reduce__()[2] == before


def test_public_month_edit_still_calls_real_index_once():
    calls = []

    class Number:
        def __index__(self):
            calls.append("index")
            return 2

    cfg = Configs()
    before = cfg.__reduce__()[2]
    assert cfg.set_month({"rolemonth": Number()}) is True
    after = cfg.__reduce__()[2]
    assert before != after and after[4][4] == {"rolemonth": 2}
    assert calls == ["index"]
    assert parse_str("1 rolemonth 2024", cfg=cfg).month == 2


def test_each_namespace_finishes_before_later_namespace_errors():
    cfg = Configs()
    before = cfg.__reduce__()[2]
    state = list(state_with_month({"rolemonth": object()}))
    parts = list(state[4])
    parts[0] = {"bad word"}
    state[4] = tuple(parts)
    with pytest.raises(ValueError) as observed:
        cfg.__setstate__(tuple(state))
    assert not isinstance(observed.value, TypeError)
    assert cfg.__reduce__()[2] == before


def test_restored_namespace_is_independent_of_source_dictionary():
    source = {"rolemonth": 2}
    cfg = Configs()
    cfg.__setstate__(state_with_month(source))
    source["rolemonth"] = 3
    assert parse_str("1 rolemonth 2024", cfg=cfg).month == 2


def test_public_set_edit_preserves_real_iterator_error_once():
    calls = []
    marker = LookupError("business set iterator")

    class Tokens(set):
        def __iter__(self):
            calls.append("iter")
            raise marker

    cfg = Configs()
    before = cfg.__reduce__()[2]
    with pytest.raises(LookupError) as observed:
        cfg.set_jump(Tokens({"roleword"}))
    assert observed.value is marker and calls == ["iter"]
    assert cfg.__reduce__()[2] == before


@pytest.mark.parametrize("yield_first", [False, True])
def test_set_tzone_finishes_iteration_before_loading(monkeypatch, yield_first):
    import zoneinfo

    cfg = Configs()
    cfg.add_tzone("Asia/Shanghai")
    before = cfg.__reduce__()[2]
    failure = LookupError("iteration failed")
    iterations = []
    loads = []

    class Zones(set):
        def __iter__(self):
            iterations.append(1)
            if not yield_first:
                raise failure
            return self.partial()

        def partial(self):
            yield "Europe/Paris"
            raise failure

    monkeypatch.setattr(zoneinfo, "ZoneInfo", loads.append)
    with pytest.raises(LookupError) as caught:
        cfg.set_tzone(Zones({"Europe/Paris"}))
    assert caught.value is failure
    assert iterations == [1] and loads == []
    assert cfg.__reduce__()[2] == before


@pytest.mark.parametrize("method", ["add_tzone", "set_tzone"])
def test_invalid_zone_edit_is_atomic_before_lookup(monkeypatch, method):
    import zoneinfo
    from rstimes.errors import ConfigError

    cfg = Configs()
    cfg.add_tzone("Asia/Shanghai")
    before = cfg.__reduce__()[2]
    loads = []
    monkeypatch.setattr(zoneinfo, "ZoneInfo", loads.append)
    for key in ("x" * 10000, "Region/Bad?", "X/LPT².txt", "a" * 64 + "/" + "b" * 64,
                "語" * 21 + "xx", "\ud800"):
        with pytest.raises(ConfigError) as caught:
            getattr(cfg, method)(key if method == "add_tzone" else {key})
        assert len(str(caught.value)) < 1000
        if key == "\ud800":
            assert isinstance(caught.value.__cause__, UnicodeEncodeError)
            assert "key" in str(caught.value)
        else:
            assert caught.value.__cause__ is None
        assert loads == [] and cfg.__reduce__()[2] == before
