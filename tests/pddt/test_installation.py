"""Installed pandas subclass, nanosecond tails and exact fractional clocks."""
import numpy as np
import pandas as pd
import pytest
from datetime import timedelta
from fractions import Fraction
from rstimes import Pddt, Pydt, Delta, parse

pytestmark = pytest.mark.pandas


@pytest.mark.parametrize('unit',['s','ms','us','ns'])
def test_native_unit_and_nat(unit):
    ticks = [0, 1, np.iinfo(np.int64).min]
    values = np.array(ticks, dtype="i8").view(f"datetime64[{unit}]")
    result = Pddt(values, name="sample")
    assert isinstance(result,pd.DatetimeIndex)
    assert type(result) is Pddt
    assert result.unit == unit
    assert result.asi8.tolist() == ticks
    assert result.name == "sample"
    assert isinstance(result[:1],Pddt)



def test_existing_modules_still_import_and_run():
    assert Pydt(2024,1,1).add(days=1).day==2
    assert (Pydt(2024,1,1)+Delta(days=1)).day==2
    assert parse('2024-01-02').day==2


def test_existing_delta_preserves_timestamp_nanosecond_tail():
    start=pd.Timestamp('2024-01-31 12:34:56.123456789')
    result=Delta(days=1)+start
    assert result==pd.Timestamp('2024-02-01 12:34:56.123456789')
    assert result.nanosecond==789


def test_existing_delta_rounds_pandas_span_once():
    start=pd.Timestamp('2024-01-01 00:00:00.000000123')
    result=Delta(microsecond=1).to_timedelta(start)
    assert type(result) is timedelta
    assert result==timedelta(microseconds=1)


@pytest.mark.parametrize("value", ["0.5", "0.5" + "0" * 40,
                                  "0.123456789012345678901234567890",
                                  "0." + "0" * 40 + "1"])
@pytest.mark.parametrize("clock_unit,factor", [("h", 3_600_000_000_000),
                                              ("m", 60_000_000_000)])
@pytest.mark.parametrize("strict", [False, True])
@pytest.mark.parametrize("isoformat", [False, True])
def test_decimal_clock_matches_exact_rational_and_preserves_nat(value, clock_unit,
                                                               factor, strict, isoformat):
    text = "1970-01-01 " + value + clock_unit
    source = [text, None]
    result = Pddt(source, unit="ns", name="stamp", strict=strict, isoformat=isoformat)
    assert result.unit == "ns" and result.name == "stamp"
    assert result.asi8.tolist() == [int(Fraction(value) * factor), np.iinfo(np.int64).min]
    assert source == [text, None]
