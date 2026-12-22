"""Execute trusted Pydt manifest rows in one isolated wheel installation."""
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from release.parser.worker import identity
from parser_timing import clocks, measure
from parser_quality import clock_bound
sys.path.pop(0)

import builtins
import copy
from datetime import UTC, date, datetime, time, timedelta, timezone
import json
import pickle
from time import struct_time
from zoneinfo import ZoneInfo

import numpy as np
from dateutil.relativedelta import relativedelta
from rstimes import Delta, Pddt, Pldt, Pydt, parse, parse_str, parse_to_epoch, to_unix_ms
from rstimes.errors import _EntryNote


ISO_CALENDAR = type(date(2000, 1, 1).isocalendar())


class Child(Pydt):
    pass


def canonical(value):
    kind = type(value)
    if kind in (bool, int, str, type(None)):
        return [kind.__name__, value]
    if kind is float:
        return ["float", value.hex()]
    if kind is timedelta:
        return ["timedelta", value // timedelta(microseconds=1)]
    if kind in (timezone, ZoneInfo):
        return [kind.__name__, str(value), value is UTC]
    if kind in (datetime, Pydt, Child):
        fields = [value.year, value.month, value.day, value.hour, value.minute,
                  value.second, value.microsecond]
        state = canonical(getattr(value, "payload", None)) if kind is Child else None
        return [kind.__name__, fields, value.fold, canonical(value.tzinfo),
                value.tzname(), canonical(value.utcoffset()), state]
    if kind is date:
        return ["date", value.isoformat()]
    if kind is time:
        return ["time", value.isoformat(), value.fold, canonical(value.tzinfo)]
    if kind is relativedelta:
        return ["relativedelta", canonical(vars(value))]
    if kind is Delta:
        fields = ("years months days hours minutes seconds microseconds nanoseconds "
                  "year month day weekday hour minute second microsecond nanosecond")
        return ["Delta", [canonical(getattr(value, field)) for field in fields.split()]]
    if kind is Pddt:
        return ["Pddt", str(value.dtype), value.name, value.asi8.tolist(), value.notna().tolist()]
    if kind is Pldt:
        return ["Pldt", str(value.dtype), value.name, value.to_physical().to_list(),
                value.is_not_null().to_list()]
    if kind is struct_time:
        return ["struct_time", list(value), value.tm_zone, value.tm_gmtoff]
    if kind is ISO_CALENDAR:
        return ["IsoCalendarDate", list(value)]
    if kind in (list, tuple):
        return [kind.__name__, [canonical(item) for item in value]]
    if kind is set:
        return ["set", sorted(value)]
    if kind is dict:
        return ["dict", [[key, canonical(item)] for key, item in value.items()]]
    if kind is bytes:
        return ["pickle", canonical(pickle.loads(value))]
    raise TypeError(kind)


def failure(error):
    notes = []
    for note in getattr(error, "__notes__", []):
        if type(note) is _EntryNote:
            notes.append([str(note), note.field, note.preview, note.has_value, note.position, note.active])
        else:
            notes.append(canonical(note))
    cause = error.__cause__
    return [type(error).__module__, type(error).__qualname__, canonical(error.args),
            notes, None if cause is None else failure(cause)]


def prepare(row, config):
    fields = config["input_p"]
    dt = datetime.fromisoformat(config["dt"])
    aware = Pydt(*fields, tzinfo=UTC, fold=config["fold"])
    p = aware if row["id"] in config["aware_rows"] else Pydt(*fields, fold=config["fold"])
    zone = ZoneInfo(config["NY"])
    regional = Pydt(2024, 11, 3, 1, 30, tzinfo=zone, fold=1)
    child = Child(*fields, fold=config["fold"])
    if row["id"].startswith("R"):
        child.payload = [1, 2]
    env = dict(globals(), p=p, dt=dt, aware=aware, NY=zone, regional=regional,
               child=child, p2=Pydt(2024, 5, 6), day=dt.date(), clock=dt.time(),
               nano=np.datetime64(dt, "ns"), pydt=Pydt(2024, 5, 7, tzinfo=UTC),
               rd=relativedelta(months=1), td=timedelta(days=1),
               delta=Delta(**config["delta"]), delta2=Delta(**config["delta2"]),
               past=Pydt(1900, 1, 1, tzinfo=UTC), future=Pydt(9999, 1, 1, tzinfo=UTC))
    if row["id"] == "G03":
        env["values"] = [dt + timedelta(days=i) for i in range(config["values_count"])]
    if "blob" in row["expression"]:
        env.update(blob=pickle.dumps(regional), child_blob=pickle.dumps(child))
    exec(row.get("setup", ""), env)
    return env


def checked_output(key, result, before, env):
    if key in ("T01", "T02", "T03"):
        zone = None if key == "T02" else UTC
        after = datetime.now(zone)
        if type(result) is not Pydt or result.tzinfo is not zone or not before <= result <= after:
            raise ValueError("wrong clock type, zone or instant")
        return ["clock", zone is UTC]
    if key in ("T04", "T05") and result is not True:
        raise ValueError("wrong clock predicate")
    if key.startswith("R"):
        restored = pickle.loads(result) if type(result) is bytes else result
        source = env["regional"] if key <= "R04" else env["child"]
        if canonical(restored) != canonical(source):
            raise ValueError("restored value or subclass state changed")
        if type(source) is Child and (source.payload is restored.payload) != (key == "R05"):
            raise ValueError("wrong payload alias")
    return canonical(result)


def workload(row, config):
    env = prepare(row, config)
    expr = row["expression"]
    expected = row.get("error")
    source_types = (Pydt, Child, datetime, Delta, relativedelta, list)
    sources = [value for value in env.values() if type(value) in source_types]
    state = canonical(sources)
    before = datetime.now(None if row["id"] == "T02" else UTC)
    try:
        result = eval(expr, env)
    except Exception as error:
        if not expected or type(error) is not getattr(builtins, expected):
            raise
        output = failure(error)
    else:
        if expected:
            raise ValueError("expected error absent")
        output = checked_output(row["id"], result, before, env)
    if canonical(sources) != state:
        raise ValueError("source changed")
    if expected:
        expr = f"try:\n            {expr}\n        except {expected}:\n            pass"
    exec(f"def run(n):\n    for _ in range(n):\n        {expr}", env)
    return env["run"], output


def main():
    info = identity(Path(sys.argv[1]))
    if sys.version_info[:3] != (3, 15, 2):
        raise ValueError("expected CPython 3.15.2")
    config = json.loads((HERE / "performance-inputs.json").read_bytes())
    runs = {}
    outputs = {}
    for row in json.loads(sys.stdin.readline()):
        key = row["id"]
        try:
            runs[key], outputs[key] = workload(row, config)
        except Exception as error:
            error.add_note(key)
            raise
    if sys._is_gil_enabled() != info["gil"][-1]:
        raise ValueError("GIL state changed during Pydt workloads")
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
