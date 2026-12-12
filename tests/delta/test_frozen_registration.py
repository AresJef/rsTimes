"""Delta's immutable type must expose direct methods and numeric slots together."""
import operator
from datetime import timedelta
from types import MethodDescriptorType

import pytest

from rstimes import Delta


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
