"""Delta's immutable type must expose direct methods and numeric slots together."""
import ctypes
import operator
import sys
import sysconfig
import weakref
from datetime import timedelta
from types import MethodDescriptorType

import pytest

from rstimes import Delta
from rstimes_test_support.subproc import run_isolated_python

pytestmark = pytest.mark.core


def test_delta_class_is_frozen():
    assert Delta.__flags__ & 256  # Py_TPFLAGS_IMMUTABLETYPE
    with pytest.raises(TypeError):
        setattr(Delta, "__add__", None)
    with pytest.raises(TypeError):
        delattr(Delta, "__sub__")


@pytest.mark.parametrize(
    ("name", "days"),
    [("__add__", 9), ("__radd__", 9), ("__sub__", -5), ("__rsub__", 5)],
)
def test_direct_methods_check_receivers_and_positional_arity(name, days):
    method = vars(Delta)[name]
    assert type(method) is MethodDescriptorType
    assert method.__objclass__ is Delta
    assert method is getattr(Delta, name)
    assert method.__doc__
    value = Delta(days=2)
    duration = timedelta(days=7)
    assert method(value, duration) == Delta(days=days)
    assert method(value, object()) is NotImplemented
    with pytest.raises(TypeError):
        method(object(), duration)
    with pytest.raises(TypeError):
        method(value)
    with pytest.raises(TypeError):
        method(value, duration, duration)
    with pytest.raises(TypeError):
        method(value, other=duration)


@pytest.mark.parametrize(
    ("operation", "direct", "reflected", "days"),
    [(operator.add, "__add__", "__radd__", 9), (operator.sub, "__sub__", "__rsub__", -5)],
)
def test_numeric_slots_preserve_subclass_reflection(operation, direct, reflected, days):
    left = Delta(days=2)
    right = Delta(days=7)
    expected = Delta(days=days)
    assert operation(left, right) == expected
    assert getattr(right, reflected)(left) is NotImplemented

    class Child(Delta):
        pass

    child = Child(days=7)
    assert operation(left, child) == expected
    sentinel = object()
    setattr(Child, reflected, lambda self, other: sentinel)
    assert operation(left, child) is sentinel
    assert getattr(left, direct)(child) == expected
    delattr(Child, reflected)
    assert operation(left, child) == expected


def test_frozen_constructor_slots():
    get_slot = ctypes.pythonapi.PyType_GetSlot
    get_slot.argtypes = (ctypes.py_object, ctypes.c_int)
    get_slot.restype = ctypes.c_void_p
    vectorcall = ctypes.pythonapi.PyVectorcall_Function
    vectorcall.argtypes = (ctypes.py_object,)
    vectorcall.restype = ctypes.c_void_p
    assert get_slot(Delta, 60)  # Py_tp_init
    assert bool(vectorcall(Delta)) == (sys.version_info >= (3, 14))
    value = Delta.__new__(Delta, days=2)
    original = hash(value)
    assert not callable(value)
    assert Delta.__init__(value, days=None) is None
    assert value.days == 2 and hash(value) == original


def test_subtype_construction_dispatch():
    events = []

    class InitOnly(Delta):
        def __init__(self, **kwargs):
            events.append(("init", kwargs))

    class CustomNew(InitOnly):
        def __new__(cls, **kwargs):
            events.append(("new", kwargs))
            return super().__new__(cls, **kwargs)

    sentinel = object()

    class Foreign(InitOnly):
        def __new__(cls, **kwargs):
            events.append(("foreign", kwargs))
            return sentinel

    assert InitOnly(days=2).days == 2
    assert CustomNew(days=3).days == 3
    assert Foreign(days=4) is sentinel
    expected = [
        ("init", {"days": 2}),
        ("new", {"days": 3}),
        ("init", {"days": 3}),
        ("foreign", {"days": 4}),
    ]
    assert events == expected

    if sys.version_info >= (3, 14):
        # CPython need not inherit the slot. Exercise its defensive delegation
        # directly with each legal subtype and a live one-key argument frame.
        vector = ctypes.pythonapi.PyVectorcall_Function
        vector.argtypes = (ctypes.py_object,)
        vector.restype = ctypes.c_void_p
        call = ctypes.PYFUNCTYPE(
            ctypes.py_object, ctypes.py_object, ctypes.POINTER(ctypes.py_object),
            ctypes.c_size_t, ctypes.py_object,
        )(vector(Delta))

        def invoke(cls, days):
            frame = (ctypes.py_object * 1)(days)
            return call(cls, frame, 0, ("days",))

        events.clear()
        assert invoke(InitOnly, 2).days == 2
        assert invoke(CustomNew, 3).days == 3
        assert invoke(Foreign, 4) is sentinel
        assert events == expected


@pytest.mark.parametrize("construct", [Delta, lambda *a, **kw: Delta.__new__(Delta, *a, **kw)])
def test_constructor_frame_order_and_reentry(construct):
    calls = []

    class Index:
        def __init__(self, number):
            self.number = number

        def __index__(self):
            calls.append(self.number)
            assert Delta(1, days=self.number).days == self.number
            return self.number

    class Key(str):
        def __str__(self):
            raise AssertionError("unexpected keyword conversion")

    assert construct() == Delta()
    assert construct(1, **{Key("days"): 3}) == Delta(years=1, days=3)
    with pytest.raises(TypeError, match="at most 19"):
        construct(*([0] * 20), bad=1)
    with pytest.raises(TypeError, match="multiple values"):
        construct(Index(1), years=1)
    assert not calls
    result = construct(**{"nanosecond": Index(3), "days": Index(2), "years": Index(1)})
    assert (result.years, result.days, result.nanosecond) == (1, 2, 3)
    assert calls == [1, 2, 3]
    with pytest.raises(TypeError, match="unexpected keyword"):
        construct(**{Key("days\0"): 1})
    with pytest.raises(TypeError, match="unexpected keyword"):
        construct(**{Key("days\ud800"): 1})
    with pytest.raises(ValueError):
        construct(b"rstDlt\0\x02")


@pytest.mark.skipif(sys.version_info < (3, 14), reason="Delta vectorcall requires CPython 3.14+")
def test_pep590_empty_names_and_offset():
    call = ctypes.pythonapi.PyObject_Vectorcall
    call.argtypes = (ctypes.py_object, ctypes.POINTER(ctypes.py_object), ctypes.c_size_t, ctypes.py_object)
    call.restype = ctypes.py_object
    assert call(Delta, None, 0, ()) == Delta()
    sentinel = object()
    frame = (ctypes.py_object * 3)(sentinel, 2, 3)
    args = ctypes.cast(ctypes.byref(frame, ctypes.sizeof(ctypes.py_object)), ctypes.POINTER(ctypes.py_object))
    offset = 1 << (ctypes.sizeof(ctypes.c_size_t) * 8 - 1)
    assert call(Delta, args, offset | 1, ("days",)) == Delta(years=2, days=3)
    assert frame[0] is sentinel

    class Child(Delta):
        pass

    for nargs in (2, offset | 2):
        assert call(Delta, args, nargs, ()) == Delta(years=2, quarters=3)
        assert frame[0] is sentinel
        child = call(Child, args, nargs, ())
        assert type(child) is Child and child == Delta(years=2, quarters=3)
        assert frame[0] is sentinel
        reference = weakref.ref(child)
        del child
        assert reference() is None


@pytest.mark.heavy
@pytest.mark.free_threaded
@pytest.mark.skipif(not bool(sysconfig.get_config_var("Py_GIL_DISABLED")),
                    reason="concurrent constructor frames require a free-threaded ABI")
def test_concurrent_constructor_frames():
    from concurrent.futures import ThreadPoolExecutor

    assert not sys._is_gil_enabled()

    def exercise(seed):
        for number in range(seed, seed + 1000):
            value = Delta(number, days=-number, nanosecond=seed)
            assert (value.years, value.days, value.nanosecond) == (number, -number, seed)
            assert hash(value) == hash(Delta.__new__(Delta, number, days=-number, nanosecond=seed))

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(exercise, range(8)))
    assert not sys._is_gil_enabled()


def test_unary_slots_and_maximum_width_repr():
    class Child(Delta):
        pass

    value = Child(months=-1, days=-1)
    for operation in (operator.neg, abs):
        result = operation(value)
        assert type(result) is Delta
        assert result == Delta(months=1, days=1)
        with pytest.raises(OverflowError):
            operation(Delta(days=-(2**63)))

    widest = Delta(
        years=-(2**63), months=11, days=-(2**63), hours=23, minutes=59,
        seconds=59, microseconds=999999, nanoseconds=999, year=9999, month=12,
        day=31, weekday=6, hour=23, minute=59, second=59, microsecond=999999,
        nanosecond=999,
    )
    assert repr(widest) == (
        "<'Delta' (years=-9223372036854775808, months=11, days=-9223372036854775808, "
        "hours=23, minutes=59, seconds=59, microseconds=999999, nanoseconds=999, "
        "year=9999, month=12, day=31, weekday=SU, hour=23, minute=59, second=59, "
        "microsecond=999999, nanosecond=999)>"
    )


def test_builtin_direct_add_does_not_prepare_numpy_or_dateutil():
    script = """
import sys
from datetime import date, datetime, timedelta
from rstimes import Delta

# Package initialization may already have loaded NumPy. Block a fresh
# lookup of its scalar API while the native scalar cache is still cold.
sys.modules["numpy._core._multiarray_umath"] = None
d = Delta(days=1)
assert d.__add__(date(2024, 1, 1)) == date(2024, 1, 2)
assert d.__add__(datetime(2024, 1, 1)) == datetime(2024, 1, 2)
assert d.__add__(timedelta(days=1)) == Delta(days=2)
assert "dateutil" not in sys.modules and "dateutil.relativedelta" not in sys.modules
"""
    run_isolated_python("-c", script, check=True)


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("d + x", "Delta(days=1, nanoseconds=2)"),
        ("d - x", "Delta(days=1, nanoseconds=-2)"),
        ("x + d", "Delta(days=1, nanoseconds=2)"),
        ("x - d", "Delta(days=-1, nanoseconds=2)"),
        ("d.__add__(x)", "Delta(days=1, nanoseconds=2)"),
        ("d.__sub__(x)", "Delta(days=1, nanoseconds=-2)"),
        ("d.__radd__(x)", "Delta(days=1, nanoseconds=2)"),
        ("d.__rsub__(x)", "Delta(days=-1, nanoseconds=2)"),
        ("Child() + x", "Delta(nanoseconds=2)"),
        ("Child() - x", "Delta(nanoseconds=-2)"),
        ("x + Child()", "Delta(nanoseconds=2)"),
        ("x - Child()", "Delta(nanoseconds=2)"),
        ("d + t", "datetime(2024, 1, 2)"),
        ("t + d", "date(2024, 1, 2)"),
        ("d.__add__(t)", "datetime(2024, 1, 2)"),
        ("d.__sub__(t)", "NotImplemented"),
        ("d.__sub__(np.datetime64('NaT', 'D'))", "NotImplemented"),
        ("d.__radd__(t)", "datetime(2024, 1, 2)"),
        ("d.__rsub__(t)", "datetime(2023, 12, 31)"),
        ("Child() + t", "datetime(2024, 1, 1)"),
        ("t + Child()", "datetime(2024, 1, 1)"),
        ("t - Child()", "datetime(2024, 1, 1)"),
        ("t - d", "date(2023, 12, 31)"),
    ],
)
def test_numpy_arithmetic_leaves_dateutil_unloaded(expression, expected):
    # Each operation must be the first one to populate the native type caches.
    script = f"""
import sys
from datetime import date, datetime

import numpy as np
from rstimes import Delta

class Child(Delta):
    pass

d = Delta(days=1)
x = np.timedelta64(2, "ns")
t = np.datetime64("2024-01-01")
assert "dateutil" not in sys.modules and "dateutil.relativedelta" not in sys.modules
result = {expression}
expected = {expected}
assert type(result) is type(expected) and result == expected, (result, expected)
assert "dateutil" not in sys.modules and "dateutil.relativedelta" not in sys.modules
"""
    run_isolated_python("-c", script, check=True)
