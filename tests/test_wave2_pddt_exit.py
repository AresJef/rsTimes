"""Pandas exit snapshots, native fills, and result metadata."""

from concurrent.futures import ThreadPoolExecutor
import cProfile
from datetime import date, timedelta, timezone
from pathlib import Path
import subprocess
import sys
from threading import Barrier
from zoneinfo import ZoneInfo

import numpy as np
import pytest

from rstimes._core.optional import optional_pandas

pd = optional_pandas()
if pd is None:
    pytest.skip("pandas is not installed", allow_module_level=True)

from rstimes import Pddt
from rstimes._native import _pddt_rescale
from rstimes._pddt.buffer import pack_ticks, snapshot_ticks
from rstimes._pddt.range import _outside_frequency_range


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


@pytest.mark.parametrize("offset_us", [1, 7, 128_000])
@pytest.mark.parametrize("periods", [1_000, 10_000])
@pytest.mark.parametrize("direction", [1, -1])
def test_subsecond_business_range_does_not_regenerate_for_frequency(offset_us, periods, direction):
    freq = pd.offsets.BusinessDay(direction, offset=timedelta(microseconds=direction * offset_us))
    expected = pd.date_range("2024-01-01", periods=periods, freq=freq, unit="us")
    Pddt.date_range("2024-01-01", periods=periods, freq=freq)
    with cProfile.Profile() as profile:
        actual = Pddt.date_range("2024-01-01", periods=periods, freq=freq, name="dates")
    assert all(getattr(stat.code, "co_name", None) not in ("_validate_frequency", "_generate_range")
               for stat in profile.getstats())
    assert type(actual) is Pddt and actual.name == "dates"
    assert actual.unit == "us" and actual.freq is None
    assert len(actual) == len(expected) == periods - 1
    assert actual[0] == expected[0] and actual[-1] == expected[-1]
    np.testing.assert_array_equal(actual.asi8, expected.asi8)


@pytest.mark.parametrize("kind,options,reads", [
    ("BusinessDay", {}, []),
    ("BusinessDay", {"offset": timedelta(0)}, []),
    ("CustomBusinessDay", {"offset": timedelta(0)}, []),
    ("MonthEnd", {}, []),
    ("Week", {"weekday": 0}, []),
    ("CustomBusinessDay", {"offset": timedelta(microseconds=1)}, [0, -1]),
    ("CustomBusinessDay", {"offset": -timedelta(microseconds=1)}, [0, -1]),
    ("BusinessDay", {"offset": timedelta(milliseconds=1)}, [0, -1]),
    ("BusinessDay", {"offset": -timedelta(milliseconds=1)}, [0, -1]),
    ("BusinessDay", {"offset": timedelta(seconds=1)}, [0, -1]),
    ("BusinessDay", {"offset": -timedelta(seconds=1)}, [0, -1]),
    ("DateOffset", {"months": 1, "days": 3}, [0, -1]),
])
def test_calendar_terminal_check_reads_only_eligible_endpoints(kind, options, reads):
    class EndpointProbe:
        tz = None

        def __init__(self):
            self.reads = []

        def __len__(self):
            return 50

        def __getitem__(self, item):
            self.reads.append(item)
            return pd.NaT

    array = EndpointProbe()
    assert _outside_frequency_range(array, getattr(pd.offsets, kind)(**options)) is False
    assert array.reads == reads


def test_calendar_terminal_check_respects_inferred_frequency():
    freq = pd.offsets.BusinessDay(offset=timedelta(microseconds=1))
    dates = pd.date_range("2024-01-01", periods=10, freq=freq, unit="us")
    assert dates[-1] > dates[0] + (len(dates) - 1) * freq
    assert dates.array.inferred_freq is None
    assert _outside_frequency_range(dates.array, freq) is True

    class EndpointProbe:
        tz = None

        def __len__(self):
            return len(dates)

        def __getitem__(self, item):
            return dates[item]

    # Keep the same out-of-bounds endpoints and vary only the inference.
    probe = EndpointProbe()
    assert _outside_frequency_range(probe, freq) is False
    probe.inferred_freq = freq.freqstr
    assert _outside_frequency_range(probe, freq) is False
    probe.inferred_freq = freq
    assert _outside_frequency_range(probe, freq) is False
    probe.inferred_freq = "D"
    assert _outside_frequency_range(probe, freq) is True


@pytest.mark.parametrize("freq,zone", [
    ("B", None), ("-2B", None), ("-2h", None), ("W-MON", None),
    ("ME", None), ("QE-DEC", None), ("YE-DEC", None),
    (pd.DateOffset(days=2), None),
    ("B", timezone(timedelta(hours=5, minutes=30))),
    ("B", ZoneInfo("America/New_York")),
])
@pytest.mark.parametrize("periods", [2, 7])
def test_range_frequency_keeps_valid_metadata_in_subclasses(freq, zone, periods):
    class Derived(Pddt):
        pass

    options = dict(start="2024-03-07 08:00", periods=periods, freq=freq,
                   tz=zone, unit="us", name="dates")
    expected = pd.date_range(**options)
    actual = Derived.date_range(**options)
    assert type(actual) is Derived and actual.name == expected.name
    assert actual.freq == expected.freq and actual.unit == expected.unit
    assert actual.tz == expected.tz
    np.testing.assert_array_equal(actual.asi8, expected.asi8)


@pytest.mark.parametrize("missing, expected_exit", [("pandas", 5), ("pandas._libs", 2)])
def test_exit_test_collection_distinguishes_absent_and_broken_pandas(missing, expected_exit, tmp_path):
    source = """
import builtins
import sys

import pytest

missing, target = sys.argv[1:]

real_import = builtins.__import__

def candidate_import(name, globals=None, locals=None, fromlist=(), level=0):
    caller = (globals or {}).get("__name__")
    if name == "pandas" and caller in ("rstimes._core.optional", "_pytest.outcomes"):
        raise ModuleNotFoundError("deliberately missing " + missing, name=missing)
    return real_import(name, globals, locals, fromlist, level)

builtins.__import__ = candidate_import
raise SystemExit(pytest.main(["--collect-only", "-rs", "-q", "-p", "no:cacheprovider",
                              "-o", "addopts=", target]))
"""
    result = subprocess.run(
        [sys.executable, "-I", "-B", "-c", source, missing, str(Path(__file__).resolve())],
        cwd=tmp_path, capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == expected_exit, (result.stdout, result.stderr)
    marker = "pandas is not installed" if missing == "pandas" else "deliberately missing pandas._libs"
    assert marker in result.stdout
