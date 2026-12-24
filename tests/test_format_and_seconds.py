"""Independent calendar, protocol and binary64 checks for shared output."""
from datetime import datetime, timedelta, timezone, tzinfo
from fractions import Fraction
from zoneinfo import ZoneInfo

import numpy as np
import pytest

from rstimes import Pydt

pytestmark = pytest.mark.core


@pytest.mark.pandas
@pytest.mark.polars
@pytest.mark.parametrize("year", [-10000, -1000, -999, -1, 0, 1, 999, 1000, 9999, 10000])
def test_signed_year_in_all_text_outputs(year):
    from rstimes import Pddt, Pldt

    spelling = ("-" if year < 0 else "") + f"{abs(year):04}"
    tick = int(np.datetime64(spelling + "-01-01", "us").astype("int64"))
    for column in (Pddt([tick], unit="us"), Pldt([tick], unit="us")):
        assert column.strftime("%Y-%m-%d")[0] == spelling + "-01-01"
        assert column.ctime()[0].endswith(" Jan  1 00:00:00 " + spelling)
        assert column.isoformat()[0] == spelling + "-01-01T00:00:00"
        if year == 0:
            assert column.strftime("%Y|%G-%V-%u")[0] == "0000|-0001-52-6"
        if not 1 <= year <= 9999:
            with pytest.raises(OverflowError):
                column.strftime("%A %Y")


@pytest.mark.pandas
@pytest.mark.polars
def test_calendar_year_and_iso_year_use_local_carrier():
    from rstimes import Pddt, Pldt

    zone = ZoneInfo("Europe/Paris")
    instant = datetime(2023, 12, 31, 23, 30, tzinfo=timezone.utc)
    expected = datetime(2024, 1, 1).strftime("%A") + " 2024 2024"
    for column in (Pddt([instant], tz=zone), Pldt([instant], tz=zone)):
        assert column.strftime("%A %Y %G")[0] == expected


@pytest.mark.parametrize("mode", ["child", "instance", "class"])
def test_single_calendar_protocol(mode, monkeypatch):
    calls = []

    def calendar(self):
        calls.append(self)
        return datetime(2023, 12, 31).timetuple()

    class TradingDate(Pydt):
        timetuple = calendar

    value = (TradingDate if mode == "child" else Pydt)(2024, 1, 1, microsecond=123456)
    if mode == "instance":
        value.__dict__["timetuple"] = lambda: calendar(value)
    elif mode == "class":
        monkeypatch.setattr(Pydt, "timetuple", calendar)
    for fmt, expected in [
        ("%Y-%m-%d %G-W%V-%u", "2023-12-31 2023-W52-7"),
        ("%A %Y-%m-%d %G", datetime(2023, 12, 31).strftime("%A") + " 2023-12-31 2023"),
        ("%Y %f", "2023 123456"),
    ]:
        calls.clear()
        assert value.strftime(fmt) == expected
        assert len(calls) == 1 and calls[0] is value

    failure = LookupError("calendar")

    def fail():
        raise failure

    value.__dict__["timetuple"] = fail
    with pytest.raises(LookupError) as observed:
        value.strftime("%Y-%m-%d")
    assert observed.value is failure


@pytest.mark.parametrize("year, month, day", [(1, 1, 1), (2024, 1, 1), (2024, 12, 30)])
def test_mixed_calendar_and_iso_year(year, month, day):
    plain = datetime(year, month, day)
    value = Pydt(year, month, day)
    iso = plain.isocalendar()
    weekday = plain.strftime("%a")
    assert value.strftime("%A") == plain.strftime("%A")
    assert value.strftime("%Y-%m-%d %a") == f"{year:04}-{month:02}-{day:02} {weekday}"
    assert value.strftime("%G-W%V %a") == f"{iso.year:04}-W{iso.week:02} {weekday}"
    assert value.strftime("%%Y %%G %a") == f"%Y %G {weekday}"
    assert value.strftime("\ud800%a %Y") == f"\ud800{weekday} {year:04}"


def test_mixed_summer_zone_and_fraction():
    zone = ZoneInfo("America/New_York")
    value = Pydt(2024, 7, 1, 12, microsecond=123456, tzinfo=zone)
    weekday = datetime(2024, 7, 1).strftime("%a")
    assert value.strftime("%Y %a %z %Z %f%.3f%.0f") == f"2024 {weekday} -0400 EDT 123456.123"


def test_mixed_zone_callbacks_use_original_receiver():
    calls = []

    class Spy(tzinfo):
        def dst(self, dt):
            calls.append(("dst", dt))
            return timedelta(0)

        def utcoffset(self, dt):
            calls.append(("offset", dt))
            return timedelta(hours=1)

        def tzname(self, dt):
            calls.append(("name", dt))
            return "\ud800%Y"

    value = Pydt(1, 1, 1, tzinfo=Spy())
    weekday = datetime(1, 1, 1).strftime("%a")
    calls.clear()
    assert value.strftime("%Y %a") == f"0001 {weekday}"
    assert len(calls) == 1 and calls[0][0] == "dst" and calls[0][1] is value
    calls.clear()
    assert value.strftime("%Y %a %z %Z %Z") == f"0001 {weekday} +0100 \ud800%Y \ud800%Y"
    assert sorted(name for name, _ in calls) == ["dst", "name", "offset"]
    assert all(receiver is value for _, receiver in calls)


def test_dynamic_dst_and_stored_fraction():
    calls = []

    class Spy(tzinfo):
        def dst(self, value):
            calls.append("dst")
            return timedelta(0)

        def utcoffset(self, value):
            calls.append("offset")
            return timedelta(microseconds=-1)

        def tzname(self, value):
            calls.append("name")
            return "zone%Y"

    value = Pydt(1, 1, 1, microsecond=5, tzinfo=Spy())
    calls.clear()
    assert value.strftime("%Y-%m-%d") == "0001-01-01"
    assert calls == ["dst"]
    calls.clear()
    assert value.strftime("%Y|%z|%Z|%f") == "0001|-000000.000001|zone%Y|000005"
    assert sorted(calls) == ["dst", "name", "offset"]


@pytest.mark.pandas
def test_escapes_offsets_surrogate_and_host_flags():
    from rstimes import Pddt

    zone = timezone(timedelta(microseconds=-1), "\ud800")
    value = Pydt(1, 1, 1, tzinfo=zone)
    column = Pddt(["0001-01-01"], tz=zone, unit="us")
    for fmt, expected in [("%%Y|%%%Y", "%Y|%0001"), ("日期\0%Y", "日期\0" + "0001"),
                          ("%z", "-000000.000001"), ("%Z", "\ud800"),
                          ("\ud800%Y", "\ud8000001")]:
        assert value.strftime(fmt) == expected
        assert column.strftime(fmt)[0] == expected
    assert column.strftime("%Z").dtype == object
    for fmt in ("%04Y", "%-Y", "%EY"):
        try:
            expected = datetime(1, 1, 1).strftime(fmt)
        except ValueError:
            with pytest.raises(ValueError):
                value.strftime(fmt)
        else:
            assert value.strftime(fmt) == expected
    with pytest.raises(ValueError):
        value.strftime("%A %.10f")


@pytest.mark.pandas
def test_zone_second_cache_retains_row_fraction_and_fold():
    from rstimes import Pddt

    zone = ZoneInfo("America/New_York")
    ticks = [-876543211, -12345679, 123456789, 987654321,
             1730611800123456789, 1730615400987654321]
    stamps = Pddt(ticks, unit="ns", tz=zone)
    expected = []
    for tick in ticks:
        second, nanos = divmod(tick, 10**9)
        local = datetime.fromtimestamp(second, zone)
        expected.append(local.strftime("%Y %H:%M:%S %z %Z ") + f"{nanos:09}")
    assert stamps.strftime("%Y %H:%M:%S %z %Z %f").tolist() == expected


@pytest.mark.pandas
def test_live_pandas_dtype():
    import pandas as pd
    from rstimes import Pddt

    for data in [[], [None], [0, None]]:
        column = Pddt(data, unit="us")
        with pd.option_context("mode.string_storage", "python"):
            dtype = pd.DatetimeIndex([]).strftime("%Y").dtype
            for fmt in ["%Y", "%f", "%A %Y"]:
                result = column.strftime(fmt)
                assert result.dtype == dtype
                if data:
                    assert type(result[-1]) is float and np.isnan(result[-1])
        assert column.strftime("%f").dtype == pd.DatetimeIndex([]).strftime("%Y").dtype


@pytest.mark.pandas
@pytest.mark.polars
@pytest.mark.parametrize("unit,denominator", [("s", 1), ("ms", 1000), ("us", 10**6), ("ns", 10**9)])
def test_exact_seconds(unit, denominator):
    from rstimes import Pddt, Pldt

    ticks = [sign * n for sign in (-1, 1) for n in (5, 2**53 - 1, 2**53, 2**53 + 1)]
    if unit == "us":
        ticks.extend([-62135596800000000, 253402300799999999])
        ticks.extend(range(1704067200000000, 1704067200001000))
        for tick in ticks:
            value = Pydt.fromdatetime(datetime(1970, 1, 1) + timedelta(microseconds=tick))
            assert value.toseconds().hex() == float(Fraction(tick, denominator)).hex()
    expected = [float(Fraction(tick, denominator)).hex() for tick in ticks]
    columns: list[Pddt | Pldt] = [Pddt(ticks + [None], unit=unit, tz="UTC")]
    if unit != "s":
        columns.append(Pldt(ticks + [None], unit=unit, tz="UTC"))
    for column in columns:
        for result in (column.toseconds(), column.timestamp()):
            assert [float(v).hex() for v in result[:-1]] == expected
            assert result[-1] is None or np.isnan(result[-1])


@pytest.mark.polars
def test_expr_all_exits_and_validity():
    import polars as pl
    from rstimes import Pldt

    frame = pl.DataFrame({"t": Pldt([999, None], unit="ns", tz="UTC")})
    for method, args, dtype, expected in [
        ("strftime", ("%Y %f",), pl.String, "1970 000000999"),
        ("isoformat", (), pl.String, "1970-01-01T00:00:00.000000999+00:00"),
        ("ctime", (), pl.String, "Thu Jan  1 00:00:00 1970"),
        ("toseconds", (), pl.Float64, 0.000000999),
        ("timestamp", (), pl.Float64, 0.000000999),
    ]:
        expr = getattr(getattr(pl.col("t"), "pldt"), method)(*args)
        lazy = frame.lazy().select(expr)
        assert lazy.collect_schema() == {"t": dtype}
        for output in [frame.select(expr), lazy.collect(), lazy.collect(engine="streaming")]:
            assert output.columns == ["t"] and output.dtypes == [dtype]
            assert output["t"].to_list() == [expected, None]
    for fmt in ("%A", "\ud800"):
        with pytest.raises(ValueError):
            getattr(pl.col("t"), "pldt").strftime(fmt)


@pytest.mark.pandas
def test_actual_zoneinfo_rules_and_live_subclass():
    from importlib import resources
    from rstimes import Pddt

    with resources.files("tzdata.zoneinfo").joinpath("UTC").open("rb") as stream:
        zone = ZoneInfo.from_file(stream, key="Asia/Shanghai")
    source = Pddt([0], unit="us", tz=zone)
    assert source.tz is zone
    assert source.strftime("%H %z %Z")[0] == "00 +0000 UTC"
    wide = Pddt([253402300800000001], unit="us", tz=zone)
    assert wide.strftime("时间%f")[0] == "时间000001"

    calls = []

    class Live(ZoneInfo):
        def fromutc(self, value):
            calls.append("fromutc")
            return super().fromutc(value)

        def tzname(self, value):
            calls.append("tzname")
            return str(value.microsecond)

    column = Pddt([1, 2], unit="us", tz=Live("UTC"))
    calls.clear()
    assert column.strftime("%Z %f").tolist() == ["1 000001", "2 000002"]
    assert calls == ["fromutc", "tzname"] * 2
    calls.clear()
    assert column.strftime("%f").tolist() == ["000001", "000002"]
    assert calls == ["fromutc"] * 2


@pytest.mark.pandas
def test_subsecond_offset_is_not_truncated_to_input_resolution():
    from rstimes import Pddt

    zone = timezone(timedelta(microseconds=-5))
    column = Pddt([0, None], unit="s", tz=zone)
    assert column.toseconds()[0].hex() == float(Fraction(-5, 10**6)).hex()
    assert column.timestamp()[0].hex() == 0.0.hex()
    assert column.strftime("%Y %f %z")[0] == "1969 999995 -000000.000005"
    scalar = Pydt(1970, 1, 1, tzinfo=zone)
    assert scalar.toseconds(utc=True).hex() == float(Fraction(5, 10**6)).hex()


@pytest.mark.pandas
def test_native_fixed_batch_reuses_only_day_invariants():
    import pandas as pd
    from rstimes import Pddt

    ticks = [-1, 0, 1, None, 2, 86_400_000_000] * 3000
    zone = timezone(timedelta(microseconds=-1), "东")
    column = Pddt(ticks, unit="us", tz=zone)
    for fmt in ["%Y-%m-%d %Z", "%H:%M:%S.%f", "%j %G-%V-%u", ""]:
        actual = column.strftime(fmt)
        expected = [
            (datetime(1970, 1, 1, tzinfo=zone) + timedelta(microseconds=tick - 1)).strftime(fmt)
            if tick is not None else None
            for tick in ticks[:6]
        ]
        assert [None if pd.isna(item) else item for item in actual] == expected * 3000


@pytest.mark.parametrize("mode", ["exact", "child", "instance"])
@pytest.mark.parametrize("month,day,fold", [(1, 1, 0), (7, 1, 0), (11, 3, 0), (11, 3, 1)])
def test_fallback_zone_uses_source_instant(mode, month, day, fold):
    class Child(Pydt):
        pass

    zone = ZoneInfo("America/New_York")
    cls = Child if mode == "child" else Pydt
    value = cls(2024, month, day, 1, 30, tzinfo=zone, fold=fold)
    reference = datetime(2024, month, day, 1, 30, tzinfo=zone, fold=fold)
    if mode == "instance":
        value.__dict__["timetuple"] = reference.timetuple
    for fmt in ("%A %Y %z %Z", "%z %Z %Y", "%Z %:z %z %Z"):
        assert value.strftime(fmt) == reference.strftime(fmt)


def test_fallback_calendar_and_zone_have_independent_receivers():
    calls = []

    class IdentityZone(tzinfo):
        def utcoffset(self, dt):
            calls.append(("offset", dt))
            return timedelta(hours=dt.month)

        def tzname(self, dt):
            calls.append(("name", dt))
            return f"{dt.year}%Y\ud800"

        def dst(self, dt):
            return timedelta(0)

    class Child(Pydt):
        def timetuple(self):
            calls.append(("calendar", self))
            return datetime(2023, 12, 31).timetuple()

        def utcoffset(self):
            raise AssertionError("datetime.strftime queries the stored zone")

        def tzname(self):
            raise AssertionError("datetime.strftime queries the stored zone")

    for zone in (IdentityZone(), None):
        value = Child(2024, 7, 1, microsecond=5, tzinfo=zone)
        calls.clear()
        expected = "2023 2023 000005 "
        if zone is not None:
            expected += "+0700|2024%Y\ud800|+0700|2024%Y\ud800"
        else:
            expected += "|||"
        assert value.strftime("%Y %G %f %z|%Z|%z|%Z") == expected
        assert [item[0] for item in calls] == (
            ["calendar", "offset", "name"] if zone is not None else ["calendar"]
        )
        assert all(receiver is value for _, receiver in calls)


@pytest.mark.parametrize("directive", ["%Z", "%z"])
def test_fallback_zone_callbacks_are_lazy_and_preserve_exception(directive):
    failure = LookupError(directive)
    calls = []

    class Spy(tzinfo):
        def dst(self, dt):
            calls.append("dst")
            return timedelta(0)

        def utcoffset(self, dt):
            calls.append("%z")
            raise failure

        def tzname(self, dt):
            calls.append("%Z")
            raise failure

    value = Pydt(2024, 7, 1, tzinfo=Spy())
    calls.clear()
    assert value.strftime("%Y %%z %%Z") == "2024 %z %Z"
    assert calls == ["dst"]
    calls.clear()
    with pytest.raises(LookupError) as observed:
        value.strftime("%A " + directive)
    assert observed.value is failure
    assert calls == ["dst", directive]


def test_fallback_percent_surrogate_and_format_dispatch():
    value = Pydt(2024, 7, 1, tzinfo=timezone(timedelta(0), "%Z\ud800%Y"))
    assert value.strftime("%Y|%Z|%%Z") == "2024|%Z\ud800%Y|%Z"

    class Child(Pydt):
        def strftime(self, format):
            return "called " + format

    assert format(Child(2024, 7, 1), "%Z") == "called %Z"


@pytest.mark.pandas
@pytest.mark.parametrize("year", ["-0001", "0000", "10000"])
def test_surrogate_zone_name_does_not_limit_native_years(year):
    import pandas as pd
    from rstimes import Pddt

    label = "东%Y\ud800%Z\0"
    zone = timezone(timedelta(0), label)
    tick = int(np.datetime64(year + "-01-01T00:00:00.123456", "us").astype("int64"))
    column = Pddt([tick, None], unit="us", tz=zone)
    result = column.strftime("%Z%Z|%%Z|%Y|%f|%z|%Z")
    assert result[0] == label * 2 + "|%Z|" + year + "|123456|+0000|" + label
    assert result.dtype == object and pd.isna(result[1])
    assert column.strftime("%Z")[0] == label
    assert column.strftime("%%Z").dtype == pd.DatetimeIndex([]).strftime("%Y").dtype
    with pytest.raises(OverflowError):
        column.strftime("%A %Z")


@pytest.mark.pandas
def test_dynamic_zone_reuses_one_name_per_valid_row():
    import pandas as pd
    from rstimes import Pddt

    calls = []

    class Live(ZoneInfo):
        def tzname(self, dt):
            calls.append(dt.microsecond)
            return "\ud800%Z" if len(calls) == 1 else "second%Y"

    column = Pddt([1, None, 2], unit="us", tz=Live("UTC"))
    calls.clear()
    assert column.strftime("%%Z")[0] == "%Z"
    assert not calls
    result = column.strftime("%Z|%f|%Z")
    assert calls == [1, 2]
    assert result.dtype == object and pd.isna(result[1])
    assert result[0] == "\ud800%Z|000001|\ud800%Z"
    assert result[2] == "second%Y|000002|second%Y"


@pytest.mark.parametrize("mode", ["child", "instance"])
@pytest.mark.parametrize("calendar", [
    (2024, month, 1, 12, 34, 0, 0, 1, -1) for month in (0, 13, -1, "Jan")
] + [(2024, 1), None])
@pytest.mark.parametrize("fmt", ["%H:%M", "%Y", "%G", "%Y %.3f", "%f", "%.3f", "%.0f"])
def test_custom_calendar_system_validation(mode, calendar, fmt):
    calls = []

    class Child(Pydt):
        def timetuple(self):
            calls.append(self)
            return calendar

    value = (Child if mode == "child" else Pydt)(2024, 1, 1, microsecond=123456)
    if mode == "instance":
        value.__dict__["timetuple"] = lambda: Child.timetuple(value)

    reference = fmt.replace("%.3f", ".123").replace("%.0f", "")
    try:
        expected = datetime.strftime(value, reference)
    except (TypeError, ValueError) as error:
        calls.clear()
        with pytest.raises(type(error)) as observed:
            value.strftime(fmt)
        assert observed.value.args == error.args
    else:
        calls.clear()
        assert value.strftime(fmt) == expected
    assert len(calls) == 1 and calls[0] is value
