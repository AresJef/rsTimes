"""Keep integer range errors stable in complete numeric calendar triples."""
import pytest
from datetime import datetime
from rstimes import parse_str as parse
from rstimes.errors import ParseError

pytestmark = pytest.mark.core


@pytest.mark.parametrize("text, expected", [
    ("999999999999999999/01/01", None),
    ("9223372036854775807/01/01", None),
    ("9223372036854775808/01/01", None),
    ("2024/999999999999999999/01", None),
])
def test_numeric_calendar_preserves_checked_integer_boundaries(text, expected):
    if expected is not None:
        assert parse(text, isoformat=False) == expected
    else:
        with pytest.raises(OverflowError) as observed:
            parse(text, isoformat=False)
        assert observed.value.__cause__ is None


@pytest.mark.parametrize("strict", [False, True])
@pytest.mark.parametrize("text, dayfirst, expected", [
    ("0001/02/03", False, datetime(1, 2, 3)),
    ("0001/02/03", True, datetime(1, 3, 2)),
    ("02/03/0001", False, datetime(1, 2, 3)),
    ("02/03/0001", True, datetime(1, 3, 2)),
])
def test_explicit_small_year_preserves_numeric_calendar_order(text, dayfirst, expected, strict):
    assert parse(text, isoformat=False, dayfirst=dayfirst, strict=strict) == expected


@pytest.mark.parametrize("text, dayfirst, expected", [
    ("2024/13/04", False, datetime(2024, 12, 4)),
    ("2024/13/04", True, datetime(2024, 4, 13)),
    ("00/05/2024", True, None),
    ("32/05/2024", False, datetime(2024, 5, 31)),
])
def test_numeric_calendar_keeps_lenient_boundary_clamping(text, dayfirst, expected):
    if expected is None:
        with pytest.raises(ValueError): parse(text, isoformat=False, dayfirst=dayfirst)
    else:
        assert parse(text, isoformat=False, dayfirst=dayfirst) == expected


DEFAULT = datetime(2001, 2, 3)


@pytest.mark.parametrize("isoformat", [False, True])
@pytest.mark.parametrize("prefix", ["", "2024-01-02 "])
@pytest.mark.parametrize("clock", [
    "1:2147483648",
    "1:4294967296",
    "1:4294967297",
    "1:00:4294967297",
])
def test_clock_integral_overflow_has_explicit_cause(clock, prefix, isoformat):
    with pytest.raises(OverflowError) as observed:
        parse(prefix + clock, default=DEFAULT, isoformat=isoformat)
    assert observed.value.__cause__ is None


@pytest.mark.parametrize("isoformat", [False, True])
def test_explicit_large_minute_clamps_without_calendar_reinterpretation(isoformat):
    assert parse('1:2147483647', default=DEFAULT, isoformat=isoformat) == datetime(2001, 2, 3, 1, 59)


@pytest.mark.parametrize('unit', ['h', 'm', 's'])
@pytest.mark.parametrize('isoformat', [False, True])
def test_explicit_clock_overflow_is_not_a_compact_calendar(unit, isoformat):
    with pytest.raises(OverflowError) as observed:
        parse('4294967297' + unit, default=DEFAULT, isoformat=isoformat)
    assert observed.value.__cause__ is None


@pytest.mark.parametrize("isoformat", [False, True])
@pytest.mark.parametrize("clock", ["1:02:03", "1h02m03s"])
def test_normal_clock_conversion_survives(clock, isoformat):
    assert parse(clock, default=DEFAULT, isoformat=isoformat) == datetime(2001, 2, 3, 1, 2, 3)
