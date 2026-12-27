"""Versioned Pldt date cores and Python's actual business-state protocols."""
# Ordinary date kernels reuse only the Arrow name helpers. They do not
# inspect business dictionaries, slots, reduction hooks or namespace caches.

from __future__ import annotations

from copy import copy, deepcopy
from typing import TYPE_CHECKING

from . import _BaseSeries, _bindings, pl
from .._native import _pldt_core, _pldt_copy_core
from .._core.protocol import definition, copy_reduction, reconstruct_copy, NATIVE_COPY
from .._core.protocol import apply_state, reduce_ex
from .._core.polars_interop import plain_series
from ..errors import _own_error, _external_error

_BASE = None
if TYPE_CHECKING:
    from collections.abc import Callable

    # Pldt registers both reducers before its reconstruction hooks can run.
    _Reducer = Callable[..., str | tuple[object, ...]]
    _DEFAULT_REDUCERS: tuple[_Reducer, _Reducer]
else:
    _DEFAULT_REDUCERS = None
_NAMESPACE_DESCRIPTOR = pl.api.NameSpace


def _series_getter(descriptor: property):
    getter = descriptor.fget
    if getter is None:
        raise TypeError("Polars Series property requires a getter")
    return getter


_series_flags = _series_getter(_BaseSeries.flags)
_series_name = _series_getter(_BaseSeries.name)


def register(base):
    global _BASE, _DEFAULT_REDUCERS
    _BASE = base
    _DEFAULT_REDUCERS = (base.__reduce_ex__, base.__reduce__)


def _is_namespace_cache(cls, key, value):
    descriptor = definition(cls, key)
    return isinstance(descriptor, _NAMESPACE_DESCRIPTOR) and isinstance(value, descriptor._ns)


def capture(value):
    """Capture dictionary/initialized slots, excluding actual native caches."""
    state = object.__getstate__(value)
    if state is None:
        return None
    dictionary, slots = state if isinstance(state, tuple) else (state, None)
    cls = type(value)
    def saved(part):
        if part is None:
            return None
        return {key: item for key, item in dict.items(part)
                if key != '_s' and not _is_namespace_cache(cls, key, item)}
    dictionary, slots = saved(dictionary), saved(slots)
    return (dictionary or None, slots) if slots else dictionary or None


def _update_dict(value, dictionary):
    object.__getattribute__(value, "__dict__").update(dictionary)


def apply(value, state):
    return apply_state(
        value, state, ("_s",), update=_update_dict,
        protected_error="business state cannot replace the validated native date core",
    )


def reduce(value, protocol):
    return reduce_ex(value, protocol, _DEFAULT_REDUCERS[1])


def _class(cls):
    if not isinstance(cls, type) or _BASE is None or not issubclass(cls, _BASE):
        raise _own_error(TypeError('must be Pldt or its real subclass'), 'state.class', cls)


def _sorted(value):
    flags = _series_flags(value)
    return 1 if flags['SORTED_ASC'] else 2 if flags['SORTED_DESC'] else 0


def _mark_sorted(carrier, flag):
    return carrier.set_sorted(descending=flag == 2) if flag else carrier


def _shell(cls, carrier):
    value = object.__new__(cls)
    object.__setattr__(value, '_s', carrier._s)
    return value


def _arrow_input(source: pl.Series) -> pl.Series:
    """Protect top-level C names. Callers must first exclude nested schemas."""
    return source.rename("") if "\0" in source._s.name() else source


def _date_input(source: pl.Series, original: object) -> pl.Series:
    """Keep native validation order without exporting nested field names."""
    # Only the concrete Pldt guarantees Datetime. Inspect the captured shell
    # for arbitrary Series and subclasses, never a user-overridden dtype.
    if type(original) is not _bindings.public and source.dtype.is_nested():
        # Boolean is rejected in every date role, including diff targets.
        # Preserve length so native shape checks and target parsing still run.
        return pl.repeat(False, len(source), eager=True)
    return _arrow_input(source)


def _arrow_result(source, carrier, result):
    """Restore only a temporarily hidden name, preserving the native result class."""
    if carrier is not source:
        return _named_result(source, result, source.name)
    return result


def _restore_copy(cls, source, deep, sorted):
    _class(cls)
    safe = _arrow_input(source)
    carrier, flag = _pldt_copy_core(safe, deep, sorted, pl.Series)
    carrier = _arrow_result(source, safe, carrier)
    return _shell(cls, _mark_sorted(carrier, flag))


def recipe(value, restore):
    """Keep the independent-validity core separate from real user state."""
    column = plain_series(value)
    carrier = _arrow_input(column)
    core = _pldt_core(carrier, _sorted(column))
    if carrier is not column:
        core = (*core[:4], column.name, core[5])
    try:
        state = value.__getstate__()
    except Exception as error:
        raise _external_error(error)
    return restore, (type(value), 'rstimes.pldt', 1, *core), state


def copy_value(value, deep, memo=None, *, name=None, honor_copy=False):
    """Reuse standard reconstruction/memo and the actual reduction hooks."""
    if deep and memo is None:
        memo = {}
    if honor_copy:
        try:
            result = deepcopy(value, memo) if deep else copy(value)
        except Exception as error:
            raise _external_error(error)
        return result if name is None else _named_result(value, result, name)
    cls = type(value)
    try:
        reduction = copy_reduction(value, _DEFAULT_REDUCERS, deep)
    except Exception as error:
        raise _external_error(error)
    if reduction is NATIVE_COPY:
        core = plain_series(value)
        sorted = _sorted(core)
        try:
            state = value.__getstate__()
        except Exception as error:
            raise _external_error(error)
        reduction = _restore_copy, (cls, core, deep, sorted), state
    result = reconstruct_copy(value, reduction, memo if deep else None)
    return result if name is None else _named_result(value, result, name)


def _named_result(source, result, name):
    if result is source and _series_name(source) != name:
        raise _own_error(ValueError('the copy hook returned the original object; it cannot be renamed without changing the source'), 'name', name)
    try:
        if isinstance(result, pl.Series):
            carrier = plain_series(result).rename(name)
            object.__setattr__(result, '_s', carrier._s)
        else:
            result.name = name
    except Exception as error:
        raise _external_error(error)
    return result
