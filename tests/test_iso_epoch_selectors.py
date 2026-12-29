"""ISO dates, epoch instants and per-row calendar selectors."""
import os
import random
import subprocess
import sys
import numpy as np
import pytest
import rstimes
from datetime import datetime, timedelta, timezone, tzinfo, date
from decimal import Decimal
from fractions import Fraction
from rstimes import Pydt
from rstimes.errors import ParseError

pytestmark = pytest.mark.core


class Stored(str):
    def __str__(self):
        raise AssertionError("must read stored Unicode")

    def __repr__(self):
        raise AssertionError("must preview stored Unicode")


@pytest.mark.parametrize(("text", "expected"), [
    ("20000229-01-02", "2000-02-29T01:00:00-02:00"),
    ("20000229-01-02:00", "2000-02-29T01:00:00-02:00"),
    ("2000-W09-2123", "2000-02-28T21:23:00"),
    ("2000W0921234", "2000-02-28T12:34:00"),
    ("2024-002", "2024-01-02T00:00:00"),
    ("2024002", "2024-01-02T00:00:00"),
    ("2024W01-1", "2024-01-01T00:00:00"),
    ("2024-02-29T24", "2024-03-01T00:00:00"),
    ("20240229T24Z", "2024-03-01T00:00:00+00:00"),
    ("2024-02-29T24+05:00", "2024-03-01T00:00:00+05:00"),
    ("2024-02-29T24:00", "2024-03-01T00:00:00"),
    ("2024-02-29T24:00:00", "2024-03-01T00:00:00"),
    ("2024-02-29T24:00:00.000000", "2024-03-01T00:00:00"),
    ("2024-02-29\x0012:00", "2024-02-29T12:00:00"),
    ("2024-02-29\ud80012:00", "2024-02-29T12:00:00"),
    ("1969-12-31T23:59:59.999999999Z", "1969-12-31T23:59:59.999999+00:00"),
])
def test_native_iso(text, expected):
    value = Pydt.fromisoformat(Stored(text))
    assert type(value) is Pydt and value.isoformat() == expected
    if text.endswith("Z"):
        assert value.tzinfo is timezone.utc


@pytest.mark.parametrize("text", [
    "02024-02-29", "0000-02-30", "0000-01-01", "10000-01-01", "-0001-01-01", "9999-W52-6",
    "9999-12-31T24", "0000-12-31T24:00", "2024-02-29T24.0",
    "2024-02-29T24:00.0", "2024-01-01T00:00+24",
    "9999-12-31T24:00", "2024-02-29T24:01", "2024-02-29T24:00:00.0000000001",
    "2024-01-01T00:00+24:00", "2024-01-01T00:00-24:00", "2024-01-01T00:00+01:60",
])
def test_iso_range(text):
    wide = {"0000-01-01", "10000-01-01", "9999-W52-6", "9999-12-31T24",
            "0000-12-31T24:00", "9999-12-31T24:00"}
    error = OverflowError if text in wide else ParseError
    with pytest.raises(error) as caught:
        Pydt.fromisoformat(text)
    assert type(caught.value) is error


def test_iso_offset_and_input_type():
    assert Pydt.fromisoformat("2024-01-01T00:00+00:00:00.5").utcoffset() == timedelta(milliseconds=500)
    with pytest.raises(TypeError):
        Pydt.fromisoformat(b"2024-01-01")


@pytest.mark.parametrize("factory", [Pydt.fromtimestamp, Pydt.utcfromtimestamp])
@pytest.mark.parametrize("number", [2**300, -(2**300)])
def test_timestamp_integer_capacity(factory, number):
    calls = []

    class Index:
        def __index__(self):
            calls.append(self)
            return number

    indexed = Index()
    for value in (number, indexed):
        with pytest.raises(OverflowError) as observed:
            factory(value)
        message = str(observed.value)
        assert message.startswith(f"Pydt.{factory.__name__}(): ts=")
        assert "range" in message
        assert "128 bits" not in message
    assert calls == [indexed]


@pytest.mark.parametrize("factory", [Pydt.fromtimestamp, Pydt.utcfromtimestamp])
@pytest.mark.parametrize("error_type", [OverflowError, RuntimeError])
def test_timestamp_index_callback_error(factory, error_type):
    calls = []
    failure = error_type("index callback")
    cause = LookupError("index source")

    class Index:
        def __index__(self):
            calls.append(self)
            raise failure from cause

    value = Index()
    with pytest.raises(error_type) as observed:
        factory(value)
    assert observed.value is failure and failure.__cause__ is cause
    assert calls == [value]


def test_timestamp_binary_round_trip_and_collisions():
    limit = (1 << 33) * 1_000_000
    rng = random.Random(129)
    cases = [limit - 1, limit, limit + 1, limit + 2, 2**53 - 1, 2**53]
    cases.extend(rng.randrange(limit) for _ in range(512))
    for magnitude in cases:
        for us in (magnitude, -magnitude):
            value = Pydt.frommicroseconds(us, timezone.utc)
            seconds = value.toseconds(utc=True)
            assert seconds == float(Fraction(us, 1_000_000))
            result = Pydt.utcfromtimestamp(seconds)
            assert result.tomicroseconds() == round(Fraction(seconds) * 1_000_000)
            if abs(us) <= limit:
                assert result == value
    for seconds in (1/128, 3/128, -1/128, -3/128, -0.0000001):
        assert Pydt.utcfromtimestamp(seconds).tomicroseconds() == round(Fraction(seconds) * 1_000_000)
    assert Pydt.fromseconds(-0.0000001).tomicroseconds() == -1


@pytest.mark.parametrize("factory", [Pydt.utcfromtimestamp, lambda x: Pydt.fromtimestamp(x, timezone.utc)])
def test_numeric_admission(factory):
    events = []

    class Number:
        def __float__(self):
            events.append("float")
            return 1.25

    class Both(Number):
        def __index__(self):
            events.append("index")
            return 3

    for number in (Number(), Decimal("1.25"), Fraction(5, 4)):
        with pytest.raises(TypeError):
            factory(number)
    assert factory(np.float32(1.25)).tomicroseconds() == 1_250_000
    assert factory(Both()).tomicroseconds() == 3_000_000
    assert events == ["index"]
    for value in (True, np.bool_(True), None, "1", b"1", bytearray(b"1"), memoryview(b"123.5")):
        with pytest.raises(TypeError):
            factory(value)
    with pytest.raises(ValueError):
        factory(float("nan"))
    for value in (float("inf"), -float("inf"), 2**126, 2**64, 253402300800, -62135596801):
        with pytest.raises(OverflowError):
            factory(value)


def test_timestamp_intermediate_and_callback():
    with pytest.raises(OverflowError):
        Pydt.fromtimestamp(253402300800, timezone(-timedelta(hours=1)))
    seen = []

    class Custom(tzinfo):
        def fromutc(self, value):
            return value.replace(tzinfo=timezone.utc)

    class Child(Pydt):
        @classmethod
        def fromdatetime(cls, value, tz=None):
            seen.append(value)
            return value

    assert Child.fromtimestamp(0, Custom()) == datetime(1970, 1, 1, tzinfo=timezone.utc)
    assert len(seen) == 1
    assert type(Child.utcnow()) is datetime and len(seen) == 2
    assert type(Child.fromisoformat("2024-002")) is datetime and len(seen) == 3
    now = Pydt.utcnow()
    assert type(now) is Pydt and now.tzinfo is timezone.utc


@pytest.mark.pandas
@pytest.mark.polars
def test_column_iso_and_expression_execution():
    pytest.importorskip("pandas")
    pl = pytest.importorskip("polars")
    from rstimes import Pddt, Pldt

    texts = ["2024-002", "2024002", "2024W01-1", None]
    for cls in (Pddt, Pldt):
        for text in ("2024-02-29T24", "2024-02-29T24:00"):
            with pytest.raises(ValueError):
                cls.fromisoformat([text])
    ticks = [1704153600000000, 1704153600000000, 1704067200000000]
    assert Pddt.fromisoformat(texts, unit="us").asi8.tolist() == [*ticks, -(2**63)]
    assert Pldt.fromisoformat(texts, unit="us").to_physical().to_list() == [*ticks, None]
    frame = pl.DataFrame({"stamp": texts})
    parsed = pl.col("stamp").pldt.fromisoformat(unit="us")
    for expr, dtype, expected in (
        (parsed, pl.Datetime("us"), [*ticks, None]),
        (parsed.pldt.is_month("January"), pl.Boolean, [True, True, True, False]),
    ):
        lazy = frame.lazy().select(expr)
        assert lazy.collect_schema()["stamp"] == dtype
        for result in (frame.select(expr), lazy.collect(), lazy.collect(engine="streaming")):
            assert result.columns == ["stamp"] and result["stamp"].dtype == dtype
            assert result["stamp"].to_physical().to_list() == expected


@pytest.mark.pandas
@pytest.mark.polars
def test_stored_selector_preview_and_position():
    pytest.importorskip("pandas")
    pl = pytest.importorskip("polars")
    from rstimes import Pddt, Pldt

    bad = Stored("bad\ud800")
    owners = [Pydt(2024, 1, 1), Pddt([0, 1]), Pldt([0, 1]).pldt, Pldt([], unit="us").pldt,
              pl.col("stamp").pldt]
    for owner in owners:
        for method, name in (("is_month", "month"), ("is_weekday", "weekday"),
                             ("to_year", "month"), ("to_weekday", "weekday")):
            args = (0, bad) if method.startswith("to_") else (bad,)
            with pytest.raises(ValueError) as caught:
                getattr(owner, method)(*args)
            assert not isinstance(caught.value, UnicodeEncodeError)
            assert name in str(caught.value) and "\\ud800" in str(caught.value)
    for owner in (owners[2], owners[-1]):
        for names in (["January", bad], np.array(["January", "bad\ud800"], dtype="U7")):
            with pytest.raises(ValueError) as caught:
                owner.is_month(names)
            assert not isinstance(caught.value, UnicodeEncodeError)
            assert "month[1]" in str(caught.value) and "\\ud800" in str(caught.value)


def test_regional_subclass_and_local_fold(monkeypatch):
    from zoneinfo import ZoneInfo
    import rstimes.pydt as module

    calls = []

    class Region(ZoneInfo):
        def fromutc(self, value):
            calls.append("fromutc")
            return super().fromutc(value)

    class Child(Pydt):
        @classmethod
        def fromdatetime(cls, value, tz=None):
            calls.append("fromdatetime")
            return value

    zone = Region("America/New_York")
    value = Child.fromtimestamp(1730615400, zone)
    assert value.fold == 1 and value.tzinfo is zone
    assert calls == ["fromutc", "fromdatetime"]
    local = ZoneInfo("America/New_York")
    monkeypatch.setattr(module, "_local_timezone", lambda: local)
    value = Pydt.fromtimestamp(1730615400)
    assert value == datetime(2024, 11, 3, 1, 30) and value.fold == 1


@pytest.mark.polars
def test_selector_iteration_failure_is_original():
    pytest.importorskip("polars")
    from rstimes import Pldt

    error = LookupError("iterator failed")

    class Names:
        def __iter__(self):
            yield "January"
            raise error

    with pytest.raises(LookupError) as caught:
        Pldt([0, 1]).is_month(Names())
    assert caught.value is error
    assert "month[1]" in " ".join(error.__notes__)


@pytest.mark.pandas
@pytest.mark.polars
@pytest.mark.parametrize("initial", ["UTC", "rsTimes/AbsentLocal"])
def test_invalid_timestamp_does_not_choose_local_zone(initial):
    pytest.importorskip("pandas")
    pytest.importorskip("polars")
    result = subprocess.run(
        [sys.executable, "-I", "-B", __file__],
        env={**os.environ, "TZ": initial}, capture_output=True, text=True, encoding="utf-8", timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def _check_first_local_use():
    from rstimes import Pddt, Pldt, _native
    import rstimes.pydt as module

    calls = []
    resolve = module._local_timezone

    def traced_local():
        calls.append("local")
        return resolve()

    module._local_timezone = traced_local
    failure = LookupError("numeric callback")

    class BadIndex:
        def __index__(self):
            calls.append("index")
            raise failure

    class BadFloat:
        def __float__(self):
            calls.append("float")
            raise failure

    assert _native._local_timezone_identity() is None
    for value, expected in (
        (True, TypeError), (np.bool_(True), TypeError), (None, TypeError),
        ("bad", TypeError), (b"1", TypeError), (bytearray(b"1"), TypeError),
        (memoryview(b"123.5"), TypeError), (float("nan"), ValueError),
        (float("inf"), OverflowError), (-float("inf"), OverflowError),
        (253402300800, OverflowError), (-62135596801, OverflowError),
        (253402300800.0, OverflowError), (-62135596801.0, OverflowError),
        (2**126, OverflowError), (1e300, OverflowError),
    ):
        with pytest.raises(expected):
            Pydt.fromtimestamp(value)
        assert _native._local_timezone_identity() is None
    assert not calls
    with pytest.raises(LookupError) as caught:
        Pydt.fromtimestamp(BadIndex())
    assert caught.value is failure
    assert _native._local_timezone_identity() is None
    with pytest.raises(TypeError):
        Pydt.fromtimestamp(BadFloat())
    assert _native._local_timezone_identity() is None
    assert calls == ["index"]

    if os.environ["TZ"] == "rsTimes/AbsentLocal":
        with pytest.raises(ValueError, match="Pydt.fromtimestamp.*AbsentLocal") as missing:
            Pydt.fromtimestamp(0)
        assert type(missing.value) is ValueError
        assert calls.pop() == "local"
        assert _native._local_timezone_identity() is None

    os.environ["TZ"] = "Asia/Shanghai"
    wall = datetime(1970, 1, 1)
    assert Pddt([wall], unit="us").timestamp().tolist() == [-28800.0]
    assert Pldt([wall], unit="us").timestamp().to_list() == [-28800.0]
    assert _native._local_timezone_identity() == "Asia/Shanghai"

    class Epoch:
        def __index__(self):
            calls.append("epoch")
            return 0

    assert Pydt.fromtimestamp(Epoch()) == datetime(1970, 1, 1, 8)
    assert calls == ["index", "epoch", "local"]


def _constructor(name):
    pytest.importorskip("pandas" if name == "Pddt" else "polars")
    return getattr(rstimes, name)


@pytest.mark.parametrize("name", [
    pytest.param("Pddt", marks=pytest.mark.pandas),
    pytest.param("Pldt", marks=pytest.mark.polars),
])
@pytest.mark.parametrize("unit", ["ms", "us", "ns"])
def test_long_year_matches_standard_datetime_for_every_cycle_position(name, unit):
    years = range(1800, 2200)
    source = np.array([f"{year:04d}-06-01" for year in years] + ["NaT"],
                      dtype=f"datetime64[{unit}]")
    expected = [date(year, 12, 28).isocalendar().week == 53 for year in years] + [False]

    result = _constructor(name)(source).is_long_year()

    assert list(result) == expected


@pytest.mark.parametrize("name", [
    pytest.param("Pddt", marks=pytest.mark.pandas),
    pytest.param("Pldt", marks=pytest.mark.polars),
])
def test_long_year_preserves_zero_negative_and_wide_years(name):
    years = [-400, -396, 0, 4, 10000, 10004, 1_000_000, 1_000_004]
    source = np.array([f"{year:04d}-06-01" for year in years], dtype="datetime64[ms]")
    expected = [date(2000 + year % 400, 12, 28).isocalendar().week == 53 for year in years]

    result = _constructor(name)(source).is_long_year()

    assert list(result) == expected


@pytest.mark.parametrize("name", [
    pytest.param("Pddt", marks=pytest.mark.pandas),
    pytest.param("Pldt", marks=pytest.mark.polars),
])
def test_same_day_query_cache_does_not_replace_row_specific_targets(name):
    source = np.array(["2024-06-01T01:00", "2024-06-01T02:00", "2024-06-01T03:00"],
                      dtype="datetime64[us]")
    result = _constructor(name)(source).is_year([2024, 2023, 2024])
    assert list(result) == [True, False, True]


@pytest.mark.parametrize("name", [
    pytest.param("Pddt", marks=pytest.mark.pandas),
    pytest.param("Pldt", marks=pytest.mark.polars),
])
def test_formatted_day_cache_distinguishes_iso_year_week_and_day_of_year(name):
    source = np.array(["2021-01-01", "2020-12-31", "2021-01-04"], dtype="datetime64[us]")
    result = _constructor(name)(source).strftime("%Y %j %V %G %j")
    assert list(result) == ["2021 001 53 2020 001", "2020 366 53 2020 366",
                            "2021 004 01 2021 004"]


def test_scalar_format_uses_the_same_query_identity_guard():
    from rstimes import Pydt

    assert Pydt(2021, 1, 1).strftime("%Y %j %V %G %j") == "2021 001 53 2020 001"


if __name__ == "__main__":
    _check_first_local_use()
