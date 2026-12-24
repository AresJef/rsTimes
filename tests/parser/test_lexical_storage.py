"""Shared lexical storage must not leak a prior row into later parsing."""
import polars as pl
import pytest
from datetime import datetime
from rstimes import Configs, Pddt, Pldt, Pydt, parse, parse_str, parse_to_epoch
from rstimes.errors import ParseError

pytestmark = [pytest.mark.pandas, pytest.mark.polars]


def _inputs():
    cfg = Configs()
    cfg.add_tzone("UTC")
    cfg.add_month("harvést", 5)
    values = [
        "14 février 2024" + " " * 4096 + "UTC",
        "2024-01-02T12:34:56.123456789",
        None,
        "NaT",
        "7 harvést 2024",
        "15 March 2024 [UTC]",
    ]
    expected = [1707868800000000000, 1704198896123456789, None, None,
                1715040000000000000, 1710460800000000000]
    return cfg, values, expected


@pytest.mark.parametrize("cls", [Pddt, Pldt])
@pytest.mark.parametrize("container", [list, tuple, pl.Series])
def test_calendar_and_ns_survive_long_unicode_regions_and_missing_rows(cls, container):
    cfg, values, expected = _inputs()
    result = cls(container(values), unit="ns", tz="UTC", cfg=cfg)
    if cls is Pddt:
        assert result.asi8.tolist() == [-(2**63) if value is None else value
                                      for value in expected]
    else:
        assert result.to_physical().to_list() == expected


@pytest.mark.parametrize("engine", ["auto", "streaming"])
def test_native_expr_reuses_grammar_without_retaining_previous_region(engine):
    cfg, values, expected = _inputs()
    source = pl.concat([pl.Series("text", values[:3]),
                        pl.Series("text", values[3:])], rechunk=False)
    frame = pl.DataFrame(source).lazy().select(
        pl.col("text").pldt.parse(unit="ns", tz="UTC", cfg=cfg))
    result = frame.collect(engine=engine)["text"]
    assert result.to_physical().to_list() == expected


BASE = "Feb 29 2024 12:34:56.123456"
EXPECTED = datetime(2024, 2, 29, 12, 34, 56, 123456)
EXPECTED_NS = 1_709_210_096_123_456_000


@pytest.mark.parametrize("length", [27, 31, 32, 33, 64, 1024])
@pytest.mark.parametrize("entry", ["parse_str", "parse", "parse_to_epoch", "Pydt", "Pddt", "Pldt"])
def test_named_date_storage_boundary_uses_independent_date_answer(length, entry):
    value = " " * (length - len(BASE)) + BASE
    if entry == "parse_str":
        assert parse_str(value) == EXPECTED
    elif entry == "parse":
        assert parse(value) == EXPECTED
    elif entry == "parse_to_epoch":
        assert parse_to_epoch(value, unit="ns") == EXPECTED_NS
    elif entry == "Pydt":
        assert Pydt.parse(value) == Pydt(2024, 2, 29, 12, 34, 56, 123456)
    elif entry == "Pddt":
        assert Pddt.parse([value], unit="ns").asi8.tolist() == [EXPECTED_NS]
    else:
        assert Pldt.parse([value], unit="ns").to_physical().to_list() == [EXPECTED_NS]


@pytest.mark.parametrize("marker", ["é", "字", "𐐀"])
@pytest.mark.parametrize("padding", [0, 1, 2, 33])
def test_unicode_codepoint_boundary_is_independent_of_utf8_width(marker, padding):
    cfg = Configs()
    cfg.add_jump(marker)
    value = marker + " " + " " * padding + BASE
    assert parse_str(value, cfg=cfg) == EXPECTED
    assert Pldt.parse([value], unit="ns", cfg=cfg).to_physical().to_list() == [EXPECTED_NS]


@pytest.mark.parametrize("padding", [0, 32, 1024])
def test_lone_surrogate_still_reports_parse_error(padding):
    with pytest.raises(ParseError):
        parse_str(" " * padding + "\ud800")
