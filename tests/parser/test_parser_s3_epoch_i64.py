"""Epoch conversion across the signed microsecond boundary."""
from datetime import datetime, timedelta

import numpy as np
import pytest

from rstimes import parse


@pytest.mark.parametrize("seconds", [
    -9_223_372_036_855, -9_223_372_036_854, -1, 0,
    9_223_372_036_854, 9_223_372_036_855, 2**63,
])
def test_custom_epoch_fields_across_i64_microseconds(seconds):
    # Gregorian dates repeat every 400 years. Keep the oracle inside datetime.
    cycles, offset = divmod(seconds, 146097 * 86400)
    date = datetime(1970, 1, 1) + timedelta(seconds=offset)
    expected = (date.year + cycles * 400, date.month, date.day,
                date.hour, date.minute, date.second, 0)
    calls = []

    def capture(**fields):
        calls.append(tuple(fields[key] for key in
                           ("year", "month", "day", "hour", "minute", "second", "microsecond")))

    assert parse(seconds, dtclass=capture) is None
    assert parse(float(seconds), dtclass=capture) is None
    assert calls == [expected, expected]


@pytest.mark.parametrize("micros", [-1, -86400000001, -86400000000, 86400000001])
def test_negative_and_adjacent_microsecond_days(micros):
    expected = datetime(1970, 1, 1) + timedelta(microseconds=micros)
    assert parse(np.datetime64(micros, "us")) == expected
