"""Check public factories and native conversions with subclass targets."""
import pytest
from datetime import datetime, timedelta, timezone, tzinfo
from rstimes import Pydt
from zoneinfo import ZoneInfo

pytestmark = pytest.mark.core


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


@pytest.mark.parametrize('timestamp', [1730611800, 1730615400])
def test_instant_factory_keeps_both_repeated_occurrences(timestamp):
    zone = ZoneInfo('America/New_York')
    expected = datetime.fromtimestamp(timestamp, zone)
    result = Pydt.fromtimestamp(timestamp, zone)
    assert type(result) is Pydt
    assert (result.fold, result.timestamp(), result.tzinfo) == (expected.fold, timestamp, zone)

@pytest.mark.parametrize('factory', [
    lambda cls: cls.now(timezone.utc),
    lambda cls: cls.utcnow(),
    lambda cls: cls.fromtimestamp(0, timezone.utc),
    lambda cls: cls.utcfromtimestamp(0),
    lambda cls: cls.fromisoformat('2024-05-07T12:30:00+02:00'),
])
def test_child_factories_keep_fromdatetime_override(factory):
    marker = object()
    received = []
    class Child(Pydt):
        @classmethod
        def fromdatetime(cls, value, tz=None):
            received.append(value)
            return marker
    assert factory(Child) is marker
    assert len(received) == 1 and isinstance(received[0], datetime)


def test_custom_request_keeps_protocol_even_when_result_uses_standard_zone():
    marker = Pydt(2024, 5, 7, tzinfo=timezone.utc)
    class Custom(tzinfo):
        def utcoffset(self, value): return timezone.utc.utcoffset(value)
        def dst(self, value): return timezone.utc.dst(value)
        def fromutc(self, value): return marker
    assert Pydt.now(Custom()) is marker
    assert Pydt.fromtimestamp(0, Custom()) is marker


def test_base_standard_factories_use_builtin_conversion(monkeypatch):
    def unexpected(cls, value, tz=None):
        raise AssertionError('standard base factory must use its own conversion')
    monkeypatch.setattr(Pydt, 'fromdatetime', classmethod(unexpected))
    for result in (Pydt.now(timezone.utc), Pydt.utcnow(),
                   Pydt.fromtimestamp(0, timezone.utc), Pydt.utcfromtimestamp(0),
                   Pydt.fromisoformat('2024-05-07T12:30:00+02:00')):
        assert type(result) is Pydt
