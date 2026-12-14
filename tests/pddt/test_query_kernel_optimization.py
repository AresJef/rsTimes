"""Public query contracts for per-row targets and live timezone conversion."""
from datetime import timedelta, tzinfo

import pytest

from rstimes import Pddt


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
