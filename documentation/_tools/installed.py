"""Check the installed interpreter before running documentation examples."""
from pathlib import Path
import sys
import sysconfig


def verify():
    if not sys.flags.isolated or not sys.dont_write_bytecode:
        raise RuntimeError("Documentation verification requires -I -B")
    checkout = Path(__file__).resolve().parents[2]
    if Path.cwd().is_relative_to(checkout):
        raise RuntimeError("Run installed checks outside the checkout")
    import rstimes
    import rstimes._native as native
    package = Path(rstimes.__file__).resolve().parent
    roots = {Path(sysconfig.get_path(key)).resolve() for key in ("purelib", "platlib")}
    if package.parent not in roots or Path(native.__file__).resolve().parent != package:
        raise RuntimeError("Expected the installed distribution and its own native extension")
    return package


if __name__ == "__main__":
    verify()
