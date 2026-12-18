"""Checks that use the stored type and content of Python values."""

from types import FunctionType
from typing import TypeGuard, TypeVar, cast

import numpy as np

from .._native import _bool_option, _integer_arg
from ..errors import _own_error
from .optional import loaded_pandas, loaded_polars


I64_MIN = -9223372036854775808


def known_length(value, entry):
    value = _integer_arg(value, entry, "size")
    if value < 0:
        raise _own_error(ValueError("must be nonnegative"), "size", value)
    return value


def is_text(value: object) -> TypeGuard[str]:
    kind = type(value)
    return kind is str or issubclass(kind, str)


_UnitT = TypeVar("_UnitT", bound=str)


def validate_unit(
    value: object, units: tuple[_UnitT, ...], type_message: str, value_message: str,
) -> _UnitT:
    if type(value) is not str:
        if not is_text(value):
            raise _own_error(TypeError(type_message), "unit", value)
        value = str.__str__(value)
    if value not in units:
        raise _own_error(ValueError(value_message), "unit", value)
    return cast(_UnitT, value)


def is_integer(value: object) -> TypeGuard[int]:
    """Accept actual integer subclasses while excluding bool."""
    kind = type(value)
    return kind is int or (kind is not bool and issubclass(kind, int))


def is_known_collection(value: object) -> bool:
    """Recognize concrete collection families without probing iteration."""
    kind = type(value)
    if issubclass(kind, (list, tuple, dict, set, frozenset, np.ndarray)):
        return True
    pd = loaded_pandas()
    if pd is not None and issubclass(kind, (pd.Series, pd.Index, pd.api.extensions.ExtensionArray)):
        return True
    pl = loaded_polars()
    return pl is not None and issubclass(kind, (pl.Series, pl.DataFrame, pl.LazyFrame))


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
