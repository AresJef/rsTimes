"""P10: explicit localization consumes actual candidates, not DST labels."""
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo
from pathlib import Path
import json

import numpy as np
import pandas as pd
import pytest
from rstimes import Pddt, Pydt, Configs, parse_str

pytestmark = pytest.mark.pandas


@pytest.mark.parametrize("key,text", [("America/New_York","2024-11-03 01:30"),
    ("Europe/Warsaw","1915-08-04 23:50"),("Europe/Kyiv","1990-07-01 01:30"),
    ("Europe/Dublin","2024-10-27 01:30")])
@pytest.mark.parametrize("choice", [True,False,np.bool_(True),np.bool_(False)])
def test_boolean_selects_the_actual_pandas_candidate(key,text,choice):
    expected=pd.Timestamp(text).tz_localize(ZoneInfo(key),ambiguous=bool(choice)).as_unit("us")
    result=Pddt([text],tz=key,ambiguous=choice)
    assert result.unit=="us" and result.asi8.tolist()==[int(expected.asm8.view("i8"))]
    assert result[0].fold==expected.fold


@pytest.mark.parametrize("strict", [False,True])
def test_default_raise_and_explicit_nat_are_distinct_from_strict(strict):
    with pytest.raises(ValueError,match="occurs twice"):
        Pddt(["2024-11-03 01:30"],tz="America/New_York",strict=strict)
    assert Pddt(["2024-11-03 01:30"],tz="America/New_York",strict=strict,ambiguous="NaT").isna().tolist()==[True]
    with pytest.raises(ValueError,match="does not exist"):
        Pddt(["2024-03-10 02:30"],tz="America/New_York",strict=strict)


@pytest.mark.parametrize("unit", ["s","ms","us","ns"])
@pytest.mark.parametrize("policy", ["shift_forward","shift_backward",timedelta(hours=1),timedelta(hours=-1),"NaT"])
def test_gap_adjustment_has_correct_boundary_and_current_precision(unit,policy):
    text="2024-03-10 02:30"
    result=Pddt([text],unit=unit,tz="America/New_York",nonexistent=policy)
    if policy=="NaT":
        assert result.isna().tolist()==[True]
        return
    scale={"s":10**9,"ms":10**6,"us":1000,"ns":1}[unit]
    if policy=="shift_backward":
        expected=int(pd.Timestamp("2024-03-10 07:00Z").as_unit(unit).asm8.view("i8"))-1
    elif policy=="shift_forward":
        expected=int(pd.Timestamp("2024-03-10 07:00Z").as_unit(unit).asm8.view("i8"))
    else:
        local=datetime.fromisoformat(text)+policy
        expected=int(pd.Timestamp(local).tz_localize(ZoneInfo("America/New_York")).as_unit(unit).asm8.view("i8"))
    assert result.unit==unit and result.asi8.tolist()==[expected]


def test_non_hour_and_whole_day_gaps_use_real_boundaries():
    # Independent rule: the first/last actually valid boundary. pandas3 currently
    # shifts Lord Howe 02:15 to03:00, which is later than the confirmed02:30 edge.
    cases=[("Australia/Lord_Howe","2024-10-06 02:15",
            "2024-10-06 02:30","2024-10-06 01:59:59.999999"),
           ("Pacific/Apia","2011-12-30 12:30",
            "2011-12-31 00:00","2011-12-29 23:59:59.999999")]
    for key,text,forward,backward in cases:
        for policy,target in (("shift_forward",forward),("shift_backward",backward)):
            expected=pd.Timestamp(target).tz_localize(ZoneInfo(key)).as_unit("us")
            result=Pddt([text],tz=key,nonexistent=policy,unit="us")
            assert result.asi8.tolist()==[int(expected.asm8.view("i8"))]


def test_a_timedelta_that_still_lands_in_the_gap_is_rejected():
    with pytest.raises(ValueError,match="still lands"):
        Pddt(["2024-03-10 02:30"],tz="America/New_York",nonexistent=timedelta(minutes=1))


def test_mask_uses_full_original_positions_not_labels_or_ambiguous_subset():
    values=[None,"2024-11-03 01:30","2024-11-03 02:30","2024-11-03 01:30"]
    mask=pd.Series([True,False,True,True],index=[9,7,3,1],dtype="boolean")
    result=Pddt(values,tz="America/New_York",ambiguous=mask)
    assert result.isna().tolist()==[True,False,False,False]
    assert result[1].fold==1 and result[3].fold==0
    with pytest.raises(ValueError,match="mask length"):
        Pddt(values,tz="America/New_York",ambiguous=[False,True])
    with pytest.raises(ValueError,match="mask length"):
        Pddt([],ambiguous=[True])
    assert Pddt([],ambiguous=[]).empty


@pytest.mark.parametrize("bad,error", [(1,TypeError),(0,TypeError),(None,TypeError),
    ("unknown",ValueError),([1],TypeError),(np.array([[True]]),ValueError)])
def test_bad_ambiguous_policy_rejected_even_on_empty_or_native_inputs(bad,error):
    for data in ([],np.array([],dtype="datetime64[us]")):
        with pytest.raises(error):Pddt(data,ambiguous=bad)


@pytest.mark.parametrize("bad,error", [(True,TypeError),(None,TypeError),(0,TypeError),
    (["NaT"],TypeError),(np.timedelta64(1,"h"),TypeError),("unknown",ValueError)])
def test_bad_nonexistent_policy_rejected_even_for_empty_data(bad,error):
    with pytest.raises(error):Pddt([],nonexistent=bad)


def test_rust_infer_matches_frozen_pandas3_order_cases():
    fixture=Path(__file__).with_name("data")/"pandas3-infer-meaning.json"
    for case in json.loads(fixture.read_text(encoding='utf-8')):
        if "error" in case:
            with pytest.raises(ValueError):
                Pddt(case["values"],tz="America/New_York",ambiguous="infer")
        else:
            result=Pddt(case["values"],tz="America/New_York",ambiguous="infer")
            assert result.asi8.tolist()==case["ticks"]


def test_region_text_is_interpreted_at_its_registered_source_before_target_conversion():
    cfg=Configs();cfg.add_tzone("America/New_York")
    text="2024-11-03 01:30:00.123456789 America/New_York"
    result=Pddt([text],cfg=cfg,tz="UTC",ambiguous=False)
    expected=pd.Timestamp("2024-11-03 06:30:00.123456789Z")
    assert result.unit=="ns" and result.asi8.tolist()==[int(expected.asm8.view("i8"))]
    with pytest.raises(ValueError,match="register"):
        Pddt([text],tz="UTC",ambiguous=False)


def test_array_strategies_ignore_default_fold_and_parser_does_not_validate_existence():
    cfg=Configs();cfg.add_tzone("America/New_York")
    text="2024-11-03 01:30 America/New_York"
    default=datetime(2024,1,1,fold=1)
    assert Pddt([text],cfg=cfg,default=default,ambiguous=True)[0].fold==0
    gap="2024-03-10 02:30 America/New_York"
    assert parse_str(gap,cfg=cfg,ignoretz=False).hour==2
    with pytest.raises(ValueError):Pydt.parse(gap,cfg=cfg,ignoretz=False)
    assert Pddt([gap],cfg=cfg,nonexistent="shift_forward")[0].hour==3


def test_known_instants_and_native_timezone_columns_do_not_need_new_fold_selection():
    first=datetime(2024,11,3,1,30,tzinfo=ZoneInfo("America/New_York"),fold=0)
    second=first.replace(fold=1)
    result=Pddt([first,second])
    assert result[0].fold==0 and result[1].fold==1
    native=pd.DatetimeIndex([first,second]).as_unit("us")
    result=Pddt(native,tz="UTC")
    assert result.asi8.tolist()==native.asi8.tolist()
    assert result.hour.tolist()==[5,6]


def test_ns_tail_and_source_values_are_not_changed_by_localization():
    values=np.array(["2024-11-03T01:30:00.123456789"],dtype="datetime64[ns]")
    before=values.copy()
    result=Pddt(values,tz="America/New_York",ambiguous=False)
    assert result.asi8[0]%1000==789 and np.array_equal(values,before)


def test_timezone_methods_preserve_instants_or_local_clocks_as_named():
    base=Pddt(["2024-05-07 12:30:00.123456789",None],name="events")
    source=base.tz_localize("Asia/Shanghai")
    assert source.tzinfo.key=="Asia/Shanghai" and source.name=="events"
    assert source.tz_convert("UTC").hour.tolist()[0]==4
    assert source.tz_localize(None).asi8.tolist()==base.asi8.tolist()
    utc_naive=source.tz_convert(None)
    assert utc_naive.tzinfo is None and utc_naive.asi8.tolist()==source.asi8.tolist()
    assert source.tz_switch(None).asi8.tolist()==base.asi8.tolist()
    switched=base.tz_switch("UTC",base_tz="Asia/Shanghai",naive=True)
    assert switched.tzinfo is None and switched.asi8.tolist()==source.asi8.tolist()
    assert source.as_unit("us").unit=="us" and source.as_unit("us").tzinfo is source.tzinfo
    with pytest.raises(ValueError, match="Pddt.tz_convert") as naive:
        base.tz_convert("UTC")
    assert type(naive.value) is ValueError
    with pytest.raises(ValueError, match="Pddt.tz_localize") as aware:
        source.tz_localize("UTC")
    assert type(aware.value) is ValueError
    with pytest.raises(ValueError,match="base_tz"):base.tz_switch("UTC")


@pytest.mark.parametrize("policies,wall,expected", [
    ({}, "2024-01-01 12:00", "2024-01-01 17:00Z"),
    ({"ambiguous": True}, "2024-11-03 01:30", "2024-11-03 05:30Z"),
    ({"ambiguous": False}, "2024-11-03 01:30", "2024-11-03 06:30Z"),
    ({"nonexistent": "shift_forward"}, "2024-03-10 02:30", "2024-03-10 07:00Z"),
    ({"nonexistent": "shift_backward"}, "2024-03-10 02:30", "2024-03-10 06:59:59.999999Z"),
    ({"nonexistent": timedelta(hours=1)}, "2024-03-10 02:30", "2024-03-10 07:30Z"),
    ({"nonexistent": "NaT"}, "2024-03-10 02:30", None),
])
def test_repeated_wall_localization_respects_each_fixed_policy(policies, wall, expected):
    source = Pddt([wall, None, wall, wall], unit="us", name="event")
    result = source.tz_localize("America/New_York", **policies)
    expected_tick = pd.Timestamp(expected).as_unit("us").asm8.view("i8") if expected else -2**63
    assert result.asi8.tolist() == [expected_tick, -2**63, expected_tick, expected_tick]
    assert result.unit == "us" and result.name == "event"


@pytest.mark.parametrize("policy", ["infer", [True, False]])
def test_equal_walls_can_select_different_occurrences_in_tz_localize(policy):
    result = Pddt(["2024-11-03 01:30"] * 2, unit="us").tz_localize(
        "America/New_York", ambiguous=policy,
    )
    assert [value.fold for value in result] == [0, 1]
    assert result.asi8[1] - result.asi8[0] == 3_600_000_000


def test_equal_walls_in_mixed_sources_keep_their_own_offsets():
    config = Configs()
    config.add_tzone("America/New_York")
    wall = "2024-01-01 12:00"
    result = Pddt([wall, f"{wall} America/New_York", wall] * 2,
                  tz="America/Los_Angeles", cfg=config, unit="us")
    expected = pd.to_datetime(["2024-01-01 20:00Z", "2024-01-01 17:00Z", "2024-01-01 20:00Z"])
    assert result.asi8.tolist() == expected.as_unit("us").asi8.tolist() * 2


def test_repeated_localization_keeps_zoneinfo_subclass_callbacks_and_exception():
    events = []
    failure = RuntimeError("second row offset")

    class DynamicZone(ZoneInfo):
        def utcoffset(self, value):
            if value is not None:
                events.append(value.fold)
                if len(events) == 3:
                    raise failure
            return super().utcoffset(value)

    source = Pddt(["2024-01-01 12:00"] * 2, unit="us")
    with pytest.raises(RuntimeError) as raised:
        source.tz_localize(DynamicZone("America/New_York"))
    assert raised.value is failure
    assert events == [0, 1, 0]


def test_equal_keys_on_different_zoneinfo_instances_keep_file_rules():
    from importlib.resources import files
    from zoneinfo import TZPATH

    key = "America/New_York"
    named = ZoneInfo(key)
    uncached = ZoneInfo.no_cache(key)
    havana = next((path for root in TZPATH if (path := Path(root) / "America/Havana").is_file()), None)
    if havana is None:
        havana = files("tzdata.zoneinfo").joinpath("America", "Havana")
    with havana.open("rb") as zone_file:
        file_zone = ZoneInfo.from_file(zone_file, key=key)
    wall = Pddt(["2024-11-03 00:30"] * 2, unit="us")
    assert named is not uncached and named.key == uncached.key == file_zone.key
    expected = pd.Timestamp("2024-11-03 04:30Z").as_unit("us").asm8.view("i8")
    assert wall.tz_localize(named).asi8.tolist() == [expected] * 2
    assert wall.tz_localize(uncached).asi8.tolist() == [expected] * 2
    with pytest.raises(ValueError, match="occurs twice"):
        wall.tz_localize(file_zone)
    assert wall.tz_localize(file_zone, ambiguous=False).asi8.tolist() == [expected + 3_600_000_000] * 2


def test_astimezone_naive_source_uses_local_and_keeps_target_clock_on_strip(monkeypatch):
    import rstimes.pddt as module
    local=ZoneInfo("Asia/Shanghai")
    calls=[]
    def local_zone():calls.append(1);return local
    monkeypatch.setattr(module,"_local_timezone",local_zone)
    source=Pddt(["1970-01-01 08:00"])
    result=source.astimezone("UTC")
    assert result.asi8.tolist()==[0] and result.is_utc()
    assert calls==[1]
    aware=Pddt([0],unit="s",tz="UTC")
    assert aware.astimezone("Asia/Shanghai").hour.tolist()==[8]
    assert calls==[1]
    assert aware.tz_switch("Asia/Shanghai",naive=True).hour.tolist()==[8]


def test_batch_does_not_construct_pydt_intermediates_and_accepts_empty_zone(monkeypatch):
    import rstimes.pddt as module
    def forbidden(*args,**kwargs):raise AssertionError("Pydt construction is not a batch intermediate")
    monkeypatch.setattr(Pydt,"__new__",forbidden)
    for zone in (None,timezone.utc,timezone(timedelta(hours=8)),ZoneInfo("UTC")):
        result=Pddt(["2024-05-07 12:30"],tz=zone)
        if zone is not None:
            assert result.tz_localize(None).hour.tolist()==[12]
    assert Pddt([],tz="America/New_York").empty


def test_new_subclass_dates_receive_one_normal_whole_column_construction():
    events=[]
    class Child(Pddt):
        def __new__(cls,*args,**kwargs):
            events.append("new")
            return super().__new__(cls,*args,**kwargs)
        def __init__(self,*args,**kwargs):
            events.append("init")
            self.tag="business"
    source=Child(["2024-11-03 01:30"],name="events")
    events.clear()
    result=source.tz_localize("America/New_York",ambiguous=False)
    assert type(result) is Child and result.tag=="business" and result[0].fold==1
    assert events==["new","init"] and result.name=="events"


def test_unit_cannot_silently_change_during_zone_removal():
    # A fractional fixed offset can add finer clock fields without changing
    # the stored UTC instant; removing the zone must not silently lose them.
    source=Pddt([0],unit="s",tz=timezone(timedelta(microseconds=1)))
    with pytest.raises(ValueError):source.tz_localize(None)
    result=source.as_unit("us").tz_localize(None)
    assert result.asi8.tolist()==[1]
def test_genuine_pytz_source_is_normalized_once_without_changing_instant():
    import pytest
    from datetime import datetime
    from zoneinfo import ZoneInfo
    import pandas as pd
    from rstimes import Pddt
    pytz=pytest.importorskip("pytz")
    value=pytz.timezone("America/New_York").localize(datetime(2024,5,7,12,30))
    expected=pd.Timestamp(value).as_unit("us").asm8.view("i8")
    for result in (Pddt([value]),Pddt.fromdatetime(value,size=1)):
        assert type(result.tzinfo)is ZoneInfo and result.tzinfo.key=="America/New_York"
        assert result.asi8.tolist()==[expected] and result.hour.tolist()==[12]
    bad=datetime(2024,5,7,tzinfo=pytz.FixedOffset(60))
    with pytest.raises(ValueError):Pddt([bad])



def test_pytz_seasonal_instances_share_a_region_and_validate_even_with_target():
    pytz = pytest.importorskip("pytz")
    from datetime import datetime
    zone = pytz.timezone("America/New_York")
    sources = [zone.localize(datetime(2024, 1, 1)), zone.localize(datetime(2024, 7, 1))]
    result = Pddt(sources)
    assert result.tz.key == "America/New_York"
    assert result.asi8.tolist() == [int(x.timestamp()) * 1_000_000 for x in sources]
    with pytest.raises(ValueError, match="pytz"):
        Pddt([datetime(2024, 1, 1, tzinfo=pytz.FixedOffset(60))], tz="UTC")


@pytest.mark.parametrize("container", [tuple, list])
def test_distinct_fixed_zone_objects_with_and_without_target(container):
    values = container(datetime(2024, 1, 1, tzinfo=timezone(timedelta(minutes=k)))
                       for k in range(1, 501))
    result = Pddt(values, tz="UTC")
    assert result.asi8.tolist() == [int(value.timestamp()) * 1_000_000 for value in values]
    with pytest.raises(ValueError, match="different timezones"):
        Pddt(values, tz=None)

    same = container(datetime(2024, 1, 1, tzinfo=timezone(timedelta(hours=2)))
                     for _ in range(500))
    assert len({id(value.tzinfo) for value in same}) == 500
    result = Pddt(same, tz=None)
    assert result.tz is same[0].tzinfo
    assert result.asi8.tolist() == [int(same[0].timestamp()) * 1_000_000] * 500


@pytest.mark.parametrize("ambiguous", [True, False])
def test_target_reuses_only_naive_walls_across_instants(ambiguous):
    target = ZoneInfo("America/New_York")
    fold = datetime(2024, 11, 3, 1, 30)
    gap = datetime(2024, 3, 10, 2, 30)
    fixed = fold.replace(tzinfo=timezone(timedelta(hours=2)))
    region = gap.replace(tzinfo=ZoneInfo("Europe/Paris"))
    values = [fold, fixed, fold, gap, region, gap]
    result = Pddt(iter(values), tz=target, ambiguous=ambiguous, nonexistent="shift_forward")
    expected = [pd.Timestamp(value).tz_localize(target, ambiguous=ambiguous,
                nonexistent="shift_forward") if value.tzinfo is None else value for value in values]
    assert result.asi8.tolist() == [int(value.timestamp()) * 1_000_000 for value in expected]


def test_datetime_subclass_callback_can_extend_live_list():
    class ExtendingDate(datetime):
        def utcoffset(self):
            values.append(datetime(1970, 1, 1, tzinfo=timezone.utc))
            return timedelta(hours=1)

    values = [ExtendingDate(1970, 1, 1, tzinfo=timezone.utc)]
    assert Pddt(values, tz="UTC").asi8.tolist() == [-3_600_000_000, 0]


@pytest.mark.parametrize("change", ["add", "remove", "alias", "control", "none"])
def test_zoneinfo_live_rules_during_iteration(change):
    class Live(ZoneInfo):
        pass

    def custom(self, dt):
        return timedelta(hours=7)

    live = Live.no_cache("Europe/Paris")
    standard = ZoneInfo.no_cache("Europe/Paris")
    first = datetime(2025, 1, 1, tzinfo=live)
    other = first.replace(tzinfo=standard)
    if change in ("remove", "control"):
        Live.utcoffset = custom

    def stream():
        if change == "alias":
            yield other
            yield first
            Live.utcoffset = custom
            yield first
            return
        yield first
        if change == "add":
            Live.utcoffset = custom
        elif change == "remove":
            del Live.utcoffset
        yield other

    if change in ("add", "alias", "control"):
        with pytest.raises(ValueError, match="different timezones"):
            Pddt(stream())
    else:
        result = Pddt(stream())
        assert result.tz is live
        before = 1735664400000000 if change == "remove" else 1735686000000000
        assert result.asi8.tolist() == [before, 1735686000000000]


@pytest.fixture
def counted_pytz():
    pytz = pytest.importorskip("pytz")

    class Foreign(pytz.tzinfo.BaseTzInfo):
        def __init__(self, fail_at=None):
            self.calls = 0
            self.fail_at = fail_at

        def utcoffset(self, dt):
            return timedelta(hours=1)

        def dst(self, dt):
            return timedelta()

        @property
        def zone(self):
            self.calls += 1
            if self.calls == self.fail_at:
                raise RuntimeError("unexpected zone lookup")
            return "Europe/Paris"

    return Foreign


@pytest.mark.parametrize("target", [None, "UTC"])
@pytest.mark.parametrize("fail_at", [None, 2])
def test_pytz_lookup_once_per_source(counted_pytz, target, fail_at):
    first = counted_pytz(fail_at)
    second = counted_pytz(fail_at)
    value = datetime(2025, 1, 1, tzinfo=first)
    result = Pddt([value] * 50 + [value.replace(tzinfo=second)] * 2, tz=target)
    assert result.asi8.tolist() == [1735686000000000] * 52
    assert str(result.tz) == (target or "Europe/Paris")
    assert first.calls == second.calls == 1


def test_combine_resolves_each_distinct_clock_zone_once(counted_pytz):
    zones = [counted_pytz(fail_at=2) for _ in range(3)]
    clocks = [time(12, tzinfo=zone) for zone in zones] * 2
    result = Pddt.combine(date(1970, 1, 1), clocks, tz="UTC", unit="s")
    assert result.asi8.tolist() == [43200] * len(clocks)
    assert all(zone.calls == 1 for zone in zones)


def test_pytz_first_lookup_failure_with_target(counted_pytz):
    pytz = pytest.importorskip("pytz")

    class Unnamed(counted_pytz):
        zone = None

    bad = counted_pytz(fail_at=1)
    with pytest.raises(RuntimeError, match="unexpected zone lookup"):
        Pddt([datetime(2025, 1, 1, tzinfo=bad)], tz="UTC")
    assert bad.calls == 1
    for zone in (Unnamed(), pytz.FixedOffset(60)):
        with pytest.raises(ValueError, match="pytz"):
            Pddt([datetime(2025, 1, 1, tzinfo=zone)], tz="UTC")


def test_fixed_aliases_keep_first_representative():
    offset = timedelta(minutes=5)
    first = timezone(offset, "first")

    def stream():
        yield datetime(1970, 1, 1, tzinfo=first)
        for i in range(5000):
            yield datetime(1970, 1, 1, tzinfo=timezone(offset, str(i)))

    result = Pddt(stream())
    assert result.tz is first
    assert result.asi8.tolist() == [-300000000] * 5001


def _close_transition_zone(offsets):
    from io import BytesIO
    from struct import pack

    header = pack(">4sc15x6I", b"TZif", b"\0", 0, 0, 0, 2, 3, 6)
    transitions = pack(">2i2B", -1800, 1800, 1, 2)
    types = b"".join(pack(">iBB", offset, 0, i * 2) for i, offset in enumerate(offsets))
    return ZoneInfo.from_file(BytesIO(header + transitions + types + b"A\0B\0C\0"),
                              key="America/New_York")


@pytest.mark.parametrize("unit,scale", [("us", 10**6), ("ns", 10**9)])
@pytest.mark.parametrize("method,seconds,offsets", [
    ("to_start_of", -1200, (-3600, 0, -7200)),
    ("to_end_of", -3600, (-3600, -1800, -7200)),
])
def test_file_zone_hour_reprojection_keeps_nulls_and_original_rules(unit, scale, method, seconds, offsets):
    zone = _close_transition_zone(offsets)
    instant = datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=seconds)
    source = Pddt([instant, None, instant], unit=unit).tz_convert(zone)
    result = getattr(source, method)("h")
    tick = 3600 * scale - int(method == "to_end_of")
    assert result.tz is zone and result.unit == unit
    assert result.asi8.tolist() == [tick, pd.NaT.value, tick]


@pytest.mark.parametrize("unit", ["us", "ns"])
def test_file_zone_inconsistent_fromutc_offset_is_rejected(unit):
    zone = _close_transition_zone((-1800, -5400, -7200))
    epoch = datetime(1970, 1, 1, tzinfo=zone)
    local = zone.fromutc(epoch)
    assert local - local.utcoffset() != epoch
    source = Pddt([epoch.replace(tzinfo=timezone.utc)], unit=unit).tz_convert(zone)
    with pytest.raises(ValueError, match="did not preserve the actual instant"):
        source.to_start_of("h")


@pytest.mark.parametrize("mode", ["retry", "reenter", "concurrent", "builtin"])
def test_fromutc_descriptor_first_use(mode):
    # Substitute the retained class before importing the extension in a fresh
    # interpreter so descriptor preparation is observable and can fail or reenter.
    import subprocess
    import sys
    from textwrap import dedent

    script = """
        from concurrent.futures import ThreadPoolExecutor
        from struct import pack
        import sys
        from threading import Barrier
        import zoneinfo

        mode = sys.argv[1]
        initial = sys._is_gil_enabled()
        reads = []
        failure = RuntimeError("descriptor unavailable")
        barrier = Barrier(4, timeout=15)
        armed = False

        class Meta(type):
            def __getattribute__(cls, name):
                if armed and name == "fromutc":
                    reads.append(name)
                    if mode == "retry" and len(reads) == 1:
                        raise failure
                    if mode == "reenter" and len(reads) == 1:
                        convert()
                        return None  # The nested publication must win.
                    if mode == "concurrent":
                        barrier.wait()
                return super().__getattribute__(name)

        class Observed(zoneinfo.ZoneInfo, metaclass=Meta):
            pass

        if mode != "builtin":
            zoneinfo.ZoneInfo = Observed
        from rstimes import _native
        zone = zoneinfo.ZoneInfo("America/New_York")

        def convert():
            if mode == "builtin":
                barrier.wait()
            result = _native._pddt_wall(pack("=q", 0), "us", zone, "Pddt.snap")
            assert result == pack("=q", -18000 * 10**6)
            assert sys._is_gil_enabled() == initial

        armed = True
        if mode == "retry":
            try:
                convert()
            except RuntimeError as exc:
                assert exc is failure
            else:
                raise AssertionError("failed preparation did not propagate")
        if mode in ("concurrent", "builtin"):
            with ThreadPoolExecutor(max_workers=4) as pool:
                futures = [pool.submit(convert) for _ in range(4)]
                for future in futures:
                    future.result()
        if mode == "builtin":
            assert sys._is_gil_enabled() == initial
            sys.exit(0)
        convert()
        convert()
        assert len(reads) == (4 if mode == "concurrent" else 2), reads
    """
    subprocess.run([sys.executable, "-I", "-B", "-c", dedent(script), mode],
                   timeout=45, check=True)


def test_fractional_fixed_offset_only_rejects_inexact_valid_rows():
    zone = timezone(timedelta(milliseconds=500))
    for values in ([], [None, None]):
        result = Pddt(values, unit="s").tz_localize(zone)
        assert result.tz is zone and result.unit == "s"
        assert result.isna().tolist() == [True] * len(values)
    with pytest.raises(ValueError, match=r"result\[1\]"):
        Pddt([None, 0], unit="s").tz_localize(zone)
    exact = Pddt([None, 0], unit="ms").tz_localize(zone)
    assert exact.asi8.tolist() == [-(2**63), -500]


@pytest.mark.parametrize("tick,seconds", [(-(2**63) + 1, 1), (-(2**63) + 1, 2), (2**63 - 1, -1)])
def test_fixed_offset_rejects_nat_collision_and_overflow(tick, seconds):
    source = Pddt([tick], unit="s")
    with pytest.raises(OverflowError, match=r"result\[0\]"):
        source.tz_localize(timezone(timedelta(seconds=seconds)))
    assert source.asi8.tolist() == [tick]


def test_named_zero_offset_retains_target_identity():
    zone = timezone(timedelta(0), "desk")
    result = Pddt([0], unit="s").tz_localize(zone)
    assert result.tz is zone and result.tz.tzname(None) == "desk"
