"""Internal Polars date column implementation."""

from .._core.optional import require_polars, _warn_dependency_version
from .._native import _configure_optional

import datetime as _dt
import numpy as np
from collections.abc import Iterable
from pathlib import Path
from typing import Literal, SupportsFloat, SupportsIndex, TypeAlias, TypeVar
from ..delta import Delta
from .. import _native
from .._core.types import validate_unit
from .._core.protocol import definition
from ..errors import _external_error
from typing import TYPE_CHECKING, cast, overload

if TYPE_CHECKING:
    import polars as pl
    from ..pldt import Pldt
    from .namespaces import _ExprNamespace, _SeriesNamespace
    from pandas.tseries.offsets import Day, Hour, Micro, Milli, Minute, Nano, Second

    _FixedFrequency: TypeAlias = str | _dt.timedelta | Nano | Micro | Milli | Second | Minute | Hour | Day
else:
    pl = require_polars()
    _warn_dependency_version("polars", pl.__version__)
    _configure_optional(None, None, None, pl.Series, False)
    _FixedFrequency = str | _dt.timedelta


_Unit: TypeAlias = Literal["ms", "us", "ns"]
_Boolean: TypeAlias = bool | np.bool_
_Zone: TypeAlias = str | _dt.tzinfo | None
_DateValue: TypeAlias = str | _dt.date | np.datetime64 | SupportsIndex | float | np.float16 | np.float32 | np.float64 | None
_DateCollection: TypeAlias = Iterable[_DateValue] | np.ndarray | pl.Series
_DateInput: TypeAlias = _DateValue | _DateCollection
_DiffValue: TypeAlias = str | _dt.date | np.datetime64 | SupportsIndex | float
_DiffInput: TypeAlias = _DiffValue | Iterable[_DiffValue] | np.ndarray | pl.Series
_IntegerInput: TypeAlias = SupportsIndex | Iterable[SupportsIndex] | np.ndarray | pl.Series
_CalendarInput: TypeAlias = SupportsIndex | None | Iterable[SupportsIndex | None] | np.ndarray | pl.Series
_OptionalField: TypeAlias = SupportsIndex | None | Iterable[SupportsIndex | None] | np.ndarray | pl.Series
_Selection: TypeAlias = SupportsIndex | str | None | Iterable[SupportsIndex | str | None] | np.ndarray | pl.Series
_QuerySelection: TypeAlias = SupportsIndex | str | Iterable[SupportsIndex | str] | np.ndarray | pl.Series
_ExprIntegerInput: TypeAlias = _IntegerInput | pl.Expr
_ExprCalendarInput: TypeAlias = _CalendarInput | pl.Expr
_ExprOptionalField: TypeAlias = _OptionalField | pl.Expr
_ExprSelection: TypeAlias = _Selection | pl.Expr
_ExprQuerySelection: TypeAlias = _QuerySelection | pl.Expr
_NumericInput: TypeAlias = SupportsIndex | SupportsFloat | None | Iterable[SupportsIndex | SupportsFloat | None] | np.ndarray | pl.Series
_ActualDateInput: TypeAlias = _dt.date | None | Iterable[_dt.date | None] | np.ndarray | pl.Series
_DatetimeInput: TypeAlias = _dt.datetime | None | Iterable[_dt.datetime | None] | np.ndarray | pl.Series
_NumpyDateInput: TypeAlias = np.datetime64 | None | Iterable[np.datetime64 | None] | np.ndarray
_IsoInput: TypeAlias = str | None | Iterable[str | None] | np.ndarray | pl.Series
_CombineTime: TypeAlias = _dt.time | _DateInput | Iterable[_dt.time]
_BooleanMask: TypeAlias = Iterable[_Boolean] | np.ndarray | pl.Series
_Ambiguous: TypeAlias = Literal["raise", "NaT", "infer"] | _Boolean | _BooleanMask
_ExprAmbiguous: TypeAlias = _Ambiguous | pl.Expr
_Nonexistent: TypeAlias = Literal["raise", "NaT", "shift_forward", "shift_backward"] | _dt.timedelta
_DeltaInput: TypeAlias = Delta | Iterable[Delta] | np.ndarray | pl.Series
_SeriesT = TypeVar("_SeriesT", bound=pl.Series)

_PldtT = TypeVar("_PldtT", bound="Pldt")

_WIRE_VERSION = 1


class _Bindings:
    """Concrete classes become available once all three definitions are complete."""

    public: type["Pldt"]
    series: type["_SeriesNamespace"]
    expr: type["_ExprNamespace"]

    def bind(self, public: type[pl.Series], series: type["_SeriesNamespace"],
             expr: type["_ExprNamespace"]) -> None:
        # Pyright sees the projected public stub and the implementation as
        # distinct classes while checking pldt.py itself.
        self.public = cast("type[Pldt]", public)
        self.series = series
        self.expr = expr


_bindings = _Bindings()
_PLUGIN_PATH = Path(_native.__file__)


def _entry(owner, method: str) -> str:
    if isinstance(owner, _bindings.expr):
        return "Expr.pldt." + method
    if isinstance(owner, _bindings.series):
        return "Series.pldt." + method
    return "Pldt." + method


def _construct_series(cls: type[_SeriesT], data, **kwargs) -> _SeriesT:
    """Preserve library ownership only for the inherited construction protocol."""
    public = _bindings.public
    custom = cls is not public and (
        definition(cls, "__new__") is not definition(public, "__new__")
        or definition(cls, "__init__") is not definition(public, "__init__")
        or definition(type(cls), "__call__") is not definition(type(public), "__call__")
    )
    try:
        return cls(data, **kwargs)
    except Exception as error:
        if custom:
            raise _external_error(error)
        raise


_UNITS: tuple[_Unit, ...] = ("ms", "us", "ns")


@overload
def _unit(value: object, optional: Literal[False] = False) -> _Unit: ...

@overload
def _unit(value: object, optional: Literal[True]) -> _Unit | None: ...

def _unit(value, optional=False):
    if value is None and optional:
        return None
    return validate_unit(
        value, _UNITS, "must be a string: 'ms', 'us' or 'ns'",
        "must be 'ms', 'us' or 'ns'; Polars has no Datetime(s)",
    )
