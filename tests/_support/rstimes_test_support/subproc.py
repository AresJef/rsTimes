"""Bound Python children and keep their imports independent of the caller."""
from contextlib import nullcontext
import multiprocessing
import os
import pickle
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


def _send_unpickled(payload, writer):
    with writer:
        writer.send(pickle.loads(payload))


def spawn_roundtrip(value, *, timeout=30.0):
    """Unpickle in a fresh interpreter and send the result back to the parent."""
    payload = pickle.dumps(value)
    ctx = multiprocessing.get_context("spawn")
    reader, writer = ctx.Pipe(duplex=False)
    with reader, writer:
        child = ctx.Process(target=_send_unpickled, args=(payload, writer))
        try:
            child.start()
            writer.close()
            if not reader.poll(timeout):
                raise TimeoutError(f"spawn child did not respond within {timeout}s")
            try:
                result = reader.recv()
            except EOFError as exc:
                child.join(5)
                raise EOFError(f"spawn child closed pipe without a result, exitcode={child.exitcode}") from exc
            child.join(5)
            assert child.exitcode == 0, f"spawn child exitcode={child.exitcode}"
            return result
        finally:
            if child.is_alive():
                child.terminate()
                child.join(5)
                if child.is_alive():
                    child.kill()
                    child.join(5)
                assert not child.is_alive(), "spawn child survived kill"
            child.close()
