"""One-time native timezone preparation, independent of date-container classes."""
# The shared local detector remains iana-time-zone. Native rules come from the
# pinned mature Rust IANA database and TZif/POSIX parser on every platform.
# No custom operating-system directory or Python resource fallback is maintained.

from __future__ import annotations

import datetime as _dt
import zoneinfo
import numpy as np
from datetime import timedelta, timezone, tzinfo
from functools import lru_cache
from typing import TYPE_CHECKING, cast, overload

from polars.plugins import register_plugin_function

from . import (
    _Ambiguous, _BaseSeries, _Boolean, _ExprAmbiguous, _Nonexistent, _PLUGIN_PATH,
    _SeriesT, _WIRE_VERSION, _bindings, _construct_series, _entry, _unit, pl,
)
from .._core.localization import (
    _UTC_ALIASES, fixed_offset_to_iana, local_timezone as _local_zone,
    named_timezone as _named_zone, resolve_timezone,
)
from .._core.polars_interop import plain_series as _plain_series
from .state import _arrow_input, _arrow_result, _date_input, _series_getter
from .._core.types import is_text, validate_ambiguous_mask
from .._native import (
    _zoneinfo_is_named, _TIMEZONE_KEY_MAX_BYTES, _bool_option, _pldt_as_unit, _pldt_available_zones, _pldt_named_zone_context,
    _pldt_policies, _pldt_timezone, _pldt_timezone_eager, _pldt_zone_context,
)
from ..errors import _external_error, _location_error, _own_error, _raise_argument_context

def _timedelta_us(delta: timedelta) -> int:
    return (delta.days * 86_400 + delta.seconds) * 1_000_000 + delta.microseconds


if TYPE_CHECKING:
    from .._native import _PldtZoneContext

_series_dtype = _series_getter(_BaseSeries.dtype)
_UTC = _pldt_zone_context("UTC", b"", 0)
_STRICT_POLICY = _pldt_policies("raise", "raise")


def _read_key(key: str) -> _PldtZoneContext:
    if type(key) is not str and issubclass(type(key), str):
        key = str.__str__(key)
    if not is_text(key) or not key:
        raise _own_error(ValueError("timezone requires a valid named IANA key"))
    if key.lower() in _UTC_ALIASES:
        return _UTC
    # Resolve the exact name before asking Polars to validate its dtype.
    context = _pldt_named_zone_context(key)
    pl.Series("", [], dtype=pl.Datetime("us", key))
    return context


@lru_cache(maxsize=128)
def _cached(key: str) -> _PldtZoneContext:
    return _read_key(key)


def prepare_source_timezone(value: zoneinfo.ZoneInfo) -> _PldtZoneContext | None:
    """Read standard rules or defer to the source's actual timezone callbacks."""
    if type(value) is not zoneinfo.ZoneInfo or not _zoneinfo_is_named(value):
        return None
    key = value.key
    if key is None:
        return None
    return _cached(key if type(key) is str else str.__str__(key))


@lru_cache(maxsize=128)
def _target_key(value: str, parameter: str) -> _PldtZoneContext:
    # Cache only complete target resolutions. Native source rules alone say
    # nothing about Python ZoneInfo availability or Polars dtype support.
    zone = resolve_timezone(value, parameter)
    return prepare_timezone(zone, parameter)


@overload
def prepare_timezone(value: None, parameter: str | None = "tz") -> None: ...
@overload
def prepare_timezone(value: str | tzinfo, parameter: str | None = "tz") -> _PldtZoneContext: ...
@overload
def prepare_timezone(value: object, parameter: str | None = "tz") -> _PldtZoneContext | None: ...
def prepare_timezone(value, parameter: str | None="tz"):
    """Prepare an encodable target, leaving implicit source context to its caller."""
    if value is None:
        return None
    try:
        kind = type(value)
        if kind is str and 0 < len(value) <= _TIMEZONE_KEY_MAX_BYTES:
            return _target_key(value, parameter or "tz")
        if issubclass(kind, str):
            value = resolve_timezone(value, parameter or "tz")
            kind = type(value)
        if kind is timezone:
            offset = value.utcoffset(None)
            offset_us = _timedelta_us(offset)
            key = fixed_offset_to_iana(offset_us)
            if key is None:
                raise _own_error(ValueError(
                    "this fixed offset cannot be represented by a Polars timezone; choose an IANA zone or target UTC"
                ), parameter, value)
            return _read_key(key)
        if kind is zoneinfo.ZoneInfo:
            context = prepare_source_timezone(value)
            if context is not None:
                return context
        elif not issubclass(kind, tzinfo):
            raise _own_error(TypeError("must be an IANA name, tzinfo, or None"), parameter, value)
        raise _own_error(ValueError(
            "file-origin or custom target timezone rules cannot be encoded in a Polars datetime dtype; choose a standard named IANA target"
        ), parameter, value)
    except Exception as error:
        if parameter is None:
            raise
        _raise_argument_context(error, "", parameter, value)


def _as_unit(source: _SeriesT, unit, round_ok: _Boolean, *, entry: str) -> _SeriesT:
    kind = type(source)
    # Only the concrete Pldt guarantees Datetime at construction and extraction.
    exact = kind is _bindings.public
    try:
        unit = _unit(unit)
    except Exception as error:
        _raise_argument_context(error, entry, "unit", unit)
    try:
        round_ok = _bool_option(round_ok, entry, "round_ok")
    except Exception as error:
        _raise_argument_context(error, entry, "round_ok", round_ok)
    target = _bindings.public
    native_target = target
    try:
        if not exact:
            try:
                dtype = source.dtype
            except Exception as error:
                raise _external_error(error)
            if dtype.base_type() not in (pl.Date, pl.Datetime):
                raise _own_error(TypeError("as_unit requires a Date/Datetime source"), "data", source)
        if exact or kind is pl.Series:
            receiver = source
            carrier = _arrow_input(receiver)
        else:
            receiver = _plain_series(source)
            # A subclass can mask nested fields behind an overridden dtype.
            carrier = _date_input(receiver, source)
            if isinstance(source, _bindings.public):
                target = kind
                native_target = pl.Series
        result = _pldt_as_unit(carrier, native_target, unit, round_ok, entry=entry)
        if carrier is not receiver:
            result = _arrow_result(receiver, carrier, result)
        return cast(_SeriesT, result if target is _bindings.public else _construct_series(target, result))
    except Exception as error:
        _raise_argument_context(error, entry, "data", source)

def _check_policy(ambiguous, nonexistent):
    """Reject invalid scalar policies before touching masks, zones or size protocols."""
    if type(nonexistent) is str and nonexistent == "raise" and (type(ambiguous) is bool or (type(ambiguous) is str and ambiguous == "raise")):
        return
    # Delegate diagnostics (including surrogate causes) to the native decoder
    # only on failure. Never pass a live mask to this preliminary check.
    if is_text(nonexistent):
        if str.__str__(nonexistent) not in ("raise", "NaT", "shift_forward", "shift_backward"):
            _pldt_policies("raise", nonexistent)
    elif not issubclass(type(nonexistent), timedelta):
        _pldt_policies("raise", nonexistent)
    if is_text(ambiguous) and str.__str__(ambiguous) not in ("raise", "NaT", "infer"):
        _pldt_policies(ambiguous, "raise")
    kind = type(ambiguous)
    if (ambiguous is None or kind is int or kind is float or kind is complex
            or issubclass(kind, (bytes, bytearray, memoryview))
            or kind is dict or kind is set or kind is frozenset
            or issubclass(kind, (np.integer, np.floating, np.complexfloating))):
        raise _own_error(TypeError("expected a boolean mask"), "ambiguous", ambiguous)


def _timezone_policy(ambiguous: _ExprAmbiguous, nonexistent: _Nonexistent, *, expression):
    kind = type(ambiguous)
    if type(ambiguous) is str and ambiguous == "raise" and type(nonexistent) is str and nonexistent == "raise":
        return _STRICT_POLICY, None, False
    if kind is str or kind is bool:
        return _pldt_policies(ambiguous, nonexistent), None, False
    validate_ambiguous_mask(ambiguous, allow_expr=expression, reject_mapping_set=True)
    if issubclass(kind, pl.Expr):
        mask = cast(pl.Expr, ambiguous)
        return _pldt_policies("raise", nonexistent, True), mask, mask.meta.is_scalar()
    # The policy decoder iterates masks directly, without Arrow exchange.
    return _pldt_policies(ambiguous, nonexistent), None, False

def _timezone_targets(source, dtype, operation, tz, base_tz):
    base_type = dtype.base_type()
    if base_type not in (pl.Date, pl.Datetime):
        raise _own_error(TypeError("source must be a Date/Datetime column"), "data", source)
    source_aware = base_type == pl.Datetime and cast(pl.Datetime, dtype).time_zone is not None
    target = prepare_timezone(_local_zone() if operation == "astimezone" and tz is None else tz,
                           "targ_tz" if operation == "switch" else "tz")
    base = None
    if operation == "astimezone" and not source_aware:
        base = target if tz is None else prepare_timezone(_local_zone())
    elif operation == "switch" and tz is not None and not source_aware and base_tz is not None:
        base = prepare_timezone(base_tz, "base_tz")
    return target, base

def _tz_eager(source: _SeriesT, operation, tz, base_tz=None, naive: _Boolean=False, ambiguous: _Ambiguous="raise", nonexistent: _Nonexistent="raise", *, prefix="Pldt.") -> _SeriesT:
    entry = prefix + {"localize": "tz_localize", "convert": "tz_convert", "switch": "tz_switch", "astimezone": "astimezone"}[operation]
    try:
        naive = _bool_option(naive, entry, "naive")
        _check_policy(ambiguous, nonexistent)
        if operation == "convert":
            policy = _STRICT_POLICY
        else:
            policy, _, _ = _timezone_policy(ambiguous, nonexistent, expression=False)
        if type(source) is _bindings.public or type(source) is pl.Series:
            return cast(_SeriesT, _pldt_timezone_eager(source, operation, tz, base_tz, policy, naive, _timezone_targets))
        receiver = _plain_series(source)
        target, base = _timezone_targets(source, receiver.dtype, operation, tz, base_tz)
        cls = type(source) if isinstance(source, _bindings.public) else _bindings.public
        carrier = _arrow_input(receiver)
        output = _bindings.public if cls is _bindings.public else pl.Series
        result = _pldt_timezone(carrier, output, operation, target, base, policy, naive)
        if carrier is not receiver:
            result = _arrow_result(receiver, carrier, result)
        return cast(_SeriesT, result if cls is _bindings.public else _construct_series(cls, result))
    except Exception as error:
        _raise_argument_context(error, entry, "arguments", None)

def _tz_expr(source, operation, tz, base_tz=None, naive: _Boolean=False, ambiguous: _ExprAmbiguous="raise", nonexistent: _Nonexistent="raise"):
    entry = "Expr.pldt." + {"localize": "tz_localize", "convert": "tz_convert", "switch": "tz_switch", "astimezone": "astimezone"}[operation]
    try:
        naive = _bool_option(naive, entry, "naive")
        _check_policy(ambiguous, nonexistent)
        policy, mask, scalar = _timezone_policy(ambiguous, nonexistent, expression=True)
        target = prepare_timezone(_local_zone() if operation == "astimezone" and tz is None else tz,
                               "targ_tz" if operation == "switch" else "tz")
        # Expr has no input schema yet. Static required fallbacks are frozen now;
        # actual aware execution never reinterprets the source or uses base rules.
        base = None
        if operation == "astimezone":
            base = target if tz is None else prepare_timezone(_local_zone())
        elif operation == "switch" and tz is not None and base_tz is not None:
            base = prepare_timezone(base_tz, "base_tz")
        policy_data = policy.plugin_kwargs()
        kwargs = {"version": _WIRE_VERSION, "operation": operation,
                  "target": None if target is None else target.plugin_kwargs(),
                  "base": None if base is None else base.plugin_kwargs(),
                  "policy": policy_data, "naive": naive, "mask_scalar": scalar}
        ordered = policy_data["ambiguous"] in ("infer", "mask")
        if policy_data["ambiguous"] == "infer" and operation == "localize" and target is not None and target.fixed_seconds is not None:
            ordered = False
        return register_plugin_function(plugin_path=_PLUGIN_PATH, function_name="pldt_timezone",
                                        args=[source] if mask is None else [source, mask],
                                        kwargs=kwargs, is_elementwise=not ordered and mask is None)
    except Exception as error:
        _raise_argument_context(error, entry, "arguments", None)

class _TimezoneMetadata:
    """Whole-column eager metadata; Expr has no implicit schema collection."""

    def _timezone_key(self):
        source = self._series if isinstance(self, _bindings.series) else self
        dtype = _series_dtype(source)
        if dtype.base_type() not in (pl.Date, pl.Datetime):
            raise _own_error(TypeError('requires a Date or Datetime source'), 'data', source)
        return dtype.time_zone if dtype.base_type() is pl.Datetime else None

    @property
    def tzinfo(self) -> _dt.tzinfo | None:
        """Return the normalized timezone encoded by the entire column."""
        try:
            key = self._timezone_key()
            return None if key is None else _named_zone(key)
        except Exception as error:
            _raise_argument_context(error, _entry(self, 'tzinfo'), 'metadata', None)

    @property
    def tz_available(self) -> set[str]:
        """Return region names supported by the bundled native backend."""
        return set(_pldt_available_zones())

    def is_utc(self) -> bool:
        """Return whether the column's actual metadata represents UTC."""
        try:
            key = self._timezone_key()
            return key is not None and key.lower() in _UTC_ALIASES
        except Exception as error:
            _raise_argument_context(error, _entry(self, 'is_utc'), 'metadata', None)

    def is_local(self) -> bool:
        """Compare encoded metadata with the cached process-local zone."""
        try:
            key = self._timezone_key()
            if key is None:
                return False
            source = prepare_timezone(key, None)
        except Exception as error:
            raise _location_error(error, _entry(self, 'is_local'), 'metadata')
        try:
            return source.key == prepare_timezone(_local_zone(), None).key
        except Exception as error:
            raise _location_error(error, _entry(self, 'is_local'), 'local')
