"""Check scalar arithmetic on the installed heap type and its public subclass."""

import ast
from concurrent.futures import ThreadPoolExecutor
import ctypes
from datetime import date, datetime, timedelta
import inspect
import multiprocessing
from pathlib import Path
import pickle
import types

import numpy as np
import pytest

from rstimes import Delta, Pydt, _native, pydt

pytestmark = pytest.mark.core


METHODS = ("__add__", "__radd__", "__sub__")
DAY = timedelta(days=1)


def test_arithmetic_ownership():
    base = vars(_native._PydtBase)
    assert "__rsub__" not in base
    assert Pydt.__rsub__ is datetime.__rsub__
    stub = Path(pydt.__file__).with_suffix(".pyi").read_text(encoding="utf-8")
    cls = next(node for node in ast.parse(stub).body
               if isinstance(node, ast.ClassDef) and node.name == "Pydt")
    for name in METHODS:
        assert name not in vars(Pydt)
        descriptor = base[name]
        assert isinstance(descriptor, types.MethodDescriptorType)
        assert str(inspect.signature(descriptor)) == "(self, /, other)"
        assert str(inspect.signature(getattr(Pydt(2024), name))) == "(other)"
        first = next(node for node in cls.body
                     if isinstance(node, ast.FunctionDef) and node.name == name)
        assert descriptor.__doc__.strip().splitlines()[0] == ast.get_docstring(first).splitlines()[0]


@pytest.mark.parametrize("name", METHODS)
def test_arithmetic_frames(name):
    value = Pydt(2024, 3, 1)
    method = getattr(value, name)
    expected = datetime(2024, 2, 29) if name == "__sub__" else datetime(2024, 3, 2)
    assert method(DAY) == method(other=DAY) == expected
    assert getattr(Pydt, name)(value, other=DAY) == expected
    for args, kwargs in [((), {}), ((DAY, DAY), {}), ((DAY,), {"other": DAY}),
                         ((), {"\ud800": DAY}), ((), {"self": DAY})]:
        with pytest.raises(TypeError):
            method(*args, **kwargs)

    class Alias(str):
        __hash__ = str.__hash__

        def __eq__(self, other):
            return other == "other"

    assert method(**{Alias("alias"): DAY}) == expected

    class BrokenKey(str):
        __hash__ = str.__hash__

        def __eq__(self, other):
            raise LookupError("comparison callback")

    with pytest.raises(LookupError, match="comparison callback"):
        method(**{BrokenKey("alias"): DAY})

    vectorcall = ctypes.pythonapi.PyObject_Vectorcall
    vectorcall.argtypes = (ctypes.py_object, ctypes.POINTER(ctypes.py_object),
                           ctypes.c_size_t, ctypes.py_object)
    vectorcall.restype = ctypes.py_object
    with pytest.raises(TypeError):
        vectorcall(method, None, 0, ())
    values = (ctypes.py_object * 1)(DAY)
    assert vectorcall(method, values, 1, ()) == expected
    assert vectorcall(method, values, 0, ("other",)) == expected


@pytest.mark.parametrize("name", METHODS)
def test_arithmetic_error_entry(name):
    value = Pydt(1)
    with pytest.raises(OverflowError) as caught:
        getattr(value, name)(other=DAY if name == "__sub__" else -DAY)
    assert str(caught.value).startswith(f"Pydt.{name}()")
    assert value == datetime(1, 1, 1)


@pytest.mark.parametrize("duration", [DAY, Delta(days=1), np.timedelta64(1, "D")])
def test_duration_dispatch(duration):
    value = Pydt(2024, 3, 1)
    for answer in (value + duration, duration + value):
        assert type(answer) is Pydt and answer == datetime(2024, 3, 2)
    previous = value - duration
    assert type(previous) is Pydt and previous == datetime(2024, 2, 29)
    if isinstance(duration, Delta):
        for name in METHODS:
            assert getattr(value, name)(other=duration) is NotImplemented


@pytest.mark.dateutil
def test_relative_calendar():
    relative = pytest.importorskip("dateutil.relativedelta").relativedelta(months=1)
    value = Pydt(2024, 3, 31)
    for answer in (value + relative, relative + value):
        assert type(answer) is Pydt and answer == datetime(2024, 4, 30)
    assert value - relative == datetime(2024, 2, 29)


def test_datetime_dispatch():
    class Foreign(datetime):
        def __sub__(self, other):
            return NotImplemented

    value = Pydt(2024, 3, 1)
    for kind in (datetime, Foreign, Pydt):
        earlier = kind(2024, 2, 29)
        assert value - earlier == DAY
        assert earlier - value == -DAY
        assert type(earlier - value) is timedelta
    for earlier in (date(2024, 2, 29), "2024-02-29", np.datetime64("2024-02-29")):
        assert value.__sub__(other=earlier) == DAY


@pytest.mark.pandas
def test_timestamp_dispatch():
    pd = pytest.importorskip("pandas")
    stamp = pd.Timestamp(2024, 2, 29)
    value = Pydt(2024, 3, 1)
    assert type(value - stamp) is timedelta and value - stamp == DAY
    assert type(stamp - value) is pd.Timedelta and stamp - value == -DAY
    assert type(pd.Timedelta(DAY) + value) is pd.Timestamp
    with pytest.raises(TypeError):
        value + stamp


def test_subclass_precedence():
    class Child(Pydt):
        def __add__(self, other):
            return "add"

        def __radd__(self, other):
            return "radd"

        def __sub__(self, other):
            return "sub"

        def __rsub__(self, other):
            return "rsub"

    child = Child(2024)
    assert child + DAY == "add"
    assert DAY + child == "radd"
    assert child - DAY == "sub"
    assert Pydt(2024) - child == "rsub"
    assert Pydt(2024) + child == "radd"


def test_not_implemented_and_fallback():
    class Right:
        def __radd__(self, other):
            return ("add", other)

        def __rsub__(self, other):
            return ("sub", other)

    value = Pydt(2024)
    for name in METHODS:
        assert getattr(value, name)(Right()) is NotImplemented
    assert value + Right() == ("add", value)
    assert value - Right() == ("sub", value)
    with pytest.raises(TypeError, match="unsupported operand"):
        value + object()
    with pytest.raises(TypeError, match="unsupported operand"):
        object() + value
    with pytest.raises(TypeError, match="unsupported operand"):
        value - object()


@pytest.mark.heavy
@pytest.mark.free_threaded
def test_spawn_pickle_and_concurrent_arithmetic():
    value = Pydt(2024, 3, 1)
    with multiprocessing.get_context("spawn").Pool(1) as pool:
        restored = pool.apply_async(pickle.loads, (pickle.dumps(value),)).get(timeout=30)
    assert type(restored) is Pydt and restored == value

    def calculate(days):
        duration = timedelta(days=days)
        return restored + duration, duration + restored, restored - duration

    origin = datetime(2024, 3, 1)
    with ThreadPoolExecutor(max_workers=8) as pool:
        for days, answers in enumerate(pool.map(calculate, range(256))):
            duration = timedelta(days=days)
            assert answers == (origin + duration, origin + duration, origin - duration)
