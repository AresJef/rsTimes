"""Import optional dependencies at their adapter boundary."""

import sys
from typing import Literal, TYPE_CHECKING

from .._native import _configure_optional
from ..errors import _own_error


def require_pandas():
    try:
        import pandas
    except ModuleNotFoundError as error:
        if error.name != "pandas":
            raise
        raise _own_error(ImportError("Pddt requires pandas; install rstimes[pandas]."))
    return pandas


def require_polars():
    try:
        import polars
    except ModuleNotFoundError as error:
        if error.name != "polars":
            raise
        raise ImportError('Pldt requires Polars; install "rstimes[polars]".')
    return polars


def loaded_pandas():
    """Return the pandas module already published by Python's import machinery."""
    if TYPE_CHECKING:
        return require_pandas() if "pandas" in sys.modules else None
    return sys.modules.get("pandas")


def loaded_polars():
    """Return the Polars module already published by Python's import machinery."""
    if TYPE_CHECKING:
        return require_polars() if "polars" in sys.modules else None
    return sys.modules.get("polars")


def configure_pandas(pd):
    _configure_optional(pd.Timestamp, pd.Timedelta, type(pd.NaT), None,
                        pd.__version__.split(".", 1)[0] == "2")


def _minimum_dependency_version(
    package: Literal["pandas", "polars"], python_version: tuple[int, int],
    sys_platform: str, platform_machine: str,
) -> str:
    """Select the floor declared by the package's installation extra."""
    if package == "polars":
        return "2.0.0"
    if python_version >= (3, 15) or (sys_platform == "win32" and platform_machine == "ARM64"):
        return "3.0.6"
    return "2.3.3"


def _warn_dependency_version(package: Literal["pandas", "polars"], actual: str) -> None:
    """Check a successfully loaded dependency at its adapter's import boundary."""
    from packaging.version import Version

    python_version = (sys.version_info.major, sys.version_info.minor)
    architecture = ""
    if package == "pandas" and python_version < (3, 15) and sys.platform == "win32":
        from platform import machine

        architecture = machine()
    minimum = _minimum_dependency_version(package, python_version, sys.platform, architecture)
    if Version(actual) >= Version(minimum):
        return

    from importlib import __file__ as importlib_file
    from os import sep
    from pathlib import Path
    from warnings import warn

    from ..errors import DependencyWarning

    adapter, label = ("Pddt", "pandas") if package == "pandas" else ("Pldt", "Polars")
    warn(
        f"{adapter} is using {label} {actual}, below the supported minimum of {minimum} "
        "for this environment. Some operations may fail or produce unexpected results. "
        f'To upgrade, run `python -m pip install "rsTimes[{package}]"`.',
        DependencyWarning,
        # CPython 3.13 excludes the last filename character when matching a prefix.
        skip_file_prefixes=(str(Path(__file__).resolve().parents[1]) + sep, importlib_file[:-1]),
    )
