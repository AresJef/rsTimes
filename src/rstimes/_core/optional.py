"""Import optional dependencies at their adapter boundary."""

import sys
from types import ModuleType
from typing import Literal, TYPE_CHECKING, TypeGuard

from .._native import _configure_optional
from ..errors import _own_error


_PANDAS_EXPORTS = (
    "Series", "Index", "DataFrame", "MultiIndex", "Timestamp", "Timedelta",
    "NA", "NaT", "__version__", "api", "arrays", "ArrowDtype",
)
_POLARS_EXPORTS = (
    "Series", "DataFrame", "LazyFrame", "Date", "Datetime", "Time", "List",
    "Array", "Struct", "String", "Duration", "Int64", "__version__",
)
_ready_pandas: ModuleType | None = None
_ready_polars: ModuleType | None = None


def require_pandas(requester: str = "Pddt"):
    try:
        import pandas
    except ModuleNotFoundError as error:
        if error.name != "pandas":
            raise
        raise _own_error(ImportError(f"{requester} requires pandas; install rstimes[pandas].")) from None
    return pandas


def optional_pandas():
    """Return None for a missing top-level package and preserve broken installs."""
    try:
        import pandas
    except ModuleNotFoundError as error:
        if error.name != "pandas":
            raise
        return None
    return pandas


def require_polars():
    try:
        import polars
    except ModuleNotFoundError as error:
        if error.name != "polars":
            raise
        raise _own_error(ImportError('Pldt requires Polars; install "rstimes[polars]".')) from None
    return polars


def _has_exports(module: object, exports: tuple[str, ...]) -> TypeGuard[ModuleType]:
    if type(module) is not ModuleType:
        return False
    namespace = vars(module)
    return all(name in namespace for name in exports)


def loaded_pandas():
    """Borrow already published pandas exports without waiting for an import."""
    if TYPE_CHECKING:
        return require_pandas() if "pandas" in sys.modules else None
    global _ready_pandas
    module = sys.modules.get("pandas")
    if module is _ready_pandas:
        return module
    if not _has_exports(module, _PANDAS_EXPORTS):
        return None
    _ready_pandas = module
    return module


def loaded_polars():
    """Borrow already published Polars exports without waiting for an import."""
    if TYPE_CHECKING:
        return require_polars() if "polars" in sys.modules else None
    global _ready_polars
    module = sys.modules.get("polars")
    if module is _ready_polars:
        return module
    if not _has_exports(module, _POLARS_EXPORTS):
        return None
    _ready_polars = module
    return module


def warn_pandas_version(pd):
    _warn_dependency_version("pandas", pd.__version__)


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
