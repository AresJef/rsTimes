# Python type checks

rsTimes 2.0.0 uses **Pyright 1.1.414** as its sole Python type checker. The
checked development profile uses Node 26.7.0, NumPy 2.5.3, pandas 3.0.6 with
the matching 3.0 family of pandas stubs, and Polars 2.1.0. This static-analysis
profile is separate from the supported runtime minimum and compatibility test
environments. See also the online
[Type checking guide](https://aresjef.github.io/rsTimes/2.0.0/compatibility/type-checking.html),
[Compatibility overview](https://aresjef.github.io/rsTimes/2.0.0/compatibility/index.html),
and [Polars namespaces API](https://aresjef.github.io/rsTimes/2.0.0/api/namespaces.html).

## Static unions vs. runtime input roles

Reader guides describe inputs using conceptual types (`int`, `float`, `bool`,
and `str`), while the shipped `.pyi` stubs declare the exact static unions
checked by Pyright. The
[parameter standard](decisions/param-type-standard-20261226.md) defines ten
runtime input roles that static Python typing alone cannot always enforce:

- **Discrete integers** (calendar fields, offsets, counts, precision,
  microseconds, and `from_unix_ms`): statically `SupportsIndex`; at runtime
  accepts integers, `__index__` objects (read once), and scalar 0D integer
  arrays while rejecting `bool` / `numpy.bool_` (even though `bool` subclasses
  `int` in Python) and all floats.
- **Mixed numeric inputs** (seconds, timestamps, and `Delta` fixed-ratio units
  `weeks` through `nanoseconds`): accepts integers (`__index__`), Python
  `float`, and supported binary floating-point scalars; rejects `bool`,
  standalone extended-precision floats (such as a `numpy.longdouble` distinct
  from `float64`), `Decimal`, `Fraction`, binary buffers, and `__float__`-only
  objects.
- **Bare date ticks in collections** (`Pddt([...], unit=...)`,
  `Pldt([...], unit=...)`, `Pddt.parse(...)`, `Pldt.parse(...)`): accepts
  integers (`__index__`) and `float("nan")` (preserved as missing `NaT` in
  `Pddt` or `null` in `Pldt`), while rejecting non-`NaN` floats such as `1.0`
  or infinities with `TypeError`. Use `fromseconds()` for floating-point
  seconds.
- **Range endpoints** (`date_range` `start` / `end`): accepts a single
  date-like scalar or `None` to omit that boundary; integers (`__index__`) are
  ticks, non-`NaN` floats such as `1.0` raise `TypeError`, and missing values
  such as `float("nan")`, `NaT`, or `pd.NA` raise `ValueError`.
- **Boolean switches and `fold`**: switches accept real `bool` and
  `numpy.bool_`; `Pydt` `fold` also accepts integer `0` or `1`. Host protocols
  keep their own contracts, such as `bool | None` for `Pldt.__array__(copy=...)`.

Install `requirements-typing.txt` in an isolated Python environment, install the
actual rsTimes wheel to be checked, and use the pinned checker. Orca worktrees
share read-only `tools/typing/node_modules`. Only in a separate checkout without
that shared directory, prepare it with
`npm --prefix tools/typing ci --ignore-scripts --omit=optional`.
See the [testing guide](testing.md) for the installed and full checks.

## Public declarations and generated stubs

Six shipped public `.pyi` stubs (`__init__.pyi`, `delta.pyi`, `parser.pyi`,
`pydt.pyi`, `pddt.pyi`, and `pldt.pyi`) are the single source of truth for
public signatures and full API documentation. Runtime docstrings on those
modules expose synchronized one-line summaries. The pure-Python module
`errors.py` ships inline annotations and documentation without a `.pyi` stub
(adding `errors.pyi` is rejected by the documentation gate).

Maintain `pddt.pyi` by hand. Its pandas override exceptions `TY053–TY061`
cover the handwritten declarations, including the subtraction overloads.
The implementation retains `TY005–TY012`.
`tests/typing/public_valid.py` checks that subtracting a `date`, `numpy.datetime64`
or `pandas.DatetimeIndex` yields `pandas.TimedeltaIndex`. Adding or subtracting
a `Delta` and adding a `timedelta` on the left preserve the `DateIndex` subclass.

Regenerate `pldt.pyi` with `python -I -B tools/generate_pldt_stubs.py` after
editing the declarations in `tools/stubs/pldt.pyi.in`, full English documentation keyed
by declaring class in `tools/stubs/pldt_sources.toml` and receiver-specific
changes in `tools/stubs/pldt_docs.toml`. Keep runtime docstrings equal to the
first line of each owner template. Use `{version}` in guide links so the
generator can expand the version from `pyproject.toml`. `generate_pldt_stubs.py --check` requires the
generated output to match the committed `src/rstimes/pldt.pyi` byte for byte,
including guide-version links. It also checks the runtime signature projections
for `Pldt`, `Series.pldt`, and `Expr.pldt` and both Polars registrations.
Run `tools/check_public_docs.py --strict-standalone-examples` against the
installed wheel to verify actual owner summaries, the full projected stub,
version links, and standalone doctests (each blank-line-separated example block
runs in a fresh isolated interpreter). The wheel ships the expanded stub and
one-line runtime help; templates stay in the development tree.

## Public documentation and exception coverage

[`check_public_docs.py`](../tools/check_public_docs.py) independently discovers
top-level public `.py` and `.pyi` modules in the source and installed package,
including `__init__`. Both inventories must match. Each module needs a pair
except the inline `errors.py`, which must have no stub. Public subpackages and
unsupported files fail discovery. The default audit checks the full inventory.
An explicit subset, including `()`, is available for focused probes.

The checker walks source `__init__.py` imports, including nested lazy exports
and recognized aliases of `importlib.import_module`. Public package targets
must be covered. It rejects computed module names and unresolved relative
package anchors without executing those expressions. The installed audit
then matches runtime exports to declarations, including root re-exports.

Follow [exception standard Q8](decisions/exception-standard-20261226.md).
The generator discards eager `Raises` for Expr and requires an explicit Expr owner
section or override, never both. It requires `polars.exceptions.ComputeError`
for evaluation. This explicit projection applies to `Raises` only. Other
sections can use text transformations and example selection rules.

The audit checks heading structure, unique exception names, allowed namespaces,
real exception classes and indented descriptions. It requires sections for
recognized Python raises, input-bearing APIs and selected fallible operations.
Overloads can share a section. These checks do not infer every possible failure.
[Mutation tests](../tests/guards/test_typing_and_docs_tooling.py) cover missing
or mismatched modules, uncovered eager and lazy imports, empty or duplicate
sections, repeated names, unknown namespaces, missing `OverflowError` on
`Pddt.date` and `Pddt.datetime`, and missing sections on `Delta.__neg__` and
`Delta.__abs__`. For `Expr.pldt.is_year` they remove each creation error
(`TypeError`, `ValueError`, `OverflowError`) and the evaluation error in turn.
Other Expr methods may have no creation errors.

## Native vocabularies and installed checks

For each owned slot, use the declaring class, method family, parameter and
eager or Expr projection to find its expected role. In `tools/check_typing.py`,
expand aliases and unions recursively and compare both ways. Use the [closed vocabulary map](architecture.md) for each slot.
Reject unbound slots, broad `str` alternatives, swapped scalar and column
`diff` units, collection aliases on range endpoints, `SupportsFloat`, and
general `tzinfo` on `Pldt` targets. Keep optional pandas types under
`TYPE_CHECKING`. Locate negative examples by AST and inline expectations.

The checker collects all installed `_native` tuples with uppercase names before
inspecting their contents. Names must be identifiers made up of ASCII uppercase
letters, digits and underscores, with at least one letter and no leading double
underscore. Both `CHOICES` and `_CHOICES` qualify. The collected names must
match both the top-level tuple declarations in `src/rstimes/_native.pyi`
and the classified keys in `check_public_slots`. Every key needs a binding
and a nonempty tuple of distinct strings. Integer constants are outside this
inventory. Declare each tuple once as `tuple[str, ...]`, optionally wrapped in
`Final` or `typing.Final`. Bare tuples, `Tuple` spellings and other element
types fail the check.

A read-only AST pass matches ten runtime sites in seven Python files to the
installed tuples. Each site must occur once and preserve the order of literal
tuple elements or dictionary keys. The pass never evaluates expressions.
The open frequency shortcut `_ROUNDING_STEPS` is outside this check.

The checker discovers nonempty, matching sets of `*_valid.py` and
`*_invalid.py` in `tests/typing`. Only negative fixtures carry `# expect-error`
comments, each on a statement line. It compares diagnostics by file, line,
rule and multiplicity, checks optional message fragments and engine exits,
and records fixture hashes. The tooling regression independently enumerates
the files and checks the increment after adding a marked statement.

`verifytypes --ignoreexternal` must resolve the package inside the selected
Python environment and report zero unknown and ambiguous exported types.
Source-directory resolution is disabled for these checks.

`check_typing.py` dynamically inspects every top-level native function and
exported class in the installed extension and checks signatures in both
directions against `src/rstimes/_native.pyi` and its public re-exports.
It checks constructors with explicit declarations and the methods and
properties owned by exported classes. It also binds direct Python FFI calls
to their declared shapes. The gate records callable coverage and the exact
installed native extension's SHA-256 in `native-signatures.json`.

Maintain `_native.pyi` by hand when changing the Rust boundary.
The immutable `_PydtBase` inherits from `datetime`. Its public descriptors
are declared only in `pydt.pyi`, alongside the public methods retained in the
thin `pydt.py` implementation. The native stub declares the base and active
private bridges. The gate compares raw and bound signatures, positional-only
receivers, parameter kinds and defaults. For `Pydt.replace`, the stub must
name `_UNSET` and the runtime default must be the module's sentinel by identity.
The documentation gate compares each native descriptor's exposed summary
with the first line of the stub docstring and runs the full stub examples.

Opaque types returned by native factories are marked type-only in the stub.

Full checks cover active implementation files, tools and four demos using
the existing frozen cyTimes 3.1.0 oracle package directory.
Full mode makes a read-only typing view of that oracle's own files. It does not
install cyTimes into the pandas 3 environment, import its binary there, or
replace the official stubs. The active source scope is explicit in
`pyrightconfig.json`.

The gate also accepts `--python-version 3.14` and `--python-version 3.15` for
the two added language configurations. These are static language checks; they
do not prove the runtime GIL state or replace installed t-wheel tests. CI runs
the 3.13, 3.14, and 3.15 configurations separately against the installed package.

## Dynamic namespaces and fixed frequencies without pandas

`Series.pldt` and `Expr.pldt` are registered dynamically when you import
`rstimes.pldt` (Polars exposes `.pldt` at runtime, while static type checkers
do not see dynamically registered Polars namespaces directly on `pl.Series` or
`pl.Expr` without explicit typing or `Pldt`).

`floor`, `round`, and `ceil` on `Pldt.pldt` (a `Pldt` instance's `.pldt`
accessor), `Series.pldt`, and `Expr.pldt` accept frequency strings such as
`"3ns"` and standard `datetime.timedelta` objects in a Polars-only
installation. With pandas installed, the same signatures cover pandas
`Timedelta` and the standard `Day`, `Hour`, `Minute`, `Second`, `Milli`,
`Micro`, and `Nano` offset classes. Actual offset objects are still checked
at runtime.

Complete fixed-frequency type checking requires the matching pandas type
information. With neither pandas nor its stubs available, Pyright 1.1.414
can miss invalid `int` and `numpy.timedelta64` arguments to these three
methods on all three receivers. Both argument types raise `TypeError` at
runtime.

To keep pandas absent from the runtime, install just its static stubs into a
separate directory and point the checker to that directory:

```sh
/absolute/path/to/polars-env/bin/python -m pip install \
  --no-deps --target /absolute/path/to/static-stubs pandas-stubs==3.0.5.260914
```

Add this setting to the consumer's `pyrightconfig.json`:

```json
{
  "extraPaths": ["/absolute/path/to/static-stubs"]
}
```

Run Pyright with `--pythonpath /absolute/path/to/polars-env/bin/python` to check
the consumer against its actual installation. Keep the static directory out
of the runtime import path. Code that explicitly imports and uses pandas
classes still needs pandas at runtime. Pyright can report missing module
sources for those imports when it sees only the stubs.

## Diagnostics and evidence

The demos deliberately include rejected inputs, `NotImplemented` negotiation,
and real external behavior that a third-party stub cannot express. Their exact
diagnostics remain visible and are checked against
`tests/typing/demo_diagnostics.json`; additional or missing diagnostics fail the
gate. A successful full gate means **zero unexpected errors**, rather than
claiming that those deliberately retained diagnostics vanished.

Approved inheritance differences and narrowly proved dynamic boundaries are
recorded individually in `tests/typing/pyright_exceptions.json`. Each record
identifies its statement, rule, reason, and applicable runtime tests. The gate
rejects unrecorded line suppressions, legacy Mypy ignores, and file-wide Pyright
suppression. Unnecessary line ignores also fail. Genuine external callback
behavior and the established public signatures remain intact.

`_native.pyi` describes the real Rust boundary, including opaque prepared
contexts and precise result constructors. `_backend_types.pyi` supplies only
structural facts about real pandas storage omitted by some upstream stub
versions. Runtime dispatch still uses the actual pandas classes; these type
files add no container wrappers or per-row conversions.

Raw checker JSON, stderr, fixture hashes, installed payload hashes, oracle
symbol identities, and the final gate result are saved in the requested
evidence directory. Static checks complement the runtime, concurrency, build,
and performance gates; they do not replace them.
