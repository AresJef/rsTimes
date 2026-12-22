"""Negative controls for a prepared full self-comparison, outside timing."""
from datetime import timedelta, timezone
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bench import compare, read, require, verify
from worker import canonical, failure, from_unix_ms, identity
sys.path.pop(0)


def rejection(call):
    try:
        call()
    except ValueError as error:
        return str(error)
    raise AssertionError("mutation escaped")


def probe():
    root = Path(sys.argv[1])
    plan = read(root / "plan.json")
    spec = plan["sides"]["A"]
    info = identity(Path(spec["wheel"]))
    verify(info, spec, plan["abi"])
    output = read(root / "equivalence.json")["outputs"]["F06"][0]
    require(output == canonical(-0.0), "missing signed-zero control")
    evidence = {"zero": rejection(lambda: compare("F06", output, canonical(+0.0)))}
    utc = from_unix_ms(0)
    other = utc.replace(tzinfo=timezone(timedelta(0), "UTC"))
    evidence["utc"] = rejection(lambda: compare("M01", canonical(utc), canonical(other)))
    try:
        from_unix_ms(253402300800000)
    except OverflowError as error:
        failure(error)
        error.__notes__.append(error.__notes__[-1])
        evidence["duplicate"] = rejection(lambda: failure(error))
        error.__notes__.clear()
        evidence["note"] = rejection(lambda: failure(error))
    else:
        raise AssertionError("overflow missing")
    for key in ("abi", "wheel_sha256", "native_sha256"):
        changed = {**info, key: "wrong"}
        evidence[key] = rejection(lambda: verify(changed, spec, plan["abi"]))
    print(json.dumps(evidence))


if __name__ == "__main__":
    probe()
