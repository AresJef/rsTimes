# Errors and exception protocols

Import domain exceptions and warnings from `rstimes.errors`. Other failures use Python's standard `TypeError`, `ValueError`, `OverflowError`, `ImportError`, and `RuntimeError` (formatted with the public entry name, stage or position, and a safe value preview under rsTimes diagnostics E01–E32) or propagate host/callback exceptions untouched. For practical recovery steps, see [troubleshooting](../troubleshooting.md).

## Catch a strict parsing error

(ref-parse-field-error)=
```python
from rstimes import parse_str
from rstimes.errors import ParseError

try:
    parse_str("2024-02-30", strict=True)
except ParseError as error:
    print(type(error).__name__)
```

**Output**

```text
ParseError
```

## Library exception and warning classes

| Class | Meaning | Bases |
|---|---|---|
| <span id="rstimes.errors.RstimesError"></span>`RstimesError` | Base class for rsTimes domain errors. | `Exception` |
| <span id="rstimes.errors.ParseError"></span>`ParseError` | Text cannot be parsed, a strict calendar field is out of range, or required date components are missing. | `RstimesError`, `ValueError` |
| <span id="rstimes.errors.ConfigError"></span>`ConfigError` | A `Configs` token, mapped value, or rule combination is invalid. | `RstimesError`, `ValueError` |
| <span id="rstimes.errors.DependencyWarning"></span>`DependencyWarning` | An installed pandas or Polars version is below the supported minimum. {ref}`Filter this warning <dependency-warning-filter>`. | `UserWarning` |

- **`TypeError`**: unsupported argument types (including `bool` passed to numeric parameters).
- **`ValueError`** (and `ParseError` / `ConfigError`): invalid values, fixed-unit precision loss, ambiguous/nonexistent clocks under `"raise"`, mismatched lengths, or unpaired surrogate code points in string selectors and unit/frequency arguments.
- **`OverflowError`**: arithmetic or storage capacity overflow, or a valid `i64::MIN` timestamp colliding with NumPy/pandas `NaT`.
- **`ImportError`**: optional integration (`pandas`, `polars`, `python-dateutil`, `pyarrow`) not installed.
- **`polars.exceptions.ComputeError`**: Polars schema-planning or evaluation-time failures from `Expr.pldt`.

### Unpaired surrogate code points in selectors and units

Month/weekday name selectors (`is_month`, `is_weekday`, `to_year`, `to_weekday`, and related methods) and period, snap, and rounding unit/frequency entry points (`to_start_of`…`is_last_of`, `snap`, and `round`/`ceil`/`floor` `freq`) raise an ordinary `ValueError` (never `UnicodeEncodeError`) with the entry name and parameter label when given strings containing unpaired surrogate code points (such as `"\ud800"`); for indexed inputs, the error also identifies the failing position when available. Plain `str` inputs and NumPy string (`U`) array elements render a bounded escaped preview (such as `'\ud800'`), whereas `Pldt` `freq` inputs that are custom `str` subclasses render only a safe type-name preview (such as `freq=<CustomFreq>`); neither preview calls user `__repr__`.

## Filter the optional dependency warning

Loading `Pddt` or `Pldt` with an installed pandas or Polars version below the [supported minimum](../compatibility/index.md) emits `DependencyWarning`, naming the installed version, the required floor, and an upgrade command. Configure warning filters before the first import of `Pddt` or `Pldt` if you want unsupported dependency versions to abort loading:

(dependency-warning-filter)=
```python
import warnings

from rstimes.errors import DependencyWarning

notice = DependencyWarning("Example dependency warning")
with warnings.catch_warnings():
    warnings.simplefilter("error", DependencyWarning)
    try:
        warnings.warn(notice)
    except DependencyWarning as warning:
        print(type(warning).__name__, isinstance(warning, UserWarning))
```

**Output**

```text
DependencyWarning True
```

If `-W error` turns `DependencyWarning` into an exception during loading, upgrade the optional dependency or adjust the warning filter before retrying.

## Host and callback exception pass-through

Exceptions raised by user-defined `dtclass` constructors, `tzinfo` callbacks, custom subclasses, or delegated host methods propagate with their original exception type, arguments, `__cause__`, and `__context__` intact. Failed rsTimes operations are atomic: they never mutate the input object or return a half-computed result.

## Standard Python exception interface

In the tables below, `E` stands for any of `RstimesError`, `ParseError`, `ConfigError`, or `DependencyWarning`. All four follow Python's standard [exception](https://docs.python.org/3/library/exceptions.html) and [data model](https://docs.python.org/3/reference/datamodel.html) protocols.

| Entry | Parameters, result, and behavior |
|---|---|
| <span id="rstimes.errors.RstimesError.__new__"></span><span id="rstimes.errors.ParseError.__new__"></span><span id="rstimes.errors.ConfigError.__new__"></span><span id="rstimes.errors.DependencyWarning.__new__"></span>`E(*args)` / `E.__new__(E, *args)` | Allocate an exception instance; positional arguments are stored in `args`. |
| <span id="rstimes.errors.RstimesError.__init__"></span><span id="rstimes.errors.ParseError.__init__"></span><span id="rstimes.errors.ConfigError.__init__"></span><span id="rstimes.errors.DependencyWarning.__init__"></span>`E.__init__(*args)` | Initialize or replace positional details; returns `None`. |
| <span id="rstimes.errors.RstimesError.args"></span><span id="rstimes.errors.ParseError.args"></span><span id="rstimes.errors.ConfigError.args"></span><span id="rstimes.errors.DependencyWarning.args"></span>`E.args` | Positional argument tuple. |
| <span id="rstimes.errors.RstimesError.add_note"></span><span id="rstimes.errors.ParseError.add_note"></span><span id="rstimes.errors.ConfigError.add_note"></span><span id="rstimes.errors.DependencyWarning.add_note"></span>`E.add_note(note)` | Append a string note and return `None`; non-string raises `TypeError`. |
| <span id="rstimes.errors.RstimesError.with_traceback"></span><span id="rstimes.errors.ParseError.with_traceback"></span><span id="rstimes.errors.ConfigError.with_traceback"></span><span id="rstimes.errors.DependencyWarning.with_traceback"></span>`E.with_traceback(tb)` | Attach a traceback or `None` and return the same exception instance. |
| <span id="rstimes.errors.RstimesError.__str__"></span><span id="rstimes.errors.ParseError.__str__"></span><span id="rstimes.errors.ConfigError.__str__"></span><span id="rstimes.errors.DependencyWarning.__str__"></span><span id="rstimes.errors.RstimesError.__repr__"></span><span id="rstimes.errors.ParseError.__repr__"></span><span id="rstimes.errors.ConfigError.__repr__"></span><span id="rstimes.errors.DependencyWarning.__repr__"></span>`E.__str__()` / `E.__repr__()` | Return string message or representation. |
| <span id="rstimes.errors.RstimesError.__format__"></span><span id="rstimes.errors.ParseError.__format__"></span><span id="rstimes.errors.ConfigError.__format__"></span><span id="rstimes.errors.DependencyWarning.__format__"></span>`E.__format__(spec)` | Empty spec returns `str(e)`; unsupported nonempty spec raises `TypeError`. |
| <span id="rstimes.errors.RstimesError.__eq__"></span><span id="rstimes.errors.ParseError.__eq__"></span><span id="rstimes.errors.ConfigError.__eq__"></span><span id="rstimes.errors.DependencyWarning.__eq__"></span><span id="rstimes.errors.RstimesError.__ne__"></span><span id="rstimes.errors.ParseError.__ne__"></span><span id="rstimes.errors.ConfigError.__ne__"></span><span id="rstimes.errors.DependencyWarning.__ne__"></span>`E.__eq__(other)` / `E.__ne__(other)` | Identity comparison with reflected negotiation. |
| <span id="rstimes.errors.RstimesError.__lt__"></span><span id="rstimes.errors.ParseError.__lt__"></span><span id="rstimes.errors.ConfigError.__lt__"></span><span id="rstimes.errors.DependencyWarning.__lt__"></span><span id="rstimes.errors.RstimesError.__le__"></span><span id="rstimes.errors.ParseError.__le__"></span><span id="rstimes.errors.ConfigError.__le__"></span><span id="rstimes.errors.DependencyWarning.__le__"></span><span id="rstimes.errors.RstimesError.__gt__"></span><span id="rstimes.errors.ParseError.__gt__"></span><span id="rstimes.errors.ConfigError.__gt__"></span><span id="rstimes.errors.DependencyWarning.__gt__"></span><span id="rstimes.errors.RstimesError.__ge__"></span><span id="rstimes.errors.ParseError.__ge__"></span><span id="rstimes.errors.ConfigError.__ge__"></span><span id="rstimes.errors.DependencyWarning.__ge__"></span>`E.__lt__` / `E.__le__` / `E.__gt__` / `E.__ge__` | Return `NotImplemented`; exceptions have no value ordering. |
| <span id="rstimes.errors.RstimesError.__hash__"></span><span id="rstimes.errors.ParseError.__hash__"></span><span id="rstimes.errors.ConfigError.__hash__"></span><span id="rstimes.errors.DependencyWarning.__hash__"></span>`E.__hash__()` | Integer object identity hash. |
| <span id="rstimes.errors.RstimesError.__getstate__"></span><span id="rstimes.errors.ParseError.__getstate__"></span><span id="rstimes.errors.ConfigError.__getstate__"></span><span id="rstimes.errors.DependencyWarning.__getstate__"></span><span id="rstimes.errors.RstimesError.__setstate__"></span><span id="rstimes.errors.ParseError.__setstate__"></span><span id="rstimes.errors.ConfigError.__setstate__"></span><span id="rstimes.errors.DependencyWarning.__setstate__"></span>`E.__getstate__()` / `E.__setstate__(state)` | Standard exception state attributes for pickling. |
| <span id="rstimes.errors.RstimesError.__reduce__"></span><span id="rstimes.errors.ParseError.__reduce__"></span><span id="rstimes.errors.ConfigError.__reduce__"></span><span id="rstimes.errors.DependencyWarning.__reduce__"></span><span id="rstimes.errors.RstimesError.__reduce_ex__"></span><span id="rstimes.errors.ParseError.__reduce_ex__"></span><span id="rstimes.errors.ConfigError.__reduce_ex__"></span><span id="rstimes.errors.DependencyWarning.__reduce_ex__"></span>`E.__reduce__()` / `E.__reduce_ex__(protocol)` | Pickle reconstruction hooks. |

### Exception chaining and note attributes

| Attribute on each domain class | Value and role |
|---|---|
| <span id="rstimes.errors.RstimesError.__cause__"></span><span id="rstimes.errors.ParseError.__cause__"></span><span id="rstimes.errors.ConfigError.__cause__"></span><span id="rstimes.errors.DependencyWarning.__cause__"></span>`E.__cause__` | Explicit exception cause or `None`; set by `raise err from cause`. |
| <span id="rstimes.errors.RstimesError.__context__"></span><span id="rstimes.errors.ParseError.__context__"></span><span id="rstimes.errors.ConfigError.__context__"></span><span id="rstimes.errors.DependencyWarning.__context__"></span>`E.__context__` | Active exception when this one was raised, or `None`. |
| <span id="rstimes.errors.RstimesError.__suppress_context__"></span><span id="rstimes.errors.ParseError.__suppress_context__"></span><span id="rstimes.errors.ConfigError.__suppress_context__"></span><span id="rstimes.errors.DependencyWarning.__suppress_context__"></span>`E.__suppress_context__` | Boolean controlling implicit context display without erasing `__context__`. |
| <span id="rstimes.errors.RstimesError.__traceback__"></span><span id="rstimes.errors.ParseError.__traceback__"></span><span id="rstimes.errors.ConfigError.__traceback__"></span><span id="rstimes.errors.DependencyWarning.__traceback__"></span>`E.__traceback__` | Traceback object after raise, or `None`. |
| <span id="rstimes.errors.RstimesError.__notes__"></span><span id="rstimes.errors.ParseError.__notes__"></span><span id="rstimes.errors.ConfigError.__notes__"></span><span id="rstimes.errors.DependencyWarning.__notes__"></span>`E.__notes__` | List of string notes created by `add_note` (absent until a note is added). |
