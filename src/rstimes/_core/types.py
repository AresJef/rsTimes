"""Checks that use the stored type and content of Python values."""

from types import FunctionType
from typing import TypeGuard

from .._native import _bool_option


def is_text(value: object) -> TypeGuard[str]:
    return issubclass(type(value), str)


def is_integer(value: object) -> TypeGuard[int]:
    """Accept actual integer subclasses while excluding bool."""
    kind = type(value)
    return kind is not bool and issubclass(kind, int)


def boolean(value, entry, parameter):
    """Accept real booleans through the shared native option contract."""
    return value if type(value) is bool else _bool_option(value, entry, parameter)


def public_method_names(prefix, *owners):
    """Give Python's argument binder the same public names as the docs."""
    for owner in owners:
        for name, item in vars(owner).items():
            if name.startswith("_"):
                continue
            if type(item) is property:
                item = item.fget
            elif type(item) in (classmethod, staticmethod):
                item = item.__func__
            if type(item) is FunctionType:
                item.__qualname__ = f"{prefix}.{name}"
