"""Check public factories and native conversions with subclass targets."""
from datetime import datetime, timedelta, timezone

import pytest

from rstimes import Pydt


class Child(Pydt):
    pass


@pytest.mark.parametrize("target_class", [Pydt, Child])
def test_fixed_conversion_constructs_requested_class(target_class):
    source = datetime(2024, 1, 1, 23, 45, tzinfo=timezone.utc)
    zone = timezone(timedelta(hours=5, minutes=30))
    result = target_class.fromdatetime(source).tz_convert(zone)
    assert type(result) is target_class
    assert result.tzinfo is zone
    assert result.isoformat() == "2024-01-02T05:15:00+05:30"


@pytest.mark.parametrize("target_class", [Pydt, Child])
def test_seconds_and_datetime_apply_explicit_zone_to_wall_clock(target_class):
    source = datetime(2024, 6, 1, 8, 15, tzinfo=timezone.utc)
    zone = timezone(timedelta(hours=-4))
    with pytest.raises(TypeError):
        target_class.fromseconds(source, zone)
    seconds = int(source.timestamp())
    naive = target_class.fromseconds(seconds)
    assert type(naive) is target_class and naive.tzinfo is None
    assert naive == source.replace(tzinfo=None)
    result = target_class.fromseconds(seconds, zone)
    assert type(result) is target_class
    assert result.tzinfo is zone
    assert result.isoformat() == "2024-06-01T08:15:00-04:00"
    replaced = target_class.fromdatetime(source, zone)
    assert type(replaced) is target_class and replaced.tzinfo is zone
    assert replaced.isoformat() == result.isoformat()
    unchanged = target_class.fromdatetime(source)
    assert type(unchanged) is target_class
    assert unchanged.tzinfo is timezone.utc
    assert unchanged == source
