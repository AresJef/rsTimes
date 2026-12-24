"""Shared Polars inputs with independent offsets and physical ticks."""
from datetime import date, time
from io import BytesIO
import struct
from zoneinfo import ZoneInfo

import numpy as np
import polars as pl
from rstimes import Pldt


class PassiveZone(ZoneInfo):
    pass


def file_zone(kind=ZoneInfo, key="UTC"):
    # Frozen valid TZif v1: no transitions, one +02:00 type and its abbreviation.
    data = (b"TZif\0" + bytes(15) + struct.pack(">6l", 0, 0, 0, 0, 1, 4)
            + struct.pack(">lbb", 7200, 0, 0) + b"X+2\0")
    return kind.from_file(BytesIO(data), key=key)


def named_input(entry, name, length):
    numbers = list(range(length))
    texts = ["2024-01-01", "2024-01-02"][:length]
    if entry == "construct_list":
        result, expected = Pldt(numbers, unit="us", name=name), numbers
    elif entry == "construct_datetime_ndarray":
        result, expected = Pldt(np.array(numbers, dtype="datetime64[us]"), unit="us", name=name), numbers
    elif entry == "fromdatetime64_array":
        result, expected = Pldt.fromdatetime64(np.array(numbers, dtype="datetime64[us]"), unit="us", name=name), numbers
    elif entry == "construct_ndarray":
        result, expected = Pldt(np.array(numbers, dtype=np.int64), unit="us", name=name), numbers
    elif entry == "seconds_list":
        result, expected = Pldt.fromseconds(numbers, unit="us", name=name), [x*1000000 for x in numbers]
    elif entry == "seconds_series":
        result, expected = Pldt.fromseconds(pl.Series("source", numbers, dtype=pl.Int64), unit="us", name=name), [x*1000000 for x in numbers]
    elif entry == "microseconds_list":
        result, expected = Pldt.frommicroseconds(numbers, unit="us", name=name), numbers
    elif entry == "iso_list":
        result, expected = Pldt.fromisoformat(texts, unit="us", name=name), [1704067200000000, 1704153600000000][:length]
    elif entry == "strptime_list":
        result, expected = Pldt.strptime(texts, "%Y-%m-%d", unit="us", name=name), [1704067200000000, 1704153600000000][:length]
    elif entry == "strptime_series":
        result, expected = Pldt.strptime(pl.Series("source", texts, dtype=pl.String), "%Y-%m-%d", unit="us", name=name), [1704067200000000, 1704153600000000][:length]
    elif entry == "now":
        result, expected = Pldt.now(length, tz="UTC", unit="us", name=name), None
    elif entry == "fromdate_list":
        result, expected = Pldt.fromdate([date(2024,1,1)]*length, unit="us", name=name), [1704067200000000]*length
    elif entry == "combine":
        result, expected = Pldt.combine(date(2024,1,1), time(1), size=length, unit="us", name=name), [1704070800000000]*length
    elif entry == "date_range":
        result, expected = Pldt.date_range("2024-01-01", periods=length, freq="D", unit="us", name=name), [1704067200000000,1704153600000000][:length]
    else:
        assert entry == "calendar"
        result, expected = Pldt.fromordinal([719163+x for x in numbers], unit="us", name=name), [86400000000*x for x in numbers]
    assert type(result) is Pldt and result.dtype.time_unit == "us" and len(result) == length
    if expected is not None:
        assert result.to_physical().to_list() == expected
    return result


ENTRIES = ("construct_list", "construct_datetime_ndarray", "fromdatetime64_array", "construct_ndarray",
           "seconds_list", "seconds_series", "microseconds_list", "iso_list", "strptime_list",
           "strptime_series", "now", "fromdate_list", "combine", "date_range", "calendar")
