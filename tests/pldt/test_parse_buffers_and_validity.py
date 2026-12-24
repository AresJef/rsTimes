"""Polars text assembly, live object rules and independent physical ticks."""
from datetime import datetime

import polars as pl
import pytest

from rstimes import Configs, Pldt
import rstimes._pldt.tz as zones

pytestmark = pytest.mark.polars


MIN_TICK = -(1 << 63)
OVERFLOW = "2500-01-01"
BAD_OFFSET = "1970-01-01 00:00 XYZ+02:00"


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
        calls.append(zone.key)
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


@pytest.mark.parametrize("tz", [None, "UTC", "Asia/Shanghai"])
@pytest.mark.parametrize("bad", [BAD_OFFSET, "bad text"])
def test_read_failure_precedes_packing_and_explicit_target(tz, bad):
    cfg = Configs()
    cfg.add_tzoffset("XYZ", hours=23)
    source = pl.concat([pl.Series("d", [OVERFLOW]), pl.Series("d", [None, bad])],
                       rechunk=False)
    expr = pl.col("d").pldt.parse(unit="ns", cfg=cfg, tz=tz)
    with pytest.raises(pl.exceptions.ComputeError) as info:
        source.to_frame().select(expr)
    message = str(info.value)
    assert f'row 2, input "{bad}"' in message
    if bad == BAD_OFFSET:
        assert "strictly between -24 and +24 hours" in message
    assert "explicit output tz" not in message and "capacity" not in message


@pytest.mark.parametrize("sign", ["+", "-"])
def test_iso_offset_limit_and_deferred_capacity(sign):
    prefix = "1970-01-01T00:00:00" + sign
    source = pl.Series("d", [prefix + "23:59:59"])
    expected = -86399 if sign == "+" else 86399
    assert Pldt.fromisoformat(source, tz="UTC", unit="us").to_physical().to_list() == [
        expected * 10**6
    ]
    with pytest.raises(ValueError, match=r"data\[1\].*ISO"):
        Pldt.fromisoformat(pl.Series([OVERFLOW, prefix + "24:00:00"]), tz="UTC", unit="ns")
    with pytest.raises(OverflowError, match=r"data\[0\].*capacity"):
        Pldt.fromisoformat(pl.Series([OVERFLOW, "1970-01-01"]), tz="UTC", unit="ns")


def test_policy_length_order():
    source = pl.Series(["bad", OVERFLOW])
    options = dict(unit="ns", tz="UTC", ambiguous=[True])
    with pytest.raises(ValueError, match="complete date source length"):
        Pldt.parse(source, **options)
    with pytest.raises(ValueError, match=r"data\[0\].*ISO"):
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
    frame = pl.DataFrame({"d": [OVERFLOW, text]})
    expr = pl.col("d").pldt.parse(unit="ns", cfg=cfg, tz=tz)
    with pytest.raises(pl.exceptions.ComputeError) as info:
        frame.select(expr)
    assert f'row 1, input "{text}": the registered region is unavailable' in str(info.value)


def test_object_surrogate_format_preserves_native_storage_and_preview():
    fmt = "%Y\udcff%m%d"
    value = "1970\udcff0101"
    assert Pldt.strptime([value], fmt).to_physical().to_list() == [0]
    with pytest.raises(ValueError) as info:
        Pldt.strptime([value, "xx"], fmt)
    assert r"dtstr[1]='xx': time data 'xx' does not match format '%Y\udcff%m%d'" in str(info.value)
