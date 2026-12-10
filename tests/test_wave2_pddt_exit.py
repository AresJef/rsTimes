"""Pandas exit snapshots, native fills, and result metadata."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta, timezone
import sys
from threading import Barrier

import numpy as np
import pytest

pd = pytest.importorskip("pandas")

from rstimes import Pddt
from rstimes._native import _pddt_rescale
from rstimes._pddt.buffer import pack_ticks, snapshot_ticks


def test_pddt_snapshot_borrows_only_a_proven_bytes_root():
    ticks = np.arange(32, dtype="int64") * 1000
    owner = ticks.tobytes()
    readonly = np.frombuffer(owner, dtype="int64")
    assert snapshot_ticks(readonly) is owner
    dates = readonly.view("datetime64[ns]")
    assert snapshot_ticks(dates) is owner
    assert pack_ticks(readonly) is owner
    assert pack_ticks(readonly[4:-4]) == readonly[4:-4].tobytes()

    span = snapshot_ticks(readonly[4:-4])
    assert type(span) is not bytes
    result = _pddt_rescale(span, "ns", "us", True, "Pddt.as_unit")
    np.testing.assert_array_equal(np.frombuffer(result, dtype="int64"), ticks[4:-4] // 1000)

    for values in (ticks, ticks.view(), ticks[::2]):
        if values is not ticks:
            values.flags.writeable = False
        expected = values.tobytes()
        captured = snapshot_ticks(values)
        assert type(captured) is bytes
        ticks[:] += 1
        assert captured == expected
        assert captured != values.tobytes()


def test_public_export_captures_ticks_before_later_metadata_access():
    start = np.datetime64("2024-01-01", "us").astype("int64")
    source = np.full(20_000, start, dtype="int64")
    readonly_alias = source.view()
    readonly_alias.flags.writeable = False

    class MutatingIndex(Pddt):
        @property
        def asi8(self):
            return readonly_alias

        @property
        def unit(self):
            source[:] = start + 86_400_000_000
            return "us"

    column = MutatingIndex(source.view("datetime64[us]"))
    assert (column.toordinal() == date(2024, 1, 1).toordinal()).all()
    assert source[0] != start


@pytest.mark.parametrize("zone", [None, timezone(timedelta(hours=-1))])
def test_parallel_query_rescale_and_exports(zone):
    start = np.datetime64("2023-12-31T00:00:00", "ns").astype("int64")
    tick = 60_000_000_000
    ticks = start + np.arange(20_000, dtype="int64") * tick
    immutable = ticks.tobytes()
    values = np.frombuffer(immutable, dtype="datetime64[ns]")
    column = Pddt(values, name="event")
    assert snapshot_ticks(column.asi8) is immutable
    if zone is not None:
        column = column.tz_localize(timezone.utc).tz_convert(zone)
    offset_minutes = 0 if zone is None else -60
    days = (np.arange(ticks.size) + offset_minutes) // (60 * 24)
    first = date(2023, 12, 31)
    dates = [first + timedelta(days=int(day)) for day in days]
    expected_years = [day.year for day in dates]
    expected_ordinals = [day.toordinal() for day in dates]
    expected_iso = [tuple(day.isocalendar()) for day in dates]
    gate = Barrier(4)
    gil_enabled = getattr(sys, "_is_gil_enabled", lambda: True)
    gil = gil_enabled()

    def compute(_):
        gate.wait(timeout=30)
        iso = column.isocalendar()
        assert iso.index.equals(column)
        assert iso.index.name == "event"
        assert list(iso.dtypes) == [pd.Int64Dtype(), pd.UInt32Dtype(), pd.UInt32Dtype()]
        assert list(iso.itertuples(index=False, name=None)) == expected_iso
        assert column.year.tolist() == expected_years
        assert column.toordinal().tolist() == expected_ordinals
        assert column.as_unit("us").asi8.tolist() == (ticks // 1000).tolist()
        assert column.tomicroseconds(utc=True).tolist() == (ticks // 1000).tolist()
        assert column.diff(column, unit="ns").tolist() == [0] * len(column)
        assert gil_enabled() is gil

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(compute, range(4)))
    assert gil_enabled() is gil


def test_iso_columns_preserve_wide_year_and_independent_missing_masks():
    ticks = np.array([-62_167_219_200, -(2**63), 3_000_000_000 * 365 * 86_400], dtype="int64")
    column = Pddt(ticks.view("datetime64[s]"))
    iso = column.isocalendar()
    assert iso.year.iloc[0] == -1
    assert iso.year.iloc[2] > 2**31
    assert str(iso.year.dtype) == "Int64"
    assert iso.iloc[1].isna().all()
    iso.iloc[1, 1] = 1
    assert pd.isna(iso.day.iloc[1])
    assert pd.isna(iso.year.iloc[1])
