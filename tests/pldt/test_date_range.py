"""Native range families and strict endpoint/unit semantics, independent answers."""
import ast
import inspect
import re
import numpy as np
import polars as pl
import pytest
from datetime import date, datetime, timedelta
from pathlib import Path
from rstimes import Pldt
from rstimes._native import _pldt_named_zone_context, _pldt_policies, _pldt_range_endpoints
from zoneinfo import ZoneInfo

pytestmark = pytest.mark.polars


def ticks(value):return value.to_physical().to_list()
def tick(text,unit="us"):return int(np.datetime64(text,unit).astype(np.int64))


def test_date_range_documents_signed_frequency_and_periods():
    stub = Path(inspect.getfile(Pldt)).with_suffix(".pyi")
    module = ast.parse(stub.read_text(encoding="utf-8"))
    cls = next(node for node in module.body if isinstance(node, ast.ClassDef) and node.name == "Pldt")
    method = next(node for node in cls.body if isinstance(node, ast.FunctionDef) and node.name == "date_range")
    doc = ast.get_docstring(method)
    assert doc is not None
    assert Pldt.date_range.__doc__ == doc.splitlines()[0]
    parameters = dict(re.findall(r"^(\w+) : [^\n]+\n((?: +[^\n]+\n)+)", doc, re.MULTILINE))
    freq = " ".join(parameters["freq"].split())
    assert "positive (forward) or negative (backward)" in freq
    assert "(SMS) accept day anchors 2 through 27" in freq
    assert "(SME) accept 1 through 27" in freq
    assert "start, end, and periods" in freq and "freq=None" in freq and "evenly" in freq
    periods = parameters["periods"]
    assert "nonnegative integer" in periods and "size" not in periods


@pytest.mark.parametrize("freq,start,expected",[
 ("D","2024-01-01",["2024-01-01","2024-01-02","2024-01-03"]),
 ("W","2024-01-01",["2024-01-07","2024-01-14","2024-01-21"]),
 ("W-MON","2024-01-01",["2024-01-01","2024-01-08","2024-01-15"]),
 ("MS","2024-01-15",["2024-02-01","2024-03-01","2024-04-01"]),
 ("ME","2024-01-15",["2024-01-31","2024-02-29","2024-03-31"]),
 ("QS","2024-01-15",["2024-04-01","2024-07-01","2024-10-01"]),
 ("QE","2024-01-15",["2024-03-31","2024-06-30","2024-09-30"]),
 ("QS-FEB","2024-01-15",["2024-02-01","2024-05-01","2024-08-01"]),
 ("YS","2024-01-15",["2025-01-01","2026-01-01","2027-01-01"]),
 ("YE-JUN","2024-01-15",["2024-06-30","2025-06-30","2026-06-30"]),
 ("B","2024-01-05",["2024-01-05","2024-01-08","2024-01-09"]),
 ("C","2024-01-05",["2024-01-05","2024-01-08","2024-01-09"]),
 ("BMS","2024-06-15",["2024-07-01","2024-08-01","2024-09-02"]),
 ("CBME","2024-05-15",["2024-05-31","2024-06-28","2024-07-31"]),
 ("BQS","2024-01-15",["2024-04-01","2024-07-01","2024-10-01"]),
 ("BQE","2024-01-15",["2024-03-29","2024-06-28","2024-09-30"]),
 ("BYS","2024-01-15",["2025-01-01","2026-01-01","2027-01-01"]),
 ("BYE","2024-01-15",["2024-12-31","2025-12-31","2026-12-31"]),
 ("SMS","2024-01-15",["2024-01-15","2024-02-01","2024-02-15"]),
 ("SME","2024-01-15",["2024-01-15","2024-01-31","2024-02-15"]),
 ("WOM-2MON","2024-01-01",["2024-01-08","2024-02-12","2024-03-11"]),
 ("LWOM-FRI","2024-01-01",["2024-01-26","2024-02-23","2024-03-29"]),
 ("-ME","2024-03-31",["2024-03-31","2024-02-29","2024-01-31"]),
])
def test_native_frequency_calendar_families(freq,start,expected):
    result=Pldt.date_range(start,periods=3,freq=freq)
    assert result.dtype==pl.Datetime("us") and ticks(result)==[tick(value) for value in expected]


@pytest.mark.parametrize("freq", ["SMS-1", "-SMS-1", "SMS-28"])
@pytest.mark.parametrize("periods", [0, 3])
def test_semi_month_begin_rejects_invalid_anchor_during_frequency_preparation(freq, periods):
    with pytest.raises(ValueError, match=r"^Pldt\.date_range\(\): freq .*SMS.*2.*27"):
        Pldt.date_range("2024-01-01", periods=periods, freq=freq, unit="us")


@pytest.mark.parametrize("freq,start,expected", [
    ("SMS-2", "2024-01-01", ["2024-01-01", "2024-01-02", "2024-02-01"]),
    ("SMS-27", "2024-01-01", ["2024-01-01", "2024-01-27", "2024-02-01"]),
    ("-SMS-2", "2024-02-02", ["2024-02-02", "2024-02-01", "2024-01-02"]),
    ("-SMS-27", "2024-02-27", ["2024-02-27", "2024-02-01", "2024-01-27"]),
    ("-SMS", "2024-02-15", ["2024-02-15", "2024-02-01", "2024-01-15"]),
    ("SME-1", "2024-01-01", ["2024-01-01", "2024-01-31", "2024-02-01"]),
    ("-SME-1", "2024-02-01", ["2024-02-01", "2024-01-31", "2024-01-01"]),
    ("SME-27", "2024-01-01", ["2024-01-27", "2024-01-31", "2024-02-27"]),
])
def test_native_semi_month_anchor_boundaries(freq, start, expected):
    expected_ticks = [tick(value) for value in expected]
    result = Pldt.date_range(start, periods=3, freq=freq, unit="us", name="stamp")
    assert (result.name, result.dtype, ticks(result)) == ("stamp", pl.Datetime("us"), expected_ticks)


def test_semi_month_frequency_bounds_match_pandas_for_native_strings():
    pd = pytest.importorskip("pandas")
    with pytest.raises(ValueError):
        pd.offsets.SemiMonthBegin(day_of_month=1)
    with pytest.raises(ValueError, match=r"freq .*SME.*1.*27"):
        Pldt.date_range("2024-01-01", periods=0, freq="SME-28", unit="us")
    for freq, offset in (
        ("SMS-2", pd.offsets.SemiMonthBegin(day_of_month=2)),
        ("SME-1", pd.offsets.SemiMonthEnd(day_of_month=1)),
        ("-SMS-27", pd.offsets.SemiMonthBegin(-1, day_of_month=27)),
        ("-SME-1", pd.offsets.SemiMonthEnd(-1, day_of_month=1)),
    ):
        result = Pldt.date_range("2024-02-01", periods=3, freq=freq, unit="us")
        comparison = pd.date_range("2024-02-01", periods=3, freq=offset, unit="us")
        assert ticks(result) == comparison.asi8.tolist()


@pytest.mark.parametrize("freq",["500ns","0.5us"])
def test_exact_decimal_frequency_preserves_ns(freq):
    result=Pldt.date_range(0,periods=3,freq=freq)
    assert result.dtype==pl.Datetime("ns") and ticks(result)==[0,500,1000]


def test_combined_fixed_duration_and_reverse_unit_ticks():
    assert ticks(Pldt.date_range("2024-01-01",periods=3,freq="1h30min"))==[tick("2024-01-01T00:00"),tick("2024-01-01T01:30"),tick("2024-01-01T03:00")]
    assert ticks(Pldt.date_range(0,periods=3,freq="-15min",unit="ms"))==[0,-900000,-1800000]
    assert ticks(Pldt.date_range(-(1<<63),periods=1,freq="ms",unit="ms"))==[-(1<<63)]


def test_integer_interpolation_order_empty_and_singleton():
    assert ticks(Pldt.date_range(0,end=5,periods=4,unit="ns"))==[0,1,3,5]
    assert ticks(Pldt.date_range(5,end=0,periods=4,unit="ns"))==[5,3,1,0]
    assert ticks(Pldt.date_range(5,end=0,periods=1,unit="ns"))==[5]
    assert Pldt.date_range("2024-01-01",periods=0).len()==0
    assert ticks(Pldt.date_range("2024-01-01",end="2024-01-03",freq="D",inclusive="neither"))==[tick("2024-01-02")]


@pytest.mark.parametrize("start,end", [(-(2**63), 2**63 - 1), (2**63 - 1, -(2**63))])
@pytest.mark.parametrize("tz", [None, "UTC"])
def test_linspace_full_signed_domain_keeps_minimum_valid(start, end, tz):
    result = Pldt.date_range(start, end=end, periods=2, unit="ns", tz=tz, name="stamp")
    assert (result.name, result.dtype, ticks(result), result.null_count()) == (
        "stamp", pl.Datetime("ns", tz), [start, end], 0,
    )


@pytest.mark.parametrize("args,expected", [
    (dict(start=-(2**63), periods=3, freq="ns"), [-(2**63), -(2**63) + 1, -(2**63) + 2]),
    (dict(end=4, periods=3, freq="-3ns"), [10, 7, 4]),
    (dict(start=10, end=2, freq="-3ns", inclusive="neither"), [7, 4]),
    (dict(start=5, end=5, periods=4, inclusive="neither"), [5, 5]),
])
def test_physical_range_keeps_direction_inclusive_and_integer_validity(args, expected):
    result = Pldt.date_range(**args, unit="ns")
    assert ticks(result) == expected
    assert result.null_count() == 0


def test_physical_range_does_not_bypass_endpoint_errors_or_row_mask():
    with pytest.raises(OverflowError, match="end"):
        Pldt.date_range(0, end="2500-01-01", periods=2, unit="ns", inclusive="left")
    with pytest.raises(ValueError, match="end"):
        Pldt.date_range(0, end="2000-01-01 00:00:00.000000001", periods=2,
                        unit="us", inclusive="left")
    with pytest.raises(ValueError, match="length"):
        Pldt.date_range(0, periods=4, freq="ns", unit="ns", inclusive="right",
                        ambiguous=[False, False, False])


def test_calendar_days_and_actual_24_hours_differ_across_dst():
    kwargs={"periods":3,"tz":"America/New_York"}
    calendar=Pldt.date_range("2024-03-09 12:00",freq="D",**kwargs)
    elapsed=Pldt.date_range("2024-03-09 12:00",freq="24h",**kwargs)
    assert ticks(calendar)==[tick("2024-03-09T17:00"),tick("2024-03-10T16:00"),tick("2024-03-11T16:00")]
    assert ticks(elapsed)==[tick("2024-03-09T17:00"),tick("2024-03-10T17:00"),tick("2024-03-11T17:00")]
    assert ticks(Pldt.date_range("2024-03-09 12:00",freq=timedelta(days=1),**kwargs))==ticks(elapsed)


def test_calendar_mask_uses_full_sequence_before_inclusive_trim():
    result=Pldt.date_range("2024-11-02 01:30",periods=3,freq="D",tz="America/New_York",ambiguous=[False,False,False],inclusive="right")
    assert ticks(result)==[tick("2024-11-03T06:30"),tick("2024-11-04T06:30")]
    with pytest.raises(ValueError,match="length"):
        Pldt.date_range("2024-11-02 01:30",periods=3,freq="D",tz="America/New_York",ambiguous=[False,False],inclusive="right")
    source=datetime(2024,11,3,1,30,tzinfo=ZoneInfo("America/New_York"),fold=1)
    assert ticks(Pldt.date_range(source,periods=2,freq="D"))==[tick("2024-11-03T06:30"),tick("2024-11-04T06:30")]


def test_all_endpoints_validated_even_when_not_output_and_normalize_is_intentional():
    with pytest.raises(ValueError,match="precision|unit|preserved"):
        Pldt.date_range("2024-01-01 00:00:00.000000001",periods=0,unit="us")
    with pytest.raises(OverflowError):
        Pldt.date_range("2500-01-01",periods=0,unit="ns")
    result=Pldt.date_range("2024-01-01 00:00:00.000000001",periods=1,normalize=True,unit="us")
    assert ticks(result)==[tick("2024-01-01")]
    with pytest.raises(ValueError):Pldt.date_range("NaT",periods=0)
    with pytest.raises(TypeError):Pldt.date_range("2024-01-01",periods=True)
    with pytest.raises(TypeError):Pldt.date_range("2024-01-01",periods=0,strict=1)
    with pytest.raises(TypeError):Pldt.date_range(["2024-01-01"],periods=1)


@pytest.mark.parametrize("freq",["H","M","m","T","0D","0ns","1h2","WOM-5MON","QS-XYZ"])
def test_removed_or_invalid_frequency_does_not_fallback(freq):
    with pytest.raises(ValueError):Pldt.date_range("2024-01-01",periods=2,freq=freq)


def test_range_shared_default_and_source_unit_capacity():
    assert ticks(Pldt.date_range("12:30",end="13:30",periods=2,default="2024-01-02"))==[tick("2024-01-02T12:30"),tick("2024-01-02T13:30")]
    assert ticks(Pldt.date_range(0,end=5,periods=4,unit="ns",default="Jan"))==[0,1,3,5]
    result=Pldt.date_range(np.datetime64("12000-01-01","ms"),periods=2,freq="D")
    assert result.dtype==pl.Datetime("ms") and ticks(result)==[tick("12000-01-01","ms"),tick("12000-01-02","ms")]


def test_special_range_uses_optional_mature_executor_only():
    try:
        import pandas as pd
    except ModuleNotFoundError as err:
        if err.name != "pandas":
            raise
        with pytest.raises(ImportError, match="pandas"):
            Pldt.date_range("2024-01-01 09:00", periods=3, freq="bh")
        pytest.skip("business-hour and custom offset results require pandas")
    result=Pldt.date_range("2024-01-01 09:00",periods=3,freq="bh")
    assert ticks(result)==[tick("2024-01-01T09:00"),tick("2024-01-01T10:00"),tick("2024-01-01T11:00")]
    rule=pd.offsets.CustomBusinessDay(weekmask="Mon Tue Wed Thu",holidays=["2024-01-02"])
    result=Pldt.date_range("2024-01-01",periods=3,freq=rule)
    assert ticks(result)==[tick("2024-01-01"),tick("2024-01-03"),tick("2024-01-04")]


def _frozen_simple_cases():
    from pathlib import Path
    import json
    data=json.loads((Path(__file__).resolve().parents[1]/"pddt/data/fixed-pandas3-ranges.json").read_text(encoding="utf-8"))["cases"]
    for key,expected in data.items():
        args,kwargs=json.loads(key)
        if args or kwargs.get("unit")=="s" or not isinstance(kwargs.get("freq"),(str,type(None))):
            continue
        if all(isinstance(value,(str,int,float,bool,type(None))) for value in kwargs.values()):
            yield kwargs,expected


@pytest.mark.parametrize("kwargs,expected",list(_frozen_simple_cases()))
def test_existing_frozen_pandas3_expected_ranges_are_also_protected_without_pandas(kwargs,expected):
    result=Pldt.date_range(**kwargs)
    expected_unit="ms" if expected["unit"]=="s" else expected["unit"]
    expected_ticks=[value*1000 for value in expected["ticks"]] if expected["unit"]=="s" else expected["ticks"]
    assert result.dtype.time_unit==expected_unit
    assert ticks(result)==expected_ticks


def test_existing_pandas_install_does_not_change_native_engine_and_external_errors_survive(monkeypatch):
    pd=pytest.importorskip("pandas")
    error=RuntimeError("original mature range failure")
    def broken(*args,**kwargs):raise error
    monkeypatch.setattr(pd,"date_range",broken)
    assert ticks(Pldt.date_range("2024-01-01",periods=2,freq="D"))==[tick("2024-01-01"),tick("2024-01-02")]
    assert ticks(Pldt.date_range("2024-01-01",periods=2,freq=pd.offsets.MonthEnd()))==[tick("2024-01-31"),tick("2024-02-29")]
    with pytest.raises(RuntimeError) as captured:
        Pldt.date_range("2024-01-01 09:00",periods=3,freq="bh")
    assert captured.value is error
    class GenuineChild(pd.offsets.MonthEnd):pass
    with pytest.raises(RuntimeError) as captured:
        Pldt.date_range("2024-01-01",periods=2,freq=GenuineChild())
    assert captured.value is error


def test_mature_generation_keeps_full_precision_and_uses_shared_text_and_dst_rules():
    pd=pytest.importorskip("pandas")
    from rstimes import Configs
    for rule,unit,step in [(pd.DateOffset(microseconds=1),"us",1),(pd.DateOffset(nanoseconds=1),"ns",1),(pd.DateOffset(seconds=.5),"us",500000)]:
        result=Pldt.date_range(date(2024,1,1),periods=3,freq=rule)
        assert result.dtype.time_unit==unit
        assert ticks(result)==[tick("2024-01-01",unit)+step*index for index in range(3)]
    with pytest.raises(ValueError,match="precision|loss"):
        Pldt.date_range(date(2024,1,1),periods=3,freq=pd.DateOffset(nanoseconds=1),unit="us")
    cfg=Configs();cfg.add_month("mymarch",3)
    result=Pldt.date_range("8 mymarch 2024 02:30",periods=4,freq=pd.DateOffset(days=1),cfg=cfg,tz="America/New_York",nonexistent="shift_forward")
    assert ticks(result)==[tick("2024-03-08T07:30"),tick("2024-03-09T07:30"),tick("2024-03-10T07:00"),tick("2024-03-11T06:30")]


@pytest.mark.parametrize("value,zone",[((1<<63)-808,"Etc/GMT-14"),(-(1<<63)+808,"Etc/GMT+12")])
def test_mature_exact_local_carrier_does_not_artificially_exceed_final_ns_capacity(value,zone):
    pd=pytest.importorskip("pandas")
    source=pd.Timestamp(np.datetime64(value,"ns"),tz="UTC")
    result=Pldt.date_range(source,periods=1,freq=pd.DateOffset(minutes=1),tz=zone,unit="ns")
    assert result.dtype==pl.Datetime("ns",zone) and ticks(result)==[value]


def test_fractional_frequency_actual_quantum_joins_source_precision():
    value=tick("2024-01-01","ns")
    result=Pldt.date_range("2024-01-01",periods=3,freq="0.5us")
    assert result.dtype==pl.Datetime("ns") and ticks(result)==[value,value+500,value+1000]


def test_static_calendar_offset_quantum_from_date_source():
    pd=pytest.importorskip("pandas")
    result=Pldt.date_range(date(2024,1,1),periods=3,freq=pd.offsets.BusinessDay(offset=timedelta(microseconds=1)))
    expected=pd.date_range(pd.Timestamp("2024-01-01"),periods=3,freq=pd.offsets.BusinessDay(offset=timedelta(microseconds=1)),unit="us")
    assert result.dtype==pl.Datetime("us") and ticks(result)==expected.asi8.tolist()


@pytest.mark.parametrize(
    "freq",
    ["1h\t30min", "1h 30min", "15 min", " D", "D\n", "1\u00a0D", "١D", "١h",
     "SMS-1", "bh-FOO", "cbh-FOO"],
)
def test_range_frequency_rejection_matches_both_backends(freq):
    pytest.importorskip("pandas")
    from rstimes import Pddt

    for backend in (Pddt, Pldt):
        with pytest.raises(ValueError, match=rf"^{backend.__name__}\.date_range\(\)"):
            backend.date_range("2024-01-01", periods=0, freq=freq)


@pytest.mark.parametrize("freq", ["+1h30min", "-15min", "SME-1", "SMS-2", "QS-FEB", "WOM-3MON"])
def test_range_frequency_values_match_both_backends(freq):
    pytest.importorskip("pandas")
    from rstimes import Pddt

    args = dict(start="2024-01-11", periods=4, unit="us", freq=freq)
    assert ticks(Pldt.date_range(**args)) == Pddt.date_range(**args).asi8.tolist()


def test_invalid_delegate_anchor_does_not_require_pandas(monkeypatch):
    from rstimes._pldt import input as adapter, pandas_interop

    monkeypatch.setattr(pandas_interop, "_pandas", None)
    monkeypatch.setattr(pandas_interop, "loaded_pandas", lambda: None)
    assert adapter._pandas_types().module is None
    for freq in ("bh-FOO", "cbh-FOO", "RE-FOO", "REQ-L-DEC-SAT"):
        with pytest.raises(ValueError, match="anchor"):
            Pldt.date_range("2024-01-01", periods=2, freq=freq)
    for freq in ("bh", "cbh", "RE-L-DEC-SAT", "REQ-L-DEC-SAT-1"):
        with pytest.raises(ImportError, match="pandas"):
            Pldt.date_range("2024-01-01", periods=2, freq=freq)


@pytest.mark.parametrize("side", ["start", "end"])
def test_external_missing_row_is_not_trimmed_at_an_open_endpoint(monkeypatch, side):
    pd = pytest.importorskip("pandas")
    from rstimes import Pddt

    stamp = "2024-01-01 09:00"
    values = [pd.NaT, pd.Timestamp(stamp)] if side == "end" else [pd.Timestamp(stamp), pd.NaT]
    carrier = pd.DatetimeIndex(values).as_unit("us")
    monkeypatch.setattr(pd, "date_range", lambda **kwargs: carrier)

    args = {side: stamp, "periods": 2, "freq": "bh", "inclusive": "neither", "unit": "us"}
    assert ticks(Pldt.date_range(**args)) == [None]
    assert Pddt.date_range(**args).isna().tolist() == [True]


@pytest.mark.parametrize("freq,offset_class,kwargs", [
    ("+bh", "BusinessHour", {"n": 1}),
    ("-cbh", "CustomBusinessHour", {"n": -1}),
    ("RE-L-DEC-SAT", "FY5253", {"variation": "last", "startingMonth": 12, "weekday": 5}),
    ("REQ-N-JAN-SUN-4", "FY5253Quarter",
     {"variation": "nearest", "startingMonth": 1, "weekday": 6, "qtr_with_extra_week": 4}),
])
def test_valid_delegate_frequencies_use_pandas_offset_rules(freq, offset_class, kwargs):
    pd = pytest.importorskip("pandas")
    from rstimes import Pddt

    args = dict(start="2024-01-02 09:00", periods=3, unit="us")
    expected = pd.date_range(**args, freq=getattr(pd.offsets, offset_class)(**kwargs)).asi8.tolist()
    assert Pddt.date_range(**args, freq=freq).asi8.tolist() == expected
    assert ticks(Pldt.date_range(**args, freq=freq)) == expected



@pytest.mark.parametrize("inclusive", ["both", "left", "right", "neither"])
def test_equal_external_endpoints_trim_after_pandas_roll(inclusive):
    pd = pytest.importorskip("pandas")
    from rstimes import Pddt

    stamp = "2024-03-31 17:00"
    args = dict(start=stamp, end=stamp, freq=pd.DateOffset(normalize=True, weekday=0),
                unit="us", inclusive=inclusive)
    expected = [] if inclusive == "neither" else [tick("2024-04-01")]
    assert ticks(Pldt.date_range(**args)) == expected
    assert Pddt.date_range(**args).asi8.tolist() == expected


@pytest.mark.parametrize("operation,freq,expected", [
    ("round", "1h30min", "2024-01-01T01:30:00"),
    ("ceil", "15min", "2024-01-01T01:15:00"),
    ("floor", "1h", "2024-01-01T01:00:00"),
])
def test_rounding_shares_strict_ascii_frequency_syntax(operation, freq, expected):
    pytest.importorskip("pandas")
    from rstimes import Pddt

    start = ["2024-01-01T01:01:01"]
    pddt = getattr(Pddt(start, unit="us"), operation)
    pldt = getattr(Pldt(start, unit="us").pldt, operation)
    assert pddt(freq).asi8.tolist() == [tick(expected)]
    assert ticks(pldt(freq)) == [tick(expected)]
    for invalid in ("1h 30min", "15 min", "١h"):
        for round_dates in (pddt, pldt):
            with pytest.raises(ValueError, match="ASCII"):
                round_dates(invalid)


@pytest.mark.parametrize("places", [28, 4096])
@pytest.mark.parametrize("coefficient,offset_class,multiplier,step", [
    ("0.25", "Minute", 15, 900_000_000),
    ("1", "Hour", 1, 3_600_000_000),
])
def test_exact_decimal_frequency_matches_short_spelling(places, coefficient, offset_class,
                                                         multiplier, step):
    from decimal import Decimal

    pd = pytest.importorskip("pandas")
    from rstimes import Pddt

    freq = f"{Decimal(coefficient):.{places}f}h"
    stamp = "2024-01-01T01:01:01"
    args = dict(start=stamp, periods=3, unit="us")
    expected = [tick(stamp) + i * step for i in range(3)]
    pddt = Pddt.date_range(**args, freq=freq)
    short = Pddt.date_range(**args, freq=f"{coefficient}h")
    assert pddt.asi8.tolist() == short.asi8.tolist() == expected
    assert type(pddt.freq) is type(short.freq) is getattr(pd.offsets, offset_class)
    assert pddt.freq == short.freq == getattr(pd.offsets, offset_class)(multiplier)
    assert ticks(Pldt.date_range(**args, freq=freq)) == ticks(
        Pldt.date_range(**args, freq=f"{coefficient}h")
    ) == expected


def test_both_range_parsers_reject_real_decimal_precision_or_capacity_errors():
    pytest.importorskip("pandas")
    from rstimes import Pddt

    for backend in (Pddt, Pldt):
        with pytest.raises(ValueError, match="finer than one nanosecond"):
            backend.date_range("2024-01-01", periods=0, freq="0." + "0" * 99 + "1h")
        with pytest.raises(OverflowError, match="exceeds native precision"):
            backend.date_range("2024-01-01", periods=0, freq=f"{1 << 127}.000ns")


def test_pldt_range_retains_literal_unit_for_wide_fixed_frequency():
    args = dict(start=np.datetime64("2500-01-01", "s"), periods=2, freq="9223372036854776000ns")
    with pytest.raises(OverflowError, match="endpoint"):
        Pldt.date_range(**args)
    explicit = Pldt.date_range(**args, unit="us")
    assert explicit.dtype == pl.Datetime("us")
    assert ticks(explicit) == [16725225600000000, 25948597636854776]


@pytest.mark.parametrize("start,end", [(-(2**63), 2**63 - 1), (2**63 - 1, -(2**63))])
def test_three_point_linspace_carry_across_signed_limit(start, end):
    result = Pldt.date_range(start, end=end, periods=3, unit="ns")
    assert ticks(result) == [start, -1, end]
    assert result.null_count() == 0


@pytest.mark.parametrize("zone", ["Etc/GMT+4", "Etc/GMT-3", "Asia/Kathmandu"])
def test_fixed_elapsed_steps_keep_non_utc_instants(zone):
    result = Pldt.date_range(10, end=0, freq="-3ns", unit="ns", tz=zone, inclusive="neither")
    assert ticks(result) == [7, 4, 1]
    assert result.dtype == pl.Datetime("ns", zone)


@pytest.mark.parametrize("start,expected", [
    ("1000-01-05", ["1000-01-31", "1000-02-28", "1000-03-31"]),
    ("9999-11-01", ["9999-11-30", "9999-12-31", "10000-01-31"]),
])
def test_month_end_beyond_narrow_calendar(start, expected):
    result = Pldt.date_range(start, periods=3, freq="ME", unit="us")
    assert ticks(result) == [tick(day) for day in expected]


def prepare(start, end, unit, zone=None):
    return _pldt_range_endpoints(
        start, end, _pldt_policies("raise", "raise"), None, unit,
        _pldt_named_zone_context(zone) if zone is not None else None,
        False, None, None, None, True, False, None, True,
    )


def test_exact_second_carrier_does_not_add_second_storage_to_pldt():
    value = 9223372036854775000
    result = prepare(value, None, "ms", "Etc/GMT-1")
    assert result.unit == "ms"
    assert result.carrier() == (9223372036858375, None, "s")


@pytest.mark.parametrize("unit", ("ms", "us", "ns"))
@pytest.mark.parametrize("start,end", ((0, 1000), (0, None), (None, 1000), (None, None)))
def test_ordinary_carrier_units_and_missing_endpoints_keep_their_values(unit, start, end):
    result = prepare(start, end, unit)
    assert result.unit == unit and result.carrier() == (start, end, unit)
