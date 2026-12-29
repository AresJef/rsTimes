"""Export dates through the public eager and expression surfaces."""

from __future__ import annotations

from . import _entry

import numpy as np
from .._core import opcodes as _op
from polars.plugins import register_plugin_function
from typing import cast
from . import _Boolean, _Timespec, _PLUGIN_PATH, _bindings, pl
from .._core.localization import resolve_timezone as _resolve_zone
from .._core.polars_interop import plain_series as _plain_series
from .state import _arrow_input, _date_input
from .._native import (
    _pldt_nat_collision,
    _pldt_output_eager,
    _pldt_output_prepare,
    _pldt_python_output,
    _pldt_strftime_eager,
    _strftime_prepare,
)
from ..errors import _location_error, _own_error, _raise_argument_context
from ..pydt import Pydt


_NUMPY_EXPORT_SUBNS = {"ps": -1, "fs": -2, "as": -3}

def _numpy_export(source: pl.Series, writable: _Boolean, allow_copy: _Boolean,
                  allow_nat_collision: bool) -> np.ndarray:
    """Export the captured owner, retaining its exact validity/collision rules."""
    result = pl.Series.to_numpy(source, writable=writable, allow_copy=allow_copy)  # pyright: ignore[reportArgumentType] -- TY031; see tests/typing/pyright_exceptions.json.
    if not allow_nat_collision:
        row = _pldt_nat_collision(_arrow_input(source))
        if row is not None:
            raise _location_error(_own_error(OverflowError("valid date collides with the NumPy NaT reserved tick; use Arrow or to_physical with validity, or explicitly set allow_nat_collision=True")), "", f"data[{row}]")
    return result

def _output_operation(owner, code, method, utc: _Boolean=False, sep="T", timespec="auto", locale=None):
    """Prepare one native output plan, preserving a plain result's role."""
    entry = _entry(owner, method)
    try:
        if isinstance(owner, _bindings.expr):
            context = _pldt_output_prepare(code, utc, sep, timespec, locale, entry)
            return register_plugin_function(plugin_path=_PLUGIN_PATH, function_name="pldt_output",
                                            args=[owner._expr], kwargs={"prepared": context.plugin_data()},
                                            is_elementwise=True)
        actual = owner._series if isinstance(owner, _bindings.series) else owner
        return _pldt_output_eager(actual, code, utc, sep, timespec, locale, entry)
    except Exception as error:
        _raise_argument_context(error, entry, "arguments", None)

def _python_output(owner, clock=False):
    entry = _entry(owner, "timetz" if clock else "datetime")
    try:
        actual = owner._series if isinstance(owner, _bindings.series) else owner
        source = _plain_series(actual)
        key = cast(pl.Datetime, source.dtype).time_zone if source.dtype.base_type() is pl.Datetime else None
        zone = _resolve_zone(key) if key is not None else None
        carrier = _date_input(source, actual)
        values = _pldt_python_output(carrier, Pydt, zone, clock)
        result = np.empty(len(values), dtype=object)
        result[:] = values
        return result
    except Exception as error:
        _raise_argument_context(error, entry, "data", None)

class _PythonOutputMethods:
    def datetime(self) -> np.ndarray:
        """Return an object array of Pydt instances (or None for nulls), floored to microseconds."""
        return _python_output(self)

    @property
    def timetz(self) -> np.ndarray:
        """Return an object array of datetime.time instances (or None for nulls), keeping timezone and fold."""
        return _python_output(self, True)

def _strftime_operation(owner, format):
    entry = _entry(owner, "strftime")
    try:
        context = _strftime_prepare(format)
        if isinstance(owner, _bindings.expr):
            if not context.native():
                raise _own_error(ValueError("system-locale/platform formats require eager data; use eager strftime or native .dt.strftime"), "format", format)
            return register_plugin_function(plugin_path=_PLUGIN_PATH, function_name="pldt_strftime",
                                            args=[owner._expr], kwargs={"prepared": context.plugin_data()},
                                            is_elementwise=True)
        actual = owner._series if isinstance(owner, _bindings.series) else owner
        return _pldt_strftime_eager(actual, context, _resolve_zone)
    except Exception as error:
        _raise_argument_context(error, entry, "format", format)

class _OutputMethods:
    """Native numerical, date, clock and text outputs without Python row objects."""
    def toseconds(self, utc: _Boolean=False) -> pl.Series | pl.Expr:
        """Return Float64 seconds in local coordinates, or UTC when requested."""
        return _output_operation(self, _op.OUTPUT_SECONDS, "toseconds", utc=utc)

    def tomicroseconds(self, utc: _Boolean=False) -> pl.Series | pl.Expr:
        """Return Int64 microseconds, flooring only at this explicit output."""
        return _output_operation(self, _op.OUTPUT_MICROSECONDS, "tomicroseconds", utc=utc)

    def toordinal(self) -> pl.Series | pl.Expr:
        """Return Int64 proleptic Gregorian day ordinals; missing stays null."""
        return _output_operation(self, _op.OUTPUT_ORDINAL, "toordinal")

    def timestamp(self) -> pl.Series | pl.Expr:
        """Return Float64 UTC seconds; naive dates use the process local zone."""
        return _output_operation(self, _op.OUTPUT_TIMESTAMP, "timestamp")

    @property
    def values_naive(self) -> pl.Series | pl.Expr:
        """Return a plain native Datetime column of local wall coordinates."""
        return _output_operation(self, _op.OUTPUT_NAIVE, "values_naive")

    @property
    def date(self) -> pl.Series | pl.Expr:
        """Return a native Date column, checked against its signed32-day range."""
        return _output_operation(self, _op.OUTPUT_DATE, "date")

    @property
    def time(self) -> pl.Series | pl.Expr:
        """Return a native Time column retaining the full time-of-day nanoseconds."""
        return _output_operation(self, _op.OUTPUT_TIME, "time")

    def isoformat(self, sep: str='T', timespec: _Timespec='auto') -> pl.Series | pl.Expr:
        """Return ISO strings with explicit precision and colon-separated offsets."""
        return _output_operation(self, _op.OUTPUT_ISOFORMAT, "isoformat", sep=sep, timespec=timespec)

    def strftime(self, format: str) -> pl.Series | pl.Expr:
        """Return strings using native numeric/fraction fields or an eager system adapter."""
        return _strftime_operation(self, format)

    def ctime(self) -> pl.Series | pl.Expr:
        """Return English ctime strings, independent of the process locale."""
        return _output_operation(self, _op.OUTPUT_CTIME, "ctime")

    def month_name(self, locale: str | None=None) -> pl.Series | pl.Expr:
        """Return compiled CLDR month names; the default language is English."""
        return _output_operation(self, _op.OUTPUT_MONTH_NAME, "month_name", locale=locale)

    def weekday_name(self, locale: str | None=None) -> pl.Series | pl.Expr:
        """Return compiled CLDR weekday names; the default language is English."""
        return _output_operation(self, _op.OUTPUT_WEEKDAY_NAME, "weekday_name", locale=locale)

    def tzname(self) -> pl.Series | pl.Expr:
        """Return the native zone abbreviation at each instant, or null if naive."""
        return _output_operation(self, _op.OUTPUT_TZNAME, "tzname")
