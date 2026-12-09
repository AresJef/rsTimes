"""Development workloads for rsTimes. Public packages do not import these modules."""

from pathlib import Path
import os


def comparison_environment(role):
    """Locate an explicitly installed comparison package for an older standalone workload."""
    variable = "RSTIMES_BENCH_" + role
    value = os.environ.get(variable)
    if not value:
        raise ValueError(f"Set {variable} to the comparison environment for this workload.")
    return Path(value).expanduser().resolve(strict=True)
