"""Check the native factory branches independently of Python dispatch."""
from datetime import datetime, timedelta, timezone

import pytest

from rstimes import Pydt, _native


class Child(Pydt):
    pass


@pytest.mark.parametrize("target_class", [Pydt, Child])
def test_fixed_conversion_constructs_requested_class(target_class):
    source = datetime(2024, 1, 1, 23, 45, tzinfo=timezone.utc)
    zone = timezone(timedelta(hours=5, minutes=30))
    result = _native._pydt_convert(source, zone, output_class=target_class)
    assert type(result) is target_class
    assert result.tzinfo is zone
    assert result.isoformat() == "2024-01-02T05:15:00+05:30"


@pytest.mark.parametrize("target_class", [Pydt, Child])
def test_seconds_object_fallback_applies_explicit_zone_to_wall_clock(target_class):
    source = datetime(2024, 6, 1, 8, 15, tzinfo=timezone.utc)
    zone = timezone(timedelta(hours=-4))
    result = _native._pydt_from_seconds(target_class, source, zone)
    assert type(result) is target_class
    assert result.tzinfo is zone
    assert result.isoformat() == "2024-06-01T08:15:00-04:00"
    unchanged = _native._pydt_from_seconds(target_class, source, None)
    assert unchanged.tzinfo is timezone.utc
    assert unchanged == source
