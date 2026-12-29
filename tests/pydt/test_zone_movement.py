"""Shared timezone ownership, callback order and scalar calendar regressions."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path
import subprocess
import sys
from textwrap import dedent
from threading import Barrier
from zoneinfo import ZoneInfo

import pytest
from rstimes_test_support.subproc import run_isolated_python

from rstimes import Pydt, _native

pytestmark = pytest.mark.core


def test_host_zone_has_no_scalar_dependency():
    source = Path(__file__).resolve().parents[2] / "rust" / "host_zone.rs"
    assert "pydt" not in source.read_text(encoding="utf-8").lower()


@pytest.mark.parametrize("alias", ["UTC", "Etc/UTC"])
def test_first_import_without_tzdata(alias):
    result = run_isolated_python("-c", dedent("""
        import sys
        import zoneinfo
        import importlib
        for name in tuple(sys.modules):
            if name == "tzdata" or name.startswith("tzdata."):
                del sys.modules[name]
        sys.modules["tzdata"] = None
        zoneinfo.reset_tzpath(())
        importlib.invalidate_caches()
        zoneinfo.ZoneInfo.clear_cache()
        assert not any(name.startswith("tzdata.") for name in sys.modules)
        for name in ("UTC", "America/New_York"):
            try:
                zoneinfo.ZoneInfo.no_cache(name)
            except zoneinfo.ZoneInfoNotFoundError:
                pass
            else:
                raise AssertionError(name)
        assert "rstimes" not in sys.modules
        from datetime import UTC
        from rstimes import Pydt
        assert Pydt(2024, 2, 28).to_day(1).day == 29
        assert Pydt(2024, 1, 1, tzinfo=UTC).tz_convert(None).tzinfo is None
        assert "rstimes.pldt" not in sys.modules
        import os
        from rstimes import _native
        from rstimes._core.localization import local_timezone

        os.environ["TZ"] = ":" + "x" * 10000
        try:
            local_timezone()
        except ValueError as error:
            assert len(str(error)) < 1000 and error.__cause__ is None
        else:
            raise AssertionError("oversized local timezone accepted")
        assert _native._local_timezone_identity() is None
        os.environ["TZ"] = ":" + sys.argv[1]
        try:
            zoneinfo.ZoneInfo.no_cache(sys.argv[1])
        except zoneinfo.ZoneInfoNotFoundError:
            pass
        else:
            raise AssertionError(sys.argv[1])
        assert local_timezone() is UTC
        assert _native._local_timezone_identity() == sys.argv[1]
    """), alias, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr


def test_fromutc_descriptor_cache_allows_finite_reentry():
    # The first descriptor lookup reenters conversion. The nested lookup can
    # finish publishing the descriptor before the outer call returns.
    subprocess.run(
        [sys.executable, "-I", "-B", "-c", dedent("""
            from datetime import UTC
            import zoneinfo
            calls = []
            class Meta(type):
                def __getattribute__(cls, name):
                    if name == "fromutc" and ready:
                        calls.append(name)
                        if len(calls) == 1:
                            assert source.tz_convert(target).hour == 7
                    return super().__getattribute__(name)

            ready = False
            class Region(zoneinfo.ZoneInfo, metaclass=Meta):
                pass

            zoneinfo.ZoneInfo = Region
            from rstimes import Pydt
            target = Region("America/New_York")
            source = Pydt(2024, 1, 1, 12, tzinfo=UTC)
            ready = True
            assert source.tz_convert(target).hour == 7
            assert len(calls) == 2
            assert source.tz_convert(target).hour == 7
            assert len(calls) == 2
        """)],
        check=True,
        timeout=30,
    )


@pytest.mark.parametrize("fold", [0, 1])
def test_regional_fold_and_gap(fold):
    zone = ZoneInfo("America/New_York")
    source = Pydt(2024, 11, 3, 5 + fold, 30, tzinfo=UTC)
    local = source.tz_convert(zone)
    assert (local.hour, local.minute, local.fold) == (1, 30, fold)
    assert local.utcoffset() == timedelta(hours=-4 - fold)
    assert local.tz_convert(UTC) == source
    assert local.to_start_of("h").fold == fold
    with pytest.raises(ValueError, match="does not exist"):
        Pydt(2024, 3, 10, 2, 30, tzinfo=zone, fold=fold)
    shifted = Pydt(2024, 3, 9, 2, 30, tzinfo=zone).to_day(1)
    assert (shifted.day, shifted.hour, shifted.minute) == (10, 3, 30)


@pytest.mark.parametrize("year, month, day, hour, key", [
    (1, 1, 1, 0, "Etc/GMT+1"),
    (9999, 12, 31, 23, "Etc/GMT-1"),
])
def test_fromutc_range_error_and_retry(year, month, day, hour, key):
    source = Pydt(year, month, day, hour, tzinfo=UTC)
    zone = ZoneInfo(key)
    with pytest.raises(OverflowError):
        source.tz_convert(zone)
    assert source.replace(hour=12).tz_convert(zone).year == year


def test_equal_to_utc_is_not_the_utc_singleton():
    class Pretender(tzinfo):
        def __eq__(self, other):
            return other is UTC

        def utcoffset(self, dt):
            return timedelta(hours=2)

        def dst(self, dt):
            return timedelta(0)

    zone = Pretender()
    assert zone == UTC
    value = datetime.__new__(Pydt, 2024, 1, 1, 12, tzinfo=zone, fold=1)
    result = value.tz_convert(None)
    assert (result.hour, result.fold, result.tzinfo) == (10, 0, None)
    assert value.replace(tzinfo=UTC, fold=1).tz_convert(None).fold == 1


def test_stored_zone_outlives_the_datetime():
    class Zone(tzinfo):
        def utcoffset(self, dt):
            return timedelta(hours=3)

    stored = _native._pydt_stored_timezone(
        datetime.__new__(Pydt, 2024, 1, 1, tzinfo=Zone())
    )
    assert isinstance(stored, Zone)
    assert stored.utcoffset(None) == timedelta(hours=3)


def test_zoneinfo_subclass_keeps_live_fromutc():
    failure = RuntimeError("fromutc callback")

    class Region(ZoneInfo):
        def fromutc(self, dt):
            raise failure

    source = Pydt(2024, 1, 1, tzinfo=UTC)
    with pytest.raises(RuntimeError) as caught:
        source.tz_convert(Region("America/New_York"))
    assert caught.value is failure


def test_timezone_protocol_order_and_exception_identity():
    failure = RuntimeError("source offset")
    failure.add_note("original")

    class Broken(tzinfo):
        def utcoffset(self, dt):
            raise failure

    value = datetime.__new__(Pydt, 2024, 1, 1, tzinfo=Broken())
    with pytest.raises(RuntimeError) as caught:
        value.tz_convert(object())
    assert caught.value is failure
    assert caught.value.__notes__ == [
        "original", "Pydt.tz_convert(): processing arguments failed"
    ]
    with pytest.raises(TypeError, match="naive"):
        value.tz_switch(None, object(), naive=1)
    assert value.tz_switch(None, object()).tzinfo is None
    assert Pydt(2024, 1, 1, tzinfo=UTC).tz_switch(UTC, object()).year == 2024


def test_selector_order_and_calendar_edges():
    calls = []

    class Index:
        def __init__(self, name, number):
            self.name = name
            self.number = number

        def __index__(self):
            calls.append(self.name)
            return self.number

    value = Pydt(2024, 2, 29)
    with pytest.raises(ValueError, match="month"):
        value.to_year(Index("offset", 1), Index("month", 13), Index("day", 32))
    assert calls == ["offset", "day", "month"]
    assert value.to_year(1, "February", 31) == datetime(2025, 2, 28)
    assert value.to_weekday(0, 0) == value.to_start_of("W") == datetime(2024, 2, 26)
    assert value.is_quarter(Index("quarter", 1))
    assert calls[-1] == "quarter"
    with pytest.raises(ValueError, match="weekday"):
        value.to_weekday(0, -1)
    with pytest.raises(OverflowError):
        Pydt(9999, 12, 31).to_end_of("W")
    assert Pydt(1, 1, 1).to_start_of("W") == datetime.min


def test_concurrent_zone_and_calendar_calls():
    barrier = Barrier(8)

    def convert(index):
        barrier.wait(timeout=15)
        zone = ZoneInfo("America/New_York")
        fold = index % 2
        source = Pydt(2024, 11, 3, 5 + fold, 30, tzinfo=UTC)
        for _ in range(64):
            local = source.tz_convert(zone)
            assert local.fold == fold
            assert local.to_start_of("h").tz_convert(UTC).hour == 5 + fold
            assert local.to_day(1).tz_convert(UTC).hour == 6
        return local.tzinfo

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert all(zone is ZoneInfo("America/New_York") for zone in pool.map(convert, range(8)))
