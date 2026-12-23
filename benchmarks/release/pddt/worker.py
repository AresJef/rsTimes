"""Run trusted Pddt release expressions in one isolated wheel installation."""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from release.parser.worker import identity as wheel_identity
from release.pydt.worker import failure
from parser_quality import clock_bound
from parser_timing import clocks, measure
sys.path.pop(0)

import builtins
from datetime import UTC, datetime, timedelta, timezone
from hashlib import sha256
import json
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import polars as pl
from rstimes import Delta, Pddt, Pldt, _native


def identity(wheel):
    info = wheel_identity(wheel)
    if not (sys.flags.isolated and sys.flags.dont_write_bytecode and _native.release_build()):
        raise ValueError("require -I -B and a release build")
    if sys.version_info[:3] != (3, 15, 2) or pd.__version__ != "3.0.6":
        raise ValueError("expected CPython 3.15.2 and pandas 3.0.6")
    if Pddt([0], unit="s").year.tolist() != [1970]:
        raise ValueError("Pddt sentinel failed")
    info["gil"][-1] = sys._is_gil_enabled()
    if info["gil"][-1] != info["gil"][0]:
        raise ValueError("GIL changed during computation")
    return info


def canonical(value):
    """Hash full ordered buffers, including validity independently of payload."""
    kind = type(value)
    result = dict(kind=f"{kind.__module__}.{kind.__qualname__}")
    if isinstance(value, pd.DataFrame):
        return dict(result, index=canonical(value.index), columns=canonical(value.columns),
                    data=[canonical(column.array) for _, column in value.items()])
    if isinstance(value, pd.Series):
        return dict(result, index=canonical(value.index), name=repr(value.name),
                    data=canonical(value.array))
    if isinstance(value, (pd.Index, pd.api.extensions.ExtensionArray)):
        mask = np.asarray(value.isna())
        result.update(dtype=repr(value.dtype), name=repr(getattr(value, "name", None)),
                      size=len(value), missing=sha256(mask.tobytes()).hexdigest())
        if hasattr(value, "asi8"):
            result.update(unit=value.unit, tz=canonical(getattr(value, "tz", None)))
            payload = value.asi8.tobytes()
        elif pd.api.types.is_numeric_dtype(value.dtype):
            dtype = getattr(value.dtype, "numpy_dtype", value.dtype)
            payload = value.to_numpy(dtype=dtype, na_value=0).tobytes()
        else:
            payload = repr(value.tolist()).encode()
        return dict(result, values=sha256(payload).hexdigest())
    if value is None or kind in (bool, str, timezone, ZoneInfo):
        return dict(result, value=repr(value), utc=value is UTC)
    raise TypeError(kind)


def workload(row):
    size = row["size"]
    dt = datetime(2024, 5, 7, 15, 30, 1, 123456)
    data = np.datetime64(dt, "ns") + np.arange(size, dtype="timedelta64[ns]") * 1_000_000_001
    masked = data.copy()
    masked[2::7] = np.datetime64("NaT", "ns")
    env = dict(globals(), size=size, data=data, dt=dt, epoch=np.datetime64(0, "s"),
               x=Pddt(data, name="time"), missing=Pddt(masked, name="time"),
               years=np.full(size, 2024), fixed=timezone(timedelta(hours=5, minutes=30)),
               ny=ZoneInfo("America/New_York"))
    exec(row.get("setup", ""), env)
    expr = row["expression"]
    expected = row.get("error")
    before = canonical(env["x"])
    try:
        result = eval(expr, env)
    except Exception as error:
        if not expected or type(error) is not getattr(builtins, expected):
            raise
        output = failure(error)
        expr = f"try:\n            {expr}\n        except {expected}:\n            pass"
    else:
        if expected:
            raise ValueError("missing expected failure")
        output = canonical(result)
    if canonical(env["x"]) != before:
        raise ValueError("source changed")
    exec(f"def run(n):\n    for _ in range(n):\n        {expr}", env)
    return env["run"], output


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
    if sys._is_gil_enabled() != info["gil"][-1]:
        raise ValueError("GIL changed during workloads")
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
