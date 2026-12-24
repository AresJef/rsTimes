"""Homogeneous tick decoding retains units, missing values and late errors."""
import numpy as np
import pandas as pd
import pytest
from datetime import timedelta, tzinfo, datetime
from rstimes import Pddt, Pydt
from zoneinfo import ZoneInfo

pytestmark = pytest.mark.pandas


@pytest.mark.parametrize("unit", ["s", "ms", "us", "ns"])
@pytest.mark.parametrize("key", [None, "UTC", "America/New_York"])
def test_native_unit_conversion_and_localization_preserve_sliced_input(unit, key):
    data = (np.datetime64("2024-05-07T01:02:03", "s")
            + np.arange(8) * np.timedelta64(137, "s")).astype(f"datetime64[{unit}]")
    data[4] = np.datetime64("NaT", unit)
    source = data[::2]
    saved = data.copy()
    selected = "ns" if unit != "ns" else "us"
    zone = None if key is None else ZoneInfo(key)
    expected = pd.DatetimeIndex(source)
    if zone is not None:
        expected = expected.tz_localize(zone)
    expected = expected.as_unit(selected)
    result = Pddt(source, unit=selected, tz=zone, name="source")
    assert result.asi8.tolist() == expected.asi8.tolist()
    assert result.unit == selected and result.name == "source"
    assert str(result.tz) == str(expected.tz)
    assert data.view("i8").tolist() == saved.view("i8").tolist()


def test_later_timezone_error_precedes_first_row_precision_failure():
    marker = RuntimeError("second local date failed")

    class Zone(tzinfo):
        def utcoffset(self, value):
            if value is not None and value.day == 8:
                raise marker
            return timedelta(0)

        def dst(self, value):
            return timedelta(0)

        def tzname(self, value):
            return "DYNAMIC"

    source = np.array(["2024-05-07T00:00:00.000000001", "2024-05-08"],
                      dtype="datetime64[ns]")
    saved = source.view("i8").tolist()
    with pytest.raises(RuntimeError) as error:
        Pddt(source, unit="us", tz=Zone())
    assert error.value is marker
    assert source.view("i8").tolist() == saved


@pytest.mark.parametrize("unit", ["s", "ns"])
@pytest.mark.parametrize("method,targets", [
    ("is_year", [2024, 2025, 2024, 2024, 2024]),
    ("is_month", [5, 6, 5, 5, 5]),
    ("is_weekday", [1, 2, 1, 2, 1]),
    ("is_day", [7, 8, 7, 8, 7]),
])
def test_shared_wall_day_keeps_independent_row_targets(unit, method, targets):
    values = Pddt(["2024-05-07 00:00", "2024-05-07 23:59", None,
                   "2024-05-08", "2024-05-07"], unit=unit)
    assert getattr(values, method)(targets).tolist() == [True, False, False, True, True]


@pytest.mark.parametrize("method", ["isoyear", "isocalendar", "days_in_year"])
def test_queries_keep_each_valid_rows_dynamic_timezone_callback(method):
    class CountingZero(tzinfo):
        def __init__(self):
            self.calls = 0

        def utcoffset(self, value):
            return timedelta(0)

        def dst(self, value):
            return timedelta(0)

        def tzname(self, value):
            return "zero"

        def fromutc(self, value):
            self.calls += 1
            return value

    zone = CountingZero()
    values = Pddt(["2024-05-07 00:00", "2024-05-07 01:00", None,
                   "2024-05-08", "2024-05-07"], tz="UTC").tz_convert(zone)
    zone.calls = 0
    getattr(values, method)()
    assert zone.calls == 4


def test_local_year_and_iso_apply_offset_before_flooring():
    from datetime import timezone

    values = Pddt([-1], unit="ms", tz="UTC").tz_convert("Etc/GMT-8")
    assert values.year.tolist() == [1970]
    assert values.isocalendar().iloc[0].tolist() == [1970, 1, 4]

    # One microsecond west of UTC crosses midnight on a millisecond grid.
    west = timezone(-timedelta(microseconds=1))
    values = Pddt([0], unit="ms", tz="UTC").tz_convert(west)
    assert values.year.tolist() == [1969]
    assert values.isocalendar().iloc[0].tolist() == [1970, 1, 3]


class IsoText(str):
    """A passive real str subclass, read by native storage."""


@pytest.mark.parametrize("separator", ["T", "x", "🕒", "\0", "\ud800", "\udfff"])
@pytest.mark.parametrize("factory", [str, IsoText, np.str_])
@pytest.mark.parametrize("scalar", [False, True])
def test_iso_factory_single_codepoint_matches_mature_datetime(separator, factory, scalar):
    text = "2024-01-02" + separator + "12:30:01.123456"
    expected = datetime.fromisoformat(text)
    span = expected - datetime(1970, 1, 1)
    ticks = (span.days * 86400 + span.seconds) * 1_000_000 + span.microseconds
    value = factory(text)
    result = Pddt.fromisoformat(value, size=1) if scalar else Pddt.fromisoformat([value])
    assert result.unit == "us" and result.asi8.tolist() == [ticks]
    assert Pydt.fromisoformat(text) == expected


@pytest.mark.parametrize("text", ["2024-01-02\ud800\udfff12:30", "2024-01-02\ud80012:30tail",
                                 "2024-02-30\ud80012:30", "2024-01-02\ud80024:00"])
def test_iso_codepoint_admission_does_not_relax_complete_grammar(text):
    with pytest.raises(ValueError):
        Pddt.fromisoformat([text])
