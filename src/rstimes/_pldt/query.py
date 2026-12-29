"""Query date attributes and differences."""

from __future__ import annotations

from . import _entry

import numpy as np
from .._core import opcodes as _op
from collections import abc as _abc
from polars.plugins import register_plugin_function
from typing import cast
from . import _ExprIntegerInput, _ExprQuerySelection, _PLUGIN_PATH, _WIRE_VERSION, _bindings, pl
from .._core.polars_interop import plain_series as _plain_series
from .state import _arrow_result, _date_input
from .._core.types import is_text
from .._native import (
    _DIFF_UNITS, _DIFF_INCLUSIVE,
    _pldt_diff, _pldt_diff_numpy, _pldt_diff_objects,
    _pldt_diff_objects_eager, _pldt_query_eager, _pldt_query_clock,
)
from ..errors import _external_error, _own_error, _raise_argument_context
from .input import _column_array, _validated_numeric_kind, _NUMPY_DATE_CODES, _NUMPY_FLOAT_TYPES, _base_array, _pandas_timestamp_column
from .pandas_interop import pandas_types as _pandas_types
from .transform import _component, _eager_component



_NO_QUERY_TARGET = object()

def _diff_target(value, expression: bool) -> tuple[object, bool, int, tuple[int, int] | None, bool]:
    """Classify targets, snapshotting native ticks with their dtype metadata."""
    pandas = _pandas_types()
    source_type = type(value)
    if issubclass(source_type, (bytes, bytearray, memoryview, _abc.Mapping, set, frozenset, pl.DataFrame, pl.LazyFrame) + pandas.table):
        raise _own_error(TypeError("requires a scalar or a one-dimensional target collection"), "dtobj", value)
    column = issubclass(source_type, pandas.column)
    if column:
        try:
            dtype = value.dtype
        except Exception as error:
            raise _external_error(error)
        kind = _validated_numeric_kind(value, "dtobj", dtype=dtype)
        array, array_type = _column_array(value, source_type, pandas)
        array_dtype = dtype
        if array is not value:
            try:
                array_dtype = array.dtype
            except Exception as error:
                raise _external_error(error)
            _validated_numeric_kind(array, "dtobj", dtype=array_dtype)
        value, source_type = array, array_type
        if kind == "M":
            arrow = _pandas_timestamp_column(array, array_dtype)
            if arrow is not None:
                return arrow, False, _op.STORAGE_NATIVE, None, False
            try:
                unit = array.unit
                aware = getattr(dtype, "tz", None) is not None
                raw_ticks = array.asi8
            except Exception as error:
                raise _external_error(error)
            if unit not in _NUMPY_DATE_CODES:
                raise _own_error(ValueError("unsupported datetime target unit"), "dtobj", value)
            ticks = _base_array(raw_ticks, own=expression)
            target = pl.Series("", ticks) if expression else ticks.tobytes()
            return target, True, _op.STORAGE_NUMPY, (_NUMPY_DATE_CODES[unit], 1), aware
    if issubclass(source_type, np.ndarray):
        value = np.asarray(value)
        value = _base_array(value, own=expression or value.dtype.kind != "M", parameter="dtobj")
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
        if source_type is _bindings.public or value.dtype.base_type() is not pl.Object:
            return value, False, _op.STORAGE_NATIVE, None, False
    return value, column, _op.STORAGE_BINARY, None, False

def _boundary_difference(owner, dtobj, unit, absolute, inclusive):
    """Count boundaries directly; targets never become an intermediate Pldt."""
    entry = "Expr.pldt.diff" if isinstance(owner, _bindings.expr) else "Series.pldt.diff"
    try:
        if type(absolute) is np.bool_:
            absolute = bool(absolute)
        elif type(absolute) is not bool:
            raise _own_error(TypeError("must be a boolean"), "absolute", absolute)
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
        actual = owner._series if isinstance(owner, _bindings.series) else owner
        source = owner._expr if expression else _plain_series(actual)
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
        carrier = _date_input(series, actual)
        if storage == _op.STORAGE_BINARY:
            result = _pldt_diff_objects_eager(carrier, target, column, unit, absolute, inclusive)
        elif numpy is not None:
            result = _pldt_diff_numpy(carrier, cast(bytes, target), unit, absolute, inclusive, numpy, aware)
        else:
            other = cast(pl.Series, target)
            result = _pldt_diff(carrier, _date_input(other, dtobj), unit, absolute, inclusive, scalar, storage, numpy, aware)
        return _arrow_result(series, carrier, result)
    except Exception as error:
        _raise_argument_context(error, entry, "arguments", None)

def _query_operation(owner, code, method, value=_NO_QUERY_TARGET, names=0, parameter=None):
    """Prepare a scalar/strict positional query, emitting only its result."""
    entry = _entry(owner, method)
    try:
        expression = isinstance(owner, _bindings.expr)
        actual = owner._series if isinstance(owner, _bindings.series) else owner
        if not expression:
            return _pldt_query_eager(actual, code, entry, value, _eager_component, _pldt_query_clock)
        source = owner._expr
        target = None
        scalar = False
        if value is not _NO_QUERY_TARGET:
            if issubclass(type(value), pl.Expr):
                target = cast(pl.Expr, value)
                scalar = target.meta.is_scalar()
            else:
                argument, scalar = _component(value, entry, f"is_{parameter}", 0, parameter, bool(names))
                target = pl.lit(argument, dtype=pl.Int64) if scalar else pl.lit(argument)
        reference = _pldt_query_clock() if code in (_op.QUERY_IS_PAST, _op.QUERY_IS_FUTURE) else None
        return register_plugin_function(plugin_path=_PLUGIN_PATH, function_name="pldt_query",
                                        args=[source] if target is None else [source, target],
                                        kwargs={"version": _WIRE_VERSION, "code": code, "entry": entry,
                                                "scalar": scalar, "reference": reference},
                                        is_elementwise=target is None)
    except Exception as error:
        _raise_argument_context(error, entry, parameter or "arguments", None if value is _NO_QUERY_TARGET else value)

class _QueryMethods:
    """Direct nullable Int64/Boolean queries over actual local date fields."""
    @property
    def year(self) -> pl.Series | pl.Expr:
        """Signed calendar year as a nullable Int64 column."""
        return _query_operation(self, _op.QUERY_YEAR, "year")

    @property
    def month(self) -> pl.Series | pl.Expr:
        """One-based month as a nullable Int64 column."""
        return _query_operation(self, _op.QUERY_MONTH, "month")

    @property
    def day(self) -> pl.Series | pl.Expr:
        """One-based day as a nullable Int64 column."""
        return _query_operation(self, _op.QUERY_DAY, "day")

    @property
    def hour(self) -> pl.Series | pl.Expr:
        """Hour within the local day as nullable Int64."""
        return _query_operation(self, _op.QUERY_HOUR, "hour")

    @property
    def minute(self) -> pl.Series | pl.Expr:
        """Minute within the hour as nullable Int64."""
        return _query_operation(self, _op.QUERY_MINUTE, "minute")

    @property
    def second(self) -> pl.Series | pl.Expr:
        """Second within the minute as nullable Int64."""
        return _query_operation(self, _op.QUERY_SECOND, "second")

    @property
    def microsecond(self) -> pl.Series | pl.Expr:
        """Microsecond within the second as nullable Int64."""
        return _query_operation(self, _op.QUERY_MICROSECOND, "microsecond")

    @property
    def nanosecond(self) -> pl.Series | pl.Expr:
        """Additional nanosecond tail, 0 through 999, as nullable Int64."""
        return _query_operation(self, _op.QUERY_NANOSECOND, "nanosecond")

    @property
    def weekday(self) -> pl.Series | pl.Expr:
        """Weekday with Monday 0, as nullable Int64."""
        return _query_operation(self, _op.QUERY_WEEKDAY, "weekday")

    @property
    def day_of_year(self) -> pl.Series | pl.Expr:
        """One-based day within the local calendar year."""
        return _query_operation(self, _op.QUERY_DAY_OF_YEAR, "day_of_year")

    @property
    def days_in_month(self) -> pl.Series | pl.Expr:
        """Number of days in the local calendar month."""
        return _query_operation(self, _op.QUERY_DAYS_IN_MONTH, "days_in_month")

    @property
    def quarter(self) -> pl.Series | pl.Expr:
        """One-based calendar quarter as nullable Int64."""
        return _query_operation(self, _op.QUERY_QUARTER, "quarter")

    @property
    def millisecond(self) -> pl.Series | pl.Expr:
        """Millisecond within the second, from 0 through 999."""
        return _query_operation(self, _op.QUERY_MILLISECOND, "millisecond")

    @property
    def is_leap_year(self) -> pl.Series | pl.Expr:
        """Whether the local year is leap; source null is False."""
        return _query_operation(self, _op.QUERY_IS_LEAP_YEAR, "is_leap_year")

    def isoyear(self) -> pl.Series | pl.Expr:
        """Get just the ISO week year. It can be negative."""
        return _query_operation(self, _op.QUERY_ISO_YEAR, "isoyear")

    def isoweek(self) -> pl.Series | pl.Expr:
        """One-based ISO week number."""
        return _query_operation(self, _op.QUERY_ISO_WEEK, "isoweek")

    def isoweekday(self) -> pl.Series | pl.Expr:
        """ISO weekday with Monday 1."""
        return _query_operation(self, _op.QUERY_ISO_WEEKDAY, "isoweekday")

    def days_in_year(self) -> pl.Series | pl.Expr:
        """Number of days in the local calendar year."""
        return _query_operation(self, _op.QUERY_DAYS_IN_YEAR, "days_in_year")

    def days_bf_year(self) -> pl.Series | pl.Expr:
        """Days before this calendar year, relative to 0001-01-01."""
        return _query_operation(self, _op.QUERY_DAYS_BEFORE_YEAR, "days_bf_year")

    def days_in_quarter(self) -> pl.Series | pl.Expr:
        """Number of calendar days in this quarter."""
        return _query_operation(self, _op.QUERY_DAYS_IN_QUARTER, "days_in_quarter")

    def days_bf_quarter(self) -> pl.Series | pl.Expr:
        """Days in this year before the current quarter."""
        return _query_operation(self, _op.QUERY_DAYS_BEFORE_QUARTER, "days_bf_quarter")

    def day_of_quarter(self) -> pl.Series | pl.Expr:
        """One-based day in this calendar quarter."""
        return _query_operation(self, _op.QUERY_DAY_OF_QUARTER, "day_of_quarter")

    def days_bf_month(self) -> pl.Series | pl.Expr:
        """Days in this year before the current month."""
        return _query_operation(self, _op.QUERY_DAYS_BEFORE_MONTH, "days_bf_month")

    def day_of_month(self) -> pl.Series | pl.Expr:
        """One-based local day of month."""
        return _query_operation(self, _op.QUERY_DAY_OF_MONTH, "day_of_month")

    def is_year(self, year: _ExprIntegerInput) -> pl.Series | pl.Expr:
        """Match scalar or equal-length integer year targets."""
        return _query_operation(self, _op.QUERY_IS_YEAR, "is_year", year, parameter="year")

    def is_quarter(self, quarter: _ExprIntegerInput) -> pl.Series | pl.Expr:
        """Match scalar or equal-length integer quarter targets."""
        return _query_operation(self, _op.QUERY_IS_QUARTER, "is_quarter", quarter, parameter="quarter")

    def is_month(self, month: _ExprQuerySelection) -> pl.Series | pl.Expr:
        """Match integer or saved month names, by position; null is False."""
        return _query_operation(self, _op.QUERY_IS_MONTH, "is_month", month, 1, "month")

    def is_weekday(self, weekday: _ExprQuerySelection) -> pl.Series | pl.Expr:
        """Test for a local weekday by name or by number, with Monday as 0."""
        return _query_operation(self, _op.QUERY_IS_WEEKDAY, "is_weekday", weekday, 2, "weekday")

    def is_day(self, day: _ExprIntegerInput) -> pl.Series | pl.Expr:
        """Test whether each local day of the month equals the supplied day."""
        return _query_operation(self, _op.QUERY_IS_DAY, "is_day", day, parameter="day")

    def is_long_year(self) -> pl.Series | pl.Expr:
        """Whether the local calendar year contains 53 ISO weeks; null is False."""
        return _query_operation(self, _op.QUERY_IS_LONG_YEAR, "is_long_year")

    def leap_bt_year(self, year: _ExprIntegerInput) -> pl.Series | pl.Expr:
        """Count leap years between row years and targets, lower inclusive."""
        return _query_operation(self, _op.QUERY_LEAP_BETWEEN, "leap_bt_year", year, parameter="year")

    def is_dst(self) -> pl.Series | pl.Expr:
        """Whether the native zone has nonzero DST; naive/null is False."""
        return _query_operation(self, _op.QUERY_IS_DST, "is_dst")

    def utcoffset_seconds(self) -> pl.Series | pl.Expr:
        """Actual integer UTC offset; naive and missing rows are null."""
        return _query_operation(self, _op.QUERY_UTC_OFFSET, "utcoffset_seconds")

    def is_past(self) -> pl.Series | pl.Expr:
        """Strictly before one captured reference; Expr captures on creation."""
        return _query_operation(self, _op.QUERY_IS_PAST, "is_past")

    def is_future(self) -> pl.Series | pl.Expr:
        """Strictly after one captured reference; Expr captures on creation."""
        return _query_operation(self, _op.QUERY_IS_FUTURE, "is_future")

    def isocalendar(self) -> pl.Series | pl.Expr:
        """Get the ISO week year, week number, and weekday for each date."""
        return _query_operation(self, _op.QUERY_ISO_CALENDAR, "isocalendar")

    def timedf(self) -> pl.DataFrame | pl.Expr:
        """Read the nine local calendar and clock fields."""
        return _query_operation(self, _op.QUERY_TIMEDF, "timedf")

    def utctimedf(self) -> pl.DataFrame | pl.Expr:
        """Return UTC time fields; naive fields do not move and DST is zero."""
        return _query_operation(self, _op.QUERY_UTC_TIMEDF, "utctimedf")
