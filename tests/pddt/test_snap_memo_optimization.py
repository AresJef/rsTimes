"""A local Snap memo cannot leak dates or suppress dynamic protocols."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import numpy as np
import pytest

from rstimes import Pddt

pytestmark = pytest.mark.pandas


@pytest.mark.parametrize("region", ["America/New_York", "Australia/Lord_Howe", "Pacific/Apia"])
@pytest.mark.parametrize("period", ["h", "D", "Monday", "M", "April"])
def test_snap_batch_cache_matches_independent_single_rows(region, period):
    days = ["2024-11-03T05:45", "2024-11-03T06:15", "2024-03-10T07:15",
            "2011-12-30T20:00", "2024-10-05T15:45", "2024-11-03T05:45"]
    values = np.array(days + ["NaT"], dtype="datetime64[us]")
    x = Pddt(values, tz="UTC").tz_convert(ZoneInfo(region))
    expected = [x[i:i+1].snap(period).asi8[0] for i in range(len(x))]
    assert x.snap(period).asi8.tolist() == expected
    assert x[::-1].snap(period).asi8.tolist() == list(reversed(expected))


def test_snap_zoneinfo_subclass_preserves_dynamic_offset_calls():
    calls = []

    class Dynamic(ZoneInfo):
        def utcoffset(self, value):
            calls.append(None if value is None else (value.year, value.month, value.day, value.fold))
            return super().utcoffset(value)

    zone = Dynamic("America/New_York")
    x = Pddt([datetime(2024, 5, 7, 12, tzinfo=zone)] * 3)
    calls.clear()
    result = x.snap("Monday")
    probes = [v for v in calls if v is not None and v[:3] == (2024, 5, 6)]
    assert len(probes) >= 6
    assert result.day.tolist() == [6, 6, 6]


def test_snap_across_apia_missing_date_preserves_both_search_directions():
    # The clocks jumped from Dec 29 23:59:59 to Dec 31 00:00 at 10:00 UTC.
    values = np.array(["2011-12-30T09:40", "2011-12-30T10:20"] * 2, dtype="datetime64[us]")
    source = Pddt(values, tz="UTC").tz_convert(ZoneInfo("Pacific/Apia"))
    expected = np.datetime64("2011-12-30T10:00", "us").astype("i8")
    for rows in (source, source[::-1]):
        assert rows.snap("h").asi8.tolist() == [expected] * len(rows)


@pytest.mark.parametrize("minute", [0, 13])
def test_snap_dynamic_probe_order_and_second_row_failure(minute):
    events = []
    failure = RuntimeError("second row fromutc")

    class Dynamic(ZoneInfo):
        def fromutc(self, value):
            event = ("fromutc", value.hour, value.minute)
            events.append(event)
            if event == ("fromutc", 18, minute) and len(events) > len(first_row):
                raise failure
            return super().fromutc(value)

        def utcoffset(self, value):
            if value is not None:
                events.append(("offset", value.hour, value.minute, value.fold))
            return super().utcoffset(value)

    def boundary_events(hour):
        probe = [("offset", hour, 0, 0), ("offset", hour, 0, 1),
                 ("fromutc", hour + 5, 0), ("fromutc", hour + 5, 0)]
        projection = [("fromutc", hour + 5, 0), ("offset", hour, 0, 0)]
        return probe + projection + (probe if minute else [])

    first_row = [("fromutc", 17, minute), ("offset", 12, minute, 0)]
    first_row.extend(boundary_events(12))
    if minute:
        first_row.extend(boundary_events(13))
    source = Pddt([datetime(2024, 1, 1, hour, minute, tzinfo=timezone.utc)
                   for hour in (17, 18)]).tz_convert(Dynamic("America/New_York"))
    events.clear()
    with pytest.raises(RuntimeError) as raised:
        source.snap("h")
    assert raised.value is failure
    assert events == first_row + [("fromutc", 18, minute)]
