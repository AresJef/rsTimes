"""Run the repairguardactual public-call workload with the shared paired collector."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from benchmarks.release.r18.ordinary_binding import main

if __name__ == "__main__":
    main("repairguardactual")
