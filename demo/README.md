# Run the demos

The four interactive demo scripts in this directory cover `Delta`, `Parser`, `Pydt`, and `Pddt`:

- `demo/delta.py`
- `demo/parser.py`
- `demo/pydt.py`
- `demo/pddt.py`

## Prepare isolated environments

For rsTimes 1.2.0, install the matching wheel in isolated environments and point [runtime.json](runtime.json) to those interpreters and the matching `release-manifest.json` (on macOS with CPython 3.13):

```sh
python3.13 -m venv .local/releases/1.2.0/demo-public/oracle
.local/releases/1.2.0/demo-public/oracle/bin/python -m pip install -r requirements-oracle.txt "rsTimes==1.2.0"
python3.13 -m venv .local/releases/1.2.0/demo-public/main
.local/releases/1.2.0/demo-public/main/bin/python -m pip install -r requirements-test.txt "rsTimes==1.2.0"
curl -fL https://github.com/AresJef/rsTimes/releases/download/v1.2.0/release-manifest.json -o .local/releases/1.2.0/demo-public/release-manifest.json
```

`demo/delta.py`, `demo/parser.py`, and `demo/pydt.py` use the comparison (`oracle`) environment, which includes CyTimes and Babel. `demo/pddt.py` uses the separate `main` environment. Both install the rsTimes wheel for the chosen interpreter and platform. Until v1.2.0 is published and the post-release records update lands, the committed [runtime.json](runtime.json) stays pinned to the verified baseline release manifest and cannot run 1.2.0 directly; for an external checkout or pre-release trial, prepare matching environments and a `release-manifest.json` and update your local [runtime.json](runtime.json) accordingly.

## Run the scripts

Run the four scripts from the repository root:

```sh
python demo/delta.py
python demo/parser.py
python demo/pydt.py
python demo/pddt.py
```

From another directory, pass the script's absolute path. The launcher selects the interpreter in [runtime.json](runtime.json) and verifies the installed version, package path, and native extension SHA-256 against the release manifest. On Windows, a virtual environment's interpreter is `Scripts/python.exe`. For earlier releases, follow the demo guide and runtime selection in their own tags. Optional comparison dependencies must also be available on the chosen platform. Timing snippets in the demos are for interactive exploration.

The Parser demo covers 128-bit integers, grouped digits, and invalid grouping. See the [parsing guide](https://aresjef.github.io/rsTimes/1.2.0/guides/parsing.html), [developer guides](https://aresjef.github.io/rsTimes/1.2.0/guides/index.html), and [numeric parsing guide](../docs/NumericParsing.md) for the input rules.
