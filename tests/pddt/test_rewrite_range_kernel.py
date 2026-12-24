"""P09 production native sequence core on already prepared integer endpoints."""
from datetime import timedelta, timezone
import numpy as np
import pandas as pd
from _fixed_pandas3 import date_range as fixed_date_range
import pytest
from rstimes._pddt.range import frequency
from rstimes._native import _pddt_range_sequence,_pddt_policies

pytestmark = pytest.mark.pandas


def coordinate(value):
    return None if value is None else int(np.datetime64(value,"ns").view("i8"))


def sequence(start=None,end=None,periods=None,freq=None,unit="us",inclusive="both"):
    plan,metadata,delegate=frequency(freq)
    assert not delegate
    data,selected,zone,left,right=_pddt_range_sequence(coordinate(start),coordinate(end),periods,plan,
        _pddt_policies("raise","raise"),unit,None,inclusive)
    values=np.frombuffer(data,dtype=f"datetime64[{selected}]")
    return values[left:len(values)-right if right else None]


@pytest.mark.parametrize("freq",["s","15min","1h30min","-1h30min","D","-1D","2D","W","2W-MON","-2W-FRI","ME","MS","2ME","-1ME","-1MS","QS-FEB","QE-APR","YS-MAR","YE-JUN","B","-1B","BMS","BME","BQS-FEB","BQE-APR","BYS-MAR","BYE-JUN","SMS","SME","SMS-10","SME-20","WOM-2MON","LWOM-FRI"])
@pytest.mark.parametrize("source",["start","end"])
def test_all_static_native_families_match_fixed_pandas3(freq,source):
    args={source:"2024-02-17 12:30", "periods":5,"freq":freq}
    expected=fixed_date_range(**args,unit="us")
    actual=sequence(**args)
    assert actual.view("i8").tolist()==expected.asi8.tolist(),(freq,source)


@pytest.mark.parametrize("freq",["3h","D","-1D","W-MON","ME","B","SME","WOM-2MON"])
def test_two_endpoints_generate_only_the_directed_interval(freq):
    for start,end in [("2024-01-17 12:30","2024-05-03 13:00"),("2024-05-03 13:00","2024-01-17 12:30")]:
        expected=fixed_date_range(start=start,end=end,freq=freq,unit="us")
        assert sequence(start=start,end=end,freq=freq).view("i8").tolist()==expected.asi8.tolist()


@pytest.mark.parametrize("size",[0,1,2,5])
@pytest.mark.parametrize("inclusive",["both","left","right","neither"])
def test_fixed_small_counts_and_inclusive_match_pandas(size,inclusive):
    args=dict(start="2024-01-02",periods=size,freq="D",inclusive=inclusive)
    expected=fixed_date_range(**args,unit="us")
    assert sequence(**args).view("i8").tolist()==expected.asi8.tolist()


@pytest.mark.parametrize("start,end,expected",[(0,5,[0,1,3,5]),(5,0,[5,3,1,0])])
def test_integer_linspace_avoids_float_rounding_and_truncation(start,end,expected):
    data,unit,zone,left,right=_pddt_range_sequence(start,end,4,None,_pddt_policies("raise","raise"),"ns")
    assert np.frombuffer(data,dtype="int64").tolist()==expected


def test_static_calendar_holidays_masks_offsets_and_unanchored_week_are_complete():
    offsets=[pd.offsets.Week(),pd.offsets.BusinessDay(offset=timedelta(hours=2)),
        pd.offsets.CustomBusinessDay(weekmask="Mon Wed Fri",holidays=["2024-01-03","2024-01-08"]),
        pd.offsets.CustomBusinessMonthEnd(holidays=["2024-01-31"]),
        pd.offsets.CustomBusinessMonthBegin(weekmask="Sun Mon Tue Wed Thu"),
        pd.offsets.CustomBusinessMonthEnd(offset=timedelta(hours=2)),
        pd.offsets.BusinessDay(normalize=True),pd.offsets.MonthEnd(normalize=True)]
    for offset in offsets:
        for source in ("start","end"):
            args={source:"2024-01-10 09:15:20", "periods":4,"freq":offset}
            expected=fixed_date_range(**args,unit="us")
            assert sequence(**args).view("i8").tolist()==expected.asi8.tolist(),(offset,source)


def test_storage_vocabulary_is_3x_even_when_old_pandas_might_accept_aliases():
    for bad in ("m","M","H","T","S","L","U","N","BM","Q","A","Y","1h-30min"):
        with pytest.raises(ValueError):frequency(bad)
    for zero in ("0D","0s"):
        with pytest.raises(ValueError):frequency(zero)
    for legal in ("ME","15min","1.5h","1.0D"):
        assert frequency(legal)[2] is False


def test_duration_is_fixed_elapsed_and_genuine_custom_offsets_delegate_wholly():
    plan,metadata,delegate=frequency(timedelta(days=1))
    assert plan.tick==86400_000_000_000 and not delegate
    class Custom(pd.offsets.MonthEnd):pass
    custom=Custom(2)
    assert frequency(custom)==(None,custom,True)
    business_hour=pd.offsets.BusinessHour(start="10:00",end="15:00")
    assert frequency(business_hour)==(None,business_hour,True)


@pytest.mark.parametrize("freq,nanos", [("1s", 10**9), ("1min", 60 * 10**9),
                                        ("15min", 900 * 10**9), ("500ms", 500 * 10**6)])
def test_positive_linear_range_tick_values_and_overflow(freq, nanos):
    from rstimes import Pddt

    maximum = np.iinfo("int64").max
    start = np.datetime64(maximum - 2 * nanos, "ns")
    result = Pddt.date_range(start, periods=3, freq=freq, unit="ns")
    assert result.asi8.tolist() == [maximum - 2 * nanos, maximum - nanos, maximum]
    with pytest.raises(OverflowError):
        Pddt.date_range(start, periods=4, freq=freq, unit="ns")


def test_positive_linear_range_can_span_more_than_signed64_ticks():
    from rstimes import Pddt

    maximum = np.iinfo("int64").max
    result = Pddt.date_range(np.datetime64(-maximum, "ns"), periods=2,
                            freq=f"{2 * maximum}ns", unit="ns")
    assert result.asi8.tolist() == [-maximum, maximum]


@pytest.mark.parametrize("tz", [None, timezone.utc, timezone(timedelta(hours=2)),
                                "America/New_York"])
def test_equal_spacing_preserves_absolute_ticks_and_timezone(tz):
    from rstimes import Pddt

    result = Pddt.date_range(0, end=12, periods=4, unit="ns", tz=tz,
                            inclusive="neither")
    assert result.asi8.tolist() == [4, 8]
    assert result.unit == "ns"
    assert str(result.tz) == str(tz)


@pytest.mark.parametrize("start,end,periods,inclusive,expected", [
    (-(2**63 - 1), 2**63 - 1, 2, "both", [-(2**63 - 1), 2**63 - 1]),
    (2**63 - 1, -(2**63 - 1), 2, "both", [2**63 - 1, -(2**63 - 1)]),
    (5, 0, 4, "right", [3, 1, 0]),
    (5, 5, 4, "left", [5, 5, 5, 5]),
    (5, 5, 4, "neither", [5, 5]),
    (5, 0, 0, "both", []),
    (5, 0, 1, "both", [5]),
])
def test_linspace_full_signed_domain_and_trimming(start, end, periods, inclusive, expected):
    from rstimes import Pddt

    assert Pddt.date_range(start, end=end, periods=periods, unit="ns",
                           inclusive=inclusive).asi8.tolist() == expected


def test_linspace_rejects_excluded_invalid_endpoints_and_checks_untrimmed_mask():
    from rstimes import Pddt

    with pytest.raises(OverflowError, match="end"):
        Pddt.date_range(0, end="2500-01-01", periods=2, unit="ns", inclusive="left")
    with pytest.raises(ValueError, match="end"):
        Pddt.date_range(0, end="2000-01-01 00:00:00.000000001", periods=2,
                        unit="us", inclusive="left")
    with pytest.raises(ValueError, match="length"):
        Pddt.date_range(0, end=12, periods=4, unit="ns", inclusive="neither",
                        ambiguous=[False, False])
    with pytest.raises(OverflowError, match=r"result\[0\]"):
        _pddt_range_sequence(-(2**63), 0, 3, None, _pddt_policies("raise", "raise"),
                             "ns", None, "right")


@pytest.mark.parametrize("zone", [None, timezone.utc])
def test_fixed_range_preserves_first_bad_tick_and_generation_precedence(zone):
    from rstimes import Pddt

    maximum = 2**63 - 1
    with pytest.raises(OverflowError, match=r"result\[2\]"):
        Pddt.date_range(maximum - 1, periods=4, freq="ns", unit="ns", tz=zone)
    with pytest.raises(OverflowError, match=r"result\[1\]"):
        Pddt.date_range(-maximum, periods=3, freq="-1ns", unit="ns", tz=zone)
    with pytest.raises(OverflowError) as error:
        Pddt.date_range(0, periods=3, freq=f"{2**126}ns", unit="ns", tz=zone)
    assert "result[" not in str(error.value)
    descending = Pddt.date_range(10, end=0, freq="-3ns", inclusive="neither", unit="ns", tz=zone)
    assert descending.asi8.tolist() == [7, 4, 1]


@pytest.mark.parametrize("seconds", [19800, -12600, 17])
def test_prepared_fixed_instants_and_known_endpoint_override(seconds):
    zone = timezone(timedelta(seconds=seconds))
    policy = _pddt_policies("raise", "raise")
    plan, _, _ = frequency("3ns")
    data, unit, target, left, right = _pddt_range_sequence(
        0, 10, None, plan, policy, "ns", zone, "neither",
    )
    assert (unit, target, left, right) == ("ns", zone, 1, 0)
    assert np.frombuffer(data, dtype="i8").tolist() == [0, 3, 6, 9]
    data, _, _, left, right = _pddt_range_sequence(
        0, 9, None, plan, policy, "ns", zone, "neither", known_start=-1, known_end=11,
    )
    assert (left, right) == (1, 1)
    assert np.frombuffer(data, dtype="i8").tolist() == [-1, 3, 6, 11]
    with pytest.raises(ValueError, match="length"):
        _pddt_range_sequence(0, 9, None, plan, _pddt_policies([False, False], "raise"),
                             "ns", zone, "neither")


@pytest.mark.parametrize("freq,start,expected", [
    ("ME", "2024-01-03", ["2024-01-31", "2024-02-29", "2024-03-31"]),
    ("-2QE-FEB", "2024-09-12", ["2024-08-31", "2024-02-29", "2023-08-31"]),
    ("-1YE-FEB", "2025-04-01", ["2025-02-28", "2024-02-29", "2023-02-28"]),
    ("WOM-2MON", "2024-01-01", ["2024-01-08", "2024-02-12", "2024-03-11"]),
])
def test_rolled_monthly_points_keep_nanosecond_clock(freq, start, expected):
    clock = "T17:23:42.123456789"
    result = sequence(start=start + clock, periods=3, freq=freq, unit="ns")
    np.testing.assert_array_equal(result, np.array([day + clock for day in expected], dtype="datetime64[ns]"))
