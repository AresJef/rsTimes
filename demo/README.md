# Run the demos

The selected demo environments use the locally adopted rsTimes 1.1.1 wheel (source tree `096dd09d`).
The paths below match [runtime.json](runtime.json) on macOS with CPython 3.13.

```sh
python3 tools/provision_local.py public-oracle
python3 tools/provision_local.py public-main
```

Delta, Parser, and Pydt use the comparison environment, which includes
CyTimes and Babel. Pddt uses the main environment. Both use the same CPython
3.13 wheel under `.local/dev/1.1.1-096dd09d/`.

Run the scripts from the checkout.

```sh
python demo/delta.py
python demo/parser.py
python demo/pydt.py
python demo/pddt.py
```

From another directory, use the script's absolute path. The launcher selects
the interpreter in [runtime.json](runtime.json) and checks the installed
version, package location, and native SHA-256 against the selected manifest.
See the [development guide](../docs/development.md#本机环境) for the public
1.1.1 comparison and rollback paths.
On Windows, a virtual environment's interpreter is `Scripts/python.exe`.
For the original 1.0.0 selection, see `git show v1.0.0:demo/runtime.json`.
The optional comparison dependencies must also be available on the chosen
platform. Timing snippets in the demos are for interactive exploration.

The Parser demo includes 128-bit integers, grouped digits, and invalid
grouping. See the [date parsing guide](../docs/Parser对象解析使用说明.md) and
[numeric parsing guide](../docs/NumericParsing.md) for the input rules.
