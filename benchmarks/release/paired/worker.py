"""Run trusted Delta manifest rows in one isolated wheel installation."""
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from release.parser.worker import identity
from release.pydt.worker import canonical, failure
from parser_quality import clock_bound
from parser_timing import clocks, measure
sys.path.pop(0)

from datetime import date, datetime, timedelta
import json

import numpy as np
from dateutil.relativedelta import relativedelta
from rstimes import Delta, Pydt, _native, parse_str, parse_to_epoch


def workload(row):
    dt = datetime(2024, 5, 7, 15, 30, 1, 123456)
    scope = dict(Delta=Delta, date=date, timedelta=timedelta, np=np,
                 relativedelta=relativedelta, parse_str=parse_str, parse_epoch=parse_to_epoch,
                 p=Pydt(2024, 5, 7, 15, 30, 1, 123456, fold=0), dt=dt,
                 delta=Delta(months=1, days=3, hours=2), delta2=Delta(years=1, days=2),
                 values=[dt + timedelta(days=i) for i in range(1024)])
    exec(row["setup"], scope)
    expression = row["expression"]
    try:
        result = eval(expression, scope)
    except Exception as error:
        error.add_note(f"{row['id']}: {failure(error)}")
        raise
    exec(f"def run(n):\n    for _ in range(n):\n        {expression}", scope)
    return scope["run"], canonical(result)


def main():
    if not (sys.flags.isolated and sys.flags.dont_write_bytecode and _native.release_build()):
        raise ValueError("require -I -B and a release build")
    info = identity(Path(sys.argv[1]))
    if sys.version_info[:3] != (3, 15, 2):
        raise ValueError("expected CPython 3.15.2")
    info["argv"] = sys.orig_argv
    runs = {}
    outputs = {}
    for row in json.loads(sys.stdin.readline()):
        key = row["id"]
        runs[key], outputs[key] = workload(row)
    if sys._is_gil_enabled() != info["gil"][-1]:
        raise ValueError("GIL state changed during Delta workloads")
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
