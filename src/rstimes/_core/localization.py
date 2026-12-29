"""Shared names and timezone boundaries, independent of Pydt and Pddt."""

from __future__ import annotations

from datetime import timezone, tzinfo
from functools import lru_cache
from os import environ
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from typing import overload

from .._native import (
    _TIMEZONE_KEY_MAX_BYTES, _is_tzdata_directory_error, _valid_timezone_key,
    _fixed_offset_to_iana, _local_timezone_identity, _local_timezone_name,
    _localized_name as _localized_name, _publish_local_timezone_identity, _resolve_optional_timezone, _utc_aliases,
)
from ..errors import _own_error, _preview, _raise_argument_context


def _local_error(name: str) -> ValueError:
    return _own_error(ValueError(
        f"local timezone {_preview(name)} is unavailable; provide installed timezone data "
        "or set TZ to a valid IANA name such as 'Asia/Shanghai'"
    ))


def _local_from_name(name: str) -> ZoneInfo | timezone:
    """Validate this backend without reserving the shared successful identity."""
    if not _valid_timezone_key(name):
        raise _local_error(name)
    try:
        return ZoneInfo(name)
    except (KeyError, ValueError) as error:
        if name in ("UTC", "Etc/UTC") and isinstance(error, ZoneInfoNotFoundError):
            return timezone.utc
        raise _local_error(name) from error
    except OSError as error:
        if not _is_tzdata_directory_error(error, name):
            raise
        raise _local_error(name) from error


@lru_cache(maxsize=1)
def local_timezone() -> ZoneInfo | timezone:
    """Resolve the shared first successful identity; failed attempts stay retryable."""
    name = _local_timezone_identity()
    if name is None:
        name = environ.get("TZ")
        if name is None:
            name = _local_timezone_name()
        elif str.__len__(name) > _TIMEZONE_KEY_MAX_BYTES + 1:
            raise _local_error(name)
        else:
            name = str.removeprefix(name, ":")
    zone = _local_from_name(name)
    winner = _publish_local_timezone_identity(name)
    return zone if winner == name else _local_from_name(winner)


_UTC_ALIASES = frozenset(_utc_aliases())


def fixed_offset_to_iana(offset_us: int) -> str | None:
    """Encode a whole-hour offset covered by the IANA Etc/GMT family."""
    return _fixed_offset_to_iana(offset_us)


def _name_error(name: str, original_length: int | None = None) -> ValueError:
    shown = _preview(name, original_length=original_length)
    return _own_error(ValueError(f"timezone name {shown} is invalid or timezone data is unavailable"))


def named_timezone(name: str) -> ZoneInfo | timezone:
    """Reject oversized names before copying subclass text or hashing a cache key."""
    if type(name) is str:
        if not 0 < len(name) <= _TIMEZONE_KEY_MAX_BYTES:
            raise _name_error(name)
    else:
        size = str.__len__(name)
        if not 0 < size <= _TIMEZONE_KEY_MAX_BYTES:
            raise _name_error(str.__getitem__(name, slice(0, 96)), size)
        name = str.__str__(name)
    return _named_timezone(name)


@lru_cache(maxsize=128)
def _named_timezone(name) -> ZoneInfo | timezone:
    """Cache only prepared builtin text, never virtual hash/eq/lower rules."""
    if not _valid_timezone_key(name):
        raise _name_error(name)
    lower = name.lower()
    if lower == "local":
        return local_timezone()
    if lower in _UTC_ALIASES:
        return timezone.utc
    try:
        return ZoneInfo(name)
    except (KeyError, ValueError) as error:
        raise _name_error(name) from error
    except OSError as error:
        if not _is_tzdata_directory_error(error, name):
            raise
        raise _name_error(name) from error


@overload
def resolve_timezone(value: None, parameter: str = "tz") -> None: ...
@overload
def resolve_timezone(value: str | tzinfo, parameter: str = "tz") -> tzinfo: ...
@overload
def resolve_timezone(value: object, parameter: str = "tz") -> tzinfo | None: ...
def resolve_timezone(value, parameter="tz"):
    """Keep valid tzinfo values; convert real named pytz zones only."""
    try:
        if value is None or type(value) is timezone or type(value) is ZoneInfo:
            return value
        if issubclass(type(value), str):
            return named_timezone(value)
        if not issubclass(type(value), tzinfo):
            raise _own_error(TypeError("must be an IANA name, tzinfo, or None"), parameter, value)
        if issubclass(type(value), ZoneInfo):
            return value
        return _resolve_optional_timezone(value, named_timezone)
    except Exception as error:
        _raise_argument_context(error, "", parameter, value)
