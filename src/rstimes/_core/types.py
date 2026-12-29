"""Checks that use the stored type and content of Python values."""

from collections import abc as _abc
from types import FunctionType
from typing import TypeGuard, TypeVar, cast

import numpy as np

from .._native import _bool_option, _integer_arg
from ..errors import _external_error, _own_error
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


def _param_error(error: TypeError | ValueError, parameter: str, value: object):
    """Record ownership at the shared Python parameter boundary."""
    return _own_error(error, parameter, value)


def validate_ambiguous_mask(ambiguous, *, allow_expr=False, reject_mapping_set=False):
    """Check physical mask metadata without consuming any rows or importing adapters."""
    kind = type(ambiguous)
    if issubclass(kind, (str, bool, np.bool_)):
        return
    if issubclass(kind, (bytes, bytearray, memoryview)) or (
        reject_mapping_set and issubclass(kind, (_abc.Mapping, set, frozenset))
    ):
        raise _param_error(TypeError("expected a boolean mask"), "ambiguous", ambiguous)

    if issubclass(kind, np.ndarray):
        array = np.ndarray.view(ambiguous, np.ndarray)
        ndim, valid = array.ndim, array.dtype.kind == "b"
    else:
        pd = loaded_pandas()
        if pd is not None and issubclass(kind, pd.DataFrame):
            raise _param_error(TypeError("expected a one-dimensional mask"), "ambiguous", ambiguous)
        if pd is not None and issubclass(kind, (pd.Series, pd.Index, pd.api.extensions.ExtensionArray)):
            try:
                dtype = ambiguous.dtype
                ndim = ambiguous.ndim
                valid = isinstance(dtype, pd.BooleanDtype) or dtype.kind == "b"
            except Exception as error:
                raise _external_error(error)
        else:
            pl = loaded_polars()
            if pl is None:
                return
            if issubclass(kind, (pl.DataFrame, pl.LazyFrame)):
                raise _param_error(TypeError("expected a one-dimensional mask"), "ambiguous", ambiguous)
            if issubclass(kind, pl.Expr) and not allow_expr:
                raise _param_error(TypeError("Expr requires an expression call"), "ambiguous", ambiguous)
            if not issubclass(kind, pl.Series):
                return
            try:
                ndim, valid = 1, ambiguous.dtype == pl.Boolean
            except Exception as error:
                raise _external_error(error)
    if ndim != 1:
        raise _param_error(ValueError("mask must be one-dimensional"), "ambiguous", ambiguous)
    if not valid:
        raise _param_error(TypeError("mask must have boolean dtype"), "ambiguous", ambiguous)
