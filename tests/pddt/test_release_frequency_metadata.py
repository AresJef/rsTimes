"""Frequency metadata remains valid across the supported pandas2/3 containers."""
from datetime import timedelta
import copy
import pickle

import numpy as np
import pandas as pd
import pytest
from rstimes import Delta, Pddt

pytestmark = pytest.mark.pandas


@pytest.mark.parametrize("operation", [
    lambda x: x + Delta(days=1),
    lambda x: x + timedelta(days=1),
    lambda x: x.add(days=1),
    lambda x: x.to_date(day=2),
    lambda x: x.to_start_of("h"),
    lambda x: x.round("h"),
    lambda x: x.fsp(3),
])
def test_valid_hourly_metadata_and_units_are_preserved(operation):
    x = Pddt.date_range("2024-01-01", periods=3, freq="h", unit="us", name="events")
    result = operation(x)
    assert type(result) is Pddt and result.unit == "us" and result.name == "events"
    assert result.freq == pd.offsets.Hour()
    np.testing.assert_array_equal(np.diff(result.asi8), [3_600_000_000] * 2)


def test_invalid_frequency_is_dropped_without_changing_date_values():
    x = Pddt.date_range("2024-01-01", periods=3, freq="h", unit="us")
    result = x.to_time(hour=0)
    assert result.freq is None and result.unit == "us"
    assert result.asi8.tolist() == [1_704_067_200_000_000] * 3


def test_no_frequency_nanoseconds_and_nat_survive_calendar_arithmetic():
    result = Pddt(["2024-01-31T00:00:00.123456789", None], unit="ns") + Delta(months=1)
    assert result.freq is None and result.unit == "ns"
    assert result[0].isoformat() == "2024-02-29T00:00:00.123456789"
    assert result.isna().tolist() == [False, True]


def test_frequency_core_and_underscore_business_state_remain_separate():
    x = Pddt.date_range("2024-01-01", periods=2, freq="D", unit="us", name="events")
    x._business = [1]
    assert x.__getstate__() == {"_business": [1]}
    for result in (copy.copy(x), copy.deepcopy(x), pickle.loads(pickle.dumps(x))):
        assert result.freq == pd.offsets.Day() and result.name == "events"
        assert result.unit == "us" and result._business == [1]
        np.testing.assert_array_equal(result.asi8, x.asi8)


@pytest.mark.parametrize("freq,metadata", [
    ("60s", pd.offsets.Second(60)),
    ("60min", pd.offsets.Minute(60)),
    ("1h0ms", pd.offsets.Milli(3_600_000)),
    ("QS-FEB", pd.offsets.QuarterBegin(startingMonth=2)),
    ("LWOM-FRI", pd.offsets.LastWeekOfMonth(weekday=4)),
    ("SME-1", pd.offsets.SemiMonthEnd(day_of_month=1)),
])
def test_string_range_keeps_native_frequency_metadata(freq, metadata):
    result = Pddt.date_range("2024-01-10", periods=4, freq=freq, unit="us")
    assert result.freq == metadata
    assert type(result.freq) is type(metadata)


@pytest.mark.parametrize("unit", ["s", "ms", "us", "ns"])
def test_aware_range_preserves_integer_storage_unit(unit):
    stamp = np.datetime64("1969-12-31T23:59:59", unit)
    result = Pddt.date_range(stamp, periods=1, tz="America/New_York", unit=unit)
    expected_utc = np.datetime64("1970-01-01T04:59:59", unit)
    assert result.unit == unit
    assert str(result.tz) == "America/New_York"
    assert result.asi8.tolist() == [int(expected_utc.astype("int64"))]



@pytest.mark.parametrize("suffix,unit,first,last", [
    ("ns", "us", 16725225600000000, 25948597636854776),
    ("us", "ms", 16725225600000, 9240097262454776),
    ("ms", "s", 16725225600, 9223388762080376),
])
@pytest.mark.parametrize("periods", [1, 2])
def test_range_infers_exact_unit_when_pandas_offset_multiplier_is_too_wide(
    suffix, unit, first, last, periods,
):
    args = dict(start=np.datetime64("2500-01-01", "s"), periods=periods,
                freq=f"9223372036854776000{suffix}")
    for explicit in ({}, {"unit": unit}):
        result = Pddt.date_range(**args, **explicit)
        assert result.unit == unit and result.freq is None
        assert result.asi8.tolist() == [first, last][:periods]


def test_range_wide_pddt_frequency_still_validates_explicit_unit():
    with pytest.raises(OverflowError):
        Pddt.date_range(np.datetime64("2500-01-01", "s"), periods=1,
                        freq="9223372036854776000ns", unit="ns")


def test_range_preserves_literal_precision_when_pandas_offset_fits():
    result = Pddt.date_range(np.datetime64("2024-01-01", "s"), periods=2, freq="1000ns")
    assert result.unit == "ns"
    assert type(result.freq) is pd.offsets.Nano
    assert result.freq == pd.offsets.Nano(1000)


@pytest.mark.parametrize("freq,unit,offset", [
    ("1h", "us", pd.offsets.Hour()),
    ("-1h", "us", pd.offsets.Hour(-1)),
    ("1min", "us", pd.offsets.Minute()),
    ("1h30min", "us", pd.offsets.Minute(90)),
    ("-1h30min", "us", pd.offsets.Minute(-90)),
    ("2s", "s", pd.offsets.Second(2)),
    ("3ms", "ms", pd.offsets.Milli(3)),
    ("4us", "us", pd.offsets.Micro(4)),
    ("5ns", "ns", pd.offsets.Nano(5)),
    ("-2D", "us", pd.offsets.Day(-2)),
    (pd.offsets.Minute(60), "us", pd.offsets.Minute(60)),
    (pd.offsets.Day(2), "us", pd.offsets.Day(2)),
])
def test_prepared_fixed_metadata_matches_public_validator(monkeypatch, freq, unit, offset):
    from rstimes import pddt as pddt_module
    from rstimes._pddt import compat, range as range_module

    args = dict(start="1969-12-31T23:59:59", periods=4, freq=freq, unit=unit,
                inclusive="right", name="sample")
    expected = pd.date_range(**(args | {"freq": offset}))
    values = expected.to_numpy()
    plan, metadata, delegated = range_module.frequency(freq)
    assert not delegated

    prepared_result = object()
    calls = []

    def record_factory(data, *, freq, dtype):
        assert data is values
        assert freq is metadata
        assert type(freq) is type(offset)
        calls.append((freq, dtype))
        return prepared_result

    with monkeypatch.context() as prepared:
        prepared.setattr(range_module, "_PREPARED_RANGE_ARRAY", record_factory)
        assert range_module.prepared_range_array(values, metadata, freq, plan, unit) is prepared_result
    assert calls == [(offset, values.dtype)]

    def assert_public_result(result):
        np.testing.assert_array_equal(result.asi8, expected.asi8)
        assert result.dtype == expected.dtype
        assert (result.unit, result.name, type(result.freq), result.freq, result.freqstr) == (
            unit, "sample", type(offset), offset, expected.freqstr,
        )

    assert_public_result(Pddt.date_range(**args))
    with monkeypatch.context() as index_owned:
        index_owned.setattr(range_module, "_PREPARED_RANGE_ARRAY", None)
        for module in (range_module, compat, pddt_module):
            index_owned.setattr(module, "_ARRAY_HAS_FREQ", False)
        assert_public_result(Pddt.date_range(**args))


class _CustomFrequencyString(str):
    def __str__(self):
        raise AssertionError("the original str storage supplies the frequency")


@pytest.mark.parametrize("kwargs", [
    {"freq": _CustomFrequencyString("1min")},
    {"tz": "UTC"},
    {"freq": "ns", "unit": "ns", "start": np.datetime64(2**63 - 2, "ns"), "periods": 2},
    {"freq": "-1ns", "unit": "ns", "start": np.datetime64(-(2**63) + 2, "ns"), "periods": 2},
    {"freq": "ns", "unit": "ns", "start": np.datetime64(8 * 10**18 - 2, "ns"), "periods": 2},
    {"freq": pd.offsets.Nano(2**52), "unit": "ns", "start": 0, "periods": 2},
    {"periods": 0},
])
def test_unproven_metadata_reaches_the_public_validator(monkeypatch, kwargs):
    from rstimes._pddt import range as range_module

    args = dict(start="2024-01-10", periods=4, freq="1min", unit="us") | kwargs
    monkeypatch.setattr(range_module, "_PREPARED_RANGE_ARRAY", None)
    expected = Pddt.date_range(**args)

    def forbidden(*args, **kwargs):
        pytest.fail("unproven metadata used the prepared array")

    monkeypatch.setattr(range_module, "_PREPARED_RANGE_ARRAY", forbidden)
    result = Pddt.date_range(**args)
    assert result.equals(expected)
    assert (result.freq, result.freqstr) == (expected.freq, expected.freqstr)


@pytest.mark.parametrize("source,replacement", [
    ("60min", pd.offsets.Hour()),
    ("60min", pd.offsets.Minute(30)),
    ("1h", pd.offsets.Minute(60)),
    ("ME", pd.offsets.BQuarterEnd()),
    ("BQE-MAR", pd.offsets.BQuarterEnd(startingMonth=2)),
    ("2BQE-MAR", pd.offsets.BQuarterEnd(startingMonth=3)),
    ("SME-1", pd.offsets.SemiMonthEnd(day_of_month=15)),
    ("SME-1", pd.offsets.BQuarterEnd()),
])
def test_replaced_metadata_is_validated_against_the_generated_values(monkeypatch, source, replacement):
    from rstimes import pddt as pddt_module
    from rstimes._pddt import range as range_module

    plan, _, _ = range_module.frequency(source)
    monkeypatch.setattr(pddt_module, "_range_frequency", lambda _: (plan, replacement, False))
    args = dict(start="2024-01-10", periods=4, freq=source, unit="us")
    monkeypatch.setattr(range_module, "_PREPARED_RANGE_ARRAY", None)
    expected = Pddt.date_range(**args)

    def forbidden(*args, **kwargs):
        pytest.fail("replacement metadata used the prepared array")

    monkeypatch.setattr(range_module, "_PREPARED_RANGE_ARRAY", forbidden)
    result = Pddt.date_range(**args)
    assert result.equals(expected)
    assert (result.freq, result.freqstr) == (expected.freq, expected.freqstr)


@pytest.mark.parametrize("freq", ["ME", pd.offsets.MonthEnd()])
@pytest.mark.parametrize("start,periods", [
    ("1000-01-01", 1), ("2024-01-10", 4), ("9999-11-01", 4),
])
def test_month_end_factory_matches_public_validation(monkeypatch, freq, start, periods):
    from rstimes._pddt import range as range_module

    args = dict(start=start + "T12:34:56.123456", periods=periods, freq=freq, unit="us", name="stamp")
    factory = range_module._PREPARED_RANGE_ARRAY
    with monkeypatch.context() as fallback:
        fallback.setattr(range_module, "_PREPARED_RANGE_ARRAY", None)
        expected = Pddt.date_range(**args)
    calls = []
    if factory is not None:
        def record(data, *, freq, dtype):
            calls.append(freq)
            return factory(data, freq=freq, dtype=dtype)

        monkeypatch.setattr(range_module, "_PREPARED_RANGE_ARRAY", record)
    result = Pddt.date_range(**args)
    assert result.equals(expected)
    assert (result.name, result.unit, result.freq, result.freqstr) == (
        "stamp", "us", expected.freq, expected.freqstr,
    )
    if factory is not None and range_module._MONTH_END_SUPPORTED:
        assert calls == [pd.offsets.MonthEnd()]
        if type(freq) is pd.offsets.MonthEnd:
            assert calls[0] is freq
    else:
        assert not calls


@pytest.mark.parametrize("change", [
    {"freq": "2ME"}, {"freq": "-1ME"}, {"freq": "1ME"}, {"freq": "MS"},
    {"freq": "QE"}, {"freq": "YE"}, {"normalize": True},
    {"freq": pd.offsets.MonthEnd(normalize=True)}, {"unit": "ns"}, {"tz": "UTC"},
    {"periods": 0}, {"inclusive": "right"}, {"end": "2024-04-30", "periods": None},
])
def test_month_end_exclusions_use_public_validator(monkeypatch, change):
    from rstimes import pddt as pddt_module

    args = dict(start="2024-01-31", periods=4, freq="ME", unit="us") | change
    attach = pddt_module._range_attach_frequency
    calls = []

    def record(array, metadata, *, generated):
        calls.append(metadata)
        return attach(array, metadata, generated=generated)

    monkeypatch.setattr(pddt_module, "_range_attach_frequency", record)
    Pddt.date_range(**args)
    assert len(calls) == 1


def test_month_end_verifies_plan_source_and_original_buffer(monkeypatch):
    from rstimes._pddt import range as range_module

    plan, metadata, _ = range_module.frequency("ME")
    values = np.array(["2024-01-31", "2024-02-29", "2024-03-31"], dtype="datetime64[us]")

    def forbidden(*args, **kwargs):
        pytest.fail("unverified month-end metadata reached the factory")

    monkeypatch.setattr(range_module, "_PREPARED_RANGE_ARRAY", forbidden)

    packed = values.tobytes()
    values = np.frombuffer(packed, dtype="datetime64[us]")
    monkeypatch.setattr(range_module, "_MONTH_END_SUPPORTED", True)

    def check(data, source="ME", candidate=plan):
        assert range_module.prepared_range_array(
            data, metadata, source, candidate, "us", normalize=False, month_end_buffer=packed,
        ) is None

    check(values, pd.offsets.MonthEnd())
    check(values, candidate=range_module.frequency("MS")[0])
    check(values, candidate=range_module.frequency("2ME")[0])
    check(values[::-1])
    check(values + np.timedelta64(1, "D"))
    for index in range(3):
        shifted = values.copy()
        shifted[index] -= np.timedelta64(1, "us")
        check(shifted)
    check(values.copy())
    check(values[1:])


def test_month_end_probe_failure_only_disables_month_end(monkeypatch):
    from rstimes._pddt import compat, range as range_module

    def unsupported(*args, **kwargs):
        raise TypeError("unsupported layout")

    assert not compat._supports_month_end(unsupported)
    monkeypatch.setattr(range_module, "_MONTH_END_SUPPORTED", False)
    factory = range_module._PREPARED_RANGE_ARRAY

    def forbidden(*args, **kwargs):
        pytest.fail("failed capability probe reached the factory")

    monkeypatch.setattr(range_module, "_PREPARED_RANGE_ARRAY", forbidden)
    result = Pddt.date_range(start="2024-01-01", periods=3, freq="ME", unit="us")
    assert result.freq == pd.offsets.MonthEnd()
    assert result.day.tolist() == [31, 29, 31]
    assert compat._PREPARED_RANGE_ARRAY is factory
