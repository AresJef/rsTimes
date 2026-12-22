//! Python methods for reading and editing parser configurations.

use super::ZoneRegistry;
use super::edit::{
    add, checked_code, display, edit_error, remove, replace, tz_seconds, validate_token_type,
};
use super::state::reduction;
use super::{
    Configs, ORDER_HINT_STRINGS, ORDER_HINTS, edit, empty_owners, new_display_cache, read, write,
    zones,
};
use crate::error_context;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyList, PySet, PyString, PyTuple, PyType};
use rstimes_core::parser::rules::RuleOwners;
use std::sync::Arc;
#[cfg(Py_GIL_DISABLED)]
use std::sync::OnceLock;

// Expand the shared namespace methods before PyO3 registers the whole impl.
macro_rules! config_methods {
    (@code $slf:ident, $token:ident, $entry:ident) => { Ok::<i64, PyErr>(1) };
    (@code $slf:ident, $token:ident, $entry:ident, $code:ident) => {{
        validate_token_type($token).and_then(|()| {
            checked_code($code).map(i64::from).map_err(|error| {
                error_context::argument($slf.py(), error, $entry, stringify!($code), $code)
            })
        })
    }};
    (
        $(
            $index:literal: $name:ident, $set:ident($table:ident, $table_doc:literal), $del:ident
            $(, $add:ident $(($code:ident, $code_doc:literal))?)?;
            $(#[$getter_doc:meta])*
        )+
        methods { $($methods:tt)* }
    ) => {
        #[pymethods(crate = "super::slot::generated")]
        impl Configs {
            $($methods)*

            $(
                $(#[$getter_doc])*
                #[getter]
                fn $name<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
                    display(slf, $index)
                }

                #[doc = concat!(
                    "Replace the ", stringify!($name), " table and return True.\n\n",
                    "Parameters\n----------\n",
                    stringify!($table), " : ", $table_doc, "\n\n",
                    "Returns\n-------\nbool\n    True after the replacement succeeds.\n\n",
                    "Raises\n------\nTypeError\n    ", stringify!($table), " has an unsupported container, key, or value type (booleans and floats are rejected for integer values).\n",
                    "ConfigError\n    A token is empty, cannot be read as a single recognizable word (tzoffset requires ASCII letters only), conflicts between two non-jump tables, or has an out-of-range value.\n",
                    "OverflowError\n    For integer-valued tables, an integer value exceeds the supported range."
                )]
                #[pyo3(signature=($table=None))]
                fn $set(slf: &Bound<'_, Self>, $table: Option<&Bound<'_, PyAny>>) -> PyResult<bool> {
                    const ENTRY: &str = concat!("Configs.", stringify!($set));
                    let _edit = edit(slf, ENTRY)?;
                    replace(slf, $index, $table).map_err(|error| edit_error(slf, ENTRY, error))
                }

                #[doc = concat!(
                    "Remove a ", stringify!($name), " token and return whether it was present.\n\n",
                    "Parameters\n----------\n",
                    "token : str\n    Nonempty ", stringify!($name), " token (matched case-insensitively).\n\n",
                    "Returns\n-------\nbool\n    True if the token existed and was removed; False if it was absent.\n\n",
                    "Raises\n------\nTypeError\n    token is not a str.\n",
                    "ConfigError\n    token is empty."
                )]
                fn $del(slf: &Bound<'_, Self>, token: &Bound<'_, PyAny>) -> PyResult<bool> {
                    const ENTRY: &str = concat!("Configs.", stringify!($del));
                    let _edit = edit(slf, ENTRY)?;
                    remove(slf, $index, token).map_err(|error| edit_error(slf, ENTRY, error))
                }

                $(
                    #[doc = concat!(
                        "Add or update a ", stringify!($name), " token and return True.\n\n",
                        "Parameters\n----------\n",
                        "token : str\n    Nonempty single recognizable word token (stored in lowercase and matched in lowercase, uppercase, and titlecase). Jump tokens may overlap other tables; conflicts between two non-jump tables raise ConfigError.\n",
                        $(stringify!($code), " : int\n    ", $code_doc, " Booleans and floats are rejected.\n",)?
                        "\nReturns\n-------\nbool\n    True after the edit succeeds.\n\n",
                        "Raises\n------\nTypeError\n    token is not a str"
                        $(, ", or ", stringify!($code), " is not an int (booleans are rejected)")?,
                        ".\nConfigError\n    token is empty, cannot be read as a single recognizable word, or conflicts between two non-jump tables"
                        $(, ", or ", stringify!($code), " is out of range")?,
                        "."
                        $(, "\nOverflowError\n    ", stringify!($code), " exceeds the supported integer range.")?
                    )]
                    fn $add(slf: &Bound<'_, Self>, token: &Bound<'_, PyAny> $(, $code: &Bound<'_, PyAny>)?) -> PyResult<bool> {
                        const ENTRY: &str = concat!("Configs.", stringify!($add));
                        let _edit = edit(slf, ENTRY)?;
                        config_methods!(@code slf, token, ENTRY $(, $code)?)
                            .and_then(|number| add(slf, $index, token, number))
                            .map_err(|error| edit_error(slf, ENTRY, error))
                    }
                )?
            )+
        }
    };
}

config_methods! {
    0: jump, set_jump(tokens, "set[str] | None, default None\n    Set of nonempty single recognizable skip-word tokens (stored in lowercase; may overlap other tables). None restores defaults; an empty set clears the table. Invalid inputs leave the previous table unchanged."), del_jump, add_jump;
    /// Independent copy of lowercase tokens the parser skips during tokenization.
    ///
    /// Mutating the returned set does not change this configuration; use
    /// add_jump, del_jump, or set_jump to edit it.
    ///
    /// Returns
    /// -------
    /// set[str]
    ///     Lowercase skip words (for example, "at" or ",").
    1: pertain, set_pertain(tokens, "set[str] | None, default None\n    Set of nonempty single recognizable relationship-word tokens (stored in lowercase; must not conflict with other non-jump tables). None restores defaults; an empty set clears the table. Invalid inputs leave the previous table unchanged."), del_pertain, add_pertain;
    /// Independent copy of lowercase relationship words such as "of".
    ///
    /// Mutating the returned set does not change this configuration; use
    /// add_pertain, del_pertain, or set_pertain to edit it.
    ///
    /// Returns
    /// -------
    /// set[str]
    ///     Lowercase joining words.
    2: utc, set_utc(tokens, "set[str] | None, default None\n    Set of nonempty single recognizable UTC alias tokens (stored in lowercase; must not conflict with other non-jump tables). None restores defaults; an empty set clears the table. Invalid inputs leave the previous table unchanged."), del_utc, add_utc;
    /// Independent copy of lowercase tokens recognized as UTC (zero offset).
    ///
    /// Mutating the returned set does not change this configuration; use
    /// add_utc, del_utc, or set_utc to edit it.
    ///
    /// Returns
    /// -------
    /// set[str]
    ///     Lowercase UTC alias tokens (for example, "utc", "gmt", "z").
    3: tzoffset, set_tzoffset(mapping, "dict | None, default None\n    Dictionary with string keys (ASCII letters only, stored in lowercase; must not conflict with other non-jump tables) and integer values representing UTC offsets in seconds (-86399..86399). None restores defaults; an empty dictionary clears the table. Invalid inputs leave the previous table unchanged."), del_tzoffset;
    /// Independent copy mapping lowercase timezone aliases to fixed UTC offsets in seconds.
    ///
    /// Mutating the returned dictionary does not change this configuration;
    /// use add_tzoffset, del_tzoffset, or set_tzoffset to edit it.
    ///
    /// Returns
    /// -------
    /// dict[str, int]
    ///     Lowercase alias names mapped to signed UTC offsets in seconds
    ///     (-86399..86399).
    4: month, set_month(mapping, "dict | None, default None\n    Dictionary with string keys (single recognizable words, stored in lowercase; must not conflict with other non-jump tables) and integer values from 1 (January) through 12 (December). None restores defaults; an empty dictionary clears the table. Invalid inputs leave the previous table unchanged."), del_month, add_month(month, "Month number from 1 (January) through 12 (December).");
    /// Independent copy mapping lowercase month aliases to month numbers (1..12).
    ///
    /// Mutating the returned dictionary does not change this configuration;
    /// use add_month, del_month, or set_month to edit it.
    ///
    /// Returns
    /// -------
    /// dict[str, int]
    ///     Lowercase month aliases mapped to integers from 1 (January)
    ///     through 12 (December).

    5: weekday, set_weekday(mapping, "dict | None, default None\n    Dictionary with string keys (single recognizable words, stored in lowercase; must not conflict with other non-jump tables) and integer values from 0 (Monday) through 6 (Sunday). None restores defaults; an empty dictionary clears the table. Invalid inputs leave the previous table unchanged."), del_weekday, add_weekday(weekday, "Weekday number from 0 (Monday) through 6 (Sunday).");
    /// Independent copy mapping lowercase weekday aliases to numbers (0=Monday..6=Sunday).
    ///
    /// Mutating the returned dictionary does not change this configuration;
    /// use add_weekday, del_weekday, or set_weekday to edit it.
    ///
    /// Returns
    /// -------
    /// dict[str, int]
    ///     Lowercase weekday aliases mapped to 0 (Monday) through 6 (Sunday).

    6: hms, set_hms(mapping, "dict | None, default None\n    Dictionary with string keys (single recognizable words, stored in lowercase; must not conflict with other non-jump tables) and integer values (0 for hours, 1 for minutes, 2 for seconds). None restores defaults; an empty dictionary clears the table. Invalid inputs leave the previous table unchanged."), del_hms, add_hms(flag, "0 for hours, 1 for minutes, or 2 for seconds.");
    /// Independent copy mapping lowercase clock-unit aliases to codes (0=h, 1=m, 2=s).
    ///
    /// Mutating the returned dictionary does not change this configuration;
    /// use add_hms, del_hms, or set_hms to edit it.
    ///
    /// Returns
    /// -------
    /// dict[str, int]
    ///     Lowercase clock-unit aliases mapped to 0 (hours), 1 (minutes), or
    ///     2 (seconds).

    7: ampm, set_ampm(mapping, "dict | None, default None\n    Dictionary with string keys (single recognizable words, stored in lowercase; must not conflict with other non-jump tables) and integer values (0 for AM, 1 for PM). None restores defaults; an empty dictionary clears the table. Invalid inputs leave the previous table unchanged."), del_ampm, add_ampm(flag, "0 for AM or 1 for PM.");
    /// Independent copy mapping lowercase AM/PM aliases to codes (0=AM, 1=PM).
    ///
    /// Mutating the returned dictionary does not change this configuration;
    /// use add_ampm, del_ampm, or set_ampm to edit it.
    ///
    /// Returns
    /// -------
    /// dict[str, int]
    ///     Lowercase AM/PM aliases mapped to 0 (AM) or 1 (PM).

    methods {
    /// Allocate and initialize a Configs instance with default multilingual rules.
    ///
    /// Parameters
    /// ----------
    /// yearfirst : bool, default True
    ///     Prefer a leading year in ambiguous numeric dates.
    /// dayfirst : bool, default False
    ///     Prefer day before month; with yearfirst=True, selects Y/D/M.
    ///
    /// Returns
    /// -------
    /// Configs
    ///     A fully initialized, independently editable configuration.
    ///
    /// Raises
    /// ------
    /// TypeError
    ///     yearfirst or dayfirst is not a bool, or arguments cannot be bound.
    ///
    /// Examples
    /// --------
    /// >>> from rstimes import Configs
    /// >>> cfg = Configs.__new__(Configs, yearfirst=False, dayfirst=True)
    /// >>> (cfg.yearfirst, cfg.dayfirst, cfg.month['jan'])
    /// (False, True, 1)
    #[new]
    #[pyo3(signature=(yearfirst=None, dayfirst=None), text_signature="(yearfirst=True, dayfirst=False)")]
    pub(super) fn new(
        #[pyo3(from_py_with = supplied_argument)] yearfirst: Option<&Bound<'_, PyAny>>,
        #[pyo3(from_py_with = supplied_argument)] dayfirst: Option<&Bound<'_, PyAny>>,
    ) -> PyResult<Self> {
        let yearfirst = yearfirst.map_or(Ok(true), |value| ordering_flag(value, "Configs", "yearfirst"))?;
        let dayfirst = dayfirst.map_or(Ok(false), |value| ordering_flag(value, "Configs", "dayfirst"))?;
        Ok(Self {
            owners: RuleOwners::default(),
            cache: new_display_cache(),
            #[cfg(Py_GIL_DISABLED)]
            editor: OnceLock::new(),
            yearfirst,
            dayfirst,
            zones: None,
        })
    }
    /// Leave an already constructed Configs instance unchanged.
    ///
    /// Ordering flags are fixed in __new__. Calling __init__ again on an
    /// existing configuration does not change its flags, token tables, or
    /// registered timezones.
    ///
    /// Parameters
    /// ----------
    /// yearfirst : bool, default True
    ///     Applied in __new__; ignored on repeated __init__ calls.
    /// dayfirst : bool, default False
    ///     Applied in __new__; ignored on repeated __init__ calls.
    ///
    /// Returns
    /// -------
    /// None
    ///     Always returns None without modifying the configuration.
    ///
    /// Examples
    /// --------
    /// >>> from rstimes import Configs
    /// >>> cfg = Configs(dayfirst=True)
    /// >>> cfg.add_month('harvest', 10)
    /// True
    /// >>> cfg.__init__(dayfirst=False)
    /// >>> (cfg.dayfirst, cfg.month['harvest'])
    /// (True, 10)
    #[pyo3(signature=(*args,**kwargs))]
    fn __init__(
        _slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) {
        let _ = (args, kwargs);
    }
    /// Build a Configs from a dateutil.parser.parserinfo instance.
    ///
    /// Requires the optional python-dateutil package (install rsTimes[dateutil]
    /// and restart Python if it is not installed). Copies vocabulary tables
    /// and ordering flags only; custom parserinfo methods and internal caches
    /// are not copied.
    ///
    /// Parameters
    /// ----------
    /// info : dateutil.parser.parserinfo
    ///     Source parserinfo instance providing vocabulary tables and
    ///     yearfirst/dayfirst flags.
    ///
    /// Returns
    /// -------
    /// Configs
    ///     A new independent Configs loaded with the imported rules.
    ///
    /// Raises
    /// ------
    /// ImportError
    ///     python-dateutil is not installed. Install rsTimes[dateutil] and
    ///     restart Python.
    /// TypeError
    ///     info is not a parserinfo instance, an ordering flag is not a bool,
    ///     or a vocabulary table has an unsupported container type.
    /// ConfigError
    ///     A token, mapped value, or cross-table combination is invalid.
    /// OverflowError
    ///     A numeric configuration value exceeds the supported integer range.
    ///
    /// Notes
    /// -----
    /// - JUMP, PERTAIN, and UTCZONE accept list, tuple, or set; TZOFFSET
    ///   accepts dict (UTC offsets in seconds); MONTHS, WEEKDAYS, HMS, and
    ///   AMPM accept list or tuple.
    /// - None leaves that table empty rather than restoring rsTimes defaults.
    /// - Unsupported outer container types (including generators) raise
    ///   TypeError before iteration.
    /// - Later edits to info do not affect the returned Configs.
    ///
    /// Examples
    /// --------
    /// >>> from dateutil.parser import parserinfo
    /// >>> from rstimes import Configs
    /// >>> cfg = Configs.from_parserinfo(parserinfo(dayfirst=True))
    /// >>> cfg.dayfirst
    /// True
    #[classmethod]
    fn from_parserinfo<'py>(
        cls: &Bound<'py, PyType>,
        info: &Bound<'py, PyAny>,
    ) -> PyResult<Py<Self>> {
        let py = cls.py();
        // Provider errors cross the boundary unchanged.
        let parserinfo = crate::interop::parserinfo_type(py)?;
        let result = (|| {
            let Some(parserinfo) = parserinfo else {
                let error = pyo3::exceptions::PyImportError::new_err(
                    "dateutil integration requires python-dateutil; install rstimes[dateutil]",
                );
                error.value(py).setattr("msg", py.None())?;
                return Err(error_context::argument(py, error_context::own(error), "", "info", info));
            };
            if !info.get_type().is_subclass(parserinfo.as_any())? {
                return Err(error_context::expected_type(
                    info, "", "info", "a dateutil.parser.parserinfo instance",
                ));
            }
            let yearfirst = ordering_flag(&parserinfo_field(info, "yearfirst")?, FROM_PARSERINFO, "info.yearfirst")?;
            let dayfirst = ordering_flag(&parserinfo_field(info, "dayfirst")?, FROM_PARSERINFO, "info.dayfirst")?;
            let mut config = Self::empty();
            config.yearfirst = yearfirst;
            config.dayfirst = dayfirst;
            for (index, name) in ["JUMP", "PERTAIN", "UTCZONE", "TZOFFSET", "MONTHS", "WEEKDAYS", "HMS", "AMPM"]
                .into_iter().enumerate()
            {
                import_table(&mut config.owners, info, index, name)?;
            }
            Py::new(py, config)
        })();
        result.map_err(|error| error_context::argument(py, error, FROM_PARSERINFO, "arguments", py.None().bind(py)))
    }
    /// Return an independent copy of this configuration.
    ///
    /// Later edits to either copy do not affect the other.
    ///
    /// Returns
    /// -------
    /// Configs
    ///     A new Configs with the same ordering flags, token tables, and
    ///     registered timezones.
    fn __copy__(slf: &Bound<'_, Self>) -> PyResult<Self> {
        Ok(read(slf)?.independent())
    }
    /// Return an independent copy of this configuration and register it in memo.
    ///
    /// Parameters
    /// ----------
    /// memo : dict[int, Any]
    ///     Memo dictionary passed by copy.deepcopy.
    ///
    /// Returns
    /// -------
    /// Configs
    ///     A new independently editable Configs recorded in memo.
    fn __deepcopy__(slf: &Bound<'_, Self>, memo: &Bound<'_, PyDict>) -> PyResult<Py<Self>> {
        let out = read(slf)?.independent();
        let out = Py::new(slf.py(), out)?;
        memo.set_item(slf.as_ptr() as usize, &out)?;
        Ok(out)
    }
    /// Return the pickle reconstruction recipe for this configuration.
    ///
    /// Returns
    /// -------
    /// tuple[Any, ...]
    ///     Versioned reconstruction tuple consumed by pickle.
    ///
    /// Notes
    /// -----
    /// Use pickle rather than editing this tuple manually. Only unpickle
    /// data from trusted sources.
    fn __reduce__(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        reduction(slf)
    }
    /// Return the pickle reconstruction recipe for the requested protocol.
    ///
    /// Parameters
    /// ----------
    /// protocol : int
    ///     Pickle protocol version requested by the caller.
    ///
    /// Returns
    /// -------
    /// tuple[Any, ...]
    ///     Versioned reconstruction tuple consumed by pickle.
    ///
    /// Notes
    /// -----
    /// Use pickle rather than editing this tuple manually. Only unpickle
    /// data from trusted sources.
    fn __reduce_ex__(slf: &Bound<'_, Self>, protocol: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
        let _ = protocol;
        reduction(slf)
    }
    /// Restore a validated configuration snapshot and rebuild its lookup tables.
    ///
    /// If validation fails, the existing configuration is left unchanged.
    ///
    /// Parameters
    /// ----------
    /// state : tuple[Any, ...]
    ///     Versioned state tuple produced by rsTimes serialization.
    ///
    /// Returns
    /// -------
    /// None
    ///     Replaces this configuration's flags, token tables, and registered
    ///     timezones in place.
    ///
    /// Raises
    /// ------
    /// TypeError
    ///     state or one of its entries has an unsupported container or value
    ///     type.
    /// ValueError
    ///     state is malformed or uses an unsupported legacy format.
    /// ConfigError
    ///     state contains an invalid token, offset, or cross-table conflict.
    /// OverflowError
    ///     A numeric offset or code exceeds the supported integer range.
    ///
    /// Notes
    /// -----
    /// Unlike add_tzone and set_tzone, restoring an IANA timezone key that is
    /// unavailable on the current machine emits a RuntimeWarning and retains
    /// the key in tzone rather than raising ConfigError.
    fn __setstate__(slf: &Bound<'_, Self>, state: &Bound<'_, PyAny>) -> PyResult<()> {
        Self::restore_state(slf, state)
    }
    /// Clear all word tables and registered timezones while keeping date-order flags.
    ///
    /// Detaches cleared tables from any existing copies of this configuration.
    ///
    /// Returns
    /// -------
    /// bool
    ///     True after all tables are cleared.
    fn clear_settings(slf: &Bound<'_, Self>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.clear_settings")?;
        let incoming = empty_owners();
        let cache = new_display_cache();
        let zones = None;
        let retired = {
            let mut cfg = write(slf)?;
            (
                std::mem::replace(&mut cfg.owners, incoming),
                std::mem::replace(&mut cfg.cache, cache),
                std::mem::replace(&mut cfg.zones, zones),
            )
        };
        drop(retired);
        Ok(true)
    }
    /// Restore default word tables and clear registered timezones, keeping date-order flags.
    ///
    /// Detaches reset tables from any existing copies of this configuration.
    ///
    /// Returns
    /// -------
    /// bool
    ///     True after default rules are restored.
    fn reset_settings(slf: &Bound<'_, Self>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.reset_settings")?;
        let incoming = RuleOwners::default();
        let cache = new_display_cache();
        let zones = None;
        let retired = {
            let mut cfg = write(slf)?;
            (
                std::mem::replace(&mut cfg.owners, incoming),
                std::mem::replace(&mut cfg.cache, cache),
                std::mem::replace(&mut cfg.zones, zones),
            )
        };
        drop(retired);
        Ok(true)
    }

    /// Independent copy of registered case-sensitive IANA ZoneInfo keys.
    ///
    /// Mutating the returned set does not change this configuration; use
    /// add_tzone, del_tzone, or set_tzone to edit it. A key restored from
    /// pickle may be unavailable on the current machine (a warning is emitted
    /// at unpickle time).
    ///
    /// Returns
    /// -------
    /// set[str]
    ///     Exact case-sensitive ZoneInfo keys (for example, "Asia/Shanghai").
    #[getter]
    fn tzone<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PySet>> {
        let zones = read(slf)?.zones.clone();
        zones::names(slf.py(), zones.as_deref())
    }

    /// Register a case-sensitive IANA ZoneInfo key and return True.
    ///
    /// Validates and loads the ZoneInfo object immediately so later parse
    /// calls reuse it without repeated lookups. Failed registration leaves
    /// the configuration unchanged.
    ///
    /// Parameters
    /// ----------
    /// key : str
    ///     Exact case-sensitive ZoneInfo key (for example, "Asia/Shanghai").
    ///
    /// Returns
    /// -------
    /// bool
    ///     True after the timezone is registered.
    ///
    /// Raises
    /// ------
    /// TypeError
    ///     key is not a str.
    /// ConfigError
    ///     key is empty, invalid, or unavailable in the system timezone
    ///     database (chains zoneinfo.ZoneInfoNotFoundError as __cause__ when
    ///     the key is not found).
    fn add_tzone(slf: &Bound<'_, Self>, key: &Bound<'_, PyAny>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.add_tzone")?;
        let result: PyResult<bool> = (|| {
            let zone = zones::load(key, false)?;
            let token = zone.key.chars().map(u32::from).collect();
            let retired = {
                let mut cfg = write(slf)?;
                Arc::make_mut(cfg.zones.get_or_insert_with(Arc::default)).insert(token, zone)
            };
            drop(retired);
            Ok(true)
        })();
        result.map_err(|error| edit_error(slf, "Configs.add_tzone", error))
    }

    /// Remove a registered ZoneInfo key and return whether it was present.
    ///
    /// Parameters
    /// ----------
    /// key : str
    ///     Exact case-sensitive ZoneInfo key to remove.
    ///
    /// Returns
    /// -------
    /// bool
    ///     True if the key was registered and removed; False if it was absent.
    ///
    /// Raises
    /// ------
    /// TypeError
    ///     key is not a str.
    fn del_tzone(slf: &Bound<'_, Self>, key: &Bound<'_, PyAny>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.del_tzone")?;
        let result: PyResult<bool> = (|| {
            let token = zones::token(key)?;
            let retired = ZoneRegistry::remove(&mut write(slf)?.zones, &token);
            let existed = retired.is_some();
            drop(retired);
            Ok(existed)
        })();
        result.map_err(|error| edit_error(slf, "Configs.del_tzone", error))
    }

    /// Replace all registered case-sensitive ZoneInfo keys and return True.
    ///
    /// Validates and loads every key before committing the replacement; if any
    /// key fails, the previous registrations remain unchanged.
    ///
    /// Parameters
    /// ----------
    /// keys : set[str] | None, default None
    ///     Set of exact ZoneInfo keys to register. None or an empty set clears
    ///     all registered timezones.
    ///
    /// Returns
    /// -------
    /// bool
    ///     True after the replacement succeeds.
    ///
    /// Raises
    /// ------
    /// TypeError
    ///     keys is neither None nor a set of str.
    /// ConfigError
    ///     A key is empty, invalid, or unavailable in the system timezone
    ///     database (chains zoneinfo.ZoneInfoNotFoundError as __cause__ when
    ///     a key is not found).
    #[pyo3(signature=(keys=None))]
    fn set_tzone(slf: &Bound<'_, Self>, keys: Option<&Bound<'_, PyAny>>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.set_tzone")?;
        let result: PyResult<bool> = (|| {
            let incoming = zones::from_set(keys, false)?.shared();
            let retired = std::mem::replace(&mut write(slf)?.zones, incoming);
            drop(retired);
            Ok(true)
        })();
        result.map_err(|error| edit_error(slf, "Configs.set_tzone", error))
    }

    /// Whether ambiguous numeric dates prefer a leading year (read-only).
    ///
    /// Set at construction time via Configs(yearfirst=...), or override per
    /// call on parse_str, parse, or parse_to_epoch.
    ///
    /// Returns
    /// -------
    /// bool
    ///     True if a leading year is preferred; False otherwise.
    #[getter]
    fn yearfirst(slf: &Bound<'_, Self>) -> PyResult<bool> {
        Ok(read(slf)?.yearfirst)
    }
    /// Whether ambiguous numeric dates prefer day before month (read-only).
    ///
    /// Set at construction time via Configs(dayfirst=...), or override per
    /// call on parse_str, parse, or parse_to_epoch. When yearfirst is also
    /// True, selects Y/D/M.
    ///
    /// Returns
    /// -------
    /// bool
    ///     True if day precedes month; False otherwise.
    #[getter]
    fn dayfirst(slf: &Bound<'_, Self>) -> PyResult<bool> {
        Ok(read(slf)?.dayfirst)
    }

    /// Return a summary of the date-order flags and vocabulary table sizes.
    ///
    /// Returns
    /// -------
    /// str
    ///     Readable representation showing the order hint, yearfirst/dayfirst
    ///     flags, and entry count of each word table.
    fn __repr__(slf: &Bound<'_, Self>) -> PyResult<String> {
        let cfg = read(slf)?;
        let [jump, pertain, utc, tzoffset, month, weekday, hms, ampm] =
            cfg.owners.each_ref().map(|owner| owner.base.len());
        Ok(format!(
            "<'Configs' ({}: yearfirst={} dayfirst={} | sizes: jump={} pertain={} utc={} tzoffset={} month={} weekday={} hms={} ampm={})>",
            ORDER_HINTS[cfg.order_hint_index()],
            if cfg.yearfirst { "True" } else { "False" },
            if cfg.dayfirst { "True" } else { "False" },
            jump,
            pertain,
            utc,
            tzoffset,
            month,
            weekday,
            hms,
            ampm,
        ))
    }

    /// Return the numeric date order implied by yearfirst and dayfirst.
    ///
    /// Returns
    /// -------
    /// str
    ///     One of "Y/D/M", "Y/M/D", "D/M/Y", or "M/D/Y".
    ///
    /// Examples
    /// --------
    /// >>> from rstimes import Configs
    /// >>> Configs(yearfirst=False, dayfirst=True).order_hint()
    /// 'D/M/Y'
    fn order_hint<'py>(slf: &Bound<'py, Self>) -> PyResult<&'py Bound<'py, PyString>> {
        let py = slf.py();
        let index = read(slf)?.order_hint_index();
        let hint = crate::python_cache::get_or_prepare(&ORDER_HINT_STRINGS[index], py, || {
            Ok(PyString::new(py, ORDER_HINTS[index]).unbind())
        })?;
        Ok(hint.bind(py))
    }




    /// Add or update a fixed-offset timezone alias and return True.
    ///
    /// The total UTC offset is hours * 3600 + minutes * 60 + seconds and must
    /// be strictly between -24 hours and +24 hours (-86399..86399 seconds).
    ///
    /// Parameters
    /// ----------
    /// token : str
    ///     Nonempty ASCII-letter alias token (digits, whitespace, punctuation,
    ///     and non-ASCII characters are rejected). Stored in lowercase and
    ///     matched in lowercase, uppercase, and titlecase. Must not conflict
    ///     with non-jump tables.
    /// hours, minutes, seconds : int, default 0
    ///     Signed offset components. Booleans, floats, and None are rejected
    ///     (use minutes=30 for a half-hour offset).
    ///
    /// Returns
    /// -------
    /// bool
    ///     True after the edit succeeds.
    ///
    /// Raises
    /// ------
    /// TypeError
    ///     token is not a str, or an offset component is not an int (booleans
    ///     are rejected).
    /// ConfigError
    ///     token is empty, contains non-ASCII or non-letter characters, or
    ///     conflicts with another non-jump table, or the combined offset is
    ///     outside -86399..86399 seconds.
    /// OverflowError
    ///     An offset integer exceeds the supported range.
    #[pyo3(signature=(token, hours=None, minutes=None, seconds=None), text_signature="(self, token, hours=0, minutes=0, seconds=0)")]
    fn add_tzoffset(
        slf: &Bound<'_, Self>,
        token: &Bound<'_, PyAny>,
        #[pyo3(from_py_with = supplied_argument)] hours: Option<&Bound<'_, PyAny>>,
        #[pyo3(from_py_with = supplied_argument)] minutes: Option<&Bound<'_, PyAny>>,
        #[pyo3(from_py_with = supplied_argument)] seconds: Option<&Bound<'_, PyAny>>,
    ) -> PyResult<bool> {
        const ENTRY: &str = "Configs.add_tzoffset";
        let _edit = edit(slf, ENTRY)?;
        let result = (|| {
            validate_token_type(token)?;
            let component = |value: Option<&Bound<'_, PyAny>>, name| {
                value.map_or(Ok(0), |value| {
                    checked_code(value).map_err(|error| {
                        error_context::argument(slf.py(), error, ENTRY, name, value)
                    })
                })
            };
            let hours = component(hours, "hours")?;
            let minutes = component(minutes, "minutes")?;
            let seconds = component(seconds, "seconds")?;
            add(slf, 3, token, tz_seconds(hours, minutes, seconds))
        })();
        result.map_err(|error| edit_error(slf, ENTRY, error))
    }





    }
}

// Keep explicit None available for validation, distinct from an omitted argument.
fn supplied_argument<'a, 'py>(
    value: &'a Bound<'py, PyAny>,
) -> PyResult<Option<&'a Bound<'py, PyAny>>> {
    Ok(Some(value))
}

const FROM_PARSERINFO: &str = "Configs.from_parserinfo";

fn ordering_flag(value: &Bound<'_, PyAny>, entry: &str, name: &str) -> PyResult<bool> {
    crate::numeric::boolean(value)
        .map_err(|error| error_context::argument(value.py(), error, entry, name, value))
}

fn parserinfo_field<'py>(info: &Bound<'py, PyAny>, name: &str) -> PyResult<Bound<'py, PyAny>> {
    info.getattr(name)
        .map_err(|error| source_error(info.py(), name, error))
}

fn source_error(py: Python<'_>, name: &str, error: PyErr) -> PyErr {
    error_context::location(
        py,
        error_context::external(error),
        "",
        &format!("reading info.{name}"),
    )
}

fn import_table(
    owners: &mut RuleOwners,
    info: &Bound<'_, PyAny>,
    index: usize,
    name: &str,
) -> PyResult<()> {
    let value = parserinfo_field(info, name)?;
    if value.is_none() {
        return Ok(());
    }
    let sequence = value.is_instance_of::<PyList>() || value.is_instance_of::<PyTuple>();
    let (valid, allowed) = match index {
        0..=2 => (
            sequence || value.is_instance_of::<PySet>(),
            "a list, tuple, set or None",
        ),
        3 => (value.is_instance_of::<PyDict>(), "a dict or None"),
        _ => (sequence, "a list, tuple or None"),
    };
    if !valid {
        return Err(error_context::expected_type(
            &value,
            "",
            &format!("info.{name}"),
            allowed,
        ));
    }

    let entries =
        prepare_table(&value, index).map_err(|error| source_error(info.py(), name, error))?;
    edit::import_namespace(info.py(), owners, index, entries).map_err(|error| {
        error_context::argument(info.py(), error, "", &format!("info.{name}"), &value)
    })
}

/// Collect an entire source table before normalization or numeric callbacks.
/// Replacing an exact spelling preserves its original position among aliases.
fn prepare_table(value: &Bound<'_, PyAny>, index: usize) -> PyResult<edit::NamespaceEntries> {
    let py = value.py();
    let mut positions = std::collections::HashMap::new();
    let mut entries = edit::NamespaceEntries::new();
    let mut collect = |token: Py<PyAny>, number: Option<Py<PyAny>>| -> PyResult<()> {
        let word = token.bind(py);
        if word.is_instance_of::<PyString>() {
            match positions.entry(edit::encode(word)?) {
                std::collections::hash_map::Entry::Occupied(position) => {
                    let slot: usize = *position.get();
                    entries[slot].1 = number;
                    return Ok(());
                }
                std::collections::hash_map::Entry::Vacant(position) => {
                    position.insert(entries.len());
                }
            }
        } else {
            // Unhashable elements abort iteration here. Hashable non-strings
            // remain in order for ensure_token after the iterator finishes.
            word.hash()?;
        }
        entries.push((token, number));
        Ok(())
    };
    if index < 3 {
        for token in value.try_iter()? {
            collect(token?.unbind(), None)?;
        }
    } else if index == 3 {
        let copy;
        let mapping = if let Ok(mapping) = value.cast_exact::<PyDict>() {
            mapping
        } else {
            copy = py
                .get_type::<PyDict>()
                .call1((value,))?
                .cast_into::<PyDict>()?;
            &copy
        };
        for (token, number) in edit::dict_entries(mapping) {
            collect(token, number)?;
        }
    } else {
        let offset = usize::from(index == 4);
        for (row_index, row) in value.try_iter()?.enumerate() {
            let row = row?;
            let number = (row_index + offset).into_pyobject(py)?.into_any();
            if row.is_instance_of::<PyString>() {
                collect(row.unbind(), Some(number.unbind()))?;
            } else {
                for token in row.try_iter()? {
                    collect(token?.unbind(), Some(number.clone().unbind()))?;
                }
            }
        }
    }
    Ok(entries)
}
