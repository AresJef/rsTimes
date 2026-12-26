"""Regional wall boundaries and fixed-zone epoch conversion."""
import pytest
import pickle
import re
from datetime import datetime, timedelta, timezone, tzinfo
from rstimes import Pydt, _native, Configs, parse_to_epoch, parse_str
from rstimes._core.localization import _UTC_ALIASES, fixed_offset_to_iana, named_timezone
from zoneinfo import ZoneInfo

pytestmark = pytest.mark.core


def test_havana_midnight_only_clock_snap_expands_both_occurrences():
    first = datetime(2024, 11, 3, 4, tzinfo=timezone.utc)
    second = first + timedelta(hours=1)
    pydt = Pydt(2024, 11, 3, tzinfo="America/Havana", fold=1)
    assert not pydt.is_start_of("D")
    assert pydt.to_start_of("D").astimezone(timezone.utc) == first
    assert pydt.snap("D").astimezone(timezone.utc) == first
    assert pydt.snap("h").astimezone(timezone.utc) == second


@pytest.mark.parametrize("backend", [
    pytest.param("pandas", marks=pytest.mark.pandas),
    pytest.param("polars", marks=pytest.mark.polars),
])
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


@pytest.mark.polars
def test_utc_aliases_and_fixed_zone_names_agree_with_native_rules():
    pytest.importorskip("polars")
    from rstimes._pldt.tz import prepare_timezone

    assert len(_UTC_ALIASES) == 17
    assert _UTC_ALIASES == frozenset(_native._utc_aliases())
    for alias in _UTC_ALIASES:
        assert named_timezone(alias.upper()) is timezone.utc
        assert prepare_timezone(alias.upper()).key == "UTC"
        assert _native._pldt_named_zone_context(alias.upper()).fixed_seconds == 0
    for hour in range(-23, 24):
        tz = timezone(timedelta(hours=hour))
        offset = hour * 3_600_000_000
        name = fixed_offset_to_iana(offset)
        assert name == _native._fixed_offset_to_iana(offset)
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


@pytest.mark.parametrize("offset", [1, -(2**63) - 1, 2**63, -(10**100), 10**100])
def test_fixed_offset_to_iana_rejects_unsupported_integers_without_overflow(offset):
    assert _native._fixed_offset_to_iana(offset) is None
    assert fixed_offset_to_iana(offset) is None


def test_scalar_regional_boundary_at_year_one_preserves_wall_capacity():
    zone = ZoneInfo("Asia/Shanghai")
    value = Pydt(1, 1, 1, 2, tzinfo=zone)
    expected = datetime(1, 1, 1)
    assert value.to_start_of("D").replace(tzinfo=None) == expected
    assert value.snap("D").replace(tzinfo=None) == expected
    assert value.floor("D").replace(tzinfo=None) == expected


@pytest.mark.pandas
def test_exact_zone_boundaries_preserve_both_datetime_endpoints():
    pytest.importorskip("pandas")
    from rstimes import Pddt

    early = Pydt(1, 1, 1, 12, tzinfo="Asia/Shanghai")
    assert early.to_start_of("D").year == early.snap("D").year == 1
    assert early.to_end_of("D").replace(tzinfo=None) == datetime(1, 1, 1, 23, 59, 59, 999999)
    early_column = Pddt([early], unit="us")
    for method in ("snap", "to_start_of"):
        with pytest.raises(OverflowError, match="UTC years 1 through 9999"):
            getattr(early_column, method)("D")
    assert early_column.to_end_of("D").asi8.tolist() == [-62_135_539_543_000_001]

    late = Pydt(9999, 12, 31, tzinfo="America/New_York")
    assert late.snap("D") == late.to_start_of("D") == late
    assert late.to_end_of("D").replace(tzinfo=None) == datetime.max
    late_column = Pddt([late], unit="us")
    assert late_column.snap("D").asi8.tolist() == late_column.to_start_of("D").asi8.tolist()
    with pytest.raises(OverflowError, match="UTC years 1 through 9999"):
        late_column.to_end_of("D")


@pytest.mark.polars
def test_native_regional_boundary_still_checks_the_jiff_utc_endpoint():
    pytest.importorskip("polars")
    from rstimes import Pldt

    value = Pldt(["9999-12-30 12:00"], tz="America/New_York", unit="us")
    assert value.to_start_of("D").to_physical().to_list() == [253_402_146_000_000_000]
    for method in ("snap", "to_end_of"):
        with pytest.raises(OverflowError, match="native timezone backend range"):
            getattr(value, method)("D")


@pytest.mark.pandas
@pytest.mark.polars
def test_distinct_dst_snap_matches_utc_start_distances_in_both_columns():
    pytest.importorskip("pandas")
    pl = pytest.importorskip("polars")
    from rstimes import Pddt, Pldt

    utc = timezone.utc
    zone = ZoneInfo("America/New_York")
    epoch = datetime(1970, 1, 1, tzinfo=utc)
    anchors = (datetime(2024, 3, 9, tzinfo=utc), datetime(2024, 11, 2, tzinfo=utc))
    values = [anchor + timedelta(minutes=37 * i) for anchor in anchors for i in range(128)]
    assert len(values) == len(set(values))
    expected = []
    for instant in values:
        local = instant.astimezone(zone)
        lower = local.replace(hour=0, minute=0, second=0, microsecond=0, fold=0)
        upper = lower + timedelta(days=1)
        left, right = (value.astimezone(utc) for value in (lower, upper))
        winner = left if instant - left < right - instant else right
        expected.append((winner - epoch) // timedelta(microseconds=1))

    dates = Pddt(values, unit="us", name="stamp").tz_convert(zone)
    series = Pldt(values, unit="us", name="stamp").tz_convert(zone)
    assert dates.snap("D").asi8.tolist() == expected
    assert series.snap("D").to_physical().to_list() == expected
    expression = pl.col("stamp").pldt.snap("D")
    frame = pl.DataFrame({"stamp": series})
    lazy = frame.lazy().select(expression)
    assert lazy.collect_schema()["stamp"] == series.dtype
    assert frame.select(expression)["stamp"].to_physical().to_list() == expected
    assert lazy.collect(engine="streaming")["stamp"].to_physical().to_list() == expected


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
    with pytest.raises(ValueError) as caught:
        Pydt(2024, 1, 15).diff(Pydt(2024, 1, 1), unit)
    assert type(caught.value) is ValueError
    message = str(caught.value)
    prefix = f"Pydt.diff(): unit={unit!r}:"
    assert message.startswith(prefix)
    units = set(re.findall(r"\b(?:[YyQqMWwDdhHmSs]|min|[munpfaµμ]s)\b", message[len(prefix):]))
    assert units == {"Y", "Q", "M", "W", "D", "h", "m", "min", "s", "ms", "us"}


@pytest.mark.parametrize("fold", [0, 1])
def test_dublin_clock_boundary_preserves_the_actual_occurrence(fold):
    source = Pydt(2024, 10, 27, 1, 30, tzinfo="Europe/Dublin", fold=fold)
    expected = datetime(2024, 10, 27, fold, tzinfo=timezone.utc)
    assert source.to_start_of("h").astimezone(timezone.utc) == expected
    assert source.to_end_of("h").astimezone(timezone.utc) == expected + timedelta(hours=1, microseconds=-1)
    assert source.floor("h").astimezone(timezone.utc) == expected


@pytest.mark.parametrize("operation", ["add", "to_day"])
@pytest.mark.parametrize("fail", [False, True])
def test_scalar_calendar_movement_roundtrips_fold_zero_before_reading_fold_one(operation, fail):
    events = []
    marker = LookupError("real fromutc callback")
    offset = timedelta(hours=2)

    class Zone(tzinfo):
        def utcoffset(self, value):
            events.append(("offset", value.fold))
            return offset

        def dst(self, value):
            return timedelta(0)

        def fromutc(self, value):
            events.append(("fromutc", value.fold))
            if fail:
                raise marker
            return value + offset

    zone = Zone()
    source = Pydt(2024, 1, 15, 12, tzinfo=zone)

    def move():
        return source.add(months=1) if operation == "add" else source.to_day(1)

    events.clear()
    if fail:
        with pytest.raises(LookupError) as caught:
            move()
        assert caught.value is marker
        assert events == [("offset", 0), ("fromutc", 0)]
    else:
        result = move()
        expected = (2, 15) if operation == "add" else (1, 16)
        assert (result.month, result.day, result.hour, result.fold) == (*expected, 12, 0)
        assert result.tzinfo is zone
        assert events == [("offset", 0), ("fromutc", 0), ("offset", 1), ("offset", 0)]


def test_scalar_calendar_movement_builtin_fromutc_early_return():
    events = []

    class Zone(tzinfo):
        def utcoffset(self, value):
            events.append(("offset", value.hour, value.fold))
            assert value.fold == 0
            return timedelta(hours=2)

        def dst(self, value):
            events.append(("dst", value.hour, value.fold))
            return timedelta(0)

    zone = Zone()
    assert Zone.fromutc is tzinfo.fromutc
    source = Pydt(2024, 1, 15, 12, tzinfo=zone)
    events.clear()
    result = source.add(months=1)
    assert (result.month, result.day, result.hour, result.fold) == (2, 15, 12, 0)
    assert result.tzinfo is zone
    assert events == [("offset", 12, 0), ("offset", 10, 0), ("dst", 10, 0), ("dst", 12, 0)]


def test_scalar_calendar_movement_and_boundary_stop_on_absent_fold_zero_offset():
    events = []

    class Zone(tzinfo):
        def utcoffset(self, value):
            events.append(("offset", value.fold))
            return None

        def fromutc(self, value):
            raise AssertionError("an absent offset must not reach fromutc")

    zone = Zone()
    source = Pydt(2024, 1, 15, 12, tzinfo=zone)
    for move, expected in (
        (lambda: source.add(months=1), (2, 15, 12)),
        (lambda: source.to_day(1), (1, 16, 12)),
        (lambda: source.to_start_of("D"), (1, 15, 0)),
    ):
        events.clear()
        result = move()
        assert (result.month, result.day, result.hour) == expected
        assert result.fold == 0 and result.tzinfo is zone
        assert events == [("offset", 0)]


def unix_days(year,month,day):
    y=year-1
    starts=[0,31,59,90,120,151,181,212,243,273,304,334]
    leap=year%4==0 and (year%100!=0 or year%400==0)
    return y*365+y//4-y//100+y//400+starts[month-1]+(1 if month>2 and leap else 0)+day-1-719162


@pytest.mark.parametrize('zone,offset',[('UTC',0),('Etc/GMT-8',28800),('Etc/GMT+5',-18000)])
@pytest.mark.parametrize('year',[1,2024,10000,25000])
@pytest.mark.parametrize('restore',[False,True])
def test_registered_fixed_rule_uses_native_ticks(zone,offset,year,restore):
    cfg=Configs();cfg.add_tzone(zone)
    if restore:cfg=pickle.loads(pickle.dumps(cfg))
    text=f'{year:04}-01-02 12:30:01.123456789 {zone}'
    expected=(unix_days(year,1,2)*86400+12*3600+30*60+1-offset)*10**9+123456789
    assert parse_to_epoch(text,unit='ns',cfg=cfg,ignoretz=False)==expected


@pytest.mark.parametrize('fold',[0,1])
def test_dynamic_region_keeps_its_date_and_fold_semantics(fold):
    cfg=Configs();cfg.add_tzone('America/New_York')
    default=datetime(2024,1,1,fold=fold)
    result=parse_to_epoch('2024-11-03 01:30 America/New_York',cfg=cfg,default=default,ignoretz=False)
    dt=datetime(2024,11,3,1,30,tzinfo=ZoneInfo('America/New_York'),fold=fold)
    diff=dt-datetime(1970,1,1,tzinfo=timezone.utc)
    assert result==(diff.days*86400+diff.seconds)*10**6


def test_string_output_still_uses_the_requested_zone_class():
    cfg=Configs();cfg.add_tzone('Etc/GMT-8')
    value=parse_str('2024-01-02 12:00 Etc/GMT-8',cfg=cfg,ignoretz=False)
    assert type(value.tzinfo) is ZoneInfo and value.tzinfo.key=='Etc/GMT-8'
