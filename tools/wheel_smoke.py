"""Run with the clean wheel environment's Python -I; fail on native regressions."""
import argparse
import copy
from datetime import date, datetime
import hashlib
from importlib.metadata import distribution, version
import json
import os
from pathlib import Path
import pickle
import platform
import sys
import sysconfig
from typing import TYPE_CHECKING

if sys.version_info < (3, 13):
    raise SystemExit("wheel_smoke requires Python >= 3.13")

if __name__ == "__main__" and (not __debug__ or os.environ.get("PYTHONOPTIMIZE")):
    raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    from distribution_manifest import LICENSES
    from check_typing import check_native
finally:
    sys.path.pop(0)


def _check_licenses(installed_files: list[str]) -> None:
    for filename in LICENSES:
        if not any(path.endswith("/" + filename) for path in installed_files):
            raise AssertionError(filename)


def main() -> None:
    if not __debug__ or os.environ.get("PYTHONOPTIMIZE"):
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")
    parser = argparse.ArgumentParser()
    parser.add_argument("--require-macos-arm64-313", action="store_true")
    parser.add_argument("--expect-version")
    parser.add_argument("--with-pandas", action="store_true")
    parser.add_argument("--with-polars", action="store_true")
    dateutil = parser.add_mutually_exclusive_group()
    dateutil.add_argument("--with-dateutil", action="store_true")
    dateutil.add_argument("--without-dateutil", action="store_true")
    args = parser.parse_args()
    free_threaded = bool(sysconfig.get_config_var("Py_GIL_DISABLED"))
    gil_at_start = sys._is_gil_enabled()
    if free_threaded:
        if gil_at_start is not False:
            raise AssertionError("GIL was enabled before installed-package imports")
    if args.require_macos_arm64_313:
        if not (sys.platform == "darwin" and platform.machine() == "arm64"):
            raise AssertionError()
        if sys.version_info[:2] != (3, 13):
            raise AssertionError()
        if sysconfig.get_config_var("Py_GIL_DISABLED"):
            raise AssertionError()

    import numpy as np
    import rstimes
    from rstimes import Configs, Delta, Pydt, parse, parse_str, parse_to_epoch, from_unix_ms, to_unix_ms
    import rstimes._native as native
    if native._free_threaded_build() is not free_threaded:
        raise AssertionError()
    gil_after_import = sys._is_gil_enabled()
    if free_threaded and gil_after_import:
        raise AssertionError("installed imports enabled the GIL")

    if not Path(rstimes.__file__).resolve().is_relative_to(Path(sys.prefix).resolve()):
        raise AssertionError()
    if not Path(native.__file__).resolve().is_relative_to(Path(sys.prefix).resolve()):
        raise AssertionError()
    if not (Path(native.__file__).suffix in (".so", ".pyd") and native.release_build()):
        raise AssertionError()
    if args.expect_version:
        if version("rsTimes") != args.expect_version:
            raise AssertionError()
    package = Path(rstimes.__file__).parent
    payload_sha256 = {}
    source_package = Path(__file__).resolve().parents[1] / "src/rstimes"
    for source in sorted(source_package.rglob("*")):
        relative = source.relative_to(source_package)
        if source.is_file() and "__pycache__" not in relative.parts and source.suffix not in (".so", ".pyd", ".pyc"):
            contents = (package / relative).read_bytes()
            if contents != source.read_bytes():
                raise AssertionError(relative)
            payload_sha256[relative.as_posix()] = hashlib.sha256(contents).hexdigest()
    for filename in ("__init__.pyi", "delta.pyi", "parser.pyi", "pldt.pyi", "pydt.py", "pydt.pyi", "_native.pyi",
                     "pddt.py", "pddt.pyi", "errors.py", "py.typed", "_localization_sources.json"):
        if not (package / filename).is_file():
            raise AssertionError(filename)
    if (package / "errors.pyi").exists():
        raise AssertionError("errors.pyi")
    check_native(package, native)
    distribution_files = distribution("rsTimes").files
    if distribution_files is None:
        raise AssertionError("Installed wheel is missing its file manifest")
    installed_files = [str(path) for path in distribution_files]
    _check_licenses(installed_files)
    if date(2024, 1, 31) + Delta(months=1) != date(2024, 2, 29):
        raise AssertionError()
    negative = Delta(microseconds=-1)
    if (negative.days, negative.hours, negative.minutes, negative.seconds,
            negative.microseconds) != (-1, 23, 59, 59, 999999):
        raise AssertionError()
    if args.with_dateutil:
        from dateutil.relativedelta import relativedelta
        from dateutil.parser import parserinfo
        if Delta.from_relativedelta(relativedelta(months=1)) != Delta(months=1):
            raise AssertionError()
        if Configs.from_parserinfo(parserinfo(dayfirst=True)).dayfirst is not True:
            raise AssertionError()
    if args.without_dateutil:
        from importlib.metadata import PackageNotFoundError
        try:
            version("python-dateutil")
        except PackageNotFoundError:
            pass
        else:
            raise AssertionError("Minimal verification environment contains dateutil")
        if "dateutil" in sys.modules:
            raise AssertionError()
    if np.datetime64(-1, "us") + Delta(microseconds=1) != datetime(1970, 1, 1):
        raise AssertionError()
    if pickle.loads(pickle.dumps(negative, protocol=5)) != negative:
        raise AssertionError()
    if copy.deepcopy(negative) != negative:
        raise AssertionError()
    if Delta(weeks=2**31-1).days != 15_032_385_529:
        raise AssertionError()
    try:
        Delta(weeks=2**63)
    except OverflowError:
        pass
    else:
        raise AssertionError("Real duration overflow was accepted")
    if to_unix_ms(from_unix_ms(-1)) != -1:
        raise AssertionError()
    if from_unix_ms(0).isoformat() != "1970-01-01T00:00:00+00:00":
        raise AssertionError()
    if parse_str("2024-01-02T12:34+08:00", ignoretz=False).isoformat() != "2024-01-02T12:34:00+08:00":
        raise AssertionError()
    if parse_str("2024-02-30") != datetime(2024, 2, 29):
        raise AssertionError()
    try:
        parse_str("2024-02-30", strict=True)
    except ValueError:
        pass
    else:
        raise AssertionError("Strict parsing accepted an invalid date")
    if parse(date(2024, 2, 29)) != datetime(2024, 2, 29):
        raise AssertionError()
    if parse_to_epoch(1e-9, unit="ns") != 1:
        raise AssertionError()
    if parse_to_epoch(np.datetime64(-1, "ns"), unit="ns") != -1:
        raise AssertionError()
    for number in (True, np.bool_(False)):
        try:
            parse(number)  # pyright: ignore[reportArgumentType, reportCallIssue] -- TY052; see tests/typing/pyright_exceptions.json.
        except TypeError:
            pass
        else:
            raise AssertionError("A boolean was treated as epoch seconds")
    cfg = Configs()
    cfg.add_month("releasemonth", 2)
    if parse_str("29 releasemonth 2024", cfg=cfg) != datetime(2024, 2, 29):
        raise AssertionError()
    cfg.add_tzone("Asia/Shanghai")
    offset = parse_str("2024-01-02 12:00 Asia/Shanghai", cfg=cfg, ignoretz=False).utcoffset()
    if not (offset is not None and offset.total_seconds() == 28_800):
        raise AssertionError()
    if parse_str("29 releasemonth 2024", cfg=pickle.loads(pickle.dumps(cfg))) != datetime(2024, 2, 29):
        raise AssertionError()
    if not issubclass(Pydt, datetime):
        raise AssertionError()
    if Pydt(2024, 1, 31).add(months=1) != datetime(2024, 2, 29):
        raise AssertionError()
    if Pydt(2024, 1, 2).weekday() != 1:
        raise AssertionError()
    if Pydt(2024, 2, 29).month_name("en_US") != "February":
        raise AssertionError()
    try:
        Pydt(2024, 3, 10, 2, 30, tzinfo="America/New_York")
    except ValueError:
        pass
    else:
        raise AssertionError("Pydt accepted a nonexistent regional time")
    if TYPE_CHECKING or args.with_pandas:
        from rstimes import Pddt
    if args.with_pandas:
        import pandas as pd
        if not issubclass(Pddt, pd.DatetimeIndex):
            raise AssertionError()
        values = Pddt(["2024-01-31T12:30:00.123456789", None], unit="ns", name="events")
        result = values + Delta(months=1)
        if not (type(result) is Pddt and result.unit == "ns" and result.name == "events"):
            raise AssertionError()
        if result[0].isoformat() != "2024-02-29T12:30:00.123456789":
            raise AssertionError()
        if result.isna().tolist() != [False, True]:
            raise AssertionError()
        if Pddt(["0000-01-01"], unit="us").year.tolist() != [0]:
            raise AssertionError()
        if Pddt.strptime(["202411-01-03"], "%Y11-%m-%d", unit="us").year.tolist() != [2024]:
            raise AssertionError()
        if Pddt.date_range("2024-01-01", periods=3, freq="D", unit="us").day.tolist() != [1, 2, 3]:
            raise AssertionError()
        if Pddt(["2024-11-03 01:30"], tz="America/New_York", ambiguous=False)[0].fold != 1:
            raise AssertionError()
    if args.with_polars:
        import polars as pl
        from rstimes import Pldt
        column = pl.Series("events", [1, None], dtype=pl.Int64).cast(pl.Datetime("ns"))
        if parse_to_epoch(column.head(1), unit="ns") != 1:
            raise AssertionError()
        if (Pldt(column) + Delta(nanoseconds=1)).to_physical().to_list() != [2, None]:
            raise AssertionError()
        if args.with_pandas:
            result = Pddt(column)
            if not (result.unit == "ns" and result.asi8[0] == 1 and result.isna().tolist() == [False, True]):
                raise AssertionError()
    gil_after_work = sys._is_gil_enabled()
    if free_threaded:
        if gil_after_work is not False:
            raise AssertionError("actual installed-package work enabled the GIL")
    print(json.dumps({"status": "passed", "package": rstimes.__file__,
                      "native": native.__file__, "release": True,
                      "free_threaded_build": free_threaded,
                      "gil_at_start": gil_at_start, "gil_after_import": gil_after_import,
                      "gil_after_work": gil_after_work,
                      "version": version("rsTimes"),
                      "native_sha256": hashlib.sha256(Path(native.__file__).read_bytes()).hexdigest(),
                      "python_payload_sha256": payload_sha256,
                      "pandas_checked": args.with_pandas, "polars_checked": args.with_polars,
                      "dateutil_checked": args.with_dateutil,
                      "dateutil_absent_checked": args.without_dateutil,
                      "python": platform.python_version(), "machine": platform.machine()}))


if __name__ == "__main__":
    main()
