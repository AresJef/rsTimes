"""Accurate private result types keep checked Python/Rust callers connected."""
from typing import assert_type
import polars as pl
from rstimes import Pldt, Pydt
from rstimes._native import (
    _date_transform_roles, _integer_arg, _pldt_as_unit, _pldt_component_column,
    _pldt_component_objects, _PldtField, _pldt_copy_core, _pydt_copy_date, _strftime_prepare,
)

assert_type(_integer_arg(1, "typing", "value"), int)
assert_type(_pldt_copy_core(pl.Series([0]), False, 0, Pldt), tuple[Pldt, int])
assert_type(Pydt.frommicroseconds(0), Pydt)
assert_type(_pydt_copy_date(Pydt, value=Pydt(2024, 1, 1), tz=None), Pydt)
assert_type(_strftime_prepare("%f").plugin_data(), dict[str, object])
assert_type(_date_transform_roles("replace"), list[tuple[str, bool]])
assert_type(_pldt_as_unit(pl.Series([0]), Pldt, "ns"), Pldt)
assert_type(_pldt_component_column(pl.Series([1]), "add", 0, "Pldt.add"), pl.Series | _PldtField)
assert_type(_pldt_component_objects(1, False, "add", 0, "Pldt.add"), tuple[pl.Series | _PldtField | int | None, bool])
