"""Admit only real pandas column and scalar types already loaded by the user."""

from collections.abc import Mapping
from datetime import date, datetime
from types import ModuleType
from typing import Any

from . import pl
from .._core.optional import configure_pandas, loaded_pandas
from .._native import _pldt_register_missing


class _PandasTypes:
    def __init__(self, module: Any):
        self.module = module
        self.indexed = (module.Series, module.Index) if module is not None else ()
        self.column = (*self.indexed, module.api.extensions.ExtensionArray) if module is not None else ()
        self.table = (module.DataFrame, module.MultiIndex) if module is not None else ()
        self.rejected_policy = (pl.DataFrame, pl.LazyFrame, Mapping, set, frozenset, *self.table)
        self.rejected_collection = (Mapping, set, frozenset, pl.DataFrame, pl.LazyFrame, pl.Expr, *self.table)
        self.rejected_constructor = (str, bytes, bytearray, date, *self.rejected_collection)
        self.named_column = (pl.Series, *self.column)
        self.datetime_array = (module.arrays.DatetimeArray,) if module is not None else ()
        self.timedelta_array = (module.arrays.TimedeltaArray,) if module is not None else ()
        self.arrow_array = (module.arrays.ArrowExtensionArray,) if module is not None else ()
        self.arrow_dtype = (module.ArrowDtype,) if module is not None else ()
        self.timestamp_scalars = (datetime, module.Timestamp) if module is not None else ()

        if module is not None:
            from .._pddt.range import frequency, mature_units

            self.frequency = frequency
            self.mature_units = mature_units


_ABSENT = _PandasTypes(None)
_pandas: _PandasTypes | None = None


def pandas_types():
    global _pandas
    cached = _pandas
    if cached is not None:
        return cached

    module = loaded_pandas()
    if module is None or not issubclass(type(module), ModuleType):
        return _ABSENT
    namespace = ModuleType.__getattribute__(module, "__dict__")
    # Importing pandas can re-enter a public API before its top-level exports
    # are available. Leave the probe retryable until those exports are present.
    if not all(name in namespace for name in (
        "Series", "Index", "DataFrame", "MultiIndex", "Timestamp", "Timedelta",
        "NA", "NaT", "__version__", "api", "arrays", "ArrowDtype",
    )):
        return _ABSENT
    current = _PandasTypes(module)
    configure_pandas(module)
    _pldt_register_missing(module.NA, module.NaT)
    _pandas = current
    return current
