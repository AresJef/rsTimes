"""Parse date text (parse_str), mixed scalars (parse), epoch ticks (parse_to_epoch), or standalone numbers.

Choose the entry point that matches your input and desired output:

- Date or datetime text -> parse_str (returns datetime.datetime, a chosen
  datetime subclass, or a custom callable result).
- Text or scalar temporal objects (date, datetime, epoch seconds, or
  numpy.datetime64) -> parse (returns datetime.datetime, a chosen subclass,
  or a custom callable result).
- Direct integer epoch ticks with no 1..9999 year limit -> parse_to_epoch
  (returns int in s, ms, us, or ns).
- Standalone numeric strings (not dates) -> parse_to_integer and
  parse_to_float (see docs/NumericParsing.md for grouping and strict rules).
- Custom vocabulary words, timezone aliases, and ambiguous numeric date
  order -> Configs.
"""
import datetime
import numpy as np
from typing import Any, Callable, TypeVar, overload, final, Literal, SupportsIndex
from dateutil.parser import parserinfo
_DT = TypeVar('_DT', bound=datetime.datetime, default=datetime.datetime)
_MapValue = TypeVar('_MapValue', bound=SupportsIndex)
_Unit = Literal["s", "ms", "us", "ns"]
_BinaryNumber = SupportsIndex | float | np.float16 | np.float32 | np.float64
_EpochDateScalar = str | datetime.date | np.datetime64 | _BinaryNumber
# A type-only optional import does not make Polars a runtime dependency.
from polars import Series as _PolarsSeries
_EpochInput = _EpochDateScalar | _PolarsSeries

@final
class Configs:
    """Editable token vocabulary and date-order defaults for rsTimes parsers.

    Starts with multilingual month, weekday, clock-unit, AM/PM, and timezone
    rules. Customize token tables with the add_*, del_*, and set_* methods,
    then pass the Configs instance to parse_str, parse, parse_to_epoch, or
    container parse methods.

    Parameters
    ----------
    yearfirst : bool, default True
        Prefer a leading year in ambiguous numeric dates (for example,
        24/05/06). Accepts Python bool and NumPy boolean scalars only.
    dayfirst : bool, default False
        Prefer day before month in ambiguous numeric dates (with
        yearfirst=True, selects Y/D/M). Accepts Python bool and NumPy boolean
        scalars only.

    Returns
    -------
    Configs
        A new independently editable parser configuration with default
        multilingual rules.

    Raises
    ------
    TypeError
        yearfirst or dayfirst is not a bool or NumPy boolean scalar.

    Notes
    -----
    Configs is final and cannot be subclassed. Ordering flags (yearfirst and
    dayfirst) are fixed at creation and read-only; create a new Configs for
    different defaults or override them per parse call. Calling __init__
    again leaves an existing configuration unchanged.

    Property accessors (such as cfg.month or cfg.tzone) return independent
    copies; mutating them does not edit cfg. Word tokens are stored in
    lowercase and matched in lowercase, uppercase, and titlecase. Jump words
    may overlap other tables; conflicts between non-jump tables raise
    ConfigError. Regional timezone names registered with add_tzone are exact,
    case-sensitive ZoneInfo keys.

    When edits take effect:
    - Eager calls (parse_str, parse, parse_to_epoch, Pydt.parse, Pddt.parse,
      Pldt.parse, Series.pldt.parse) read the live Configs on each call.
    - Polars Expr.pldt methods freeze a snapshot of Configs when the expression
      is built; later edits to cfg do not change already-built expressions.

    Error classification:
    - ConfigError: invalid token, mapping value, timezone key, or cross-table
      conflict while editing Configs.
    - ParseError: date text fails to parse (including hitting an unavailable
      timezone key restored from pickle).
    - RuntimeError: concurrent write conflict when another thread edits this
      Configs instance while it is being read or edited. Finish edits before
      sharing an instance across threads, or use copy.copy for an independent
      copy.

    copy.copy, copy.deepcopy, and pickle round trips produce independent
    configurations. Concurrent read-only parsing across threads is safe.

    Examples
    --------
    >>> from rstimes import Configs, parse_str
    >>> cfg = Configs()
    >>> cfg.add_month("harvest", 10)
    True
    >>> parse_str("7 harvest 2024", cfg=cfg).isoformat()
    '2024-10-07T00:00:00'
    """

    def __new__(cls: type[Configs], yearfirst: bool | np.bool_=True, dayfirst: bool | np.bool_=False) -> Configs:
        """Allocate and initialize a Configs instance with default multilingual rules.

        Parameters
        ----------
        yearfirst : bool, default True
            Prefer a leading year in ambiguous numeric dates.
        dayfirst : bool, default False
            Prefer day before month; with yearfirst=True, selects Y/D/M.

        Returns
        -------
        Configs
            A fully initialized, independently editable configuration.

        Raises
        ------
        TypeError
            yearfirst or dayfirst is not a bool or NumPy boolean scalar
            (integers such as 1 are rejected), or arguments cannot be bound.

        Examples
        --------
        >>> from rstimes import Configs
        >>> cfg = Configs.__new__(Configs, yearfirst=False, dayfirst=True)
        >>> (cfg.yearfirst, cfg.dayfirst, cfg.month['jan'])
        (False, True, 1)
        """
        ...

    def __init__(self, yearfirst: bool | np.bool_=True, dayfirst: bool | np.bool_=False) -> None:
        """Leave an already constructed Configs instance unchanged.

        Ordering flags are fixed in __new__. Calling __init__ again on an
        existing configuration does not change its flags, token tables, or
        registered timezones.

        Parameters
        ----------
        yearfirst : bool, default True
            Applied in __new__; ignored on repeated __init__ calls.
        dayfirst : bool, default False
            Applied in __new__; ignored on repeated __init__ calls.

        Returns
        -------
        None
            Always returns None without modifying the configuration.

        Examples
        --------
        >>> from rstimes import Configs
        >>> cfg = Configs(dayfirst=True)
        >>> cfg.add_month('harvest', 10)
        True
        >>> cfg.__init__(dayfirst=False)
        >>> (cfg.dayfirst, cfg.month['harvest'])
        (True, 10)
        """
        ...

    def __copy__(self) -> Configs:
        """Return an independent copy of this configuration.

        Later edits to either copy do not affect the other.

        Returns
        -------
        Configs
            A new Configs with the same ordering flags, token tables, and
            registered timezones.

        Raises
        ------
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    def __deepcopy__(self, memo: dict[int, Any]) -> Configs:
        """Return an independent copy of this configuration and register it in memo.

        Parameters
        ----------
        memo : dict[int, Any]
            Memo dictionary passed by copy.deepcopy.

        Returns
        -------
        Configs
            A new independently editable Configs recorded in memo.

        Raises
        ------
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    def __reduce__(self) -> tuple[Any, ...]:
        """Return the pickle reconstruction recipe for this configuration.

        Returns
        -------
        tuple[Any, ...]
            Versioned reconstruction tuple consumed by pickle.

        Notes
        -----
        Use pickle rather than editing this tuple manually. Only unpickle
        data from trusted sources.

        Raises
        ------
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    def __reduce_ex__(self, protocol: SupportsIndex) -> tuple[Any, ...]:
        """Return the pickle reconstruction recipe for the requested protocol.

        Parameters
        ----------
        protocol : int
            Pickle protocol version requested by the caller.

        Returns
        -------
        tuple[Any, ...]
            Versioned reconstruction tuple consumed by pickle.

        Notes
        -----
        Use pickle rather than editing this tuple manually. Only unpickle
        data from trusted sources.

        Raises
        ------
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    def __setstate__(self, state: tuple[Any, ...]) -> None:
        """Restore a validated configuration snapshot and rebuild its lookup tables.

        If validation fails, the existing configuration is left unchanged.

        Parameters
        ----------
        state : tuple[Any, ...]
            Versioned state tuple produced by rsTimes serialization.

        Returns
        -------
        None
            Replaces this configuration's flags, token tables, and registered
            timezones in place.

        Raises
        ------
        TypeError
            state or one of its entries has an unsupported container or value
            type.
        ValueError
            state is malformed or uses an unsupported legacy format.
        ConfigError
            state contains an invalid token, offset, or cross-table conflict.
        OverflowError
            A numeric offset or code exceeds the supported integer range.
        RuntimeError
            A concurrent edit prevents access to the parser configuration.

        Notes
        -----
        Unlike add_tzone and set_tzone, restoring an IANA timezone key that is
        unavailable on the current machine emits a RuntimeWarning and retains
        the key in tzone rather than raising ConfigError.
        """
        ...

    @classmethod
    def from_parserinfo(cls, info: parserinfo) -> Configs:
        """Build a Configs from a dateutil.parser.parserinfo instance.

        Requires the optional python-dateutil package (install rsTimes[dateutil]
        and restart Python if it is not installed). Copies vocabulary tables
        and ordering flags only; custom parserinfo methods and internal caches
        are not copied.

        Parameters
        ----------
        info : dateutil.parser.parserinfo
            Source parserinfo instance providing vocabulary tables and
            yearfirst/dayfirst flags.

        Returns
        -------
        Configs
            A new independent Configs loaded with the imported rules.

        Raises
        ------
        ImportError
            python-dateutil is not installed. Install rsTimes[dateutil] and
            restart Python.
        TypeError
            info is not a parserinfo instance, an ordering flag is not a bool
            or NumPy boolean scalar (integers such as 1 are rejected), or a
            vocabulary table has an unsupported container type.
        ConfigError
            A token, mapped value, or cross-table combination is invalid.
        OverflowError
            A numeric configuration value exceeds the supported integer range.

        Notes
        -----
        - JUMP, PERTAIN, and UTCZONE accept list, tuple, or set; TZOFFSET
          accepts dict (UTC offsets in seconds); MONTHS, WEEKDAYS, HMS, and
          AMPM accept list or tuple.
        - None leaves that table empty rather than restoring rsTimes defaults.
        - Unsupported outer container types (including generators) raise
          TypeError before iteration.
        - Later edits to info do not affect the returned Configs.

        Examples
        --------
        >>> from dateutil.parser import parserinfo
        >>> from rstimes import Configs
        >>> cfg = Configs.from_parserinfo(parserinfo(dayfirst=True))
        >>> cfg.dayfirst
        True
        """
        ...

    @property
    def yearfirst(self) -> bool:
        """Whether ambiguous numeric dates prefer a leading year (read-only).

        Set at construction time via Configs(yearfirst=...), or override per
        call on parse_str, parse, or parse_to_epoch.

        Returns
        -------
        bool
            True if a leading year is preferred; False otherwise.

        Raises
        ------
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    @property
    def dayfirst(self) -> bool:
        """Whether ambiguous numeric dates prefer day before month (read-only).

        Set at construction time via Configs(dayfirst=...), or override per
        call on parse_str, parse, or parse_to_epoch. When yearfirst is also
        True, selects Y/D/M.

        Returns
        -------
        bool
            True if day precedes month; False otherwise.

        Raises
        ------
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    def order_hint(self) -> str:
        """Return the numeric date order implied by yearfirst and dayfirst.

        Returns
        -------
        str
            One of "Y/D/M", "Y/M/D", "D/M/Y", or "M/D/Y".

        Examples
        --------
        >>> from rstimes import Configs
        >>> Configs(yearfirst=False, dayfirst=True).order_hint()
        'D/M/Y'

        Raises
        ------
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    @property
    def jump(self) -> set[str]:
        """Independent copy of lowercase tokens the parser skips during tokenization.

        Mutating the returned set does not change this configuration; use
        add_jump, del_jump, or set_jump to edit it.

        Returns
        -------
        set[str]
            Lowercase skip words (for example, "at" or ",").

        Raises
        ------
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    def add_jump(self, token: str) -> bool:
        """Add or update a jump token and return True.

        Parameters
        ----------
        token : str
            Nonempty single recognizable word token (stored in lowercase and
            matched in lowercase, uppercase, and titlecase). Jump tokens may
            overlap other tables; conflicts between two non-jump tables raise
            ConfigError.

        Returns
        -------
        bool
            True after the edit succeeds.

        Raises
        ------
        TypeError
            token is not a str.
        ConfigError
            token is empty or cannot be read as a single recognizable word.
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    def del_jump(self, token: str) -> bool:
        """Remove a jump token and return whether it was present.

        Parameters
        ----------
        token : str
            Nonempty jump token (matched case-insensitively).

        Returns
        -------
        bool
            True if the token existed and was removed; False if it was absent.

        Raises
        ------
        TypeError
            token is not a str.
        ConfigError
            token is empty.
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    def set_jump(self, tokens: set[str] | None=None) -> bool:
        """Replace the jump table and return True.

        Parameters
        ----------
        tokens : set[str] | None, default None
            Set of nonempty single recognizable skip-word tokens (stored in
            lowercase; may overlap other tables). None restores defaults; an
            empty set clears the table. Invalid inputs leave the previous table
            unchanged.

        Returns
        -------
        bool
            True after the replacement succeeds.

        Raises
        ------
        TypeError
            tokens is neither None nor a set of str.
        ConfigError
            A token is empty or cannot be read as a single recognizable word.
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    @property
    def pertain(self) -> set[str]:
        """Independent copy of lowercase relationship words such as "of".

        Mutating the returned set does not change this configuration; use
        add_pertain, del_pertain, or set_pertain to edit it.

        Returns
        -------
        set[str]
            Lowercase joining words.

        Raises
        ------
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    def add_pertain(self, token: str) -> bool:
        """Add or update a pertain token and return True.

        Parameters
        ----------
        token : str
            Nonempty single recognizable word token (stored in lowercase and
            matched in lowercase, uppercase, and titlecase). Jump tokens may
            overlap other tables; conflicts between two non-jump tables raise
            ConfigError.

        Returns
        -------
        bool
            True after the edit succeeds.

        Raises
        ------
        TypeError
            token is not a str.
        ConfigError
            token is empty, cannot be read as a single recognizable word, or
            conflicts between two non-jump tables.
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    def del_pertain(self, token: str) -> bool:
        """Remove a pertain token and return whether it was present.

        Parameters
        ----------
        token : str
            Nonempty pertain token (matched case-insensitively).

        Returns
        -------
        bool
            True if the token existed and was removed; False if it was absent.

        Raises
        ------
        TypeError
            token is not a str.
        ConfigError
            token is empty.
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    def set_pertain(self, tokens: set[str] | None=None) -> bool:
        """Replace the pertain table and return True.

        Parameters
        ----------
        tokens : set[str] | None, default None
            Set of nonempty single recognizable relationship-word tokens
            (stored in lowercase; must not conflict with other non-jump
            tables). None restores defaults; an empty set clears the table.
            Invalid inputs leave the previous table unchanged.

        Returns
        -------
        bool
            True after the replacement succeeds.

        Raises
        ------
        TypeError
            tokens is neither None nor a set of str.
        ConfigError
            A token is empty, cannot be read as a single recognizable word, or
            conflicts between two non-jump tables.
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    @property
    def utc(self) -> set[str]:
        """Independent copy of lowercase tokens recognized as UTC (zero offset).

        Mutating the returned set does not change this configuration; use
        add_utc, del_utc, or set_utc to edit it.

        Returns
        -------
        set[str]
            Lowercase UTC alias tokens (for example, "utc", "gmt", "z").

        Raises
        ------
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    def add_utc(self, token: str) -> bool:
        """Add or update a utc token and return True.

        Parameters
        ----------
        token : str
            Nonempty single recognizable word token (stored in lowercase and
            matched in lowercase, uppercase, and titlecase). Jump tokens may
            overlap other tables; conflicts between two non-jump tables raise
            ConfigError.

        Returns
        -------
        bool
            True after the edit succeeds.

        Raises
        ------
        TypeError
            token is not a str.
        ConfigError
            token is empty, cannot be read as a single recognizable word, or
            conflicts between two non-jump tables.
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    def del_utc(self, token: str) -> bool:
        """Remove a utc token and return whether it was present.

        Parameters
        ----------
        token : str
            Nonempty utc token (matched case-insensitively).

        Returns
        -------
        bool
            True if the token existed and was removed; False if it was absent.

        Raises
        ------
        TypeError
            token is not a str.
        ConfigError
            token is empty.
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    def set_utc(self, tokens: set[str] | None=None) -> bool:
        """Replace the utc table and return True.

        Parameters
        ----------
        tokens : set[str] | None, default None
            Set of nonempty single recognizable UTC alias tokens (stored in
            lowercase; must not conflict with other non-jump tables). None
            restores defaults; an empty set clears the table. Invalid inputs
            leave the previous table unchanged.

        Returns
        -------
        bool
            True after the replacement succeeds.

        Raises
        ------
        TypeError
            tokens is neither None nor a set of str.
        ConfigError
            A token is empty, cannot be read as a single recognizable word, or
            conflicts between two non-jump tables.
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    @property
    def tzoffset(self) -> dict[str, int]:
        """Independent copy mapping lowercase timezone aliases to fixed UTC offsets in seconds.

        Mutating the returned dictionary does not change this configuration;
        use add_tzoffset, del_tzoffset, or set_tzoffset to edit it.

        Returns
        -------
        dict[str, int]
            Lowercase alias names mapped to signed UTC offsets in seconds
            (-86399..86399).

        Raises
        ------
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    def add_tzoffset(self, token: str, hours: SupportsIndex=0, minutes: SupportsIndex=0, seconds: SupportsIndex=0) -> bool:
        """Add or update a fixed-offset timezone alias and return True.

        The total UTC offset is hours * 3600 + minutes * 60 + seconds and must
        be strictly between -24 hours and +24 hours (-86399..86399 seconds).

        Parameters
        ----------
        token : str
            Nonempty ASCII-letter alias token (digits, whitespace, punctuation,
            and non-ASCII characters are rejected). Stored in lowercase and
            matched in lowercase, uppercase, and titlecase. Must not conflict
            with non-jump tables.
        hours, minutes, seconds : int, default 0
            Signed offset components (accepts int and __index__ objects, read
            once). Booleans, floats, and None are rejected (use minutes=30 for
            a half-hour offset).

        Returns
        -------
        bool
            True after the edit succeeds.

        Raises
        ------
        TypeError
            token is not a str, or an offset component is a bool, a float, or
            does not implement __index__.
        ConfigError
            token is empty, contains non-ASCII or non-letter characters, or
            conflicts with another non-jump table, or the combined offset is
            outside -86399..86399 seconds.
        OverflowError
            An offset integer exceeds the supported range.
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    def del_tzoffset(self, token: str) -> bool:
        """Remove a tzoffset token and return whether it was present.

        Parameters
        ----------
        token : str
            Nonempty tzoffset token (matched case-insensitively).

        Returns
        -------
        bool
            True if the token existed and was removed; False if it was absent.

        Raises
        ------
        TypeError
            token is not a str.
        ConfigError
            token is empty.
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    def set_tzoffset(self, mapping: dict[str, _MapValue] | None=None) -> bool:
        """Replace the tzoffset table and return True.

        Parameters
        ----------
        mapping : dict | None, default None
            Dictionary with string keys (ASCII letters only, stored in
            lowercase; must not conflict with other non-jump tables) and
            integer values (int or __index__, read once) representing UTC
            offsets in seconds (-86399..86399). None restores defaults; an
            empty dictionary clears the table. Invalid inputs leave the
            previous table unchanged.

        Returns
        -------
        bool
            True after the replacement succeeds.

        Raises
        ------
        TypeError
            mapping has an unsupported container, key, or value type (booleans
            and floats are rejected for integer values).
        ConfigError
            A token is empty, contains non-ASCII or non-letter characters, or
            conflicts between two non-jump tables, or an offset is outside
            -86399..86399 seconds.
        OverflowError
            An offset integer exceeds the supported range.
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    @property
    def tzone(self) -> set[str]:
        """Independent copy of registered case-sensitive IANA ZoneInfo keys.

        Mutating the returned set does not change this configuration; use
        add_tzone, del_tzone, or set_tzone to edit it. A key restored from
        pickle may be unavailable on the current machine (a warning is emitted
        at unpickle time).

        Returns
        -------
        set[str]
            Exact case-sensitive ZoneInfo keys (for example, "Asia/Shanghai").

        Raises
        ------
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    def add_tzone(self, key: str) -> bool:
        """Register a case-sensitive IANA ZoneInfo key and return True.

        Validates and loads the ZoneInfo object immediately so later parse
        calls reuse it without repeated lookups. Failed registration leaves
        the configuration unchanged.

        Parameters
        ----------
        key : str
            Exact case-sensitive ZoneInfo key (for example, "Asia/Shanghai").

        Returns
        -------
        bool
            True after the timezone is registered.

        Raises
        ------
        TypeError
            key is not a str.
        ConfigError
            key is empty, invalid, or unavailable in the system timezone
            database (chains zoneinfo.ZoneInfoNotFoundError as __cause__ when
            the key is not found).
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    def del_tzone(self, key: str) -> bool:
        """Remove a registered ZoneInfo key and return whether it was present.

        Parameters
        ----------
        key : str
            Exact case-sensitive ZoneInfo key to remove.

        Returns
        -------
        bool
            True if the key was registered and removed; False if it was absent.

        Raises
        ------
        TypeError
            key is not a str.
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    def set_tzone(self, keys: set[str] | None=None) -> bool:
        """Replace all registered case-sensitive ZoneInfo keys and return True.

        Validates and loads every key before committing the replacement; if any
        key fails, the previous registrations remain unchanged.

        Parameters
        ----------
        keys : set[str] | None, default None
            Set of exact ZoneInfo keys to register. None or an empty set clears
            all registered timezones.

        Returns
        -------
        bool
            True after the replacement succeeds.

        Raises
        ------
        TypeError
            keys is neither None nor a set of str.
        ConfigError
            A key is empty, invalid, or unavailable in the system timezone
            database (chains zoneinfo.ZoneInfoNotFoundError as __cause__ when
            a key is not found).
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    @property
    def month(self) -> dict[str, int]:
        """Independent copy mapping lowercase month aliases to month numbers (1..12).

        Mutating the returned dictionary does not change this configuration;
        use add_month, del_month, or set_month to edit it.

        Returns
        -------
        dict[str, int]
            Lowercase month aliases mapped to integers from 1 (January)
            through 12 (December).

        Raises
        ------
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    def add_month(self, token: str, month: SupportsIndex) -> bool:
        """Add or update a month token and return True.

        Parameters
        ----------
        token : str
            Nonempty single recognizable word token (stored in lowercase and
            matched in lowercase, uppercase, and titlecase). Jump tokens may
            overlap other tables; conflicts between two non-jump tables raise
            ConfigError.
        month : int
            Month number from 1 (January) through 12 (December). Accepts int
            and __index__ objects (read once); booleans and floats are
            rejected.

        Returns
        -------
        bool
            True after the edit succeeds.

        Raises
        ------
        TypeError
            token is not a str, or month is a bool, a float, or does not
            implement __index__.
        ConfigError
            token is empty, cannot be read as a single recognizable word, or
            conflicts between two non-jump tables, or month is out of range.
        OverflowError
            month exceeds the supported integer range.
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    def del_month(self, token: str) -> bool:
        """Remove a month token and return whether it was present.

        Parameters
        ----------
        token : str
            Nonempty month token (matched case-insensitively).

        Returns
        -------
        bool
            True if the token existed and was removed; False if it was absent.

        Raises
        ------
        TypeError
            token is not a str.
        ConfigError
            token is empty.
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    def set_month(self, mapping: dict[str, _MapValue] | None=None) -> bool:
        """Replace the month table and return True.

        Parameters
        ----------
        mapping : dict | None, default None
            Dictionary with string keys (single recognizable words, stored in
            lowercase; must not conflict with other non-jump tables) and
            integer values (int or __index__, read once) from 1 (January)
            through 12 (December). None restores defaults; an empty dictionary
            clears the table. Invalid inputs leave the previous table
            unchanged.

        Returns
        -------
        bool
            True after the replacement succeeds.

        Raises
        ------
        TypeError
            mapping has an unsupported container, key, or value type (booleans
            and floats are rejected for integer values).
        ConfigError
            A token is empty, cannot be read as a single recognizable word, or
            conflicts between two non-jump tables, or a month number is outside
            1..12.
        OverflowError
            A month integer exceeds the supported range.
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    @property
    def weekday(self) -> dict[str, int]:
        """Independent copy mapping lowercase weekday aliases to numbers (0=Monday..6=Sunday).

        Mutating the returned dictionary does not change this configuration;
        use add_weekday, del_weekday, or set_weekday to edit it.

        Returns
        -------
        dict[str, int]
            Lowercase weekday aliases mapped to 0 (Monday) through 6 (Sunday).

        Raises
        ------
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    def add_weekday(self, token: str, weekday: SupportsIndex) -> bool:
        """Add or update a weekday token and return True.

        Parameters
        ----------
        token : str
            Nonempty single recognizable word token (stored in lowercase and
            matched in lowercase, uppercase, and titlecase). Jump tokens may
            overlap other tables; conflicts between two non-jump tables raise
            ConfigError.
        weekday : int
            Weekday number from 0 (Monday) through 6 (Sunday). Accepts int and
            __index__ objects (read once); booleans and floats are rejected.

        Returns
        -------
        bool
            True after the edit succeeds.

        Raises
        ------
        TypeError
            token is not a str, or weekday is a bool, a float, or does not
            implement __index__.
        ConfigError
            token is empty, cannot be read as a single recognizable word, or
            conflicts between two non-jump tables, or weekday is out of range.
        OverflowError
            weekday exceeds the supported integer range.
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    def del_weekday(self, token: str) -> bool:
        """Remove a weekday token and return whether it was present.

        Parameters
        ----------
        token : str
            Nonempty weekday token (matched case-insensitively).

        Returns
        -------
        bool
            True if the token existed and was removed; False if it was absent.

        Raises
        ------
        TypeError
            token is not a str.
        ConfigError
            token is empty.
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    def set_weekday(self, mapping: dict[str, _MapValue] | None=None) -> bool:
        """Replace the weekday table and return True.

        Parameters
        ----------
        mapping : dict | None, default None
            Dictionary with string keys (single recognizable words, stored in
            lowercase; must not conflict with other non-jump tables) and
            integer values (int or __index__, read once) from 0 (Monday)
            through 6 (Sunday). None restores defaults; an empty dictionary
            clears the table. Invalid inputs leave the previous table
            unchanged.

        Returns
        -------
        bool
            True after the replacement succeeds.

        Raises
        ------
        TypeError
            mapping has an unsupported container, key, or value type (booleans
            and floats are rejected for integer values).
        ConfigError
            A token is empty, cannot be read as a single recognizable word, or
            conflicts between two non-jump tables, or a weekday number is
            outside 0..6.
        OverflowError
            A weekday integer exceeds the supported range.
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    @property
    def hms(self) -> dict[str, int]:
        """Independent copy mapping lowercase clock-unit aliases to codes (0=h, 1=m, 2=s).

        Mutating the returned dictionary does not change this configuration;
        use add_hms, del_hms, or set_hms to edit it.

        Returns
        -------
        dict[str, int]
            Lowercase clock-unit aliases mapped to 0 (hours), 1 (minutes), or
            2 (seconds).

        Raises
        ------
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    def add_hms(self, token: str, flag: SupportsIndex) -> bool:
        """Add or update a hms token and return True.

        Parameters
        ----------
        token : str
            Nonempty single recognizable word token (stored in lowercase and
            matched in lowercase, uppercase, and titlecase). Jump tokens may
            overlap other tables; conflicts between two non-jump tables raise
            ConfigError.
        flag : int
            0 for hours, 1 for minutes, or 2 for seconds. Accepts int and
            __index__ objects (read once); booleans and floats are rejected.

        Returns
        -------
        bool
            True after the edit succeeds.

        Raises
        ------
        TypeError
            token is not a str, or flag is a bool, a float, or does not
            implement __index__.
        ConfigError
            token is empty, cannot be read as a single recognizable word, or
            conflicts between two non-jump tables, or flag is out of range.
        OverflowError
            flag exceeds the supported integer range.
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    def del_hms(self, token: str) -> bool:
        """Remove a hms token and return whether it was present.

        Parameters
        ----------
        token : str
            Nonempty hms token (matched case-insensitively).

        Returns
        -------
        bool
            True if the token existed and was removed; False if it was absent.

        Raises
        ------
        TypeError
            token is not a str.
        ConfigError
            token is empty.
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    def set_hms(self, mapping: dict[str, _MapValue] | None=None) -> bool:
        """Replace the hms table and return True.

        Parameters
        ----------
        mapping : dict | None, default None
            Dictionary with string keys (single recognizable words, stored in
            lowercase; must not conflict with other non-jump tables) and
            integer values (int or __index__, read once; 0 for hours, 1 for
            minutes, 2 for seconds). None restores defaults; an empty
            dictionary clears the table. Invalid inputs leave the previous
            table unchanged.

        Returns
        -------
        bool
            True after the replacement succeeds.

        Raises
        ------
        TypeError
            mapping has an unsupported container, key, or value type (booleans
            and floats are rejected for integer values).
        ConfigError
            A token is empty, cannot be read as a single recognizable word, or
            conflicts between two non-jump tables, or a code is not 0, 1, or 2.
        OverflowError
            A code integer exceeds the supported range.
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    @property
    def ampm(self) -> dict[str, int]:
        """Independent copy mapping lowercase AM/PM aliases to codes (0=AM, 1=PM).

        Mutating the returned dictionary does not change this configuration;
        use add_ampm, del_ampm, or set_ampm to edit it.

        Returns
        -------
        dict[str, int]
            Lowercase AM/PM aliases mapped to 0 (AM) or 1 (PM).

        Raises
        ------
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    def add_ampm(self, token: str, flag: SupportsIndex) -> bool:
        """Add or update a ampm token and return True.

        Parameters
        ----------
        token : str
            Nonempty single recognizable word token (stored in lowercase and
            matched in lowercase, uppercase, and titlecase). Jump tokens may
            overlap other tables; conflicts between two non-jump tables raise
            ConfigError.
        flag : int
            0 for AM or 1 for PM. Accepts int and __index__ objects (read
            once); booleans and floats are rejected.

        Returns
        -------
        bool
            True after the edit succeeds.

        Raises
        ------
        TypeError
            token is not a str, or flag is a bool, a float, or does not
            implement __index__.
        ConfigError
            token is empty, cannot be read as a single recognizable word, or
            conflicts between two non-jump tables, or flag is out of range.
        OverflowError
            flag exceeds the supported integer range.
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    def del_ampm(self, token: str) -> bool:
        """Remove a ampm token and return whether it was present.

        Parameters
        ----------
        token : str
            Nonempty ampm token (matched case-insensitively).

        Returns
        -------
        bool
            True if the token existed and was removed; False if it was absent.

        Raises
        ------
        TypeError
            token is not a str.
        ConfigError
            token is empty.
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    def set_ampm(self, mapping: dict[str, _MapValue] | None=None) -> bool:
        """Replace the ampm table and return True.

        Parameters
        ----------
        mapping : dict | None, default None
            Dictionary with string keys (single recognizable words, stored in
            lowercase; must not conflict with other non-jump tables) and
            integer values (int or __index__, read once; 0 for AM, 1 for PM).
            None restores defaults; an empty dictionary clears the table.
            Invalid inputs leave the previous table unchanged.

        Returns
        -------
        bool
            True after the replacement succeeds.

        Raises
        ------
        TypeError
            mapping has an unsupported container, key, or value type (booleans
            and floats are rejected for integer values).
        ConfigError
            A token is empty, cannot be read as a single recognizable word, or
            conflicts between two non-jump tables, or a code is not 0 or 1.
        OverflowError
            A code integer exceeds the supported range.
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    def clear_settings(self) -> bool:
        """Clear all word tables and registered timezones while keeping date-order flags.

        Detaches cleared tables from any existing copies of this configuration.

        Returns
        -------
        bool
            True after all tables are cleared.

        Raises
        ------
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    def reset_settings(self) -> bool:
        """Restore default word tables and clear registered timezones, keeping date-order flags.

        Detaches reset tables from any existing copies of this configuration.

        Returns
        -------
        bool
            True after default rules are restored.

        Raises
        ------
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

    def __repr__(self) -> str:
        """Return a summary of the date-order flags and vocabulary table sizes.

        Returns
        -------
        str
            Readable representation showing the order hint, yearfirst/dayfirst
            flags, and entry count of each word table.

        Raises
        ------
        RuntimeError
            A concurrent edit prevents access to the parser configuration.
        """
        ...

@overload
def parse_str(dtstr: str, default: _EpochDateScalar | None=None, yearfirst: bool | np.bool_ | None=None, dayfirst: bool | np.bool_ | None=None, ignoretz: bool | np.bool_=True, isoformat: bool | np.bool_=True, strict: bool | np.bool_=False, cfg: Configs | None=None, dtclass: None=None) -> datetime.datetime:
    """Parse date or datetime text into a datetime.datetime (or dtclass) instance.

    Parse date or datetime text into a datetime.datetime.

    Use parse_str when you hold a date or datetime string (such as
    "2024-05-07" or "2024-05-07T15:30+08:00"). Text is parsed as calendar
    date/time fields, never as numeric epoch seconds: compact all-digit dates
    such as "20240507" parse directly, and partial digit tokens such as "123"
    can supply a date field when paired with a complete default date (without
    default, missing required date parts raise ParseError). For standalone
    numeric strings (such as "123" or "1,234"), use parse_to_integer or
    parse_to_float; for numeric epoch seconds, pass an integer or float to
    parse or parse_to_epoch.

    Pass dtclass=None (default) for a standard datetime.datetime, pass a
    datetime subclass (such as Pydt) to construct that subclass, or pass a
    callable to receive the parsed keyword fields and return a datetime or
    None. Neither the parser nor standard datetime.datetime repairs or rejects
    nonexistent regional local times; pass dtclass=Pydt when you need regional
    time existence validation.

    Parameters
    ----------
    dtstr : str
        Date or datetime text to parse (reads stored text directly).
    default : date-like | None, default None
        Complete fallback date used to fill missing year, month, and day only
        (accepts date, datetime, complete date text, epoch seconds, or
        numpy.datetime64; rejects bool, binary buffers, NaN, and NaT). A
        datetime default also supplies its fold; otherwise fold=0.
    yearfirst : bool | None, default None
        Prefer a leading year in ambiguous numeric dates. None uses cfg (or
        True when cfg is None).
    dayfirst : bool | None, default None
        Prefer day before month in ambiguous numeric dates. None uses cfg (or
        False when cfg is None).
    ignoretz : bool, default True
        True discards recognized timezone offsets and names without changing
        the clock; False attaches the recognized timezone.
    isoformat : bool, default True
        Try ISO 8601 forms before the general grammar (does not restrict
        input to ISO text).
    strict : bool, default False
        True rejects out-of-range fields, conflicting repeated fields, a
        weekday inconsistent with the full date, and hours outside 1..12 with
        AM/PM. False clamps out-of-range fields without carrying and lets
        later conflicting fields win. Two-digit years require strict=False
        and a complete default date.
    cfg : Configs | None, default None
        Optional vocabulary, timezone-name, and date-order rules. None uses
        the library defaults.
    dtclass : None, default None
        None constructs a standard-library datetime.datetime. Pass a datetime
        subclass to return an instance of that subclass, or a callable to
        receive the parsed fields and return a datetime instance or None.

    Returns
    -------
    datetime.datetime
        Parsed standard-library datetime.

    Raises
    ------
    TypeError
        dtstr is not a str, or an option has an unsupported type.
    ParseError
        Text cannot be interpreted as a date, a required date part is missing,
        a registered timezone is unavailable, or a strict rule fails.
    ValueError
        The default is NaN or NaT (standard datetime.datetime does not reject
        nonexistent regional local times; pass dtclass=Pydt to validate
        regional local time existence).
    OverflowError
        An integer field overflows, or the year is outside 1..9999 for
        datetime.datetime or Pydt. Custom subclasses receive the parsed year.
    RuntimeError
        A concurrent edit prevents access to the parser configuration.

    Notes
    -----
    Boolean options accept Python bool and NumPy boolean scalars only;
    integers and other non-boolean values raise TypeError. yearfirst and
    dayfirst also accept None to inherit the Configs or library default.

    Examples
    --------
    >>> from rstimes import parse_str
    >>> parse_str("2024-01-02 12:99").minute
    59
    >>> parse_str("2024-05-07T15:30+08:00", ignoretz=False).isoformat()
    '2024-05-07T15:30:00+08:00'
    """
    ...

@overload
def parse_str(
    dtstr: str,
    default: _EpochDateScalar | None,
    yearfirst: bool | np.bool_ | None,
    dayfirst: bool | np.bool_ | None,
    ignoretz: bool | np.bool_,
    isoformat: bool | np.bool_,
    strict: bool | np.bool_,
    cfg: Configs | None,
    dtclass: type[_DT],
    /,
) -> _DT:
    """Parse date or datetime text into a datetime.datetime (or dtclass) instance.

    Passing dtclass in the ninth position requires all preceding arguments.
    The options and exceptions are the same as for the keyword form.
    """
    ...

@overload
def parse_str(dtstr: str, default: _EpochDateScalar | None=None, yearfirst: bool | np.bool_ | None=None, dayfirst: bool | np.bool_ | None=None, ignoretz: bool | np.bool_=True, isoformat: bool | np.bool_=True, strict: bool | np.bool_=False, cfg: Configs | None=None, *, dtclass: type[_DT]) -> _DT:
    """Parse date or datetime text into a datetime.datetime (or dtclass) instance.

    Parse date or datetime text into an instance of dtclass.

    Constructs and returns an instance of the supplied datetime subclass (such
    as Pydt). Regional time existence and repeated-time policy belong to
    dtclass (for example, Pydt rejects nonexistent regional local times,
    whereas plain datetime subclasses inherit their own rules). Text is parsed
    as date/time fields rather than epoch seconds (without default, partial
    numeric text missing required date parts raises ParseError; use
    parse_to_integer or parse_to_float for standalone numeric strings).

    Parameters
    ----------
    dtstr : str
        Date or datetime text to parse (reads stored text directly).
    default : date-like | None, default None
        Complete fallback date used to fill missing year, month, and day only
        (accepts date, datetime, complete date text, epoch seconds, or
        numpy.datetime64; rejects bool, binary buffers, NaN, and NaT). A
        datetime default also supplies its fold; otherwise fold=0.
    yearfirst : bool | None, default None
        Prefer a leading year in ambiguous numeric dates. None uses cfg (or
        True when cfg is None).
    dayfirst : bool | None, default None
        Prefer day before month in ambiguous numeric dates. None uses cfg (or
        False when cfg is None).
    ignoretz : bool, default True
        True discards recognized timezone offsets and names without changing
        the clock; False attaches the recognized timezone.
    isoformat : bool, default True
        Try ISO 8601 forms before the general grammar (does not restrict
        input to ISO text).
    strict : bool, default False
        True rejects out-of-range fields, conflicting repeated fields, a
        weekday inconsistent with the full date, and hours outside 1..12 with
        AM/PM. False clamps out-of-range fields without carrying and lets
        later conflicting fields win. Two-digit years require strict=False
        and a complete default date.
    cfg : Configs | None, default None
        Optional vocabulary, timezone-name, and date-order rules. None uses
        the library defaults.
    dtclass : type[datetime]
        Datetime subclass to construct (for example, Pydt). Returns an
        instance of that subclass; exceptions raised by dtclass propagate
        unchanged with their original type and cause chain.

    Returns
    -------
    datetime subclass
        An instance of dtclass.

    Raises
    ------
    TypeError
        dtstr is not a str, or an option has an unsupported type.
    ParseError
        Text cannot be interpreted as a date, a required date part is missing,
        a registered timezone is unavailable, or a strict rule fails.
    ValueError
        The default is NaN or NaT, or dtclass rejects the parsed fields (for
        example, Pydt raises ValueError for nonexistent regional local times).
        Exceptions raised by a custom dtclass propagate unchanged.
    OverflowError
        An integer field overflows, or the year is outside 1..9999 for
        datetime.datetime or Pydt. Custom subclasses receive the parsed year.
    RuntimeError
        A concurrent edit prevents access to the parser configuration.

    Notes
    -----
    Boolean options accept Python bool and NumPy boolean scalars only;
    integers and other non-boolean values raise TypeError. yearfirst and
    dayfirst also accept None to inherit the Configs or library default.

    Examples
    --------
    See the complete example at
    https://aresjef.github.io/rsTimes/2.0.0/guides/parsing.html#parse-str-dtclass-type
    """
    ...

@overload
def parse_str(dtstr: str, default: _EpochDateScalar | None=None, yearfirst: bool | np.bool_ | None=None, dayfirst: bool | np.bool_ | None=None, ignoretz: bool | np.bool_=True, isoformat: bool | np.bool_=True, strict: bool | np.bool_=False, cfg: Configs | None=None, dtclass: Callable[..., _DT | None]=...) -> _DT | None:
    """Parse date or datetime text into a datetime.datetime (or dtclass) instance.

    Parse date or datetime text using a custom dtclass callable.

    Unlike passing a datetime subclass (which constructs that class), passing
    a callable invokes it with keyword arguments year, month, day, hour,
    minute, second, microsecond, tzinfo, and fold, and returns its result
    verbatim (must be a datetime instance or None). Exceptions raised by the
    callable propagate unchanged with their original type and cause chain.

    Parameters
    ----------
    dtstr : str
        Date or datetime text to parse (reads stored text directly).
    default : date-like | None, default None
        Complete fallback date used to fill missing year, month, and day only
        (accepts date, datetime, complete date text, epoch seconds, or
        numpy.datetime64; rejects bool, binary buffers, NaN, and NaT). A
        datetime default also supplies its fold; otherwise fold=0.
    yearfirst : bool | None, default None
        Prefer a leading year in ambiguous numeric dates. None uses cfg (or
        True when cfg is None).
    dayfirst : bool | None, default None
        Prefer day before month in ambiguous numeric dates. None uses cfg (or
        False when cfg is None).
    ignoretz : bool, default True
        True discards recognized timezone offsets and names without changing
        the clock; False forwards the recognized timezone.
    isoformat : bool, default True
        Try ISO 8601 forms before the general grammar (does not restrict
        input to ISO text).
    strict : bool, default False
        True rejects out-of-range fields, conflicting repeated fields, a
        weekday inconsistent with the full date, and hours outside 1..12 with
        AM/PM. False clamps out-of-range fields without carrying and lets
        later conflicting fields win. Two-digit years require strict=False
        and a complete default date.
    cfg : Configs | None, default None
        Optional vocabulary, timezone-name, and date-order rules. None uses
        the library defaults.
    dtclass : Callable[..., datetime subclass | None]
        Callable invoked with keyword arguments year, month, day, hour, minute,
        second, microsecond, tzinfo, and fold; must return a datetime instance
        or None (any other return value raises TypeError). Exceptions raised
        by dtclass propagate unchanged.

    Returns
    -------
    datetime subclass | None
        Value returned verbatim by dtclass (a datetime instance or None).

    Raises
    ------
    TypeError
        dtstr is not a str, an option has an unsupported type, or dtclass
        returns a value other than a datetime instance or None.
    ParseError
        Text cannot be interpreted as a date, a required date part is missing,
        a registered timezone is unavailable, or a strict rule fails.
    ValueError
        default is NaN/NaT, or dtclass rejects the completed fields. Errors
        raised by dtclass propagate unchanged.
    OverflowError
        An integer field exceeds the supported conversion range.
    RuntimeError
        A concurrent edit prevents access to the parser configuration.

    Notes
    -----
    Boolean options accept Python bool and NumPy boolean scalars only;
    integers and other non-boolean values raise TypeError. yearfirst and
    dayfirst also accept None to inherit the Configs or library default.

    Examples
    --------
    See the complete example at
    https://aresjef.github.io/rsTimes/2.0.0/guides/parsing.html#parse-str-dtclass-callable
    """
    ...

@overload
def parse(dtobj: _EpochDateScalar, default: _EpochDateScalar | None=None, yearfirst: bool | np.bool_ | None=None, dayfirst: bool | np.bool_ | None=None, ignoretz: bool | np.bool_=True, isoformat: bool | np.bool_=True, strict: bool | np.bool_=False, cfg: Configs | None=None, dtclass: None=None) -> datetime.datetime:
    """Convert text or a scalar date/time value (rejecting bool) into a datetime.datetime (or dtclass).

    Convert text or a scalar date/time value into a datetime.datetime.

    Accepts date/datetime text, Python date or datetime, numeric epoch seconds
    (integers, __index__ objects read once, and standard binary floats,
    rejecting bool, Decimal, Fraction, and __float__-only objects), or a NumPy
    datetime64 scalar. Text inputs follow parse_str (parsed as calendar
    date/time fields rather than epoch seconds; compact all-digit dates such
    as "20240507" parse directly, partial digit tokens require a complete
    default date or raise ParseError, and standalone numeric strings belong in
    parse_to_integer or parse_to_float). Existing datetime objects keep their
    own timezone and fold; date objects become midnight (00:00:00).

    Pass dtclass=None (default) for a standard datetime.datetime, a datetime
    subclass (such as Pydt) to construct that subclass, or a callable to
    receive the completed fields and return a datetime or None. Neither the
    parser nor standard datetime.datetime rejects nonexistent regional local
    times; pass dtclass=Pydt when you need regional time validation.

    Parameters
    ----------
    dtobj : str | datetime.datetime | datetime.date | int | float | numpy.datetime64
        Scalar date/time input to convert. Booleans, binary buffers (bytes,
        bytearray, memoryview), Decimal, Fraction, NaN, NaT, sequences, and
        non-scalar (1D or higher) arrays are rejected (0D integer arrays that
        implement __index__ are accepted as scalar epoch seconds).
    default : date-like | None, default None
        Complete fallback date used when dtobj is text missing year, month, or
        day. Read and validated on text inputs (even when the text already has
        a full date) and ignored on non-text inputs. A datetime default also
        supplies fold; otherwise fold=0.
    yearfirst : bool | None, default None
        Prefer a leading year in ambiguous numeric date text. None uses cfg
        (or True when cfg is None). Validated on both text and non-text inputs.
    dayfirst : bool | None, default None
        Prefer day before month in ambiguous numeric date text. None uses cfg
        (or False when cfg is None). Validated on both text and non-text
        inputs.
    ignoretz : bool, default True
        For text, True discards recognized timezone offsets and names without
        changing the clock; False attaches the recognized timezone. Existing
        datetime inputs keep their own timezone regardless of ignoretz.
        Validated on both text and non-text inputs.
    isoformat : bool, default True
        For text, try ISO 8601 forms before the general grammar. Validated on
        both text and non-text inputs.
    strict : bool, default False
        For text, True rejects invalid or conflicting fields, inconsistent
        weekdays, and hours outside 1..12 with AM/PM; False clamps invalid
        fields without carrying. Validated on both text and non-text inputs.
    cfg : Configs | None, default None
        Optional vocabulary, timezone-name, and date-order rules for text
        inputs. Validated on both text and non-text inputs.
    dtclass : None, default None
        None constructs a standard-library datetime.datetime. Pass a datetime
        subclass to return an instance of that subclass, or a callable to
        receive the completed fields and return a datetime instance or None.

    Returns
    -------
    datetime.datetime
        Converted standard-library datetime.

    Raises
    ------
    TypeError
        dtobj or a validated option has an unsupported type (including bool,
        binary buffers, Decimal, or Fraction for dtobj).
    ParseError
        Text cannot be interpreted as a date, a required date part is missing,
        a registered timezone is unavailable, or a strict rule fails.
    ValueError
        An input is NaN or NaT, or a NumPy unit is unsupported (standard
        datetime.datetime does not reject nonexistent regional local times;
        pass dtclass=Pydt to validate regional local time existence).
    OverflowError
        The year is outside 1..9999, or an epoch value or intermediate
        integer exceeds the supported range.
    RuntimeError
        A concurrent edit prevents access to the parser configuration.

    Notes
    -----
    Boolean options accept Python bool and NumPy boolean scalars only;
    integers and other non-boolean values raise TypeError. yearfirst and
    dayfirst also accept None to inherit the Configs or library default.

    Examples
    --------
    >>> from rstimes import parse
    >>> parse(1.1).isoformat()
    '1970-01-01T00:00:01.100000'
    """
    ...

@overload
def parse(
    dtobj: _EpochDateScalar,
    default: _EpochDateScalar | None,
    yearfirst: bool | np.bool_ | None,
    dayfirst: bool | np.bool_ | None,
    ignoretz: bool | np.bool_,
    isoformat: bool | np.bool_,
    strict: bool | np.bool_,
    cfg: Configs | None,
    dtclass: type[_DT],
    /,
) -> _DT:
    """Convert text or a scalar date/time value (rejecting bool) into a datetime.datetime (or dtclass).

    Passing dtclass in the ninth position requires all preceding arguments.
    The options and exceptions are the same as for the keyword form.
    """
    ...

@overload
def parse(dtobj: _EpochDateScalar, default: _EpochDateScalar | None=None, yearfirst: bool | np.bool_ | None=None, dayfirst: bool | np.bool_ | None=None, ignoretz: bool | np.bool_=True, isoformat: bool | np.bool_=True, strict: bool | np.bool_=False, cfg: Configs | None=None, *, dtclass: type[_DT]) -> _DT:
    """Convert text or a scalar date/time value (rejecting bool) into a datetime.datetime (or dtclass).

    Convert text or a scalar date/time value into an instance of dtclass.

    Accepts date/datetime text, Python date or datetime, numeric epoch seconds
    (integers, __index__ objects read once, and standard binary floats,
    rejecting bool, Decimal, Fraction, and __float__-only objects), or a NumPy
    datetime64 scalar, and constructs the result using dtclass. Regional
    existence and repeated-time policy belong to dtclass (for example, Pydt
    rejects nonexistent regional local times). Text inputs follow parse_str
    (parsed as date/time fields rather than epoch seconds; without default,
    partial digit text missing required date parts raises ParseError).

    Parameters
    ----------
    dtobj : str | datetime.datetime | datetime.date | int | float | numpy.datetime64
        Scalar date/time input to convert. Booleans, binary buffers (bytes,
        bytearray, memoryview), Decimal, Fraction, NaN, NaT, sequences, and
        non-scalar (1D or higher) arrays are rejected (0D integer arrays that
        implement __index__ are accepted as scalar epoch seconds).
    default : date-like | None, default None
        Complete fallback date used when dtobj is text missing year, month, or
        day. Read and validated on text inputs (even when the text already has
        a full date) and ignored on non-text inputs. A datetime default also
        supplies fold; otherwise fold=0.
    yearfirst : bool | None, default None
        Prefer a leading year in ambiguous numeric date text. None uses cfg
        (or True when cfg is None). Validated on both text and non-text inputs.
    dayfirst : bool | None, default None
        Prefer day before month in ambiguous numeric date text. None uses cfg
        (or False when cfg is None). Validated on both text and non-text
        inputs.
    ignoretz : bool, default True
        For text, True discards recognized timezone offsets and names without
        changing the clock; False attaches the recognized timezone. Existing
        datetime inputs keep their own timezone regardless of ignoretz.
        Validated on both text and non-text inputs.
    isoformat : bool, default True
        For text, try ISO 8601 forms before the general grammar. Validated on
        both text and non-text inputs.
    strict : bool, default False
        For text, True rejects invalid or conflicting fields, inconsistent
        weekdays, and hours outside 1..12 with AM/PM; False clamps invalid
        fields without carrying. Validated on both text and non-text inputs.
    cfg : Configs | None, default None
        Optional vocabulary, timezone-name, and date-order rules for text
        inputs. Validated on both text and non-text inputs.
    dtclass : type[datetime]
        Datetime subclass to construct (for example, Pydt). Returns an
        instance of that subclass; exceptions raised by dtclass propagate
        unchanged with their original type and cause chain.

    Returns
    -------
    datetime subclass
        An instance of dtclass.

    Raises
    ------
    TypeError
        dtobj or a validated option has an unsupported type (including bool,
        binary buffers, Decimal, or Fraction for dtobj).
    ParseError
        Text cannot be interpreted as a date, a required date part is missing,
        a registered timezone is unavailable, or a strict rule fails.
    ValueError
        An input is NaN or NaT, a NumPy unit is unsupported, or dtclass
        rejects the fields (for example, Pydt raises ValueError for
        nonexistent regional local times). Exceptions raised by a custom
        dtclass propagate unchanged.
    OverflowError
        An epoch value overflows, or the year is outside 1..9999 for
        datetime.datetime or Pydt. Custom subclasses receive the parsed year.
    RuntimeError
        A concurrent edit prevents access to the parser configuration.

    Notes
    -----
    Boolean options accept Python bool and NumPy boolean scalars only;
    integers and other non-boolean values raise TypeError. yearfirst and
    dayfirst also accept None to inherit the Configs or library default.

    Examples
    --------
    See the complete example at
    https://aresjef.github.io/rsTimes/2.0.0/guides/parsing.html#parse-dtclass-type
    """
    ...

@overload
def parse(dtobj: _EpochDateScalar, default: _EpochDateScalar | None=None, yearfirst: bool | np.bool_ | None=None, dayfirst: bool | np.bool_ | None=None, ignoretz: bool | np.bool_=True, isoformat: bool | np.bool_=True, strict: bool | np.bool_=False, cfg: Configs | None=None, dtclass: Callable[..., _DT | None]=...) -> _DT | None:
    """Convert text or a scalar date/time value (rejecting bool) into a datetime.datetime (or dtclass).

    Convert text or a scalar date/time value using a custom dtclass callable.

    Accepts date/datetime text, Python date or datetime, numeric epoch seconds
    (integers, __index__ objects read once, and standard binary floats,
    rejecting bool, Decimal, Fraction, and __float__-only objects), or a NumPy
    datetime64 scalar. Unlike passing a datetime subclass, a callable receives
    the completed fields as keyword arguments and its return value (a datetime
    instance or None) is returned verbatim. Exceptions raised by the callable
    propagate unchanged with their original type and cause chain.

    Parameters
    ----------
    dtobj : str | datetime.datetime | datetime.date | int | float | numpy.datetime64
        Scalar date/time input to convert. Booleans, binary buffers (bytes,
        bytearray, memoryview), Decimal, Fraction, NaN, NaT, sequences, and
        non-scalar (1D or higher) arrays are rejected (0D integer arrays that
        implement __index__ are accepted as scalar epoch seconds).
    default : date-like | None, default None
        Complete fallback date used when dtobj is text missing year, month, or
        day. Read and validated on text inputs (even when the text already has
        a full date) and ignored on non-text inputs. A datetime default also
        supplies fold; otherwise fold=0.
    yearfirst : bool | None, default None
        Prefer a leading year in ambiguous numeric date text. None uses cfg
        (or True when cfg is None). Validated on both text and non-text inputs.
    dayfirst : bool | None, default None
        Prefer day before month in ambiguous numeric date text. None uses cfg
        (or False when cfg is None). Validated on both text and non-text
        inputs.
    ignoretz : bool, default True
        For text, True discards recognized timezone offsets and names without
        changing the clock; False forwards the recognized timezone. Existing
        datetime inputs keep their own timezone regardless of ignoretz.
        Validated on both text and non-text inputs.
    isoformat : bool, default True
        For text, try ISO 8601 forms before the general grammar. Validated on
        both text and non-text inputs.
    strict : bool, default False
        For text, True rejects invalid or conflicting fields, inconsistent
        weekdays, and hours outside 1..12 with AM/PM; False clamps invalid
        fields without carrying. Validated on both text and non-text inputs.
    cfg : Configs | None, default None
        Optional vocabulary, timezone-name, and date-order rules for text
        inputs. Validated on both text and non-text inputs.
    dtclass : Callable[..., datetime subclass | None]
        Callable invoked with keyword arguments year, month, day, hour, minute,
        second, microsecond, tzinfo, and fold; must return a datetime instance
        or None (any other return value raises TypeError). Exceptions raised
        by dtclass propagate unchanged.

    Returns
    -------
    datetime subclass | None
        Value returned verbatim by dtclass (a datetime instance or None).

    Raises
    ------
    TypeError
        dtobj or a validated option has an unsupported type (including bool,
        binary buffers, Decimal, or Fraction for dtobj), or dtclass returns a
        value other than a datetime instance or None.
    ParseError
        Text cannot be interpreted as a date, a required date part is missing,
        a registered timezone is unavailable, or a strict rule fails.
    ValueError
        dtobj (or default on text inputs) is NaN or NaT, or dtclass rejects the
        completed fields. Errors raised by dtclass propagate unchanged.
    OverflowError
        A numeric epoch value overflows the supported conversion range.
    RuntimeError
        A concurrent edit prevents access to the parser configuration.

    Notes
    -----
    Boolean options accept Python bool and NumPy boolean scalars only;
    integers and other non-boolean values raise TypeError. yearfirst and
    dayfirst also accept None to inherit the Configs or library default.

    Examples
    --------
    See the complete example at
    https://aresjef.github.io/rsTimes/2.0.0/guides/parsing.html#parse-dtclass-callable
    """
    ...

def parse_to_epoch(dtobj: _EpochInput, unit: _Unit='us', default: _EpochDateScalar | None=None, yearfirst: bool | np.bool_ | None=None, dayfirst: bool | np.bool_ | None=None, ignoretz: bool | np.bool_=False, isoformat: bool | np.bool_=True, strict: bool | np.bool_=False, cfg: Configs | None=None, *, input_unit: _Unit='s') -> int:
    """Convert a scalar date/time value directly to integer ticks since 1970-01-01.

    Returns a Python int directly without constructing a datetime, so results
    are not limited to years 1..9999 or 64-bit integer storage. Sub-unit
    remainders are floored toward negative infinity. Any single-element input
    (including a one-element Polars Datetime Series) whose coordinate or
    conversion overflows the supported internal range raises OverflowError.

    Parameters
    ----------
    dtobj : str | datetime | date | int | float | numpy.datetime64 | polars.Series
        Date/time text, Python date or datetime, numeric epoch ticks
        (integers, __index__ objects read once, or standard binary floats;
        rejects bool, binary buffers, Decimal, Fraction, and __float__-only
        objects), NumPy datetime64 scalar, or a one-element Polars Datetime
        Series (when Polars is installed). NaN, NaT, null values, empty
        Series, and multi-element Series are rejected.
    unit : str, default 'us'
        Output tick resolution: 's', 'ms', 'us', or 'ns'. Finer remainders
        are floored, including for dates before 1970.
    default : date-like | None, default None
        Complete fallback date used when dtobj is text missing year, month, or
        day. Read and validated on text inputs (even when the text already has
        a full date) and ignored on non-text inputs. A datetime default also
        supplies fold; otherwise fold=0.
    yearfirst : bool | None, default None
        Prefer a leading year in ambiguous numeric date text. None uses cfg
        (or True when cfg is None). Validated on both text and non-text inputs.
    dayfirst : bool | None, default None
        Prefer day before month in ambiguous numeric date text. None uses cfg
        (or False when cfg is None). Validated on both text and non-text
        inputs.
    ignoretz : bool, default False
        False applies timezone offsets to compute UTC epoch ticks. True reads
        local clock fields without subtracting the timezone offset (applies
        to text, aware datetime, pandas Timestamp, and Polars Datetime).
        Validated on both text and non-text inputs.
    isoformat : bool, default True
        For text, try ISO 8601 forms before the general grammar. Validated on
        both text and non-text inputs.
    strict : bool, default False
        For text, True rejects invalid or conflicting fields, inconsistent
        weekdays, and hours outside 1..12 with AM/PM; False clamps invalid
        fields without carrying. Validated on both text and non-text inputs.
    cfg : Configs | None, default None
        Optional vocabulary, timezone-name, and date-order rules for text.
        Validated on both text and non-text inputs.
    input_unit : str, default 's'
        Resolution of numeric dtobj inputs only: 's', 'ms', 'us', or 'ns'.
        Temporal objects (datetime, datetime64, Series) keep their own unit.

    Returns
    -------
    int
        Integer ticks since 1970-01-01T00:00:00 in the requested unit. Naive
        inputs use the same epoch without host-local timezone conversion.

    Raises
    ------
    TypeError
        dtobj or a validated option has an unsupported type (including bool,
        binary buffers, Decimal, or Fraction for dtobj).
    ParseError
        Text cannot be interpreted as a date, a required date part is missing,
        a registered timezone is unavailable, or a strict rule fails.
    ValueError
        A unit is invalid or contains an unpaired surrogate, an input is
        NaN/NaT/null, or a Polars Series does not have length 1.
    OverflowError
        The epoch coordinate (including from a single-element Polars Series)
        or an intermediate calculation exceeds the supported range.
    RuntimeError
        A concurrent edit prevents access to the parser configuration.

    Notes
    -----
    Native NumPy, pandas, and Polars inputs keep their fine precision
    (including valid -2**63 minimum signed 64-bit ticks on Polars Series); Python datetime keeps
    microsecond precision; numeric inputs are converted at nanosecond
    precision before flooring to unit. Numeric defaults keep microsecond date
    conversion.

    Boolean options accept Python bool and NumPy boolean scalars only;
    integers and other non-boolean values raise TypeError. yearfirst and
    dayfirst also accept None to inherit the Configs or library default.

    Examples
    --------
    >>> from rstimes import parse_to_epoch
    >>> parse_to_epoch(1, unit="ms")
    1000
    >>> parse_to_epoch(1, "ms", input_unit="ms")
    1
    >>> parse_to_epoch(1e-9, unit="ns")
    1

    >>> from datetime import datetime, timedelta, timezone
    >>> from rstimes import parse_to_epoch
    >>> value = datetime(1970, 1, 1, 8, tzinfo=timezone(timedelta(hours=8)))
    >>> (parse_to_epoch(value), parse_to_epoch(value, ignoretz=True))
    (0, 28800000000)

    >>> from rstimes import parse_to_epoch
    >>> parse_to_epoch("10000-01-02", "ns") > 2**63
    True
    """
    ...


def parse_to_integer(token: str, *, strict: bool | np.bool_ = True, allow_grouping: bool | np.bool_ = False) -> int:
    """Parse an integer string or extract the first contiguous integer fragment.

    Use parse_to_integer for standalone integer text (not date strings; see
    docs/NumericParsing.md for full grouping and syntax rules).

    Parameters
    ----------
    token : str
        Text containing ASCII digits with an optional adjacent + or - sign.
    strict : bool, default True
        True requires the entire string to match (whitespace is not stripped).
        False skips a non-numeric prefix and stops at the first non-integer
        character. Accepts Python bool and NumPy boolean scalars only.
    allow_grouping : bool, default False
        Accept consistent dot or comma thousands groups (first group 1..3
        digits, every following group exactly 3). Malformed groups and
        decimal/exponent forms raise ValueError even when strict=False.
        Accepts Python bool and NumPy boolean scalars only.

    Returns
    -------
    int
        Parsed Python integer in [-2**127, 2**127 - 1], with no float
        conversion.

    Raises
    ------
    TypeError
        token is not a str, or strict/allow_grouping is not a bool or NumPy
        boolean scalar.
    ValueError
        No ASCII integer is found, grouping is malformed, or strict=True sees
        extra characters. Empty strings raise ValueError.
    OverflowError
        The parsed integer exceeds signed 128-bit range in either mode.

    Examples
    --------
    >>> from rstimes import parse_to_integer
    >>> parse_to_integer("9223372036854775808")
    9223372036854775808
    >>> parse_to_integer("quantity 1.234 items", strict=False, allow_grouping=True)
    1234
    >>> parse_to_integer("12.5", strict=False)
    12
    """
    ...


def parse_to_float(token: str, *, strict: bool | np.bool_ = True, allow_grouping: bool | np.bool_ = False) -> float:
    """Parse a floating-point string or extract the first numeric fragment.

    Use parse_to_float for standalone decimal or scientific-notation text (not
    date strings; see docs/NumericParsing.md for full grouping and syntax
    rules).

    Parameters
    ----------
    token : str
        Text containing ASCII digits, an optional adjacent + or - sign, a dot
        or comma decimal separator, and an optional e/E exponent.
    strict : bool, default True
        True requires the entire string to match (whitespace is not stripped).
        False skips a non-numeric prefix and extracts the first complete
        numeric fragment. Accepts Python bool and NumPy boolean scalars only.
    allow_grouping : bool, default False
        Validate three-digit thousands groups without guessing a locale. A
        single dot or comma is treated as a decimal separator (so "1,234"
        becomes 1.234); repeated identical marks are thousands groups; mixed
        marks treat the final mark as decimal and validate preceding groups.
        Malformed groups raise ValueError in both modes. Accepts Python bool
        and NumPy boolean scalars only.

    Returns
    -------
    float
        Correctly rounded 64-bit float preserving signed zero and normal
        underflow.

    Raises
    ------
    TypeError
        token is not a str, or strict/allow_grouping is not a bool or NumPy
        boolean scalar.
    ValueError
        No ASCII number is found, syntax or grouping is invalid, or
        strict=True sees extra characters. "nan" and "inf" are rejected.
    OverflowError
        The number exceeds the finite 64-bit float range (even when
        strict=False).

    Examples
    --------
    >>> from rstimes import parse_to_float
    >>> parse_to_float("0.3")
    0.3
    >>> parse_to_float("price 1.234,56 EUR", strict=False, allow_grouping=True)
    1234.56
    >>> parse_to_float("1,234", allow_grouping=True)
    1.234
    >>> parse_to_float("1,234,567", allow_grouping=True)
    1234567.0
    """
    ...
