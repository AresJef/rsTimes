"""Constructor slot parity with the original PyO3 Configs class."""

import copy
import inspect
import pickle
import subprocess
import sys
import sysconfig

import numpy as np
import pytest
from dateutil.parser import parserinfo

from rstimes import Configs


@pytest.mark.parametrize("direct", [False, True])
@pytest.mark.parametrize(
    "args, kwargs, expected",
    [
        ((), {}, (True, False)),
        ((False,), {}, (False, False)),
        ((False, True), {}, (False, True)),
        ((True,), {"dayfirst": True}, (True, True)),
        ((), {"yearfirst": False, "dayfirst": True}, (False, True)),
        ((), {"dayfirst": True, "yearfirst": False}, (False, True)),
        ((np.bool_(False), np.bool_(True)), {}, (False, True)),
    ],
)
def test_constructor_flags(direct, args, kwargs, expected):
    cfg = Configs.__new__(Configs, *args, **kwargs) if direct else Configs(*args, **kwargs)
    assert (cfg.yearfirst, cfg.dayfirst) == expected
    assert cfg.month["jan"] == 1


@pytest.mark.parametrize("direct", [False, True])
@pytest.mark.parametrize(
    "args, kwargs, message",
    [
        ((1, 2, 3), {}, "Configs.__new__() takes from 0 to 2 positional arguments but 3 were given"),
        ((1,), {"yearfirst": True}, "Configs.__new__() got multiple values for argument 'yearfirst'"),
        ((True, False), {"dayfirst": True}, "Configs.__new__() got multiple values for argument 'dayfirst'"),
        ((1,), {"extra": False}, "Configs.__new__() got an unexpected keyword argument 'extra'"),
        ((), {"\ud800": False}, "Configs.__new__() got an unexpected keyword argument '���'"),
        ((1,), {}, "Configs(): yearfirst=1: must be a Python bool or NumPy bool scalar; pass True or False"),
        ((), {"dayfirst": None}, "Configs(): dayfirst=None: must be a Python bool or NumPy bool scalar; pass True or False"),
    ],
)
def test_constructor_errors(direct, args, kwargs, message):
    with pytest.raises(TypeError) as caught:
        if direct:
            Configs.__new__(Configs, *args, **kwargs)
        else:
            Configs(*args, **kwargs)
    assert type(caught.value) is TypeError
    assert str(caught.value) == message


def test_keyword_storage_after_dict_creation():
    class Keyword(str):
        armed = False

        def __hash__(self):
            if self.armed:
                raise AssertionError("constructor rehashed a keyword")
            return super().__hash__()

        def __eq__(self, other):
            raise AssertionError("constructor compared a keyword through Python")

    kwargs = {Keyword("dayfirst"): True, Keyword("yearfirst"): False}
    Keyword.armed = True
    cfg = Configs(**kwargs)
    assert not cfg.yearfirst and cfg.dayfirst


def test_repeated_init_ignores_even_invalid_constructor_arguments():
    cfg = Configs()
    cfg.add_month("harvest", 10)
    before = pickle.dumps(cfg)
    for args, kwargs in [
        ((), {}),
        ((False, True), {}),
        ((1, None, 3), {"yearfirst": True}),
        ((), {"unknown": object()}),
    ]:
        assert cfg.__init__(*args, **kwargs) is None
        assert Configs.__init__(cfg, *args, **kwargs) is None
        assert pickle.dumps(cfg) == before


def test_frozen_type_and_lifecycle():
    assert Configs.__flags__ & (1 << 8)  # Py_TPFLAGS_IMMUTABLETYPE
    with pytest.raises(TypeError):
        Configs.x = 1
    assert str(inspect.signature(Configs)) == "(yearfirst=True, dayfirst=False)"
    assert Configs.__module__ == "rstimes.parser"
    assert Configs.__doc__.startswith("Editable token vocabulary and date-order defaults")
    cfg = Configs.from_parserinfo(parserinfo(yearfirst=False, dayfirst=True))
    for clone in (copy.copy(cfg), copy.deepcopy(cfg), pickle.loads(pickle.dumps(cfg))):
        assert not clone.yearfirst and clone.dayfirst
        assert clone.add_month("harvest", 10)
        assert "harvest" not in cfg.month


@pytest.mark.skipif(not sysconfig.get_config_var("Py_GIL_DISABLED"), reason="free-threaded CPython")
def test_concurrent_construction_in_fresh_interpreter():
    subprocess.run(
        [sys.executable, "-I", "-B", "-c", """
import sys
assert not sys._is_gil_enabled()
from rstimes import Configs
assert not sys._is_gil_enabled()
import gc
import weakref
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

class Invalid:
    pass

start = Barrier(8)

def exercise(index):
    flag = bool(index % 2)
    invalid = Invalid()
    start.wait(timeout=30)
    for _ in range(1000):
        cfg = Configs(flag, not flag)
        assert cfg.yearfirst is flag and cfg.dayfirst is not flag
        cfg = Configs(dayfirst=flag, yearfirst=not flag)
        assert cfg.dayfirst is flag and cfg.yearfirst is not flag
        try:
            Configs(invalid)
        except TypeError as error:
            assert "yearfirst" in str(error)
        else:
            raise AssertionError("invalid argument accepted")
    return weakref.ref(invalid)

with ThreadPoolExecutor(max_workers=8) as pool:
    refs = list(pool.map(exercise, range(8)))
gc.collect()
assert all(ref() is None for ref in refs)
assert not sys._is_gil_enabled()
"""],
        check=True,
        timeout=90,
    )


def test_vectorcall_frames_in_fresh_interpreter():
    # A failed Rust slice precondition aborts the process even for length zero.
    # Exercise the public C API in isolation so pytest can report the failure.
    subprocess.run(
        [sys.executable, "-I", "-B", "-c", VECTORCALL_PROBE],
        check=True,
        timeout=30,
    )


VECTORCALL_PROBE = """
import ctypes
from rstimes import Configs

def check(cfg, expected):
    assert type(cfg) is Configs
    assert (cfg.yearfirst, cfg.dayfirst) == expected

defaults = (True, False)
reversed_flags = (False, True)
keywords = ("yearfirst", "dayfirst")
try:
    import _testcapi
except ImportError:
    # Some CPython distributions omit test modules. The ctypes probe below
    # covers every frame independently, including the explicit OFFSET flag.
    pass
else:
    call = _testcapi.pyobject_vectorcall
    check(call(Configs, None, None), defaults)
    check(call(Configs, None, ()), defaults)
    check(call(Configs, reversed_flags, keywords), reversed_flags)
    check(call(Configs, reversed_flags, ()), reversed_flags)

value = ctypes.py_object
array = ctypes.POINTER(value)
vectorcall = ctypes.pythonapi.PyObject_Vectorcall
vectorcall.argtypes = (value, array, ctypes.c_size_t, ctypes.c_void_p)
vectorcall.restype = value
empty = ()
check(vectorcall(Configs, None, 0, None), defaults)
check(vectorcall(Configs, None, 0, id(empty)), defaults)
args = (value * 2)(*reversed_flags)
check(vectorcall(Configs, args, 0, id(keywords)), reversed_flags)

# OFFSET requires a writable args[-1] which the callee must restore.
offset = 1 << (8 * ctypes.sizeof(ctypes.c_size_t) - 1)
sentinel = object()
frame = (value * 3)(sentinel, *reversed_flags)
args = ctypes.cast(ctypes.byref(frame, ctypes.sizeof(value)), array)
check(vectorcall(Configs, args, offset | 2, id(empty)), reversed_flags)
assert frame[0] is sentinel
"""
