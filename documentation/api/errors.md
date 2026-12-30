# Errors and exception protocols

Import domain exceptions and warnings from `rstimes.errors`. All other library failures use Python's built-in `TypeError`, `ValueError`, `OverflowError`, `ImportError`, `RuntimeError`, `MemoryError`, or `UnicodeEncodeError` (plus `polars.exceptions.ComputeError` during Polars expression planning and execution), formatted with the public entry name, failing parameter or stage, reliable position, and a bounded preview of up to 96 raw code points without invoking user `__repr__`. For practical recovery recipes, see [troubleshooting](../troubleshooting.md).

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
| <span id="rstimes.errors.RstimesError"></span>`RstimesError` | Base class for `rsTimes` parsing and configuration domain errors. | `Exception` |
| <span id="rstimes.errors.ParseError"></span>`ParseError` | Date/time text cannot be parsed under valid rules—covering free-form parsing, `strptime` and `fromisoformat` text failures across `Pydt`, `Pddt`, and `Pldt`, unavailable registered timezone names, and invalid UTC offsets in Polars Series text. Place `except ParseError:` before `except ValueError:`. | `RstimesError`, `ValueError` |
| <span id="rstimes.errors.ConfigError"></span>`ConfigError` | A `Configs` token, mapped value, timezone key (chaining `zoneinfo.ZoneInfoNotFoundError` as `__cause__`), or rule combination is invalid. Failed edits leave `Configs` unchanged. Place `except ConfigError:` before `except ValueError:`. | `RstimesError`, `ValueError` |
| <span id="rstimes.errors.DependencyWarning"></span>`DependencyWarning` | An installed pandas or Polars version is below the supported minimum. {ref}`Filter this warning <dependency-warning-filter>`. | `UserWarning` |

## Standard Python and Polars exceptions raised by `rsTimes`

Choose the exception handler by the cause and stage of failure:

- **`TypeError`**: unsupported argument types—including booleans in numeric slots, floats in integer-only slots, non-`NaN` floats (`1.0`, infinities) in bare-tick slots (`float("nan")` stays missing `NaT`/`null` in bare-tick collections), `Decimal`, `Fraction`, `__float__`-only objects, binary buffers (`bytes`, `bytearray`, `memoryview`), invalid keyword arguments (including keyword `self=` on native `Pydt` instance methods), mixing naive and aware datetimes in arithmetic or ordered comparisons, custom `dtclass` returning neither a `datetime` nor `None`, or wrong container/key types in `Pydt.__setstate__`.
- **`ValueError`** (catch `ParseError` and `ConfigError` first): explicit out-of-range calendar or clock components in direct construction or `replace()` (such as `Pydt(10000, 1, 1)` or `dt.replace(year=10000)`), invalid `strptime` format strings rejected at compile time (including on empty columns and during `Expr.pldt.strptime` creation—for example, `%G` without `%V` or `%G` with `%j`), invalid timezone state (`tz_localize` attaching a non-`None` zone to an aware column, `tz_convert` on a naive column, unsupported source or target timezone on `Pldt`, or DST gaps/overlaps under `"raise"`), fixed-unit precision loss, unsupported NumPy units (`ps`, `fs`, `as`, `generic` except valid generic `NaT`), unpaired surrogates where UTF-8 encoding is required (see below), and invalid restored state tuple length, version, or core field values.
- **`OverflowError`**: relative calendar/clock moves or arithmetic exceeding target bounds, valid parsed dates outside years `1..9999` for narrow targets (`datetime.datetime`, `Pydt`, `parse_str`/`parse` with default or `Pydt`), wide-year `Pddt.datetime()` / `Pddt.date` exports, `parse_to_epoch` coordinate overflow, `Pldt.combine`, `Pldt.pldt.diff`, or `Series.pldt.diff` text overflow (whereas `Pldt.diff()` is inherited `polars.Series.diff()` row-to-row differencing), 64-bit storage or container capacity limits, or `Pldt.to_numpy()` encountering a valid minimum 64-bit tick (`-(2**63)`). Native memory allocation failures return `MemoryError` directly.
- **`RuntimeError`**: concurrent write conflict on a shared `Configs` instance, `Pldt.__array__(copy=False)` when a copy is unavoidable, `LC_TIME` changing during format compilation, or a conflicting `.pldt` namespace registration.
- **`ImportError`**: top-level optional dependency missing (`pandas`, `polars`, `python-dateutil`, `pyarrow`); nested load failures keep their original exception.
- **`polars.exceptions.ComputeError`**: planning (`LazyFrame.collect_schema()`) and execution (`DataFrame.select()` / `LazyFrame.collect()`) failures from `Expr.pldt`, prefixed `Expr.pldt.<method>:` (without parentheses). Execution diagnostics report batch-local item positions rather than guaranteed source row numbers. Creation-time option and format checks still raise Python exceptions immediately.
- **`UnicodeEncodeError` (eager Polars `strftime("\ud800")`)**: eager `Pldt.strftime("\ud800")` and `Series.pldt.strftime("\ud800")` raise `UnicodeEncodeError` (`__cause__` is `None`) when formatting at least one non-null item (empty or all-null columns return `[]` or `[None]` without validating the literal), whereas `Expr.pldt.strftime("\ud800")` raises `ValueError` (`__cause__` is `None`) at expression creation regardless of row contents.

### Unpaired surrogate code points in strings

When a string value must be UTF-8 encoded—such as month/weekday selectors (`is_month`, `is_weekday`, `to_year`, `to_weekday`), period/snap/rounding units and frequencies (`to_start_of`…`is_last_of`, `snap`, `round`/`ceil`/`floor` `freq`), or locale text—`rsTimes` converts `UnicodeEncodeError` into `ValueError` while preserving the original `UnicodeEncodeError` as `__cause__`, naming the public entry, parameter, and failing position when available. Plain `str` inputs and NumPy Unicode array elements show a bounded escaped preview (up to 96 raw code points) without calling user `__repr__`, while custom `str` subclasses render a safe type-name preview. By contrast, `parse_str("\ud800")` raises `ParseError`, `Configs.add_tzone("\ud800")` raises `ConfigError` (preserving `__cause__`), and valid single-character ISO separators or literal format characters in `Pydt.strftime` succeed.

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

If `-W error` or a warning filter turns `DependencyWarning` into an exception during loading, the import aborts before namespace registration and can be retried in the same process after upgrading the optional dependency or relaxing the warning filter.

## Host and callback exception pass-through

Exceptions raised by user-defined `dtclass` constructors, `__index__` implementations, `tzinfo` callbacks, custom subclasses, or fully delegated host methods (such as `Pddt.take` and `Pddt.repeat`) propagate with their original exception object, type, arguments, `__cause__`, and `__context__` intact (with thread-isolated context notes when unwinding across a public entry). Failed `rsTimes` operations are atomic: they never mutate the input object or return a half-computed result (aside from side effects inside external callbacks).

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
