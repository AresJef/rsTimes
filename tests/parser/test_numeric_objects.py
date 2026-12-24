"""Integer grammar, signed epoch projection and object dispatch boundaries."""
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pytest

from rstimes import parse, parse_to_epoch, parse_to_float, parse_to_integer
from rstimes.errors import _EntryNote
from rstimes_test_support.subproc import run_isolated_python

pytestmark = pytest.mark.core


@pytest.mark.parametrize("sign", ["", "+", "-"])
@pytest.mark.parametrize("width", [*range(1, 21), 38])
def test_signed_digits_cross_native_word_boundaries(sign, width):
    for digits in ("9" * width, "1".zfill(width)):
        token = sign + digits
        assert parse_to_integer(token) == int(token)
        assert parse_to_float(token) == float(token)


@pytest.mark.parametrize("reader,kind", [(parse_to_integer, "integer"), (parse_to_float, "float")])
def test_numeric_fallback_preserves_positions_and_modes(reader, kind):
    assert reader("USD -1,234,567 net", strict=False, allow_grouping=True) == -1234567
    expected = 123456789012345678 if kind == "integer" else float("123456789012345678")
    assert reader(" +000123456789012345678 units", strict=False) == expected
    for token, pos in [("-123456789x", 10), ("123²", 3), ("12界", 2), ("+12 ", 3), ("12\0", 2)]:
        with pytest.raises(ValueError) as caught:
            reader(token)
        message = str(caught.value)
        assert message.startswith(f"{reader.__name__}(): token={token!r}:")
        assert "unexpected character" in message and kind in message
        assert message.endswith(f"position {pos}")
    for invalid in (True, False, None, 1, b"1"):
        with pytest.raises(TypeError, match="must be a string"):
            reader(invalid)
    for flag in ("strict", "allow_grouping"):
        with pytest.raises(TypeError, match=flag):
            reader("1", **{flag: 1})


def test_overflow_reports_first_excess_digit():
    for number in (2**127, -(2**127) - 1):
        token = str(number)
        with pytest.raises(OverflowError) as caught:
            parse_to_integer(token)
        message = str(caught.value)
        assert message.startswith(f"parse_to_integer(): token={token!r}:")
        assert "range" in message and message.endswith(f"position {len(token) - 1}")
    with pytest.raises(OverflowError, match="range at position 0$"):
        parse_to_float("1e309")


@pytest.mark.parametrize("value", [datetime.min, datetime.max, datetime(2000, 2, 29),
                                   datetime(1969, 12, 31, 23, 59, 59, 999999)])
def test_exact_calendar_endpoints(value):
    micros = (value - datetime(1970, 1, 1)) // timedelta(microseconds=1)
    scalar = np.datetime64(micros, "us")
    assert parse(value) is value
    assert parse(scalar) == value
    assert parse_to_epoch(value, unit="us") == micros
    assert parse_to_epoch(scalar, unit="us") == micros
    assert parse_to_epoch(micros, input_unit="us", unit="ns") == micros * 1000


@pytest.mark.parametrize("seconds,detail", [
    (-62135596801, "years 1 through 9999"),
    (253402300800, "years 1 through 9999"),
    (2**63, "years 1 through 9999"),
    ((2**63 - 1) * 86400, "epoch day overflow"),
    (2**63 * 86400, "calendar range"),
])
def test_calendar_failure_does_not_limit_integer_epoch(seconds, detail):
    with pytest.raises(OverflowError) as caught:
        parse(seconds)
    message = str(caught.value)
    assert message.startswith(f"parse(): dtobj={seconds}:") and detail in message
    assert not getattr(caught.value, "__notes__", ())
    assert parse_to_epoch(seconds, unit="us") == seconds * 1_000_000


@pytest.mark.parametrize("entry", [parse, parse_to_epoch])
def test_python_integer_extraction_retains_external_note(entry):
    value = 2**200
    with pytest.raises(OverflowError) as caught:
        entry(value)
    note, = caught.value.__notes__
    assert type(note) is _EntryNote
    assert note == f"{entry.__name__}(): dtobj={value} failed"
    assert note.field == "dtobj"
    with pytest.raises(TypeError, match="boolean values"):
        entry(True)


def test_date_and_datetime_native_identity_and_fields():
    class Day(date):
        @property
        def year(self):
            raise AssertionError("read the native date")

    class Moment(datetime):
        pass

    for cls in (Day, date):
        day = cls(1970, 1, 2)
        assert parse(day, dtclass=datetime) == datetime(1970, 1, 2)
        assert type(parse(day, dtclass=Moment)) is Moment
        assert parse_to_epoch(day, unit="s") == 86400
    for year in (1, 1970, 1972, 2024):
        child = Moment(year, 1, 2, tzinfo=timezone.utc, fold=1)
        assert parse(child, dtclass=Moment) is child
        result = parse(child, dtclass=datetime)
        assert type(result) is datetime
        assert result == child and result.fold == 1 and result.tzinfo is timezone.utc
        assert parse_to_epoch(child, unit="s") == (date(year, 1, 2).toordinal() - 719163) * 86400


@pytest.mark.parametrize("unit,nanos", [
    ("Y", 365 * 86400 * 10**9), ("M", 31 * 86400 * 10**9),
    ("W", 7 * 86400 * 10**9), ("D", 86400 * 10**9), ("h", 3600 * 10**9),
    ("m", 60 * 10**9), ("s", 10**9), ("ms", 10**6), ("us", 1000), ("ns", 1),
])
def test_numpy_negative_tick_and_nat(unit, nanos):
    value = np.datetime64(-1, unit)
    assert parse(value) == datetime(1970, 1, 1) + timedelta(microseconds=-nanos // 1000)
    assert parse_to_epoch(value, unit="ns") == -nanos
    for entry in (parse, parse_to_epoch):
        with pytest.raises(ValueError, match="NaT"):
            entry(np.datetime64("NaT", unit))


def test_numpy_decode_overflow_retries_with_wide_calendar():
    value = np.datetime64(2**63 - 1, "s")
    assert parse_to_epoch(value, unit="ns") == (2**63 - 1) * 10**9
    with pytest.raises(OverflowError, match="years 1 through 9999"):
        parse(value)


def test_builtin_paths_do_not_prepare_numpy_or_retry_import_overflow():
    run_isolated_python("-c", """
import sys
from datetime import date, datetime
from rstimes import parse, parse_to_epoch, parse_to_integer, parse_to_float

# Package initialization imports NumPy. Make any new NumPy lookup observable
# while the parser's scalar type cache is still cold in this subprocess.
for name in tuple(sys.modules):
    if name == "numpy" or name.startswith("numpy."):
        del sys.modules[name]
attempts = []
failure = OverflowError("first numpy import")
class BlockNumpy:
    def find_spec(self, fullname, path, target=None):
        if fullname == "numpy":
            attempts.append(fullname)
            raise failure

sys.meta_path.insert(0, BlockNumpy())
assert "numpy" not in sys.modules
assert parse_to_integer("-123456789012345678") == -123456789012345678
assert parse_to_float("123") == 123.0
for source in (0, 0.0, date(1970, 1, 1), datetime(1970, 1, 1)):
    assert parse(source) == datetime(1970, 1, 1)
    assert parse_to_epoch(source) == 0
assert not attempts and "numpy" not in sys.modules
try:
    parse(object())
except OverflowError as error:
    assert error is failure
else:
    raise AssertionError("lost import failure")
assert attempts == ["numpy"]
""", check=True)
