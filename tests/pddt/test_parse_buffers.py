"""P2B collection boundaries, live configuration and native String factories."""
from datetime import datetime, timezone, tzinfo
import subprocess
import sys
from textwrap import dedent
import tracemalloc
import zoneinfo

import numpy as np
import pandas as pd
import polars as pl
import pytest

from rstimes import Configs, Pddt

pytestmark = [pytest.mark.pandas, pytest.mark.polars]


DAY = "2024-01-02"
NS = "2024-01-02T12:34:56.123456789"
MISSING = ["", "NaT", "nat", "NAT", "NaN", "nan", "NAN"]


def factory(kind, values, fmt="%Y-%m-%d", **kwargs):
    if kind == "iso":
        return Pddt.fromisoformat(values, **kwargs)
    if kind == "format":
        return Pddt.strptime(values, fmt, **kwargs)
    return Pddt.parse(values, **kwargs)


@pytest.mark.parametrize("kind", ["iso", "format"])
@pytest.mark.parametrize("index", [0, 2, 3, 5])
@pytest.mark.parametrize("chunked", [False, True])
def test_error_keeps_logical_position_and_preview(kind, index, chunked):
    values = [DAY, None, DAY, DAY, DAY, DAY]
    values[index] = "bad-é🎉"
    source = pl.Series(["outside", *values, "outside"])
    if chunked:
        source = pl.concat([source[:4], source[4:]], rechunk=False)
    source = source.slice(1, len(values))
    assert source.n_chunks() == (2 if chunked else 1)
    with pytest.raises(ValueError) as original:
        factory(kind, values)
    with pytest.raises(type(original.value)) as caught:
        factory(kind, source)
    message = str(caught.value)
    assert message == str(original.value)
    assert f"dtstr[{index}]" in message and "data[" not in message
    assert values[index] in message
    assert source.to_list() == values


@pytest.mark.parametrize("kind", ["iso", "format"])
def test_exact_string_only_and_size_precedence(monkeypatch, kind):
    calls = []
    original = pl.Series.__iter__

    def observe(self):
        calls.append(self.name)
        return original(self)

    class SubSeries(pl.Series):
        def __iter__(self):
            calls.append("subclass")
            yield DAY

    monkeypatch.setattr(pl.Series, "__iter__", observe)
    values = [NS, None, *MISSING, NS]
    source = pl.concat([pl.Series("source", values[:3]), pl.Series("source", values[3:])],
                       rechunk=False)
    result = factory(kind, source, "%Y-%m-%dT%H:%M:%S.%f", tz="Asia/Shanghai")
    assert calls == []
    assert result.unit == "ns" and result.name == "source"
    assert result.asi8.tolist() == [1704170096123456789, *([-2**63] * 8), 1704170096123456789]
    assert result.isna().tolist() == [False, *([True] * 8), False]
    assert factory(kind, SubSeries(["invalid"])).day.tolist() == [2]
    assert calls == ["subclass"]
    assert factory(kind, pl.Series("nulls", [None], dtype=pl.Null)).isna().all()
    assert calls == ["subclass", "nulls"]
    with pytest.raises(ValueError, match="omit size"):
        factory(kind, pl.Series(["bad"]), size=2)


@pytest.mark.parametrize("zone,hour", [("Asia/Shanghai", 4), ("UTC", 12), ("CST", 6)])
def test_formatted_local_words_and_host_zone(zone, hour):
    cfg = Configs()
    cfg.set_month({"février": 2})
    cfg.add_tzone("Asia/Shanghai")
    cfg.add_tzoffset("CST", hours=6)
    text = f"2024 février 29 12:00 {zone}"
    result = Pddt.strptime(pl.Series([text, None, text]), "%Y %B %d %H:%M %Z", cfg=cfg)
    assert result.isna().tolist() == [False, True, False]
    assert result[0].astimezone(timezone.utc) == datetime(2024, 2, 29, hour, tzinfo=timezone.utc)
    if zone == "Asia/Shanghai":
        assert result.tz is zoneinfo.ZoneInfo(zone)


@pytest.mark.parametrize("container", [tuple, list])
def test_registered_region_callback_updates_next_exact_string(monkeypatch, container):
    pytz = pytest.importorskip("pytz")
    cfg = Configs()
    cfg.set_month({"harvest": 5})
    calls = []

    class Region(pytz.tzinfo.BaseTzInfo):
        @property
        def zone(self):
            calls.append("zone")
            cfg.set_month({"harvest": 6})
            return "Asia/Shanghai"

    with monkeypatch.context() as patch:
        patch.setattr(zoneinfo, "ZoneInfo", lambda key: Region())
        cfg.add_tzone("Asia/Shanghai")
    assert calls == []
    values = container(["7 harvest 2024 12:00 Asia/Shanghai", "7 harvest 2024 12:00 Asia/Shanghai"])
    result = Pddt.parse(values, cfg=cfg, tz="UTC")
    assert calls and result.month.tolist() == [5, 6]


@pytest.mark.parametrize("container", [tuple, list])
def test_stdlib_region_callback_updates_next_exact_string(monkeypatch, container):
    cfg = Configs()
    cfg.set_month({"harvest": 5})
    calls = []

    class Region(zoneinfo.ZoneInfo):
        def update_month(self):
            calls.append(self.key)
            cfg.set_month({"harvest": 6})

    region = Region("Asia/Shanghai")
    assert isinstance(region, tzinfo)

    # Comparing a registered ZoneInfo subclass with the first fixed offset
    # checks its instance dictionary for overrides. A colliding key runs
    # Python during row insertion, before the next exact string is read.
    class Probe:
        def __hash__(self):
            return hash("key")

        def __eq__(self, other):
            if other == "key":
                region.update_month()
            return False

    vars(region)[Probe()] = None
    with monkeypatch.context() as patch:
        patch.setattr(zoneinfo, "ZoneInfo", lambda key: region)
        cfg.add_tzone("Asia/Shanghai")
    assert calls == []
    text = "7 harvest 2024 12:00 Asia/Shanghai"
    values = container(["1970-01-01T00:00:00+00:00", text, text])
    result = Pddt.parse(values, cfg=cfg, tz="UTC")
    assert calls and result.month.tolist() == [1, 5, 6]


@pytest.mark.parametrize("container", [tuple, list])
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("target", [None, "UTC", "Asia/Shanghai"])
def test_mixed_precision_target_and_stored_text(container, reverse, target):
    class Text(str):
        def __str__(self):
            raise AssertionError("read native storage")

        def __len__(self):
            raise AssertionError("read native length")

    shift = 8 * 3600 * 10**9 if target == "Asia/Shanghai" else 0
    expected = [1704198896123456789 - shift, -2**63, 1704153600000000000 - shift]
    for text in (NS, Text(NS)):
        values = [text, np.datetime64("NaT", "us"), datetime(2024, 1, 2)]
        result = Pddt.parse(container(values[::-1] if reverse else values), tz=target)
        assert result.unit == "ns" and str(result.tz) == str(target)
        assert result.asi8.tolist() == (expected[::-1] if reverse else expected)
    if target:
        aware = datetime(2024, 1, 2, tzinfo=timezone.utc)
        result = Pddt.parse(container([NS, aware]), tz=target)
        assert result.asi8.tolist() == [expected[0], 1704153600000000000]


@pytest.mark.parametrize("kind", ["parse", "iso", "format"])
def test_missing_is_exact_ascii_only(kind):
    assert factory(kind, MISSING + [None]).isna().all()
    for text in ["x", "xx", "nAt", "None", "ééé", "年月日", "🎉🎉🎉", "\ud800ab"]:
        with pytest.raises(ValueError):
            factory(kind, [text])


@pytest.mark.parametrize("kind", ["iso", "format"])
@pytest.mark.parametrize("container", [list, pl.Series])
def test_minimum_signed_tick_is_never_nat(kind, container):
    values = container([None, "1677-09-21T00:12:43.145224192"])
    with pytest.raises(OverflowError, match=r"result\[1\]"):
        factory(kind, values, "%Y-%m-%dT%H:%M:%S.%f", unit="ns")


@pytest.mark.parametrize("container", [list, tuple, pl.Series, np.asarray])
def test_long_names_reuse_scratch_without_leaking_previous_text(container):
    cfg = Configs()
    cfg.set_month({"février": 2, "march": 3})
    prefix = "x" * 70
    result = Pddt.strptime(
        container([prefix + "2024 février 29", prefix + "2024 march 01"]),
        prefix + "%Y %B %d", cfg=cfg,
    )
    assert result.month.tolist() == [2, 3]
    assert result.day.tolist() == [29, 1]


@pytest.mark.parametrize("kind", ["iso", "format"])
def test_bad_preview_is_bounded_and_escapes_nul(kind):
    text = "bad\0" + "é🎉" * 300
    messages = []
    for values in ([DAY, text], pl.Series([DAY, text])):
        with pytest.raises(ValueError) as caught:
            factory(kind, values)
        messages.append(str(caught.value))
    assert messages[0] == messages[1]
    assert "dtstr[1]" in messages[0] and "bad" in messages[0]
    assert "\0" not in messages[0] and len(messages[0]) < 1500


def test_fallback_keeps_live_list_iterator():
    values = [NS]

    class AppendDate:
        def __index__(self):
            values.append("1970-01-02")
            return 0

    values.append(AppendDate())
    assert Pddt.parse(values).asi8.tolist() == [1704198896123456789, 0, 86400000000000]


@pytest.mark.parametrize("kind", ["iso", "format", "parse"])
@pytest.mark.parametrize("name", [None, "override"])
@pytest.mark.parametrize("values", [[DAY, None], [None, "bad"], []])
def test_nul_column_name_falls_back_without_changing_source(kind, name, values):
    original = "before\0after"
    source = pl.Series(original, ["outside", *values, "outside"], dtype=pl.String)
    source = source.slice(1, len(values))
    if "bad" in values:
        with pytest.raises(ValueError) as reference:
            factory(kind, values, name=name)
        with pytest.raises(type(reference.value)) as caught:
            factory(kind, source, name=name)
        assert str(caught.value) == str(reference.value)
        assert ("data[1]" if kind == "parse" else "dtstr[1]") in str(caught.value)
    else:
        result = factory(kind, source, name=name)
        assert result.name == (original if name is None else name)
        assert result.unit == ("us" if values or kind == "format" else "s")
        assert result.asi8.tolist() == ([1704153600000000, -2**63] if values else [])
    assert source.name == original and source.to_list() == values


def test_series_identity_survives_first_lookup_with_rebound_export():
    # Start before any earlier factory can populate an interpreter-wide cache.
    script = """
        import polars as pl
        from rstimes import Pddt

        real = pl.Series
        events = []
        class UserError(RuntimeError):
            pass

        failure = UserError("iterator failed")

        class Sub(real):
            def __iter__(self):
                events.append(self.name)
                if self.name == "error":
                    raise failure
                yield "2024-01-02"

        sub = Sub("sub", ["2001-02-03"])
        error = Sub("error", ["2001-02-03"])
        exact = real("exact", ["2024-01-03"])
        pl.Series = Sub
        try:
            Pddt.strptime(iter(["2024-01-01"]), "%Y-%m-%d")
        finally:
            pl.Series = real

        def reject_iteration(self):
            raise AssertionError("exact String column must use native storage")

        real.__iter__ = reject_iteration
        assert type(sub) is Sub and issubclass(Sub, real) and type(sub) is not real
        for read in (Pddt.fromisoformat, lambda x: Pddt.strptime(x, "%Y-%m-%d"), Pddt.parse):
            events.clear()
            assert read(sub).asi8.tolist() == [1704153600000000]
            assert events == ["sub"]
            try:
                read(error)
            except UserError as exc:
                assert exc is failure
            else:
                raise AssertionError("subclass error was lost")
            assert events == ["sub", "error"]
            assert read(exact).asi8.tolist() == [1704240000000000]
            assert events == ["sub", "error"]
    """
    subprocess.run([sys.executable, "-I", "-B", "-c", dedent(script)], check=True, timeout=60)


@pytest.mark.parametrize("kind", ["iso", "format", "parse"])
@pytest.mark.parametrize("text", ["bad", "é🎉" * 48, "é🎉" * 48 + "X", "bad\0\n\té🎉"])
def test_text_preview_code_points_and_group(kind, text):
    values = [DAY, text]
    with pytest.raises(ValueError) as reference:
        factory(kind, values)
    message = str(reference.value)
    assert ("data[1]" if kind == "parse" else "dtstr[1]") in message
    assert repr(text[:96]) in message
    assert ("... (length 97)" in message) == (len(text) > 96)
    for source in (pd.Series(values), pl.Series(values)):
        with pytest.raises(ValueError) as caught:
            factory(kind, source)
        assert type(caught.value) is type(reference.value)
        assert str(caught.value) == message


@pytest.mark.parametrize("kind", ["iso", "format", "parse"])
def test_native_bad_text_peak_is_bounded(kind):
    peaks = []
    for size in (1024, 1024 * 1024):
        values = [DAY, "x" * size]
        source = pl.Series(values)
        with pytest.raises(ValueError) as reference:
            factory(kind, values)
        with pytest.raises(ValueError) as pandas_error:
            factory(kind, pd.Series(values))
        assert type(pandas_error.value) is type(reference.value)
        assert str(pandas_error.value) == str(reference.value)
        assert f"... (length {size})" in str(reference.value)
        for _ in range(3):
            with pytest.raises(ValueError):
                factory(kind, source)
        tracemalloc.start()
        try:
            with pytest.raises(ValueError) as caught:
                factory(kind, source)
            peaks.append(tracemalloc.get_traced_memory()[1])
        finally:
            tracemalloc.stop()
        assert type(caught.value) is type(reference.value)
        assert str(caught.value) == str(reference.value)
    assert max(peaks) < 64 * 1024, peaks
    assert peaks[1] < peaks[0] + 32 * 1024, peaks


@pytest.mark.parametrize("container", [tuple, list, pd.Series, pl.Series])
@pytest.mark.parametrize("prefix", ["0" * 70, "年" * 70])
@pytest.mark.parametrize("words", [False, True])
def test_long_formatted_rows(container, prefix, words):
    cfg = Configs()
    cfg.set_month({"march": 3, "février": 2})
    fmt = "%Y %B %d" if words else "%Y%m%d"
    rows = ["2024 march 01", "2024 février 29"] if words else ["20240301", "20240229"]
    result = Pddt.strptime(container([prefix + row for row in rows]), prefix + fmt, cfg=cfg)
    assert result.tolist() == [datetime(2024, 3, 1), datetime(2024, 2, 29)]
