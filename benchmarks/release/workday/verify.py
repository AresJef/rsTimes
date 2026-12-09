"""Check independent, complete outputs outside the timed public invocation."""
from datetime import date, datetime, timedelta
import pickle


_DELTA_FIELDS = (
    "years", "months", "days", "hours", "minutes", "seconds", "microseconds", "nanoseconds",
    "year", "month", "day", "weekday", "hour", "minute", "second", "microsecond", "nanosecond",
)


def delta_values(value, days=0, nanoseconds=0, microseconds=0):
    assert [getattr(value, name) for name in _DELTA_FIELDS] == [
        0, 0, days, 0, 0, 0, microseconds, nanoseconds, *([None] * 9)
    ]


def verify_result(value, row, scope):
    ident = row["id"]
    expected = row["expected"]
    pd, pl, np = (scope[key] for key in ("pd", "pl", "np"))
    Pddt, Pldt, Delta, Pydt = (scope[key] for key in ("Pddt", "Pldt", "Delta", "Pydt"))
    if ident.startswith("CP"):
        subject = scope["subject"]
        v = pickle.loads(value) if ident == "CP06" else value
        assert type(v) is type(subject) and v is not subject
        if ident in ("CP10", "CP11", "CP12"):
            if ident == "CP10":
                assert v.name == "new" and v.unit == "ns" and v.tz is None and v.asi8.tolist() == [1, 2]
                assert v.entry == [7] and v.entry is subject.entry
            else:
                delta_values(v, days=1, nanoseconds=7 if ident == "CP11" else 0)
                assert v.entry == [2] and (v.entry is subject.entry) is (ident == "CP12")
            return (v, v.entry)
        ticks = [1, 2] if int(ident[2:]) <= 6 else [None, *range(1, 1024)]
        assert v.dtype == pl.Datetime("ms") and v.name == expected["name"]
        assert v.to_physical().to_list() == ticks
        assert v.flags == {"SORTED_ASC": True, "SORTED_DESC": False}
        if ident in ("CP01", "CP02", "CP03", "CP04"):
            a = pl.Series.to_numpy(v, allow_copy=False)
            b = pl.Series.to_numpy(subject, allow_copy=False)
            assert np.shares_memory(a, b) is (ident != "CP04")
        return (v, v.flags)
    if ident in ("PA01", "PA03"):
        target = datetime(2024, 1, 2, 3, 4, 5, 123456) if ident == "PA01" else datetime(2024, 1, 2, 12, 34, 56)
        assert type(value) is datetime and value == target and value.tzinfo is None
        return value
    if ident in ("PA02", "SE01", "AR06"):
        assert type(value) is type(expected) and value == expected
        return value
    if ident == "SE03":
        assert type(value) is Pydt and value.utcoffset() == timedelta(hours=8)
        assert (value.year, value.month, value.day, value.hour) == (2024, 1, 1, 0)
        assert type(value.tzinfo) is scope["ZoneInfo"] and value.tzinfo.key == "Asia/Shanghai"
        return value
    if ident in ("SE02", "FM01", "FM02"):
        values = value.tolist()
        if ident == "FM02":
            values = [None if pd.isna(item) else item for item in values]
        assert values == expected["values"]
        if "name" in expected:
            assert value.name == expected["name"]
        return value
    if ident in ("AR01", "AR02", "AR03", "Q161", "Q162"):
        assert type(value) is Delta
        days, nanos = {
            "AR01": (2, 0), "AR02": (-2, 0), "AR03": (0, 0),
            "Q161": (2, 17), "Q162": (2, 17),
        }[ident]
        delta_values(value, days, nanos, microseconds=125000 if ident == "AR03" else 0)
        return value
    if ident in ("AR04", "AR05"):
        assert type(value) is list
        if ident == "AR04":
            assert len(value) == 32 and all(type(item) is Pydt and item == datetime(2024, 1, 2) for item in value)
        else:
            assert len(value) == 2 and type(value[0]) is Pydt and value[0] == datetime(2024, 1, 2)
            assert type(value[1]) is date and value[1] == date(2024, 1, 3)
        return value
    if ident == "AR07":
        assert type(value) is scope["Day"] and value == date(2024, 2, 29)
        return value
    if ident == "AR09":
        assert type(value) is Pydt and value == datetime(1970, 1, 1, 0, 0, 0, 125000)
        return value
    if ident in ("Q101", "Q104"):
        assert type(value) is dict and value["january"] == 1 and value["december"] == 12
        return value
    if ident == "Q102":
        restore, args, state = value
        assert callable(restore) and args == () and state[:4] == ("rstimes.Configs", 2, True, False)
        tables = state[4]
        assert len(tables) == 8 and tables[4]["january"] == 1
        return (state[:4], [sorted(table) if type(table) is set else table for table in tables], state[5])
    if ident == "Q103":
        assert value is True and scope["specific"].month == {"term": 2}
        return value
    if ident == "Q151":
        assert type(value) is Pydt and value == datetime(2021, 1, 3)
        return value
    if ident == "Q163":
        assert value is None
        delta_values(scope["subject"], days=2, nanoseconds=17)
        return value
    if expected.get("polars_strings"):
        series = value.to_series() if type(value) is pl.DataFrame else value
        assert type(series) is pl.Series and series.dtype == pl.String
        assert series.name == expected["name"] and series.to_list() == expected["values"]
        return value

    # Every temporal array is checked at the tick level, with its real unit,
    # coordinate system, sequence, validity and requested metadata.
    series = value
    if type(value) is pl.DataFrame:
        assert value.columns == [expected["name"]]
        series = value.to_series()
    unit = expected.get("unit", "ns")
    zone = expected.get("zone")
    if isinstance(series, pl.Series):
        assert series.dtype == pl.Datetime(unit, zone)
        ticks = series.to_physical().to_list()
    else:
        assert isinstance(series, pd.DatetimeIndex)
        assert series.unit == unit and (str(series.tz) if series.tz is not None else None) == zone
        ticks = [None if tick == -(1 << 63) else tick for tick in series.asi8.tolist()]
        if "freq" in expected:
            actual_freq = None if series.freq is None else type(series.freq).__name__
            assert actual_freq == expected["freq"]
    if "name" in expected:
        assert series.name == expected["name"]
    if "oracle" in expected:
        target = scope[expected["oracle"]].asi8.tolist()
    elif "offset_cycle_hours" in expected:
        start, offsets = (expected[key] for key in ("utc_start", "offset_cycle_hours"))
        target = [start - (i % offsets) * 3_600_000_000 for i in range(expected["count"])]
    elif "step" in expected:
        target = [expected["start"] + expected["step"] * i for i in range(expected["count"])]
    elif "ticks" in expected:
        target = expected["ticks"] * expected.get("repeat", 1)
    else:
        tick = expected["tick"] if "tick" in expected else expected["same_tick"]
        target = [tick] * expected["count"]
    assert ticks == target, (ident, ticks[:5], target[:5], len(ticks), len(target))
    return value
