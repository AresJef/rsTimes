//! Python methods for reading and editing parser configurations.

use super::ZoneMap;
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
use rstimes_core::parser::rules::defaults;
use std::sync::Arc;
#[cfg(Py_GIL_DISABLED)]
use std::sync::atomic::AtomicPtr;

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
        #[pymethods]
        impl Configs {
            $($methods)*

            $(
                $(#[$getter_doc])*
                #[getter]
                fn $name<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
                    display(slf, $index)
                }

                #[doc = concat!("Replace the ", stringify!($name), " namespace and return True.\n\n",
                    "Pass ", $table_doc, ", or None to restore defaults. ",
                    "An empty container removes all rules. Tokens are normalized to lowercase. ",
                    "Invalid input or conflicts leave the configuration unchanged. ",
                    "Copied configurations retain their previous rules.")]
                #[pyo3(signature=($table=None))]
                fn $set(slf: &Bound<'_, Self>, $table: Option<&Bound<'_, PyAny>>) -> PyResult<bool> {
                    const ENTRY: &str = concat!("Configs.", stringify!($set));
                    let _edit = edit(slf, ENTRY)?;
                    replace(slf, $index, $table).map_err(|error| edit_error(slf, ENTRY, error))
                }

                #[doc = concat!("Remove a ", stringify!($name), " token and return whether it existed.\n\n",
                    "The token must be a nonempty str. Removal is case-insensitive. ",
                    "Real str subclasses use their stored text.")]
                fn $del(slf: &Bound<'_, Self>, token: &Bound<'_, PyAny>) -> PyResult<bool> {
                    const ENTRY: &str = concat!("Configs.", stringify!($del));
                    let _edit = edit(slf, ENTRY)?;
                    remove(slf, $index, token).map_err(|error| edit_error(slf, ENTRY, error))
                }

                $(
                    #[doc = concat!("Add or update a ", stringify!($name), " token and return True.\n\n",
                        "The token must be a nonempty str. Real str subclasses use their stored text. ",
                        "The parser recognizes lowercase, uppercase, and titlecase forms. ",
                        "Conflicts are rejected except for overlaps with jump tokens." $(, " ", $code_doc)?)]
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
    0: jump, set_jump(tokens, "a set of strings"), del_jump, add_jump;
    /// Return an independent set of tokens the parser may skip.
    ///
    /// Keys are stored in lowercase. Mutating the returned container does not change this Configs.
    /// Use add_jump, del_jump, or set_jump to edit its rules.
    1: pertain, set_pertain(tokens, "a set of strings"), del_pertain, add_pertain;
    /// Return an independent set of relationship tokens such as "of".
    ///
    /// Keys are stored in lowercase. Mutating the returned container does not change this Configs.
    /// Use add_pertain, del_pertain, or set_pertain to edit its rules.
    2: utc, set_utc(tokens, "a set of strings"), del_utc, add_utc;
    /// Return an independent set of tokens denoting UTC.
    ///
    /// Keys are stored in lowercase. Mutating the returned container does not change this Configs.
    /// Use add_utc, del_utc, or set_utc to edit its rules.
    3: tzoffset, set_tzoffset(mapping, "a dict with string keys and integer indices in the namespace range"), del_tzoffset;
    /// Return an independent map from lowercase timezone aliases to seconds.
    /// Changes to this copy do not alter the configuration.
    4: month, set_month(mapping, "a dict with string keys and integer indices in the namespace range"), del_month, add_month(month, "Month number from 1 (January) through 12 (December).");
    /// Return an independent dict of month aliases and numbers from 1 through 12.
    ///
    /// Keys are stored in lowercase. Mutating the returned container does not change this Configs.
    /// Use add_month, del_month, or set_month to edit its rules.

    5: weekday, set_weekday(mapping, "a dict with string keys and integer indices in the namespace range"), del_weekday, add_weekday(weekday, "Weekday number from 0 (Monday) through 6 (Sunday).");
    /// Return an independent dict of weekday aliases and numbers from 0 (Monday) through 6 (Sunday).
    ///
    /// Keys are stored in lowercase. Mutating the returned container does not change this Configs.
    /// Use add_weekday, del_weekday, or set_weekday to edit its rules.

    6: hms, set_hms(mapping, "a dict with string keys and integer indices in the namespace range"), del_hms, add_hms(flag, "0 for hours, 1 for minutes, or 2 for seconds.");
    /// Return a copy of the vocabulary for clock units.
    ///
    /// Values are 0 for hours, 1 for minutes and 2 for seconds.
    ///
    /// Keys are stored in lowercase. Mutating the returned container does not change this Configs.
    /// Use add_hms, del_hms, or set_hms to edit its rules.

    7: ampm, set_ampm(mapping, "a dict with string keys and integer indices in the namespace range"), del_ampm, add_ampm(flag, "0 for AM or 1 for PM.");
    /// Return a copy of the vocabulary for AM and PM.
    ///
    /// Values are 0 for AM and 1 for PM.
    ///
    /// Keys are stored in lowercase. Mutating the returned container does not change this Configs.
    /// Use add_ampm, del_ampm, or set_ampm to edit its rules.

    methods {
    /// Create a complete configuration with default rules and ordering flags.
    ///
    /// Parameters
    /// ----------
    /// yearfirst : bool or numpy.bool_, default True
    ///     Prefer a year in the first position of ambiguous numeric dates.
    /// dayfirst : bool or numpy.bool_, default False
    ///     Prefer day before month; together with yearfirst, select Y/D/M.
    ///
    /// Returns
    /// -------
    /// Configs
    ///     A fully initialized, independently editable configuration. Direct
    ///     __new__ calls have the same validation and default rules as Configs().
    ///
    /// Raises
    /// ------
    /// TypeError
    ///     A flag is not a Python/NumPy boolean, or arguments cannot be bound.
    #[new]
    #[pyo3(signature=(yearfirst=None, dayfirst=None), text_signature="(yearfirst=True, dayfirst=False)")]
    fn new(
        #[pyo3(from_py_with = supplied_argument)] yearfirst: Option<&Bound<'_, PyAny>>,
        #[pyo3(from_py_with = supplied_argument)] dayfirst: Option<&Bound<'_, PyAny>>,
    ) -> PyResult<Self> {
        let yearfirst = yearfirst.map_or(Ok(true), |value| ordering_flag(value, "Configs", "yearfirst"))?;
        let dayfirst = dayfirst.map_or(Ok(false), |value| ordering_flag(value, "Configs", "dayfirst"))?;
        Ok(Self {
            owners: defaults().clone(),
            cache: new_display_cache(),
            #[cfg(Py_GIL_DISABLED)]
            editor: Arc::new(AtomicPtr::new(std::ptr::null_mut())),
            yearfirst,
            dayfirst,
            zones: Arc::new(ZoneMap::new()),
        })
    }
    /// Leave the already-constructed configuration unchanged.
    ///
    /// Returns
    /// -------
    /// None
    ///     No fields or token rules are changed. Create another Configs to use
    ///     different ordering flags; use add/del/set/reset methods to edit rules.
    #[pyo3(signature=(*args,**kwargs))]
    fn __init__(
        _slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) {
        let _ = (args, kwargs);
    }
    /// Copy vocabulary and calendar-order flags from dateutil parserinfo.
    ///
    /// Requires optional python-dateutil; install rsTimes[dateutil] and restart Python.
    ///
    /// Parameters
    /// ----------
    /// info : dateutil.parser.parserinfo
    ///     An instance or real subclass supplying the vocabulary and ordering flags.
    ///     Custom parsing methods and internal parserinfo caches are not copied.
    ///
    /// Returns
    /// -------
    /// Configs
    ///     An independent configuration using the imported rules.
    ///
    /// Raises
    /// ------
    /// ImportError
    ///     python-dateutil is not installed; install rsTimes[dateutil] and restart Python.
    /// TypeError
    ///     The source is not a parserinfo instance or a non-None vocabulary table
    ///     has an unsupported outer container, or an ordering flag is not a Python
    ///     bool or NumPy boolean scalar. Integers such as 0 and 1, text and other
    ///     truth-value objects are not accepted. The message identifies the field.
    /// ConfigError
    ///     A token, mapped value or cross-table combination is invalid.
    /// OverflowError
    ///     A numeric configuration value exceeds the supported integer range.
    ///
    /// Notes
    /// -----
    /// JUMP, PERTAIN and UTCZONE accept list, tuple or set; TZOFFSET accepts dict.
    /// MONTHS, WEEKDAYS, HMS and AMPM accept list or tuple. Real subclasses of these
    /// containers are accepted. None leaves that table empty; it does not restore
    /// its default vocabulary. Other outer types, including generators and empty
    /// containers of the wrong type, raise TypeError before iteration.
    ///
    /// Each source table is read once in its established order. A string row is one
    /// complete alias. Existing alias collections, value ranges, case variants and
    /// conflict checks apply. The imported configuration does not depend on later
    /// changes to the source. TZOFFSET values are UTC offsets in seconds.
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
    /// Return a configuration whose later edits do not affect the source.
    fn __copy__(slf: &Bound<'_, Self>) -> PyResult<Self> {
        Ok(read(slf)?.independent())
    }
    /// Return independent token namespaces and record the copy in memo.
    fn __deepcopy__(slf: &Bound<'_, Self>, memo: &Bound<'_, PyDict>) -> PyResult<Py<Self>> {
        let out = read(slf)?.independent();
        let out = Py::new(slf.py(), out)?;
        memo.set_item(slf.as_ptr() as usize, &out)?;
        Ok(out)
    }
    /// Return reconstruction information with an independent versioned snapshot.
    fn __reduce__(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        reduction(slf)
    }
    /// Return reconstruction information for the requested pickle protocol.
    fn __reduce_ex__(slf: &Bound<'_, Self>, protocol: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
        let _ = protocol;
        reduction(slf)
    }
    /// Restore a versioned snapshot after validating every namespace.
    ///
    /// Invalid states leave this configuration unchanged. Legacy state layouts
    /// are rejected. Restored rules do not share the input containers.
    fn __setstate__(slf: &Bound<'_, Self>, state: &Bound<'_, PyAny>) -> PyResult<()> {
        Self::restore_state(slf, state)
    }
    /// Clear all token namespaces and return True.
    ///
    /// The yearfirst and dayfirst flags are preserved. Each cleared namespace becomes
    /// independent of all existing copies.
    fn clear_settings(slf: &Bound<'_, Self>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.clear_settings")?;
        let incoming = empty_owners();
        let cache = new_display_cache();
        let zones = Arc::new(ZoneMap::new());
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
    /// Restore all default token rules and return True.
    ///
    /// The yearfirst and dayfirst flags are preserved. Resetting detaches the token
    /// namespaces from existing shallow copies.
    fn reset_settings(slf: &Bound<'_, Self>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.reset_settings")?;
        let incoming = std::array::from_fn(|i| defaults()[i].clone());
        let cache = new_display_cache();
        let zones = Arc::new(ZoneMap::new());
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

    /// Return the registered time zone names as an independent set.
    ///
    /// Names use exact ZoneInfo keys, such as "Asia/Shanghai". Editing this
    /// returned set does not change the configuration. A restored name may be
    /// unavailable on this machine; restoring warns about those names.
    #[getter]
    fn tzone<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PySet>> {
        let zones = read(slf)?.zones.clone();
        zones::names(slf.py(), &zones)
    }

    /// Register a time zone and return True.
    ///
    /// The name is loaded with ZoneInfo now and reused by parse. Names are case
    /// sensitive. Missing time zone support or data raises an error and leaves
    /// the configuration unchanged.
    fn add_tzone(slf: &Bound<'_, Self>, key: &Bound<'_, PyAny>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.add_tzone")?;
        let result: PyResult<bool> = (|| {
            let zone = zones::load(key, false)?;
            let token = zone.key.chars().map(u32::from).collect();
            let retired = {
                let mut cfg = write(slf)?;
                Arc::make_mut(&mut cfg.zones).insert(token, zone)
            };
            drop(retired);
            Ok(true)
        })();
        result.map_err(|error| edit_error(slf, "Configs.add_tzone", error))
    }

    /// Delete one registered time zone and return whether it existed.
    fn del_tzone(slf: &Bound<'_, Self>, key: &Bound<'_, PyAny>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.del_tzone")?;
        let result: PyResult<bool> = (|| {
            let token = zones::token(key)?;
            let retired = Arc::make_mut(&mut write(slf)?.zones).remove(&token);
            let existed = retired.is_some();
            drop(retired);
            Ok(existed)
        })();
        result.map_err(|error| edit_error(slf, "Configs.del_tzone", error))
    }

    /// Replace all registered time zones and return True.
    ///
    /// Pass a set of exact ZoneInfo names. None or an empty set removes all
    /// registrations. Names are fixed and validated before loading begins.
    /// The complete replacement is committed only after every load succeeds;
    /// an invalid or unavailable name leaves the old configuration unchanged.
    #[pyo3(signature=(keys=None))]
    fn set_tzone(slf: &Bound<'_, Self>, keys: Option<&Bound<'_, PyAny>>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.set_tzone")?;
        let result: PyResult<bool> = (|| {
            let incoming = Arc::new(zones::from_set(keys, false)?);
            let retired = std::mem::replace(&mut write(slf)?.zones, incoming);
            drop(retired);
            Ok(true)
        })();
        result.map_err(|error| edit_error(slf, "Configs.set_tzone", error))
    }

    /// Whether the first value of an ambiguous calendar triple is interpreted as year.
    ///
    /// This read-only flag defaults to True and takes precedence over dayfirst.
    #[getter]
    fn yearfirst(slf: &Bound<'_, Self>) -> PyResult<bool> {
        Ok(read(slf)?.yearfirst)
    }
    /// Whether the first non-year value of an ambiguous calendar triple is interpreted as day.
    ///
    /// This read-only flag defaults to False. When yearfirst is True, it selects Y/D/M.
    #[getter]
    fn dayfirst(slf: &Bound<'_, Self>) -> PyResult<bool> {
        Ok(read(slf)?.dayfirst)
    }

    /// Return the configuration class, calendar-order flags, and namespace sizes.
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

    /// Return the order used to interpret an ambiguous calendar triple.
    ///
    /// The result is "Y/D/M", "Y/M/D", "D/M/Y", or "M/D/Y", according to the
    /// current yearfirst and dayfirst flags.
    fn order_hint<'py>(slf: &Bound<'py, Self>) -> PyResult<&'py Bound<'py, PyString>> {
        let py = slf.py();
        let index = read(slf)?.order_hint_index();
        let hint = crate::python_cache::get_or_prepare(&ORDER_HINT_STRINGS[index], py, || {
            Ok(PyString::new(py, ORDER_HINTS[index]).unbind())
        })?;
        Ok(hint.bind(py))
    }




    /// Add or update a timezone alias and return True.
    ///
    /// :param token: A nonempty str, normalized to lowercase; real str subclasses use their stored text.
    /// :param hours: Signed hour component of the UTC offset; defaults to 0.
    /// :param minutes: Signed minute component; defaults to 0.
    /// :param seconds: Signed second component; defaults to 0.
    /// Numeric components must be integers; floats and explicit None are not accepted. Use minutes=30 for a half hour.
    /// The total offset is hours * 3600 + minutes * 60 + seconds and must be within
    /// -86399 through 86399 seconds. Offsets outside this range raise
    /// ConfigError. Integers too large to convert raise OverflowError.
    /// The alias is recognized in lowercase, uppercase, and titlecase.
    /// Conflicts between recognized case forms are rejected; overlap with jump is allowed.
    /// Changes affect this configuration only; copied configurations remain independent.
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
    owners: &mut [rstimes_core::parser::rules::Namespace; 8],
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

    let incoming =
        prepare_table(&value, index).map_err(|error| source_error(info.py(), name, error))?;
    let entries = if index < 3 {
        edit::set_entries(&incoming)?
    } else {
        edit::dict_entries(incoming.cast::<PyDict>()?)
    };
    edit::import_namespace(info.py(), owners, index, entries).map_err(|error| {
        error_context::argument(info.py(), error, "", &format!("info.{name}"), &value)
    })?;
    Ok(())
}

fn prepare_table<'py>(value: &Bound<'py, PyAny>, index: usize) -> PyResult<Bound<'py, PyAny>> {
    let py = value.py();
    if index < 3 {
        let output = PySet::empty(py)?;
        for token in value.try_iter()? {
            output.add(stored_word(token?)?)?;
        }
        return Ok(output.into_any());
    }

    let output = PyDict::new(py);
    if index == 3 {
        // dict(source) keeps the source subclass's real mapping protocol.
        let copy = py
            .get_type::<PyDict>()
            .call1((value,))?
            .cast_into::<PyDict>()?;
        for (token, number) in copy.iter() {
            output.set_item(stored_word(token)?, number)?;
        }
    } else {
        let offset = usize::from(index == 4);
        for (row_index, row) in value.try_iter()?.enumerate() {
            let row = row?;
            let number = row_index + offset;
            if row.is_instance_of::<PyString>() {
                output.set_item(stored_word(row)?, number)?;
            } else {
                for token in row.try_iter()? {
                    output.set_item(stored_word(token?)?, number)?;
                }
            }
        }
    }
    Ok(output.into_any())
}

fn stored_word(token: Bound<'_, PyAny>) -> PyResult<Bound<'_, PyAny>> {
    if token.is_instance_of::<PyString>() && !token.is_exact_instance_of::<PyString>() {
        token
            .py()
            .get_type::<PyString>()
            .getattr("__str__")?
            .call1((&token,))
    } else {
        Ok(token)
    }
}
