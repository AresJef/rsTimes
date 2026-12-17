"""Installed-wheel checks for eager preparation, independent plugins and scalar exits."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
import sys
import sysconfig

import numpy as np
import polars as pl
import pytest

from rstimes import Configs, Pddt, Pldt, _native
from rstimes._pldt import input as inputs


def check_expr(frame, expr, expected):
    assert isinstance(expr, pl.Expr)
    lazy = frame.lazy().select(expr)
    assert lazy.collect_schema() == pl.Schema({expected.name: expected.dtype})
    for output in (frame.select(expr), lazy.collect(), lazy.collect(engine="streaming")):
        actual = output[expected.name]
        assert actual.dtype == expected.dtype
        assert actual.is_null().to_list() == expected.is_null().to_list()
        assert actual.to_physical().to_list() == expected.to_physical().to_list()


def test_fields_and_query_shapes():
    source = Pldt([0, None], name="d", unit="us")
    calls = []

    class Month:
        def __index__(self):
            calls.append(1)
            return 1

    assert source.is_month(Month()).to_list() == [True, False]
    assert calls == [1]
    for method, target in (("is_month", 1), ("is_year", 1970), ("is_day", 1),
                           ("is_quarter", 1), ("is_weekday", 3)):
        assert getattr(source, method)(pl.Series([target, target])).to_list() == [True, False]
        check_expr(pl.DataFrame(source), getattr(pl.col("d").pldt, method)(target),
                   pl.Series("d", [True, False]))
    assert source.leap_bt_year(1970).to_list() == [0, None]
    for invalid in (None, True, [None, 1]):
        with pytest.raises(TypeError):
            source.is_month(invalid)
    with pytest.raises(ValueError, match="one-element"):
        source.is_month(pl.Series([1]))
    assert Pldt([], unit="us").is_month([]).is_empty()
    with pytest.raises(TypeError):
        Pldt([], unit="us").is_year(True)
    field, scalar = _native._pldt_component_objects(1, False, "is_month", 0, "Pldt.is_month")
    assert type(field) is int and field == 1 and scalar
    column, scalar = _native._pldt_component_objects([1], True, "is_month", 0, "Pldt.is_month")
    assert isinstance(column, pl.Series) and not scalar
    check_expr(pl.DataFrame(source), pl.col("d").pldt.replace(day=None), pl.Series(source))


@pytest.mark.parametrize(("unit", "scale"), [("ms", 1000), ("us", 10**6), ("ns", 10**9)])
def test_calendar_predicate_runs_cross_chunks_and_bitmap_words(unit, scale):
    midnight = -8 * 3600 * scale  # 1970-01-01 in UTC+08
    dtype = pl.Datetime(unit, "Etc/GMT-8")
    before = midnight - 1
    chunks = [
        pl.Series("d", [before] * 63 + [midnight], dtype=dtype),
        pl.Series("d", [midnight + 1] * 128 + [before, midnight], dtype=dtype),
    ]
    source = pl.concat(chunks, rechunk=False)
    assert source.n_chunks() == 2
    expected = pl.Series("d", [False] * 63 + [True] * 129 + [False, True])
    assert Pldt(source).is_year(1970).equals(expected)
    check_expr(pl.DataFrame(source), pl.col("d").pldt.is_year(1970), expected)


def test_expr_roles_and_aggregation():
    frame = pl.DataFrame({"d": pl.Series([0, 1], dtype=pl.Datetime("us")), "m": [1, 1]})
    expr = pl.col("d").pldt.is_month(pl.col("m").max())
    check_expr(frame, expr, pl.Series("d", [True, True]))
    assert frame.filter(expr).height == 2
    assert frame.group_by("m").agg(expr)["d"].to_list() == [[True, True]]
    bad = pl.col("d").pldt.is_month(pl.col("m").cast(pl.Boolean))
    with pytest.raises(pl.exceptions.PolarsError, match="integer"):
        frame.lazy().select(bad).collect_schema()
    wrong = pl.col("d").pldt.is_year(pl.Series([1970]))
    assert frame.lazy().select(wrong).collect_schema()["d"] == pl.Boolean
    with pytest.raises(pl.exceptions.PolarsError, match="length"):
        frame.select(wrong)


def test_calendar_snapshot_and_error_order():
    class Child(Pldt):
        pass

    years = np.array([2024, 2024], dtype="i8")
    first = pl.Series("year", years)
    calls = []

    class Week:
        def __index__(self):
            calls.append(1)
            years[:] = 2025
            return 1

    result = Child.fromisocalendar(first, Week(), pl.Series("a\0b", [1, 2]))
    assert type(result) is Child and result.name == "year"
    assert result.to_list() == [datetime(2024, 1, 1), datetime(2024, 1, 2)]
    with pytest.raises(OverflowError):
        Pldt.fromdayofyear(pl.Series([2**127], dtype=pl.UInt128), Week())
    assert calls == [1]
    assert Pldt.fromdayofyear(2**63 - 1, 1, size=0).is_empty()
    assert Pldt.fromdayofyear(2024, None, size=2).null_count() == 2
    assert Pldt.fromordinal(pl.Series("x\0y", [719163])).name == "x\0y"
    for method, first, args in (("fromordinal", 719163, ()), ("fromdayofyear", 1970, (1,)),
                                ("fromisocalendar", 1970, (1, 4))):
        chunks = pl.concat([pl.Series("y", [first]), pl.Series("y", [None], dtype=pl.Int64)],
                           rechunk=False)
        expected = pl.Series("y", [0, None], dtype=pl.Datetime("us"))
        assert getattr(Pldt, method)(chunks, *args).equals(expected)
        check_expr(pl.DataFrame(chunks), getattr(pl.col("y").pldt, method)(*args), expected)


@pytest.mark.parametrize("zone,offset", [("America/New_York", 18000), ("Europe/Dublin", -3600), ("UTC", 0)])
def test_prepared_timezone(zone, offset):
    source = Pldt([0, None], name="d", unit="us")
    expected = pl.Series("d", [offset * 10**6, None], dtype=pl.Datetime("us", zone))
    assert source.tz_localize(zone).equals(expected)
    assert source.tz_localize(zone).tz_convert("UTC").to_physical().to_list() == [offset * 10**6, None]
    check_expr(pl.DataFrame(source), pl.col("d").pldt.tz_localize(zone), expected)
    assert Pldt([], unit="us").tz_localize(zone).is_empty()


@pytest.mark.parametrize("size", [0, 1, 100000])
def test_scalar_output(size):
    minimum = "1677-09-21T00:12:43.145224192"
    values = Pldt.fromisoformat(minimum, unit="ns", size=size)
    assert values.to_physical().to_list() == [-(2**63)] * size
    assert Pldt.fromseconds(None, size=size).null_count() == size
    assert Pldt.fromseconds(-1, size=size, unit="ns").to_physical().to_list() == [-10**9] * size
    assert Pddt.fromdate(date(1970, 1, 2), size=size, unit="us").asi8.tolist() == [86400000000] * size
    if size:
        with pytest.raises(OverflowError, match="outside"):
            Pddt.fromisoformat(minimum, unit="ns", size=size)


def test_repeat_policy_and_precision():
    fold = Pldt.fromisoformat("2024-11-03T01:30", tz="America/New_York",
                              ambiguous=[True, False], size=2)
    assert fold.to_physical().to_list() == [1730611800000000, 1730615400000000]
    assert Pldt.fromdate(date(1970, 1, 1), size=2, unit="us", tz="Etc/GMT-1").to_physical().to_list() == [-3600000000] * 2
    text = "2024-01-01 00:00:00.123456789"
    assert Pldt.strptime(text, "%Y-%m-%d %H:%M:%S.%f", unit="ms", size=2).to_physical().to_list() == [1704067200123] * 2
    with pytest.raises(ValueError):
        Pldt.fromisoformat(text, unit="ms", size=2)
    with pytest.raises(OverflowError):
        Pldt.fromseconds(0, size=2**62)


@pytest.mark.parametrize("length", [0, 1, 2, 3])
def test_untyped_null_operand(length):
    source = Pldt([0, None], unit="us", name="d")
    nulls = pl.Series("n", [None] * length, dtype=pl.Null)
    for call in (lambda: source + nulls, lambda: nulls + source):
        with pytest.raises(TypeError, match="only of missing values"):
            call()
    with pytest.raises(pl.exceptions.InvalidOperationError):
        nulls - source
    if length == 2:
        result = source - nulls
        assert (result.name, result.dtype, result.null_count()) == ("d", pl.Duration("us"), 2)
    else:
        with pytest.raises(ValueError, match="length"):
            source - nulls
    if length:
        for obj in (source, pl.col("d")):
            with pytest.raises(TypeError, match="nonmissing Delta"):
                obj.pldt.add_delta(nulls)
    else:
        empty = pl.Series("d", [], dtype=pl.Datetime("us"))
        check_expr(pl.DataFrame(empty), pl.col("d").pldt.add_delta(nulls), empty)


def test_default_probe_lifetime(monkeypatch):
    for values in ([], [None, "NaT"]):
        assert Pldt.parse(pl.Series("s", values, dtype=pl.String), default=object()).null_count() == len(values)
    with pytest.raises(TypeError, match="default"):
        Pldt.parse(pl.Series(["12:30"]), default=object())
    cfg = Configs()
    source = pl.Series("s", [None] * 4096 + ["14 Jan 2024"])
    prepare = inputs._pldt_prepare_text
    calls = []

    def callback(**kwargs):
        calls.append(kwargs["default"])
        source._s = pl.Series("replacement", ["1990-01-01"])._s
        cfg.add_month("jan", 2)
        return prepare(**kwargs)

    monkeypatch.setattr(inputs, "_pldt_prepare_text", callback)
    result = Pldt.parse(source, default=date(2024, 1, 1), cfg=cfg)
    assert calls == [date(2024, 1, 1)] and result.name == "s"
    assert result.null_count() == 4096 and result[-1] == datetime(2024, 2, 14)
    monkeypatch.setattr(inputs, "_pldt_prepare_text", prepare)
    frame = pl.DataFrame({"s": [None, "12:30"]})
    check_expr(frame, pl.col("s").pldt.parse(unit="us", default="2024-01-01"),
               pl.Series("s", [None, 1704112200000000], dtype=pl.Datetime("us")))


def test_format_table_and_range():
    for directive in "YymdeHIklMSfbBaApjGVuwUWzZ":
        _native._strptime_compile("%" + directive)
    for pattern in ("%Q", "%Y%Y"):
        with pytest.raises(ValueError):
            _native._strptime_compile(pattern)
    assert Pldt.strptime("202410102", "%Y1%m%d", size=2).to_list() == [datetime(2024, 1, 2)] * 2
    for cls in (Pddt, Pldt):
        assert len(cls.date_range("2024-01-01", periods=0, unit="us")) == 0
        with pytest.raises(ValueError, match="endpoint"):
            cls.date_range("2024-01-01T00:00:00.000000001", periods=0, unit="us")
        values = cls.date_range("2024-01-01T12:30", periods=2, normalize=True, freq="D", unit="us")
        assert values.to_list() == [datetime(2024, 1, 1), datetime(2024, 1, 2)]


def test_concurrent_public_calls():
    def work(_):
        source = Pldt.fromseconds(0, size=32)
        assert source.is_year(1970).all()
        assert source.tz_localize("UTC").len() == 32
        assert (source - pl.Series([None] * 32, dtype=pl.Null)).null_count() == 32
        assert Pldt.parse(pl.Series(["12:30"]), default="2024-01-01")[0] == datetime(2024, 1, 1, 12, 30)
        return Pldt.fromdayofyear(1970, 1, size=2).to_physical().to_list()

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert list(pool.map(work, range(24))) == [[0, 0]] * 24
    if sysconfig.get_config_var("Py_GIL_DISABLED"):
        assert not sys._is_gil_enabled()


def _operand_outcomes(source, operand):
    """Read each stage independently, letting any non-Exception panic escape."""
    outcomes = {}

    def record(key, call):
        try:
            value = call()
        except Exception as error:
            outcomes[key] = (type(error), str(error))
            return None
        if isinstance(value, pl.DataFrame):
            value = value.to_series()
        if isinstance(value, pl.Series):
            outcomes[key] = (value.name, value.dtype, value.to_physical().to_list(),
                             value.is_null().to_list())
        elif isinstance(value, pl.Expr):
            outcomes[key] = pl.Expr
        else:
            outcomes[key] = value
        return value

    record("sub", lambda: source - operand)
    record("add", lambda: source + operand)
    record("rsub", lambda: operand - source)
    record("radd", lambda: operand + source)
    frame = pl.DataFrame(source)
    for method in ("add_delta", "sub_delta"):
        record(method, lambda: getattr(source.pldt, method)(operand))
        expr = record(method + ".create", lambda: getattr(pl.col("d").pldt, method)(operand))
        if expr is not None:
            lazy = frame.lazy().select(expr)
            record(method + ".schema", lazy.collect_schema)
            record(method + ".select", lambda: frame.select(expr))
            record(method + ".collect", lazy.collect)
            record(method + ".streaming", lambda: lazy.collect(engine="streaming"))
    return outcomes


@pytest.mark.parametrize("size", [0, 2])
@pytest.mark.parametrize("length", [0, 1, 2, 3])
def test_null_operand_c_name_boundary(size, length):
    source = Pldt([0, None][:size], unit="us", name="d")
    operand = pl.Series("a\0b", [None] * length, dtype=pl.Null)
    outcomes = _operand_outcomes(source, operand)
    assert outcomes == _operand_outcomes(source, operand.rename("n"))
    assert operand.name == "a\0b" and source.name == "d"
    if size == length:
        assert outcomes["sub"] == ("d", pl.Duration("us"), [None] * size, [True] * size)
    if size == length == 0:
        for method in ("add_delta", "sub_delta"):
            assert outcomes[method + ".schema"] == pl.Schema({"d": pl.Datetime("us")})
            for stage in ("select", "collect", "streaming"):
                assert outcomes[method + "." + stage] == ("d", pl.Datetime("us"), [], [])


@pytest.mark.parametrize("dtype", [pl.Date, pl.Datetime("us"), pl.Duration("us")])
def test_temporal_operand_c_name_boundary(dtype):
    source = Pldt([0, None], unit="us", name="d")
    operand = pl.Series("a\0b", [1, None], dtype=dtype)
    actual = _operand_outcomes(source, operand)
    ordinary = _operand_outcomes(source, operand.rename("n"))
    if dtype.base_type() in (pl.Date, pl.Datetime):
        # Polars owns reverse subtraction and keeps its left column name.
        ticks = [86400000000 if dtype == pl.Date else 1, None]
        expected = (pl.Duration("us"), ticks, [False, True])
        assert actual.pop("rsub") == (operand.name, *expected)
        assert ordinary.pop("rsub") == ("n", *expected)
    assert actual == ordinary
    assert operand.name == "a\0b"
    result = source - operand
    assert result.name == "d" and result.is_null().to_list() == [False, True]


def test_component_and_receiver_c_name_boundary():
    source = Pldt([0, None], unit="us", name="d")
    months = pl.Series("m\0x", [1, 2])
    assert source.is_month(months).to_list() == [True, False]
    check_expr(pl.DataFrame(source), pl.col("d").pldt.is_month(months),
               pl.Series("d", [True, False]))
    check_expr(pl.DataFrame(source), pl.col("d").pldt.replace(month=months), pl.Series(source))
    assert months.name == "m\0x"
    named = Pldt([0, None], unit="us", name="d\0x")
    changed = named.pldt.replace(month=months)
    assert type(changed) is Pldt and changed.name == named.name == "d\0x"
    assert changed.to_physical().to_list() == [0, None]
    assert (named - pl.Series([None, None])).name == named.name
    for value in (pl.Series("x\0y", [[1], [2]]), pl.Series("x", [{"a\0b": 1}])):
        with pytest.raises(TypeError) as exc:
            source.is_month(value)
        assert str(exc.value) == (
            "Pldt.is_month(): month: requires integer fields, not Boolean/float/date/duration values; "
            "only optional selectors accept saved names"
        )
