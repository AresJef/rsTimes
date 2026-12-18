"""Parse date and time values, epoch ticks, and standalone numeric text.

Use parse_str for date or datetime text and parse for text or supported scalar
date/time objects. Configs customizes vocabulary words, timezone names, and
ambiguous numeric date order. parse_to_epoch converts supported inputs directly
to integer epoch ticks without a datetime year limit. parse_to_integer and
parse_to_float parse standalone numeric text with strict or first-fragment
matching and optional digit grouping.
"""
# Native readers recognize pandas and Polars types from already loaded modules,
# without importing optional dependencies or requiring an adapter.
from ._native import Configs, parse_str, parse, parse_to_epoch, parse_to_integer, parse_to_float
# rust/parser/config/state.rs resolves this private binding when unpickling Configs.
from ._native import _restore_configs as _restore_configs

__all__ = ["Configs", "parse_str", "parse", "parse_to_epoch", "parse_to_integer", "parse_to_float"]
