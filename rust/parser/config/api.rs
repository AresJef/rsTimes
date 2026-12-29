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
            $index:literal: $name:ident, $set:ident($table:ident), $del:ident
            $(, $add:ident $(($code:ident))?)?;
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

                #[doc = concat!("Replace the ", stringify!($name), " table and return True.")]
                #[pyo3(signature=($table=None))]
                fn $set(slf: &Bound<'_, Self>, $table: Option<&Bound<'_, PyAny>>) -> PyResult<bool> {
                    const ENTRY: &str = concat!("Configs.", stringify!($set));
                    let _edit = edit(slf, ENTRY)?;
                    replace(slf, $index, $table).map_err(|error| edit_error(slf, ENTRY, error))
                }

                #[doc = concat!("Remove a ", stringify!($name), " token and return whether it was present.")]
                fn $del(slf: &Bound<'_, Self>, token: &Bound<'_, PyAny>) -> PyResult<bool> {
                    const ENTRY: &str = concat!("Configs.", stringify!($del));
                    let _edit = edit(slf, ENTRY)?;
                    remove(slf, $index, token).map_err(|error| edit_error(slf, ENTRY, error))
                }

                $(
                    #[doc = concat!("Add or update a ", stringify!($name), " token and return True.")]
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
    0: jump, set_jump(tokens), del_jump, add_jump;
    /// Independent copy of lowercase tokens the parser skips during tokenization.
    1: pertain, set_pertain(tokens), del_pertain, add_pertain;
    /// Independent copy of lowercase relationship words such as "of".
    2: utc, set_utc(tokens), del_utc, add_utc;
    /// Independent copy of lowercase tokens recognized as UTC (zero offset).
    3: tzoffset, set_tzoffset(mapping), del_tzoffset;
    /// Independent copy mapping lowercase timezone aliases to fixed UTC offsets in seconds.
    4: month, set_month(mapping), del_month, add_month(month);
    /// Independent copy mapping lowercase month aliases to month numbers (1..12).

    5: weekday, set_weekday(mapping), del_weekday, add_weekday(weekday);
    /// Independent copy mapping lowercase weekday aliases to numbers (0=Monday..6=Sunday).

    6: hms, set_hms(mapping), del_hms, add_hms(flag);
    /// Independent copy mapping lowercase clock-unit aliases to codes (0=h, 1=m, 2=s).

    7: ampm, set_ampm(mapping), del_ampm, add_ampm(flag);
    /// Independent copy mapping lowercase AM/PM aliases to codes (0=AM, 1=PM).

    methods {
    /// Allocate and initialize a Configs instance with default multilingual rules.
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
    #[pyo3(signature=(*args,**kwargs))]
    fn __init__(
        _slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) {
        let _ = (args, kwargs);
    }
    /// Build a Configs from a dateutil.parser.parserinfo instance.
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
                error.set_cause(py, None);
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
    fn __copy__(slf: &Bound<'_, Self>) -> PyResult<Self> {
        Ok(read(slf)?.independent())
    }
    /// Return an independent copy of this configuration and register it in memo.
    fn __deepcopy__(slf: &Bound<'_, Self>, memo: &Bound<'_, PyDict>) -> PyResult<Py<Self>> {
        let out = read(slf)?.independent();
        let out = Py::new(slf.py(), out)?;
        memo.set_item(slf.as_ptr() as usize, &out)?;
        Ok(out)
    }
    /// Return the pickle reconstruction recipe for this configuration.
    fn __reduce__(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        reduction(slf)
    }
    /// Return the pickle reconstruction recipe for the requested protocol.
    fn __reduce_ex__(slf: &Bound<'_, Self>, protocol: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
        let _ = protocol;
        reduction(slf)
    }
    /// Restore a validated configuration snapshot and rebuild its lookup tables.
    fn __setstate__(slf: &Bound<'_, Self>, state: &Bound<'_, PyAny>) -> PyResult<()> {
        Self::restore_state(slf, state)
    }
    /// Clear all word tables and registered timezones while keeping date-order flags.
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
    #[getter]
    fn tzone<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PySet>> {
        let zones = read(slf)?.zones.clone();
        zones::names(slf.py(), zones.as_deref())
    }

    /// Register a case-sensitive IANA ZoneInfo key and return True.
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
    #[getter]
    fn yearfirst(slf: &Bound<'_, Self>) -> PyResult<bool> {
        Ok(read(slf)?.yearfirst)
    }
    /// Whether ambiguous numeric dates prefer day before month (read-only).
    #[getter]
    fn dayfirst(slf: &Bound<'_, Self>) -> PyResult<bool> {
        Ok(read(slf)?.dayfirst)
    }

    /// Return a summary of the date-order flags and vocabulary table sizes.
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
    fn order_hint<'py>(slf: &Bound<'py, Self>) -> PyResult<&'py Bound<'py, PyString>> {
        let py = slf.py();
        let index = read(slf)?.order_hint_index();
        let hint = crate::python_cache::get_or_prepare(&ORDER_HINT_STRINGS[index], py, || {
            Ok(PyString::new(py, ORDER_HINTS[index]).unbind())
        })?;
        Ok(hint.bind(py))
    }




    /// Add or update a fixed-offset timezone alias and return True.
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
        .map_err(error_context::external)
        .map_err(|error| source_error(info.py(), name, error))
}

fn source_error(py: Python<'_>, name: &str, error: PyErr) -> PyErr {
    error_context::location(py, error, "", &format!("reading info.{name}"))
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
        prepare_table(&value, index, name).map_err(|error| source_error(info.py(), name, error))?;
    edit::import_namespace(info.py(), owners, index, entries).map_err(|error| {
        error_context::argument(info.py(), error, "", &format!("info.{name}"), &value)
    })
}

/// Collect an entire source table before normalization or numeric callbacks.
/// Replacing an exact spelling preserves its original position among aliases.
fn prepare_table(
    value: &Bound<'_, PyAny>,
    index: usize,
    name: &str,
) -> PyResult<edit::NamespaceEntries> {
    let py = value.py();
    let reading = |error, row| {
        error_context::item(
            py,
            error_context::external(error),
            "",
            &format!("info.{name}"),
            row,
            None,
            true,
        )
    };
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
            word.hash().map_err(error_context::external)?;
        }
        entries.push((token, number));
        Ok(())
    };
    if index < 3 {
        for (row, token) in value
            .try_iter()
            .map_err(error_context::external)?
            .enumerate()
        {
            collect(token.map_err(|error| reading(error, row))?.unbind(), None)?;
        }
    } else if index == 3 {
        let copy;
        let mapping = if let Ok(mapping) = value.cast_exact::<PyDict>() {
            mapping
        } else {
            copy = py
                .get_type::<PyDict>()
                .call1((value,))
                .map_err(error_context::external)?
                .cast_into::<PyDict>()?;
            &copy
        };
        for (token, number) in edit::dict_entries(mapping) {
            collect(token, number)?;
        }
    } else {
        let offset = usize::from(index == 4);
        for (row_index, row) in value
            .try_iter()
            .map_err(error_context::external)?
            .enumerate()
        {
            let row = row.map_err(|error| reading(error, row_index))?;
            let number = (row_index + offset).into_pyobject(py)?.into_any();
            if row.is_instance_of::<PyString>() {
                collect(row.unbind(), Some(number.unbind()))?;
            } else {
                for (column, token) in row
                    .try_iter()
                    .map_err(|error| reading(error, row_index))?
                    .enumerate()
                {
                    collect(
                        token
                            .map_err(|error| {
                                error_context::item(
                                    py,
                                    error_context::external(error),
                                    "",
                                    &format!("info.{name}[{row_index}]"),
                                    column,
                                    None,
                                    true,
                                )
                            })?
                            .unbind(),
                        Some(number.clone().unbind()),
                    )?;
                }
            }
        }
    }
    Ok(entries)
}
