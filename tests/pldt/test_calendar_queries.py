"""independent query results, dtypes, pairing and clock snapshots."""
import os
import numpy as np
import polars as pl
import pytest
from datetime import date, datetime, timedelta, timezone
from rstimes import Pldt
from rstimes_test_support.subproc import run_isolated_python
from zoneinfo import ZoneInfo

pytestmark = pytest.mark.polars


def tick(value, unit="ns"):
    return int(np.datetime64(value, unit).astype(np.int64))


PROPERTIES = {
    "year": 2024, "month": 2, "day": 29, "hour": 12, "minute": 34,
    "second": 56, "millisecond": 123, "microsecond": 123456,
    "nanosecond": 789, "weekday": 3, "quarter": 1,
    "day_of_year": 60, "days_in_month": 29,
}
METHODS = {
    "isoyear": 2024, "isoweek": 9, "isoweekday": 4, "days_in_year": 366,
    "days_bf_year": date(2024, 1, 1).toordinal() - 1,
    "days_in_quarter": 91, "days_bf_quarter": 0, "day_of_quarter": 60,
    "days_bf_month": 31, "day_of_month": 29,
}


@pytest.mark.parametrize("expr", [False, True])
@pytest.mark.parametrize("name,expected", list(PROPERTIES.items()) + list(METHODS.items()))
def test_each_integer_query_has_independent_value_and_int64_null(expr, name, expected):
    x = Pldt(["2024-02-29T12:34:56.123456789", None], name="time", unit="ns")
    owner = pl.col("time").pldt if expr else x
    got = getattr(owner, name)
    if name in METHODS:
        got = got()
    if expr:
        assert isinstance(got, pl.Expr)
        got = pl.DataFrame({"time": pl.Series(x)}).select(got)["time"]
    assert type(got) is pl.Series
    assert got.dtype == pl.Int64 and got.name == "time"
    assert got.to_list() == [expected, None]
    assert x.to_physical().to_list() == [tick("2024-02-29T12:34:56.123456789"), None]


@pytest.mark.parametrize("method,target,expected", [
    ("is_year", 2024, True), ("is_quarter", 1, True), ("is_month", "February", True),
    ("is_weekday", "Thursday", True), ("is_day", 29, True),
    ("is_month", 13, False), ("is_quarter", -1, False), ("is_weekday", 7, False),
    ("is_day", 0, False), ("is_year", -123, False),
])
def test_condition_target_scalar_and_expression_have_matching_false_null(method, target, expected):
    x = Pldt(["2024-02-29", None], name="time")
    got = getattr(x, method)(target)
    assert got.dtype == pl.Boolean and got.to_list() == [expected, False]
    expr = getattr(pl.col("time").pldt, method)(target)
    assert pl.DataFrame({"time": pl.Series(x)}).select(expr)["time"].to_list() == [expected, False]


@pytest.mark.parametrize("method", ["is_year", "is_quarter", "is_month", "is_weekday", "is_day", "leap_bt_year"])
@pytest.mark.parametrize("source", [[], [None]])
def test_query_targets_are_required_real_integers_even_for_missing_source(method, source):
    x = Pldt(source)
    for invalid in (None, True, np.bool_(False), 1.0, float("nan"), np.datetime64("NaT")):
        with pytest.raises(TypeError):
            getattr(x, method)(invalid)
    if method in ("is_month", "is_weekday"):
        for invalid in ("", "unknown", "oCt"):
            with pytest.raises(ValueError):
                getattr(x, method)(invalid)
    if source:
        with pytest.raises(TypeError):
            getattr(x, method)(pl.Series([None] * len(source), dtype=pl.Int64))
    else:
        assert getattr(x, method)(pl.Series([], dtype=pl.Int64)).to_list() == []


def test_positional_targets_strict_shape_native_null_and_integer_protocol_once():
    x = Pldt(["2024-01-01", "2024-02-02", None], name="time")
    assert x.is_month([1, 2, 3]).to_list() == [True, True, False]
    assert x.is_month(pl.Series(["January", "February", "March"])).to_list() == [True, True, False]
    with pytest.raises(ValueError, match="length|scalar"):
        x.is_month([1])
    with pytest.raises(TypeError):
        x.is_month([1, 2, None])
    calls = []
    class Once:
        def __index__(self):
            calls.append(1)
            return 1
    assert x.is_month(Once()).to_list() == [True, False, False]
    assert calls == [1]
    assert x.is_month((v for v in [1, 2, 3])).to_list() == [True, True, False]
    df = pl.DataFrame({"time": pl.Series(x), "month": [1, 2, 3]})
    assert df.select(pl.col("time").pldt.is_month(pl.col("month")))["time"].to_list() == [True, True, False]
    assert df.select(pl.col("time").pldt.is_month(pl.col("month").min()))["time"].to_list() == [True, False, False]


@pytest.mark.parametrize("unit", ["ms", "us", "ns"])
def test_full_valid_min_and_negative_fraction_queries_are_not_missing(unit):
    minimum = -(2**63)
    x = Pldt([minimum, -1, None], unit=unit)
    day = {"ms": 86_400_000, "us": 86_400_000_000, "ns": 86_400_000_000_000}[unit]
    assert x.weekday.to_list() == [(minimum // day + 3) % 7, 2, None]
    assert x.nanosecond.to_list() == [minimum % 1000 if unit == "ns" else 0, 999 if unit == "ns" else 0, None]
    assert x.year.null_count() == 1


def test_leap_count_is_lower_inclusive_nonnegative_and_can_use_each_row():
    x = Pldt(["2020-01-01", "2024-01-01", "2024-01-01", None], name="time")
    assert x.leap_bt_year([2024, 2020, 2024, 0]).to_list() == [1, 1, 0, None]
    assert x.is_leap_year.to_list() == [True, True, True, False]
    assert x.is_long_year().to_list() == [True, False, False, False]
    expr = pl.col("time").pldt.leap_bt_year(pl.col("year"))
    assert pl.DataFrame({"time": pl.Series(x), "year": [2024, 2020, 2024, 0]}).select(expr)["time"].to_list() == [1, 1, 0, None]


@pytest.mark.parametrize("source_kind", ["positive", "wide", "empty", "missing", "date"])
def test_iso_struct_has_signed_year_outer_null_and_the_same_query_schema(source_kind):
    if source_kind == "date":
        source = pl.Series("event", [date(2021, 1, 1), None], dtype=pl.Date)
        expected = [{"year": 2020, "week": 53, "day": 5}, None]
    elif source_kind == "wide":
        x = Pldt([
            "2024-02-29", "0000-01-01", None, "0000-01-04", "2021-01-01",
        ], unit="us", name="event")
        source = pl.concat([pl.Series(x).slice(1, 2), pl.Series(x).slice(3)], rechunk=False)
        assert source.n_chunks() == 2
        expected = [{"year": -1, "week": 52, "day": 6}, None,
                    {"year": 0, "week": 1, "day": 2}, {"year": 2020, "week": 53, "day": 5}]
    else:
        values = {"positive": [tick("2021-01-01", "us")], "empty": [], "missing": [None, None]}
        source = pl.Series("event", values[source_kind], dtype=pl.Datetime("us"))
        expected = {"positive": [{"year": 2020, "week": 53, "day": 5}],
                    "empty": [], "missing": [None, None]}[source_kind]

    dtype = pl.Struct({"year": pl.Int64, "week": pl.UInt32, "day": pl.UInt32})
    x = Pldt(source)
    expr = pl.col("event").pldt.isocalendar().alias("iso")
    frame = source.to_frame()
    query = frame.lazy().select(expr)
    assert query.collect_schema() == {"iso": dtype}
    for owner in (x, x.pldt, source.pldt):
        result = owner.isocalendar()
        assert result.name == "event"
        _check_iso_values(result, dtype, expected)
    for result in (frame.select(expr)["iso"], query.collect()["iso"],
                   query.collect(engine="streaming")["iso"]):
        assert result.name == "iso"
        _check_iso_values(result, dtype, expected)


def _check_iso_values(result, dtype, expected):
    assert type(result) is pl.Series and result.dtype == dtype
    assert result.to_list() == expected
    assert result.is_null().to_list() == [row is None for row in expected]
    for field in dtype.fields:
        values = result.struct.field(field.name)
        assert values.dtype == field.dtype
        assert values.to_list() == [None if row is None else row[field.name] for row in expected]


@pytest.mark.parametrize("tz,dst,offset", [(None, [-1, -1], [None, None]), ("UTC", [-1, -1], [0, 0]), ("Etc/GMT-8", [0, 0], [28800, 28800]), ("America/New_York", [0, 1], [-18000, -14400]), ("Europe/Dublin", [1, 0], [0, 3600])])
def test_time_tables_have_fixed_dtypes_dst_and_utc_naive_rules(tz, dst, offset):
    values = [tick("2024-01-15T12:34:56", "us"), tick("2024-07-15T12:34:56", "us"), None]
    x = Pldt(values, unit="us", tz=tz, name="time")
    names = ["tm_year", "tm_mon", "tm_mday", "tm_hour", "tm_min", "tm_sec", "tm_wday", "tm_yday", "tm_isdst"]
    expected_dtype = [pl.Int64, pl.Int8, pl.Int8, pl.Int8, pl.Int8, pl.Int8, pl.Int8, pl.Int16, pl.Int8]
    table = x.timedf()
    assert type(table) is pl.DataFrame and table.columns == names and table.dtypes == expected_dtype
    assert table["tm_isdst"].to_list() == dst + [None]
    assert x.utcoffset_seconds().to_list() == offset + [None]
    assert x.is_dst().to_list() == [v == 1 for v in dst] + [False]
    utc = x.utctimedf()
    assert utc["tm_hour"].to_list() == [12, 12, None]
    assert utc["tm_isdst"].to_list() == [0, 0, None]
    for method in ("timedf", "utctimedf"):
        expr = getattr(pl.col("time").pldt, method)()
        result = pl.DataFrame({"time": pl.Series(x)}).lazy().select(expr).collect()["time"]
        assert result.struct.unnest().equals(getattr(x, method)())
        assert result.is_null().to_list() == [False, False, True]


def test_clock_query_reference_is_once_at_expression_creation_and_eager_when_needed(monkeypatch):
    import rstimes._pldt.query as module
    calls = []
    current = [100_000_000_000]
    def clock():
        calls.append(current[0])
        return (0, current[0])
    monkeypatch.setattr(module, "_pldt_query_clock", clock)
    x = Pldt([101_000_000, None], unit="us", tz="UTC", name="time")
    df = pl.DataFrame({"time": pl.Series(x)})
    expr = pl.col("time").pldt.is_past()
    assert calls == [100_000_000_000]
    current[0] = 200_000_000_000
    for _ in range(2):
        assert df.lazy().select(expr).collect()["time"].to_list() == [False, False]
    assert len(calls) == 1
    assert x.is_past().to_list() == [True, False]
    assert len(calls) == 2
    assert Pldt([], tz="UTC").is_future().to_list() == []
    assert Pldt([None], tz="UTC").is_past().to_list() == [False]
    assert len(calls) == 2
    pl.col("empty").pldt.is_future()
    assert len(calls) == 3
    current[0] = 101_000_000_000
    assert x.is_past().to_list() == [False, False]
    assert x.is_future().to_list() == [False, False]


def test_aware_clock_comparison_does_not_need_local_timezone_and_naive_errors_retry():
    code = """from rstimes import Pldt
import json,os
x=Pldt([0],unit='us',tz='UTC')
assert x.is_past().to_list()==[True]
try:Pldt([0],unit='us').is_past()
except ValueError:pass
else:raise AssertionError('invalid local must fail')
os.environ['TZ']='UTC'
assert Pldt([0],unit='us').is_past().to_list()==[True]
print('PASS')
"""
    env = os.environ.copy()
    env["TZ"] = "invalid-zone-for-query"
    result = run_isolated_python("-c", code, env=env)
    assert result.returncode == 0, result.stdout + result.stderr


def test_native_date_queries_and_chunked_grouped_targets_do_not_guess_text():
    source = pl.Series("time", [date(2024, 1, 1), None, date(2024, 2, 2)])
    assert source.pldt.weekday.to_list() == [0, None, 4]
    assert source.pldt.is_month([1, 2, 2]).to_list() == [True, False, True]
    with pytest.raises(TypeError):
        pl.Series(["2024-01-01"]).pldt.is_year(2024)
    source = pl.concat([source.slice(0, 1), source.slice(1)], rechunk=False)
    df = pl.DataFrame({"time": source, "group": [1, 1, 2], "year": [2024, 2025, 2024]})
    expr = pl.col("time").pldt.is_year(pl.col("year").min()).over("group")
    assert df.lazy().select(expr).collect(engine="streaming")["time"].to_list() == [True, False, True]


@pytest.mark.parametrize("key", ["UTC", "Etc/UTC", "Etc/GMT", "GMT"])
def test_utc_alias_metadata_has_the_normalized_standard_utc_time_table_role(key):
    source = pl.Series("time", [0, None], dtype=pl.Datetime("us", key))
    assert source.pldt.timedf()["tm_isdst"].to_list() == [-1, None]
    assert source.pldt.utctimedf()["tm_isdst"].to_list() == [0, None]


def test_fraction_fields_do_not_require_regional_calendar_capacity():
    values = [-(2**63), 2**63 - 1, None]
    x = Pldt(values, unit="us", tz="America/New_York", name="time")
    expected = {
        "millisecond": [v // 1000 % 1000 if v is not None else None for v in values],
        "microsecond": [v % 1_000_000 if v is not None else None for v in values],
        "nanosecond": [0, 0, None],
    }
    df = pl.DataFrame({"time": pl.Series(x)})
    for name, answer in expected.items():
        assert getattr(x, name).to_list() == answer
        expr = getattr(pl.col("time").pldt, name)
        assert df.lazy().select(expr).collect()["time"].to_list() == answer


def check_query_paths(source, query, dtype, expected):
    frame = source.to_frame()
    expr = query(pl.col(source.name).pldt)
    lazy = frame.lazy().select(expr)
    assert lazy.collect_schema() == {source.name: dtype}
    for result in (query(Pldt(source)), query(source.pldt), frame.select(expr).to_series(),
                   lazy.collect().to_series(), lazy.collect(engine="streaming").to_series()):
        assert result.name == source.name and result.dtype == dtype
        assert result.is_null().to_list() == [value is None for value in expected]
        assert result.to_list() == expected


@pytest.mark.parametrize("missing", [False, True])
def test_local_calendar_and_iso_cross_epoch_with_fixed_offset(missing):
    source = pl.Series("time", [-1, None] if missing else [-1],
                       dtype=pl.Datetime("ms", "Etc/GMT-8"))
    tail = [None] if missing else []
    check_query_paths(source, lambda x: x.year, pl.Int64, [1970, *tail])
    check_query_paths(source, lambda x: x.is_month(1), pl.Boolean,
                      [True, False] if missing else [True])
    check_query_paths(source, lambda x: x.isocalendar(),
                      pl.Struct({"year": pl.Int64, "week": pl.UInt32, "day": pl.UInt32}),
                      [{"year": 1970, "week": 1, "day": 4}, *tail])


@pytest.mark.parametrize("zone,hours", [("Etc/GMT-8", 8), ("Etc/GMT+8", -8)])
def test_valid_extreme_ticks_with_overflowing_local_sum(zone, hours):
    raw = [-(2**63), 2**63 - 1]
    source = pl.Series("time", raw, dtype=pl.Datetime("ns", zone))
    weekdays = [((tick + hours * 3600_000_000_000) // 86_400_000_000_000 + 3) % 7
                for tick in raw]
    check_query_paths(source, lambda x: x.weekday, pl.Int64, weekdays)


def test_naive_offset_is_missing_even_for_dense_input():
    source = pl.Series(Pldt([0, 1], name="time", unit="us"))
    check_query_paths(source, lambda x: x.utcoffset_seconds(), pl.Int64, [None, None])


@pytest.mark.parametrize("zone", [None, "UTC", "America/New_York", "Europe/Dublin"])
@pytest.mark.parametrize("chunks", [False, True])
def test_tables_cache_calendar_days_without_caching_dst_or_clocks(zone, chunks):
    stamps = [
        "2024-03-10T06:30:00", "2024-03-10T07:30:00", None,
        "2024-03-10T07:45:00", "2024-03-10T06:30:00",
        "2024-10-27T00:30:00", "2024-10-27T01:30:00",
        "2021-01-01T12:34:56", "2020-12-31T23:59:59",
        "2024-03-10T07:30:00",
    ]
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    instants = [None if value is None else datetime.fromisoformat(value).replace(tzinfo=timezone.utc) for value in stamps]
    values = [None if value is None else int((value - epoch).total_seconds()) * 1_000_000_000 + 123 for value in instants]
    raw = pl.Series("time", values, dtype=pl.Int64).cast(pl.Datetime("ns", zone))
    if chunks:
        raw = pl.concat([raw.head(2), raw.slice(2, 4), raw.slice(6)], rechunk=False)
    x = Pldt(raw)
    local = [None if value is None else value if zone is None else value.astimezone(ZoneInfo(zone)) for value in instants]
    iso = [None if value is None else dict(zip(("year", "week", "day"), value.isocalendar())) for value in local]
    expected = []
    # These are the canonical negative-DST rules explicitly agreed for Dublin;
    # the host's system TZif may instead encode Ireland's winter as standard.
    dublin_dst = [1, 1, None, 1, 1, 0, 1, 1, 1, 1]
    for index, value in enumerate(local):
        if value is None:
            expected.append(None)
            continue
        fields = list(value.timetuple())
        fields[8] = (-1 if zone in (None, "UTC") else dublin_dst[index]
                     if zone == "Europe/Dublin" else int(value.dst() != timedelta(0)))
        expected.append(dict(zip(("tm_year", "tm_mon", "tm_mday", "tm_hour", "tm_min", "tm_sec", "tm_wday", "tm_yday", "tm_isdst"), fields)))
    assert x.isocalendar().to_list() == iso
    actual = x.timedf().to_dicts()
    assert actual == [dict.fromkeys(expected[0]) if row is None else row for row in expected]
    expressions = raw.to_frame().lazy().select(
        pl.col("time").pldt.isocalendar().alias("iso"),
        pl.col("time").pldt.timedf().alias("clock"),
    ).collect()
    assert expressions["iso"].to_list() == iso
    assert expressions["clock"].to_list() == expected
