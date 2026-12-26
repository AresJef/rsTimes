"""Regression boundaries for shared parser state and native text readers."""

from datetime import datetime, timedelta
from pathlib import Path

import polars as pl
from polars.plugins import register_plugin_function
import pytest

from rstimes import Configs, Pddt, Pldt, Pydt, _native, parse_str, parse_to_epoch
from rstimes.errors import ParseError
from rstimes_test_support.subproc import run_isolated_python

pytestmark = [pytest.mark.pandas, pytest.mark.polars]


@pytest.mark.parametrize("date", ["1970-01-01", "2500-01-01"])
@pytest.mark.parametrize("seconds", ["39", "40", "40.123456", "41"])
def test_combined_offset_checked_before_epoch_capacity(date, seconds):
    cfg = Configs()
    cfg.add_tzoffset("XYZ", hours=-23)
    text = f"{date} 00:00 XYZ-04:46:{seconds}"
    with pytest.raises(ParseError, match="UTC offset -27:46:"):
        parse_str(text, cfg=cfg, ignoretz=False)
    with pytest.raises(ParseError, match="UTC offset -27:46:"):
        parse_to_epoch(text, unit="ns", cfg=cfg)
    with pytest.raises(ParseError, match="UTC offset -27:46:"):
        Pddt.parse([text], cfg=cfg, unit="ns")
    with pytest.raises(ValueError, match="source timezone offset"):
        Pldt.parse(pl.Series("d", [text]), cfg=cfg, unit="ns")
    frame = pl.DataFrame({"d": [text]})
    expr = pl.col("d").pldt.parse(cfg=cfg, unit="ns")
    query = frame.lazy().select(expr)
    assert query.collect_schema() == pl.Schema({"d": pl.Datetime("ns")})
    with pytest.raises(pl.exceptions.ComputeError, match="source timezone offset"):
        frame.select(expr)
    with pytest.raises(pl.exceptions.ComputeError, match="source timezone offset"):
        query.collect()


def test_offset_presence_and_ignored_zone():
    cfg = Configs()
    cfg.add_tzoffset("XYZ", hours=-23)
    prefix = "1970-01-01 00:00 "
    collision = prefix + "XYZ-04:46:40"
    assert parse_str(collision, cfg=cfg, ignoretz=True) == datetime(1970, 1, 1)
    assert parse_to_epoch(collision, cfg=cfg, ignoretz=True) == 0
    assert parse_str(prefix + "LCL", ignoretz=False) == datetime(1970, 1, 1)
    legal = prefix + "XYZ-00:30"
    assert parse_str(legal, cfg=cfg, ignoretz=False).utcoffset() == -timedelta(hours=23, minutes=30)
    assert parse_to_epoch(legal, cfg=cfg, unit="s") == 84600


@pytest.mark.parametrize("month", [0, 13, 2])
def test_plugin_default_month_and_day_clamp(month, capfd):
    prepared = _native._pldt_prepare_text(default="2024-02-01").plugin_kwargs()
    prepared["options"]["default"] = [2024, month, 0 if month == 2 else 1]
    expr = register_plugin_function(
        plugin_path=Path(_native.__file__), function_name="pldt_parse", args=[pl.col("d")],
        kwargs={"version": 1, "unit": "us", "prepared": prepared}, is_elementwise=True,
    )
    query = pl.LazyFrame({"d": ["12:34", None]}).select(expr)
    if month == 2:
        assert query.collect_schema() == pl.Schema({"d": pl.Datetime("us")})
        assert query.collect()["d"].to_list() == [datetime(2024, 2, 1, 12, 34), None]
    else:
        for run in (query.collect_schema, query.collect):
            with pytest.raises(pl.exceptions.ComputeError) as caught:
                run()
            message = str(caught.value).splitlines()[0]
            assert "Expr.pldt.parse:" in message
            assert "options.default" in message and "month" in message
            assert "plugin panicked" not in str(caught.value)
        assert not capfd.readouterr().err


@pytest.mark.parametrize("tail,detail", [("\0tail\nnext", r"\u{0}tail\nnext"), ("plain", "plain")])
def test_unconverted_detail(tail, detail):
    text = "1970-01-01" + tail
    fmt = "%Y-%m-%d"
    expected = "unconverted data remains: " + detail
    with pytest.raises(ValueError) as scalar:
        Pydt.strptime(text, fmt)
    with pytest.raises(ValueError) as pandas:
        Pddt.strptime([text], fmt)
    with pytest.raises(ValueError) as polars:
        Pldt.strptime([text], fmt)
    with pytest.raises(pl.exceptions.ComputeError) as expr:
        pl.DataFrame({"d": [text]}).select(pl.col("d").pldt.strptime(fmt))
    for caught in (scalar, pandas, polars, expr):
        assert expected in str(caught.value)


@pytest.mark.parametrize("prefix", ["", "a" * 70, "界", "界" * 70])
@pytest.mark.parametrize("month,directive", [("02", "%m"), ("Feb", "%b")])
def test_format_reader_views(prefix, month, directive):
    fmt = prefix + "%Y-" + directive + "-%d"
    text = prefix + f"2024-{month}-29"
    expected = datetime(2024, 2, 29)
    assert Pydt.strptime(text, fmt) == expected
    assert Pddt.strptime([text], fmt)[0] == expected
    assert Pldt.strptime([text], fmt)[0] == expected
    frame = pl.DataFrame({"d": [text, None]})
    expr = pl.col("d").pldt.strptime(fmt, unit="us")
    query = frame.lazy().select(expr)
    schema = pl.Schema({"d": pl.Datetime("us")})
    assert query.collect_schema() == schema
    for result in (frame.select(expr), query.collect()):
        assert result.schema == schema
        assert result["d"].to_list() == [expected, None]


@pytest.mark.parametrize("container", [Pydt, Pddt, Pldt])
def test_format_errors_are_distinct_from_text_and_capacity(container):
    def data(text):
        return text if container is Pydt else [text]

    with pytest.raises(ValueError) as invalid:
        container.strptime(data("2024"), "%G")
    assert type(invalid.value) is ValueError
    with pytest.raises(ParseError) as mismatch:
        container.strptime(data("2021-W53-1"), "%G-W%V-%u")
    assert type(mismatch.value) is ParseError
    with pytest.raises(ParseError) as malformed:
        container.fromisoformat(data("0000-02-30"))
    assert type(malformed.value) is ParseError
    if container is not Pydt:
        assert container.fromisoformat(["02024-02-29"])[0] == datetime(2024, 2, 29)
    with pytest.raises(OverflowError):
        container.strptime(data("9" * 100), "%Y")


def test_unexpanded_composite_is_rejected_before_native_execution():
    plan = _native._strptime_compile("%c")
    assert plan.needs_locale
    with pytest.raises(ValueError, match="LC_TIME") as caught:
        _native._pydt_strptime(Pydt, "2024", plan)
    assert type(caught.value) is ValueError


def test_iso_week_accepts_weekday_supplied_by_locale_composite():
    from rstimes_test_support.subproc import run_isolated_python

    run_isolated_python("-c", """
import locale
from datetime import datetime
from rstimes import Pydt
locale.setlocale(locale.LC_TIME, "C")
expected = datetime(2024, 1, 1, 12, 34, 56)
assert Pydt.strptime("2024 01 " + expected.strftime("%c"), "%G %V %c") == expected
""", check=True)


def test_independent_formatted_plugin_validates_expanded_directives():
    for factory in (Pddt, Pldt):
        with pytest.raises(ValueError) as caught:
            factory.strptime([], "%G %V")
        assert type(caught.value) is ValueError
    with pytest.raises(ValueError) as caught:
        pl.col("d").pldt.strptime("%G %V")
    assert type(caught.value) is ValueError

    plan = _native._strptime_compile("%G %V %u")
    options = _native._pldt_prepare_format(plan).plugin_kwargs()
    # RSTF v1 field tag 2. Replace only the weekday step, keeping the label valid.
    wire = options["format"]
    assert wire.startswith(b"RSTF\x01") and wire.count(b"\x02u") == 1
    frame = pl.DataFrame({"d": pl.Series([], dtype=pl.String)})
    for payload in (wire, wire.replace(b"\x02u", b"\x02d")):
        expr = register_plugin_function(
            plugin_path=Path(_native.__file__), function_name="pldt_parse", args=[pl.col("d")],
            kwargs={"version": 1, "unit": "us", **options, "format": payload},
            is_elementwise=True,
        )
        query = frame.lazy().select(expr)
        if payload == wire:
            assert query.collect_schema() == pl.Schema({"d": pl.Datetime("us")})
        else:
            with pytest.raises(pl.exceptions.ComputeError, match=r"Expr\.pldt\.strptime: .*weekday"):
                query.collect_schema()


def test_epoch_uses_the_defining_series_class_and_preserves_embedded_nul():
    run_isolated_python("-c", r"""
import sys
import polars as pl
from rstimes import parse_to_epoch

series = pl.Series
source = series("clock\0ns", [123], dtype=pl.Datetime("ns"))

class Replacement(series):
    pass

class Impostor:
    def __getattr__(self, name):
        raise AssertionError("must not read the impostor as a Polars Series")

assert "rstimes.pldt" not in sys.modules
try:
    pl.Series = Replacement
    assert parse_to_epoch(source, unit="ns") == 123
    assert "rstimes.pldt" not in sys.modules
    pl.Series = Impostor
    try:
        parse_to_epoch(Impostor(), unit="ns")
    except TypeError as error:
        assert type(error) is TypeError
    else:
        raise AssertionError("accepted impostor")
finally:
    pl.Series = series
assert parse_to_epoch(source, unit="ns") == 123
assert source.name == "clock\0ns"
assert source.dtype == pl.Datetime("ns")
assert source.to_physical().to_list() == [123]
""", check=True)
