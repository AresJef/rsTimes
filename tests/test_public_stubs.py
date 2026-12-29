"""Check the installed inline types and shared public error boundaries."""

import ast
from datetime import datetime
import inspect
from pathlib import Path
import pickle
import re

import numpy as np
import pandas as pd
import polars as pl
import pytest

from rstimes import Pddt, Pydt, errors, pydt
import rstimes.pldt

pytestmark = [pytest.mark.pandas, pytest.mark.polars]


@pytest.mark.parametrize(
    ("unit", "round_ok", "error_type", "parameter"),
    [
        (1000, True, TypeError, "unit"),
        ("s", True, ValueError, "unit"),
        ("us", 1, TypeError, "round_ok"),
    ],
)
def test_expr_as_unit_reports_the_public_option(unit, round_ok, error_type, parameter):
    with pytest.raises(error_type, match=rf"Expr\.pldt\.as_unit.*{parameter}"):
        pl.col("event").pldt.as_unit(unit, round_ok=round_ok)


def test_expr_as_unit_reports_the_expression_entry_on_invalid_schema():
    query = pl.DataFrame({"event": [1]}).lazy().select(pl.col("event").pldt.as_unit("us"))
    with pytest.raises(pl.exceptions.ComputeError) as caught:
        query.collect_schema()
    assert type(caught.value) is pl.exceptions.ComputeError
    message = str(caught.value).splitlines()[0]
    assert "Expr.pldt.as_unit:" in message
    assert set(re.findall(r"\b(?:Date|Datetime)\b", message)) == {"Date", "Datetime"}


def test_expr_as_unit_validates_schema_and_preserves_values_and_nulls():
    values = pl.Series("event", [-1500, None], dtype=pl.Datetime("ns", "UTC"))
    frame = values.to_frame()
    expr = pl.col("event").pldt.as_unit("us", round_ok=np.bool_(True))
    query = frame.lazy().select(expr)
    assert query.collect_schema()["event"] == pl.Datetime("us", "UTC")
    assert frame.select(expr)["event"].to_physical().to_list() == [-2, None]
    assert query.collect()["event"].to_physical().to_list() == [-2, None]


def test_pddt_wrappers_preserve_the_business_error_and_public_boundaries():
    source = Pddt(["2024-01-31"], unit="us")
    with pytest.raises(TypeError, match=r"Pddt\.to_month.*offset"):
        source.to_month(True)
    with pytest.raises(TypeError, match=r"Pddt\.is_weekday.*weekday"):
        source.is_weekday(object())
    with pytest.raises(TypeError, match=r"Pddt\.toseconds.*utc"):
        source.toseconds(1)

    class BrokenIndex:
        def __index__(self):
            raise business_error

    business_error = RuntimeError("custom offset")
    with pytest.raises(RuntimeError) as caught:
        source.to_month(BrokenIndex())
    assert caught.value is business_error
    assert any("Pddt.to_month" in note for note in caught.value.__notes__)


def test_pydt_combine_exposes_public_method_and_traceback_names():
    code = Pydt.__dict__["combine"].__func__.__code__
    assert code.co_name == "combine"
    assert code.co_qualname == "Pydt.combine"
    assert Pydt.combine.__name__ == "combine"
    assert Pydt.combine.__qualname__ == "Pydt.combine"
    assert str(inspect.signature(Pydt.combine)) == "(date=None, time=None, tz=None)"

    with pytest.raises(TypeError) as caught:
        Pydt.combine(datetime(2024, 5, 7), tz=object())
    names = [frame.name for frame in caught.traceback]
    assert "combine" in names


def test_pydt_combine_preserves_class_binding_and_pickle():
    class Sub(Pydt):
        @classmethod
        def via_super(cls, date, time):
            return super().combine(date, time)

    expected = datetime(2024, 5, 7, 12, 30)
    for method in (Sub.combine, Sub.via_super):
        result = method(expected.date(), expected.time())
        assert type(result) is Sub
        assert result == expected
    assert pickle.loads(pickle.dumps(Pydt.combine)) == Pydt.combine


def test_installed_modules_keep_runtime_signatures_docs_and_inherited_descriptors():
    package = Path(errors.__file__).parent
    assert (package / "pddt.pyi").is_file()
    assert not (package / "errors.pyi").exists()
    assert Pddt.asi8 is pd.DatetimeIndex.asi8
    assert Pydt.weekday is datetime.weekday
    assert errors.ParseError("bad date").args == ("bad date",)
    assert "interpret text" in errors.ParseError.__doc__
    for cls, method, expected in ((Pddt, "to_month", "offset"), (Pydt, "combine", "Examples")):
        stub = ast.parse((package / f"{cls.__name__.lower()}.pyi").read_text(encoding="utf-8"))
        owner = next(node for node in stub.body if isinstance(node, ast.ClassDef) and node.name == cls.__name__)
        member = next(node for node in owner.body if isinstance(node, ast.FunctionDef) and node.name == method)
        doc = ast.get_docstring(member)
        assert doc and expected in doc
        assert getattr(cls, method).__doc__ == doc.splitlines()[0]
    parameters = inspect.signature(Pddt.to_month).parameters
    assert list(parameters) == ["self", "offset", "day"]
    assert parameters["offset"].default is inspect.Parameter.empty
    assert parameters["day"].default is None
    assert parameters["offset"].annotation is not inspect.Parameter.empty
    assert inspect.signature(Pddt.to_month).return_annotation is not inspect.Signature.empty
    assert Pddt(["2024-01-31"]).to_month(1).day.tolist() == [29]
    assert Pydt(2024, 1, 31).to_month(1).day == 29
