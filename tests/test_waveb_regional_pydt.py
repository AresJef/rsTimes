"""Regional period behavior across scalar, pandas and Polars execution."""
from datetime import datetime, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo

import pytest

from rstimes import Pydt, _native
from rstimes._core.localization import _UTC_ALIASES, fixed_offset_to_iana, named_timezone


def test_havana_midnight_only_clock_snap_expands_both_occurrences():
    first = datetime(2024, 11, 3, 4, tzinfo=timezone.utc)
    second = first + timedelta(hours=1)
    pydt = Pydt(2024, 11, 3, tzinfo="America/Havana", fold=1)
    assert not pydt.is_start_of("D")
    assert pydt.to_start_of("D").astimezone(timezone.utc) == first
    assert pydt.snap("D").astimezone(timezone.utc) == first
    assert pydt.snap("h").astimezone(timezone.utc) == second


@pytest.mark.parametrize("backend", ["pandas", "polars"])
def test_havana_column_and_lazy_snap_share_the_actual_day_boundary(backend):
    first = 1_730_606_400_000_000
    second = first + 3_600_000_000
    local = datetime(2024, 11, 3, tzinfo=ZoneInfo("America/Havana"), fold=1)
    if backend == "pandas":
        pytest.importorskip("pandas")
        from rstimes import Pddt

        value = Pddt([local], unit="us")
        assert value.is_start_of("D").tolist() == [False]
        assert value.to_start_of("D").asi8.tolist() == [first]
        assert value.snap("D").asi8.tolist() == [first]
        assert value.snap("h").asi8.tolist() == [second]
    else:
        pl = pytest.importorskip("polars")
        from rstimes import Pldt

        value = Pldt([local], unit="us", name="time")
        assert value.is_start_of("D").to_list() == [False]
        assert value.to_start_of("D").to_physical().to_list() == [first]
        assert value.snap("D").to_physical().to_list() == [first]
        assert value.snap("h").to_physical().to_list() == [second]
        frame = pl.DataFrame({"time": value})
        lazy = frame.lazy().select(pl.col("time").pldt.snap("D"))
        assert lazy.collect_schema()["time"] == value.dtype
        for result in (lazy.collect(), frame.select(pl.col("time").pldt.snap("D"))):
            assert result["time"].to_physical().to_list() == [first]


def test_utc_aliases_and_fixed_zone_names_agree_with_native_rules():
    pytest.importorskip("polars")
    from rstimes._pldt.tz import prepare_timezone

    assert len(_UTC_ALIASES) == 17
    for alias in _UTC_ALIASES:
        assert named_timezone(alias.upper()) is timezone.utc
        assert prepare_timezone(alias.upper()).key == "UTC"
        assert _native._pldt_named_zone_context(alias.upper()).fixed_seconds == 0
    for hour in range(-23, 24):
        tz = timezone(timedelta(hours=hour))
        name = fixed_offset_to_iana(hour * 3_600_000_000)
        if -12 <= hour <= 14:
            assert name is not None
            assert prepare_timezone(tz).key == name
            assert _native._pldt_named_zone_context(name).fixed_seconds == hour * 3600
        else:
            assert name is None
            with pytest.raises(ValueError, match="fixed offset"):
                prepare_timezone(tz)
    for invalid in ("Etc/GMT+13", "Etc/GMT+15", "Etc/GMT-15"):
        with pytest.raises(ValueError):
            prepare_timezone(invalid)
        with pytest.raises(ValueError):
            _native._pldt_named_zone_context(invalid)


def test_retired_diagnostic_exports_are_absent():
    for name in ("_pydt_lookup", "_pldt_zone_probe", "_pldt_native_zone_rules"):
        assert not hasattr(_native, name)


def test_scalar_regional_boundary_at_year_one_preserves_wall_capacity():
    zone = ZoneInfo("Asia/Shanghai")
    value = Pydt(1, 1, 1, 2, tzinfo=zone)
    expected = datetime(1, 1, 1)
    assert value.to_start_of("D").replace(tzinfo=None) == expected
    assert value.snap("D").replace(tzinfo=None) == expected
    assert value.floor("D").replace(tzinfo=None) == expected


@pytest.mark.parametrize("fold", [0, 1])
@pytest.mark.parametrize("fail_selected", [False, True])
def test_scalar_clock_boundary_validates_only_the_selected_fold(fold, fail_selected):
    events = []
    error = LookupError("guarded UTC occurrence")
    chosen = 5 + fold

    class GuardedZone(ZoneInfo):
        armed = False

        def utcoffset(self, value):
            events.append(("offset", value.hour, value.minute, value.fold))
            return super().utcoffset(value)

        def fromutc(self, value):
            events.append(("fromutc", value.hour, value.minute))
            if self.armed and value.hour == (chosen if fail_selected else 11 - chosen):
                raise error
            return super().fromutc(value)

    zone = GuardedZone.no_cache("America/New_York")
    source = Pydt(2024, 11, 3, 1, 30, tzinfo=zone, fold=fold)
    zone.armed = True
    events.clear()
    if fail_selected:
        with pytest.raises(LookupError) as caught:
            source.to_start_of("h")
        assert caught.value is error
    else:
        result = source.to_start_of("h")
        assert (result.hour, result.minute, result.fold) == (1, 0, fold)
        assert result.tzinfo is zone
    assert events == [
        ("offset", 1, 0, 0),
        ("offset", 1, 0, 1),
        ("offset", 1, 30, fold),
        ("fromutc", chosen, 0),
    ]


def test_scalar_calendar_boundary_does_not_read_unneeded_source_offset():
    events = []
    offset = timedelta(hours=2)
    error = LookupError("source offset is unavailable")

    class MidnightZone(tzinfo):
        def utcoffset(self, value):
            events.append(("offset", value.hour, value.minute, value.fold))
            if (value.hour, value.minute) == (12, 24):
                raise error
            return offset

        def fromutc(self, value):
            events.append(("fromutc", value.day, value.hour))
            return value + offset

    zone = MidnightZone()
    source = Pydt(2024, 1, 15, 12, 24, tzinfo=zone)
    result = source.to_start_of("D")
    assert result.tzinfo is zone
    assert (result.day, result.hour, result.minute, result.fold) == (15, 0, 0, 0)
    assert events == [("offset", 0, 0, 0), ("offset", 0, 0, 1), ("fromutc", 14, 22)]
    with pytest.raises(LookupError) as caught:
        source.utcoffset()
    assert caught.value is error


def test_scalar_calendar_boundary_roundtrips_equal_utc_candidates_once():
    calls = []
    offset = timedelta(hours=2)
    error = LookupError("duplicate round trip")

    class UniqueRoundtrip(tzinfo):
        def utcoffset(self, value):
            return offset

        def fromutc(self, value):
            stamp = (value.day, value.hour, value.minute, value.fold)
            if stamp in calls:
                raise error
            calls.append(stamp)
            return value + offset

    zone = UniqueRoundtrip()
    source = Pydt(2024, 1, 15, 12, 24, tzinfo=zone)
    result = source.to_start_of("D")
    assert result.tzinfo is zone
    assert (result.day, result.hour, result.minute, result.fold) == (15, 0, 0, 0)
    assert calls == [(14, 22, 0, 0)]


@pytest.mark.parametrize("method", ["to_start_of", "snap"])
def test_scalar_offset_free_boundary_keeps_the_input_fold(method):
    class AfternoonOffset(tzinfo):
        def utcoffset(self, value):
            return timedelta(hours=2) if value.hour >= 12 else None

    zone = AfternoonOffset()
    source = Pydt(2024, 1, 15, 12, 24, tzinfo=zone, fold=1)
    result = getattr(source, method)("D")
    assert result.tzinfo is zone
    assert (result.day, result.hour, result.fold) == (15, 0, 1)


@pytest.mark.parametrize("unit", ["d", "ns"])
def test_scalar_diff_invalid_unit_lists_only_supported_units(unit):
    with pytest.raises(ValueError, match="unit must be Y, Q, M, W, D, h, m, min, s, ms or us"):
        Pydt(2024, 1, 15).diff(Pydt(2024, 1, 1), unit)


@pytest.mark.parametrize("fold", [0, 1])
def test_dublin_clock_boundary_preserves_the_actual_occurrence(fold):
    source = Pydt(2024, 10, 27, 1, 30, tzinfo="Europe/Dublin", fold=fold)
    expected = datetime(2024, 10, 27, fold, tzinfo=timezone.utc)
    assert source.to_start_of("h").astimezone(timezone.utc) == expected
    assert source.to_end_of("h").astimezone(timezone.utc) == expected + timedelta(hours=1, microseconds=-1)
    assert source.floor("h").astimezone(timezone.utc) == expected
