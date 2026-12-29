"""Shared format, dedicated ISO and independent default boundaries."""

from datetime import datetime, timedelta
from pathlib import Path
from struct import pack

import polars as pl
from polars.plugins import register_plugin_function
import pytest

from rstimes import Pddt, Pldt, Pydt, _native, parse_str, parse_to_epoch
from rstimes.errors import ParseError

pytestmark = [pytest.mark.pandas, pytest.mark.polars]


@pytest.mark.parametrize("text,fmt,expected", [
    ("14\x85février\xa02026", "%d %B %Y", datetime(2026, 2, 14)),
    ("14 août 2026", "%d %B %Y", datetime(2026, 8, 14)),
    ("2026\x8508\xa014", "%Y %m %d", datetime(2026, 8, 14)),
    ("٢٠٢٤-٠٢-٢٩", "%Y-%m-%d", datetime(2024, 2, 29)),
    ("2026002", "%Y0%m", datetime(2026, 2, 1)),
    ("202412", "%Y%m%d", datetime(2024, 1, 2)),
    ("2024131", "%Y%m%d", datetime(2024, 1, 31)),
    ("12024", "%f%Y", datetime(2024, 1, 1, microsecond=100000)),
    ("1234560009872024", "%f%Y", datetime(2024, 1, 1, microsecond=123456)),
    ("A%B", "A%%B", datetime(1900, 1, 1)),
    ("20260214123456", "%Y%m%d%H%M%S", datetime(2026, 2, 14, 12, 34, 56)),
    ("2026-02-14 12:34:56", "%Y-%m-%d %H:%M:%S", datetime(2026, 2, 14, 12, 34, 56)),
])
def test_format_storage_and_multichunk_execution(text, fmt, expected):
    assert Pydt.strptime(text, fmt) == expected
    assert Pddt.strptime([text], fmt)[0] == expected
    assert Pldt.strptime([text], fmt)[0] == expected
    raw = pl.concat([pl.Series("stamp", [text, None]), pl.Series("stamp", [text])], rechunk=False)
    assert raw.n_chunks() == 2
    frame = raw.to_frame()
    expr = pl.col("stamp").pldt.strptime(fmt, unit="us")
    query = frame.lazy().select(expr)
    assert query.collect_schema() == pl.Schema({"stamp": pl.Datetime("us")})
    for result in (raw.pldt.strptime(fmt, unit="us"), frame.select(expr)["stamp"],
                   query.collect()["stamp"], query.collect(engine="streaming")["stamp"]):
        assert result.name == "stamp" and result.dtype == pl.Datetime("us")
        assert result.to_list() == [expected, None, expected]


def test_escaped_percent_keeps_two_wire_literals():
    program = _native._pldt_prepare_format(_native._strptime_compile("A%%B")).plugin_kwargs()["format"]
    assert program == (b"RSTF\x01\x00" + pack("<5I", 4, 65, 37, 37, 66) + pack("<I", 2)
                       + pack("<BII", 1, 1, 65) + pack("<BIII", 1, 2, 37, 66) + pack("<I", 0))


@pytest.mark.parametrize("offset", ["+02:30", "+٠٢:٣٠"])
def test_offset_uses_unicode_decimal_digits(offset):
    text = "1970-01-01\xa0" + offset
    fmt = "%Y-%m-%d %z"
    assert Pydt.strptime(text, fmt).utcoffset() == timedelta(hours=2, minutes=30)
    frame = pl.DataFrame({"stamp": [text]})
    expr = pl.col("stamp").pldt.strptime(fmt, tz="UTC", unit="us")
    assert frame.lazy().select(expr).collect()["stamp"].to_physical().to_list() == [-9_000_000_000]


@pytest.mark.parametrize("cls", [Pydt, Pddt, Pldt])
def test_surrogate_and_iso_digit_boundary(cls):
    for token in ("\ud800", "٢٠٢٤-٠٢-٢٩"):
        with pytest.raises(ValueError, match="isoformat|complete ISO"):
            cls.fromisoformat(token if cls is Pydt else [token])
    with pytest.raises(ValueError, match=r"\\ud800.*does not match"):
        cls.strptime("\ud800" if cls is Pydt else ["\ud800"], "%Y")
    text = "2024\ud80002"
    value = cls.strptime(text if cls is Pydt else [text], "%Y\ud800%m")
    assert (value if cls is Pydt else value[0]) == datetime(2024, 2, 1)


@pytest.mark.parametrize("cls", [Pddt, Pldt])
def test_iso_complete_calendar_and_overflow_precedence(cls):
    dates = ["0000-01-01", "10000-01-01", "2020-W53-7", "2024-02-29", "2000-W09-20212345"]
    value = cls.fromisoformat(dates, unit="us")
    ticks = value.asi8 if cls is Pddt else value.to_physical()
    assert list(ticks) == [-62167219200000000, 253402300800000000, 1609632000000000,
                           1709164800000000, 951769283450000]
    for text in ("+999999-01-01", "2024-02-30", "2023-02-29", "2021-W53-1",
                 "2020-W53-8", "2020-W53-1T", "9" * 35 + "x"):
        with pytest.raises(ValueError, match="complete ISO"):
            cls.fromisoformat([text])
    for text in ("9" * 35 + "-01-01", "2000022902021234567890123-01-02"):
        with pytest.raises(OverflowError, match="ISO year exceeds"):
            cls.fromisoformat([text])
    # A valid compact date and clock survive an invalid wide-year suffix.
    short = cls.fromisoformat(["2000022902021234567890123-02:30"], unit="ns", tz="UTC")
    assert (short.asi8[0] if cls is Pddt else short.to_physical()[0]) == 951864683456789012


@pytest.mark.parametrize("fraction", ["123456789", "123456789987"])
@pytest.mark.parametrize("cls", [Pddt, Pldt])
def test_native_precision_and_explicit_conflict(cls, fraction):
    text = "1970-01-01T00:00:00." + fraction
    for parse, args in ((cls.fromisoformat, ()), (cls.strptime, ("%Y-%m-%dT%H:%M:%S.%f",))):
        value = parse([text], *args)
        if cls is Pddt:
            assert value.unit == "ns" and value.asi8.tolist() == [123456789]
        else:
            assert value.dtype == pl.Datetime("ns") and value.to_physical().to_list() == [123456789]
    with pytest.raises(ValueError, match="choose a finer unit"):
        cls.fromisoformat([text], unit="us")
    # Explicit strptime precision truncates the fraction before packing.
    truncated = cls.strptime([text], "%Y-%m-%dT%H:%M:%S.%f", unit="us")
    if cls is Pddt:
        assert truncated.unit == "us" and truncated.asi8.tolist() == [123456]
    else:
        assert truncated.dtype == pl.Datetime("us")
        assert truncated.to_physical().to_list() == [123456]


def test_signed_capacity_and_validity():
    first = "1677-09-21T00:12:43.145224192"
    last = "2262-04-11T23:47:16.854775807"
    result = Pldt.fromisoformat([first, None, last], unit="ns")
    assert result.to_physical().to_list() == [-(1 << 63), None, (1 << 63) - 1]
    with pytest.raises(OverflowError):
        Pddt.fromisoformat([first], unit="ns")
    assert Pddt.fromisoformat([first[:-1] + "3", last], unit="ns").asi8.tolist() == [
        -(1 << 63) + 1, (1 << 63) - 1,
    ]
    for cls in (Pddt, Pldt):
        for token in (first[:-1] + "1", last[:-1] + "8"):
            with pytest.raises(OverflowError):
                cls.fromisoformat([token], unit="ns")


def test_independent_plugin_default_clamps_day_zero():
    prepared = _native._pldt_prepare_text(default="2024-02-01").plugin_kwargs()
    prepared["options"]["default"] = [2024, 2, 0]
    expr = register_plugin_function(
        plugin_path=Path(_native.__file__), function_name="pldt_parse", args=[pl.col("stamp")],
        kwargs={"version": 1, "unit": "us", "prepared": prepared}, is_elementwise=True,
    )
    query = pl.LazyFrame({"stamp": ["12:34", None]}).select(expr)
    assert query.collect_schema() == pl.Schema({"stamp": pl.Datetime("us")})
    assert query.collect()["stamp"].to_list() == [datetime(2024, 2, 1, 12, 34), None]


@pytest.mark.parametrize("parse", [Pydt.parse, Pddt.parse, Pldt.parse, parse_str, parse_to_epoch])
def test_independent_string_default_validation(parse):
    column = parse in (Pddt.parse, Pldt.parse)
    source = ["12:34"] if column else "12:34"
    for default, strict in (("2024-02-29 23:59:59.999999999-08:00", True), ("2024-02-30", False)):
        value = parse(source, default=default, strict=strict)
        expected = 1709210040000000 if parse is parse_to_epoch else datetime(2024, 2, 29, 12, 34)
        assert (value[0] if column else value) == expected
    for default, message in (("2024-02-30", "day=30 is invalid for 2024-02"),
                             ("May 7", "year is missing"), ("\ud800", "no date/time fields")):
        with pytest.raises(ParseError, match=message) as error:
            parse(source, default=default, strict=True)
        assert ("data[0]='12:34'" if column else f"default={default!r}") in str(error.value)
