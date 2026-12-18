"""Query date attributes and differences."""

from __future__ import annotations

import numpy as np
from .._core import opcodes as _op
from collections.abc import Mapping
from polars.plugins import register_plugin_function
from typing import TYPE_CHECKING, cast
from . import _ExprIntegerInput, _ExprQuerySelection, _PLUGIN_PATH, _WIRE_VERSION, _bindings, pl
from .._core.polars_interop import plain_series as _plain_series
from .state import _arrow_input, _arrow_result, _date_input
from .._core.types import is_text
from .._native import (
    _DIFF_UNITS, _DIFF_INCLUSIVE,
    _bool_option, _pldt_diff, _pldt_diff_numpy, _pldt_diff_objects,
    _pldt_diff_objects_eager, _pldt_query, _pldt_query_clock,
)
from ..errors import _own_error, _raise_argument_context
from .input import _NUMPY_DATE_CODES, _NUMPY_FLOAT_TYPES, _base_array, _pandas_timestamp_column
from .pandas_interop import pandas_types as _pandas_types
from .transform import _component


if TYPE_CHECKING:
    from .._native import _PldtField

_NO_QUERY_TARGET = object()

def _diff_target(value, expression: bool) -> tuple[object, bool, int, tuple[int, int] | None, bool]:
    """Classify targets, snapshotting native ticks with their dtype metadata."""
    pandas = _pandas_types()
    source_type = type(value)
    if issubclass(source_type, (Mapping, set, frozenset, pl.DataFrame, pl.LazyFrame) + pandas.table):
        raise _own_error(TypeError("requires a scalar or a one-dimensional target collection"), "dtobj", value)
    column = issubclass(source_type, pandas.column)
    if column and getattr(value.dtype, "kind", None) == "M":
        array = value.array if issubclass(source_type, pandas.indexed) else value
        arrow = _pandas_timestamp_column(array)
        if arrow is not None:
            return arrow, False, _op.STORAGE_NATIVE, None, False
        unit = array.unit
        if unit not in _NUMPY_DATE_CODES:
            raise _own_error(ValueError("unsupported datetime target unit"), "dtobj", value)
        ticks = _base_array(array.asi8, own=expression)
        target = pl.Series("", ticks) if expression else ticks.tobytes()
        return target, True, _op.STORAGE_NUMPY, (_NUMPY_DATE_CODES[unit], 1), getattr(value.dtype, "tz", None) is not None
    if issubclass(source_type, np.ndarray):
        value = np.asarray(value)
        value = _base_array(value, own=expression or value.dtype.kind != "M")
        column = True
        if value.dtype.kind == "M":
            unit, multiplier = np.datetime_data(value.dtype)
            if unit not in _NUMPY_DATE_CODES:
                raise _own_error(ValueError("unsupported NumPy date target unit"), "dtobj", value)
            ticks = value.view(np.int64)
            target = pl.Series("", ticks) if expression else ticks.tobytes()
            return target, True, _op.STORAGE_NUMPY, (_NUMPY_DATE_CODES[unit], multiplier), False
        if value.dtype.kind == "f" and value.dtype.type not in _NUMPY_FLOAT_TYPES:
            raise _own_error(TypeError("extended floating targets are not supported"), "dtobj", value)
        if value.dtype.kind in "iufbU":
            value = pl.Series("", value.astype(np.float32) if value.dtype == np.dtype("float16") else value)
        source_type = type(value)
    if issubclass(source_type, pl.Series):
        column = True
        value = _plain_series(value)
        if value.dtype.base_type() is not pl.Object:
            return value, False, _op.STORAGE_NATIVE, None, False
    return value, column, _op.STORAGE_BINARY, None, False

def _boundary_difference(owner, dtobj, unit, absolute, inclusive):
    """Count boundaries directly; targets never become an intermediate Pldt."""
    entry = "Pldt.pldt.diff"
    try:
        absolute = _bool_option(absolute, entry, "absolute")
        for name, value in (("unit", unit), ("inclusive", inclusive)):
            if not is_text(value):
                raise _own_error(TypeError("must be a string"), name, value)
        if type(unit) is not str:
            unit = str.__str__(unit)
        if type(inclusive) is not str:
            inclusive = str.__str__(inclusive)
        if unit not in _DIFF_UNITS:
            raise _own_error(ValueError("unit must be Y/Q/M/W/D/h/m/min/s/ms/us/ns"), "unit", unit)
        if inclusive not in _DIFF_INCLUSIVE:
            raise _own_error(ValueError("must be 'one', 'both' or 'neither'"), "inclusive", inclusive)
        expression = isinstance(owner, _bindings.expr)
        source = owner._expr if expression else _plain_series(owner._series if isinstance(owner, _bindings.series) else owner)
        if expression and issubclass(type(dtobj), pl.Expr):
            column = True
            target, scalar, storage, numpy, aware = dtobj, dtobj.meta.is_scalar(), _op.STORAGE_NATIVE, None, False
        else:
            target, column, storage, numpy, aware = _diff_target(dtobj, expression)
            scalar = False
            if expression:
                if storage == _op.STORAGE_BINARY:
                    target, scalar = _pldt_diff_objects(target, column)
                    if scalar and target is not None and owner._expr.meta.is_column():
                        # Slicing or filtering before evaluation can hide a later overflow.
                        return register_plugin_function(
                            plugin_path=_PLUGIN_PATH, function_name="pldt_diff", args=[owner._expr],
                            kwargs={"version": _WIRE_VERSION, "unit": unit, "absolute": absolute,
                                    "inclusive": inclusive, "prepared": target},
                            is_elementwise=False,
                        )
                target = pl.lit(target, dtype=pl.Binary) if scalar else pl.lit(target)
        if expression:
            return register_plugin_function(plugin_path=_PLUGIN_PATH, function_name="pldt_diff",
                                            args=[owner._expr, target], kwargs={"version": _WIRE_VERSION, "unit": unit,
                                                "absolute": absolute, "inclusive": inclusive, "scalar": scalar,
                                                "storage": storage, "numpy": numpy, "aware": aware},
                                            is_elementwise=False)
        series = cast(pl.Series, source)
        carrier = _date_input(series, "boundary diff requires a Date or Datetime source")
        if storage == _op.STORAGE_BINARY:
            result = _pldt_diff_objects_eager(carrier, target, column, unit, absolute, inclusive)
        elif numpy is not None:
            result = _pldt_diff_numpy(carrier, cast(bytes, target), unit, absolute, inclusive, numpy, aware)
        else:
            other = cast(pl.Series, target)
            if other.dtype.is_nested():
                raise _own_error(TypeError("targets require dates, text or numeric seconds; Boolean/duration/binary values are not dates"), "dtobj", other)
            result = _pldt_diff(carrier, _arrow_input(other), unit, absolute, inclusive, scalar, storage, numpy, aware)
        return _arrow_result(series, carrier, result)
    except Exception as error:
        _raise_argument_context(error, entry, "arguments", None)

def _query_operation(owner, code, method, value=_NO_QUERY_TARGET, names=0, parameter=None):
    """Prepare a scalar/strict positional query, emitting only its result."""
    entry = "Pldt." + method
    try:
        expression = isinstance(owner, _bindings.expr)
        source = owner._expr if expression else _plain_series(owner._series if isinstance(owner, _bindings.series) else owner)
        target = None
        scalar = False
        if value is not _NO_QUERY_TARGET:
            if expression and issubclass(type(value), pl.Expr):
                target = cast(pl.Expr, value)
                scalar = target.meta.is_scalar()
            else:
                argument, scalar = _component(value, entry, f"is_{parameter}", 0, parameter, bool(names), eager=not expression)
                target = argument
                if expression:
                    target = pl.lit(target, dtype=pl.Int64) if scalar else pl.lit(target)
        reference = _pldt_query_clock() if code in (_op.QUERY_IS_PAST, _op.QUERY_IS_FUTURE) and (expression or cast(pl.Series, source).len() != cast(pl.Series, source).null_count()) else None
        if expression:
            return register_plugin_function(plugin_path=_PLUGIN_PATH, function_name="pldt_query",
                                            args=[source] if target is None else [source, target],
                                            kwargs={"version": _WIRE_VERSION, "code": code, "entry": entry,
                                                    "scalar": scalar, "reference": reference},
                                            is_elementwise=target is None)
        series = cast(pl.Series, source)
        carrier = _date_input(series, "requires a Date or Datetime source")
        result = _pldt_query(carrier, code, entry, cast("_PldtField | None", target), scalar, reference)
        return result.struct.unnest() if code in (_op.QUERY_TIMEDF, _op.QUERY_UTC_TIMEDF) else _arrow_result(series, carrier, result)
    except Exception as error:
        _raise_argument_context(error, entry, parameter or "arguments", None if value is _NO_QUERY_TARGET else value)

class _QueryMethods:
    """Direct nullable Int64/Boolean queries over actual local date fields."""
    @property
    def year(self) -> pl.Series | pl.Expr:
        """Signed calendar year as a nullable Int64 column.

        Returns
        -------
        pl.Series | pl.Expr
            The signed calendar year as a nullable Int64 Series.
            On Expr.pldt, the expression produces that column in select or collect.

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
        return _query_operation(self, _op.QUERY_YEAR, "year")

    @property
    def month(self) -> pl.Series | pl.Expr:
        """One-based month as a nullable Int64 column.

        Returns
        -------
        pl.Series | pl.Expr
            The month number (1 through 12) as a nullable Int64 Series.
            On Expr.pldt, the expression produces that column in select or collect.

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
        return _query_operation(self, _op.QUERY_MONTH, "month")

    @property
    def day(self) -> pl.Series | pl.Expr:
        """One-based day as a nullable Int64 column.

        Returns
        -------
        pl.Series | pl.Expr
            The day of the month as a nullable Int64 Series.
            On Expr.pldt, the expression produces that column in select or collect.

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
        return _query_operation(self, _op.QUERY_DAY, "day")

    @property
    def hour(self) -> pl.Series | pl.Expr:
        """Hour within the local day as nullable Int64.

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
        return _query_operation(self, _op.QUERY_HOUR, "hour")

    @property
    def minute(self) -> pl.Series | pl.Expr:
        """Minute within the hour as nullable Int64.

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
        return _query_operation(self, _op.QUERY_MINUTE, "minute")

    @property
    def second(self) -> pl.Series | pl.Expr:
        """Second within the minute as nullable Int64.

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
        return _query_operation(self, _op.QUERY_SECOND, "second")

    @property
    def microsecond(self) -> pl.Series | pl.Expr:
        """Microsecond within the second as nullable Int64.

        Returns
        -------
        pl.Series | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An unsupported source dtype cannot be read as a date column.
        polars.exceptions.ComputeError
            A Polars expression can fail during planning or evaluation.

        Notes
        -----
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.
        """
        return _query_operation(self, _op.QUERY_MICROSECOND, "microsecond")

    @property
    def nanosecond(self) -> pl.Series | pl.Expr:
        """Additional nanosecond tail, 0 through 999, as nullable Int64.

        Returns
        -------
        pl.Series | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An unsupported source dtype cannot be read as a date column.
        polars.exceptions.ComputeError
            A Polars expression can fail during planning or evaluation.

        Notes
        -----
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.
        """
        return _query_operation(self, _op.QUERY_NANOSECOND, "nanosecond")

    @property
    def weekday(self) -> pl.Series | pl.Expr:
        """Weekday with Monday 0, as nullable Int64.

        Returns
        -------
        pl.Series | pl.Expr
            The weekday as a nullable Int64 Series, Monday=0 through Sunday=6.
            On Expr.pldt, the expression produces that column in select or collect.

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
        return _query_operation(self, _op.QUERY_WEEKDAY, "weekday")

    @property
    def day_of_year(self) -> pl.Series | pl.Expr:
        """One-based day within the local calendar year.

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
        return _query_operation(self, _op.QUERY_DAY_OF_YEAR, "day_of_year")

    @property
    def days_in_month(self) -> pl.Series | pl.Expr:
        """Number of days in the local calendar month.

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
        return _query_operation(self, _op.QUERY_DAYS_IN_MONTH, "days_in_month")

    @property
    def quarter(self) -> pl.Series | pl.Expr:
        """One-based calendar quarter as nullable Int64.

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
        return _query_operation(self, _op.QUERY_QUARTER, "quarter")

    @property
    def millisecond(self) -> pl.Series | pl.Expr:
        """Millisecond within the second, from 0 through 999.

        Returns
        -------
        pl.Series | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An unsupported source dtype cannot be read as a date column.
        polars.exceptions.ComputeError
            A Polars expression can fail during planning or evaluation.

        Notes
        -----
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.
        """
        return _query_operation(self, _op.QUERY_MILLISECOND, "millisecond")

    @property
    def is_leap_year(self) -> pl.Series | pl.Expr:
        """Whether the local year is leap; source null is False.

        Returns
        -------
        pl.Series | pl.Expr
            A Boolean Series. A null source date gives False.
            On Expr.pldt, the expression produces that column in select or collect.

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
        return _query_operation(self, _op.QUERY_IS_LEAP_YEAR, "is_leap_year")

    def isoyear(self) -> pl.Series | pl.Expr:
        """Get just the ISO week year. It can be negative.

        Returns
        -------
        pl.Series | pl.Expr
            A native Int64 Series with nulls for missing dates, or an expression that produces it.

        Raises
        ------
        TypeError
            An unsupported source dtype cannot be read as a date column.
        OverflowError
            On a Pldt or Series.pldt, a date can fall outside the supported
            range for its named time zone.
        polars.exceptions.ComputeError
            An Expr can be created and infer Int64. If a date falls outside
            the supported range for its named time zone, select or collect
            raises this error when it evaluates that row. Unsupported input
            types can fail during planning.

        Notes
        -----
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.
        """
        return _query_operation(self, _op.QUERY_ISO_YEAR, "isoyear")

    def isoweek(self) -> pl.Series | pl.Expr:
        """One-based ISO week number.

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
        return _query_operation(self, _op.QUERY_ISO_WEEK, "isoweek")

    def isoweekday(self) -> pl.Series | pl.Expr:
        """ISO weekday with Monday 1.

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
        return _query_operation(self, _op.QUERY_ISO_WEEKDAY, "isoweekday")

    def days_in_year(self) -> pl.Series | pl.Expr:
        """Number of days in the local calendar year.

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
        return _query_operation(self, _op.QUERY_DAYS_IN_YEAR, "days_in_year")

    def days_bf_year(self) -> pl.Series | pl.Expr:
        """Days before this calendar year, relative to 0001-01-01.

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
        return _query_operation(self, _op.QUERY_DAYS_BEFORE_YEAR, "days_bf_year")

    def days_in_quarter(self) -> pl.Series | pl.Expr:
        """Number of calendar days in this quarter.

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
        return _query_operation(self, _op.QUERY_DAYS_IN_QUARTER, "days_in_quarter")

    def days_bf_quarter(self) -> pl.Series | pl.Expr:
        """Days in this year before the current quarter.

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
        return _query_operation(self, _op.QUERY_DAYS_BEFORE_QUARTER, "days_bf_quarter")

    def day_of_quarter(self) -> pl.Series | pl.Expr:
        """One-based day in this calendar quarter.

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
        return _query_operation(self, _op.QUERY_DAY_OF_QUARTER, "day_of_quarter")

    def days_bf_month(self) -> pl.Series | pl.Expr:
        """Days in this year before the current month.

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
        return _query_operation(self, _op.QUERY_DAYS_BEFORE_MONTH, "days_bf_month")

    def day_of_month(self) -> pl.Series | pl.Expr:
        """One-based local day of month.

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
        return _query_operation(self, _op.QUERY_DAY_OF_MONTH, "day_of_month")

    def is_year(self, year: _ExprIntegerInput) -> pl.Series | pl.Expr:
        """Match scalar or equal-length integer year targets.

        Parameters
        ----------
        year : integer or one-dimensional integer collection or polars.Expr
            An integer year or a same-length integer column paired by position. A valid
            integer outside the matching range yields False. Strings, booleans and missing targets are invalid.
            Use an integer-valued expression for a target supplied by the query.

        Returns
        -------
        pl.Series | pl.Expr
            An eager Series, or an Expr producing a Boolean column. With a valid target, a null source date yields False.

        Raises
        ------
        TypeError
            Unsupported Python arguments, including a literal None target, fail
            when the expression is created. Eager calls also raise TypeError for a missing target.
        ValueError
            A target value, name, or collection length/shape is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.
        polars.exceptions.ComputeError
            If a target expression with a valid dtype yields a null, Polars raises this
            error while evaluating the rows in select or collect.

        Notes
        -----
        A scalar applies to each row. A target column must have the source length
        and is paired by position. Schema planning checks the input types, and
        a target error can report a position within the evaluated batch.
        """
        return _query_operation(self, _op.QUERY_IS_YEAR, "is_year", year, parameter="year")

    def is_quarter(self, quarter: _ExprIntegerInput) -> pl.Series | pl.Expr:
        """Match scalar or equal-length integer quarter targets.

        Parameters
        ----------
        quarter : integer or one-dimensional integer collection or polars.Expr
            Required scalar or equal-length integer quarter target. Legal nonmatches return False; missing
            targets fail even for source null.

        Returns
        -------
        pl.Series | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An argument or eager source dtype has an unsupported type, or a
            numeric argument received a boolean. On Expr.pldt, invalid Python
            option types fail when the expression is created.
        ValueError
            A target value, name, or collection length or shape is invalid. On
            Expr.pldt, invalid Python option values fail when the expression is
            created.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the
            supported range of its named time zone.
        polars.exceptions.ComputeError
            On Expr.pldt, unsupported input dtypes fail during planning, and
            invalid target values, length mismatches, or regional range errors
            fail during select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.
        """
        return _query_operation(self, _op.QUERY_IS_QUARTER, "is_quarter", quarter, parameter="quarter")

    def is_month(self, month: _ExprQuerySelection) -> pl.Series | pl.Expr:
        """Match integer or saved month names, by position; null is False.

        Parameters
        ----------
        month : integer, name or one-dimensional collection or polars.Expr
            Required month number or name from the default vocabulary. A column pairs by position.

        Returns
        -------
        pl.Series | pl.Expr
            An eager Series, or an Expr producing a Boolean column. With a valid target, a null source date yields False.

        Raises
        ------
        TypeError
            Unsupported Python arguments, including a literal None target, fail
            when the expression is created. Eager calls also raise TypeError for a missing target.
        ValueError
            A target value, name, or collection length/shape is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.
        polars.exceptions.ComputeError
            If a target expression with a valid dtype yields a null, Polars raises this
            error while evaluating the rows in select or collect.

        Notes
        -----
        A scalar applies to each row. A target column must have the source length
        and is paired by position. Schema planning checks the input types, and
        a target error can report a position within the evaluated batch.
        """
        return _query_operation(self, _op.QUERY_IS_MONTH, "is_month", month, 1, "month")

    def is_weekday(self, weekday: _ExprQuerySelection) -> pl.Series | pl.Expr:
        """Test for a local weekday by name or by number, with Monday as 0.

        Parameters
        ----------
        weekday : integer, name or one-dimensional collection or polars.Expr
            Weekday number, with Monday as 0, or a weekday name in the library's default
            vocabulary.

        Returns
        -------
        pl.Series | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An argument or eager source dtype has an unsupported type, or a
            numeric argument received a boolean. On Expr.pldt, invalid Python
            option types fail when the expression is created.
        ValueError
            A target value, name, or collection length or shape is invalid. On
            Expr.pldt, invalid Python option values fail when the expression is
            created.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the
            supported range of its named time zone.
        polars.exceptions.ComputeError
            On Expr.pldt, unsupported input dtypes fail during planning, and
            invalid target values, length mismatches, or regional range errors
            fail during select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.
        """
        return _query_operation(self, _op.QUERY_IS_WEEKDAY, "is_weekday", weekday, 2, "weekday")

    def is_day(self, day: _ExprIntegerInput) -> pl.Series | pl.Expr:
        """Test whether each local day of the month equals the supplied day.

        Parameters
        ----------
        day : integer or one-dimensional integer collection or polars.Expr
            An integer day or a same-length integer column paired by position. A valid
            integer outside the matching range yields False. Strings, booleans and missing targets are invalid.
            Use an integer-valued expression for a target supplied by the query.

        Returns
        -------
        pl.Series | pl.Expr
            An eager Series, or an Expr producing a Boolean column. With a valid target, a null source date yields False.

        Raises
        ------
        TypeError
            Unsupported Python arguments, including a literal None target, fail
            when the expression is created. Eager calls also raise TypeError for a missing target.
        ValueError
            A target value, name, or collection length/shape is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.
        polars.exceptions.ComputeError
            If a target expression with a valid dtype yields a null, Polars raises this
            error while evaluating the rows in select or collect.

        Notes
        -----
        A scalar applies to each row. A target column must have the source length
        and is paired by position. Schema planning checks the input types, and
        a target error can report a position within the evaluated batch.
        """
        return _query_operation(self, _op.QUERY_IS_DAY, "is_day", day, parameter="day")

    def is_long_year(self) -> pl.Series | pl.Expr:
        """Whether the local calendar year contains 53 ISO weeks; null is False.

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
        return _query_operation(self, _op.QUERY_IS_LONG_YEAR, "is_long_year")

    def leap_bt_year(self, year: _ExprIntegerInput) -> pl.Series | pl.Expr:
        """Count leap years between row years and targets, lower inclusive.

        Parameters
        ----------
        year : integer or one-dimensional integer collection or polars.Expr
            Required integer year or an equal-length column of years. Count leap years from the lower year inclusive to the upper year exclusive.

        Returns
        -------
        pl.Series | pl.Expr
            An eager Series, or an Expr producing a nullable integer count. A null source date yields null.

        Raises
        ------
        TypeError
            Unsupported Python arguments, including a literal None target, fail
            when the expression is created. Eager calls also raise TypeError for a missing target.
        ValueError
            A target value, name, or collection length/shape is invalid.
        OverflowError
            The true final result exceeds the current unit/target capacity.
        polars.exceptions.ComputeError
            If a target expression with a valid dtype yields a null, Polars raises this
            error while evaluating the rows in select or collect.

        Notes
        -----
        A scalar applies to each row. A target column must have the source length
        and is paired by position. Schema planning checks the input types, and
        a target error can report a position within the evaluated batch.
        """
        return _query_operation(self, _op.QUERY_LEAP_BETWEEN, "leap_bt_year", year, parameter="year")

    def is_dst(self) -> pl.Series | pl.Expr:
        """Whether the native zone has nonzero DST; naive/null is False.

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
        return _query_operation(self, _op.QUERY_IS_DST, "is_dst")

    def utcoffset_seconds(self) -> pl.Series | pl.Expr:
        """Actual integer UTC offset; naive and missing rows are null.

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
        return _query_operation(self, _op.QUERY_UTC_OFFSET, "utcoffset_seconds")

    def is_past(self) -> pl.Series | pl.Expr:
        """Strictly before one captured reference; Expr captures on creation.

        Returns
        -------
        pl.Series | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An unsupported source dtype cannot be read as a date column.
        polars.exceptions.ComputeError
            A Polars expression can fail during planning or evaluation.

        Notes
        -----
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.
        """
        return _query_operation(self, _op.QUERY_IS_PAST, "is_past")

    def is_future(self) -> pl.Series | pl.Expr:
        """Strictly after one captured reference; Expr captures on creation.

        Returns
        -------
        pl.Series | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An unsupported source dtype cannot be read as a date column.
        polars.exceptions.ComputeError
            A Polars expression can fail during planning or evaluation.

        Notes
        -----
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.
        """
        return _query_operation(self, _op.QUERY_IS_FUTURE, "is_future")

    def isocalendar(self) -> pl.Series | pl.Expr:
        """Get the ISO week year, week number, and weekday for each date.

        Returns
        -------
        pl.Series | pl.Expr
            Pldt and Series.pldt return a native Struct Series with the input
            column name. Expr.pldt builds an expression that produces the same
            Struct. An explicit alias can set the expression's output name.
            The year field uses Int64 and can be negative. The week and day
            fields use UInt32, in that order after year. A missing date gives a
            null result. Weekdays run from Monday (1) to Sunday (7).

        Raises
        ------
        TypeError
            An unsupported source dtype cannot be read as a date column.
        OverflowError
            For eager Pldt and Series.pldt calls, a date can fit in the column
            and still fall outside the supported range of its named time zone.
        polars.exceptions.ComputeError
            A date outside the supported range of its named time zone fails
            during select or collect. Unsupported input types can fail during planning.

        Notes
        -----
        A query error can report the position within its input batch.

        Examples
        --------
        On a Pldt

        >>> from rstimes import Pldt
        >>> dates = Pldt(["0000-01-01", None], unit="us", name="event")
        >>> print(dates.isocalendar().to_list())
        [{'year': -1, 'week': 52, 'day': 6}, None]

        Read the example at https://aresjef.github.io/rsTimes/1.1.2/guides/pldt-operations.html#pldt-extract-iso-week-struct

        On a native Polars Series

        >>> import polars as pl
        >>> import rstimes.pldt
        >>> source = pl.Series("event", ["2021-01-01", None]).str.to_datetime(time_unit="us")
        >>> print(source.pldt.isocalendar().to_list())
        [{'year': 2020, 'week': 53, 'day': 5}, None]

        Read the example at https://aresjef.github.io/rsTimes/1.1.2/guides/pldt-interop-state.html#pldt-series-isocalendar

        In a Polars query

        >>> import polars as pl
        >>> import rstimes.pldt
        >>> source = pl.Series("event", ["2021-01-01", None]).str.to_datetime(time_unit="us")
        >>> frame = source.to_frame()
        >>> expr = pl.col("event").pldt.isocalendar()
        >>> print(frame.lazy().select(expr).collect()["event"].to_list())
        [{'year': 2020, 'week': 53, 'day': 5}, None]

        Read the example at https://aresjef.github.io/rsTimes/1.1.2/guides/expressions-operations.html#expr-iso-field-structure
        """
        return _query_operation(self, _op.QUERY_ISO_CALENDAR, "isocalendar")

    def timedf(self) -> pl.DataFrame | pl.Expr:
        """Read the nine local calendar and clock fields.

        The fields are tm_year, tm_mon, tm_mday, tm_hour, tm_min, tm_sec,
        tm_wday, tm_yday, and tm_isdst. tm_sec is the whole second of the minute.

        Returns
        -------
        pl.DataFrame | pl.Expr
            Pldt and Series.pldt return a Polars DataFrame with nine columns.
            Expr.pldt returns an expression producing one Struct column with nine fields.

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
        return _query_operation(self, _op.QUERY_TIMEDF, "timedf")

    def utctimedf(self) -> pl.DataFrame | pl.Expr:
        """Return UTC time fields; naive fields do not move and DST is zero.

        Returns
        -------
        pl.DataFrame | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An unsupported source dtype cannot be read as a date column.
        polars.exceptions.ComputeError
            A Polars expression can fail during planning or evaluation.

        Notes
        -----
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.
        """
        return _query_operation(self, _op.QUERY_UTC_TIMEDF, "utctimedf")
