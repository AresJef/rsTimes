"""Apply period boundaries and rounding."""

from __future__ import annotations

from .._core import opcodes as _op
from polars.plugins import register_plugin_function
from typing import TYPE_CHECKING, Literal, SupportsIndex, overload
from . import _PLUGIN_PATH, _PldtT, _bindings, pl
from .._core.polars_interop import plain_series as _plain_series
from .state import _arrow_result, _date_input
from .._core.types import is_text
from .._native import _integer_arg, _pldt_frequency, _pldt_period, _pldt_period_prepare
from ..errors import _own_error, _raise_argument_context
from .pandas_interop import pandas_types as _pandas_types

if TYPE_CHECKING:
    from ..pldt import Pldt
    from .namespaces import _ExprNamespace, _SeriesNamespace


def _bind_annotations() -> None:
    """Resolve postponed annotations in this module's own namespace."""
    if not TYPE_CHECKING:
        global Pldt, _SeriesNamespace, _ExprNamespace
        Pldt = _bindings.public
        _SeriesNamespace = _bindings.series
        _ExprNamespace = _bindings.expr


@overload
def _period_operation(owner: _PldtT, kind: object, token: object, value: object, mode: object, query: Literal[False], method: object) -> _PldtT:
    ...

@overload
def _period_operation(owner: _SeriesNamespace, kind: object, token: object, value: object, mode: object, query: Literal[False], method: object) -> Pldt:
    ...

@overload
def _period_operation(owner: _ExprNamespace, kind: object, token: object, value: object, mode: object, query: bool, method: object) -> pl.Expr:
    ...

@overload
def _period_operation(owner: object, kind: object, token: object, value: object, mode: object, query: Literal[False], method: object) -> Pldt | pl.Expr:
    ...

@overload
def _period_operation(owner: object, kind: object, token: object, value: object, mode: object, query: Literal[True], method: object) -> pl.Series | pl.Expr:
    ...

def _period_operation(owner, kind, token, value, mode, query, method):
    """Prepare a static period/grid once and enter its shared native loop."""
    pandas = _pandas_types()
    pd = pandas.module
    entry = "Pldt." + method
    try:
        if kind in ("boundary", "snap") and not is_text(token):
            raise _own_error(TypeError("requires a period string or a supported saved name"), "unit", token)
        if kind == "fsp":
            value = _integer_arg(value, entry, "precision")
        elif kind == "round":
            if pd is not None and issubclass(type(value), pd.DateOffset):
                plan, _, delegated = pandas.frequency(value)
                if delegated or plan is None:
                    raise _own_error(ValueError("requires a positive fixed frequency"), "freq", value)
            else:
                try:
                    plan = _pldt_frequency(value)
                except ValueError as error:
                    _raise_argument_context(error, entry, "freq", value)
            step = None if plan is None else plan.rounding_step
            if step is None or step <= 0:
                raise _own_error(ValueError("requires a positive fixed frequency such as '15min', 'h' or 'D'"), "freq", value)
            value = step
        context = _pldt_period_prepare(kind, token, value, mode, query, entry)
        if isinstance(owner, _bindings.expr):
            return register_plugin_function(plugin_path=_PLUGIN_PATH, function_name="pldt_period", args=[owner._expr],
                                            kwargs={"prepared": context.plugin_data()}, is_elementwise=True)
        actual = owner._series if isinstance(owner, _bindings.series) else owner
        cls = type(actual) if isinstance(actual, _bindings.public) else _bindings.public
        target = pl.Series if query or cls is not _bindings.public else _bindings.public
        source = _plain_series(actual)
        carrier = _date_input(source, "requires a Datetime source; use parse/fromdate first")
        result = _arrow_result(source, carrier, _pldt_period(carrier, context, target))
        return result if query or cls is _bindings.public else cls(result)
    except Exception as error:
        _raise_argument_context(error, entry, "arguments", None)

class _PeriodMethods:
    """Shared date boundaries and names, distinct from native numerical methods."""
    def to_first_of(self, unit: str) -> Pldt | pl.Expr:
        """Move to the first calendar day of the selected period, keeping the time of day.

        The clock and subsecond digits are carried to the selected calendar day. A regional gap can require a valid clock on that day. If the entire selected day is missing, the operation raises an error.

        Parameters
        ----------
        unit : str
            One natural period: 'Y', 'Q', 'M', 'W', or a saved month name;
            not an arbitrary multi-step frequency.

        Returns
        -------
        Pldt | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            The unit argument or eager source dtype has an unsupported type.
            On Expr.pldt, invalid Python option types fail when the expression
            is created.
        ValueError
            The unit name is unknown or invalid, or a selected regional day
            has no valid local datetime. On Expr.pldt, invalid unit names fail
            when the expression is created.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the
            supported range of its named time zone, or the result exceeds the
            current unit's capacity.
        polars.exceptions.ComputeError
            On Expr.pldt, unsupported input dtypes fail during planning, and
            missing regional days, regional range errors, or unit overflow
            fail during select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Examples
        --------

        For Expr.pldt.to_first_of, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/expressions-operations.html#reader-expr-month-boundaries

        For Series.pldt.to_first_of, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/pldt-operations.html#reader-series-month-boundaries

        For Pldt.to_first_of, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/pldt-operations.html#reader-pldt-month-boundaries
        """
        return _period_operation(self, "boundary", unit, 0, _op.BOUNDARY_FIRST, False, "to_first_of")

    def is_first_of(self, unit: str) -> pl.Series | pl.Expr:
        """Test whether each date falls on the first calendar day of the selected period.

        Parameters
        ----------
        unit : str
            One natural period: 'Y', 'Q', 'M', 'W', or a saved month name;
            not an arbitrary multi-step frequency.

        Returns
        -------
        pl.Series | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            The unit argument or eager source dtype has an unsupported type.
            On Expr.pldt, invalid Python option types fail when the expression
            is created.
        ValueError
            The unit name is unknown or invalid. On Expr.pldt, invalid unit
            names fail when the expression is created.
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

        Examples
        --------

        For Expr.pldt.is_first_of, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/expressions-operations.html#reader-expr-month-boundaries

        For Series.pldt.is_first_of, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/pldt-operations.html#reader-series-month-boundaries

        For Pldt.is_first_of, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/pldt-operations.html#reader-pldt-month-boundaries
        """
        return _period_operation(self, "boundary", unit, 0, _op.BOUNDARY_FIRST, True, "is_first_of")

    def to_last_of(self, unit: str) -> Pldt | pl.Expr:
        """Move to the last calendar day of the selected period, keeping the time of day.

        The clock and subsecond digits are carried to the selected calendar day. A regional gap can require a valid clock on that day. If the entire selected day is missing, the operation raises an error.

        Parameters
        ----------
        unit : str
            One natural period: 'Y', 'Q', 'M', 'W', or a saved month name;
            not an arbitrary multi-step frequency.

        Returns
        -------
        Pldt | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            The unit argument or eager source dtype has an unsupported type.
            On Expr.pldt, invalid Python option types fail when the expression
            is created.
        ValueError
            The unit name is unknown or invalid, or a selected regional day
            has no valid local datetime. On Expr.pldt, invalid unit names fail
            when the expression is created.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the
            supported range of its named time zone, or the result exceeds the
            current unit's capacity.
        polars.exceptions.ComputeError
            On Expr.pldt, unsupported input dtypes fail during planning, and
            missing regional days, regional range errors, or unit overflow
            fail during select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Examples
        --------

        For Expr.pldt.to_last_of, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/expressions-operations.html#reader-expr-month-boundaries

        For Series.pldt.to_last_of, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/pldt-operations.html#reader-series-month-boundaries

        For Pldt.to_last_of, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/pldt-operations.html#reader-pldt-month-boundaries
        """
        return _period_operation(self, "boundary", unit, 0, _op.BOUNDARY_LAST, False, "to_last_of")

    def is_last_of(self, unit: str) -> pl.Series | pl.Expr:
        """Test whether each date falls on the last calendar day of the selected period.

        Parameters
        ----------
        unit : str
            One natural period: 'Y', 'Q', 'M', 'W', or a saved month name;
            not an arbitrary multi-step frequency.

        Returns
        -------
        pl.Series | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            The unit argument or eager source dtype has an unsupported type.
            On Expr.pldt, invalid Python option types fail when the expression
            is created.
        ValueError
            The unit name is unknown or invalid. On Expr.pldt, invalid unit
            names fail when the expression is created.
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
        return _period_operation(self, "boundary", unit, 0, _op.BOUNDARY_LAST, True, "is_last_of")

    def to_start_of(self, unit: str) -> Pldt | pl.Expr:
        """Move to the first valid instant of the selected period.

        Use the first or last valid time in the selected period, at the source precision. For example, a millisecond day ends at 23:59:59.999.

        Parameters
        ----------
        unit : str
            One natural period: 'Y', 'Q', 'M', 'W', 'D', 'h', 'm', 'min', 's',
            'ms', 'us', 'ns', or a saved month or weekday name.

        Returns
        -------
        Pldt | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            The unit argument or eager source dtype has an unsupported type.
            On Expr.pldt, invalid Python option types fail when the expression
            is created.
        ValueError
            The unit name is unknown or invalid, or a selected regional day
            has no valid local datetime. On Expr.pldt, invalid unit names fail
            when the expression is created.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the
            supported range of its named time zone, or the result exceeds the
            current unit's capacity.
        polars.exceptions.ComputeError
            On Expr.pldt, unsupported input dtypes fail during planning, and
            missing regional days, regional range errors, or unit overflow
            fail during select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Examples
        --------

        For Expr.pldt.to_start_of, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/expressions-operations.html#reader-expr-month-boundaries

        For Series.pldt.to_start_of, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/pldt-operations.html#reader-series-month-boundaries

        For Pldt.to_start_of, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/pldt-operations.html#reader-pldt-month-boundaries
        """
        return _period_operation(self, "boundary", unit, 0, _op.BOUNDARY_START, False, "to_start_of")

    def is_start_of(self, unit: str) -> pl.Series | pl.Expr:
        """Test whether each time equals the first valid instant of the selected period.

        Parameters
        ----------
        unit : str
            One natural period: 'Y', 'Q', 'M', 'W', 'D', 'h', 'm', 'min', 's',
            'ms', 'us', 'ns', or a saved month or weekday name.

        Returns
        -------
        pl.Series | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            The unit argument or eager source dtype has an unsupported type.
            On Expr.pldt, invalid Python option types fail when the expression
            is created.
        ValueError
            The unit name is unknown or invalid. On Expr.pldt, invalid unit
            names fail when the expression is created.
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

        Examples
        --------

        For Expr.pldt.is_start_of, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/expressions-operations.html#reader-expr-month-boundaries

        For Series.pldt.is_start_of, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/pldt-operations.html#reader-series-month-boundaries

        For Pldt.is_start_of, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/pldt-operations.html#reader-pldt-month-boundaries
        """
        return _period_operation(self, "boundary", unit, 0, _op.BOUNDARY_START, True, "is_start_of")

    def to_end_of(self, unit: str) -> Pldt | pl.Expr:
        """Move to the last valid instant of the selected period in the current unit.

        Use the first or last valid time in the selected period, at the source precision. For example, a millisecond day ends at 23:59:59.999.

        Parameters
        ----------
        unit : str
            One natural period: 'Y', 'Q', 'M', 'W', 'D', 'h', 'm', 'min', 's',
            'ms', 'us', 'ns', or a saved month or weekday name.

        Returns
        -------
        Pldt | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            The unit argument or eager source dtype has an unsupported type.
            On Expr.pldt, invalid Python option types fail when the expression
            is created.
        ValueError
            The unit name is unknown or invalid, or a selected regional day
            has no valid local datetime. On Expr.pldt, invalid unit names fail
            when the expression is created.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the
            supported range of its named time zone, or the result exceeds the
            current unit's capacity.
        polars.exceptions.ComputeError
            On Expr.pldt, unsupported input dtypes fail during planning, and
            missing regional days, regional range errors, or unit overflow
            fail during select or collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Examples
        --------

        For Expr.pldt.to_end_of, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/expressions-operations.html#reader-expr-month-boundaries

        For Series.pldt.to_end_of, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/pldt-operations.html#reader-series-month-boundaries

        For Pldt.to_end_of, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/pldt-operations.html#reader-pldt-month-boundaries
        """
        return _period_operation(self, "boundary", unit, 0, _op.BOUNDARY_END, False, "to_end_of")

    def is_end_of(self, unit: str) -> pl.Series | pl.Expr:
        """Test whether each time equals the last valid instant in the current unit.

        Parameters
        ----------
        unit : str
            One natural period: 'Y', 'Q', 'M', 'W', 'D', 'h', 'm', 'min', 's',
            'ms', 'us', 'ns', or a saved month or weekday name.

        Returns
        -------
        pl.Series | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            The unit argument or eager source dtype has an unsupported type.
            On Expr.pldt, invalid Python option types fail when the expression
            is created.
        ValueError
            The unit name is unknown or invalid. On Expr.pldt, invalid unit
            names fail when the expression is created.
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
        return _period_operation(self, "boundary", unit, 0, _op.BOUNDARY_END, True, "is_end_of")

    def normalize(self) -> Pldt | pl.Expr:
        """Return the real start of this local day, staying within the day.

        Choose the first valid instant of the source's local calendar day.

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
        return _period_operation(self, "boundary", "D", 0, _op.BOUNDARY_START, False, "normalize")

    def snap(self, unit: str='s') -> Pldt | pl.Expr:
        """Select the nearest real period start; equal distances select later.

        Parameters
        ----------
        unit : str
            One natural Y/Q/M/W/D/h/m/min/s/ms/us/ns period or an exact saved month/weekday name; no
            arbitrary multi-step frequency or numeric weekday.

        Returns
        -------
        Pldt | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            The unit argument or eager source dtype has an unsupported type.
            On Expr.pldt, invalid Python option types fail when the expression
            is created.
        ValueError
            The unit name is unknown or invalid, or a selected regional day
            has no valid local datetime. On Expr.pldt, invalid unit names fail
            when the expression is created.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the
            supported range of its named time zone, or the result exceeds the
            current unit's capacity.
        polars.exceptions.ComputeError
            On Expr.pldt, unsupported input dtypes fail during planning, and
            missing regional days, regional range errors, or unit overflow
            fail during select or collect.

        Notes
        -----
        A repeated calendar start (D, W, M, Q, Y) uses its first occurrence
        (fold=0), including midnight in America/Havana. Clock periods (h, min,
        s and finer) preserve both occurrences.

        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Examples
        --------
        On a native Polars Series

        >>> import polars as pl
        >>> import rstimes.pldt
        >>> source = pl.Series("event", ["2024-01-02 11:59", "2024-01-02 12:00", None])
        >>> dates = source.str.to_datetime(time_unit="us").pldt.snap("D")
        >>> print(dates.isoformat().to_list())
        ['2024-01-02T00:00:00', '2024-01-03T00:00:00', None]

        In a Polars query

        >>> import polars as pl
        >>> import rstimes.pldt
        >>> frame = pl.DataFrame({"event": ["2024-01-02 11:59", "2024-01-02 12:00", None]})
        >>> expr = pl.col("event").pldt.parse(unit="us").pldt.snap("D")
        >>> print(frame.lazy().select(expr).collect()["event"].dt.strftime("%Y-%m-%dT%H:%M:%S").to_list())
        ['2024-01-02T00:00:00', '2024-01-03T00:00:00', None]

        On a Pldt

        >>> from rstimes import Pldt
        >>> events = Pldt(["2024-01-02 11:59", "2024-01-02 12:00", None])
        >>> print(events.snap("D").isoformat().to_list())
        ['2024-01-02T00:00:00', '2024-01-03T00:00:00', None]
        """
        return _period_operation(self, "snap", unit, 0, 0, False, "snap")

    def fsp(self, precision: SupportsIndex) -> Pldt | pl.Expr:
        """Truncate the fractional second, preserving the current storage unit.

        Parameters
        ----------
        precision : int
            Single integer number of fractional-second digits. Negative values fail; 9 or more preserve
            existing precision without inventing finer data.

        Returns
        -------
        Pldt | pl.Expr
            A date column or query result for direct calls. The Expr accessor returns
            a native expression to evaluate inside a query.

        Raises
        ------
        TypeError
            The precision argument or eager source dtype has an unsupported
            type, or precision received a boolean. On Expr.pldt, invalid
            Python option types fail when the expression is created.
        ValueError
            The precision value is negative. On Expr.pldt, invalid precision
            values fail when the expression is created.
        OverflowError
            For eager Pldt and Series.pldt calls, a date falls outside the
            supported range of its named time zone, or the result exceeds the
            current unit's capacity.
        polars.exceptions.ComputeError
            On Expr.pldt, unsupported input dtypes fail during planning, and
            regional range errors or unit overflow fail during select or
            collect.

        Notes
        -----
        In a Polars query, invalid Python options can fail when the expression is created.
        Polars checks its input types when planning and evaluates values in select or collect.
        An execution error can report a position within its input batch.

        Examples
        --------

        For Expr.pldt.fsp, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/expressions-operations.html#reader-expr-second-grid

        For Series.pldt.fsp, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/pldt-operations.html#reader-series-second-grid

        For Pldt.fsp, see
        https://aresjef.github.io/rsTimes/1.1.2/guides/pldt-operations.html#reader-pldt-second-grid
        """
        return _period_operation(self, "fsp", None, precision, 0, False, "fsp")
