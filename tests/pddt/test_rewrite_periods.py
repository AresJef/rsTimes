"""Boundary producers and predicates use the same native period definition."""
from datetime import timedelta,timezone
import numpy as np
import pandas as pd
import pytest
from rstimes import Pddt,Pydt

pytestmark = pytest.mark.pandas


@pytest.mark.parametrize("unit",["Y","Q","M","W","January","February"])
@pytest.mark.parametrize("which",["first","last"])
def test_calendar_day_selection_matches_scalar_and_preserves_clock(unit,which):
    x=Pddt(["2024-05-07 12:34:56.123456789",None])
    got=getattr(x,"to_"+which+"_of")(unit)
    scalar=getattr(Pydt(2024,5,7,12,34,56,123456),"to_"+which+"_of")(unit)
    assert got[0].to_pydatetime(warn=False)==scalar
    assert got[0].nanosecond==789 and pd.isna(got[1])
    assert getattr(got,"is_"+which+"_of")(unit).tolist()==[True,False]


@pytest.mark.parametrize("unit",["Y","Q","M","W","D","h","m","min","s","ms","us","ns","Friday","January"])
@pytest.mark.parametrize("edge",["start","end"])
def test_boundary_query_agrees_with_transform_at_ns_precision(unit,edge):
    x=Pddt(["2024-05-07 12:34:56.123456789",None],name="time")
    got=getattr(x,"to_"+edge+"_of")(unit)
    assert got.unit=="ns" and got.name=="time"
    assert getattr(got,"is_"+edge+"_of")(unit).tolist()==[True,False]


@pytest.mark.parametrize("storage",["s","ms","us","ns"])
@pytest.mark.parametrize("period",["ms","us","ns"])
def test_finer_periods_do_not_invent_precision_or_overflow(storage,period):
    x=Pddt(["2024-01-01"],unit=storage)
    a=x.to_start_of(period);b=x.to_end_of(period)
    assert a.is_start_of(period).tolist()==[True]
    assert b.is_end_of(period).tolist()==[True]
    assert a.unit==storage and b.unit==storage


@pytest.mark.parametrize("unit",["Y","Q","M","W","D"])
def test_regional_day_and_period_boundaries_stay_inside_the_period(unit):
    x=Pddt(["2024-03-10 12:34"],tz="America/New_York")
    first=x.to_start_of(unit);last=x.to_end_of(unit)
    assert first.is_start_of(unit).tolist()==[True]
    assert last.is_end_of(unit).tolist()==[True]
    assert last.asi8[0]>=first.asi8[0]


def test_missing_midnight_normalization_and_missing_end_date_query():
    x=Pddt(["2018-11-04 12:00"],tz="America/Sao_Paulo")
    got=x.normalize()
    assert got.day.tolist()==[4] and got.hour.tolist()==[1]
    assert got.is_start_of("D").tolist()==[True]
    x=Pddt(["1844-12-15 12:00"],tz="Asia/Manila",unit="us")
    end=x.to_end_of("Y")
    assert end.day.tolist()==[30]
    assert end.is_end_of("Y").tolist()==[True]


def test_naive_and_fixed_offset_shortcuts_and_fractional_grid():
    zone=timezone(timedelta(microseconds=500))
    x=Pddt([0],tz=zone,unit="ms")
    got=x.to_start_of("D")
    assert got.asi8.tolist()==[0]
    assert got.is_start_of("D").tolist()==[True]
    end=x.to_end_of("D")
    assert end.asi8.tolist()==[86_399_999]
    assert end.is_end_of("D").tolist()==[True]


def test_boundary_query_near_ns_capacity_does_not_construct_outside_dates():
    x=Pddt(np.array([-2**63+1,2**63-1],dtype="i8").view("datetime64[ns]"))
    assert x.is_start_of("Y").tolist()==[False,False]
    assert x.is_end_of("Y").tolist()==[False,False]
    with pytest.raises(OverflowError):x.to_start_of("Y")


@pytest.mark.parametrize("method",["to_first_of","to_last_of","to_start_of","to_end_of","is_first_of","is_last_of","is_start_of","is_end_of"])
def test_boundary_argument_errors_even_on_empty_data(method):
    x=Pddt([])
    for value in [None,1,b"D",["D"]]:
        with pytest.raises(TypeError):getattr(x,method)(value)
    for value in ["","unknown"]:
        with pytest.raises(ValueError):getattr(x,method)(value)


@pytest.mark.parametrize("precision",range(10))
def test_fraction_trimming_is_local_and_retains_nanos_when_requested(precision):
    x=Pddt(["1969-12-31 23:59:59.123456789",None])
    got=x.fsp(precision)
    value=123456789//(10**(9-min(precision,9)))*(10**(9-min(precision,9)))
    assert got[0].microsecond*1000+got[0].nanosecond==value
    assert pd.isna(got[1]) and got.unit==x.unit
    if precision==9:assert got is x


@pytest.mark.parametrize("unit,precision", [("s", 0), ("ms", 3), ("us", 6)])
def test_fraction_trimming_identity_when_naive_storage_already_fits(unit, precision):
    class Index:
        calls = 0

        def __index__(self):
            self.calls += 1
            return precision

    valid = Pddt.date_range("1969-12-31", periods=3, freq="D", unit=unit, name="event")
    for value in (valid, Pddt([-1001, None, 1], unit=unit, name="event"),
                  Pddt([], unit=unit), Pddt([None], unit=unit)):
        before = (value.asi8.tolist(), value.name, value.freq, value.isna().tolist())
        value.business = {"job": 1}
        index = Index()
        assert value.fsp(index) is value
        assert index.calls == 1 and value.business == {"job": 1}
        assert (value.asi8.tolist(), value.name, value.freq, value.isna().tolist()) == before
        with pytest.raises(TypeError):
            value.fsp(False)
        with pytest.raises(ValueError, match="nonnegative"):
            value.fsp(-1)


def test_fraction_trimming_does_not_assume_aware_wall_time_has_storage_precision():
    zone = timezone(timedelta(microseconds=500))
    value = Pddt([0], unit="ms", tz=zone)
    # Its wall time is halfway through a millisecond. Removing that fraction
    # would require a physical tick that the original ms unit cannot express.
    with pytest.raises(ValueError, match="cannot preserve this date at the requested unit"):
        value.fsp(3)
    ns = Pddt([-1001, None], unit="ns", name="event")
    result = ns.fsp(6)
    assert result is not ns and result.unit == "ns" and result.name == "event"
    assert result.asi8.tolist() == [-2000, -(2**63)]


@pytest.mark.parametrize("freq",["D","24h","3h","15min","s","ms","us","500ns"])
@pytest.mark.parametrize("method",["round","ceil","floor"])
def test_fixed_frequency_rounding_matches_mature_naive_math(freq,method):
    data=["1969-12-31 23:59:59.123456789","2024-01-02 12:34:56.123456789",None]
    x=Pddt(data)
    got=getattr(x,method)(freq)
    expected=getattr(pd.DatetimeIndex(data),method)(freq)
    assert got.asi8.tolist()==expected.as_unit("ns").asi8.tolist()
    assert got.unit=="ns"


@pytest.mark.parametrize("fold",[False,True])
@pytest.mark.parametrize("method",["round","ceil","floor"])
def test_regional_rounding_preserves_direction_and_scalar_hour_results(fold,method):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    source=datetime(2024,11,3,1,30,tzinfo=ZoneInfo("America/New_York"),fold=fold)
    x=Pddt([source])
    got=getattr(x,method)("h")
    scalar=getattr(Pydt.fromdatetime(source),method)("h")
    assert got[0].to_pydatetime()==scalar
    if method=="ceil":assert got.asi8[0]>=x.asi8[0]
    if method=="floor":assert got.asi8[0]<=x.asi8[0]


def test_gap_rounding_uses_valid_grid_boundaries_instead_of_preserving_gap_clock():
    x=Pddt(["2024-03-10 01:45"],tz="America/New_York")
    assert x.ceil("h")[0].hour==3
    assert x.round("h")[0].hour==3
    x=Pddt(["2024-03-10 01:30"],tz="America/New_York")
    assert x.ceil("2h")[0].hour==4
    for method in ["round","ceil","floor"]:
        assert getattr(Pddt([],unit="s"),method)("us").unit=="s"
        with pytest.raises(ValueError):getattr(x,method)("ME")
        with pytest.raises(ValueError):getattr(x,method)("0s")


@pytest.mark.parametrize("unit",["Y","Q","M","W","D","h","m","min","s","ms","us","ns","Monday","Friday","January","April"])
def test_snap_matches_scalar_at_common_precision(unit):
    x=Pddt(["2024-05-07 12:34:56.123456"],unit="us")
    scalar=Pydt(2024,5,7,12,34,56,123456).snap(unit)
    assert x.snap(unit)[0].to_pydatetime()==scalar


def test_snap_uses_nanoseconds_and_does_not_round_ties_like_round():
    x=Pddt(["1970-01-01 00:00:00.000000500","1970-01-01 00:00:00.000000501"])
    assert x.snap("us").asi8.tolist()==[1000,1000]
    assert x.round("us").asi8.tolist()==[0,1000]
    assert x.snap("ns") is x
    for value in [None,1,b"D",["D"]]:
        with pytest.raises(TypeError):x.snap(value)
    for value in ["","15min","year","Year"," D "]:
        with pytest.raises(ValueError):x.snap(value)


def test_snap_considers_both_repeated_starts_and_skips_entire_missing_days():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    x=Pddt([datetime(2024,11,3,1,45,tzinfo=ZoneInfo("America/New_York"),fold=0)])
    got=x.snap("h")
    assert got[0].hour==1 and got[0].fold==1
    x=Pddt(["2011-12-29 12:00"],tz="Pacific/Apia")
    assert x.snap("D")[0].day==31
    x=Pddt(["2024-10-06 02:45"],tz="Australia/Lord_Howe")
    assert x.snap("h")[0].hour==3


@pytest.mark.parametrize("unit,scale", [("us", 10**6), ("ns", 10**9)])
@pytest.mark.parametrize("method,seconds,offsets", [
    ("to_start_of", -1200, (-3600, 0, -7200)),
    ("to_end_of", -3600, (-3600, -1800, -7200)),
])
def test_boundary_projects_aligned_candidates_through_the_original_file_zone(unit, scale, method, seconds, offsets):
    from datetime import datetime
    from io import BytesIO
    from struct import pack
    from zoneinfo import ZoneInfo

    header = pack(">4sc15x6I", b"TZif", b"\0", 0, 0, 0, 2, 3, 6)
    transitions = pack(">2i2B", -1800, 1800, 1, 2)
    types = b"".join(pack(">iBB", offset, 0, i * 2) for i, offset in enumerate(offsets))
    zone = ZoneInfo.from_file(BytesIO(header + transitions + types + b"A\0B\0C\0"), key="America/New_York")
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    instant = epoch + timedelta(seconds=seconds)
    source = Pddt([instant], unit=unit).tz_convert(zone)
    result = getattr(source, method)("h")
    expected = 3600 * scale - int(method == "to_end_of")
    assert result.tz is zone and result.unit == unit and result.asi8.tolist() == [expected]

    actual_us = int(result.asi8[0]) // (scale // 10**6)
    wall = (epoch + timedelta(microseconds=actual_us)).astimezone(zone).replace(tzinfo=None)
    lower = instant.astimezone(zone).replace(minute=0, second=0, microsecond=0, tzinfo=None)
    assert lower <= wall < lower + timedelta(hours=1)
    assert wall == lower + (timedelta(hours=1, microseconds=-1) if method == "to_end_of" else timedelta())


def test_nuuk_october_2023_boundaries_project_inside_the_source_hour():
    from datetime import datetime
    from zoneinfo import ZoneInfo

    zone = ZoneInfo("America/Nuuk")
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    start = datetime(2023, 10, 28, 20, tzinfo=timezone.utc)
    instants = [start + timedelta(minutes=15 * i) for i in range(57)]
    source = Pddt(instants, unit="us").tz_convert(zone)
    for method in ("to_start_of", "to_end_of"):
        ticks = getattr(source, method)("h").asi8.tolist()
        for instant, tick in zip(instants, ticks, strict=True):
            lower = instant.astimezone(zone).replace(minute=0, second=0, microsecond=0, tzinfo=None)
            actual = (epoch + timedelta(microseconds=tick)).astimezone(zone).replace(tzinfo=None)
            assert lower <= actual < lower + timedelta(hours=1)


@pytest.mark.parametrize("descending", [False, True])
@pytest.mark.parametrize("key,walls,expected", [
    ("America/New_York", [f"2024-03-{day:02d} 09:00" for day in range(5, 16)],
     [f"2024-03-{day:02d} 00:00" for day in range(5, 16)]),
    ("Pacific/Apia", ["2011-12-29 09:00", "2011-12-29 12:00", "2011-12-31 10:00", "2011-12-31 20:00"],
     ["2011-12-29 00:00", "2011-12-31 00:00", "2011-12-31 00:00", "2012-01-01 00:00"]),
])
def test_snap_reuses_adjacent_verified_boundaries_in_both_orders(descending, key, walls, expected):
    order = slice(None, None, -1 if descending else 1)
    source = Pddt(walls[order], tz=key, unit="us", name="stamp")
    result = source.snap("D")
    ticks = Pddt(expected[order], tz=key, unit="us").asi8.tolist()
    assert result.asi8.tolist() == ticks
    assert result.name == source.name and result.dtype == source.dtype


def test_snap_losing_far_boundary_does_not_cause_false_ns_overflow():
    x=Pddt(np.array([-2**63+1,2**63-1],dtype="i8").view("datetime64[ns]"))
    got=x.snap("Y")
    assert got.year.tolist()==[1678,2262]


@pytest.mark.parametrize("method", ["round", "floor", "ceil", "snap"])
def test_repeated_sources_and_shared_wall_targets_keep_each_fold(method):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    zone = ZoneInfo("America/New_York")
    first = datetime(2024, 11, 3, 1, 13, tzinfo=zone)
    second = first.replace(minute=14, fold=1)
    dates = Pddt([first, first, None, second, second], unit="us", name="event")
    result = getattr(dates, method)("h" if method == "snap" else "30min")
    assert [None if pd.isna(value) else value.fold for value in result] == [0, 0, None, 1, 1]
    assert result.name == "event" and result.unit == "us"
    minute = 30 if method == "ceil" else 0
    assert [value.minute for value in result if not pd.isna(value)] == [minute] * 4


@pytest.mark.parametrize("method", ["round", "snap"])
def test_repeated_instants_keep_custom_timezone_callback_order(method):
    from datetime import datetime, tzinfo
    from zoneinfo import ZoneInfo

    events = []
    base = ZoneInfo("America/New_York")

    class DynamicZone(tzinfo):
        def fromutc(self, value):
            events.append(("fromutc", value.hour, value.minute))
            return base.fromutc(value.replace(tzinfo=base)).replace(tzinfo=self)

        def utcoffset(self, value):
            if value is not None:
                events.append(("offset", value.hour, value.minute, value.fold))
                return base.utcoffset(value.replace(tzinfo=base))
            return None

        def dst(self, value):
            return base.dst(value.replace(tzinfo=base)) if value is not None else None

    zone = DynamicZone()
    value = datetime(2024, 1, 1, 12, 13, tzinfo=zone)
    single, repeated = Pddt([value]), Pddt([value] * 3)
    events.clear()
    expected = getattr(single, method)("h").asi8.tolist()
    row_events = events.copy()
    assert row_events[0] == ("fromutc", 17, 13)
    events.clear()
    assert getattr(repeated, method)("h").asi8.tolist() == expected * 3
    assert events == row_events * 3


@pytest.mark.parametrize("method", ["round", "snap"])
def test_repeated_instants_keep_same_key_file_zone_periods(method):
    from importlib.resources import files
    from pathlib import Path
    from zoneinfo import TZPATH, ZoneInfo

    key = "America/New_York"
    path = next((file for root in TZPATH if (file := Path(root) / "Australia/Lord_Howe").is_file()), None)
    if path is None:
        path = files("tzdata.zoneinfo").joinpath("Australia", "Lord_Howe")
    with path.open("rb") as zone_file:
        file_zone = ZoneInfo.from_file(zone_file, key=key)
    source = Pddt(["2024-06-01 00:20Z"] * 2, unit="us")
    for zone, target in [(ZoneInfo(key), "00:00"), (file_zone, "00:30")]:
        result = getattr(source.tz_convert(zone), method)("h")
        expected = pd.Timestamp(f"2024-06-01 {target}Z").as_unit("us").asm8.view("i8")
        assert result.tzinfo is zone and result.asi8.tolist() == [expected] * 2


def test_transform_roles_and_zero_components_are_safe_in_parallel(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from rstimes._pddt import ops

    monkeypatch.setattr(ops, "_TRANSFORM_ROLES", {})
    source = Pddt(["2024-03-09 12:34", None], tz="America/New_York", unit="us", name="stamp")
    missing = -2**63
    expected = {
        "add": pd.Timestamp("2024-03-10 16:34Z"),
        "sub": pd.Timestamp("2024-03-08 17:34Z"),
        "replace": pd.Timestamp("2024-03-09 14:34Z"),
    }
    start = Barrier(6, timeout=30)

    def transform(index):
        method = list(expected)[index % len(expected)]
        start.wait()
        if method == "replace":
            result = source.pddt.replace(hour=9)
            with pytest.raises(ValueError, match=r"day.*inclusive range"):
                source.pddt.replace(day=32, hour=24)
        else:
            operation = getattr(source, method)
            result = operation(days=1)
            with pytest.raises(TypeError, match=rf"Pddt\.{method}.*days.*bool"):
                operation(days=False, hours=1.5)
            assert operation() is source
        tick = expected[method].as_unit("us").asm8.view("i8")
        assert result.asi8.tolist() == [tick, missing]
        assert result.tzinfo is source.tzinfo and result.unit == "us" and result.name == "stamp"

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(transform, range(6)))
    assert set(ops._TRANSFORM_ROLES) == set(expected)


def test_snap_all_554_approved_names_have_independent_calendar_expectations():
    from pathlib import Path
    from datetime import datetime,timedelta
    import re
    text=(Path(__file__).resolve().parents[1]/'data/snap_names.md').read_text(encoding='utf-8').split('## 附录A',1)[1]
    source=Pddt(["2024-06-15 12:00"],unit="us")
    reference=datetime(2024,6,15,12)
    weekdays={'星期一':0,'星期二':1,'星期三':2,'星期四':3,'星期五':4,'星期六':5,'星期日':6}
    counted=0
    for row in text.splitlines():
        if not row.startswith('|'):continue
        cols=row.strip('|').split('|',1)
        if len(cols)!=2:continue
        heading=cols[0];names=re.findall(r'`([^`]+)`',cols[1])
        for name in names:
            if heading in weekdays:
                options=[reference.replace(hour=0)+timedelta(days=weekdays[heading]-reference.weekday()+7*n) for n in [-1,0,1]]
            elif re.fullmatch(r'\d+月',heading):
                options=[datetime(year,int(heading[:-1]),1) for year in [2023,2024,2025]]
            else:continue
            expected=min(options,key=lambda v:(abs(v-reference),-v.toordinal()))
            assert source.snap(name)[0].to_pydatetime()==expected,name
            counted+=1
    assert counted==554


@pytest.mark.parametrize("method,hours,date", [
    ("ceil", -1, "2024-01-01T12:00"),
    ("floor", 1, "1960-01-01T12:00"),
])
def test_fixed_grid_projection_overflow_preserves_first_row_and_source(method, hours, date):
    freq = f"{((1 << 127) - 1) // 1000}us"
    zone = timezone(timedelta(hours=hours))
    source = Pddt([None, date, date], tz=zone, unit="us")
    before = source.asi8.copy()
    with pytest.raises(OverflowError, match=rf"Pddt\.{method}.*result\[1\].*overflow"):
        getattr(source, method)(freq)
    np.testing.assert_array_equal(source.asi8, before)
    assert source.round(freq).asi8.tolist() == [-(2**63)] + [-hours * 3_600_000_000] * 2


@pytest.mark.parametrize("token,unit", [("ns", "ns"), ("us", "us"), ("us", "s")])
def test_unchanged_snap_returns_no_native_payload(token, unit):
    from rstimes._native import _pddt_snap

    source = Pddt([0, None, 3], unit=unit)
    assert _pddt_snap(source.asi8.tobytes(), unit, None, token, "Pddt.snap") == (b"", False)
    assert source.snap(token) is source


def test_standard_rounding_codes_and_rejected_legacy_aliases():
    from rstimes._pddt.range import rounding_step

    for token, expected in zip(("D", "h", "min", "s", "ms", "us", "ns"),
                               (86400 * 10**9, 3600 * 10**9, 60 * 10**9, 10**9, 10**6, 1000, 1)):
        assert rounding_step(token) == expected
    for token in ("H", "T", "S", "m"):
        with pytest.raises(ValueError):
            rounding_step(token)


@pytest.mark.parametrize("method,expected", [
    ("round", [-4, 0, 0, 4]),
    ("floor", [-4, -4, 0, 0]),
    ("ceil", [0, 0, 4, 4]),
])
def test_fixed_round_grid_wall_ties_and_identity(method, expected):
    from zoneinfo import ZoneInfo

    for zone in (timezone.utc, timezone(timedelta(seconds=3)),
                 timezone(timedelta(seconds=-3)), ZoneInfo("Etc/GMT-2")):
        offset = int(zone.utcoffset(None).total_seconds())
        source = Pddt([wall - offset for wall in (-3, -2, 2, 3)] + [None], unit="s", tz=zone)
        result = getattr(source, method)("4s")
        assert result.asi8.tolist() == [wall - offset for wall in expected] + [-(2**63)]
        assert result.dtype == source.dtype
        assert getattr(result, method)("4s") is result


@pytest.mark.parametrize("method,tick,hours", [
    ("floor", -(2**63) + 1, -2),
    ("round", 2**63 - 1, 2),
    ("ceil", 2**63 - 1, 2),
])
def test_fixed_round_grid_first_capacity_error(method, tick, hours):
    zone = timezone(timedelta(hours=hours))
    source = Pddt([None, 1, tick, tick], unit="ns", tz=zone)
    before = source.asi8.copy()
    with pytest.raises(OverflowError, match=r"result\[2\]"):
        getattr(source, method)("2ns")
    np.testing.assert_array_equal(source.asi8, before)


@pytest.mark.parametrize("method", ["round", "ceil", "floor"])
def test_fixed_round_grid_fractional_offset_preserves_precision_error(method):
    source = Pddt([None, 1], unit="s", tz=timezone(timedelta(milliseconds=500)))
    with pytest.raises(ValueError, match=r"result\[1\].*cannot preserve"):
        getattr(source, method)("2s")


def test_boundary_grid_preserves_nat_and_finer_second_source_edges():
    nat = -(2**63)
    seconds = Pddt(np.array([-1, nat, 1], dtype="i8").view("datetime64[s]"))
    assert seconds.to_end_of("ms").asi8.tolist() == [-1, nat, 1]
    assert seconds.is_end_of("ms").tolist() == [True, False, True]
    nanos = Pddt(np.array([-1, nat, 1], dtype="i8").view("datetime64[ns]"))
    assert nanos.normalize().asi8.tolist() == [-86_400_000_000_000, nat, 0]
    assert nanos.to_end_of("D").asi8.tolist() == [-1, nat, 86_400_000_000_000 - 1]


def test_normalize_aligned_prefix_preserves_nat_and_absolute_overflow_row():
    nat = -(2**63)
    day = 86_400_000_000_000
    ticks = [-day, nat, 0, -1, nat, day + 1]
    source = Pddt(np.array(ticks, dtype="i8").view("datetime64[ns]"))
    assert source.normalize().asi8.tolist() == [-day, nat, 0, -day, nat, day]
    assert source.asi8.tolist() == ticks

    invalid = [*ticks, nat + 1]
    source = Pddt(np.array(invalid, dtype="i8").view("datetime64[ns]"))
    with pytest.raises(OverflowError, match=r"result\[6\]"):
        source.normalize()
    assert source.asi8.tolist() == invalid


def test_fixed_boundary_wide_wall_and_atomic_capacity_failure():
    day = 86_400_000_000_000
    offset = 8 * 3600 * 10**9
    high = 2**63 - 1
    source = Pddt([None, -1, high], unit="ns", tz=timezone(timedelta(hours=8)))
    before = source.asi8.tolist()
    assert source.to_start_of("D").asi8.tolist() == [
        -(2**63), -offset, (high + offset) // day * day - offset,
    ]
    with pytest.raises(OverflowError, match=r"result\[2\]"):
        source.to_end_of("D")
    assert source.asi8.tolist() == before


def test_snap_wraps_subclass_and_revalidates_frequency():
    class Events(Pddt):
        pass

    source = Events.date_range("2024-01-01 01:00", periods=3, freq="D", unit="ns", name="event")
    result = source.snap("D")
    assert type(result) is Events and result.name == "event"
    assert source.freq is not None and result.freq == source.freq
    assert result.asi8.tolist() == (source.asi8 - 3600 * 10**9).tolist()
    assert result.snap("D") is result
    collapsed = source.snap("M")
    assert type(collapsed) is Events and collapsed.freq is None
