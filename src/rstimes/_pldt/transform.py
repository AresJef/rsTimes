"""Transform Polars date columns and expressions."""

from __future__ import annotations

import numpy as np
from .._core import opcodes as _op
from collections.abc import Mapping
from polars.plugins import register_plugin_function
from typing import TYPE_CHECKING, cast, overload
from . import (
    _ExprAmbiguous,
    _ExprIntegerInput,
    _ExprOptionalField,
    _ExprSelection,
    _Nonexistent,
    _PLUGIN_PATH,
    _PldtT,
    _WIRE_VERSION,
    _bindings,
    pl,
)
from .._core.polars_interop import plain_series as _plain_series
from .._native import (
    _date_transform_roles,
    _pldt_binary,
    _pldt_component_column,
    _pldt_component_objects,
    _pldt_operand_column,
    _pldt_operand_objects,
    _pldt_operand_ticks,
    _pldt_scalar_callback,
    _pldt_transform,
)
from ..errors import _location_error, _own_error, _raise_argument_context
from .input import _NUMPY_DATE_CODES, _arrow_input, _base_array, _pandas_timestamp_column
from .pandas_interop import pandas_types as _pandas_types
from .state import _named_result
from .tz import _timezone_policy, prepare_timezone as _prepare_zone

if TYPE_CHECKING:
    from .._backend_types import _PandasDateTicks, _PandasTicks
    from .._native import _PldtField
    from ..pldt import Pldt
    from .namespaces import _ExprNamespace, _SeriesNamespace


def _bind_annotations() -> None:
    """Resolve postponed annotations in this module's own namespace."""
    if not TYPE_CHECKING:
        global Pldt, _SeriesNamespace, _ExprNamespace
        Pldt = _bindings.public
        _SeriesNamespace = _bindings.series
        _ExprNamespace = _bindings.expr


_UNCHANGED_ZONE = object()
_TRANSFORM_ROLES: dict[str, tuple[tuple[str, bool], ...]] = {}

def _component(value, entry, transform, field, parameter, names, *, eager=False) -> tuple[pl.Series | _PldtField | int | None, bool]:
    """Read a modification parameter once, preserving None and owning literals."""
    pandas = _pandas_types()
    source_type = type(value)
    if issubclass(source_type, (Mapping, set, frozenset, pl.DataFrame, pl.LazyFrame, pl.Expr) + pandas.table):
        raise _own_error(TypeError("requires a scalar or one-dimensional field collection"), parameter, value)
    column = issubclass(source_type, pandas.column)
    if issubclass(source_type, np.ndarray):
        value = _base_array(value)
        column = True
        if value.dtype.kind in "iu":
            value = pl.Series(parameter, value)
        # Unicode names need the indexed object bridge before UTF-8 conversion.
        elif value.dtype.kind != "O" and not (names and value.dtype.kind == "U"):
            raise _own_error(TypeError("requires integer fields, not Boolean or floating dtype"), parameter, value)
        source_type = type(value)
    if issubclass(source_type, pandas.column):
        dtype_kind = getattr(value.dtype, "kind", None)
        if dtype_kind not in ("i", "u", "O", "U", "T"):
            raise _own_error(TypeError("requires integer fields or supported selector names"), parameter, value)
    if issubclass(source_type, pl.Series):
        value = _plain_series(value)
        column = True
        if value.dtype.base_type() is not pl.Object:
            # Child field names also cross the Arrow C schema boundary.
            if value.dtype.is_nested():
                error = _own_error(TypeError(
                    "requires integer fields, not Boolean/float/date/duration values; "
                    "only optional selectors accept saved names"
                ))
                raise _location_error(error, entry, parameter)
            return _pldt_component_column(_arrow_input(value), transform, field, entry, eager), False
    return _pldt_component_objects(value, column, transform, field, entry, eager)

@overload
def _date_operation(owner: _PldtT, kind: object, components: object, method: object, *, tzinfo: object=_UNCHANGED_ZONE, ambiguous: _ExprAmbiguous='raise', nonexistent: _Nonexistent='raise') -> _PldtT:
    ...

@overload
def _date_operation(owner: _SeriesNamespace, kind: object, components: object, method: object, *, tzinfo: object=_UNCHANGED_ZONE, ambiguous: _ExprAmbiguous='raise', nonexistent: _Nonexistent='raise') -> Pldt:
    ...

@overload
def _date_operation(owner: _ExprNamespace, kind: object, components: object, method: object, *, tzinfo: object=_UNCHANGED_ZONE, ambiguous: _ExprAmbiguous='raise', nonexistent: _Nonexistent='raise') -> pl.Expr:
    ...

@overload
def _date_operation(owner: object, kind: object, components: object, method: object, *, tzinfo: object=_UNCHANGED_ZONE, ambiguous: _ExprAmbiguous='raise', nonexistent: _Nonexistent='raise') -> Pldt | pl.Expr:
    ...

def _date_operation(owner, kind, components, method, *, tzinfo=_UNCHANGED_ZONE,
                    ambiguous: _ExprAmbiguous="raise", nonexistent: _Nonexistent="raise"):
    """Prepare roles once and enter one native Series/Expr calendar kernel."""
    entry = "Pldt." + method
    try:
        expression = isinstance(owner, _bindings.expr)
        source = owner._expr if expression else _plain_series(owner._series if isinstance(owner, _bindings.series) else owner)
        replace_zone = tzinfo is not _UNCHANGED_ZONE
        target = _prepare_zone(tzinfo, "tzinfo") if replace_zone else None
        if kind == "replace":
            policy, mask, mask_scalar = _timezone_policy(ambiguous, nonexistent, expression=expression)
        else:
            policy, mask, mask_scalar = None, None, False
        args, scalars = [], []
        has_expr_component = False
        increment = kind in ("add", "sub")
        zero = None
        roles = _TRANSFORM_ROLES.get(kind) or _TRANSFORM_ROLES.setdefault(kind, tuple(_date_transform_roles(kind)))
        for field, (value, (parameter, names)) in enumerate(zip(components, roles, strict=True)):
            if increment and type(value) is int and value == 0:
                if zero is None:
                    # Every increment role accepts the same required integer.
                    zero = pl.lit(0, dtype=pl.Int64) if expression else _component(value, entry, kind, field, parameter, names, eager=True)[0]
                argument, scalar = zero, True
            elif issubclass(type(value), pl.Expr):
                has_expr_component = True
                if not expression:
                    raise _own_error(TypeError("Expr fields require the Expr namespace"), parameter, value)
                argument = cast(pl.Expr, value)
                scalar = argument.meta.is_scalar()
            else:
                argument, scalar = _component(value, entry, kind, field, parameter, names, eager=not expression)
                if expression:
                    argument = pl.lit(argument, dtype=pl.Int64) if scalar else pl.lit(argument)
            args.append(argument)
            scalars.append(scalar)
        if expression:
            options = {"version": _WIRE_VERSION, "kind": kind, "entry": entry, "scalars": scalars,
                       "target": None if target is None else target.plugin_kwargs(),
                       "replace_zone": replace_zone, "policy": None if policy is None else policy.plugin_kwargs(),
                       "mask_scalar": mask_scalar}
            if mask is not None:
                args.append(mask)
            # Only basic columns prove row-wise input without a schema.
            # Selectors and composed sources retain the general plugin path.
            return register_plugin_function(plugin_path=_PLUGIN_PATH, function_name="pldt_transform",
                                            args=[source, *args], kwargs=options,
                                            is_elementwise=all(scalars) and not has_expr_component
                                            and mask is None and (options["policy"] is None or options["policy"]["ambiguous"] not in ("infer", "mask"))
                                            and cast(pl.Expr, source).meta.is_column())
        cls = type(owner._series) if isinstance(owner, _bindings.series) and isinstance(owner._series, _bindings.public) else type(owner) if isinstance(owner, _bindings.public) else _bindings.public
        series = cast(pl.Series, source)
        if series.dtype.is_nested():
            raise _own_error(TypeError("requires a Datetime source; use parse/fromdate first for field replacement"))
        carrier = _arrow_input(series)
        result = _pldt_transform(carrier, cast("list[_PldtField]", args),
                                _bindings.public if cls is _bindings.public else pl.Series, kind, entry, target, replace_zone, policy)
        if carrier is not series:
            result = _named_result(series, result, series.name)
        return result if cls is _bindings.public else cls(result)
    except Exception as error:
        _raise_argument_context(error, entry, "arguments", None)

def _prepare_arithmetic(other, entry, subtract, reflected=False, named=False):
    """Read real temporal metadata without extracting Python date scalars."""
    pandas = _pandas_types()
    source_type = type(other)
    if issubclass(source_type, (pl.Expr, Mapping, set, frozenset, pl.DataFrame, pl.LazyFrame) + pandas.table):
        if named:
            raise _own_error(TypeError("requires actual Delta values or a one-dimensional Delta collection; dynamic Expr operands are unsupported"), "delta", other)
        return None
    column = False
    if issubclass(source_type, pandas.column):
        column = True
        array = other.array if issubclass(source_type, pandas.indexed) else other
        array_type = type(array)
        if issubclass(array_type, pandas.datetime_array + pandas.timedelta_array):
            storage = "M" if issubclass(array_type, pandas.datetime_array) else "m"
            if named:
                raise _own_error(TypeError("requires actual Delta values"), "delta", other)
            # The actual cached class test proves the structural storage API.
            array = cast("_PandasTicks", array)
            unit = array.unit
            data = _base_array(array.asi8)
            return _pldt_operand_ticks(pl.Series("", data), storage, _NUMPY_DATE_CODES[unit], 1,
                                       storage == "M" and cast("_PandasDateTicks", array).tz is not None, True)
        arrow = _pandas_timestamp_column(array)
        other = array if arrow is None else arrow
        source_type = type(other)
    if issubclass(source_type, np.ndarray):
        other = _base_array(other)
        column = True
        if other.dtype.kind in "Mm":
            if named:
                raise _own_error(TypeError("requires actual Delta values"), "delta", other)
            unit, multiplier = np.datetime_data(other.dtype)
            if unit not in _NUMPY_DATE_CODES:
                raise _own_error(ValueError("temporal units must be years through nanoseconds"), "other", other)
            return _pldt_operand_ticks(pl.Series("", other.view(np.int64)), other.dtype.kind,
                                       _NUMPY_DATE_CODES[unit], multiplier, False, True)
        if other.dtype.kind != "O":
            if named:
                raise _own_error(TypeError("requires actual Delta values"), "delta", other)
            return None
        source_type = type(other)
    if issubclass(source_type, pl.Series):
        other = _plain_series(other)
        column = True
        if other.dtype.base_type() in (pl.Date, pl.Datetime, pl.Duration):
            if named:
                raise _own_error(TypeError("requires actual Delta values"), "delta", other)
            return _pldt_operand_column(_arrow_input(other))
        if other.dtype.base_type() is pl.Null:
            return _pldt_operand_column(_arrow_input(other), subtract, named)
        if other.dtype.base_type() is not pl.Object:
            raise _own_error(TypeError("arithmetic columns require actual date/duration/Delta values"), "other", other)
    return _pldt_operand_objects(other, column, subtract, reflected, named, entry)

def _callback_arithmetic_result(result, entry):
    """Read only already-supported temporal values; never parse callback text."""
    return _prepare_arithmetic(result, entry, True)

def _binary_eager(owner, other, subtract=False, reflected=False, named=False):
    """Own arithmetic dispatch; external scalar negotiation remains Python's."""
    method = "sub_delta" if named and subtract else "add_delta" if named else "__sub__" if subtract else "__radd__" if reflected else "__add__"
    entry = "Pldt." + method
    actual = owner._series if isinstance(owner, _bindings.series) else owner
    source = _plain_series(actual)
    try:
        operand = _prepare_arithmetic(other, entry, subtract, reflected, named)
        if operand is None:
            if named:
                raise _own_error(TypeError("requires actual Delta values or a strict equal-length Delta collection"), "delta", other)
            return NotImplemented
        if named and operand.kind != _op.OPERAND_DELTA:
            raise _own_error(TypeError("requires actual Delta values"), "delta", other)
        result_only = False
        if operand.scalar_dynamic:
            if not named:
                return NotImplemented
            result = _pldt_scalar_callback(operand, actual)
            if result is NotImplemented:
                raise TypeError("the actual arithmetic callback returned NotImplemented")
            operand = _prepare_arithmetic(result, entry, True)
            if operand is None or operand.kind != _op.OPERAND_DATE or operand.dynamic:
                raise TypeError("a named arithmetic callback must return an equal-length date collection")
            result_only = True
        if operand.kind == _op.OPERAND_DATE and not subtract and not result_only:
            return NotImplemented
        cls = type(actual) if isinstance(actual, _bindings.public) else _bindings.public
        output = pl.Series if operand.kind == _op.OPERAND_DATE and not result_only else _bindings.public if cls is _bindings.public else pl.Series
        if source.dtype.is_nested():
            raise _own_error(TypeError("requires a Date/Datetime source"))
        carrier = _arrow_input(source)
        result = _pldt_binary(carrier, operand, output, subtract, entry, result_only, pl.Series, _callback_arithmetic_result)
        if carrier is not source:
            result = _named_result(source, result, source.name)
        return result if output is _bindings.public or operand.kind == _op.OPERAND_DATE and not result_only else cls(result)
    except Exception as error:
        _raise_argument_context(error, entry, "other", other)

def _delta_expression(source, delta, subtract):
    """Snapshot concrete plain Delta fields; never execute Python in a worker."""
    entry = "Pldt.sub_delta" if subtract else "Pldt.add_delta"
    try:
        operand = _prepare_arithmetic(delta, entry, subtract, named=True)
        if operand is None or operand.kind != _op.OPERAND_DELTA:
            raise _own_error(TypeError("requires actual Delta values"), "delta", delta)
        if operand.dynamic:
            raise _own_error(TypeError("dynamic Python arithmetic is not supported by native Expr"), "delta", delta)
        args = [source] if operand.scalar else [source, pl.lit(operand.plugin_column())]
        return register_plugin_function(plugin_path=_PLUGIN_PATH, function_name="pldt_delta", args=args,
                                        kwargs={"version": _WIRE_VERSION, "prepared": operand.plugin_data() if operand.scalar else None,
                                                "subtract": subtract, "entry": entry, "scalar": operand.scalar},
                                        is_elementwise=operand.scalar and cast(pl.Expr, source).meta.is_column())
    except Exception as error:
        _raise_argument_context(error, entry, "delta", delta)

class _TransformMethods:
    """Date operations shared by Pldt and the two native namespaces."""
    def to_datetime(self, year: _ExprOptionalField=None, month: _ExprOptionalField=None, day: _ExprOptionalField=None, hour: _ExprOptionalField=None, minute: _ExprOptionalField=None, second: _ExprOptionalField=None, microsecond: _ExprOptionalField=None, nanosecond: _ExprOptionalField=None) -> Pldt | pl.Expr:
        """Set selected date and clock fields, fitting the day to the final month.

        Parameters
        ----------
        year : integer or one-dimensional integer collection or None or polars.Expr
            Set the calendar year when supplied. Zero, negative and wide years depend on the
            date unit and chosen timezone.
        month : integer or one-dimensional integer collection or None or polars.Expr
            Set the month using 1 through 12. None keeps the current month.
        day : integer or one-dimensional integer collection or None or polars.Expr
            Set the day of the month using 1 through 31. None keeps the current day.
        hour : integer or one-dimensional integer collection or None or polars.Expr
            Set the local hour using 0 through 23. None keeps the current hour.
        minute : integer or one-dimensional integer collection or None or polars.Expr
            Set the local minute using 0 through 59. None keeps the current minute.
        second : integer or one-dimensional integer collection or None or polars.Expr
            Set the local second using 0 through 59. None keeps the current second.
        microsecond : integer or one-dimensional integer collection or None or polars.Expr
            Set the microsecond field using 0 through 999999. None keeps it. A supplied
            microsecond clears the previous nanosecond tail unless you supply nanosecond as
            well.
        nanosecond : integer or one-dimensional integer collection or None or polars.Expr
            Set the additional nanosecond tail using 0 through 999. None keeps the tail unless
            microsecond is set.

        Returns
        -------
        Pldt | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An argument or eager source dtype has an unsupported type, or a
            numeric argument received a boolean. On Expr.pldt, invalid Python
            option types fail when the expression is created.
        ValueError
            A field, selector, collection length/shape, or regional calendar
            rule is invalid. On Expr.pldt, invalid Python option values fail
            when the expression is created.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the
            supported range of its named time zone, or the result exceeds the
            current unit's capacity. On Expr.pldt, out-of-range literal Python
            integers fail when the expression is created.
        polars.exceptions.ComputeError
            On Expr.pldt, unsupported input dtypes fail during planning, and
            invalid values, length mismatches, regional range errors, or unit
            overflow fail during select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        None keeps an optional field. An explicit zero sets a clock field to zero.
        A calendar day up to 31 is fitted to the final month's length.
        A scalar applies to each row. One-dimensional inputs pair by position and must match the source length, including missing rows.

        Examples
        --------

        For Expr.pldt.to_datetime, see
        https://aresjef.github.io/rsTimes/1.2.0/guides/expressions-operations.html#reader-expr-month-and-fields

        For Series.pldt.to_datetime, see
        https://aresjef.github.io/rsTimes/1.2.0/guides/pldt-operations.html#reader-series-month-and-fields

        For Pldt.to_datetime, see
        https://aresjef.github.io/rsTimes/1.2.0/guides/pldt-operations.html#reader-pldt-month-and-fields
        """
        return _date_operation(self, "adjust", (year, month, day, hour, minute, second, microsecond, nanosecond), "to_datetime")

    def to_date(self, year: _ExprOptionalField=None, month: _ExprOptionalField=None, day: _ExprOptionalField=None) -> Pldt | pl.Expr:
        """Set selected calendar fields, keeping the time of day when it exists on the target day.

        When a regional DST gap skips the source time of day on the target day, the clock adjusts across the gap in the direction of the move (forward when moving later, backward when moving earlier).

        Parameters
        ----------
        year : integer or one-dimensional integer collection or None or polars.Expr
            Set the calendar year when supplied. Zero, negative and wide years depend on the
            date unit and chosen timezone.
        month : integer or one-dimensional integer collection or None or polars.Expr
            Set the month using 1 through 12. None keeps the current month.
        day : integer or one-dimensional integer collection or None or polars.Expr
            Set the day of the month using 1 through 31. None keeps the current day.

        Returns
        -------
        Pldt | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An argument or eager source dtype has an unsupported type, or a
            numeric argument received a boolean. On Expr.pldt, invalid Python
            option types fail when the expression is created.
        ValueError
            A field, selector, collection length/shape, or regional calendar
            rule is invalid. On Expr.pldt, invalid Python option values fail
            when the expression is created.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the
            supported range of its named time zone, or the result exceeds the
            current unit's capacity. On Expr.pldt, out-of-range literal Python
            integers fail when the expression is created.
        polars.exceptions.ComputeError
            On Expr.pldt, unsupported input dtypes fail during planning, and
            invalid values, length mismatches, regional range errors, or unit
            overflow fail during select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        None keeps an optional field.
        A calendar day up to 31 is fitted to the final month's length.
        A scalar applies to each row. One-dimensional inputs pair by position and must match the source length, including missing rows.
        """
        return _date_operation(self, "adjust", (year, month, day, None, None, None, None, None), "to_date")

    def to_time(self, hour: _ExprOptionalField=None, minute: _ExprOptionalField=None, second: _ExprOptionalField=None, microsecond: _ExprOptionalField=None, nanosecond: _ExprOptionalField=None) -> Pldt | pl.Expr:
        """Set selected clock fields and keep the calendar date.

        Parameters
        ----------
        hour : integer or one-dimensional integer collection or None or polars.Expr
            Set the local hour using 0 through 23. None keeps the current hour.
        minute : integer or one-dimensional integer collection or None or polars.Expr
            Set the local minute using 0 through 59. None keeps the current minute.
        second : integer or one-dimensional integer collection or None or polars.Expr
            Set the local second using 0 through 59. None keeps the current second.
        microsecond : integer or one-dimensional integer collection or None or polars.Expr
            Set the microsecond field using 0 through 999999. None keeps it. A supplied
            microsecond clears the previous nanosecond tail unless you supply nanosecond as
            well.
        nanosecond : integer or one-dimensional integer collection or None or polars.Expr
            Set the additional nanosecond tail using 0 through 999. None keeps the tail unless
            microsecond is set.

        Returns
        -------
        Pldt | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An argument or eager source dtype has an unsupported type, or a
            numeric argument received a boolean. On Expr.pldt, invalid Python
            option types fail when the expression is created.
        ValueError
            A field, selector, collection length/shape, or regional calendar
            rule is invalid. On Expr.pldt, invalid Python option values fail
            when the expression is created.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the
            supported range of its named time zone, or the result exceeds the
            current unit's capacity. On Expr.pldt, out-of-range literal Python
            integers fail when the expression is created.
        polars.exceptions.ComputeError
            On Expr.pldt, unsupported input dtypes fail during planning, and
            invalid values, length mismatches, regional range errors, or unit
            overflow fail during select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        None keeps an optional field. An explicit zero sets a clock field to zero.
        The original calendar date stays in place.
        A scalar applies to each row. One-dimensional inputs pair by position and must match the source length, including missing rows.
        """
        return _date_operation(self, "adjust", (None, None, None, hour, minute, second, microsecond, nanosecond), "to_time")

    def to_year(self, offset: _ExprIntegerInput, month: _ExprSelection=None, day: _ExprOptionalField=None) -> Pldt | pl.Expr:
        """Move by calendar years and optionally choose a month and day.

        Parameters
        ----------
        offset : integer or one-dimensional integer collection or polars.Expr
            Signed integer amount, scalar or exactly source-length column. Zero is real and a negative
            amount reverses direction; no float truncation.
        month : integer, name or one-dimensional collection or None or polars.Expr
            Month 1–12 or a saved month name; None keeps the current month.
        day : integer or one-dimensional integer collection or None or polars.Expr
            Day 1–31, fitted to the destination month's last day; None keeps the
            current day (also fitted if the destination month is shorter).

        Returns
        -------
        Pldt | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An argument or eager source dtype has an unsupported type, or a
            numeric argument received a boolean. On Expr.pldt, invalid Python
            option types fail when the expression is created.
        ValueError
            A field, selector, collection length/shape, or regional calendar
            rule is invalid. On Expr.pldt, invalid Python option values fail
            when the expression is created.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the
            supported range of its named time zone, or the result exceeds the
            current unit's capacity. On Expr.pldt, out-of-range literal Python
            integers fail when the expression is created.
        polars.exceptions.ComputeError
            On Expr.pldt, unsupported input dtypes fail during planning, and
            invalid values, length mismatches, regional range errors, or unit
            overflow fail during select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Optional selectors use None to keep the source position when it fits. An offset of zero still applies any supplied selectors.
        The time of day is kept when it exists on the target day; when a regional DST gap skips that clock, it adjusts across the gap in the direction of the move (forward when moving later, backward when moving earlier).
        A scalar applies to each row. One-dimensional inputs pair by position and must match the source length, including missing rows.
        """
        return _date_operation(self, "year", (offset, month, day), "to_year")

    def to_quarter(self, offset: _ExprIntegerInput, month: _ExprOptionalField=None, day: _ExprOptionalField=None) -> Pldt | pl.Expr:
        """Move by calendar quarters and optionally choose a month within the quarter and a day.

        Parameters
        ----------
        offset : integer or one-dimensional integer collection or polars.Expr
            Signed integer amount, scalar or exactly source-length column. Zero is real and a negative
            amount reverses direction; no float truncation.
        month : integer or one-dimensional integer collection or None or polars.Expr
            Position 1–3 within the chosen quarter (not a month name); None keeps
            the current quarter position.
        day : integer or one-dimensional integer collection or None or polars.Expr
            Day 1–31, fitted to the destination month's last day; None keeps the
            current day (also fitted if the destination month is shorter).

        Returns
        -------
        Pldt | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An argument or eager source dtype has an unsupported type, or a
            numeric argument received a boolean. On Expr.pldt, invalid Python
            option types fail when the expression is created.
        ValueError
            A field, selector, collection length/shape, or regional calendar
            rule is invalid. On Expr.pldt, invalid Python option values fail
            when the expression is created.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the
            supported range of its named time zone, or the result exceeds the
            current unit's capacity. On Expr.pldt, out-of-range literal Python
            integers fail when the expression is created.
        polars.exceptions.ComputeError
            On Expr.pldt, unsupported input dtypes fail during planning, and
            invalid values, length mismatches, regional range errors, or unit
            overflow fail during select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Optional selectors use None to keep the source position when it fits. An offset of zero still applies any supplied selectors.
        The time of day is kept when it exists on the target day; when a regional DST gap skips that clock, it adjusts across the gap in the direction of the move (forward when moving later, backward when moving earlier).
        A scalar applies to each row. One-dimensional inputs pair by position and must match the source length, including missing rows.
        """
        return _date_operation(self, "quarter", (offset, month, day), "to_quarter")

    def to_month(self, offset: _ExprIntegerInput, day: _ExprOptionalField=None) -> Pldt | pl.Expr:
        """Move by calendar months, fitting the day to the destination month.

        Parameters
        ----------
        offset : integer or one-dimensional integer collection or polars.Expr
            Signed integer amount, scalar or exactly source-length column. Zero is real and a negative
            amount reverses direction; no float truncation.
        day : integer or one-dimensional integer collection or None or polars.Expr
            Day 1–31, fitted to the destination month's last day; None keeps the
            current day (also fitted if the destination month is shorter).

        Returns
        -------
        Pldt | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An argument or eager source dtype has an unsupported type, or a
            numeric argument received a boolean. On Expr.pldt, invalid Python
            option types fail when the expression is created.
        ValueError
            A field, selector, collection length/shape, or regional calendar
            rule is invalid. On Expr.pldt, invalid Python option values fail
            when the expression is created.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the
            supported range of its named time zone, or the result exceeds the
            current unit's capacity. On Expr.pldt, out-of-range literal Python
            integers fail when the expression is created.
        polars.exceptions.ComputeError
            On Expr.pldt, unsupported input dtypes fail during planning, and
            invalid values, length mismatches, regional range errors, or unit
            overflow fail during select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Optional selectors use None to keep the source position when it fits. An offset of zero still applies any supplied selectors.
        The time of day is kept when it exists on the target day; when a regional DST gap skips that clock, it adjusts across the gap in the direction of the move (forward when moving later, backward when moving earlier).
        A scalar applies to each row. One-dimensional inputs pair by position and must match the source length, including missing rows.
        """
        return _date_operation(self, "month", (offset, day), "to_month")

    def to_weekday(self, offset: _ExprIntegerInput, weekday: _ExprSelection=None) -> Pldt | pl.Expr:
        """Move by calendar weeks and optionally choose a weekday in the destination week.

        Parameters
        ----------
        offset : integer or one-dimensional integer collection or polars.Expr
            Signed integer amount, scalar or exactly source-length column. Zero is real and a negative
            amount reverses direction; no float truncation.
        weekday : integer, name or one-dimensional collection or None or polars.Expr
            Optional Monday-0 through Sunday-6 integer or exact saved weekday name. None retains the
            source; out-of-range selectors fail.

        Returns
        -------
        Pldt | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An argument or eager source dtype has an unsupported type, or a
            numeric argument received a boolean. On Expr.pldt, invalid Python
            option types fail when the expression is created.
        ValueError
            A field, selector, collection length/shape, or regional calendar
            rule is invalid. On Expr.pldt, invalid Python option values fail
            when the expression is created.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the
            supported range of its named time zone, or the result exceeds the
            current unit's capacity. On Expr.pldt, out-of-range literal Python
            integers fail when the expression is created.
        polars.exceptions.ComputeError
            On Expr.pldt, unsupported input dtypes fail during planning, and
            invalid values, length mismatches, regional range errors, or unit
            overflow fail during select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Optional selectors use None to keep the source position when it fits. An offset of zero still applies any supplied selectors.
        The time of day is kept when it exists on the target day; when a regional DST gap skips that clock, it adjusts across the gap in the direction of the move (forward when moving later, backward when moving earlier).
        A scalar applies to each row. One-dimensional inputs pair by position and must match the source length, including missing rows.
        """
        return _date_operation(self, "weekday", (offset, weekday), "to_weekday")

    def to_day(self, offset: _ExprIntegerInput) -> Pldt | pl.Expr:
        """Move by calendar days, keeping the time of day when it exists on the target day.

        When a regional DST gap skips the source time of day on the target day, the clock adjusts across the gap in the direction of the move (forward when moving later, backward when moving earlier).

        Parameters
        ----------
        offset : integer or one-dimensional integer collection or polars.Expr
            Signed integer amount, scalar or exactly source-length column. Zero is real and a negative
            amount reverses direction; no float truncation.

        Returns
        -------
        Pldt | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An argument or eager source dtype has an unsupported type, or a
            numeric argument received a boolean. On Expr.pldt, invalid Python
            option types fail when the expression is created.
        ValueError
            A field, selector, collection length/shape, or regional calendar
            rule is invalid. On Expr.pldt, invalid Python option values fail
            when the expression is created.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the
            supported range of its named time zone, or the result exceeds the
            current unit's capacity. On Expr.pldt, out-of-range literal Python
            integers fail when the expression is created.
        polars.exceptions.ComputeError
            On Expr.pldt, unsupported input dtypes fail during planning, and
            invalid values, length mismatches, regional range errors, or unit
            overflow fail during select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Supply an integer offset. Zero keeps the same day and a negative offset moves backward.
        A scalar applies to each row. One-dimensional inputs pair by position and must match the source length, including missing rows.
        """
        return _date_operation(self, "day", (offset, ), "to_day")

    def to_curr_year(self, month: _ExprSelection=None, day: _ExprOptionalField=None) -> Pldt | pl.Expr:
        """Select the current calendar year and optionally choose a month and day.

        Parameters
        ----------
        month : integer, name or one-dimensional collection or None or polars.Expr
            Month 1–12 or a saved month name; None keeps the current month.
        day : integer or one-dimensional integer collection or None or polars.Expr
            Day 1–31, fitted to the destination month's last day; None keeps the
            current day (also fitted if the destination month is shorter).

        Returns
        -------
        Pldt | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An argument or eager source dtype has an unsupported type, or a
            numeric argument received a boolean. On Expr.pldt, invalid Python
            option types fail when the expression is created.
        ValueError
            A field, selector, collection length/shape, or regional calendar
            rule is invalid. On Expr.pldt, invalid Python option values fail
            when the expression is created.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the
            supported range of its named time zone, or the result exceeds the
            current unit's capacity. On Expr.pldt, out-of-range literal Python
            integers fail when the expression is created.
        polars.exceptions.ComputeError
            On Expr.pldt, unsupported input dtypes fail during planning, and
            invalid values, length mismatches, regional range errors, or unit
            overflow fail during select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Optional selectors use None to keep the source position when it fits.
        The time of day is kept when it exists on the target day; when a regional DST gap skips that clock, it adjusts across the gap in the direction of the move (forward when moving later, backward when moving earlier).
        A scalar applies to each row. One-dimensional inputs pair by position and must match the source length, including missing rows.
        """
        return _date_operation(self, "year", (0, month, day), "to_curr_year")

    def to_prev_year(self, month: _ExprSelection=None, day: _ExprOptionalField=None) -> Pldt | pl.Expr:
        """Select the previous calendar year and optionally choose a month and day.

        Parameters
        ----------
        month : integer, name or one-dimensional collection or None or polars.Expr
            Month 1–12 or a saved month name; None keeps the current month.
        day : integer or one-dimensional integer collection or None or polars.Expr
            Day 1–31, fitted to the destination month's last day; None keeps the
            current day (also fitted if the destination month is shorter).

        Returns
        -------
        Pldt | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An argument or eager source dtype has an unsupported type, or a
            numeric argument received a boolean. On Expr.pldt, invalid Python
            option types fail when the expression is created.
        ValueError
            A field, selector, collection length/shape, or regional calendar
            rule is invalid. On Expr.pldt, invalid Python option values fail
            when the expression is created.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the
            supported range of its named time zone, or the result exceeds the
            current unit's capacity. On Expr.pldt, out-of-range literal Python
            integers fail when the expression is created.
        polars.exceptions.ComputeError
            On Expr.pldt, unsupported input dtypes fail during planning, and
            invalid values, length mismatches, regional range errors, or unit
            overflow fail during select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Optional selectors use None to keep the source position when it fits.
        The time of day is kept when it exists on the target day; when a regional DST gap skips that clock, it adjusts across the gap in the direction of the move (forward when moving later, backward when moving earlier).
        A scalar applies to each row. One-dimensional inputs pair by position and must match the source length, including missing rows.
        """
        return _date_operation(self, "year", (-1, month, day), "to_prev_year")

    def to_next_year(self, month: _ExprSelection=None, day: _ExprOptionalField=None) -> Pldt | pl.Expr:
        """Select the next calendar year and optionally choose a month and day.

        Parameters
        ----------
        month : integer, name or one-dimensional collection or None or polars.Expr
            Month 1–12 or a saved month name; None keeps the current month.
        day : integer or one-dimensional integer collection or None or polars.Expr
            Day 1–31, fitted to the destination month's last day; None keeps the
            current day (also fitted if the destination month is shorter).

        Returns
        -------
        Pldt | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An argument or eager source dtype has an unsupported type, or a
            numeric argument received a boolean. On Expr.pldt, invalid Python
            option types fail when the expression is created.
        ValueError
            A field, selector, collection length/shape, or regional calendar
            rule is invalid. On Expr.pldt, invalid Python option values fail
            when the expression is created.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the
            supported range of its named time zone, or the result exceeds the
            current unit's capacity. On Expr.pldt, out-of-range literal Python
            integers fail when the expression is created.
        polars.exceptions.ComputeError
            On Expr.pldt, unsupported input dtypes fail during planning, and
            invalid values, length mismatches, regional range errors, or unit
            overflow fail during select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Optional selectors use None to keep the source position when it fits.
        The time of day is kept when it exists on the target day; when a regional DST gap skips that clock, it adjusts across the gap in the direction of the move (forward when moving later, backward when moving earlier).
        A scalar applies to each row. One-dimensional inputs pair by position and must match the source length, including missing rows.
        """
        return _date_operation(self, "year", (1, month, day), "to_next_year")

    def to_curr_quarter(self, month: _ExprOptionalField=None, day: _ExprOptionalField=None) -> Pldt | pl.Expr:
        """Select the current calendar quarter and optionally choose a month within that quarter and a day.

        Parameters
        ----------
        month : integer or one-dimensional integer collection or None or polars.Expr
            Position 1–3 within the chosen quarter (not a month name); None keeps
            the current quarter position.
        day : integer or one-dimensional integer collection or None or polars.Expr
            Day 1–31, fitted to the destination month's last day; None keeps the
            current day (also fitted if the destination month is shorter).

        Returns
        -------
        Pldt | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An argument or eager source dtype has an unsupported type, or a
            numeric argument received a boolean. On Expr.pldt, invalid Python
            option types fail when the expression is created.
        ValueError
            A field, selector, collection length/shape, or regional calendar
            rule is invalid. On Expr.pldt, invalid Python option values fail
            when the expression is created.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the
            supported range of its named time zone, or the result exceeds the
            current unit's capacity. On Expr.pldt, out-of-range literal Python
            integers fail when the expression is created.
        polars.exceptions.ComputeError
            On Expr.pldt, unsupported input dtypes fail during planning, and
            invalid values, length mismatches, regional range errors, or unit
            overflow fail during select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Optional selectors use None to keep the source position when it fits.
        The time of day is kept when it exists on the target day; when a regional DST gap skips that clock, it adjusts across the gap in the direction of the move (forward when moving later, backward when moving earlier).
        A scalar applies to each row. One-dimensional inputs pair by position and must match the source length, including missing rows.
        """
        return _date_operation(self, "quarter", (0, month, day), "to_curr_quarter")

    def to_prev_quarter(self, month: _ExprOptionalField=None, day: _ExprOptionalField=None) -> Pldt | pl.Expr:
        """Select the previous calendar quarter and optionally choose a month within that quarter and a day.

        Parameters
        ----------
        month : integer or one-dimensional integer collection or None or polars.Expr
            Position 1–3 within the chosen quarter (not a month name); None keeps
            the current quarter position.
        day : integer or one-dimensional integer collection or None or polars.Expr
            Day 1–31, fitted to the destination month's last day; None keeps the
            current day (also fitted if the destination month is shorter).

        Returns
        -------
        Pldt | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An argument or eager source dtype has an unsupported type, or a
            numeric argument received a boolean. On Expr.pldt, invalid Python
            option types fail when the expression is created.
        ValueError
            A field, selector, collection length/shape, or regional calendar
            rule is invalid. On Expr.pldt, invalid Python option values fail
            when the expression is created.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the
            supported range of its named time zone, or the result exceeds the
            current unit's capacity. On Expr.pldt, out-of-range literal Python
            integers fail when the expression is created.
        polars.exceptions.ComputeError
            On Expr.pldt, unsupported input dtypes fail during planning, and
            invalid values, length mismatches, regional range errors, or unit
            overflow fail during select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Optional selectors use None to keep the source position when it fits.
        The time of day is kept when it exists on the target day; when a regional DST gap skips that clock, it adjusts across the gap in the direction of the move (forward when moving later, backward when moving earlier).
        A scalar applies to each row. One-dimensional inputs pair by position and must match the source length, including missing rows.
        """
        return _date_operation(self, "quarter", (-1, month, day), "to_prev_quarter")

    def to_next_quarter(self, month: _ExprOptionalField=None, day: _ExprOptionalField=None) -> Pldt | pl.Expr:
        """Select the next calendar quarter and optionally choose a month within that quarter and a day.

        Parameters
        ----------
        month : integer or one-dimensional integer collection or None or polars.Expr
            Position 1–3 within the chosen quarter (not a month name); None keeps
            the current quarter position.
        day : integer or one-dimensional integer collection or None or polars.Expr
            Day 1–31, fitted to the destination month's last day; None keeps the
            current day (also fitted if the destination month is shorter).

        Returns
        -------
        Pldt | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An argument or eager source dtype has an unsupported type, or a
            numeric argument received a boolean. On Expr.pldt, invalid Python
            option types fail when the expression is created.
        ValueError
            A field, selector, collection length/shape, or regional calendar
            rule is invalid. On Expr.pldt, invalid Python option values fail
            when the expression is created.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the
            supported range of its named time zone, or the result exceeds the
            current unit's capacity. On Expr.pldt, out-of-range literal Python
            integers fail when the expression is created.
        polars.exceptions.ComputeError
            On Expr.pldt, unsupported input dtypes fail during planning, and
            invalid values, length mismatches, regional range errors, or unit
            overflow fail during select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Optional selectors use None to keep the source position when it fits.
        The time of day is kept when it exists on the target day; when a regional DST gap skips that clock, it adjusts across the gap in the direction of the move (forward when moving later, backward when moving earlier).
        A scalar applies to each row. One-dimensional inputs pair by position and must match the source length, including missing rows.
        """
        return _date_operation(self, "quarter", (1, month, day), "to_next_quarter")

    def to_curr_month(self, day: _ExprOptionalField=None) -> Pldt | pl.Expr:
        """Select the current calendar month and fit the day to that month.

        Parameters
        ----------
        day : integer or one-dimensional integer collection or None or polars.Expr
            Day 1–31, fitted to the destination month's last day; None keeps the
            current day (also fitted if the destination month is shorter).

        Returns
        -------
        Pldt | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An argument or eager source dtype has an unsupported type, or a
            numeric argument received a boolean. On Expr.pldt, invalid Python
            option types fail when the expression is created.
        ValueError
            A field, selector, collection length/shape, or regional calendar
            rule is invalid. On Expr.pldt, invalid Python option values fail
            when the expression is created.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the
            supported range of its named time zone, or the result exceeds the
            current unit's capacity. On Expr.pldt, out-of-range literal Python
            integers fail when the expression is created.
        polars.exceptions.ComputeError
            On Expr.pldt, unsupported input dtypes fail during planning, and
            invalid values, length mismatches, regional range errors, or unit
            overflow fail during select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Optional selectors use None to keep the source position when it fits.
        The time of day is kept when it exists on the target day; when a regional DST gap skips that clock, it adjusts across the gap in the direction of the move (forward when moving later, backward when moving earlier).
        A scalar applies to each row. One-dimensional inputs pair by position and must match the source length, including missing rows.
        """
        return _date_operation(self, "month", (0, day), "to_curr_month")

    def to_prev_month(self, day: _ExprOptionalField=None) -> Pldt | pl.Expr:
        """Select the previous calendar month and fit the day to that month.

        Parameters
        ----------
        day : integer or one-dimensional integer collection or None or polars.Expr
            Day 1–31, fitted to the destination month's last day; None keeps the
            current day (also fitted if the destination month is shorter).

        Returns
        -------
        Pldt | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An argument or eager source dtype has an unsupported type, or a
            numeric argument received a boolean. On Expr.pldt, invalid Python
            option types fail when the expression is created.
        ValueError
            A field, selector, collection length/shape, or regional calendar
            rule is invalid. On Expr.pldt, invalid Python option values fail
            when the expression is created.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the
            supported range of its named time zone, or the result exceeds the
            current unit's capacity. On Expr.pldt, out-of-range literal Python
            integers fail when the expression is created.
        polars.exceptions.ComputeError
            On Expr.pldt, unsupported input dtypes fail during planning, and
            invalid values, length mismatches, regional range errors, or unit
            overflow fail during select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Optional selectors use None to keep the source position when it fits.
        The time of day is kept when it exists on the target day; when a regional DST gap skips that clock, it adjusts across the gap in the direction of the move (forward when moving later, backward when moving earlier).
        A scalar applies to each row. One-dimensional inputs pair by position and must match the source length, including missing rows.
        """
        return _date_operation(self, "month", (-1, day), "to_prev_month")

    def to_next_month(self, day: _ExprOptionalField=None) -> Pldt | pl.Expr:
        """Select the next calendar month and fit the day to that month.

        Parameters
        ----------
        day : integer or one-dimensional integer collection or None or polars.Expr
            Day 1–31, fitted to the destination month's last day; None keeps the
            current day (also fitted if the destination month is shorter).

        Returns
        -------
        Pldt | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An argument or eager source dtype has an unsupported type, or a
            numeric argument received a boolean. On Expr.pldt, invalid Python
            option types fail when the expression is created.
        ValueError
            A field, selector, collection length/shape, or regional calendar
            rule is invalid. On Expr.pldt, invalid Python option values fail
            when the expression is created.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the
            supported range of its named time zone, or the result exceeds the
            current unit's capacity. On Expr.pldt, out-of-range literal Python
            integers fail when the expression is created.
        polars.exceptions.ComputeError
            On Expr.pldt, unsupported input dtypes fail during planning, and
            invalid values, length mismatches, regional range errors, or unit
            overflow fail during select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Optional selectors use None to keep the source position when it fits.
        The time of day is kept when it exists on the target day; when a regional DST gap skips that clock, it adjusts across the gap in the direction of the move (forward when moving later, backward when moving earlier).
        A scalar applies to each row. One-dimensional inputs pair by position and must match the source length, including missing rows.

        Examples
        --------

        For Expr.pldt.to_next_month, see
        https://aresjef.github.io/rsTimes/1.2.0/guides/expressions-operations.html#reader-expr-month-and-fields

        For Series.pldt.to_next_month, see
        https://aresjef.github.io/rsTimes/1.2.0/guides/pldt-operations.html#reader-series-month-and-fields

        For Pldt.to_next_month, see
        https://aresjef.github.io/rsTimes/1.2.0/guides/pldt-operations.html#reader-pldt-month-and-fields
        """
        return _date_operation(self, "month", (1, day), "to_next_month")

    def to_curr_weekday(self, weekday: _ExprSelection=None) -> Pldt | pl.Expr:
        """Select the current calendar week and optionally choose a weekday.

        Parameters
        ----------
        weekday : integer, name or one-dimensional collection or None or polars.Expr
            Optional Monday-0 through Sunday-6 integer or exact saved weekday name. None retains the
            source; out-of-range selectors fail.

        Returns
        -------
        Pldt | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An argument or eager source dtype has an unsupported type, or a
            numeric argument received a boolean. On Expr.pldt, invalid Python
            option types fail when the expression is created.
        ValueError
            A field, selector, collection length/shape, or regional calendar
            rule is invalid. On Expr.pldt, invalid Python option values fail
            when the expression is created.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the
            supported range of its named time zone, or the result exceeds the
            current unit's capacity. On Expr.pldt, out-of-range literal Python
            integers fail when the expression is created.
        polars.exceptions.ComputeError
            On Expr.pldt, unsupported input dtypes fail during planning, and
            invalid values, length mismatches, regional range errors, or unit
            overflow fail during select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.
        """
        return _date_operation(self, "weekday", (0, weekday), "to_curr_weekday")

    def to_prev_weekday(self, weekday: _ExprSelection=None) -> Pldt | pl.Expr:
        """Select the previous calendar week and optionally choose a weekday.

        Parameters
        ----------
        weekday : integer, name or one-dimensional collection or None or polars.Expr
            Optional Monday-0 through Sunday-6 integer or exact saved weekday name. None retains the
            source; out-of-range selectors fail.

        Returns
        -------
        Pldt | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An argument or eager source dtype has an unsupported type, or a
            numeric argument received a boolean. On Expr.pldt, invalid Python
            option types fail when the expression is created.
        ValueError
            A field, selector, collection length/shape, or regional calendar
            rule is invalid. On Expr.pldt, invalid Python option values fail
            when the expression is created.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the
            supported range of its named time zone, or the result exceeds the
            current unit's capacity. On Expr.pldt, out-of-range literal Python
            integers fail when the expression is created.
        polars.exceptions.ComputeError
            On Expr.pldt, unsupported input dtypes fail during planning, and
            invalid values, length mismatches, regional range errors, or unit
            overflow fail during select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.
        """
        return _date_operation(self, "weekday", (-1, weekday), "to_prev_weekday")

    def to_next_weekday(self, weekday: _ExprSelection=None) -> Pldt | pl.Expr:
        """Select the next calendar week and optionally choose a weekday.

        Parameters
        ----------
        weekday : integer, name or one-dimensional collection or None or polars.Expr
            Optional Monday-0 through Sunday-6 integer or exact saved weekday name. None retains the
            source; out-of-range selectors fail.

        Returns
        -------
        Pldt | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An argument or eager source dtype has an unsupported type, or a
            numeric argument received a boolean. On Expr.pldt, invalid Python
            option types fail when the expression is created.
        ValueError
            A field, selector, collection length/shape, or regional calendar
            rule is invalid. On Expr.pldt, invalid Python option values fail
            when the expression is created.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the
            supported range of its named time zone, or the result exceeds the
            current unit's capacity. On Expr.pldt, out-of-range literal Python
            integers fail when the expression is created.
        polars.exceptions.ComputeError
            On Expr.pldt, unsupported input dtypes fail during planning, and
            invalid values, length mismatches, regional range errors, or unit
            overflow fail during select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.
        """
        return _date_operation(self, "weekday", (1, weekday), "to_next_weekday")

    def to_monday(self) -> Pldt | pl.Expr:
        """Move to Monday of the current calendar week, keeping the time of day when it exists on the target day.

        When a regional DST gap skips the source time of day on the target day, the clock adjusts across the gap in the direction of the move (forward when moving later, backward when moving earlier).

        Returns
        -------
        Pldt | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An unsupported source dtype cannot be read as a date column.
        ValueError
            The selected day has no valid regional datetime.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the supported
            range of its named time zone, or the result exceeds its unit's capacity.
        polars.exceptions.ComputeError
            An expression can fail during planning. A date outside the supported
            range of a named time zone fails during select or collect.

        Notes
        -----
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.
        """
        return _date_operation(self, "weekday", (0, 0), "to_monday")

    def to_tuesday(self) -> Pldt | pl.Expr:
        """Move to Tuesday of the current calendar week, keeping the time of day when it exists on the target day.

        When a regional DST gap skips the source time of day on the target day, the clock adjusts across the gap in the direction of the move (forward when moving later, backward when moving earlier).

        Returns
        -------
        Pldt | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An unsupported source dtype cannot be read as a date column.
        ValueError
            The selected day has no valid regional datetime.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the supported
            range of its named time zone, or the result exceeds its unit's capacity.
        polars.exceptions.ComputeError
            An expression can fail during planning. A date outside the supported
            range of a named time zone fails during select or collect.

        Notes
        -----
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.
        """
        return _date_operation(self, "weekday", (0, 1), "to_tuesday")

    def to_wednesday(self) -> Pldt | pl.Expr:
        """Move to Wednesday of the current calendar week, keeping the time of day when it exists on the target day.

        When a regional DST gap skips the source time of day on the target day, the clock adjusts across the gap in the direction of the move (forward when moving later, backward when moving earlier).

        Returns
        -------
        Pldt | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An unsupported source dtype cannot be read as a date column.
        ValueError
            The selected day has no valid regional datetime.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the supported
            range of its named time zone, or the result exceeds its unit's capacity.
        polars.exceptions.ComputeError
            An expression can fail during planning. A date outside the supported
            range of a named time zone fails during select or collect.

        Notes
        -----
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.
        """
        return _date_operation(self, "weekday", (0, 2), "to_wednesday")

    def to_thursday(self) -> Pldt | pl.Expr:
        """Move to Thursday of the current calendar week, keeping the time of day when it exists on the target day.

        When a regional DST gap skips the source time of day on the target day, the clock adjusts across the gap in the direction of the move (forward when moving later, backward when moving earlier).

        Returns
        -------
        Pldt | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An unsupported source dtype cannot be read as a date column.
        ValueError
            The selected day has no valid regional datetime.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the supported
            range of its named time zone, or the result exceeds its unit's capacity.
        polars.exceptions.ComputeError
            An expression can fail during planning. A date outside the supported
            range of a named time zone fails during select or collect.

        Notes
        -----
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.
        """
        return _date_operation(self, "weekday", (0, 3), "to_thursday")

    def to_friday(self) -> Pldt | pl.Expr:
        """Move to Friday of the current calendar week, keeping the time of day when it exists on the target day.

        When a regional DST gap skips the source time of day on the target day, the clock adjusts across the gap in the direction of the move (forward when moving later, backward when moving earlier).

        Returns
        -------
        Pldt | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An unsupported source dtype cannot be read as a date column.
        ValueError
            The selected day has no valid regional datetime.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the supported
            range of its named time zone, or the result exceeds its unit's capacity.
        polars.exceptions.ComputeError
            An expression can fail during planning. A date outside the supported
            range of a named time zone fails during select or collect.

        Notes
        -----
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.
        """
        return _date_operation(self, "weekday", (0, 4), "to_friday")

    def to_saturday(self) -> Pldt | pl.Expr:
        """Move to Saturday of the current calendar week, keeping the time of day when it exists on the target day.

        When a regional DST gap skips the source time of day on the target day, the clock adjusts across the gap in the direction of the move (forward when moving later, backward when moving earlier).

        Returns
        -------
        Pldt | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An unsupported source dtype cannot be read as a date column.
        ValueError
            The selected day has no valid regional datetime.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the supported
            range of its named time zone, or the result exceeds its unit's capacity.
        polars.exceptions.ComputeError
            An expression can fail during planning. A date outside the supported
            range of a named time zone fails during select or collect.

        Notes
        -----
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.
        """
        return _date_operation(self, "weekday", (0, 5), "to_saturday")

    def to_sunday(self) -> Pldt | pl.Expr:
        """Move to Sunday of the current calendar week, keeping the time of day when it exists on the target day.

        When a regional DST gap skips the source time of day on the target day, the clock adjusts across the gap in the direction of the move (forward when moving later, backward when moving earlier).

        Returns
        -------
        Pldt | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An unsupported source dtype cannot be read as a date column.
        ValueError
            The selected day has no valid regional datetime.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the supported
            range of its named time zone, or the result exceeds its unit's capacity.
        polars.exceptions.ComputeError
            An expression can fail during planning. A date outside the supported
            range of a named time zone fails during select or collect.

        Notes
        -----
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.
        """
        return _date_operation(self, "weekday", (0, 6), "to_sunday")

    def to_yesterday(self) -> Pldt | pl.Expr:
        """Move to the previous local calendar day, keeping the time of day when it exists on the target day.

        When a regional DST gap skips the source time of day on the target day, the clock adjusts across the gap in the direction of the move (forward when moving later, backward when moving earlier).

        Returns
        -------
        Pldt | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An unsupported source dtype cannot be read as a date column.
        ValueError
            The selected day has no valid regional datetime.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the supported
            range of its named time zone, or the result exceeds its unit's capacity.
        polars.exceptions.ComputeError
            An expression can fail during planning. A date outside the supported
            range of a named time zone fails during select or collect.

        Notes
        -----
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.
        """
        return _date_operation(self, "day", (-1,), "to_yesterday")

    def to_tomorrow(self) -> Pldt | pl.Expr:
        """Move to the next local calendar day, keeping the time of day when it exists on the target day.

        When a regional DST gap skips the source time of day on the target day, the clock adjusts across the gap in the direction of the move (forward when moving later, backward when moving earlier).

        Returns
        -------
        Pldt | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An unsupported source dtype cannot be read as a date column.
        ValueError
            The selected day has no valid regional datetime.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the supported
            range of its named time zone, or the result exceeds its unit's capacity.
        polars.exceptions.ComputeError
            An expression can fail during planning. A date outside the supported
            range of a named time zone fails during select or collect.

        Notes
        -----
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.
        """
        return _date_operation(self, "day", (1,), "to_tomorrow")

    def add(self, years: _ExprIntegerInput=0, quarters: _ExprIntegerInput=0, months: _ExprIntegerInput=0, weeks: _ExprIntegerInput=0, days: _ExprIntegerInput=0, hours: _ExprIntegerInput=0, minutes: _ExprIntegerInput=0, seconds: _ExprIntegerInput=0, milliseconds: _ExprIntegerInput=0, microseconds: _ExprIntegerInput=0, nanoseconds: _ExprIntegerInput=0) -> Pldt | pl.Expr:
        """Add calendar months, days and clock increments in that order.

        Parameters
        ----------
        years : integer or one-dimensional integer collection or polars.Expr
            Signed integer amount, scalar or exactly source-length column. Zero is real and a negative
            amount reverses direction; no float truncation.
        quarters : integer or one-dimensional integer collection or polars.Expr
            Signed integer amount, scalar or exactly source-length column. Zero is real and a negative
            amount reverses direction; no float truncation.
        months : integer or one-dimensional integer collection or polars.Expr
            Signed integer amount, scalar or exactly source-length column. Zero is real and a negative
            amount reverses direction; no float truncation.
        weeks : integer or one-dimensional integer collection or polars.Expr
            Signed integer amount, scalar or exactly source-length column. Zero is real and a negative
            amount reverses direction; no float truncation.
        days : integer or one-dimensional integer collection or polars.Expr
            Signed integer amount, scalar or exactly source-length column. Zero is real and a negative
            amount reverses direction; no float truncation.
        hours : integer or one-dimensional integer collection or polars.Expr
            Signed integer amount, scalar or exactly source-length column. Zero is real and a negative
            amount reverses direction; no float truncation.
        minutes : integer or one-dimensional integer collection or polars.Expr
            Signed integer amount, scalar or exactly source-length column. Zero is real and a negative
            amount reverses direction; no float truncation.
        seconds : integer or one-dimensional integer collection or polars.Expr
            Signed integer amount, scalar or exactly source-length column. Zero is real and a negative
            amount reverses direction; no float truncation.
        milliseconds : integer or one-dimensional integer collection or polars.Expr
            Signed integer amount, scalar or exactly source-length column. Zero is real and a negative
            amount reverses direction; no float truncation.
        microseconds : integer or one-dimensional integer collection or polars.Expr
            Signed integer amount, scalar or exactly source-length column. Zero is real and a negative
            amount reverses direction; no float truncation.
        nanoseconds : integer or one-dimensional integer collection or polars.Expr
            Signed integer amount, scalar or exactly source-length column. Zero is real and a negative
            amount reverses direction; no float truncation.

        Returns
        -------
        Pldt | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An argument or eager source dtype has an unsupported type, or a
            numeric argument received a boolean. On Expr.pldt, invalid Python
            option types fail when the expression is created.
        ValueError
            An increment cannot be represented at the current unit without
            precision loss, or a field or collection length/shape is invalid.
            On Expr.pldt, invalid Python option values fail when the
            expression is created.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the
            supported range of its named time zone, or the result exceeds the
            current unit's capacity. On Expr.pldt, out-of-range literal Python
            integers fail when the expression is created.
        polars.exceptions.ComputeError
            On Expr.pldt, unsupported input dtypes fail during planning, and
            precision loss, invalid values, regional range errors, or unit
            overflow fail during select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Each increment is an integer. Omitted increments are zero, and negative increments reverse direction. An explicit None is invalid. The combined month change is applied before days and clock increments, with month-end adjustment on the resulting month.
        A scalar applies to each row. One-dimensional inputs pair by position and must match the source length, including missing rows.

        Examples
        --------
        On a native Polars Series

        >>> import polars as pl
        >>> import rstimes.pldt
        >>> source = pl.Series("event", ["2024-01-31 14:30", None]).str.to_datetime(time_unit="us")
        >>> print(source.pldt.add(months=1).isoformat().to_list())
        ['2024-02-29T14:30:00', None]

        >>> import polars as pl
        >>> import rstimes.pldt
        >>> source = pl.Series('event', [1, None], dtype=pl.Datetime('us'))
        >>> dates = source.pldt.add(microseconds=1, nanoseconds=-1000)
        >>> print(dates.to_physical().to_list())
        [1, None]

        In a Polars query

        >>> import polars as pl
        >>> import rstimes.pldt
        >>> source = pl.Series("event", ["2024-01-31 14:30", None]).str.to_datetime(time_unit="us")
        >>> frame = source.to_frame()
        >>> expr = pl.col("event").pldt.add(months=1)
        >>> dates = frame.lazy().select(expr).collect()["event"]
        >>> print(dates.dt.strftime("%Y-%m-%dT%H:%M:%S").to_list())
        ['2024-02-29T14:30:00', None]

        >>> import polars as pl
        >>> import rstimes.pldt
        >>> frame = pl.DataFrame([pl.Series('event', [1, None], dtype=pl.Datetime('us'))])
        >>> expr = pl.col('event').pldt.add(microseconds=1, nanoseconds=-1000)
        >>> dates = frame.select(expr)['event']
        >>> print(dates.to_physical().to_list())
        [1, None]

        On a Pldt

        >>> from rstimes import Pldt
        >>> events = Pldt(["2024-01-31 14:30", None])
        >>> print(events.add(months=1).isoformat().to_list())
        ['2024-02-29T14:30:00', None]

        >>> from rstimes import Pldt
        >>> Pldt([1], unit="us").add(microseconds=1, nanoseconds=-1000).to_physical().to_list()
        [1]
        """
        return _date_operation(self, "add", (years, quarters, months, weeks, days, hours, minutes, seconds, milliseconds, microseconds, nanoseconds), "add")

    def sub(self, years: _ExprIntegerInput=0, quarters: _ExprIntegerInput=0, months: _ExprIntegerInput=0, weeks: _ExprIntegerInput=0, days: _ExprIntegerInput=0, hours: _ExprIntegerInput=0, minutes: _ExprIntegerInput=0, seconds: _ExprIntegerInput=0, milliseconds: _ExprIntegerInput=0, microseconds: _ExprIntegerInput=0, nanoseconds: _ExprIntegerInput=0) -> Pldt | pl.Expr:
        """Subtract calendar months, days and clock increments in that order.

        Parameters
        ----------
        years : integer or one-dimensional integer collection or polars.Expr
            Signed integer amount, scalar or exactly source-length column. Zero is real and a negative
            amount reverses direction; no float truncation.
        quarters : integer or one-dimensional integer collection or polars.Expr
            Signed integer amount, scalar or exactly source-length column. Zero is real and a negative
            amount reverses direction; no float truncation.
        months : integer or one-dimensional integer collection or polars.Expr
            Signed integer amount, scalar or exactly source-length column. Zero is real and a negative
            amount reverses direction; no float truncation.
        weeks : integer or one-dimensional integer collection or polars.Expr
            Signed integer amount, scalar or exactly source-length column. Zero is real and a negative
            amount reverses direction; no float truncation.
        days : integer or one-dimensional integer collection or polars.Expr
            Signed integer amount, scalar or exactly source-length column. Zero is real and a negative
            amount reverses direction; no float truncation.
        hours : integer or one-dimensional integer collection or polars.Expr
            Signed integer amount, scalar or exactly source-length column. Zero is real and a negative
            amount reverses direction; no float truncation.
        minutes : integer or one-dimensional integer collection or polars.Expr
            Signed integer amount, scalar or exactly source-length column. Zero is real and a negative
            amount reverses direction; no float truncation.
        seconds : integer or one-dimensional integer collection or polars.Expr
            Signed integer amount, scalar or exactly source-length column. Zero is real and a negative
            amount reverses direction; no float truncation.
        milliseconds : integer or one-dimensional integer collection or polars.Expr
            Signed integer amount, scalar or exactly source-length column. Zero is real and a negative
            amount reverses direction; no float truncation.
        microseconds : integer or one-dimensional integer collection or polars.Expr
            Signed integer amount, scalar or exactly source-length column. Zero is real and a negative
            amount reverses direction; no float truncation.
        nanoseconds : integer or one-dimensional integer collection or polars.Expr
            Signed integer amount, scalar or exactly source-length column. Zero is real and a negative
            amount reverses direction; no float truncation.

        Returns
        -------
        Pldt | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            An argument or eager source dtype has an unsupported type, or a
            numeric argument received a boolean. On Expr.pldt, invalid Python
            option types fail when the expression is created.
        ValueError
            An increment cannot be represented at the current unit without
            precision loss, or a field or collection length/shape is invalid.
            On Expr.pldt, invalid Python option values fail when the
            expression is created.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the
            supported range of its named time zone, or the result exceeds the
            current unit's capacity. On Expr.pldt, out-of-range literal Python
            integers fail when the expression is created.
        polars.exceptions.ComputeError
            On Expr.pldt, unsupported input dtypes fail during planning, and
            precision loss, invalid values, regional range errors, or unit
            overflow fail during select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Each increment is an integer. Omitted increments are zero, and negative increments reverse direction. An explicit None is invalid. The combined month change is applied before days and clock increments, with month-end adjustment on the resulting month.
        A scalar applies to each row. One-dimensional inputs pair by position and must match the source length, including missing rows.
        """
        return _date_operation(self, "sub", (years, quarters, months, weeks, days, hours, minutes, seconds, milliseconds, microseconds, nanoseconds), "sub")
