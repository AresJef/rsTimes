"""Recompute frozen range inputs with pandas 3.0.6 into a new review file."""
import argparse
import json
import os
from pathlib import Path
import runpy

FIXTURE = Path(__file__).resolve().parents[1] / "tests" / "pddt" / "_fixed_pandas3.py"


def main() -> None:
    if not __debug__ or os.environ.get("PYTHONOPTIMIZE"):
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--output", required=True, type=Path)
    output = parser.parse_args().output
    frozen = FIXTURE.parent / "data" / "fixed-pandas3-ranges.json"
    if output.resolve() == frozen.resolve() or output.exists() or output.is_symlink():
        parser.error(f"output must be a new file: {output}")

    import pandas as pd

    if pd.__version__ != "3.0.6":
        parser.error(f"expected pandas 3.0.6, found {pd.__version__}")
    # Reuse only the input keys and the fixture's reversible offset codec.
    fixture = runpy.run_path(str(FIXTURE))
    cases = {}
    for key in fixture["_DATA"]:
        args, kwargs = fixture["_decode"](json.loads(key))
        result = pd.date_range(*args, **kwargs)
        freq = fixture["_encode"](result.freq)
        # Generic DateOffset builds its keyword mapping from an unordered set.
        if type(result.freq) is pd.DateOffset:
            freq["kwargs"] = dict(sorted(freq["kwargs"].items()))
        cases[key] = {
            "unit": result.unit,
            "ticks": result.astype("int64").tolist(),
            "freq": freq,
        }
    if len(cases) != 218:
        parser.error(f"expected 218 ranges, found {len(cases)}")
    payload = json.dumps({"pandas": pd.__version__, "cases": cases}, ensure_ascii=False, indent=2)
    with output.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(payload + "\n")


if __name__ == "__main__":
    main()
