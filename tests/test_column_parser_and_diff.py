"""Installed-wheel checks for eager preparation, independent plugins and scalar exits."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time
import pickle
import sys
import sysconfig

import numpy as np
import pandas as pd
import polars as pl
import pytest

from rstimes import Configs, Pddt, Pldt, _native
from rstimes._pldt import input as inputs

pytestmark = [pytest.mark.pandas, pytest.mark.polars]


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
    with pytest.raises(pl.exceptions.ComputeError, match="integer"):
        frame.lazy().select(bad).collect_schema()
    wrong = pl.col("d").pldt.is_year(pl.Series([1970]))
    assert frame.lazy().select(wrong).collect_schema()["d"] == pl.Boolean
    with pytest.raises(pl.exceptions.ComputeError, match="length"):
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
    for directive in "YymdeHIklMSfbBaApjuwUWzZ":
        _native._strptime_compile("%" + directive)
    _native._strptime_compile("%G %V %u")
    for pattern in ("%Q", "%Y%Y", "%G", "%V", "%G %V %j %u"):
        with pytest.raises(ValueError) as caught:
            _native._strptime_compile(pattern)
        assert type(caught.value) is ValueError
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
        message = str(exc.value)
        assert message.startswith("Pldt.is_month(): month:")
        assert all(term in message for term in ("integer", "Boolean/float/date/duration", "optional selectors", "saved names"))


def _check_named_column(actual, expected, name):
    assert type(actual) is type(expected)
    assert actual.name == name
    assert actual.dtype == expected.dtype
    assert actual.is_null().to_list() == expected.is_null().to_list()
    assert actual.to_physical().to_list() == expected.to_physical().to_list()


@pytest.mark.parametrize("size", [0, 2])
@pytest.mark.parametrize("container", [pl.Series, Pldt])
def test_eager_c_name_boundary(size, container, capfd):
    name = "d\0x"
    values = [1_234_567_890, None][:size]
    raw = pl.Series(name, values, dtype=pl.Datetime("ns"))
    source = container(raw)
    control = container(raw.rename("d"))
    target = pl.Series("t\0x", [0, None][:size], dtype=pl.Date)
    months = pl.Series("m\0x", [1, 2][:size], dtype=pl.Int64)
    mask = pl.Series("b\0x", [True, False][:size], dtype=pl.Boolean)
    original = source._s
    api = source if container is Pldt else source.pldt
    plain = control if container is Pldt else control.pldt
    for operation in (
        lambda x: x.year, lambda x: x.is_month(1), lambda x: x.isocalendar(),
        lambda x: x.is_start_of("M"), lambda x: x.is_end_of("M"),
        lambda x: x.to_start_of("M"), lambda x: x.to_end_of("M"),
        lambda x: x.strftime("%Y"), lambda x: x.toseconds(), lambda x: x.isoformat(),
        lambda x: x.as_unit("us"), lambda x: x.tz_switch("UTC", "Asia/Shanghai"),
    ):
        _check_named_column(operation(api), operation(plain), name)
    _check_named_column(api.is_month(months), plain.is_month(months.rename("m")), name)
    aware = api.tz_localize("UTC", ambiguous=mask)
    ordinary = plain.tz_localize("UTC", ambiguous=mask.rename("b"))
    _check_named_column(aware, ordinary, name)
    for method in ("tz_convert", "astimezone"):
        left = aware if container is Pldt else pl.Series(aware).pldt
        right = ordinary if container is Pldt else pl.Series(ordinary).pldt
        _check_named_column(getattr(left, method)("Asia/Shanghai"),
                            getattr(right, method)("Asia/Shanghai"), name)
    for method in ("floor", "ceil", "round"):
        _check_named_column(getattr(source.pldt, method)("s"), getattr(control.pldt, method)("s"), name)
    for method in ("timedf", "utctimedf"):
        actual = getattr(api, method)()
        expected = getattr(plain, method)()
        assert actual.schema == expected.schema and actual.equals(expected)
    for other in (date(1970, 1, 2), np.array([0, 1][:size], dtype="datetime64[D]"), target):
        reference = target.rename("t") if other is target else other
        _check_named_column(source.pldt.diff(other, "D"), control.pldt.diff(reference, "D"), name)
    _check_named_column(target.pldt.diff(source, "D"), target.rename("t").pldt.diff(control, "D"), target.name)
    if container is Pldt:
        for clone in (source.copy(), source.copy(deep=True), pickle.loads(pickle.dumps(source))):
            assert clone is not source
            _check_named_column(clone, control, name)
        np.testing.assert_array_equal(source.to_numpy(), control.to_numpy())
        np.testing.assert_array_equal(np.asarray(source, dtype="datetime64[ns]"), control.to_numpy())
        if size:
            _check_named_column(target - source, target.rename("t") - control, target.name)
    assert source._s is original and source.name == name and source.to_physical().to_list() == values
    assert (target.name, months.name, mask.name) == ("t\0x", "m\0x", "b\0x")
    assert "panicked" not in capfd.readouterr().err


@pytest.mark.parametrize("size", [0, 2])
def test_factory_c_name_boundary(size, capfd):
    name = "input\0name"
    text = pl.Series(name, ["2024-01-01", None][:size], dtype=pl.String)
    dates = pl.Series(name, [0, None][:size], dtype=pl.Date)
    times = pl.Series("time\0name", [1, None][:size], dtype=pl.Time)
    numbers = pl.Series(name, [2024, None][:size], dtype=pl.Int64)
    for source, factory in (
        (text, Pldt), (text, Pldt.parse), (text, Pldt.fromisoformat),
        (text, lambda s: Pldt.strptime(s, "%Y-%m-%d")),
        (dates, Pldt), (dates, Pldt.fromdate),
        (dates.cast(pl.Datetime("us")), Pldt.fromdatetime),
        (numbers, Pldt.fromtimestamp), (numbers, Pldt.fromseconds),
        (numbers, Pldt.frommicroseconds), (numbers, Pldt.fromordinal),
        (numbers, lambda s: Pldt.fromisocalendar(s, 1, 1)),
        (numbers, lambda s: Pldt.fromdayofyear(s, 1)),
    ):
        _check_named_column(factory(source), factory(source.rename("plain")), name)
        assert source.name == name
    _check_named_column(Pldt.combine(dates, times), Pldt.combine(dates.rename("d"), times.rename("t")), name)
    assert dates.name == name and times.name == "time\0name"
    assert "panicked" not in capfd.readouterr().err


def test_factory_output_and_subclass_c_name_boundary(capfd):
    name = "result\0name"

    class Dates(Pldt):
        def __init__(self, data):
            assert data.name == name
            super().__init__(data)

    for factory in (
        lambda cls, n: cls.fromisoformat(["2024-01-01", None], name=n),
        lambda cls, n: cls.strptime(["2024-01-01", None], "%Y-%m-%d", name=n),
        lambda cls, n: cls.strptime(pl.Series(["2024-01-01", None]), "%Y-%m-%d", name=n),
        lambda cls, n: cls.fromseconds([0, None], name=n),
        lambda cls, n: cls.fromdate([date(2024, 1, 1), None], name=n),
        lambda cls, n: cls.fromdatetime64(np.array([0, 1], dtype="datetime64[us]"), name=n),
        lambda cls, n: cls.fromdayofyear([2024, None], 1, name=n),
        lambda cls, n: cls.combine(date(2024, 1, 1), datetime.min.time(), size=1, name=n),
        lambda cls, n: cls.date_range("2024-01-01", periods=2, freq="D", name=n),
        lambda cls, n: cls.date_range("2024-01-01", periods=2, freq="B", name=n),
    ):
        expected = factory(Pldt, "plain")
        _check_named_column(factory(Pldt, name), expected, name)
        actual = factory(Dates, name)
        assert type(actual) is Dates
        _check_named_column(pl.Series(actual), pl.Series(expected), name)
    for clock in (Dates.now, Dates.today, Dates.utcnow):
        result = clock(2, name=name)
        assert type(result) is Dates and result.name == name and result.null_count() == 0 and len(result) == 2
    source = Dates(pl.Series(name, [0, None], dtype=pl.Datetime("us")))
    for result in (source.as_unit("ns"), source.tz_localize("UTC"), source.to_start_of("M"), source.pldt.floor()):
        assert type(result) is Dates and result.name == name
    assert "panicked" not in capfd.readouterr().err


def test_c_name_checked_exports(monkeypatch):
    source = Pldt([1, None], unit="us", name="d\0x")
    expected = np.array([1000, "NaT"], dtype="datetime64[ns]")
    np.testing.assert_array_equal(np.asarray(source, dtype="datetime64[ns]"), expected)
    # Exercise the actual returned pandas representation even without PyArrow.
    exported = pd.Series(expected, name="other\0name")
    monkeypatch.setattr(pl.Series, "to_pandas", lambda self, **kwargs: exported)
    assert source.to_pandas() is exported
    assert source.name == "d\0x" and exported.name == "other\0name"


def test_nested_c_name_rejected_before_eager_exchange():
    nested = pl.Series("n\0x", [{"field\0x": 1}])
    source = Pldt([0], unit="us", name="d\0x")
    with pytest.raises(TypeError, match="requires a Date or Datetime source"):
        _ = nested.pldt.year
    with pytest.raises(TypeError, match="requires a Datetime source"):
        nested.pldt.to_start_of("D")
    with pytest.raises(TypeError, match="requires a Date or Datetime source"):
        nested.pldt.strftime("%Y")
    with pytest.raises(TypeError, match="targets require dates"):
        source.pldt.diff(nested, "D")


@pytest.mark.parametrize("field", ["child", "child\0name"])
def test_diff_nested_validation_order(field):
    from rstimes.errors import ParseError

    dates = Pldt([0], unit="us")
    nested = pl.Series("n", [{field: 1}])
    longer = pl.Series("n", [[1], [2]])
    before = nested._s
    with pytest.raises(ValueError) as length:
        dates.pldt.diff(longer, "D")
    message = str(length.value)
    assert message.startswith("Series.pldt.diff():")
    assert all(term in message for term in ("target length", "equal", "source length", "one-element", "scalar"))
    with pytest.raises(TypeError) as target:
        dates.pldt.diff(nested, "D")
    message = str(target.value)
    assert message.startswith("Series.pldt.diff():")
    assert all(term in message for term in ("dates", "text", "numeric seconds", "Boolean/duration/binary"))
    for source in (nested, pl.Series("bad", [1])):
        with pytest.raises(TypeError) as invalid:
            source.pldt.diff(longer, "D")
        message = str(invalid.value)
        assert message.startswith("Series.pldt.diff():")
        assert all(term in message for term in ("boundary diff", "Date", "Datetime", "source"))
        with pytest.raises(ValueError) as shape:
            source.pldt.diff([0, 1], "D")
        message = str(shape.value)
        assert message.startswith("Series.pldt.diff():")
        assert all(term in message for term in ("target length", "equal", "source length"))
        with pytest.raises(ParseError, match="no date/time fields"):
            source.pldt.diff("invalid", "D")
    assert nested._s is before and nested.to_list() == [{field: 1}]


@pytest.mark.parametrize("name", ["d", "d\0x"])
def test_as_unit_receiver_boundaries(name):
    class Dates(Pldt):
        def __init__(self, data):
            assert data.name == name
            super().__init__(data)

    class RejectedDates(Pldt):
        @property
        def dtype(self):
            return pl.Int64

    class MaskedSeries(pl.Series):
        @property
        def dtype(self):
            return pl.Datetime("us")

    column = pl.Series(name, [1, None], dtype=pl.Datetime("us"))
    for source, expected in ((Pldt(column), Pldt), (Dates(column), Dates), (column, Pldt)):
        before = source._s
        result = source.pldt.as_unit("ns") if source is column else source.as_unit("ns")
        assert type(result) is expected and result.name == name
        assert result.dtype == pl.Datetime("ns")
        assert result.to_physical().to_list() == [1000, None]
        assert source._s is before and source.name == name
        assert source.to_physical().to_list() == [1, None]

    with pytest.raises(ValueError, match="unit="):
        RejectedDates(column).as_unit("invalid")
    with pytest.raises(TypeError, match="as_unit requires a Date/Datetime source"):
        RejectedDates(column).as_unit("ns")
    for invalid in (pl.Series(name, [1]), pl.Series(name, [{"x\0y": 1}]),
                    MaskedSeries(name, [{"x\0y": 1}])):
        with pytest.raises(TypeError, match="as_unit requires a Date/Datetime source"):
            invalid.pldt.as_unit("ns")


@pytest.mark.parametrize("method, args", [
    ("fromseconds", (0,)), ("frommicroseconds", (0,)),
    ("strptime", ("2024-01-01", "%Y-%m-%d")), ("fromdate", (date(2024, 1, 1),)),
    ("fromordinal", (738886,)), ("fromisoformat", ("2024-01-01",)),
    ("combine", ("2024-01-01", "12:00")), ("fromisocalendar", (2024, 1, 1)),
    ("fromdayofyear", (2024, 1)),
])
@pytest.mark.parametrize("cls", [Pddt, Pldt])
def test_scalar_factory_rejects_mask_before_expansion(cls, method, args):
    with pytest.raises(ValueError, match="ambiguous"):
        getattr(cls, method)(*args, size=10**17, tz="America/New_York", ambiguous=[True, False])

    # The first input must still be read before the deferred length error.
    from rstimes.errors import ParseError
    error = ParseError if method in ("strptime", "combine", "fromisoformat") else TypeError
    with pytest.raises(error, match="bad"):
        getattr(cls, method)("bad", *args[1:], size=10**17, tz="UTC", ambiguous=[True, False])


def test_diff_short_and_empty_targets():
    source = Pldt([0, 1], unit="us", name="event")
    for target in ([0, 1], (0, 1), iter([0, 1])):
        assert source.pldt.diff(target, "s").to_list() == [0, -1]
    large = Pldt.fromseconds(0, size=100_000)
    for target in ([], [0, 1], iter([0, 1])):
        with pytest.raises(ValueError, match="length"):
            large.pldt.diff(target, "s")


def test_missing_sentinels_in_factories_and_diff():
    missing = [pd.NA, pd.NaT]
    for result in (Pldt(missing), Pldt.fromseconds(missing), Pldt.fromordinal(missing),
                   Pldt.combine(missing, missing)):
        assert result.to_list() == [None, None]
    source = Pldt([0, 1], name="event")
    for target in (pd.NA, pd.NaT, missing):
        assert source.pldt.diff(target, "s").to_list() == [None, None]
        check_expr(source.to_frame(), pl.col("event").pldt.diff(target, "s"),
                   pl.Series("event", [None, None], dtype=pl.Int64))


@pytest.mark.parametrize("field", ["name", "array", "dtype"])
def test_series_property_preserves_reraised_library_error(field):
    with pytest.raises(ValueError) as original:
        Pldt([], unit="invalid")
    marker = original.value
    args = marker.args

    class Business(pd.Series):
        pass

    def fail(self):
        raise marker

    source = Business(["2024-01-01"])
    setattr(Business, field, property(fail))
    with pytest.raises(ValueError) as caught:
        Pldt.parse(source)
    assert caught.value is marker and marker.args == args


@pytest.mark.parametrize("cls", [Pddt, Pldt])
def test_readonly_state_reports_slot(cls):
    class Business(cls):
        @property
        def broken(self):
            return 0

    with pytest.raises(AttributeError) as caught:
        Business([0]).__setstate__((None, {"broken": 1}))
    assert any("state slot 'broken'" in note for note in caught.value.__notes__)


def test_extended_floats_rejected_before_reading_or_byte_swapping(monkeypatch):
    class Extended(pd.api.extensions.ExtensionArray):
        dtype = type("ExtendedDtype", (), {"kind": "f", "type": complex})()
        ndim = 1

        def __len__(self):
            return 2

        def __getitem__(self, index):
            raise AssertionError("read before dtype validation")

    class OppositeEndian(np.ndarray):
        def astype(self, *args, **kwargs):
            raise AssertionError("converted before dtype validation")

    sources = [Extended()]
    if np.longdouble is not np.float64:
        dtype = np.dtype(np.longdouble).newbyteorder("S")
        swapped = np.array([1, 2], dtype=dtype).view(OppositeEndian)
        sources.append(swapped)
        asarray = np.asarray

        def preserve_probe(value, *args, **kwargs):
            return swapped if value is swapped else asarray(value, *args, **kwargs)

        monkeypatch.setattr(np, "asarray", preserve_probe)
    source = Pldt([0, 1])
    for values in sources:
        for call in (lambda: source.pldt.diff(values, "s"),
                     lambda: pl.col("event").pldt.diff(values, "s"),
                     lambda: Pldt.combine(values, "12:00"),
                     lambda: Pldt.fromordinal(values)):
            with pytest.raises(TypeError, match="extended"):
                call()


@pytest.mark.parametrize("cls", [Pddt, Pldt])
@pytest.mark.parametrize("carrier", [None, pd.Series, pd.Index])
def test_sparse_float_fill_preserves_numeric_role(cls, carrier, monkeypatch):
    def sparse(values, fill):
        array = pd.arrays.SparseArray(values, fill_value=fill)
        return array if carrier is None else carrier(array)

    bad = sparse([np.nan, 1.0], 1)
    missing = sparse([np.nan, np.nan], 1)
    seconds = sparse([1.25, 1.25], 1.25)

    def forbidden(*args, **kwargs):
        raise AssertionError("materialized a sparse column")

    monkeypatch.setattr(pd.arrays.SparseArray, "to_numpy", forbidden)
    monkeypatch.setattr(pd.arrays.SparseArray, "isna", forbidden)
    for factory in (cls, cls.frommicroseconds, cls.fromordinal,
                    lambda x: cls.fromdayofyear(2024, x), lambda x: cls.fromisocalendar(2024, x, 1)):
        with pytest.raises(TypeError, match=r"\[1\]"):
            factory(bad)
        result = factory(missing)
        assert len(result) == 2
        assert (result.isna() if cls is Pddt else result.is_null()).all()
    values = cls.fromseconds(seconds, unit="us")
    ticks = values.asi8.tolist() if cls is Pddt else values.to_physical().to_list()
    assert ticks == [1_250_000, 1_250_000]
    owner = values if cls is Pddt else values.pldt
    assert list(owner.diff(seconds, "s")) == [0, 0]


@pytest.mark.parametrize("dtype", ["float64", "Float64"])
def test_dense_floats_use_buffer_without_element_callbacks(dtype, monkeypatch):
    source = pd.Series([np.nan, 1.25] * 32, dtype=dtype)

    def forbidden(*args, **kwargs):
        raise AssertionError("dense float buffer read element by element")

    for method in ("__iter__", "__getitem__"):
        monkeypatch.setattr(type(source.array), method, forbidden)
    for factory in (Pddt.fromordinal, Pddt.frommicroseconds):
        with pytest.raises(TypeError, match=r"\[1\]"):
            factory(source)


def test_format_validation_precedes_mask_and_size():
    class Count:
        def __index__(self):
            raise AssertionError("read size before format")

    mask = iter([True, False])
    with pytest.raises(ValueError, match="fmt"):
        Pddt.strptime("2024", "%Q", size=Count(), ambiguous=mask)
    assert list(mask) == [True, False]


def test_index_scalar_does_not_require_column_metadata():
    class Day:
        @property
        def dtype(self):
            raise AssertionError("scalar dtype")

        def __index__(self):
            return 2

    assert Pddt(["2024-01-01"]).to_date(day=Day())[0].day == 2


@pytest.mark.parametrize("buffer", [memoryview(b""), memoryview(b"1")])
def test_arithmetic_rejects_buffers_even_when_empty(buffer):
    for source in (Pddt([0]), Pldt([0])):
        with pytest.raises(TypeError):
            source + buffer
        with pytest.raises(TypeError):
            source - buffer
    for owner in (Pldt([0]).pldt, pl.col("event").pldt):
        for apply in (owner.add_delta, owner.sub_delta):
            with pytest.raises(TypeError):
                apply(buffer)


@pytest.mark.parametrize("start", [11, 85, 86, 90, 96, 101])
@pytest.mark.parametrize("brackets", [False, True])
def test_unavailable_region_column_preview_uses_code_points(start, brackets):
    from unittest.mock import patch
    import zoneinfo
    from rstimes.errors import ParseError

    prefix = "2024-01-01".ljust(start - 1, "\u2003") + ("[" if brackets else " ")
    suffix = "]" if brackets else ""
    key = "Area/ABCDEZ"
    other = {86: "Area/ABCDEQ", 90: "Area/AFFFFQ"}.get(start, "Mock/FFFFFQ")
    state = list(Configs().__reduce__()[2])
    state[5] = {key, other}
    cfg = Configs()
    with patch.object(zoneinfo, "ZoneInfo", side_effect=zoneinfo.ZoneInfoNotFoundError):
        with pytest.warns(RuntimeWarning, match="unavailable"):
            cfg.__setstate__(tuple(state))

    def failure(cls, carrier, text):
        with pytest.raises(ParseError) as caught:
            cls.parse(carrier([None, text]), cfg=cfg)
        error = caught.value
        return str(error), error.args, getattr(error, "__notes__", [])

    text = prefix + key + suffix
    for cls in (Pddt, Pldt):
        for carrier in (pl.Series, list):
            actual = failure(cls, carrier, text)
            message = actual[0]
            assert "unavailable" in message and "data[1]" in message
            if cls is Pddt and carrier is pl.Series:
                assert "restore" in message and "register" in message
                assert (key in message.rsplit(":", 1)[-1]) == (start + len(key) <= 96)
            if start + len(key) > 96:
                alternate = prefix + other + suffix
                assert len(text) == len(alternate) and text[:96] == alternate[:96]
                assert actual == failure(cls, carrier, alternate)
                assert "Z" not in repr(actual) and "Q" not in repr(actual)
                assert f"(length {len(text)})" in message


@pytest.mark.parametrize("field", ["tz", "asi8", "unit"])
@pytest.mark.parametrize("entry, call", [
    ("Pldt.fromdate", Pldt.fromdate),
    ("Pldt.fromdatetime", Pldt.fromdatetime),
    ("Pldt.combine", lambda v: Pldt.combine(v, time(2))),
    ("Pldt.combine", lambda v: Pldt.combine(date(2000, 1, 1), v)),
    ("Expr.pldt.combine", lambda v: pl.col("d").pldt.combine(v)),
])
def test_datetime_property_failure_preserves_external_error(field, entry, call):
    with pytest.raises(ValueError) as previous:
        Pldt([0], unit="invalid")
    error = previous.value
    args = error.args
    cause = error.__cause__ = LookupError("original cause")
    error.add_note("original note")
    reads = []

    class Operand(pd.arrays.DatetimeArray):
        pass

    def fail(self):
        reads.append(field)
        raise error

    data = np.array([0, 1], dtype="datetime64[ns]")
    operand = Operand._simple_new(data, dtype=data.dtype)
    setattr(Operand, field, property(fail))
    with pytest.raises(ValueError) as caught:
        call(operand)
    assert reads == [field]
    assert caught.value is error and error.args == args and error.__cause__ is cause
    assert error.__notes__[:-1] == ["original note"]
    assert error.__notes__[-1].startswith(entry + "()")


@pytest.mark.dateutil
@pytest.mark.parametrize("call, expected, unit", [
    (lambda v: Pldt.fromdate(v, tz="UTC"), "2024-01-01", "ns"),
    (lambda v: Pldt.fromdatetime(v, tz="UTC"), "2024-01-01T01:01:01.000000123", "ns"),
    (lambda v: Pldt.combine(v, time(2), tz="UTC"), "2024-01-01T02:00:00", "us"),
    (lambda v: Pldt.combine(date(2000, 1, 1), v, tz="UTC"), "2000-01-01T01:01:01.000000123", "ns"),
    (lambda v: pl.col("d").pldt.combine(v, tz="UTC"), "2000-01-01T01:01:01.000000123", "ns"),
])
def test_dateutil_offset_fallback_exports_ticks_once(call, expected, unit):
    from dateutil.tz import tzoffset

    reads = []

    class Traced(pd.arrays.DatetimeArray):
        def __iter__(self):
            reads.append("iter")
            return super().__iter__()

        def __getattribute__(self, name):
            if name in ("asi8", "_ndarray"):
                reads.append(name)
            return super().__getattribute__(name)

    data = pd.DatetimeIndex([pd.Timestamp("2024-01-01 01:01:01.000000123"), pd.NaT],
                            tz=tzoffset("office", 3600)).array
    operand = Traced._simple_new(data._ndarray, dtype=data.dtype)
    objects = list(operand)
    protocol = [name for name in reads if name != "_ndarray"]
    assert protocol in (["iter", "asi8"], ["iter"])
    expected_reads = protocol + ["_ndarray"]
    physical = int(np.datetime64(expected, unit).astype(np.int64))
    dtype = pl.Datetime(unit, "UTC")
    for values in (operand, objects):
        reads.clear()
        result = call(values)
        if isinstance(result, pl.Expr):
            frame = pl.DataFrame({"d": [date(2000, 1, 1)] * 2})
            check_expr(frame, result, pl.Series("d", [physical, None], dtype=dtype))
        else:
            assert result.dtype == dtype and result.name == ""
            assert result.to_physical().to_list() == [physical, None]
        assert reads == (expected_reads if values is operand else [])


@pytest.mark.parametrize("factory", [Pldt.fromdate, Pldt.fromdatetime, Pldt.fromisoformat])
@pytest.mark.parametrize("explode", [True, False])
def test_date_factories_reject_extended_float_before_reading(factory, explode):
    reads = []

    class ExtendedFloat(float):
        pass

    class ExtendedDtype(pd.api.extensions.ExtensionDtype):
        type = ExtendedFloat
        name = "extended"
        kind = "f"

        @classmethod
        def construct_array_type(cls):
            return Extended

    class Extended(pd.api.extensions.ExtensionArray):
        dtype = ExtendedDtype()

        def __len__(self):
            return 2

        def copy(self):
            return type(self)()

        def __getitem__(self, index):
            reads.append(index)
            if explode:
                raise AssertionError("premature element access")
            if index >= len(self):
                raise IndexError(index)
            return np.nan

    class ObjectSeries(pd.Series):
        @property
        def dtype(self):
            return np.dtype("O")

    data = Extended()
    for values in (data, pd.Series(data), ObjectSeries(data)):
        with pytest.raises(TypeError, match="extended"):
            factory(values)
        assert reads == []


@pytest.mark.parametrize("factory", [Pldt.fromdate, Pldt.fromdatetime, Pldt.fromisoformat])
def test_date_factory_nan_respects_real_float_type(factory):
    for kind in (np.float16, np.float32, np.float64):
        data = np.full(2, np.nan, dtype=kind)
        for values in (data, pd.Series(data)):
            assert factory(values).to_list() == [None, None]
    if np.longdouble is not np.float64:
        class Unreadable(np.ndarray):
            def __getitem__(self, index):
                raise AssertionError("premature element access")

        for order in ("=", "S"):
            dtype = np.dtype(np.longdouble).newbyteorder(order)
            data = np.full(2, np.nan, dtype=dtype)
            for values in (data, data.view(Unreadable)):
                with pytest.raises(TypeError, match="extended"):
                    factory(values)


@pytest.mark.parametrize("fmt, error", [(23, TypeError), ("%Q", ValueError)])
def test_strptime_format_precedes_column_name_and_expr_timezone(fmt, error):
    class Named(pd.Series):
        pass

    def fail(self):
        raise AssertionError("premature name access")

    data = Named(["2024-01-01"])
    Named.name = property(fail)
    with pytest.raises(error, match="fmt"):
        Pldt.strptime(data, fmt)
    with pytest.raises(error, match="fmt"):
        pl.col("d").pldt.strptime(fmt, tz="Area/Unknown")
