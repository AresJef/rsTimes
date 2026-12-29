"""Bound Python children and keep their imports independent of the caller."""
from contextlib import nullcontext
import os
import subprocess
import sys
from tempfile import TemporaryDirectory


def run_isolated_python(*args, cwd=None, env=None, timeout=60, check=False):
    """Use a disposable working directory unless the test supplies its own."""
    workdir = TemporaryDirectory() if cwd is None else nullcontext(cwd)
    with workdir as directory:
        return subprocess.run(
            [sys.executable, "-I", "-B", *args],
            cwd=directory, env=env, timeout=timeout,
            check=check, capture_output=not check, text=True, encoding="utf-8",
        )


def run_env_optimized_python(*args, cwd, check=False):
    """Exercise PYTHONOPTIMIZE itself, which isolated mode would ignore."""
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env.pop("PYTHON_GIL", None)
    env["PYTHONOPTIMIZE"] = "1"
    return subprocess.run(
        [sys.executable, "-B", "-s", "-P", *args],
        cwd=cwd, env=env, timeout=60, check=check,
        capture_output=not check, text=True, encoding="utf-8",
    )
