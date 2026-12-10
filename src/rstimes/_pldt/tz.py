"""One-time native timezone preparation, independent of date-container classes.

The shared local detector remains iana-time-zone. Native rules come from the
pinned mature Rust IANA database and TZif/POSIX parser on every platform.
No custom operating-system directory or Python resource fallback is maintained.
"""

from __future__ import annotations

from .._core.types import is_text

from datetime import timezone, tzinfo
from functools import lru_cache
from types import GetSetDescriptorType
from typing import TYPE_CHECKING, overload
import zoneinfo

from . import pl
from .._core.localization import resolve_timezone, _UTC_ALIASES
from .._native import _pldt_zone_context, _pldt_named_zone_context, _pldt_native_zone_rules
from ..errors import _own_error, _raise_argument_context

if TYPE_CHECKING:
    from .._native import _PldtZoneContext

_UTC = _pldt_zone_context("UTC", b"", 0)


def _read_key(key: str) -> _PldtZoneContext:
    if type(key) is not str and issubclass(type(key), str):
        key = str.__str__(key)
    if not is_text(key) or not key:
        raise _own_error(ValueError("timezone requires a valid named IANA key"))
    if type(key) is str and key == "UTC":
        return _UTC
    if key.lower() in _UTC_ALIASES:
        return _UTC
    # Validate the real host encoding once, without any date rows.
    pl.Series("", [], dtype=pl.Datetime("us", key))
    return _pldt_named_zone_context(key)


@lru_cache(maxsize=128)
def _cached(zone: zoneinfo.ZoneInfo) -> _PldtZoneContext | None:
    return _named_context(zone)


def _named_context(zone: zoneinfo.ZoneInfo) -> _PldtZoneContext | None:
    """Use standard provenance only after live lookup safety is established."""
    if not _pldt_native_zone_rules(zone, zoneinfo.ZoneInfo, GetSetDescriptorType):
        return None
    return _read_key(zone.key)


def prepare_source_timezone(value: zoneinfo.ZoneInfo) -> _PldtZoneContext | None:
    """Return native rules or None for the real-aware source reader.

    The caller supplies a ZoneInfo source. None requests actual fields/offsets,
    and never authorizes replacing an unverified source with its display key.
    """
    return _cached(value) if type(value) is zoneinfo.ZoneInfo else _named_context(value)


@overload
def prepare_timezone(value: None, parameter: str | None = "tz") -> None: ...
@overload
def prepare_timezone(value: str | tzinfo, parameter: str | None = "tz") -> _PldtZoneContext: ...
@overload
def prepare_timezone(value: object, parameter: str | None = "tz") -> _PldtZoneContext | None: ...
def prepare_timezone(value, parameter: str | None="tz"):
    """Prepare immutable native rules with the caller's actual error role.

    None leaves the role to an implicit-source reader. File-origin rules and
    business overrides are rejected before aliases; aware sources have a
    separate actual-value adapter. Naive/UTC/fixed paths never probe DST.
    """
    if value is None:
        return None
    kind = type(value)
    # These real stdlib values are already resolved. In particular, do not
    # traverse the generic name/pytz boundary again for a ZoneInfo subclass;
    # its complete live capability check below remains mandatory.
    if kind is not timezone and kind is not zoneinfo.ZoneInfo and not issubclass(kind, zoneinfo.ZoneInfo):
        value = resolve_timezone(value, parameter or "tz")
        if value is None:
            return None
        kind = type(value)
    if kind is timezone:
        offset = value.utcoffset(None)
        seconds = offset.days * 86400 + offset.seconds
        if offset.microseconds or seconds % 3600:
            raise _own_error(ValueError("this fixed offset cannot be represented by a Polars timezone; choose an IANA zone or target UTC"), parameter, value)
        if seconds == 0:
            return _UTC
        key = f"Etc/GMT{'-' if seconds > 0 else '+'}{abs(seconds) // 3600}"
        try:
            value = zoneinfo.ZoneInfo(key)
        except zoneinfo.ZoneInfoNotFoundError as error:
            raise _own_error(ValueError("this whole-hour fixed offset has no equivalent supported IANA timezone"), parameter, value) from error
        kind = type(value)
    if not isinstance(value, zoneinfo.ZoneInfo):
        raise _own_error(ValueError("custom tzinfo cannot be encoded in a Polars datetime dtype; choose a named target timezone"), parameter, value)
    try:
        if kind is zoneinfo.ZoneInfo:
            context = _cached(value)
        elif _pldt_native_zone_rules(value, zoneinfo.ZoneInfo, GetSetDescriptorType):
            context = _read_key(value.key)
        else:
            context = None
    except Exception as error:
        if parameter is None:
            raise
        _raise_argument_context(error, "", parameter, value)
    if context is None:
        raise _own_error(ValueError("file-origin or custom target timezone rules cannot be reliably encoded in a Polars datetime dtype; choose a standard named IANA target or convert the aware source to UTC first"), parameter, value)
    return context

import datetime as _dt
import numpy as np
from polars.plugins import register_plugin_function
from typing import cast, overload
from . import _Ambiguous, _Boolean, _ExprAmbiguous, _Nonexistent, _PLUGIN_PATH, _SeriesT, pl
from .. import pldt as _public
from .._core.localization import _UTC_ALIASES, local_timezone as _local_zone, named_timezone as _named_zone
from .._core.polars_interop import plain_series as _plain_series
from .._native import _bool_option, _pldt_available_zones, _pldt_native, _pldt_policies, _pldt_timezone
from ..errors import _own_error, _raise_argument_context
from . import _unit
from .pandas_interop import pandas_types as _pandas_types

if TYPE_CHECKING:
    from . import namespaces as _namespaces
else:
    _namespaces = _public

if TYPE_CHECKING:
    from ..pldt import Pldt


def _as_unit(source: _SeriesT, unit, round_ok: _Boolean, *, entry: str) -> _SeriesT:
    if source.dtype.base_type() not in (pl.Date, pl.Datetime):
        raise _own_error(TypeError("as_unit requires a Date/Datetime source"), "data", source)
    unit = _unit(unit)
    round_ok = _bool_option(round_ok, entry, "round_ok")
    target = type(source) if isinstance(source, _public.Pldt) else _public.Pldt
    if target is _public.Pldt:
        return cast(_SeriesT, _pldt_native(source, _public.Pldt, unit, False, round_ok, as_unit_entry=entry))
    return cast(_SeriesT, target(_pldt_native(source, pl.Series, unit, False, round_ok, as_unit_entry=entry)))

def _timezone_policy(ambiguous: _ExprAmbiguous, nonexistent: _Nonexistent, *, expression):
    kind = type(ambiguous)
    if kind is str or kind is bool:
        return _pldt_policies(ambiguous, nonexistent), None, False
    if issubclass(kind, pl.Expr):
        if not expression:
            raise _own_error(TypeError("ambiguous Expr is only valid in an Expr call"), "ambiguous", ambiguous)
        mask = cast(pl.Expr, ambiguous)
        return _pldt_policies("raise", nonexistent, True), mask, mask.meta.is_scalar()
    if issubclass(kind, np.ndarray):
        column = cast(np.ndarray, ambiguous)
        if column.ndim != 1:
            raise _own_error(ValueError("ambiguous must be one-dimensional"), "ambiguous", ambiguous)
        if column.dtype.kind != "b":
            raise _own_error(TypeError("ambiguous array must have Boolean dtype"), "ambiguous", ambiguous)
        return _pldt_policies(ambiguous, nonexistent), None, False
    pandas = _pandas_types()
    if isinstance(ambiguous, pandas.rejected_policy):
        raise _own_error(TypeError("ambiguous must be one boolean policy or a one-dimensional boolean collection"), "ambiguous", ambiguous)
    if isinstance(ambiguous, pl.Series) and ambiguous.dtype != pl.Boolean:
        raise _own_error(TypeError("ambiguous Series must have Boolean dtype"), "ambiguous", ambiguous)
    return _pldt_policies(ambiguous, nonexistent), None, False

def _tz_eager(source: _SeriesT, operation, tz, base_tz=None, naive: _Boolean=False, ambiguous: _Ambiguous="raise", nonexistent: _Nonexistent="raise") -> _SeriesT:
    entry = "Pldt." + {"localize": "tz_localize", "convert": "tz_convert", "switch": "tz_switch", "astimezone": "astimezone"}[operation]
    try:
        naive = _bool_option(naive, entry, "naive")
        policy, _, _ = _timezone_policy(ambiguous, nonexistent, expression=False)
        receiver = _plain_series(source)
        dtype = receiver.dtype
        if dtype.base_type() not in (pl.Date, pl.Datetime):
            raise _own_error(TypeError("source must be a Date/Datetime column"), "data", source)
        source_aware = dtype.base_type() == pl.Datetime and cast(pl.Datetime, dtype).time_zone is not None
        target = prepare_timezone(_local_zone() if operation == "astimezone" and tz is None else tz,
                               "targ_tz" if operation == "switch" else "tz")
        base = None
        if operation == "astimezone" and not source_aware:
            base = target if tz is None else prepare_timezone(_local_zone())
        elif operation == "switch" and tz is not None and not source_aware and base_tz is not None:
            base = prepare_timezone(base_tz, "base_tz")
        cls = type(source) if isinstance(source, _public.Pldt) else _public.Pldt
        if cls is _public.Pldt:
            return cast(_SeriesT, _pldt_timezone(receiver, _public.Pldt, operation, target, base, policy, naive))
        return cast(_SeriesT, cls(_pldt_timezone(receiver, pl.Series, operation, target, base, policy, naive)))
    except Exception as error:
        _raise_argument_context(error, entry, "arguments", None)

def _tz_expr(source, operation, tz, base_tz=None, naive: _Boolean=False, ambiguous: _ExprAmbiguous="raise", nonexistent: _Nonexistent="raise"):
    entry = "Pldt." + {"localize": "tz_localize", "convert": "tz_convert", "switch": "tz_switch", "astimezone": "astimezone"}[operation]
    try:
        naive = _bool_option(naive, entry, "naive")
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
        kwargs = {"version": 1, "operation": operation,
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
        source = self._series if isinstance(self, _namespaces._SeriesNamespace) else self
        dtype = pl.Series.dtype.fget(source)  # pyright: ignore[reportOptionalCall] -- TY025; see tests/typing/pyright_exceptions.json.
        if dtype.base_type() not in (pl.Date, pl.Datetime):
            raise _own_error(TypeError('requires a Date or Datetime source'), 'data', source)
        return dtype.time_zone if dtype.base_type() is pl.Datetime else None

    @property
    def tzinfo(self) -> _dt.tzinfo | None:
        """Return the normalized timezone encoded by the entire column.

        Returns
        -------
        datetime.tzinfo or None
            None for naive dates, timezone.utc for UTC aliases, or ZoneInfo
            for another supported IANA key. Original object identity is absent
            from Polars metadata, including for empty columns."""
        try:
            key = self._timezone_key()
            return None if key is None else _named_zone(key)
        except Exception as error:
            _raise_argument_context(error, 'Pldt.tzinfo', 'metadata', None)

    @property
    def tz_available(self) -> set[str]:
        """Return region names supported by the bundled native backend.

        Returns
        -------
        set[str]
            A fresh set of supported keys, independent of the system ZoneInfo
            database. This does not resolve the local timezone or read dates."""
        return set(_pldt_available_zones())

    def is_utc(self) -> bool:
        """Return whether the column's actual metadata represents UTC.

        Returns
        -------
        bool
            One boolean for the whole column, also for empty/all-null data.
            This query does not resolve the process-local timezone."""
        try:
            key = self._timezone_key()
            return key is not None and key.lower() in _UTC_ALIASES
        except Exception as error:
            _raise_argument_context(error, 'Pldt.is_utc', 'metadata', None)

    def is_local(self) -> bool:
        """Compare encoded metadata with the cached process-local zone.

        Returns
        -------
        bool
            False for naive dates without detecting a local zone. An aware
            column resolves the shared local service only when this is called;
            a failed lookup raises instead of silently assuming UTC."""
        try:
            key = self._timezone_key()
            return key is not None and prepare_timezone(key).key == prepare_timezone(_local_zone()).key
        except Exception as error:
            _raise_argument_context(error, 'Pldt.is_local', 'metadata', None)
