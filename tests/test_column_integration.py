"""Cross-lane regressions through the installed Wave B entry points."""
import copy
from datetime import datetime, timedelta, timezone
from inspect import signature
import pickle
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import polars as pl
import pytest

from rstimes import Delta, Pddt, Pldt, Pydt, _native
from rstimes._pldt import tz as pldt_tz
from rstimes_test_support.subproc import run_isolated_python

pytestmark = [pytest.mark.pandas, pytest.mark.polars, pytest.mark.dateutil]


def test_as_unit_uses_the_dedicated_eager_and_worker_paths(monkeypatch):
    calls = []

    def convert(source, target, unit, round_ok, *, entry):
        calls.append(entry)
        return _native._pldt_as_unit(source, target, unit, round_ok, entry=entry)

    monkeypatch.setattr(pldt_tz, "_pldt_as_unit", convert)
    source = pl.Series("stamp", [-1, None, 3000], dtype=pl.Int64).cast(pl.Datetime("ns", "UTC"))
    frame = source.to_frame()
    expr = pl.col("stamp").pldt.as_unit("us")
    plan = frame.lazy().select(expr)
    dtype = pl.Datetime("us", "UTC")
    assert plan.collect_schema()["stamp"] == dtype
    for result in (
        Pldt(source).as_unit("us"),
        source.pldt.as_unit("us"),
        frame.select(expr)["stamp"],
        plan.collect()["stamp"],
        plan.collect(engine="streaming")["stamp"],
    ):
        assert (result.name, result.dtype, result.to_physical().to_list()) == (
            "stamp", dtype, [-1, None, 3],
        )
    assert calls == ["Pldt.as_unit", "Series.pldt.as_unit"]
    with pytest.raises(TypeError, match="unexpected keyword"):
        _native._pldt_native(source, Pldt, "us", as_unit_entry="Pldt.as_unit")


@pytest.mark.parametrize("container", [Pddt, Pldt])
@pytest.mark.parametrize("start,day_change,expected", [
    (datetime(2024, 3, 9, 2, 30), 1, datetime(2024, 3, 10, 7, 30, tzinfo=timezone.utc)),
    (datetime(2024, 11, 4, 1, 30), -1, datetime(2024, 11, 3, 6, 30, tzinfo=timezone.utc)),
])
def test_calendar_arithmetic_and_fields_share_regional_resolution(container, start, day_change, expected):
    source = container([start, None], tz="America/New_York", unit="us")
    shifted = source + Delta(days=day_change)
    transformed = source.add(days=pd.Series([day_change, 0], dtype="Int64"))
    for result in (shifted, transformed):
        assert result[0].astimezone(timezone.utc) == expected
    if container is Pddt:
        assert pd.isna(shifted[1]) and pd.isna(transformed[1])
    else:
        assert shifted[1] is None and transformed[1] is None


@pytest.mark.parametrize("minutes,key", [
    (-13 * 60, None), (-12 * 60, "Etc/GMT+12"), (0, "UTC"),
    (14 * 60, "Etc/GMT-14"), (15 * 60, None), (90, None),
])
def test_fixed_offset_source_range_and_pandas_column(minutes, key):
    start = datetime(2024, 1, 1, tzinfo=timezone(timedelta(minutes=minutes)))
    index = pd.DatetimeIndex([start], name="stamp")
    if key is None:
        with pytest.raises(ValueError, match="cannot be represented"):
            Pldt.date_range(start, periods=2, freq="h", unit="us")
        with pytest.raises(ValueError, match="cannot be represented") as caught:
            Pldt(index, unit="us")
        assert type(caught.value) is ValueError
        assert Pldt(index, tz="UTC", unit="us")[0] == start.astimezone(timezone.utc)
    else:
        result = Pldt.date_range(start, periods=2, freq="h", unit="us")
        column = Pldt(index, unit="us")
        assert result.dtype == column.dtype == pl.Datetime("us", key)
        assert result[0] == column[0] == start
        assert result[1] == start + timedelta(hours=1)


def test_numpy_date_roles_and_live_duration_callbacks():
    source = Pddt(np.array([0, 1, "NaT"], dtype="datetime64[2h]"))
    assert source.unit == "s"
    assert list(source.asi8[:2]) == [0, 7200]
    assert pd.isna(source[2])

    class Span(timedelta):
        pass

    def operands():
        yield Span(microseconds=1)
        Span.__radd__ = lambda self, date: date + timedelta(microseconds=7)
        yield Span(microseconds=1)

    dates = Pddt([datetime(1970, 1, 1)] * 2, unit="us")
    assert (dates + operands()).asi8.tolist() == [1, 7]


@pytest.mark.parametrize("container", [Pddt, Pldt])
def test_gap_policy_preserves_signed_timedelta_microseconds(container):
    source = container(["2024-03-10 02:30"], tz="America/New_York", unit="us",
                       nonexistent=timedelta(hours=-1, microseconds=1))
    assert source[0].astimezone(timezone.utc) == datetime(
        2024, 3, 10, 6, 30, 0, 1, tzinfo=timezone.utc,
    )


def test_havana_snap_column_fields_copy_and_pickle():
    late = datetime(2024, 11, 3, tzinfo=ZoneInfo("America/Havana"), fold=1)
    early = datetime(2024, 11, 3, 4, tzinfo=timezone.utc)
    for source in (Pddt([late], name="stamp", unit="us"),
                   Pldt([late], name="stamp", unit="us")):
        snapped = source.snap("D").add(minutes=pd.Series([5], dtype="Int64"))
        clone = copy.copy(snapped)
        assert clone is not snapped and clone.name == snapped.name == "stamp"
        assert clone[0].astimezone(timezone.utc) == early + timedelta(minutes=5)
        if isinstance(source, Pddt):
            assert np.shares_memory(clone.asi8, snapped.asi8)
        else:
            assert np.shares_memory(clone.to_physical().to_numpy(allow_copy=False),
                                    snapped.to_physical().to_numpy(allow_copy=False))

    scalar = Pydt(2024, 11, 3, tzinfo=late.tzinfo, fold=1)
    assert scalar.snap("D").astimezone(timezone.utc) == early
    restored = pickle.loads(pickle.dumps(scalar))
    assert type(restored) is Pydt and restored.fold == 1
    assert restored.astimezone(timezone.utc) == late.astimezone(timezone.utc)
    assert list(signature(_native._pydt_reduce).parameters) == ["value", "restore"]


def test_cold_import_and_delta_copy_hash():
    command = """
import sys
import rstimes
blocked = {"dateutil", "pandas", "polars"}
assert not blocked.intersection(name.split(".")[0] for name in sys.modules)
print(hash(rstimes.Delta(months=2, days=-5, nanoseconds=17)))
"""
    result = run_isolated_python("-c", command)
    assert result.returncode == 0, result.stderr
    other_hash = result.stdout
    delta = Delta(months=2, days=-5, nanoseconds=17)
    clone = copy.copy(delta)
    assert clone == delta
    assert hash(clone) == hash(delta) == int(other_hash)
