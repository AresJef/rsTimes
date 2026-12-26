"""Apply period boundaries and rounding."""

from __future__ import annotations

from . import _entry

from .._core import opcodes as _op
from polars.plugins import register_plugin_function
from typing import TYPE_CHECKING, Literal, SupportsIndex, overload
from . import _PLUGIN_PATH, _PldtT, _bindings, pl
from .._core.types import is_text
from .._native import _integer_arg, _pldt_frequency, _pldt_period_eager, _pldt_period_prepare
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
    entry = _entry(owner, method)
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
        if isinstance(owner, _bindings.expr):
            context = _pldt_period_prepare(kind, token, value, mode, query, entry)
            return register_plugin_function(plugin_path=_PLUGIN_PATH, function_name="pldt_period", args=[owner._expr],
                                            kwargs={"prepared": context.plugin_data()}, is_elementwise=True)
        actual = owner._series if isinstance(owner, _bindings.series) else owner
        return _pldt_period_eager(actual, kind, token, value, mode, query, entry)
    except Exception as error:
        _raise_argument_context(error, entry, "arguments", None)

class _PeriodMethods:
    """Shared date boundaries and names, distinct from native numerical methods."""
    def to_first_of(self, unit: str) -> Pldt | pl.Expr:
        """Move to the first calendar day of the selected period, keeping the time of day."""
        return _period_operation(self, "boundary", unit, 0, _op.BOUNDARY_FIRST, False, "to_first_of")

    def is_first_of(self, unit: str) -> pl.Series | pl.Expr:
        """Test whether each date falls on the first calendar day of the selected period."""
        return _period_operation(self, "boundary", unit, 0, _op.BOUNDARY_FIRST, True, "is_first_of")

    def to_last_of(self, unit: str) -> Pldt | pl.Expr:
        """Move to the last calendar day of the selected period, keeping the time of day."""
        return _period_operation(self, "boundary", unit, 0, _op.BOUNDARY_LAST, False, "to_last_of")

    def is_last_of(self, unit: str) -> pl.Series | pl.Expr:
        """Test whether each date falls on the last calendar day of the selected period."""
        return _period_operation(self, "boundary", unit, 0, _op.BOUNDARY_LAST, True, "is_last_of")

    def to_start_of(self, unit: str) -> Pldt | pl.Expr:
        """Move to the first valid instant of the selected period."""
        return _period_operation(self, "boundary", unit, 0, _op.BOUNDARY_START, False, "to_start_of")

    def is_start_of(self, unit: str) -> pl.Series | pl.Expr:
        """Test whether each time equals the first valid instant of the selected period."""
        return _period_operation(self, "boundary", unit, 0, _op.BOUNDARY_START, True, "is_start_of")

    def to_end_of(self, unit: str) -> Pldt | pl.Expr:
        """Move to the last valid instant of the selected period in the current unit."""
        return _period_operation(self, "boundary", unit, 0, _op.BOUNDARY_END, False, "to_end_of")

    def is_end_of(self, unit: str) -> pl.Series | pl.Expr:
        """Test whether each time equals the last valid instant in the current unit."""
        return _period_operation(self, "boundary", unit, 0, _op.BOUNDARY_END, True, "is_end_of")

    def normalize(self) -> Pldt | pl.Expr:
        """Return the real start of this local day, staying within the day."""
        return _period_operation(self, "boundary", "D", 0, _op.BOUNDARY_START, False, "normalize")

    def snap(self, unit: str='s') -> Pldt | pl.Expr:
        """Select the nearest real period start; equal distances select later."""
        return _period_operation(self, "snap", unit, 0, 0, False, "snap")

    def fsp(self, precision: SupportsIndex) -> Pldt | pl.Expr:
        """Truncate the fractional second, preserving the current storage unit."""
        return _period_operation(self, "fsp", None, precision, 0, False, "fsp")
