"""Internal Polars date column implementation."""

from .._core.optional import require_polars, _warn_dependency_version
from .._native import _configure_optional

import datetime as _dt
import numpy as np
from pathlib import Path
from zoneinfo import ZoneInfo
from typing import Literal, SupportsIndex, TypeAlias, TypeVar
from ..delta import Delta
from .. import _native
from .._core.types import validate_unit
from .._core.protocol import definition
from ..errors import _external_error
from typing import TYPE_CHECKING, cast, overload

if TYPE_CHECKING:
    from collections.abc import Iterable
    import pandas as pd
    from pandas._libs.missing import NAType as _NAType
    from pandas._libs.tslibs.nattype import NaTType as _NaTType
    import polars as pl
    from ..pldt import Pldt
    from .namespaces import _ExprNamespace, _SeriesNamespace
    from pandas.tseries.offsets import Day, Hour, Micro, Milli, Minute, Nano, Second

    _FixedFrequency: TypeAlias = str | _dt.timedelta | Nano | Micro | Milli | Second | Minute | Hour | Day
else:
    from collections import abc as _abc

    Iterable = _abc.Iterable
    pl = require_polars()
    _warn_dependency_version("polars", pl.__version__)
    # Preserve the public availability check even if the alias was rebound.
    getattr(pl, "Series")
    _FixedFrequency = str | _dt.timedelta

from polars.series.series import Series as _BaseSeries

if not TYPE_CHECKING:
    _configure_optional(None, None, None, _BaseSeries, False)


_Unit: TypeAlias = Literal["ms", "us", "ns"]
_Boolean: TypeAlias = bool | np.bool_
_Zone: TypeAlias = str | _dt.timezone | ZoneInfo | None
_DiffUnit: TypeAlias = Literal["Y", "Q", "M", "W", "D", "h", "m", "min", "s", "ms", "us", "ns"]
_DiffInclusive: TypeAlias = Literal["one", "both", "neither"]
_RangeInclusive: TypeAlias = Literal["both", "left", "right", "neither"]
_Timespec: TypeAlias = Literal[
    "auto", "hours", "h", "minutes", "m", "min", "seconds", "s",
    "milliseconds", "ms", "microseconds", "us", "nanoseconds", "ns",
]
_BinaryNumber: TypeAlias = SupportsIndex | float | np.float16 | np.float32 | np.float64
_RangeEndpoint: TypeAlias = str | _dt.date | np.datetime64 | SupportsIndex | None
type _Missing = None | _NAType | _NaTType
type _DateTickScalar = str | _dt.date | np.datetime64 | SupportsIndex | _Missing
_EpochDateScalar: TypeAlias = str | _dt.date | np.datetime64 | _BinaryNumber
type _DiffScalar = _EpochDateScalar | _Missing
type _RangeFrequency = str | _dt.timedelta | pd.DateOffset | None
type _Column = np.ndarray | pl.Series | pd.Series | pd.Index | pd.api.extensions.ExtensionArray
type _DateCollection = Iterable[_DateTickScalar] | _Column
type _DiffInput = _DiffScalar | Iterable[_DiffScalar] | _Column
type _CombineDate = _EpochDateScalar | _Missing | Iterable[_EpochDateScalar | _Missing] | _Column
type _TimeScalar = _dt.time | _EpochDateScalar | _Missing
type _CombineTime = _TimeScalar | Iterable[_TimeScalar] | _Column
type _IntegerInput = SupportsIndex | Iterable[SupportsIndex] | np.ndarray | pl.Series
type _CalendarInput = SupportsIndex | _Missing | Iterable[SupportsIndex | _Missing] | _Column
type _OptionalField = SupportsIndex | None | Iterable[SupportsIndex | None] | np.ndarray | pl.Series
type _Selection = SupportsIndex | str | None | Iterable[SupportsIndex | str | None] | np.ndarray | pl.Series
type _QuerySelection = SupportsIndex | str | Iterable[SupportsIndex | str] | np.ndarray | pl.Series
type _ExprIntegerInput = _IntegerInput | pl.Expr
_ExprCalendarInput: TypeAlias = _CalendarInput | pl.Expr
type _ExprOptionalField = _OptionalField | pl.Expr
type _ExprSelection = _Selection | pl.Expr
type _ExprQuerySelection = _QuerySelection | pl.Expr
type _NumericInput = _BinaryNumber | _Missing | Iterable[_BinaryNumber | _Missing] | _Column
type _ActualDateInput = _dt.date | _Missing | Iterable[_dt.date | _Missing] | _Column
type _DatetimeInput = _dt.datetime | _Missing | Iterable[_dt.datetime | _Missing] | _Column
type _NumpyDateInput = np.datetime64 | _Missing | Iterable[np.datetime64 | _Missing] | np.ndarray
type _IsoInput = str | _Missing | Iterable[str | _Missing] | _Column
type _BooleanMask = Iterable[_Boolean] | _Column
_Ambiguous: TypeAlias = Literal["raise", "NaT", "infer"] | _Boolean | _BooleanMask
_ExprAmbiguous: TypeAlias = _Ambiguous | pl.Expr
_Nonexistent: TypeAlias = Literal["raise", "NaT", "shift_forward", "shift_backward"] | _dt.timedelta
type _DeltaInput = Delta | Iterable[Delta] | np.ndarray | pl.Series
_SeriesT = TypeVar("_SeriesT", bound="pl.Series")

_PldtT = TypeVar("_PldtT", bound="Pldt")

_WIRE_VERSION = 1


class _Bindings:
    """Concrete classes become available once all three definitions are complete."""

    public: type["Pldt"]
    series: type["_SeriesNamespace"]
    expr: type["_ExprNamespace"]

    def bind(self, public: type["pl.Series"], series: type["_SeriesNamespace"],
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
