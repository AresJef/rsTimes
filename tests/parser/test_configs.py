"""Configs namespace and state contracts against the frozen cyTimes reference."""
import copy
import pickle

import pytest
from rstimes.parser import Configs
from rstimes_test_support.parser_oracle import reference_configs

pytestmark = pytest.mark.oracle


NAMES = ('jump', 'pertain', 'utc', 'tzoffset', 'month', 'weekday', 'hms', 'ampm')
REFERENCE_NAMES = tuple("tz" if name == "tzoffset" else name for name in NAMES)


def snapshot(cfg):
    names = NAMES if isinstance(cfg, Configs) else REFERENCE_NAMES
    return cfg.yearfirst, cfg.dayfirst, tuple(getattr(cfg, n) for n in names)


@pytest.mark.parametrize('flags', [(True, False), (False, True), (True, True), (False, False)])
def test_defaults_and_repeated_initialization(flags):
    cfg, ref = Configs(*flags), reference_configs(*flags)
    assert snapshot(cfg) == snapshot(ref)
    assert cfg.order_hint() == ref.order_hint()
    original = snapshot(cfg)
    cfg.clear_settings()
    ref.clear_settings()
    cleared = snapshot(cfg)
    cfg.__init__(*flags)
    # Repeated initialization must leave the cleared vocabulary unchanged.
    assert snapshot(cfg) == snapshot(ref) == cleared
    cfg.reset_settings()
    ref.reset_settings()
    ref.add_month("haziran", 6)
    assert snapshot(cfg) == snapshot(ref) == original


@pytest.mark.parametrize('name,value', [('jump', None), ('pertain', None), ('utc', None), ('tzoffset', 3600), ('month', 12), ('weekday', 4), ('hms', 2), ('ampm', 1)])
def test_namespace_crud_and_case_variants(name, value):
    cfg, ref = Configs(), reference_configs()
    token = 'customword' if name == 'tzoffset' else 'custöm'
    reference_name = "tz" if name == "tzoffset" else name
    for obj, field in ((cfg, name), (ref, reference_name)):
        add = getattr(obj, 'add_' + field)
        if name == 'tzoffset':
            assert add(token, seconds=value)
        elif value is None:
            assert add(token)
        else:
            assert add(token, value)
    assert getattr(cfg, name) == getattr(ref, reference_name)
    assert snapshot(cfg) == snapshot(ref)
    for remove in (getattr(cfg, 'del_' + name), getattr(ref, 'remove_' + reference_name)):
        assert remove(token.upper())
        assert not remove(token)
    assert snapshot(cfg) == snapshot(ref)


def test_shallow_copy_edits_remain_independent():
    for cls in (Configs,):
        cfg = cls()
        other = copy.copy(cfg)
        cfg.add_month('custommonth', 2)
        assert 'custommonth' not in other.month
        cfg.set_month({'newmonth': 3})
        assert 'custommonth' not in other.month
        assert 'custommonth' not in cfg.month
        cfg.clear_settings()
        assert 'custommonth' not in other.month




def test_copy_deepcopy_and_pickle_keep_rules():
    cfg = Configs(False, True)
    cfg.add_month('custommonth', 1)
    for clone in (copy.deepcopy(cfg), pickle.loads(pickle.dumps(cfg))):
        assert snapshot(clone) == snapshot(cfg)
        cfg.add_month('later', 2)
        assert 'later' not in clone.month
        cfg.del_month('later')






@pytest.mark.parametrize('token', ['anotherword', 'a' * 65, 'école'])
def test_optimized_token_shapes_keep_python_case_variants(token):
    cfg, ref = Configs(), reference_configs()
    for obj in (cfg, ref):
        obj.add_jump(token)
    assert cfg.jump == ref.jump
    assert cfg.del_jump(token) == ref.remove_jump(token)


@pytest.mark.parametrize('name', NAMES)
def test_public_token_entry_reads_string_subclass_before_case_callbacks(name):
    # R06 explicitly replaces the old exact-str rejection contract. The
    # historical oracle retains its own interface; the answer here is builtin
    # stored text and the independently requested numeric code.
    calls = []
    class Token(str):
        def lower(self):
            calls.append('lower')
            return 'different'
    cfg = Configs()
    cfg.clear_settings()
    token = Token('custom')
    add = getattr(cfg, 'add_' + name)
    assert add(token, seconds=1) if name == 'tzoffset' else add(token) if name in NAMES[:3] else add(token, 1)
    expected = {'custom'} if name in NAMES[:3] else {'custom': 1}
    assert getattr(cfg, name) == expected
    assert getattr(cfg, 'del_' + name)(token)
    replacement = {token} if name in NAMES[:3] else {token: 1}
    assert getattr(cfg, 'set_' + name)(replacement)
    assert getattr(cfg, name) == expected
    assert calls == []




def test_failed_replace_keeps_existing_rules():
    cfg, ref = Configs(), reference_configs()
    for obj, replace in ((cfg, cfg.set_month), (ref, ref.replace_month)):
        before = snapshot(obj)
        with pytest.raises(ValueError):
            replace({'first': 1, 'invalid': 13})
        assert snapshot(obj) == before
