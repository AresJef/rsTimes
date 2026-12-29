"""Pick Pydt for single dates, Delta for shifts, parse functions for inputs, or lazy Pddt/Pldt for columns."""

from . import errors
from .pydt import Pydt
from ._native import from_unix_ms, to_unix_ms
from .delta import Delta
from .parser import Configs, parse_str, parse, parse_to_epoch, parse_to_integer, parse_to_float

__all__ = ["Pddt", "Pldt", "Pydt", "Delta", "Configs", "parse_str", "parse", "parse_to_epoch", "parse_to_integer", "parse_to_float", "to_unix_ms", "from_unix_ms"]

def __getattr__(name):
    if name == "Pldt":
        from .pldt import Pldt
        globals()[name] = Pldt
        return Pldt
    if name == "Pddt":
        from .pddt import Pddt
        globals()[name] = Pddt
        return Pddt
    raise AttributeError(f"module {__name__!r} has no attribute {errors._preview(name)}")
