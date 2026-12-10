"""Checks that use the stored type and content of Python values."""

from types import FunctionType
from typing import TypeGuard

from .._native import _bool_option


def is_text(value: object) -> TypeGuard[str]:
    kind = type(value)
    return kind is str or issubclass(kind, str)


def is_integer(value: object) -> TypeGuard[int]:
    """Accept actual integer subclasses while excluding bool."""
    kind = type(value)
    return kind is int or (kind is not bool and issubclass(kind, int))


def boolean(value, entry, parameter):
    """Accept real booleans through the shared native option contract."""
    return value if type(value) is bool else _bool_option(value, entry, parameter)


def public_method_names(module: str, prefix: str, *owners: type):
    """Publish the original functions under their resolvable public names."""
    for owner in owners:
        for name, item in vars(owner).items():
            if name.startswith("_"):
                continue
            if type(item) is property:
                item = item.fget
            elif type(item) in (classmethod, staticmethod):
                item = item.__func__
            if type(item) is FunctionType:
                item.__module__ = module
                item.__qualname__ = f"{prefix}.{name}"
