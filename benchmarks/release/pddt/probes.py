"""Check the M3 Pddt surface and high-risk pandas protocols outside timing."""
import argparse
import inspect
import json
from datetime import UTC, timedelta, timezone
from hashlib import sha256
from pathlib import Path
import pickle
import sys
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from bench import paired
from worker import Delta, Pddt, canonical, identity, np, pd, pl
sys.path.pop(0)
from rstimes.pddt import _PddtNamespace, _UNSET


def surface():
    members = {}
    for name, descriptor in vars(Pddt).items():
        if isinstance(descriptor, (staticmethod, classmethod)):
            method = descriptor.__func__
        elif isinstance(descriptor, property):
            method = descriptor.fget
        elif inspect.isfunction(descriptor):
            method = descriptor
        else:
            continue
        members[name] = [type(descriptor).__name__, str(inspect.signature(method))]
    base_names = {name for cls in pd.DatetimeIndex.__mro__ if cls is not object
                  for name in vars(cls)}
    overlap = sorted(set(members) & (base_names | set(vars(object))))
    replace = inspect.signature(_PddtNamespace.replace)
    paired.require(replace.parameters["tzinfo"].default is _UNSET, "wrong tzinfo sentinel")
    signatures = dict(members, replace=str(replace).replace(repr(_UNSET), "_UNSET"))
    digest = sha256(json.dumps(signatures, sort_keys=True).encode()).hexdigest()
    return dict(base=Pddt.__base__ is pd.DatetimeIndex, count=len(members),
                new=isinstance(vars(Pddt)["__new__"], staticmethod),
                overlap=len(overlap), non_object=len(set(overlap) & base_names),
                stub=Path(inspect.getfile(Pddt)).with_suffix(".pyi").exists(),
                digest=digest), members, overlap


def raises(kind, function):
    try:
        function()
    except kind as exc:
        return [type(exc).__name__, str(exc)]
    raise AssertionError(f"expected {kind}")


def protocols(check):
    x = Pddt([0, 1], unit="s")
    series = pd.Series(pd.to_timedelta([1, 2], unit="s"), index=["b", "a"])
    result = x + series
    check("H1", [x.__add__(series) is NotImplemented, type(result) is pd.Series,
                 result.index.tolist(), result.array.as_unit("s").asi8.tolist()],
          [True, True, ["b", "a"], [1, 3]])
    missing = Pddt([0, None], unit="s")
    wide = Pddt([10**17], unit="s")
    check("H2.year", [str(v.year.dtype) for v in (x, wide, missing)],
          ["int32", "int64", "float64"])
    iso = missing.isoyear()
    check("H2.isoyear", [str(iso.dtype), iso.name, int(iso[0]), iso[1] is pd.NA],
          ["Int64", "isoyear", 1970, True])
    frame = missing.isocalendar()
    check("H2.iso", [frame.columns.tolist(), list(map(str, frame.dtypes)),
                     list(map(int, frame.iloc[0])), frame.iloc[1].isna().all().item()],
          [["year", "week", "day"], ["Int64", "UInt32", "UInt32"], [1970, 1, 4], True])
    before = canonical(frame)
    clone = frame.copy(deep=True)
    restored = pickle.loads(pickle.dumps(frame))
    frame.iloc[0, 0] = 2000
    check("H2.isolation", [canonical(v) == before for v in
                            (frame, clone, restored, missing.isocalendar())],
          [False, True, True, True])
    for zone, dst in [(UTC, -1), (ZoneInfo("UTC"), 0)]:
        aware = missing.tz_localize(zone)
        for method in ("timedf", "utctimedf"):
            result = getattr(aware, method)()
            check(f"H2.{type(zone).__name__}.{method}",
                  [list(map(str, result.dtypes)), int(result.iloc[0, -1]),
                   bool(result.iloc[1].isna().all())],
                  [["Int64"] + ["Int8"] * 6 + ["Int16", "Int8"], dst if method == "timedf" else 0, True])

    class Counted(Pddt):
        calls = 0

        def __len__(self):
            self.calls += 1
            return super().__len__()

    counted = Counted([0], unit="s")
    counted.calls = 0
    error = raises(ValueError, lambda: counted.pddt.replace(day=2, ambiguous="bad"))
    check("H3.policy", [error[0], "ambiguous" in error[1], counted.calls], ["ValueError", True, 0])
    counted.isoyear()
    _ = counted.year
    check("H3.length", counted.calls, 0)
    generated = Pddt.fromdayofyear((year for year in [2023, 2024]), 60)
    check("H3.generator", generated.strftime("%Y-%m-%d").tolist(), ["2023-03-01", "2024-02-29"])
    overflow = raises(OverflowError, lambda: Pddt([0], unit="s") + Delta(years=2**63 - 1))
    check("N3", overflow, ["OverflowError", "Pddt.__add__(): result[0]: date is outside the "
                           "requested unit; explicitly choose a coarser unit"])
    zone = timezone(timedelta(milliseconds=500))
    source = Pddt([None, 0], unit="s")
    inexact = raises(ValueError, lambda: source.tz_switch(zone, base_tz=zone, naive=True))
    check("N4", inexact, ["ValueError", "Pddt.tz_switch(): result[1]: cannot preserve this "
                          "date at the requested unit; choose a finer unit"])
    for infer in (True, False):
        with pd.option_context("future.infer_string", infer):
            for values in ([], [None, None], [0, None]):
                dates = Pddt(values, unit="s")
                actual = dates.strftime("%Y")
                host = pd.DatetimeIndex(dates).strftime("%Y")
                check(f"N6.{infer}.{values}", repr(actual.dtype), repr(host.dtype))
    raw = np.arange(3, dtype="i8") + 1
    spans = pl.Series(raw).cast(pl.Duration("us"))

    class Reentrant(Pddt):
        armed = False

        def __len__(self):
            if self.armed:
                raw[:] = 10
            return super().__len__()

    dates = Reentrant([1, 1, 1], unit="us")
    dates.armed = True
    check("snapshot", [(dates + spans).asi8.tolist(), raw.tolist()], [[2, 3, 4], [10] * 3])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("--side", choices=["A", "B"], default="A")
    parser.add_argument("--expect-stub", action=argparse.BooleanOptionalAction, default=True)
    args = parser.parse_args()
    root = args.root
    plan = paired.read(root / "plan.json")
    spec = plan["sides"][args.side]
    info = identity(Path(spec["wheel"]))
    paired.verify(info, spec, plan["abi"])
    paired.compare("installation", info, paired.read(root / "equivalence.json")["identities"][args.side])
    evidence = {}

    def check(key, actual, expected):
        paired.compare(key, actual, expected)
        # Change one observed field at a time, retaining the remaining observations.
        fields = actual if isinstance(actual, (list, dict)) else [actual]
        keys = fields.keys() if isinstance(fields, dict) else range(len(fields))
        for field in keys:
            altered = fields.copy()
            value = fields[field]
            if isinstance(value, bool):
                altered[field] = not value
            elif isinstance(value, int):
                altered[field] = value + 1
            elif isinstance(value, list):
                altered[field] = value[:-1]
            else:
                altered[field] = str(value) + "!"
            mutation = altered if isinstance(actual, (list, dict)) else altered[0]
            raises(ValueError, lambda: paired.compare(key, mutation, expected))
        evidence[key] = dict(observed=actual, rejected=len(fields))

    observed, members, overlap = surface()
    check("surface", observed, dict(base=True, count=126, new=True, overlap=27,
                                    non_object=25, stub=args.expect_stub,
                                    digest="42da896d8ac83b2345e7762f5546085a9fb3c3bc2283f3e956ba810c95b26f90"))
    protocols(check)
    sample = Pddt([0, None], unit="s", name="date", tz=UTC)
    reference = canonical(sample)
    variants = {
        "name": sample.rename("other"),
        "unit": sample.as_unit("ms"),
        "tz": sample.tz_convert(ZoneInfo("UTC")),
        "validity": Pddt([0, 0], unit="s", name="date", tz=UTC),
        "ticks": Pddt([1, None], unit="s", name="date", tz=UTC),
    }
    for key, variant in variants.items():
        raises(ValueError, lambda: paired.compare(key, canonical(variant), reference))
        evidence["output." + key] = dict(rejected=1)
    for key in ("abi", "wheel_sha256", "native_sha256"):
        changed = dict(info, **{key: "wrong"})
        raises(ValueError, lambda: paired.verify(changed, spec, plan["abi"]))
        evidence[key] = dict(rejected=1)
    print(json.dumps(dict(identity=info, members=members, overlap=overlap, checks=evidence), indent=2))


if __name__ == "__main__":
    main()
