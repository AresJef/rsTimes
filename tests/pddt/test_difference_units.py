"""Calendar boundary reuse keeps wide years, negative ticks and missing masks."""
import numpy as np
import pytest
from rstimes import Pddt

pytestmark = pytest.mark.pandas


def indices(values, boundary):
    if boundary == "Y":
        return values.astype("datetime64[Y]").view("i8")
    months = values.astype("datetime64[M]").view("i8")
    return months // 3 if boundary == "Q" else months


@pytest.mark.parametrize("storage", ["s", "ms", "us", "ns"])
@pytest.mark.parametrize("boundary", ["Y", "Q", "M"])
def test_calendar_diff_full_storage_range_and_nat(storage, boundary):
    raw = np.array([-2**63 + 1, -100000, -1, 0, 1, 100000, 2**63 - 1], dtype="i8")
    data = raw.view(f"datetime64[{storage}]")
    source = Pddt(np.append(data, np.datetime64("NaT", storage)))
    result = source.diff(np.datetime64(0, "s"), boundary)
    assert result[:-1].tolist() == indices(data, boundary).tolist()
    assert result.isna().tolist() == [False] * len(data) + [True]


@pytest.mark.parametrize("storage", ["s", "ms", "us", "ns"])
@pytest.mark.parametrize("boundary", ["Y", "Q", "M"])
def test_calendar_diff_repeated_random_and_reverse_days(storage, boundary):
    days = (np.arange(1024, dtype="i8") * 8191) % 73049
    data = (np.datetime64("1900-01-01", "D") + days).astype(f"datetime64[{storage}]")
    data[12:32] = data[11]
    target = np.roll(data[::-1], 7).copy()
    result = Pddt(data).diff(target, boundary)
    assert result.tolist() == (indices(data, boundary) - indices(target, boundary)).tolist()


@pytest.mark.parametrize("boundary", ["Y", "Q", "M"])
def test_calendar_diff_zero_negative_and_wide_years(boundary):
    data = np.array(["0000-01-01", "-0001-12-31", "0000-01-01", "12000-02-29",
                     "1969-12-31", "1970-01-01"], dtype="datetime64[us]")
    target = np.datetime64("1970-05-01", "us")
    assert Pddt(data).diff(target, boundary).tolist() == (
        indices(data, boundary) - indices(np.array([target]), boundary)[0]
    ).tolist()


SCALES = {"s": 1_000_000_000, "ms": 1_000_000, "us": 1_000, "ns": 1}
STEPS = {
    "D": 86_400_000_000_000,
    "h": 3_600_000_000_000,
    "min": 60_000_000_000,
    "s": 1_000_000_000,
    "ms": 1_000_000,
    "us": 1_000,
    "ns": 1,
}


@pytest.mark.parametrize("storage", SCALES)
@pytest.mark.parametrize("boundary", STEPS)
def test_diff_counts_negative_boundaries_in_storage_ticks(storage, boundary):
    ticks = [-86_401, -60_001, -1, 0, 1, 60_001, 86_401]
    values = Pddt(np.array(ticks, dtype=f"datetime64[{storage}]"))
    expected = [tick * SCALES[storage] // STEPS[boundary] for tick in ticks]
    assert values.diff(np.datetime64(0, "ns"), boundary).tolist() == expected


@pytest.mark.parametrize("storage", SCALES)
def test_diff_coarsening_retains_full_tick_range_and_nat(storage):
    ticks = [-2**63 + 1, -1, 0, 1, 2**63 - 1]
    values = Pddt(np.array(ticks + [-2**63], dtype="i8").view(f"datetime64[{storage}]"))
    result = values.diff(np.datetime64(0, "s"), "D")
    expected = [tick * SCALES[storage] // STEPS["D"] for tick in ticks]
    assert result[:-1].tolist() == expected
    assert result.isna().tolist() == [False] * len(ticks) + [True]


def test_diff_scaling_still_rejects_real_result_overflow():
    values = Pddt(np.array([2**63 - 1], dtype="i8").view("datetime64[s]"))
    with pytest.raises(OverflowError):
        values.diff(np.datetime64(0, "ns"), "ns")
