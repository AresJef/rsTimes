"""Reject unsupported frequency families and non-builtin direct copy flags."""
import numpy as np
import polars as pl
from pandas.tseries.offsets import MonthEnd
from rstimes import Pldt
from rstimes.pldt import _ExprNamespace

source = Pldt([5, 7, None], unit="ns")
expr = _ExprNamespace(pl.col("stamp"))
source.pldt.floor(MonthEnd())  # expect-error reportArgumentType
source.pldt.ceil(3)  # expect-error reportArgumentType
source.pldt.round(np.timedelta64(3, "ns"))  # expect-error reportArgumentType
expr.floor(MonthEnd())  # expect-error reportArgumentType
expr.ceil(3)  # expect-error reportArgumentType
expr.round(np.timedelta64(3, "ns"))  # expect-error reportArgumentType
source.__array__(copy=np.bool_(True))  # expect-error reportArgumentType
source.__array__(copy=1)  # expect-error reportArgumentType
