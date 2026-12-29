"""Polars text assembly, live object rules and independent physical ticks."""
from datetime import datetime

import polars as pl
import pytest

from rstimes import Configs, Pldt
from rstimes._pldt import input as inputs
import rstimes._pldt.tz as zones
from rstimes.errors import ParseError

pytestmark = pytest.mark.polars


MIN_TICK = -(1 << 63)
OVERFLOW = "2500-01-01"
BAD_OFFSET = "1970-01-01 00:00 XYZ+02:00"
AWARE = "1970-01-01 00:00+01:00"
OFFSET_REASON = "strictly between -24 and +24 hours"
TEXT_REASON = "no date/time fields"


def check_expression(source, expr, dtype, expected):
    frame = source.to_frame()
    query = frame.lazy().select(expr)
    assert query.collect_schema() == pl.Schema({source.name: dtype})
    for result in (frame.select(expr), query.collect(), query.collect(engine="streaming")):
        assert result.columns == [source.name]
        column = result[source.name]
        assert column.dtype == dtype
        assert column.is_null().to_list() == [value is None for value in expected]
        assert column.to_physical().to_list() == expected


def test_region_callback_refreshes_rules_for_the_next_exact_string(monkeypatch):
    cfg = Configs()
    cfg.add_tzone("Asia/Shanghai")
    original = zones._cached
    calls = []

    def resolve(zone):
        assert type(zone) is str
        calls.append(zone)
        cfg.add_month("harvest", 10)
        return original(zone)

    monkeypatch.setattr(zones, "_cached", resolve)
    result = Pldt(["2024-01-02 12:00 Asia/Shanghai", "14 harvest 2024"],
                  cfg=cfg, strict=True, tz="UTC", unit="us")
    assert calls == ["Asia/Shanghai"]
    assert result.to_physical().to_list() == [1704168000000000, 1728864000000000]


@pytest.mark.parametrize("sequence", [list, tuple])
def test_default_rules_live_mixed_items(sequence):
    values = ["1970-01-02", "1970-01-03"]
    assert Pldt(sequence(values)).to_list() == [datetime(1970, 1, 2), datetime(1970, 1, 3)]
    values.extend([None, datetime(1970, 1, 4), "NaT", "1970-01-05"])
    assert Pldt(sequence(values)).to_list() == [
        datetime(1970, 1, 2), datetime(1970, 1, 3), None,
        datetime(1970, 1, 4), None, datetime(1970, 1, 5),
    ]
    with pytest.raises(TypeError, match=r"data\[6\]"):
        Pldt(sequence([*values, object()]))


def chunked_text(first, *tail):
    source = pl.concat([pl.Series("d", [first]), pl.Series("d", tail)], rechunk=False)
    assert source.n_chunks() == 2
    return source


def check_parse_failure(source, expr, tz, row, reason, *, preview=None):
    values = source.to_list()
    frame = source.to_frame()
    query = frame.lazy().select(expr)
    assert query.collect_schema() == pl.Schema({"d": pl.Datetime("ns", tz)})
    for run in (lambda: frame.select(expr), query.collect, lambda: query.collect(engine="streaming")):
        with pytest.raises(pl.exceptions.ComputeError) as info:
            run()
        message = str(info.value)
        assert f"Expr.pldt.parse: batch item {row}" in message
        assert message.count("batch item ") == 1
        assert f"row {row}" not in message
        assert reason in message
        if preview is not None:
            assert f'batch item {row} (input "{preview}"):' in message
            assert "explicit output tz" not in message and "capacity" not in message
        if reason == "explicit output tz":
            assert "bad text" not in message
        assert source.to_list() == values


@pytest.fixture
def offset_config():
    cfg = Configs()
    cfg.add_tzoffset("XYZ", hours=23)
    return cfg


@pytest.mark.parametrize("tz", [None, "UTC", "Asia/Shanghai"])
@pytest.mark.parametrize("bad,reason", [(BAD_OFFSET, OFFSET_REASON), ("bad text", TEXT_REASON)])
def test_read_failure_precedes_packing_and_explicit_target(tz, bad, reason, offset_config):
    # A positional mask keeps both chunks in one logical batch across engines.
    source = chunked_text(OVERFLOW, None, bad)
    expr = pl.col("d").pldt.parse(unit="ns", cfg=offset_config, tz=tz, ambiguous=[False] * 3)
    check_parse_failure(source, expr, tz, 2, reason, preview=bad)


@pytest.mark.parametrize("tz", [None, "UTC", "Asia/Shanghai"])
def test_packing_failure_after_successful_reads(tz, offset_config):
    source = chunked_text(OVERFLOW, None, "1970-01-01")
    expr = pl.col("d").pldt.parse(unit="ns", cfg=offset_config, tz=tz, ambiguous=[False] * 3)
    check_parse_failure(source, expr, tz, 0, "capacity")


def test_aware_text_requires_target_before_reading_next_row():
    source = chunked_text(AWARE, "bad text")
    column = pl.col("d").pldt
    expr = column.parse(unit="ns", tz=None, ambiguous=[False, False])
    check_parse_failure(source, expr, None, 0, "explicit output tz")
    expr = column.parse(unit="ns", tz="UTC", ambiguous=[False, False])
    check_parse_failure(source, expr, "UTC", 1, TEXT_REASON, preview="bad text")


@pytest.mark.parametrize("bad,reason", [(BAD_OFFSET, OFFSET_REASON), ("bad text", TEXT_REASON)])
def test_elementwise_parse_read_failure(bad, reason, offset_config):
    source = chunked_text(bad, None, "1970-01-01")
    expr = pl.col("d").pldt.parse(unit="ns", cfg=offset_config)
    check_parse_failure(source, expr, None, 0, reason, preview=bad)


@pytest.mark.parametrize("text,reason", [(OVERFLOW, "capacity"), (AWARE, "explicit output tz")])
def test_elementwise_parse_single_failure(text, reason):
    expr = pl.col("d").pldt.parse(unit="ns")
    check_parse_failure(pl.Series("d", [text]), expr, None, 0, reason)


@pytest.mark.parametrize("method,args", [("parse", ()), ("strptime", ("%Y-%m-%d",))])
def test_text_plugin_elementwise_policy(method, args, monkeypatch):
    flags = []
    register = inputs.register_plugin_function

    def capture(**kwargs):
        flags.append(kwargs["is_elementwise"])
        return register(**kwargs)

    monkeypatch.setattr(inputs, "register_plugin_function", capture)
    parse = getattr(pl.col("d").pldt, method)
    parse(*args, unit="ns")
    for policy in ([False], "infer", pl.col("choice")):
        parse(*args, unit="ns", ambiguous=policy)
    assert flags == [True, False, False, False]


@pytest.mark.parametrize("first,second,error,reason", [
    (BAD_OFFSET, "bad text", ParseError, OFFSET_REASON),
    ("bad text", BAD_OFFSET, ParseError, TEXT_REASON),
])
def test_eager_parse_first_read_failure(first, second, error, reason, offset_config):
    source = chunked_text(OVERFLOW, None, first, second)
    for parse in (lambda: Pldt.parse(source, unit="ns", cfg=offset_config),
                  lambda: source.pldt.parse(unit="ns", cfg=offset_config)):
        with pytest.raises(error) as info:
            parse()
        assert type(info.value) is error
        message = str(info.value)
        assert f'data[2]="{first}"' in message and "row 2" not in message
        assert reason in message and "capacity" not in message
        assert source.to_list() == [OVERFLOW, None, first, second]


def test_eager_parse_packing_after_successful_reads(offset_config):
    source = chunked_text(OVERFLOW, None, "1970-01-01")
    for parse in (lambda: Pldt.parse(source, unit="ns", cfg=offset_config),
                  lambda: source.pldt.parse(unit="ns", cfg=offset_config)):
        with pytest.raises(OverflowError, match=r"data\[0\].*capacity") as info:
            parse()
        assert type(info.value) is OverflowError
        assert source.to_list() == [OVERFLOW, None, "1970-01-01"]


def test_eager_strptime_read_failure_precedes_packing():
    source = chunked_text(OVERFLOW, None, "bad text")
    fmt = "%Y-%m-%d"
    for field, parse in (
        ("dtstr", lambda: Pldt.strptime(source, fmt, unit="ns")),
        ("data", lambda: source.pldt.strptime(fmt, unit="ns")),
    ):
        with pytest.raises(ParseError, match=rf'{field}\[2\]="bad text"') as info:
            parse()
        assert type(info.value) is ParseError
        assert source.to_list() == [OVERFLOW, None, "bad text"]


@pytest.mark.parametrize("sign", ["+", "-"])
def test_iso_offset_limit_and_deferred_capacity(sign):
    prefix = "1970-01-01T00:00:00" + sign
    source = pl.Series("d", [prefix + "23:59:59"])
    expected = -86399 if sign == "+" else 86399
    assert Pldt.fromisoformat(source, tz="UTC", unit="us").to_physical().to_list() == [
        expected * 10**6
    ]
    with pytest.raises(ValueError, match=r"dtstr\[1\].*ISO"):
        Pldt.fromisoformat(pl.Series([OVERFLOW, prefix + "24:00:00"]), tz="UTC", unit="ns")
    with pytest.raises(OverflowError, match=r"dtstr\[0\].*capacity"):
        Pldt.fromisoformat(pl.Series([OVERFLOW, "1970-01-01"]), tz="UTC", unit="ns")


def test_policy_length_order():
    source = pl.Series(["bad", OVERFLOW])
    options = dict(unit="ns", tz="UTC", ambiguous=[True])
    with pytest.raises(ValueError, match="complete date source length"):
        Pldt.parse(source, **options)
    with pytest.raises(ValueError, match=r"dtstr\[0\].*ISO"):
        Pldt.fromisoformat(source, **options)
    with pytest.raises(ValueError, match="complete date source length"):
        Pldt.fromisoformat(pl.Series([OVERFLOW, None]), **options)


@pytest.mark.parametrize("unit", ["ns", "us"])
def test_signed_minimum_numeric_column(unit):
    source = pl.Series("d", [MIN_TICK, None, 0], dtype=pl.Int64)
    assert Pldt.parse(source, unit=unit).to_physical().to_list() == [MIN_TICK, None, 0]


@pytest.mark.parametrize("operation", ["parse", "fromisoformat"])
@pytest.mark.parametrize("tz", [None, "UTC"])
def test_sliced_chunks_minimum_and_all_null(operation, tz):
    source = pl.concat([
        pl.Series("d", ["unused", "1677-09-21T00:12:43.145224192", "1970-01-01"]),
        pl.Series("d", [None, "NaT", "1970-01-01T00:00:00.000000001", "unused"]),
    ], rechunk=False).slice(1, 5)
    assert source.n_chunks() == 2
    expected = [MIN_TICK, 0, None, None, 1]
    expr = getattr(pl.col("d").pldt, operation)(unit="ns", tz=tz)
    dtype = pl.Datetime("ns", tz)
    check_expression(source, expr, dtype, expected)
    assert getattr(Pldt, operation)(source, unit="ns", tz=tz).to_physical().to_list() == expected
    for input_type in [pl.String, pl.Null]:
        check_expression(pl.Series("d", [None, None], dtype=input_type), expr, dtype, [None, None])


@pytest.mark.parametrize("count", [1, 8, 16, 256, 2048])
def test_second_offsets_interned_and_direct(count):
    seconds = [*range(count), *reversed(range(count))]
    source = pl.Series("d", [f"1970-01-01T00:00:00+00:{s // 60:02}:{s % 60:02}"
                             for s in seconds])
    expected = [-s * 10**6 for s in seconds]
    for unit in [None, "us"]:
        result = Pldt.fromisoformat(source, unit=unit, tz="UTC")
        assert result.dtype == pl.Datetime("us", "UTC")
        assert result.to_physical().to_list() == expected


def test_fixed_target_uses_source_offset_only_for_aware_rows():
    source = pl.Series("d", ["1970-01-01T00:00", "1970-01-01T00:00-01:00"])
    check_expression(source, pl.col("d").pldt.fromisoformat(unit="ms", tz="Etc/GMT-2"),
                     pl.Datetime("ms", "Etc/GMT-2"), [-7200000, 3600000])


@pytest.mark.parametrize("as_series", [False, True])
def test_formatted_words_regions_long_rows_and_failure_location(as_series):
    cfg = Configs()
    cfg.add_tzone("Asia/Shanghai")
    cfg.add_month("récolte", 10)
    fmt = "%d %B %Y %Z"
    values = ["01 récolte 1970 Asia/Shanghai", None, "01 février 1970 Asia/Shanghai"]
    for prefix in ["", "文" * 72]:
        data = [prefix + text if text else None for text in values]
        source = pl.Series("d", data) if as_series else data
        result = Pldt.strptime(source, prefix + fmt, cfg=cfg, unit="us", tz="UTC")
        assert result.to_physical().to_list() == [23558400000000, None, 2649600000000]
        bad = [*data, prefix + "bad"]
        with pytest.raises(ValueError, match=r"(dtstr|data)\[3\]"):
            Pldt.strptime(pl.Series(bad) if as_series else bad, prefix + fmt,
                          cfg=cfg, unit="us", tz="UTC")


def test_borrowed_unicode_rules_and_formatted_naive_expression():
    cfg = Configs()
    cfg.add_month("récolte", 10)
    source = pl.Series("d", ["01 récolte 1970", None, "01 février 1970"])
    expected = [23587200000000, None, 2678400000000]
    assert Pldt.parse(source, cfg=cfg, unit="us").to_physical().to_list() == expected
    expr = pl.col("d").pldt.strptime("%d %B %Y", cfg=cfg, unit="us")
    cfg.del_month("récolte")
    check_expression(source, expr, pl.Datetime("us"), expected)


@pytest.mark.parametrize("tz", [None, "UTC"])
def test_unavailable_region_keeps_preview_before_delayed_capacity(tz, monkeypatch):
    import zoneinfo

    cfg = Configs()
    state = list(cfg.__reduce__()[2])
    state[5] = {"Asia/Shanghai"}

    def unavailable(key):
        raise zoneinfo.ZoneInfoNotFoundError(key)

    with monkeypatch.context() as patch:
        patch.setattr(zoneinfo, "ZoneInfo", unavailable)
        with pytest.warns(RuntimeWarning, match="unavailable"):
            cfg.__setstate__(tuple(state))
    text = "1970-01-01 00:00 Asia/Shanghai"
    source = chunked_text(OVERFLOW, text)
    expr = pl.col("d").pldt.parse(unit="ns", cfg=cfg, tz=tz, ambiguous=[False, False])
    reason = "the registered region is unavailable"
    check_parse_failure(source, expr, tz, 1, reason, preview=text)


def test_object_surrogate_format_preserves_native_storage_and_preview():
    fmt = "%Y\udcff%m%d"
    value = "1970\udcff0101"
    assert Pldt.strptime([value], fmt).to_physical().to_list() == [0]
    with pytest.raises(ValueError) as info:
        Pldt.strptime([value, "xx"], fmt)
    assert r"dtstr[1]='xx': time data 'xx' does not match format '%Y\udcff%m%d'" in str(info.value)


@pytest.mark.parametrize("dtype", [pl.Float16, pl.Float32, pl.Float64])
def test_float_tick_schema_preserves_missing_only_and_seconds_remain_fractional(dtype):
    source = pl.Series("ticks", [None, float("nan")], dtype=dtype)
    ticks = pl.col("ticks").pldt.parse(unit="ns")
    check_expression(source, ticks, pl.Datetime("ns"), [None, None])
    seconds = pl.Series("ticks", [1.5, None], dtype=dtype)
    check_expression(seconds, pl.col("ticks").pldt.fromseconds(unit="us"),
                     pl.Datetime("us"), [1_500_000, None])
    for number in (1.0, 1.5, float("inf"), -float("inf")):
        frame = pl.Series("ticks", [number], dtype=dtype).to_frame()
        query = frame.lazy().select(ticks)
        assert query.collect_schema() == pl.Schema({"ticks": pl.Datetime("ns")})
        for run in (lambda: frame.select(ticks), query.collect, lambda: query.collect(engine="streaming")):
            with pytest.raises(pl.exceptions.ComputeError, match="Expr.pldt.parse: batch item 0.*integer tick"):
                run()
