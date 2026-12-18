"""Export dates through the public eager and expression surfaces."""

from __future__ import annotations

import numpy as np
from .._core import opcodes as _op
from polars.plugins import register_plugin_function
from typing import cast
from . import _Boolean, _PLUGIN_PATH, _bindings, pl
from .._core.localization import resolve_timezone as _resolve_zone
from .._core.polars_interop import plain_series as _plain_series
from .state import _arrow_input, _arrow_result, _date_input
from .._native import (
    _pldt_nat_collision,
    _pldt_output,
    _pldt_output_prepare,
    _pldt_python_output,
    _pldt_strftime,
    _strftime_prepare,
)
from ..errors import _own_error, _raise_argument_context
from ..pydt import Pydt


_NUMPY_EXPORT_SUBNS = {"ps": -1, "fs": -2, "as": -3}

def _numpy_export(source: pl.Series, writable: _Boolean, allow_copy: _Boolean,
                  allow_nat_collision: bool) -> np.ndarray:
    """Export the captured owner, retaining its exact validity/collision rules."""
    result = pl.Series.to_numpy(source, writable=writable, allow_copy=allow_copy)  # pyright: ignore[reportArgumentType] -- TY031; see tests/typing/pyright_exceptions.json.
    if not allow_nat_collision:
        row = _pldt_nat_collision(_arrow_input(source))
        if row is not None:
            raise _own_error(OverflowError("valid date collides with the NumPy NaT reserved tick; use Arrow or to_physical with validity, or explicitly set allow_nat_collision=True"), f"data[{row}]", None)
    return result

def _output_operation(owner, code, method, utc: _Boolean=False, sep="T", timespec="auto", locale=None):
    """Prepare one native output plan, preserving a plain result's role."""
    entry = "Pldt." + method
    try:
        context = _pldt_output_prepare(code, utc, sep, timespec, locale, entry)
        if isinstance(owner, _bindings.expr):
            return register_plugin_function(plugin_path=_PLUGIN_PATH, function_name="pldt_output",
                                            args=[owner._expr], kwargs={"prepared": context.plugin_data()},
                                            is_elementwise=True)
        source = _plain_series(owner._series if isinstance(owner, _bindings.series) else owner)
        carrier = _date_input(source, "requires a Date or Datetime source")
        return _arrow_result(source, carrier, _pldt_output(carrier, context, pl.Series))
    except Exception as error:
        _raise_argument_context(error, entry, "arguments", None)

def _python_output(owner, clock=False):
    entry = "Pldt.timetz" if clock else "Pldt.datetime"
    try:
        source = _plain_series(owner._series if isinstance(owner, _bindings.series) else owner)
        key = cast(pl.Datetime, source.dtype).time_zone if source.dtype.base_type() is pl.Datetime else None
        zone = _resolve_zone(key) if key is not None else None
        carrier = _date_input(source, "Python output requires Date or Datetime")
        values = _pldt_python_output(carrier, Pydt, zone, clock)
        result = np.empty(len(values), dtype=object)
        result[:] = values
        return result
    except Exception as error:
        _raise_argument_context(error, entry, "data", None)

class _PythonOutputMethods:
    def datetime(self) -> np.ndarray:
        """Return an object array of Pydt instances (or None for nulls), floored to microseconds.

        Returns
        -------
        np.ndarray
            Object array of Pydt objects preserving timezone and fold, with None
            at null positions. Sub-microsecond digits are floored only at this
            explicit Python export.

        Raises
        ------
        TypeError
            An unsupported source dtype cannot be read as a date column.
        OverflowError
            A date falls outside Python's supported year range (1 through 9999)
            or outside the supported range of its named time zone.

        Examples
        --------
        On a native Polars Series

        >>> import polars as pl
        >>> import rstimes.pldt
        >>> source = pl.Series('event', [1234, None], dtype=pl.Datetime('ns'))
        >>> dates = source.pldt.datetime()
        >>> print(type(dates[0]).__name__, dates[0].isoformat(), dates[1])
        Pydt 1970-01-01T00:00:00.000001 None

        On a Pldt

        >>> from rstimes import Pldt
        >>> type(Pldt([0], unit="ns").datetime()[0]).__name__
        'Pydt'
        """
        return _python_output(self)

    @property
    def timetz(self) -> np.ndarray:
        """Return an object array of datetime.time instances (or None for nulls), keeping timezone and fold.

        Returns
        -------
        np.ndarray
            Object array of Python time objects at microsecond precision,
            preserving timezone and fold, with None at null positions.

        Raises
        ------
        TypeError
            An unsupported source dtype cannot be read as a date column.
        OverflowError
            A date falls outside the supported range of its named time zone.
        """
        return _python_output(self, True)

def _strftime_operation(owner, format):
    entry = "Pldt.strftime"
    try:
        context = _strftime_prepare(format)
        if isinstance(owner, _bindings.expr):
            if not context.native():
                raise _own_error(ValueError("system-locale/platform formats require eager data; use eager strftime or native .dt.strftime"), "format", format)
            return register_plugin_function(plugin_path=_PLUGIN_PATH, function_name="pldt_strftime",
                                            args=[owner._expr], kwargs={"prepared": context.plugin_data()},
                                            is_elementwise=True)
        source = _plain_series(owner._series if isinstance(owner, _bindings.series) else owner)
        zone = None
        if not context.native() and source.dtype.base_type() is pl.Datetime and cast(pl.Datetime, source.dtype).time_zone is not None:
            zone = _resolve_zone(cast(pl.Datetime, source.dtype).time_zone)
        carrier = _date_input(source, "strftime requires a Date or Datetime source")
        return _arrow_result(source, carrier, _pldt_strftime(carrier, context, zone, pl.Series))
    except Exception as error:
        _raise_argument_context(error, entry, "format", format)

class _OutputMethods:
    """Native numerical, date, clock and text outputs without Python row objects."""
    def toseconds(self, utc: _Boolean=False) -> pl.Series | pl.Expr:
        """Return Float64 seconds in local coordinates, or UTC when requested.

        Parameters
        ----------
        utc : bool
            Use UTC coordinates when True; otherwise use local clock coordinates. A naive datetime remains
            timezone-naive.

        Returns
        -------
        pl.Series | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            The utc argument or eager source dtype has an unsupported type.
            On Expr.pldt, invalid Python option types fail when the expression
            is created.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the
            supported range of its named time zone, or the converted value
            exceeds the output numeric capacity.
        polars.exceptions.ComputeError
            On Expr.pldt, unsupported input dtypes fail during planning, and
            regional range errors or numeric overflow fail during select or
            collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Examples
        --------
        On a native Polars Series

        >>> import polars as pl
        >>> import rstimes.pldt
        >>> source = pl.Series('event', [0, None], dtype=pl.Datetime('us', 'Asia/Shanghai'))
        >>> dates = source.pldt.toseconds()
        >>> print(dates.to_list())
        [28800.0, None]

        In a Polars query

        >>> import polars as pl
        >>> import rstimes.pldt
        >>> frame = pl.DataFrame([pl.Series('event', [0, None], dtype=pl.Datetime('us', 'Asia/Shanghai'))])
        >>> expr = pl.col('event').pldt.toseconds()
        >>> dates = frame.select(expr)['event']
        >>> print(dates.to_list())
        [28800.0, None]

        On a Pldt

        >>> from rstimes import Pldt
        >>> x = Pldt(["1970-01-01 08:00:00"], tz="Asia/Shanghai", unit="us")
        >>> x.toseconds().to_list()
        [28800.0]
        >>> x.toseconds(utc=True).to_list()
        [0.0]
        """
        return _output_operation(self, _op.OUTPUT_SECONDS, "toseconds", utc=utc)

    def tomicroseconds(self, utc: _Boolean=False) -> pl.Series | pl.Expr:
        """Return Int64 microseconds, flooring only at this explicit output.

        Parameters
        ----------
        utc : bool
            Use UTC coordinates when True; otherwise use local clock coordinates. A naive datetime remains
            timezone-naive.

        Returns
        -------
        pl.Series | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            The utc argument or eager source dtype has an unsupported type.
            On Expr.pldt, invalid Python option types fail when the expression
            is created.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the
            supported range of its named time zone, or the converted value
            exceeds the output numeric capacity.
        polars.exceptions.ComputeError
            On Expr.pldt, unsupported input dtypes fail during planning, and
            regional range errors or numeric overflow fail during select or
            collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Examples
        --------
        On a native Polars Series

        >>> import polars as pl
        >>> import rstimes.pldt
        >>> source = pl.Series('event', [-1500, None], dtype=pl.Datetime('ns'))
        >>> dates = source.pldt.tomicroseconds()
        >>> print(dates.to_list())
        [-2, None]

        In a Polars query

        >>> import polars as pl
        >>> import rstimes.pldt
        >>> frame = pl.DataFrame([pl.Series('event', [-1500, None], dtype=pl.Datetime('ns'))])
        >>> expr = pl.col('event').pldt.tomicroseconds()
        >>> dates = frame.select(expr)['event']
        >>> print(dates.to_list())
        [-2, None]

        On a Pldt

        >>> from rstimes import Pldt
        >>> Pldt(["1970-01-01 00:00:00.000001"], unit="ns").tomicroseconds().to_list()
        [1]
        """
        return _output_operation(self, _op.OUTPUT_MICROSECONDS, "tomicroseconds", utc=utc)

    def toordinal(self) -> pl.Series | pl.Expr:
        """Return Int64 proleptic Gregorian day ordinals; missing stays null.

        Returns
        -------
        pl.Series | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An unsupported source dtype cannot be read as a date column.
        OverflowError
            A date is outside the supported year range for regional timezone rules.
        polars.exceptions.ComputeError
            A Polars expression can fail during planning or evaluation.

        Notes
        -----
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.
        """
        return _output_operation(self, _op.OUTPUT_ORDINAL, "toordinal")

    def timestamp(self) -> pl.Series | pl.Expr:
        """Return Float64 UTC seconds; naive dates use the process local zone.

        Returns
        -------
        pl.Series | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An unsupported source dtype cannot be read as a date column.
        ValueError
            The process local timezone is unavailable, or a naive time is repeated
            or nonexistent. Use tz_localize with an explicit ambiguous or nonexistent
            policy before calling timestamp().
        OverflowError
            A naive date's local time is outside the supported regional timezone range.
        polars.exceptions.ComputeError
            A Polars expression can fail during planning or evaluation.

        Notes
        -----
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Examples
        --------
        On a native Polars Series

        >>> import polars as pl
        >>> import rstimes.pldt
        >>> source = pl.Series('event', [0, None], dtype=pl.Datetime('us', 'Asia/Shanghai'))
        >>> dates = source.pldt.timestamp()
        >>> print(dates.to_list())
        [0.0, None]

        In a Polars query

        >>> import polars as pl
        >>> import rstimes.pldt
        >>> frame = pl.DataFrame([pl.Series('event', [0, None], dtype=pl.Datetime('us', 'Asia/Shanghai'))])
        >>> expr = pl.col('event').pldt.timestamp()
        >>> dates = frame.select(expr)['event']
        >>> print(dates.to_list())
        [0.0, None]

        On a Pldt

        >>> from rstimes import Pldt
        >>> Pldt(["1970-01-01 08:00:00"], tz="Asia/Shanghai").timestamp().to_list()
        [0.0]
        """
        return _output_operation(self, _op.OUTPUT_TIMESTAMP, "timestamp")

    @property
    def values_naive(self) -> pl.Series | pl.Expr:
        """Return a plain native Datetime column of local wall coordinates.

        Returns
        -------
        pl.Series | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An unsupported source dtype cannot be read as a date column.
        OverflowError
            The local wall time exceeds the current tick unit's capacity,
            or the date is outside the supported regional timezone range.
        polars.exceptions.ComputeError
            A Polars expression can fail during planning or evaluation.

        Notes
        -----
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.
        """
        return _output_operation(self, _op.OUTPUT_NAIVE, "values_naive")

    @property
    def date(self) -> pl.Series | pl.Expr:
        """Return a native Date column, checked against its signed32-day range.

        Returns
        -------
        pl.Series | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An unsupported source dtype cannot be read as a date column.
        OverflowError
            The local date exceeds the native Date type's signed 32-bit day range,
            or the date is outside the supported regional timezone range.
        polars.exceptions.ComputeError
            A Polars expression can fail during planning or evaluation.

        Notes
        -----
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.
        """
        return _output_operation(self, _op.OUTPUT_DATE, "date")

    @property
    def time(self) -> pl.Series | pl.Expr:
        """Return a native Time column retaining the full time-of-day nanoseconds.

        Returns
        -------
        pl.Series | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An unsupported source dtype cannot be read as a date column.
        OverflowError
            A date is outside the supported year range for regional timezone rules.
        polars.exceptions.ComputeError
            A Polars expression can fail during planning or evaluation.

        Notes
        -----
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.
        """
        return _output_operation(self, _op.OUTPUT_TIME, "time")

    def isoformat(self, sep: str='T', timespec: str='auto') -> pl.Series | pl.Expr:
        """Return ISO strings with explicit precision and colon-separated offsets.

        Years are zero-padded to at least four digits, including negative years
        (for example, '-0001-01-01T00:00:00').

        Parameters
        ----------
        sep : str
            Separator between ISO date and time, normally T.
        timespec : str
            auto/hours/minutes/seconds/milliseconds/microseconds/nanoseconds, including the approved
            h/m/min/s/ms/us/ns aliases; uppercase H and M are not accepted.

        Returns
        -------
        pl.Series | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            A formatting option or eager source dtype has an unsupported type.
            On Expr.pldt, invalid Python option types fail when the expression
            is created.
        ValueError
            A formatting option (sep, timespec, format, or locale) is invalid
            or unsupported. On Expr.pldt, invalid Python option values fail
            when the expression is created.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the
            supported range of its named time zone or formatter year bounds.
        polars.exceptions.ComputeError
            On Expr.pldt, unsupported input dtypes fail during planning, and
            regional range or formatting errors fail during select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.
        """
        return _output_operation(self, _op.OUTPUT_ISOFORMAT, "isoformat", sep=sep, timespec=timespec)

    def strftime(self, format: str) -> pl.Series | pl.Expr:
        """Return strings using native numeric/fraction fields or an eager system adapter.

        Parameters
        ----------
        format : str
            Shared strftime format. Bare %Y and %G are zero-padded to at least four digits across both
            native and eager system-fallback paths, including negative years (for example, '-0001').
            %f emits 9 digits for ns and 6 for ms/us; %.1f through %.9f emit a dot
            plus that many truncated/padded digits, and %.0f is empty. System-locale/platform directives
            are eager-only (requiring years 1 through 9999); numeric directives remain native in Expr.

        Returns
        -------
        pl.Series | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            A formatting option or eager source dtype has an unsupported type.
            On Expr.pldt, invalid Python option types fail when the expression
            is created.
        ValueError
            The format string is invalid or uses an eager-only directive in an
            Expr query. On Expr.pldt, invalid format strings fail when the
            expression is created.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the
            supported range of its named time zone or formatter year bounds.
        polars.exceptions.ComputeError
            On Expr.pldt, unsupported input dtypes fail during planning, and
            regional range or formatting errors fail during select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Examples
        --------
        On a native Polars Series

        >>> import polars as pl
        >>> import rstimes.pldt
        >>> source = pl.Series('event', [123_456_789, None], dtype=pl.Datetime('ns'))
        >>> dates = source.pldt.strftime('%f|%.3f|%.0f')
        >>> print(dates.to_list())
        ['123456789|.123|', None]

        In a Polars query

        >>> import polars as pl
        >>> import rstimes.pldt
        >>> frame = pl.DataFrame([pl.Series('event', [123_456_789, None], dtype=pl.Datetime('ns'))])
        >>> expr = pl.col('event').pldt.strftime('%f|%.3f|%.0f')
        >>> dates = frame.select(expr)['event']
        >>> print(dates.to_list())
        ['123456789|.123|', None]

        On a Pldt

        >>> from rstimes import Pldt
        >>> Pldt([123456789], unit="ns").strftime("%f|%.3f|%.0f").to_list()
        ['123456789|.123|']
        """
        return _strftime_operation(self, format)

    def ctime(self) -> pl.Series | pl.Expr:
        """Return English ctime strings, independent of the process locale.

        Years are zero-padded to at least four digits, including negative years
        (for example, '-0001').

        Returns
        -------
        pl.Series | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An unsupported source dtype cannot be read as a date column.
        OverflowError
            A date is outside the supported year range for regional timezone rules.
        polars.exceptions.ComputeError
            A Polars expression can fail during planning or evaluation.

        Notes
        -----
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.
        """
        return _output_operation(self, _op.OUTPUT_CTIME, "ctime")

    def month_name(self, locale: str | None=None) -> pl.Series | pl.Expr:
        """Return compiled CLDR month names; the default language is English.

        Parameters
        ----------
        locale : str or None
            Supported CLDR locale such as en_US or zh_CN; None uses English. This does not change parser
            Configs.

        Returns
        -------
        pl.Series | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            The locale option or eager source dtype has an unsupported type.
            On Expr.pldt, invalid Python option types fail when the expression
            is created.
        ValueError
            The locale identifier is unknown or unsupported. On Expr.pldt,
            invalid locale values fail when the expression is created.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the
            supported range of its named time zone.
        polars.exceptions.ComputeError
            On Expr.pldt, unsupported input dtypes fail during planning, and
            regional range errors fail during select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.
        """
        return _output_operation(self, _op.OUTPUT_MONTH_NAME, "month_name", locale=locale)

    def weekday_name(self, locale: str | None=None) -> pl.Series | pl.Expr:
        """Return compiled CLDR weekday names; the default language is English.

        Parameters
        ----------
        locale : str or None
            Supported CLDR locale such as en_US or zh_CN; None uses English. This does not change parser
            Configs.

        Returns
        -------
        pl.Series | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            The locale option or eager source dtype has an unsupported type.
            On Expr.pldt, invalid Python option types fail when the expression
            is created.
        ValueError
            The locale identifier is unknown or unsupported. On Expr.pldt,
            invalid locale values fail when the expression is created.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the
            supported range of its named time zone.
        polars.exceptions.ComputeError
            On Expr.pldt, unsupported input dtypes fail during planning, and
            regional range errors fail during select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.
        """
        return _output_operation(self, _op.OUTPUT_WEEKDAY_NAME, "weekday_name", locale=locale)

    def tzname(self) -> pl.Series | pl.Expr:
        """Return the native zone abbreviation at each instant, or null if naive.

        Returns
        -------
        pl.Series | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An unsupported source dtype cannot be read as a date column.
        OverflowError
            A date is outside the supported year range for regional timezone rules.
        polars.exceptions.ComputeError
            A Polars expression can fail during planning or evaluation.

        Notes
        -----
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.
        """
        return _output_operation(self, _op.OUTPUT_TZNAME, "tzname")
