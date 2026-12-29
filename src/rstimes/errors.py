"""Library exception types and optional-dependency warning classes.

Import these classes from rstimes.errors. Choose the exception class to catch
by the kind of failure you want to handle:

- ParseError (subclasses RstimesError and ValueError): date/time text cannot be
  parsed under valid rules — including free-form parsing, strptime and
  fromisoformat text failures across Pydt, Pddt, and Pldt, unavailable
  registered timezone names, and invalid UTC offsets in Polars Series text.
  Catch ParseError before ValueError when separating bad input text from
  invalid options or timezone state.
- ConfigError (subclasses RstimesError and ValueError): invalid Configs token,
  mapping value, timezone key, or cross-table conflict. Failed edits leave the
  existing Configs unchanged. Catch ConfigError before ValueError.
- OverflowError: valid parsed dates whose year falls outside 1..9999 for narrow
  targets (datetime, Pydt, parse_str/parse with default or Pydt),
  Pddt.datetime() and Pddt.date exports, parse_to_epoch coordinate overflow,
  Pldt.combine, Pldt.pldt.diff, or Series.pldt.diff text overflow, arithmetic
  or calendar-shift overflow, or container capacity limits. Direct component construction or
  replacement with an out-of-range calendar field (such as Pydt(10000, 1, 1) or
  dt.replace(year=10000)) raises ValueError instead, unless an integer argument
  itself exceeds the supported native integer range. Recover from overflow by
  keeping wide-year columns or choosing a wider unit.
- ValueError: out-of-range calendar or clock components in direct construction
  or replace(), invalid format strings (rejected when the format is compiled,
  including on empty columns and during Polars Expr creation — for example,
  %G without %V or %G combined with %j), invalid timezone state (localizing an
  already aware column, converting a naive column, or passing an unsupported
  source timezone to Pldt), invalid units or unsupported NumPy units (ps, fs,
  as, or generic except valid generic NaT), unpaired surrogates where UTF-8
  encoding is required (for example, dt.to_start_of("\\ud800") or invalid unit
  or locale text, with the original UnicodeEncodeError preserved as __cause__;
  by contrast, parse_str("\\ud800") raises ParseError,
  Configs.add_tzone("\\ud800") raises ConfigError, and valid single-character
  ISO separators or literal format characters in Pydt.strftime succeed), or
  invalid restored state length, version, or core field values.
- TypeError: unsupported argument types (including booleans in numeric slots,
  floats in integer-only slots, non-NaN floats such as 1.0 or infinities in
  bare-tick slots — whereas float("nan") in bare-tick inputs is preserved as
  missing NaT in Pddt or null in Pldt — binary buffers, Decimal, and Fraction),
  invalid keyword arguments, mixing naive and aware datetimes in arithmetic or
  ordered comparisons, or wrong container/key types in Pydt.__setstate__.
- RuntimeError: concurrent write conflict on a shared Configs instance,
  Pldt.__array__(copy=False) when a copy is unavoidable, LC_TIME changing
  during format compilation, or a conflicting .pldt namespace registration.
- ImportError: top-level optional dependency missing (pandas, polars, or
  python-dateutil); nested load failures keep their original exception.
- polars.exceptions.ComputeError: planning and execution failures inside Polars
  Expr.pldt pipelines (prefixed with Expr.pldt.<method>:; execution reports
  batch-local item positions rather than source row numbers). Creation-time
  option and format checks still raise Python exceptions immediately.
- External callbacks and host delegation: exceptions raised by user callbacks
  (such as dtclass, __index__, custom subclasses, or attribute setters) and
  fully delegated host methods keep their original exception object, type, and
  cause chain; a note may record the enclosing rsTimes call.
"""

from __future__ import annotations

__all__: list[str]

from concurrent.futures import CancelledError as _CancelledError
from threading import local
from weakref import ref
from typing import TYPE_CHECKING, NoReturn, TypeVar, cast

if TYPE_CHECKING:
    from collections.abc import Sized

_Error = TypeVar("_Error", bound=BaseException)


class RstimesError(Exception):
    """Base exception for rsTimes parsing and configuration failures.

    Parameters
    ----------
    *args : object
        Failure details naming the public call, parameter, and bounded input
        preview when available.

    Notes
    -----
    RstimesError is the parent of ParseError and ConfigError. It does not catch
    every failure from a library call: TypeError, ValueError, OverflowError,
    ImportError, RuntimeError, Polars ComputeError during planning/execution,
    and host or user-callback exceptions keep their own exception types and
    cause chains.
    """


class ParseError(RstimesError, ValueError):
    """Raised when rsTimes cannot interpret text as a date or time under valid parsing rules.

    Parameters
    ----------
    *args : object
        Details naming the public call and the failing field, position, or
        bounded input preview.

    Notes
    -----
    Subclasses both RstimesError and ValueError, so existing except ValueError
    handlers still catch it; place except ParseError before except ValueError
    when you want to handle bad text separately from invalid options, format
    strings, or timezone state.

    Raised for unrecognized text, missing required date parts, strict-mode
    conflicts, strptime and fromisoformat text mismatches across Pydt, Pddt,
    and Pldt, unavailable registered timezone names, and invalid text UTC
    offsets in Polars Series.

    Distinct failures use other exception types so you can choose the right
    recovery step:

    - Invalid format directives (for example, %G without %V or %G with %j)
      raise ValueError when the format is compiled, including on empty columns
      and when creating a Polars Expr.
    - Valid parsed dates whose year falls outside 1..9999 for narrow targets
      (datetime.datetime, Pydt, or Pddt.date / Pddt.datetime() exports) raise
      OverflowError; stay in wide-year columns or use parse_to_epoch to keep
      those values.
    - Exceptions raised by a custom dtclass constructor or callable propagate
      unchanged with their original exception object and cause chain.

    Examples
    --------
    >>> from rstimes import Pydt, parse_str
    >>> from rstimes.errors import ParseError
    >>> try:
    ...     result = parse_str("not-a-date")
    ... except ParseError:
    ...     result = Pydt(2024, 1, 1)
    >>> result.isoformat()
    '2024-01-01T00:00:00'

    >>> from rstimes import Pydt
    >>> from rstimes.errors import ParseError
    >>> try:
    ...     Pydt.strptime("2024-01-01", "%G")
    ... except ParseError:
    ...     kind = "bad text"
    ... except ValueError:
    ...     kind = "invalid format"
    >>> kind
    'invalid format'
    """


class ConfigError(RstimesError, ValueError):
    """Raised when a Configs token, mapping, timezone key, or rule combination is invalid.

    Parameters
    ----------
    *args : object
        Details describing the rejected rule and how to correct it.

    Notes
    -----
    Subclasses both RstimesError and ValueError; catch ConfigError before
    ValueError to handle configuration edits separately. Failed edits leave the
    existing Configs instance unchanged.

    Unsupported argument types raise TypeError instead, concurrent edits to a
    shared Configs across threads raise RuntimeError (use copy.copy for an
    independent copy), and exceptions from user callbacks keep their original
    type and cause chain. Unknown timezone keys in add_tzone or set_tzone raise
    ConfigError with zoneinfo.ZoneInfoNotFoundError chained as __cause__.

    Examples
    --------
    >>> from rstimes import Configs
    >>> from rstimes.errors import ConfigError
    >>> cfg = Configs()
    >>> try:
    ...     cfg.add_month("harvest", 13)
    ... except ConfigError:
    ...     cfg.add_month("harvest", 10)
    True
    >>> cfg.month["harvest"]
    10
    """


class DependencyWarning(UserWarning):
    """Warned when an optional adapter runs with a dependency older than supported.

    Notes
    -----
    Subclasses UserWarning, so it can be filtered or promoted to an error with
    Python's warnings module (for example,
    warnings.filterwarnings("ignore", category=DependencyWarning)). If a
    warning filter turns DependencyWarning into an error during optional
    adapter import, the import aborts before namespace registration and can be
    retried in the same process after relaxing the filter.

    Examples
    --------
    >>> import warnings
    >>> from rstimes.errors import DependencyWarning
    >>> with warnings.catch_warnings(record=True) as seen:
    ...     warnings.filterwarnings("ignore", category=DependencyWarning)
    ...     warnings.warn("example", DependencyWarning)
    >>> len(seen)
    0

    See the warning filter example at
    https://aresjef.github.io/rsTimes/2.0.0/api/errors.html#dependency-warning-filter
    """


__all__ = ["RstimesError", "ParseError", "ConfigError", "DependencyWarning"]

# Error-only ownership, recorded at a library failure's creation site. Never
# infer ownership from the exception type: callbacks may raise these classes.
# This metadata is private implementation state, not a user-facing error code.
_OWN_TOKEN = object()
_ORIGIN_KEY = "_rstimes_failure_origin"
_EXCEPTION_DICT = BaseException.__dict__["__dict__"]
_EXCEPTION_ARGS = BaseException.__dict__["args"]
_IMPORT_MSG = ImportError.__dict__["msg"]
_PROPAGATION = local()
_TYPE_NAME = type.__dict__["__name__"]


def _critical(error: BaseException) -> bool:
    """Avoid all explanatory work for memory, cancellation and exit signals."""
    return not issubclass(type(error), Exception) or issubclass(
        type(error), (MemoryError, _CancelledError)
    )


def _preview(value: object, original_length: int | None=None) -> str:
    """Display a bounded builtin value without invoking user display hooks."""
    kind = type(value)
    name = _TYPE_NAME.__get__(kind)
    if kind is str:
        text = cast(str, value)
        size = len(text) if original_length is None else original_length
        shown = repr(text[:96])
        suffix = f"... (length {size})" if size > 96 or len(shown) > 120 else ""
        return shown[:120 - len(suffix)] + suffix
    if kind is int:
        bits = int.bit_length(cast(int, value))
        return repr(value) if bits <= 256 else f"<int, {bits} bits>"
    if kind is float or kind is bool or kind is type(None):
        return repr(value)
    if any(kind is builtin for builtin in (list, tuple, dict, set, frozenset, bytes, bytearray)):
        return f"<{name}, length {len(cast("Sized", value))}>"
    # A real type name may itself be a str subclass. Read only a bounded
    # prefix through str's builtin implementation before using string methods.
    if type(name) is not str:
        name = str.__getitem__(name, slice(0, 117))
    return ("<" + name[:116] + ("..." if len(name) > 116 else "") + ">")[:120]


def _own_error(error: _Error, parameter: str | None=None, value: object=None) -> _Error:
    """Mark a library-created failure, while its origin is still certain."""
    if _critical(error):
        return error
    if issubclass(type(error), ImportError):
        _IMPORT_MSG.__set__(error, None)
    args = _EXCEPTION_ARGS.__get__(error)
    detail = args[0] if len(args) == 1 and type(args[0]) is str else "operation failed"
    preview = None if parameter is None else _preview(value)
    dict.__setitem__(_EXCEPTION_DICT.__get__(error), _ORIGIN_KEY, (_OWN_TOKEN, detail, parameter, preview))
    return error


def _external_error(error: _Error) -> _Error:
    """Record a callback boundary without changing the callback exception."""
    # A callback can raise a previously caught library error. Its private origin
    # must not make the outer operation reclassify or rewrite that exception.
    if _critical(error):
        return error
    data = _EXCEPTION_DICT.__get__(error)
    origin = dict.get(data, _ORIGIN_KEY)
    if type(origin) is tuple and len(origin) == 4 and origin[0] is _OWN_TOKEN:
        dict.pop(data, _ORIGIN_KEY, None)
    # A new callback crossing seals the previous propagation on this thread.
    # Never retain the exception, traceback, or a user-owned notes list.
    _PROPAGATION.note = None
    return error


class _EntryNote(str):
    """Metadata belongs to our own note, never to an external exception's attrs."""

    field: str
    preview: str | None
    has_value: bool
    position: tuple[str, int] | None = None

    @property
    def active(self) -> bool:
        """Whether this note belongs to the current thread's propagation."""
        reference = getattr(_PROPAGATION, "note", None)
        return reference is not None and reference[1]() is self


def _external_note(error: _Error, entry: str, parameter: str, preview: str | None,
                   has_value: bool, position: tuple[str, int] | None = None) -> _Error:
    """Keep one library note while an exception unwinds to its public caller."""
    data = _EXCEPTION_DICT.__get__(error)
    notes = dict.get(data, "__notes__")
    # Only this thread holds the weak reference to its last note. The note
    # itself serves as a unique token, even when another thread appends later.
    reference = getattr(_PROPAGATION, "note", None)
    previous: _EntryNote | None = None
    if reference is not None and reference[0] == id(error):
        previous = reference[1]()
    slot = None
    if previous is not None and issubclass(type(notes), list):
        for index, note in enumerate(list.__iter__(cast(list[object], notes))):
            if note is previous:
                slot = index
                break
    if slot is not None and previous is not None:
        if parameter in ("arguments", "operands") or (position is None and previous.position is not None):
            parameter, preview, has_value = previous.field, previous.preview, previous.has_value
            position = previous.position
    prefix = f"{entry}(): " if entry else ""
    text = _EntryNote(f"{prefix}{parameter}={preview} failed" if has_value
                      else f"{prefix}processing {parameter} failed")
    text.field, text.preview, text.has_value = parameter, preview, has_value
    text.position = position
    if slot is not None:
        list.__setitem__(cast(list[object], notes), slot, text)
    else:
        # Use the standard descriptor, bypassing an exception's add_note override.
        # A genuine failure here propagates, including malformed __notes__.
        BaseException.add_note(error, text)
    _PROPAGATION.note = (id(error), ref(text))
    return error


def _is_indexed_slot(parameter: str) -> bool:
    if not parameter.endswith("]"):
        return False
    group, _, index = parameter[:-1].rpartition("[")
    return bool(group) and index.isascii() and index.isdecimal()


def _argument_error(
    error: _Error,
    entry: str,
    parameter: str,
    value: object,
    has_value: bool=True,
    prepared_preview: str | None=None,
    position: tuple[str, int] | None=None,
) -> _Error:
    """Finish a known library failure, or note an untouched external failure."""
    if _critical(error):
        return error
    origin = dict.get(_EXCEPTION_DICT.__get__(error), _ORIGIN_KEY)
    prefix = f"{entry}(): " if entry else ""
    if type(origin) is tuple and len(origin) == 4 and origin[0] is _OWN_TOKEN:
        _, detail, field, preview = origin
        indexed = position is not None or _is_indexed_slot(parameter)
        if (field is None or indexed) and parameter not in ("arguments", "operands"):
            field, preview = parameter, (prepared_preview if prepared_preview is not None
                                          else _preview(value)) if has_value else None
            dict.__setitem__(_EXCEPTION_DICT.__get__(error), _ORIGIN_KEY,
                             (_OWN_TOKEN, detail, field, preview))
        if field is not None:
            detail = ((f"{field}={preview}: " if preview is not None else f"{field}: ")
                      + detail)
        if parameter == "operands" and field is None:
            detail = "operands: " + detail
        _EXCEPTION_ARGS.__set__(error, (prefix + detail,))
        return error
    # Calling the standard descriptor bypasses a user override of add_note.
    # A genuine failure here propagates; do not hide it behind the old error.
    has_value = has_value and parameter != "arguments"
    return _external_note(error, entry, parameter,
                          (prepared_preview if prepared_preview is not None
                           else _preview(value)) if has_value else None, has_value, position)


def _raise_argument_context(error: BaseException, entry: str, parameter: str, value: object) -> NoReturn:
    """Raise one completed error without reconstructing the exception object."""
    raise _argument_error(error, entry, parameter, value)


def _location_error(error: _Error, entry: str, parameter: str, position: tuple[str, int] | None=None) -> _Error:
    """Report a known index without re-reading a callback-invalidated slot."""
    return _argument_error(error, entry, parameter, None, False, position=position)


def _binary_error(error: _Error, entry: str, left: object, right: object) -> _Error:
    """Describe both live operands only after an arithmetic operation fails."""
    if _critical(error):
        return error
    origin = dict.get(_EXCEPTION_DICT.__get__(error), _ORIGIN_KEY)
    if type(origin) is tuple and len(origin) == 4 and origin[0] is _OWN_TOKEN:
        return _argument_error(error, entry, "operands", None)
    return _external_note(error, entry, "operands",
                          f"left={_preview(left)}, right={_preview(right)}", True)
