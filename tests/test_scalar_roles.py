"""Regression coverage for the shared calendar input boundaries."""
from datetime import datetime, timedelta
from decimal import Decimal

import numpy as np
import pandas as pd
import polars as pl
import pytest

from rstimes import Configs, Delta, Pddt, Pldt, Pydt, _native
from rstimes.errors import ParseError
from rstimes._native import _pldt_as_unit
from rstimes._pddt.ops import _transformed
from rstimes._pldt.transform import _date_operation

pytestmark = [pytest.mark.pandas, pytest.mark.polars]


@pytest.mark.parametrize("method,field", [
    ("replace", "year"), ("to_datetime", "year"), ("add", "years"), ("sub", "years"),
])
@pytest.mark.parametrize("value,message", [
    (np.bool_(True), "boolean values are not accepted"),
    (pd.NA, "an integer is required"),
    (pd.NaT, "an integer is required"),
])
def test_pldt_invalid_scalar_components_report_the_native_field(method, field, value, message):
    source = Pldt(["2024-01-01"], unit="us")
    eager = source.pldt if method == "replace" else source
    entry = r"Series\.pldt\.replace" if method == "replace" else rf"Pldt\.{method}"
    with pytest.raises(TypeError, match=rf"{entry}.*\b{field}\b.*{message}"):
        getattr(eager, method)(**{field: value})
    with pytest.raises(TypeError, match=rf"Expr\.pldt\.{method}.*\b{field}\b.*{message}"):
        getattr(pl.col("stamp").pldt, method)(**{field: value})


@pytest.mark.parametrize("carrier", [pd.Series, pd.Index, pd.array], ids=["series", "index", "extension_array"])
@pytest.mark.parametrize("execution", ["pldt", "series_pldt", "select", "collect", "streaming"])
@pytest.mark.parametrize("method,field,values,dtype,expected", [
    ("replace", "day", [9, 11], "Int64", [datetime(2024, 2, 9), datetime(2024, 3, 11)]),
    ("to_datetime", "year", [2025, 2026], "Int64", [datetime(2025, 2, 5), datetime(2026, 3, 7)]),
    ("add", "days", [2, 3], "Int64", [datetime(2024, 2, 7), datetime(2024, 3, 10)]),
    ("sub", "days", [2, 3], "Int64", [datetime(2024, 2, 3), datetime(2024, 3, 4)]),
    ("to_next_month", "day", [9, 11], "Int64", [datetime(2024, 3, 9), datetime(2024, 4, 11)]),
    ("to_next_year", "month", ["Jan", "Apr"], "string", [datetime(2025, 1, 5), datetime(2025, 4, 7)]),
    ("is_month", "month", [2, 2], "Int64", [True, False]),
    ("is_month", "month", ["Feb", "Feb"], "string", [True, False]),
])
def test_pandas_calendar_fields_keep_the_transform_role(
    carrier, execution, method, field, values, dtype, expected
):
    source_values = [datetime(2024, 2, 5), datetime(2024, 3, 7)]
    source = pl.Series("stamp", source_values, dtype=pl.Datetime("us"))
    operand = carrier(values, dtype=dtype)
    arguments = {field: operand}
    result_dtype = pl.Boolean if method == "is_month" else pl.Datetime("us")
    if execution == "pldt":
        pldt = Pldt(source)
        owner = pldt.pldt if method == "replace" else pldt
        result = getattr(owner, method)(**arguments)
    elif execution == "series_pldt":
        result = getattr(source.pldt, method)(**arguments)
    else:
        expression = getattr(pl.col("stamp").pldt, method)(**arguments)
        frame = source.to_frame()
        if execution == "select":
            result = frame.select(expression)["stamp"]
        else:
            query = frame.lazy().select(expression)
            assert query.collect_schema()["stamp"] == result_dtype
            collected = query.collect(engine="streaming") if execution == "streaming" else query.collect()
            result = collected["stamp"]
    assert (result.name, result.dtype, result.to_list()) == ("stamp", result_dtype, expected)
    assert source.to_list() == source_values
    assert list(operand) == values


@pytest.mark.parametrize("base", [bytes, bytearray])
@pytest.mark.parametrize("options", [{}, {"size": 2}], ids=["infer_size", "explicit_size"])
def test_pddt_combine_rejects_indexed_byte_strings_as_date_scalars(base, options):
    calls = []

    class IndexedBytes(base):
        def __index__(self):
            calls.append("index")
            return 1

    with pytest.raises(TypeError) as caught:
        Pddt.combine(IndexedBytes(b"12"), None, **options)
    assert type(caught.value) is TypeError
    message = str(caught.value)
    assert message.startswith("Pddt.combine(): date=<IndexedBytes>:")
    assert "byte buffers" in message and "date" in message
    assert calls == []


def test_numeric_factory_rejects_a_real_float_protocol_on_a_duration_subclass():
    calls = []

    class Seconds(timedelta):
        def __float__(self):
            calls.append("float")
            return 2.0

    with pytest.raises(TypeError, match="Pldt.fromseconds"):
        Pldt.fromseconds(Seconds(), size=1, unit="us")
    assert calls == []


def test_calendar_component_count_must_match_the_shared_table():
    pddt = Pddt(["2024-01-01"])
    with pytest.raises(ValueError, match="zip.*longer"):
        _transformed(pddt, "add", (0,), "Pddt.add")
    pldt = Pldt(["2024-01-01"])
    with pytest.raises(ValueError, match="zip.*shorter"):
        _date_operation(pldt, "day", (0, 0), "to_day")


def test_worker_preview_bounds_and_escapes_bad_text():
    value = '"\x01' + "x" * 240 + "END_OF_PAYLOAD"
    frame = pl.LazyFrame({"stamp": [value]})
    expr = pl.col("stamp").pldt.parse(unit="us", strict=True)
    assert frame.select(expr).collect_schema()["stamp"] == pl.Datetime("us")
    with pytest.raises(pl.exceptions.ComputeError, match=r"batch item 0 \(input .*\\u\{1\}.*length 256") as caught:
        frame.select(expr).collect()
    message = str(caught.value)
    assert '\x01' not in message
    assert "END_OF_PAYLOAD" not in message


@pytest.mark.parametrize("container", [Pddt, Pldt])
def test_combine_surrogate_uses_the_parser_error_path(container):
    with pytest.raises(ParseError, match="no date/time fields"):
        container.combine(["\ud800"], None)


@pytest.mark.parametrize("row", [0, 1, 2])
@pytest.mark.parametrize("expression", [False, True])
def test_diff_iterator_failure_keeps_exception_identity_and_row(row, expression):
    failure = LookupError("target read failed")
    seen = []

    def targets():
        for index in range(3):
            seen.append(index)
            if index == row:
                raise failure
            yield datetime(2024, 1, 1)

    source = Pldt(["2024-01-01"] * 3)
    owner = pl.col("stamp").pldt if expression else source.pldt
    with pytest.raises(LookupError, match="target read failed") as caught:
        owner.diff(targets(), "s")
    assert caught.value is failure
    assert seen == list(range(row + 1))
    assert any(f"reading dtobj[{row}]" in note for note in caught.value.__notes__)


def test_independent_unit_boundary_preserves_validity_and_timezone():
    source = pl.Series("stamp", [-(2**63), None, 0], dtype=pl.Datetime("ns", "UTC"))
    same = _pldt_as_unit(source, Pldt, "ns")
    assert same.dtype == pl.Datetime("ns", "UTC")
    assert same.name == "stamp"
    assert same.to_physical().to_list() == [-(2**63), None, 0]
    with pytest.raises(ValueError, match=r"Pldt\.as_unit.*data\[0\].*precision"):
        _pldt_as_unit(source, Pldt, "us")
    converted = _pldt_as_unit(source, Pldt, "us", round_ok=True)
    assert converted.dtype == pl.Datetime("us", "UTC")
    assert converted.to_physical().to_list() == [-(2**63) // 1000, None, 0]
    assert source.to_physical().to_list() == [-(2**63), None, 0]
    coarse = pl.Series("stamp", [0, None, 2**63 - 1], dtype=pl.Datetime("us"))
    with pytest.raises(OverflowError, match=r"Pldt\.as_unit.*data\[2\].*capacity"):
        _pldt_as_unit(coarse, Pldt, "ns")
    with pytest.raises(ValueError, match=r"Pldt\.as_unit.*unit.*ms/us/ns"):
        _pldt_as_unit(source, Pldt, "s")
    with pytest.raises(TypeError, match=r"Pldt\.as_unit.*Date/Datetime"):
        _pldt_as_unit(pl.Series([0]), Pldt, "ns")


@pytest.mark.parametrize("strict", [False, True])
def test_configured_default_and_text_use_the_same_frozen_expr_rules(strict):
    cfg = Configs()
    cfg.add_month("jan", 2)
    source = pl.Series("stamp", ["12:30", "14 Jan 2024", None])
    expr = pl.col("stamp").pldt.parse(unit="us", default="14 Jan 2024", cfg=cfg, strict=strict)
    cfg.add_month("jan", 7)
    lazy = pl.DataFrame(source).lazy().select(expr)
    assert lazy.collect_schema()["stamp"] == pl.Datetime("us")
    assert lazy.collect()["stamp"].to_list() == [
        datetime(2024, 2, 14, 12, 30), datetime(2024, 2, 14), None,
    ]
    assert source.pldt.parse(default="14 Jan 2024", cfg=cfg, strict=strict).to_list() == [
        datetime(2024, 7, 14, 12, 30), datetime(2024, 7, 14), None,
    ]


def test_inclusive_boundary_difference_across_scalar_eager_and_lazy():
    start, end = datetime(2024, 1, 1), datetime(2024, 1, 4)
    scalar, pandas = Pydt(2024, 1, 4), Pddt([end], unit="us")
    polars = Pldt([end], unit="us", name="event")
    for inclusive, expected in (("one", 3), ("both", 4), ("neither", 2)):
        assert scalar.diff(start, "D", inclusive=inclusive) == expected
        assert pandas.diff(start, "D", inclusive=inclusive).tolist() == [expected]
        assert polars.pldt.diff(start, "D", inclusive=inclusive).to_list() == [expected]
        query = polars.to_frame().lazy().select(pl.col("event").pldt.diff(start, "D", inclusive=inclusive))
        assert query.collect()["event"].to_list() == [expected]

    for diff in (scalar.diff, pandas.diff, polars.pldt.diff):
        with pytest.raises(ValueError, match="inclusive.*'one'.*'both'.*'neither'"):
            diff(start, "D", inclusive="One")


def test_numpy_date_codes_cover_array_conversion_and_generic_nat():
    from rstimes._pldt.input import _NUMPY_DATE_CODES

    units = ("Y", "M", "W", "D", "h", "m", "s", "ms", "us", "ns")
    expected = dict(zip(units, (0, 1, 2, 4, 5, 6, 7, 8, 9, 10), strict=True))
    expected["generic"] = 14
    assert _NUMPY_DATE_CODES == _native._numpy_date_codes() == expected

    for unit in units:
        data = np.array(["2024-01-01"], dtype=f"datetime64[{unit}]")
        result = Pldt.fromdatetime64(data)
        expected_wall = data[0].astype("datetime64[us]").item()
        assert result.to_list() == [expected_wall]
    nat = np.array([-(2**63)], dtype=np.int64).view("datetime64")
    assert Pldt.fromdatetime64(nat).to_list() == [None]


@pytest.mark.parametrize("container", [Pddt, Pldt])
@pytest.mark.parametrize("kind", [memoryview, bytes, bytearray])
@pytest.mark.parametrize("shape", ["outer", "empty", "elements"])
def test_binary_input_is_not_a_column_of_integer_ticks(container, kind, shape):
    raw = kind(b"" if shape == "empty" else b"01")
    value = [raw, raw] if shape == "elements" else raw
    source = container([0, 1], unit="us")
    receiver = source.pldt if container is Pldt else source
    for call in (
        container, container.fromseconds, container.fromordinal,
        lambda data: container.combine("2024-01-01", data),
        lambda data: container.combine(data, None),
        lambda data: receiver.diff(data, "s"),
        Delta(days=1).apply_many,
        lambda data: pl.col("clock").pldt.diff(data, "s"),
    ):
        with pytest.raises(TypeError):
            call(value)
    if shape != "elements":
        with pytest.raises(TypeError):
            container.fromseconds(value, size=2)


@pytest.mark.parametrize("container", [Pddt, Pldt])
def test_physical_float_domain_precedes_conversion(container):
    source = container([0, 1])
    receiver = source.pldt if container is Pldt else source
    unsupported = [pl.Series([Decimal("1.00"), None])]
    if np.longdouble is not np.float64:
        class Extended(pd.api.extensions.ExtensionArray):
            dtype = np.dtype(np.longdouble)
            ndim = 1

            def __len__(self):
                return 2

            def __getitem__(self, index):
                return np.array([1, 2], dtype=self.dtype)[index]

            def isna(self):
                raise AssertionError("must reject the dtype before reading missing values")

            def to_numpy(self, *args, **kwargs):
                raise AssertionError("must reject the dtype before conversion")

            astype = to_numpy

        unsupported.append(Extended())
        for number in (1, np.nan):
            array = np.array([number, number], dtype=np.longdouble)
            series = pd.Series(array)
            unsupported.extend([array, series, series.array, pd.Index(array)])
    else:
        result = container.fromseconds(np.array([1.5], dtype=np.longdouble))
        assert result[0] == datetime(1970, 1, 1, 0, 0, 1, 500000)

    for data in unsupported:
        for method in (container.fromseconds, container.fromordinal,
                       lambda values: receiver.diff(values, "s")):
            with pytest.raises(TypeError) as caught:
                method(data)
            assert type(caught.value) is TypeError
            assert str(caught.value).startswith((container.__name__ + ".", "Series.pldt."))
            assert not getattr(caught.value, "__notes__", ())


@pytest.mark.parametrize("container", [Pddt, Pldt])
def test_static_options_leave_count_and_mask_unread(container):
    class Count:
        calls = 0

        def __index__(self):
            self.calls += 1
            return 2

    count = Count()
    for error, field, call in (
        (ValueError, "inclusive", lambda mask: container.date_range(
            "2024-01-01", periods=count, freq="D", ambiguous=mask, inclusive="invalid")),
        (ValueError, "nonexistent", lambda mask: container.fromseconds(
            0, size=count, ambiguous=mask, nonexistent="invalid")),
        (TypeError, "cfg", lambda mask: container.strptime(
            ["2024", "2025"], "%Y", ambiguous=mask, cfg=object())),
        (TypeError, "strict", lambda mask: pl.col("clock").pldt.parse(ambiguous=mask, strict=1)),
    ):
        mask = iter([True, False])
        with pytest.raises(error, match=field) as caught:
            call(mask)
        assert type(caught.value) is error
        assert count.calls == 0
        assert list(mask) == [True, False]
    with pytest.raises(ValueError, match="unit") as caught:
        container.now(count, unit="invalid")
    assert type(caught.value) is ValueError
    assert count.calls == 0


@pytest.mark.parametrize("container", [Pddt, Pldt])
@pytest.mark.parametrize("number", [1.0, 1.5, np.inf, -np.inf])
def test_bare_ticks_reject_non_nan_floats(container, number):
    for wrap in (list, np.array, pd.Series, pl.Series):
        with pytest.raises(TypeError):
            container(wrap([np.nan, number]), unit="us")
        missing = container(wrap([np.nan]), unit="us")
        assert len(missing) == 1
        if container is Pddt:
            assert missing.isna().tolist() == [True]
        else:
            assert missing.to_physical().to_list() == [None]


@pytest.mark.parametrize("container", [Pddt, Pldt])
def test_seconds_use_one_index_but_preserve_native_scalar_identity(container):
    calls = []

    class Dual:
        def __index__(self):
            calls.append("index")
            return 3

        def __float__(self):
            raise AssertionError("index takes precedence")

    class FloatWithIndex(float):
        def __index__(self):
            calls.append("float index")
            return 13

    class StrWithIndex(str):
        def __index__(self):
            raise AssertionError("stored text takes precedence")

    seconds = FloatWithIndex(1.25)
    result = container.fromseconds([Dual(), seconds], unit="us")
    assert list(result) == [datetime(1970, 1, 1, 0, 0, 3), datetime(1970, 1, 1, 0, 0, 1, 250000)]
    assert calls == ["index"]
    with pytest.raises(TypeError, match=r"data\[0\]") as caught:
        container([seconds], unit="us")
    assert type(caught.value) is TypeError
    source = container([0, None], unit="us")
    if container is Pddt:
        result = source.diff(seconds, "us")
        assert result[0] == -1_250_000 and result[1] is pd.NA
    else:
        assert source.pldt.diff(seconds, "us").to_list() == [-1_250_000, None]
    assert calls == ["index"]
    assert container([StrWithIndex("2024-02-29")])[0] == datetime(2024, 2, 29)
    with pytest.raises(TypeError):
        container.fromseconds([StrWithIndex("1")])


@pytest.mark.parametrize("method", ["isoformat", "is_month", "is_weekday"])
def test_surrogate_options_keep_the_public_entry_and_encoding_cause(method):
    source = Pldt([0], unit="us")
    receivers = [(Pddt([0]), "Pddt"), (source, "Pldt"), (source.pldt, "Series.pldt"),
                 (pl.col("clock").pldt, "Expr.pldt")]
    if method != "isoformat":
        receivers.append((Pydt(2024), "Pydt"))
    for receiver, entry in receivers:
        with pytest.raises(ValueError) as caught:
            getattr(receiver, method)("\ud800")
        assert type(caught.value) is ValueError
        assert type(caught.value.__cause__) is UnicodeEncodeError
        assert str(caught.value).startswith(f"{entry}.{method}():")


def test_pandas_type_cache_rechecks_the_loaded_module(monkeypatch):
    import sys
    from rstimes._pldt.pandas_interop import pandas_types

    assert pandas_types().module is pd
    with monkeypatch.context() as patch:
        patch.delitem(sys.modules, "pandas")
        assert pandas_types().module is None
    assert pandas_types().module is pd
    assert Pldt.fromseconds(pd.Series([1])).to_physical().to_list() == [1_000_000]
