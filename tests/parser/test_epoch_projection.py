"""Exact calendar and integer projections across signed output boundaries."""
from datetime import datetime

import pytest
from rstimes import parse_to_epoch

pytestmark = pytest.mark.core


@pytest.mark.parametrize("unit,scale", [("s", 10**9), ("ms", 10**6),
                                       ("us", 1000), ("ns", 1)])
@pytest.mark.parametrize("text,nanos", [
    ("1969-12-31T23:59:59.999999999", -1),
    ("1970-01-01T00:00:00.000000001", 1),
    ("0000-01-01T00:00:00", -62_167_219_200_000_000_000),
    ("9999-12-31T23:59:59.123456789", 253_402_300_799_123_456_789),
])
def test_public_epoch_projection_has_no_early_precision_or_calendar_capacity(text, nanos, unit, scale):
    result = parse_to_epoch(text, unit=unit)
    assert type(result) is int
    assert result == nanos // scale


# Each boundary is exercised once per output unit, including both signs
# of the largest seconds value that can still be scaled into signed i128.
SECOND_MAGNITUDES = (
    1, 2**31 - 1, 2**31, 2**63 - 1, 2**63, 2**64 - 1, 2**64,
    2**72 - 1, 2**72, 2**80, (2**127 - 1) // 1_000_000_000,
)


@pytest.mark.parametrize("seconds", [
    0, 1_500_000_000, *(sign * value for value in SECOND_MAGNITUDES for sign in (-1, 1)),
])
@pytest.mark.parametrize("unit,scale", [
    ("s", 1), ("ms", 1_000), ("us", 1_000_000), ("ns", 1_000_000_000),
])
def test_integer_epoch_output_keeps_its_exact_sign_and_value(seconds, unit, scale):
    result = parse_to_epoch(seconds, unit=unit)
    assert type(result) is int
    assert result == seconds * scale


NANOSECOND_TICKS = {
    -(2**127), -(2**95) - 1, -(2**95), -(2**95) + 1,
    -(2**64) - 1001, -(2**64), -(2**32) - 1, -1001, -1,
    0, 1, 1001, 2**32 - 1, 2**64 + 1001,
    2**95 - 1, 2**95, 2**95 + 1, 2**127 - 1,
    ((2**63 - 1) // 24) << 10,
    (((2**63 - 1) // 24) << 10) + 1023,
    (((2**63 - 1) // 24) + 1) << 10,
    ((((2**63 - 1) // 24) + 1) << 10) + 1023,
    ((-(2**63)) // 24) << 10,
    (((-(2**63)) // 24) << 10) + 1023,
    (((-(2**63)) // 24) + 1) << 10,
    ((((-(2**63)) // 24) + 1) << 10) + 1023,
}
# Extra byte-boundary probes only target the identity conversion. The
# full projection matrix already covers the other signed extremes.
BYTE_BOUNDARIES = {
    sign * (2**bit) + offset
    for bit in (64, 71, 72, 79, 80, 87, 88, 95, 96, 103, 104, 111, 112, 119, 120, 126)
    for sign in (-1, 1)
    for offset in (-1, 0, 1)
}


@pytest.mark.parametrize("nanos", sorted(BYTE_BOUNDARIES - NANOSECOND_TICKS))
def test_wide_python_integer_output_retains_value_and_builtin_type(nanos):
    result = parse_to_epoch(nanos, unit="ns", input_unit="ns")
    assert type(result) is int
    assert result == nanos


@pytest.mark.parametrize("unit,scale", [("s", 10**9), ("ms", 10**6),
                                       ("us", 1000), ("ns", 1)])
@pytest.mark.parametrize("nanos", sorted(NANOSECOND_TICKS))
def test_wide_integer_epoch_projection_uses_exact_floor_at_word_boundaries(nanos, unit, scale):
    # Input ticks are explicit nanoseconds. Python's arbitrary-width // is an
    # independent oracle for the native projection, including negative epochs.
    result = parse_to_epoch(nanos, unit=unit, input_unit="ns")
    assert type(result) is int
    assert result == nanos // scale


@pytest.mark.parametrize("year", [0, 1969, 2024, 10000, 1_000_000, 2_147_483_647])
@pytest.mark.parametrize("isoformat", [False, True])
@pytest.mark.parametrize("suffix,offset_seconds", [("Z", 0), ("+08:00", 28800),
                                                  ("-05:30", -19800)])
@pytest.mark.parametrize("unit,scale", [("s", 10**9), ("ms", 10**6),
                                      ("us", 1000), ("ns", 1)])
def test_calendar_seconds_stay_exact_through_the_full_parser_year_range(
    year, isoformat, suffix, offset_seconds, unit, scale,
):
    # Gregorian400-year cycles preserve leap days and weekdays. Reduce into
    # datetime's real supported range, then add whole cycles using Python ints.
    cycles, remainder = divmod(year - 2000, 400)
    representative = datetime(2000 + remainder, 12, 31, 23, 59, 59, 123456)
    delta = representative - datetime(1970, 1, 1)
    days = delta.days + cycles * 146097
    nanos = ((days * 86400 + delta.seconds - offset_seconds) * 10**9
             + delta.microseconds * 1000 + 789)
    text = f"{year:04d}-12-31T23:59:59.123456789{suffix}"

    result = parse_to_epoch(text, unit=unit, isoformat=isoformat)

    assert type(result) is int
    assert result == nanos // scale
