"""Small static class-definition lookup for real reconstruction protocols."""

from .types import is_text
from typing import TypeVar
from types import MethodType
import copy as _copy
from copy import Error
from copyreg import dispatch_table
from operator import index, is_

from ..errors import _critical, _external_error, _location_error, _own_error, _preview

_TYPE_MRO = type.__dict__["__mro__"]
_TYPE_DICT = type.__dict__["__dict__"]
NATIVE_COPY = object()
_reconstruct = getattr(_copy, "_reconstruct")


def definition(cls, name):
    """Read an actual MRO definition without invoking a descriptor twice."""
    # Calling type.__getattribute__ can still invoke a metaclass descriptor.
    # These canonical descriptors expose the live class storage directly.
    for base in _TYPE_MRO.__get__(cls):
        values = _TYPE_DICT.__get__(base)
        if name in values:
            return values[name]
    return None


def copy_reduction(value, defaults, deep):
    """Select actual reducers once; only known library methods use native copy.

    The enclosing standard copy machinery handles copy hooks. Its inherited
    library hook enters here to choose between native date copying and a real
    reducer, including descriptors, dynamic lookup and copyreg registrations.
    """
    cls = type(value)
    registered = dispatch_table.get(cls)
    if registered is not None and (not deep or registered):
        return registered(value)
    return _method_reduction(value, defaults)


def _method_reduction(value, defaults):
    """Choose actual methods after the caller has checked the live registry."""
    extended = getattr(value, "__reduce_ex__", None)
    if extended is not None and not (type(extended) is MethodType
            and extended.__self__ is value and extended.__func__ is defaults[0]):
        return extended(4)
    basic = getattr(value, "__reduce__", None)
    if (type(basic) is MethodType and basic.__self__ is value
            and basic.__func__ is defaults[1]):
        return NATIVE_COPY
    if basic:
        return basic()
    raise Error("un(deep)copyable object of type %s" % type(value))


def reconstruct_copy(value, reduction, memo):
    """Use the same complete recipe unpacking and memo as standard copy."""
    return value if is_text(reduction) else _reconstruct(value, memo, *reduction)


_Key = TypeVar("_Key")
_Value = TypeVar("_Value")

# Strict codecs may bind this immutable builtin after admitting an exact dict.
# The general reader below additionally handles None and real dict subclasses.
_snapshot_exact = dict.copy


def snapshot(part: dict[_Key, _Value] | None) -> dict[_Key, _Value] | None:
    """Shallow-copy a validated dict/None without virtual mapping export.

    Arguments:
        part: A dict or real dict subclass already checked by the caller, or None.
    Returns:
        A plain dictionary containing the stored entries, or None.
    """
    if part is None:
        return None
    if type(part) is dict:
        return _snapshot_exact(part)
    # dict.copy/update can dispatch overridden keys/getitem for a subclass.
    # Materialize the builtin item view first; keys/values remain shallow refs.
    return dict(tuple(dict.items(part)))


def reduce_ex(value, protocol, default):
    """Validate pickle's integer protocol before selecting the actual reducer."""
    try:
        index(protocol)
    except Exception as error:
        raise _external_error(error)
    if definition(type(value), "__reduce__") is default:
        return default(value)
    try:
        return value.__reduce__()
    except Exception as error:
        raise _external_error(error)


def _update_scalar_dict(value, dictionary):
    value.__dict__.update(tuple(dict.items(dictionary)))


def apply_pydt_state(value, state):
    """Keep the scalar codec's exact container and string-key contract."""
    apply_state(value, state, admit=is_, update=_update_scalar_dict, string_keys=True)


def _update_dict(value, dictionary):
    value.__dict__.update(dictionary)


def apply_state(value, state, protected=(), *,
                protected_error="business state cannot replace internal date or cache fields",
                admit=issubclass, update=_update_dict, string_keys=False):
    """Validate both state containers before applying a private snapshot."""
    if state is None:
        return
    if admit(type(state), tuple):
        if len(state) != 2:
            error = TypeError if admit is is_ else ValueError
            raise _own_error(error("business state must be a dictionary or dictionary/slots pair"), "state", state)
        dictionary, slots = state
    else:
        dictionary, slots = state, None
    for label, part in (("dictionary", dictionary), ("slots", slots)):
        if part is not None and not admit(type(part), dict):
            raise _own_error(TypeError("must be a dictionary or None"), "state." + label, part)
    dictionary, slots = snapshot(dictionary), snapshot(slots)
    for label, part in (("dictionary", dictionary), ("slots", slots)):
        if part is None:
            continue
        if any(key in part for key in protected):
            raise _own_error(ValueError(protected_error), "state." + label, part)
        if (label == "slots" or string_keys) and any(not admit(type(key), str) for key in part):
            message = ("must contain dictionaries with string keys"
                       if string_keys else "slot names must be strings")
            raise _own_error(TypeError(message), "state." + label, part)
    if dictionary is not None:
        try:
            update(value, dictionary)
        except Exception as error:
            raise _location_error(_external_error(error), "", "state dictionary assignment")
    if slots is not None:
        for name, item in dict.items(slots):
            try:
                setattr(value, name, item)
            except Exception as error:
                if _critical(error):
                    raise
                raise _location_error(_external_error(error), "", "state slot " + _preview(name))
