"""One isolated installation per process. Only trusted repository rows execute."""
import sys

startup = sys._is_gil_enabled()
import copy
from datetime import UTC, date, datetime, timedelta, timezone
from hashlib import sha256
from importlib import metadata
import json
from pathlib import Path
import pickle
import struct
import sysconfig
from zipfile import ZipFile
from zoneinfo import ZoneInfo

import rstimes
from rstimes import (Configs, Pydt, from_unix_ms, parse, parse_str, parse_to_epoch,
                     parse_to_float, parse_to_integer, to_unix_ms)
from rstimes import _native
from rstimes.errors import _EntryNote

imported = sys._is_gil_enabled()
import numpy as np
import pandas as pd
from dateutil.parser import parserinfo

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from parser_timing import clocks, measure
from parser_quality import clock_bound
sys.path.pop(0)


def identity(wheel):
    package = Path(rstimes.__file__).resolve()
    native = Path(_native.__file__).resolve()
    abi = "cp315t" if sysconfig.get_config_var("Py_GIL_DISABLED") else "cp315"
    if (sys.implementation.name != "cpython" or sys.version_info[:2] != (3, 15)
            or f"-cp315-{abi}-" not in wheel.name
            or not package.is_relative_to(Path(sys.prefix).resolve())
            or native.parent != package.parent):
        raise ValueError("unexpected runtime or package path")
    version = metadata.version("rstimes")
    if wheel.name.split("-")[1] != version:
        raise ValueError("installed product version mismatch")
    with ZipFile(wheel) as archive:
        for name in archive.namelist():
            if name.startswith("rstimes/") and not name.endswith("/"):
                if archive.read(name) != (package.parent.parent / name).read_bytes():
                    raise ValueError(f"wheel installation mismatch: {name}")
        if "rstimes/" + native.name not in archive.namelist():
            raise ValueError("missing native extension")
    if parse_to_epoch("1970-01-01T00:00:00.000000007", unit="ns") != 7:
        raise ValueError("epoch sentinel")
    gil = [startup, imported, sys._is_gil_enabled()]
    if gil != [abi == "cp315"] * 3:
        raise ValueError("GIL state changed")
    return dict(abi=abi, python=sys.version, gil=gil, executable=sys.executable,
                package=str(package), native=str(native),
                wheel_sha256=sha256(wheel.read_bytes()).hexdigest(),
                native_sha256=sha256(native.read_bytes()).hexdigest(),
                version=version, dependencies={d.name: d.version for d in metadata.distributions()
                                               if d.name.lower() != "rstimes"})


class CustomInfo(parserinfo):
    MONTHS = [("customjanuary",)] + parserinfo.MONTHS[1:]


class Integer(int):
    pass


class Text(str):
    def __repr__(self):
        raise AssertionError("business repr")


class Child(datetime):
    trace = None

    def utcoffset(self):
        if self.trace is not None:
            self.trace.append("utcoffset")
        return super().utcoffset()

    def astimezone(self, tz):
        if self.trace is not None:
            self.trace.append("astimezone")
        return super().astimezone(tz)

    def __sub__(self, other):
        if self.trace is not None:
            self.trace.append("sub")
        return super().__sub__(other)


def canonical(value):
    kind = type(value)
    if kind is float:
        return ["float", struct.pack(">d", value).hex()]
    if kind in (bool, int, str, type(None)):
        return [kind.__name__, value]
    if kind is tuple:
        return [canonical(item) for item in value]
    if kind is dict:
        return ["dict", sorted(value.items())]
    if kind is Configs:
        fields = "yearfirst dayfirst jump pertain utc tzoffset tzone month weekday hms ampm"
        state = {}
        for field in fields.split():
            item = getattr(value, field)
            state[field] = sorted(item) if type(item) is set else item
        return ["Configs", state]
    if kind in (datetime, pd.Timestamp, Pydt, Child):
        tz = value.tzinfo
        offset = value.utcoffset()
        return [kind.__module__, kind.__qualname__, value.year, value.month, value.day,
                value.hour, value.minute, value.second, value.microsecond,
                getattr(value, "nanosecond", 0), value.fold, tz is UTC, type(tz).__module__,
                type(tz).__qualname__, getattr(tz, "key", None), value.tzname(),
                None if offset is None else offset // timedelta(microseconds=1)]
    raise TypeError(kind.__name__)


def failure(error):
    notes = getattr(error, "__notes__", [])
    note = notes[-1] if notes else None
    if type(error) is OverflowError and (type(note) is not _EntryNote or len(notes) != 1):
        raise ValueError("expected exactly one _EntryNote")
    detail = None
    if type(note) is _EntryNote:
        detail = [str.__str__(note), note.field, note.preview, note.has_value, note.position, note.active]
    return [type(error).__module__, type(error).__qualname__, error.args, detail]


def workload(row):
    dt = datetime(2024, 5, 7, 15, 30, 1, 123456)
    zone = ZoneInfo("America/New_York")
    cfg = Configs()
    cfg.add_tzone(zone.key)
    env = dict(globals(), cfg=cfg, dt=dt, day=dt.date(), info=parserinfo(),
               custom_info=CustomInfo(dayfirst=True), subint=Integer(-1),
               text_child=Text("2024-05-07"), nano=np.datetime64("2024-05-07T15:30:01.123456789"),
               utc=dt.replace(tzinfo=UTC), fixed=dt.replace(tzinfo=timezone(timedelta(hours=8))),
               regional=datetime(2024, 11, 3, 1, 30, fold=1, tzinfo=zone),
               pydt=Pydt(2024, 5, 7, tzinfo=UTC), child=Child(2024, 5, 7, tzinfo=UTC),
               outside=datetime.min.replace(tzinfo=timezone(timedelta(hours=1))))
    exec(row["setup"], env)
    expr = row["expression"]
    expected = row.get("error")
    if row["id"] == "U05":
        Child.trace = []
    try:
        result = eval(expr, env)
    except Exception as error:
        if type(error).__name__ != expected:
            raise
        output = failure(error)
    else:
        if expected:
            raise ValueError("expected error absent")
        output = canonical(result)
    if Child.trace is not None:
        if Child.trace != ["utcoffset", "astimezone", "sub"]:
            raise ValueError("datetime protocol changed")
        Child.trace = None
    if expected:
        expr = f"try:\n            {expr}\n        except {expected}:\n            pass"
    exec(f"def run(n):\n    for _ in range(n):\n        {expr}", env)
    state = canonical(cfg) if "cfg" in expr else None
    return env["run"], [output, state]


def main():
    info = identity(Path(sys.argv[1]))
    runs = {}
    outputs = {}
    for row in json.loads(sys.stdin.readline()):
        key = row["id"]
        try:
            runs[key], outputs[key] = workload(row)
        except Exception as error:
            error.add_note(key)
            raise
    print(json.dumps([info, outputs]), flush=True)
    for line in sys.stdin:
        if line.strip() == "clock":
            proof = clocks()
            response = [clock_bound(proof), proof]
        else:
            key, n = json.loads(line)
            response = measure(runs[key], n)
        print(json.dumps(response), flush=True)


if __name__ == "__main__":
    main()
