# Run the demos

The four interactive demo scripts in this directory cover `Delta`, `Parser`, `Pydt`, and `Pddt`:

- `demo/delta.py`
- `demo/parser.py`
- `demo/pydt.py`
- `demo/pddt.py`

## Runtime configuration and isolated environments

The committed [runtime.json](runtime.json) stays pinned to the adopted rsTimes 1.2.0 release environments until rsTimes 2.0.0 completes post-publication public verification, after which [runtime.json](runtime.json) will switch to the verified 2.0.0 manifest:

- `demo/delta.py`, `demo/parser.py`, and `demo/pydt.py` use `.local/dev/1.2.0-79ad55e6/public-oracle` (includes CyTimes and Babel for comparison).
- `demo/pddt.py` uses `.local/dev/1.2.0-79ad55e6/public-main`.
- Both verify the installed package and native extension against the committed [release-manifest.json](../docs/releases/1.2.0/records/release-manifest.json).

An external checkout does not include `.local/dev/1.2.0-79ad55e6/`. If a script exits with `Demo environment is missing`, create two isolated environments matching the pinned manifest (example on macOS/Linux with CPython 3.13):

```sh
python3.13 -m venv .local/releases/1.2.0/demo-public/oracle
.local/releases/1.2.0/demo-public/oracle/bin/python -m pip install -r requirements-oracle.txt "rsTimes==1.2.0"
python3.13 -m venv .local/releases/1.2.0/demo-public/main
.local/releases/1.2.0/demo-public/main/bin/python -m pip install -r requirements-test.txt "rsTimes==1.2.0"
```

Then update your local [runtime.json](runtime.json) so `environment` points to your `oracle` environment and `environments.pddt` points to your `main` environment. Keep `release_manifest` set to `docs/releases/1.2.0/records/release-manifest.json`, or download the matching manifest from the `v1.2.0` GitHub Release and point `release_manifest` to that file:

```sh
curl -fL https://github.com/AresJef/rsTimes/releases/download/v1.2.0/release-manifest.json -o .local/releases/1.2.0/demo-public/release-manifest.json
```

## Run the scripts

Run the four scripts from the repository root:

```sh
python demo/delta.py
python demo/parser.py
python demo/pydt.py
python demo/pddt.py
```

From another directory, pass the script's absolute path. The launcher selects the interpreter in [runtime.json](runtime.json) and verifies the installed version, package path, and native extension SHA-256 against the release manifest. On Windows, a virtual environment's interpreter is `Scripts/python.exe`. For earlier releases, follow the demo guide and runtime selection in their own tags. Optional comparison dependencies must also be available on the chosen platform. Timing snippets in the demos are for interactive exploration, not formal release benchmarks.

The Parser demo covers 128-bit integers, grouped digits, and invalid grouping. See the [parsing guide](https://aresjef.github.io/rsTimes/2.0.0/guides/parsing.html), [developer guides](https://aresjef.github.io/rsTimes/2.0.0/guides/index.html), and [numeric parsing guide](../docs/NumericParsing.md) for the rsTimes 2.0.0 input rules.
