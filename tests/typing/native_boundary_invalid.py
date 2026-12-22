"""These mistakes must be rejected without changing runtime validation."""
from rstimes import Pldt, Pydt
from rstimes._native import _integer_arg, _pldt_component_column, _pydt_copy_date

_integer_arg(1, 2, "value")
_pldt_component_column(object(), "replace", 0, "Pldt.replace")
Pydt.frommicroseconds("one")
_pydt_copy_date(cls=Pydt, value=Pydt(2024, 1, 1), tz=None)
