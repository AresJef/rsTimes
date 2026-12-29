"""Parse date text (parse_str), mixed scalars (parse), epoch ticks (parse_to_epoch), or standalone numbers."""
# Native readers recognize pandas and Polars types from already loaded modules,
# without importing optional dependencies or requiring an adapter.
from ._native import Configs, parse_str, parse, parse_to_epoch, parse_to_integer, parse_to_float
# rust/parser/config/state.rs resolves this private binding when unpickling Configs.
from ._native import _restore_configs as _restore_configs

__all__ = ["Configs", "parse_str", "parse", "parse_to_epoch", "parse_to_integer", "parse_to_float"]
