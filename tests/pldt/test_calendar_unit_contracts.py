"""DCR06: nine calendar factories require a real unit; omission still means us."""
import ast
from datetime import date
import inspect
from pathlib import Path

import polars as pl
import pytest

from rstimes import Pldt
from rstimes.pldt import _ExprNamespace, _SeriesNamespace

pytestmark = pytest.mark.polars


OMITTED = object()
METHODS = ("fromordinal", "fromisocalendar", "fromdayofyear")


def invoke(host, method, option):
    first = [date(2024, 1, 1).toordinal(), None] if method == "fromordinal" else [2024, None]
    remaining = () if method == "fromordinal" else (1, 1) if method == "fromisocalendar" else (1,)
    options = {} if option is OMITTED else {"unit": option}
    if host == "class":
        return getattr(Pldt, method)(first, *remaining, **options)
    if host == "series":
        return getattr(pl.Series("value", first).pldt, method)(*remaining, **options)
    expr = getattr(pl.col("value").pldt, method)(*remaining, **options)
    assert isinstance(expr, pl.Expr)
    return pl.DataFrame({"value": first}).lazy().select(expr).collect().to_series()


@pytest.mark.parametrize("host", ("class", "series", "expr"))
@pytest.mark.parametrize("method", METHODS)
@pytest.mark.parametrize("option", (OMITTED, "ms", "us", "ns", None, "s", "unknown"),
                         ids=("omitted", "ms", "us", "ns", "None", "s", "unknown"))
def test_all_calendar_factory_unit_roles(host, method, option):
    if option is None:
        with pytest.raises(TypeError, match="unit"):
            invoke(host, method, option)
    elif option in ("s", "unknown"):
        with pytest.raises(ValueError, match="unit"):
            invoke(host, method, option)
    else:
        unit = "us" if option is OMITTED else option
        result = invoke(host, method, option)
        assert type(result) is (pl.Series if host == "expr" else Pldt)
        factor = {"ms": 1000, "us": 1000000, "ns": 1000000000}[unit]
        assert result.dtype == pl.Datetime(unit)
        assert result.to_physical().to_list() == [19723 * 86400 * factor, None]


@pytest.mark.parametrize("owner", (Pldt, _SeriesNamespace, _ExprNamespace))
@pytest.mark.parametrize("method", METHODS)
def test_calendar_annotation_and_docstring_agree_with_none_rejection(owner, method):
    function = getattr(owner, method)
    parameter = inspect.signature(function).parameters["unit"]
    assert parameter.default == "us" and "None" not in str(parameter.annotation)
    stub = Path(inspect.getfile(Pldt)).with_suffix(".pyi")
    module = ast.parse(stub.read_text(encoding="utf-8"))
    cls = next(node for node in module.body if isinstance(node, ast.ClassDef) and node.name == owner.__name__)
    declaration = next(node for node in cls.body if isinstance(node, ast.FunctionDef) and node.name == method)
    doc = ast.get_docstring(declaration)
    assert doc and "Explicit None is not accepted" in doc
    assert function.__doc__ == doc.splitlines()[0]


def test_constructor_none_keeps_its_distinct_initial_selection_role():
    source = pl.Series([0]).cast(pl.Datetime("ms"))
    value = Pldt(source, unit=None)
    assert value.dtype == pl.Datetime("ms")
