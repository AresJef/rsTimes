"""Pddt business state and the standard Python reconstruction protocol.

Only copy/save operations enter this module. Date operations never scan state.
"""
from copy import copy, deepcopy
from typing import TYPE_CHECKING, cast
from .._core.protocol import copy_reduction, reconstruct_copy, NATIVE_COPY
from .._core.protocol import apply_state, reduce_ex

from ..errors import _own_error, _external_error
from .._pddt.range import _ARRAY_HAS_FREQ

# Actual DatetimeIndex-owned keys verified in all three supported environments.
# Other underscore-prefixed business fields remain ordinary user state.
_CORE_KEYS=frozenset(("_data","_name","_cache","_id","_references"))
if TYPE_CHECKING:
    from collections.abc import Callable

    # Pddt registers both reducers before its reconstruction hooks can run.
    _Reducer = Callable[..., str | tuple[object, ...]]
    _DEFAULT_REDUCERS: tuple[_Reducer, _Reducer]
else:
    _DEFAULT_REDUCERS = None
if not _ARRAY_HAS_FREQ:
    # pandas3.1 owns frequency on the Index; it belongs to the date core.
    _CORE_KEYS = _CORE_KEYS | {"_freq"}


def register(base):
    """Retain original function identities, not later business replacements."""
    global _DEFAULT_REDUCERS
    _DEFAULT_REDUCERS = (base.__reduce_ex__, base.__reduce__)


def capture(value):
    """Copy the default dictionary/slots containers, excluding date internals."""
    state=object.__getstate__(value)
    if state is None:
        return None
    dictionary,slots=state if isinstance(state,tuple) else (state,None)
    dictionary=None if dictionary is None else {key:item for key,item in dict.items(cast("dict[str, object]", dictionary)) if key not in _CORE_KEYS}
    slots=None if slots is None else {key:item for key,item in dict.items(slots) if key not in _CORE_KEYS}
    if slots:
        return dictionary or None,slots
    return dictionary or None


def apply(value, state):
    return apply_state(value, state, _CORE_KEYS)


def reduce(value, protocol):
    return reduce_ex(value, protocol, _DEFAULT_REDUCERS[1])


def state(value):
    """Call the actual user state hook once, retaining its original failure."""
    try:
        return value.__getstate__()
    except Exception as error:
        raise _external_error(error)


def recipe(value,restore):
    """Snapshot a portable versioned date core, with separate business state."""
    data=value.asi8.astype("<i8",copy=False).tobytes()
    return restore,(type(value),"rstimes.pddt",1,data,value.unit,value.tz,value.name,value.freq),state(value)


def copy_value(value,restore_copy,deep,memo=None,name=None,honor_copy=False):
    """Use Python's complete reconstruction semantics, including one shared memo."""
    if deep and memo is None:
        memo={}
    if honor_copy:
        try:
            result=deepcopy(value,memo) if deep else copy(value)
        except Exception as error:
            raise _external_error(error)
        return result if name is None else _named_result(value,result,name)
    cls=type(value)
    try:
        reduction=copy_reduction(value,_DEFAULT_REDUCERS,deep)
    except Exception as error:
        raise _external_error(error)
    custom=reduction is not NATIVE_COPY
    if not custom:
        reduction=(restore_copy,(cls,value.array,value.name if name is None else name,value.freq),state(value))
    result=reconstruct_copy(value,reduction,memo if deep else None)
    return _named_result(value,result,name) if custom and name is not None else result


def _named_result(source,result,name):
    if result is source and result.name!=name:
        raise _own_error(ValueError("the copy hook returned the original object; it cannot be renamed without changing the source"),"name",name)
    try:
        result.name=name
    except Exception as error:
        raise _external_error(error)
    return result
