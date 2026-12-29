"""Shared period grids, regional edges and argument diagnostics."""
from datetime import datetime, timedelta, timezone, tzinfo
from importlib.resources import files
from pathlib import Path
from zoneinfo import TZPATH, ZoneInfo

import numpy as np
import polars as pl
import pytest

from rstimes import Pddt, Pldt, Pydt

pytestmark = [pytest.mark.pandas, pytest.mark.polars]


def zoned(values, zone):
    return Pddt(values).tz_localize("UTC").tz_convert(zone)


@pytest.mark.parametrize("fraction,unit", [("600000", "s"), ("999600", "ms")])
def test_fall_back_carry_uses_real_candidates(fraction, unit):
    values = np.array(["2024-11-03T05:59:59." + fraction], dtype="datetime64[us]")
    source = zoned(values, ZoneInfo("America/New_York"))
    assert source[0].fold == 0
    for result in (source.ceil(unit), source.round(unit)):
        assert result.asi8.tolist() == [1730617200000000]  # 07:00 UTC
    nearest = source.snap(unit)
    assert nearest.asi8.tolist() == [1730613600000000]  # 06:00 UTC
    assert nearest[0].fold == 1


@pytest.mark.parametrize("size", [1, 16384])
@pytest.mark.parametrize("from_file", [False, True])
def test_whole_second_zone_does_not_require_python_year(size, from_file):
    key = "Asia/Shanghai"
    zone = ZoneInfo(key)
    if from_file:
        path = next((Path(root) / key for root in TZPATH if (Path(root) / key).is_file()), None)
        if path is None:
            path = files("tzdata.zoneinfo").joinpath("Asia", "Shanghai")
        with path.open("rb") as stream:
            zone = ZoneInfo.from_file(stream, key=key)
    values = np.full(size, "12000-01-01T00:00:00.123456", dtype="datetime64[us]")
    source = zoned(values, zone)
    assert source.tz is zone
    for result in (source.floor("ms"), source.fsp(3), source.to_start_of("ms")):
        assert result.tz is zone
        np.testing.assert_array_equal(result.asi8, values.view("i8") - 456)
    np.testing.assert_array_equal(source.to_end_of("ms").asi8, values.view("i8") + 543)
    assert source.millisecond.tolist() == [123] * size
    assert source.add(0) is source and source.sub(0) is source
    assert source.fsp(9) is source
    assert not source.is_start_of("ms").any()
    assert source.is_future().all() and not source.is_past().any()


def test_subsecond_zone_and_user_callbacks_stay_observable():
    values = np.array([600], dtype="datetime64[us]")
    shifted = zoned(values, timezone(timedelta(microseconds=500)))
    assert shifted.millisecond.tolist() == [1]
    assert shifted.floor("ms").asi8.tolist() == [500]

    class Regional(ZoneInfo):
        def fromutc(self, value):
            raise RuntimeError("regional callback")

    class Custom(tzinfo):
        def utcoffset(self, value):
            return timedelta(0)

        def dst(self, value):
            return timedelta(0)

        def fromutc(self, value):
            raise RuntimeError("regional callback")

    for zone in (Regional("Asia/Shanghai"), Custom()):
        source = zoned(values, zone)
        with pytest.raises(RuntimeError, match="regional callback"):
            source.floor("ms")
        with pytest.raises(RuntimeError, match="regional callback"):
            _ = source.millisecond


def test_finer_boundaries_keep_boolean_shape_and_fractional_floor_is_lossless():
    zone = ZoneInfo("Asia/Shanghai")
    seconds = zoned(np.array([-1, "NaT", 1], dtype="datetime64[s]"), zone)
    for flags in (seconds.is_start_of("ms"), seconds.is_end_of("ms")):
        assert flags.tolist() == [True, False, True] and flags.dtype == np.dtype(bool)
    millis = zoned(np.array([5, 3], dtype="datetime64[ms]"), zone)
    with pytest.raises(ValueError, match=r"result\[1\].*finer unit"):
        millis.floor("2500us")


@pytest.mark.parametrize("method", ["is_past", "is_future"])
def test_clock_failure_at_first_present_row(method, monkeypatch, request):
    import rstimes._core.localization as zones

    calls = []

    def fail():
        calls.append(1)
        raise RuntimeError("clock failure")

    zones._named_timezone.cache_clear()
    request.addfinalizer(zones._named_timezone.cache_clear)
    monkeypatch.setattr(zones, "local_timezone", fail)
    for values in ([], [None, None]):
        assert getattr(Pddt(values), method)().tolist() == [False] * len(values)
    assert not calls
    with pytest.raises(RuntimeError, match="clock failure") as raised:
        getattr(Pddt([None, None, "2000-01-01"]), method)()
    assert calls == [1]
    assert "result[2]" in " ".join(raised.value.__notes__)


def test_single_representable_edge_of_regional_week():
    value = Pydt(9999, 12, 27, tzinfo="America/New_York")
    assert value.to_start_of("W") == value and value.is_start_of("W")
    assert not value.is_end_of("W")
    with pytest.raises(OverflowError):
        value.to_end_of("W")


def test_calendar_only_operations_preserve_clock_and_skip_offset_queries():
    value = Pydt(2024, 5, 7, 15, 30, 1, 123456, tzinfo="America/New_York")
    for result, day in [(value.to_first_of("M"), 1), (value.to_last_of("M"), 31)]:
        assert result.day == day and result.time() == value.time()

    class Explodes(tzinfo):
        def utcoffset(self, value):
            raise RuntimeError("offset called")

    value = Pydt(2024, 5, 1, tzinfo=Explodes())
    assert value.is_first_of("M") and not value.is_last_of("M")
    for predicate in (value.is_start_of, value.is_end_of):
        with pytest.raises(RuntimeError, match="offset called"):
            predicate("M")


def test_half_even_epoch_day_and_exact_grids():
    class Event(Pydt):
        pass

    for day, expected in [(-1, 0), (0, 0), (1, 2), (2, 2)]:
        epoch = datetime(1970, 1, 1)
        date = epoch + timedelta(days=day)
        value = Event(date.year, date.month, date.day, 12)
        assert value.round("D") == epoch + timedelta(days=expected)
        assert type(value.round("D")) is Event
        assert value.snap("D") == date + timedelta(days=1)
        assert value.ceil("h") is value
        for unit in ("us", "ns"):
            assert value.round(unit) is value and value.to_end_of(unit) is value


@pytest.mark.parametrize("column", [Pddt, Pldt])
@pytest.mark.parametrize("year", [10**12, 10**17])
def test_empty_calendar_does_not_evaluate_wide_year(column, year):
    assert len(column.fromdayofyear(year, 1, size=0)) == 0
    assert len(column.fromisocalendar(year, 1, 1, size=0)) == 0
    with pytest.raises(ValueError):
        column.fromdayofyear(year, 0, size=0)
    with pytest.raises(TypeError):
        column.fromdayofyear(True, 1, size=0)
    with pytest.raises(ValueError):
        column.fromdayofyear([2024], 1, size=0)
    with pytest.raises(ValueError, match="ambiguous"):
        column.fromdayofyear(year, 1, size=0, tz="America/New_York", ambiguous=[True])


class Hostile(str):
    def __repr__(self):
        raise AssertionError("user display hook")


@pytest.mark.parametrize("token", ["\ud800", "x\ud800y", Hostile("x\ud800y"), "\ud800" + "x"*10000])
def test_period_surrogate_is_bounded_and_owned(token):
    for source in (Pydt(2024, 1, 1), Pddt([]), Pldt([]), pl.col("x").pldt):
        for method in ("to_start_of", "to_end_of", "to_first_of", "to_last_of",
                       "is_start_of", "is_end_of", "is_first_of", "is_last_of", "snap"):
            with pytest.raises(ValueError) as raised:
                getattr(source, method)(token)
            error = raised.value
            assert not isinstance(error, UnicodeEncodeError)
            message = str(error)
            assert method + "()" in message and "unit=" in message and r"\ud800" in message
            assert len(message) < 240
            if len(token) > 96:
                assert "length 10001" in message


def test_rounding_labels_frequency():
    for source in (Pydt(2024, 1, 1), Pddt([]), Pldt([]).pldt, pl.col("x").pldt):
        for method in ("round", "ceil", "floor"):
            with pytest.raises(ValueError, match="freq=") as raised:
                getattr(source, method)("\ud800")
            assert "unit=" not in str(raised.value)


def test_expression_projections_and_validity():
    minimum = -(1 << 63)
    dtype = pl.Datetime("ms", "Asia/Shanghai")
    frame = pl.DataFrame({
        "x": pl.Series([minimum, None, -1]).cast(dtype),
        "day": pl.Series([0, None, 1]).cast(pl.Date),
        "year": [1970, None, 1971],
    })
    x = pl.col("x").pldt
    for expr, name, result_type, expected in [
        (x.to_end_of("ms"), "x", dtype, [minimum, None, -1]),
        (x.is_start_of("ms"), "x", pl.Boolean, [True, False, True]),
        (x.floor("ms"), "x", dtype, [minimum, None, -1]),
        (x.millisecond, "x", pl.Int64, [minimum % 1000, None, 999]),
        (pl.col("day").pldt.floor("ms"), "day", pl.Datetime("ms"), [0, None, 86400000]),
        (pl.col("year").pldt.fromdayofyear(1), "year", pl.Datetime("us"), [0, None, 31536000000000]),
    ]:
        assert isinstance(expr, pl.Expr)
        plan = frame.lazy().select(expr)
        assert plan.collect_schema() == pl.Schema({name: result_type})
        for output in (frame.select(expr), plan.collect(), plan.collect(engine="streaming")):
            assert output.columns == [name] and output[name].dtype == result_type
            assert output[name].to_physical().to_list() == expected
