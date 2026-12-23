"""Run only trusted release inventory expressions in one installed environment."""
import sys

startup = sys._is_gil_enabled()
import builtins
import copy
from datetime import datetime
from functools import cache
from hashlib import sha256
import json
from pathlib import Path
import pickle
import time
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from release.parser.worker import identity as wheel_identity
from release.pydt.worker import failure
from parser_quality import clock_bound
from parser_timing import clocks, measure
sys.path.pop(0)

import numpy as np
import polars as pl
from rstimes import Delta, Pldt, _native
from rstimes._core.polars_interop import plain_series

imported = sys._is_gil_enabled()


def identity(wheel):
    info = wheel_identity(wheel)
    if not (sys.flags.isolated and sys.flags.dont_write_bytecode and _native.release_build()):
        raise ValueError("require -I -B and release build")
    if sys.version_info[:3] != (3, 15, 2) or pl.__version__ != "2.1.0":
        raise ValueError("expected CPython 3.15.2 and Polars 2.1.0")
    x = Pldt(["2024-02-29"], name="s")
    result = x.to_frame().lazy().select(pl.col("s").pldt.year).collect()
    if x.year.to_list() != [2024] or result["s"].to_list() != [2024]:
        raise ValueError("Pldt sentinel")
    info["gil"] = [startup, imported, sys._is_gil_enabled()]
    if info["gil"] != [info["abi"] == "cp315"] * 3:
        raise ValueError("GIL mismatch")
    info["threads"] = pl.thread_pool_size()
    return info


def canonical(value):
    kind = type(value)
    meta = dict(kind=f"{kind.__module__}.{kind.__qualname__}")
    if isinstance(value, tuple):
        return [canonical(pl.select(expr)) for expr in value]
    if isinstance(value, pl.DataFrame):
        return dict(meta, columns=[canonical(series) for series in value])
    if isinstance(value, pl.Schema):
        return dict(meta, schema=[(name, str(dtype)) for name, dtype in value.items()])
    if isinstance(value, pl.Series):
        meta.update(name=value.name, dtype=str(value.dtype), length=len(value),
                    nulls=sha256(bytes(value.is_null())).hexdigest())
        data = value.to_physical().to_list()
    elif isinstance(value, np.ndarray):
        meta.update(dtype=str(value.dtype), shape=value.shape)
        data = value.tolist() if value.dtype.hasobject else value.tobytes()
    elif isinstance(value, set):
        data = sorted(value)
    elif isinstance(value, (bool, str, ZoneInfo, type(None))):
        data = value
    else:
        raise TypeError(kind)
    return dict(meta, digest=sha256(repr(data).encode()).hexdigest())


class Callback:
    def __radd__(self, other):
        return other.add(days=1)


@cache
def inputs(size):
    dt = datetime(2024, 5, 7, 15, 30, 1, 123456)
    data = np.datetime64(dt, "ns") + np.arange(size, dtype="timedelta64[ns]") * 1_000_000_001
    x = Pldt(data, name="s")
    ny = "America/New_York"
    s = pl.Series(x)
    chunks = pl.concat([s[:size // 2], s[size // 2:]], rechunk=False).rename("chunks")
    if size > 1 and chunks.n_chunks() < 2:
        raise ValueError("chunk fixture collapsed")
    masked = s.set(pl.Series(np.arange(size) % 7 == 0), None).rename("masked")
    minimum = pl.Series("minimum", [-2**63] * size, dtype=pl.Datetime("ns"))
    aware = x.tz_localize("UTC")
    regional = x.tz_localize(ny)
    frame = pl.DataFrame(dict(s=s, y=s.dt.offset_by("-1d"),
                              utc=aware, regional=regional, masked=masked, minimum=minimum,
                              chunks=chunks, dates=s.dt.date(), text=["2024-02-29"] * size,
                              seconds=[1700000000] * size, years=[2024] * size,
                              ordinal=[dt.toordinal()] * size, offsets=[1] * size))
    env = dict(globals(), **frame.to_dict(as_series=True))
    env.update(size=size, data=data, dt=dt, x=x, frame=frame, ny=ny,
               aware=aware, regional=regional, masked=Pldt(masked), minimum=Pldt(minimum),
               delta=Delta(months=1, days=2), callback=Callback())
    return env


def workload(row):
    env = inputs(row["size"]).copy()
    stage = row["stage"]
    if stage == "eager":
        expression = row["call"]
    else:
        env["expr"] = eval(row["expr"], env)
        env["plan"] = env["frame"].lazy().select(env["expr"])
        expression = dict(create=row["expr"], schema="plan.collect_schema()",
                          select="frame.select(expr)", lazy="plan.collect()",
                          streaming="plan.collect(engine='streaming')")[stage]
    expected = row.get("error")
    before = canonical(env["x"])
    try:
        result = eval(expression, env)
    except Exception as error:
        if not expected or type(error) is not getattr(builtins, expected):
            raise
        output = failure(error)
        expression = f"try:\n            {expression}\n        except {expected}:\n            pass"
    else:
        if expected:
            raise ValueError("missing failure")
        if stage == "create":
            result = env["frame"].select(result)
        output = canonical(result)
    if before != canonical(env["x"]):
        raise ValueError("source changed")
    exec(f"def run(n):\n    for _ in range(n):\n        {expression}", env)
    return env["run"], output


def main():
    info = identity(Path(sys.argv[1]))
    runs, outputs, models = {}, {}, {}
    for row in json.loads(sys.stdin.readline()):
        key = row["id"]
        try:
            runs[key], outputs[key] = workload(row)
        except Exception as error:
            error.add_note(key)
            raise
        models[key] = row["model"]
    if sys._is_gil_enabled() != startup:
        raise ValueError("GIL changed")
    print(json.dumps([info, outputs]), flush=True)
    for line in sys.stdin:
        if line.strip() == "clock":
            proof = clocks()
            response = [clock_bound(proof), proof]
        else:
            key, n = json.loads(line)
            start = time.process_time_ns()
            response = measure(runs[key], n)
            response.update(model=models[key], process_CPU=time.process_time_ns() - start)
        print(json.dumps(response), flush=True)


if __name__ == "__main__":
    main()
