//! Python methods for reading and editing parser configurations.

use super::ZoneMap;
use super::edit::{
    add, c_int, display, edit_error, remove, replace, tz_seconds, validate_token_type,
};
use super::state::reduction;
use super::{
    Configs, ORDER_HINT_STRINGS, ORDER_HINTS, edit, empty_owners, new_display_cache, read, write,
    zones,
};
use pyo3::prelude::*;
use pyo3::types::{PyDict, PySet, PyString, PyTuple};
use rstimes_core::parser::rules::defaults;
use std::sync::Arc;
#[cfg(Py_GIL_DISABLED)]
use std::sync::atomic::AtomicPtr;

#[pymethods]
impl Configs {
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
    #[pyo3(signature=(*args,**kwargs), text_signature="(yearfirst=True, dayfirst=False)")]
    fn new(args: &Bound<'_, PyTuple>, kwargs: Option<&Bound<'_, PyDict>>) -> PyResult<Self> {
        const NAMES: [&str; 2] = ["yearfirst", "dayfirst"];
        if args.len() > 2 {
            return Err(crate::error_context::type_error(format!(
                "Configs() takes at most 2 positional arguments ({} given)",
                args.len()
            )));
        }
        let mut values: [Option<Bound<'_, PyAny>>; 2] = [None, None];
        for (i, value) in args.iter().enumerate() {
            values[i] = Some(value);
        }
        if let Some(kwargs) = kwargs {
            for (key, value) in kwargs {
                let text = key.cast::<PyString>()?;
                let name = text.to_str().map_err(|error| {
                    if error.is_instance_of::<pyo3::exceptions::PyUnicodeEncodeError>(args.py()) {
                        crate::error_context::type_error(
                            "Configs() received an unknown keyword; use yearfirst or dayfirst",
                        )
                    } else {
                        error
                    }
                })?;
                let i = match name {
                    "yearfirst" => 0,
                    "dayfirst" => 1,
                    _ => {
                        return Err(crate::error_context::type_error(
                            "Configs() received an unknown keyword; use yearfirst or dayfirst",
                        ));
                    }
                };
                if values[i].is_some() {
                    return Err(crate::error_context::type_error(format!(
                        "Configs() got multiple values for argument '{}'",
                        NAMES[i]
                    )));
                }
                values[i] = Some(value);
            }
        }
        let flag = |i: usize, default| {
            values[i].as_ref().map_or(Ok(default), |value| {
                crate::numeric::boolean(value).map_err(|error| {
                    crate::error_context::argument(args.py(), error, "Configs", NAMES[i], value)
                })
            })
        };
        let yearfirst = flag(0, true)?;
        let dayfirst = flag(1, false)?;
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

    /// Replace the jump namespace and return True on success.
    ///
    /// :param tokens: A set[str], or None to restore its default rules.
    ///     An empty set removes all rules in this namespace.
    /// Tokens must be strings.
    /// Tokens are normalized to lowercase and recognized in lowercase, uppercase, and titlecase.
    /// Cross-namespace conflicts are rejected, except that jump tokens may overlap any namespace.
    /// If validation fails, this namespace retains its previous rules.
    /// Copied configurations remain unchanged by a successful replacement.
    #[pyo3(signature=(tokens=None))]
    fn set_jump(slf: &Bound<'_, Self>, tokens: Option<&Bound<'_, PyAny>>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.set_jump")?;
        let result: PyResult<bool> = replace(slf, 0, tokens);
        result.map_err(|error| edit_error(slf, "Configs.set_jump", error))
    }
    /// Replace the pertain namespace and return True on success.
    ///
    /// :param tokens: A set[str], or None to restore its default rules.
    ///     An empty set removes all rules in this namespace.
    /// Tokens must be strings.
    /// Tokens are normalized to lowercase and recognized in lowercase, uppercase, and titlecase.
    /// Cross-namespace conflicts are rejected, except that jump tokens may overlap any namespace.
    /// If validation fails, this namespace retains its previous rules.
    /// Copied configurations remain unchanged by a successful replacement.
    #[pyo3(signature=(tokens=None))]
    fn set_pertain(slf: &Bound<'_, Self>, tokens: Option<&Bound<'_, PyAny>>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.set_pertain")?;
        let result: PyResult<bool> = replace(slf, 1, tokens);
        result.map_err(|error| edit_error(slf, "Configs.set_pertain", error))
    }
    /// Replace the utc namespace and return True on success.
    ///
    /// :param tokens: A set[str], or None to restore its default rules.
    ///     An empty set removes all rules in this namespace.
    /// Tokens must be strings.
    /// Tokens are normalized to lowercase and recognized in lowercase, uppercase, and titlecase.
    /// Cross-namespace conflicts are rejected, except that jump tokens may overlap any namespace.
    /// If validation fails, this namespace retains its previous rules.
    /// Copied configurations remain unchanged by a successful replacement.
    #[pyo3(signature=(tokens=None))]
    fn set_utc(slf: &Bound<'_, Self>, tokens: Option<&Bound<'_, PyAny>>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.set_utc")?;
        let result: PyResult<bool> = replace(slf, 2, tokens);
        result.map_err(|error| edit_error(slf, "Configs.set_utc", error))
    }
    /// Replace the tzoffset namespace and return True on success.
    ///
    /// :param mapping: A dict with string keys and integer-index values, or None to restore defaults.
    ///     An empty dict removes all rules in this namespace.
    /// Values may be Python/NumPy integers or valid __index__ objects within the namespace range.
    /// Python and NumPy booleans, floats, numeric text and __int__-only objects are rejected.
    /// Tokens are normalized to lowercase and recognized in lowercase, uppercase, and titlecase.
    /// Cross-namespace conflicts are rejected, except that jump tokens may overlap any namespace.
    /// If validation fails, this namespace retains its previous rules.
    /// Copied configurations remain unchanged by a successful replacement.
    #[pyo3(signature=(mapping=None))]
    fn set_tzoffset(slf: &Bound<'_, Self>, mapping: Option<&Bound<'_, PyAny>>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.set_tzoffset")?;
        let result: PyResult<bool> = replace(slf, 3, mapping);
        result.map_err(|error| edit_error(slf, "Configs.set_tzoffset", error))
    }
    /// Replace the month namespace and return True on success.
    ///
    /// :param mapping: A dict with string keys and integer-index values, or None to restore defaults.
    ///     An empty dict removes all rules in this namespace.
    /// Values may be Python/NumPy integers or valid __index__ objects within the namespace range.
    /// Python and NumPy booleans, floats, numeric text and __int__-only objects are rejected.
    /// Tokens are normalized to lowercase and recognized in lowercase, uppercase, and titlecase.
    /// Cross-namespace conflicts are rejected, except that jump tokens may overlap any namespace.
    /// If validation fails, this namespace retains its previous rules.
    /// Copied configurations remain unchanged by a successful replacement.
    #[pyo3(signature=(mapping=None))]
    fn set_month(slf: &Bound<'_, Self>, mapping: Option<&Bound<'_, PyAny>>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.set_month")?;
        let result: PyResult<bool> = replace(slf, 4, mapping);
        result.map_err(|error| edit_error(slf, "Configs.set_month", error))
    }
    /// Replace the weekday namespace and return True on success.
    ///
    /// :param mapping: A dict with string keys and integer-index values, or None to restore defaults.
    ///     An empty dict removes all rules in this namespace.
    /// Values may be Python/NumPy integers or valid __index__ objects within the namespace range.
    /// Python and NumPy booleans, floats, numeric text and __int__-only objects are rejected.
    /// Tokens are normalized to lowercase and recognized in lowercase, uppercase, and titlecase.
    /// Cross-namespace conflicts are rejected, except that jump tokens may overlap any namespace.
    /// If validation fails, this namespace retains its previous rules.
    /// Copied configurations remain unchanged by a successful replacement.
    #[pyo3(signature=(mapping=None))]
    fn set_weekday(slf: &Bound<'_, Self>, mapping: Option<&Bound<'_, PyAny>>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.set_weekday")?;
        let result: PyResult<bool> = replace(slf, 5, mapping);
        result.map_err(|error| edit_error(slf, "Configs.set_weekday", error))
    }
    /// Replace the hms namespace and return True on success.
    ///
    /// :param mapping: A dict with string keys and integer-index values, or None to restore defaults.
    ///     An empty dict removes all rules in this namespace.
    /// Values may be Python/NumPy integers or valid __index__ objects within the namespace range.
    /// Python and NumPy booleans, floats, numeric text and __int__-only objects are rejected.
    /// Tokens are normalized to lowercase and recognized in lowercase, uppercase, and titlecase.
    /// Cross-namespace conflicts are rejected, except that jump tokens may overlap any namespace.
    /// If validation fails, this namespace retains its previous rules.
    /// Copied configurations remain unchanged by a successful replacement.
    #[pyo3(signature=(mapping=None))]
    fn set_hms(slf: &Bound<'_, Self>, mapping: Option<&Bound<'_, PyAny>>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.set_hms")?;
        let result: PyResult<bool> = replace(slf, 6, mapping);
        result.map_err(|error| edit_error(slf, "Configs.set_hms", error))
    }
    /// Replace the ampm namespace and return True on success.
    ///
    /// :param mapping: A dict with string keys and integer-index values, or None to restore defaults.
    ///     An empty dict removes all rules in this namespace.
    /// Values may be Python/NumPy integers or valid __index__ objects within the namespace range.
    /// Python and NumPy booleans, floats, numeric text and __int__-only objects are rejected.
    /// Tokens are normalized to lowercase and recognized in lowercase, uppercase, and titlecase.
    /// Cross-namespace conflicts are rejected, except that jump tokens may overlap any namespace.
    /// If validation fails, this namespace retains its previous rules.
    /// Copied configurations remain unchanged by a successful replacement.
    #[pyo3(signature=(mapping=None))]
    fn set_ampm(slf: &Bound<'_, Self>, mapping: Option<&Bound<'_, PyAny>>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.set_ampm")?;
        let result: PyResult<bool> = replace(slf, 7, mapping);
        result.map_err(|error| edit_error(slf, "Configs.set_ampm", error))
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

    /// Return an independent set of tokens the parser may skip.
    ///
    /// Keys are stored in lowercase. Mutating the returned container does not change this Configs.
    /// Use add_jump, del_jump, or set_jump to edit its rules.
    #[getter]
    fn jump<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        display(slf, 0)
    }
    /// Add or update a jump token and return True.
    ///
    /// :param token: A nonempty str, normalized to lowercase; real str subclasses use their stored text.
    ///
    /// The token is recognized in lowercase, uppercase, and titlecase.
    /// Jump tokens may overlap any other namespace.
    ///
    /// Changes affect this configuration only; copied configurations remain independent.
    fn add_jump(slf: &Bound<'_, Self>, token: &Bound<'_, PyAny>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.add_jump")?;
        let result: PyResult<bool> = add(slf, 0, token, 1);
        result.map_err(|error| edit_error(slf, "Configs.add_jump", error))
    }
    /// Remove a jump token and return whether it existed.
    ///
    /// :param token: A nonempty str; removal is case-insensitive. Real str subclasses use their stored text.
    /// :returns: True if the token was removed, or False if it was absent.
    /// The removal affects this configuration only.
    fn del_jump(slf: &Bound<'_, Self>, token: &Bound<'_, PyAny>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.del_jump")?;
        let result: PyResult<bool> = remove(slf, 0, token);
        result.map_err(|error| edit_error(slf, "Configs.del_jump", error))
    }

    /// Return an independent set of relationship tokens such as "of".
    ///
    /// Keys are stored in lowercase. Mutating the returned container does not change this Configs.
    /// Use add_pertain, del_pertain, or set_pertain to edit its rules.
    #[getter]
    fn pertain<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        display(slf, 1)
    }
    /// Add or update a pertain token and return True.
    ///
    /// :param token: A nonempty str, normalized to lowercase; real str subclasses use their stored text.
    ///
    /// The token is recognized in lowercase, uppercase, and titlecase.
    /// Conflicts between recognized case forms are rejected; overlap with jump is allowed.
    ///
    /// Changes affect this configuration only; copied configurations remain independent.
    fn add_pertain(slf: &Bound<'_, Self>, token: &Bound<'_, PyAny>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.add_pertain")?;
        let result: PyResult<bool> = add(slf, 1, token, 1);
        result.map_err(|error| edit_error(slf, "Configs.add_pertain", error))
    }
    /// Remove a pertain token and return whether it existed.
    ///
    /// :param token: A nonempty str; removal is case-insensitive. Real str subclasses use their stored text.
    /// :returns: True if the token was removed, or False if it was absent.
    /// The removal affects this configuration only.
    fn del_pertain(slf: &Bound<'_, Self>, token: &Bound<'_, PyAny>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.del_pertain")?;
        let result: PyResult<bool> = remove(slf, 1, token);
        result.map_err(|error| edit_error(slf, "Configs.del_pertain", error))
    }

    /// Return an independent set of tokens denoting UTC.
    ///
    /// Keys are stored in lowercase. Mutating the returned container does not change this Configs.
    /// Use add_utc, del_utc, or set_utc to edit its rules.
    #[getter]
    fn utc<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        display(slf, 2)
    }
    /// Add or update a utc token and return True.
    ///
    /// :param token: A nonempty str, normalized to lowercase; real str subclasses use their stored text.
    ///
    /// The token is recognized in lowercase, uppercase, and titlecase.
    /// Conflicts between recognized case forms are rejected; overlap with jump is allowed.
    ///
    /// Changes affect this configuration only; copied configurations remain independent.
    fn add_utc(slf: &Bound<'_, Self>, token: &Bound<'_, PyAny>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.add_utc")?;
        let result: PyResult<bool> = add(slf, 2, token, 1);
        result.map_err(|error| edit_error(slf, "Configs.add_utc", error))
    }
    /// Remove a utc token and return whether it existed.
    ///
    /// :param token: A nonempty str; removal is case-insensitive. Real str subclasses use their stored text.
    /// :returns: True if the token was removed, or False if it was absent.
    /// The removal affects this configuration only.
    fn del_utc(slf: &Bound<'_, Self>, token: &Bound<'_, PyAny>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.del_utc")?;
        let result: PyResult<bool> = remove(slf, 2, token);
        result.map_err(|error| edit_error(slf, "Configs.del_utc", error))
    }

    /// Return an independent map from lowercase timezone aliases to seconds.
    /// Changes to this copy do not alter the configuration.
    #[getter]
    fn tzoffset<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        display(slf, 3)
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
    #[pyo3(signature=(token,*args,**kwargs),text_signature="(self, token, hours=0, minutes=0, seconds=0)")]
    fn add_tzoffset(
        slf: &Bound<'_, Self>,
        token: &Bound<'_, PyAny>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.add_tzoffset")?;
        let result: PyResult<bool> = (|| {
            validate_token_type(token)?;
            if args.len() > 3 {
                return Err(crate::error_context::type_error(format!(
                    "add_tzoffset() takes at most 4 positional arguments ({} given)",
                    args.len() + 1
                )));
            }
            let mut values = [0_i32; 3];
            let names = ["hours", "minutes", "seconds"];
            // Retain every keyword reference before any numeric callback,
            // including callbacks in earlier positional arguments.
            let keywords: Vec<_> = kwargs.map(|kw| kw.iter().collect()).unwrap_or_default();
            for (i, value) in args.iter().enumerate() {
                values[i] = c_int(&value).map_err(|error| {
                    crate::error_context::argument(
                        slf.py(),
                        error,
                        "Configs.add_tzoffset",
                        names[i],
                        &value,
                    )
                })?;
            }
            {
                for (key, value) in keywords {
                    let name = key.extract::<String>()?;
                    let Some(i) = names.iter().position(|n| *n == name) else {
                        return Err(crate::error_context::type_error(format!(
                            "add_tzoffset() got an unexpected keyword argument '{name}'"
                        )));
                    };
                    if i < args.len() {
                        return Err(crate::error_context::type_error(format!(
                            "add_tzoffset() got multiple values for argument '{name}'"
                        )));
                    }
                    values[i] = c_int(&value).map_err(|error| {
                        crate::error_context::argument(
                            slf.py(),
                            error,
                            "Configs.add_tzoffset",
                            names[i],
                            &value,
                        )
                    })?;
                }
            }
            add(slf, 3, token, tz_seconds(values[0], values[1], values[2]))
        })();
        result.map_err(|error| edit_error(slf, "Configs.add_tzoffset", error))
    }

    /// Remove a tzoffset token and return whether it existed.
    ///
    /// :param token: A nonempty str; removal is case-insensitive. Real str subclasses use their stored text.
    /// :returns: True if the token was removed, or False if it was absent.
    /// The removal affects this configuration only.
    fn del_tzoffset(slf: &Bound<'_, Self>, token: &Bound<'_, PyAny>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.del_tzoffset")?;
        let result: PyResult<bool> = remove(slf, 3, token);
        result.map_err(|error| edit_error(slf, "Configs.del_tzoffset", error))
    }

    /// Return an independent dict of month aliases and numbers from 1 through 12.
    ///
    /// Keys are stored in lowercase. Mutating the returned container does not change this Configs.
    /// Use add_month, del_month, or set_month to edit its rules.
    #[getter(month)]
    fn month_property<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        display(slf, 4)
    }
    /// Add or update a month token and return True.
    ///
    /// :param token: A nonempty str, normalized to lowercase; real str subclasses use their stored text.
    /// :param month: Month number from 1 (January) through 12 (December).
    /// The token is recognized in lowercase, uppercase, and titlecase.
    /// Conflicts between recognized case forms are rejected; overlap with jump is allowed.
    /// Numeric arguments must be integers; floats and out-of-range values are rejected.
    /// Changes affect this configuration only; copied configurations remain independent.
    fn add_month(
        slf: &Bound<'_, Self>,
        token: &Bound<'_, PyAny>,
        month: &Bound<'_, PyAny>,
    ) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.add_month")?;
        let result: PyResult<bool> = (|| {
            validate_token_type(token)?;
            let month = c_int(month).map_err(|error| {
                crate::error_context::argument(slf.py(), error, "Configs.add_month", "month", month)
            })?;
            add(slf, 4, token, i64::from(month))
        })();
        result.map_err(|error| edit_error(slf, "Configs.add_month", error))
    }
    /// Remove a month token and return whether it existed.
    ///
    /// :param token: A nonempty str; removal is case-insensitive. Real str subclasses use their stored text.
    /// :returns: True if the token was removed, or False if it was absent.
    /// The removal affects this configuration only.
    fn del_month(slf: &Bound<'_, Self>, token: &Bound<'_, PyAny>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.del_month")?;
        let result: PyResult<bool> = remove(slf, 4, token);
        result.map_err(|error| edit_error(slf, "Configs.del_month", error))
    }

    /// Return an independent dict of weekday aliases and numbers from 0 (Monday) through 6 (Sunday).
    ///
    /// Keys are stored in lowercase. Mutating the returned container does not change this Configs.
    /// Use add_weekday, del_weekday, or set_weekday to edit its rules.
    #[getter(weekday)]
    fn weekday_property<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        display(slf, 5)
    }
    /// Add or update a weekday token and return True.
    ///
    /// :param token: A nonempty str, normalized to lowercase; real str subclasses use their stored text.
    /// :param weekday: Weekday number from 0 (Monday) through 6 (Sunday).
    /// The token is recognized in lowercase, uppercase, and titlecase.
    /// Conflicts between recognized case forms are rejected; overlap with jump is allowed.
    /// Numeric arguments must be integers; floats and out-of-range values are rejected.
    /// Changes affect this configuration only; copied configurations remain independent.
    fn add_weekday(
        slf: &Bound<'_, Self>,
        token: &Bound<'_, PyAny>,
        weekday: &Bound<'_, PyAny>,
    ) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.add_weekday")?;
        let result: PyResult<bool> = (|| {
            validate_token_type(token)?;
            let weekday = c_int(weekday).map_err(|error| {
                crate::error_context::argument(
                    slf.py(),
                    error,
                    "Configs.add_weekday",
                    "weekday",
                    weekday,
                )
            })?;
            add(slf, 5, token, i64::from(weekday))
        })();
        result.map_err(|error| edit_error(slf, "Configs.add_weekday", error))
    }
    /// Remove a weekday token and return whether it existed.
    ///
    /// :param token: A nonempty str; removal is case-insensitive. Real str subclasses use their stored text.
    /// :returns: True if the token was removed, or False if it was absent.
    /// The removal affects this configuration only.
    fn del_weekday(slf: &Bound<'_, Self>, token: &Bound<'_, PyAny>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.del_weekday")?;
        let result: PyResult<bool> = remove(slf, 5, token);
        result.map_err(|error| edit_error(slf, "Configs.del_weekday", error))
    }

    /// Return a copy of the vocabulary for clock units.
    ///
    /// Values are 0 for hours, 1 for minutes and 2 for seconds.
    ///
    /// Keys are stored in lowercase. Mutating the returned container does not change this Configs.
    /// Use add_hms, del_hms, or set_hms to edit its rules.
    #[getter(hms)]
    fn hms_property<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        display(slf, 6)
    }
    /// Add or update a hms token and return True.
    ///
    /// :param token: A nonempty str, normalized to lowercase; real str subclasses use their stored text.
    /// :param flag: 0 for hours, 1 for minutes, or 2 for seconds.
    /// The token is recognized in lowercase, uppercase, and titlecase.
    /// Conflicts between recognized case forms are rejected; overlap with jump is allowed.
    /// Numeric arguments must be integers; floats and out-of-range values are rejected.
    /// Changes affect this configuration only; copied configurations remain independent.
    fn add_hms(
        slf: &Bound<'_, Self>,
        token: &Bound<'_, PyAny>,
        flag: &Bound<'_, PyAny>,
    ) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.add_hms")?;
        let result: PyResult<bool> = (|| {
            validate_token_type(token)?;
            let flag = c_int(flag)?;
            add(slf, 6, token, i64::from(flag))
        })();
        result.map_err(|error| edit_error(slf, "Configs.add_hms", error))
    }
    /// Remove a hms token and return whether it existed.
    ///
    /// :param token: A nonempty str; removal is case-insensitive. Real str subclasses use their stored text.
    /// :returns: True if the token was removed, or False if it was absent.
    /// The removal affects this configuration only.
    fn del_hms(slf: &Bound<'_, Self>, token: &Bound<'_, PyAny>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.del_hms")?;
        let result: PyResult<bool> = remove(slf, 6, token);
        result.map_err(|error| edit_error(slf, "Configs.del_hms", error))
    }

    /// Return a copy of the vocabulary for AM and PM.
    ///
    /// Values are 0 for AM and 1 for PM.
    ///
    /// Keys are stored in lowercase. Mutating the returned container does not change this Configs.
    /// Use add_ampm, del_ampm, or set_ampm to edit its rules.
    #[getter(ampm)]
    fn ampm_property<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        display(slf, 7)
    }
    /// Add or update a ampm token and return True.
    ///
    /// :param token: A nonempty str, normalized to lowercase; real str subclasses use their stored text.
    /// :param flag: 0 for AM or 1 for PM.
    /// The token is recognized in lowercase, uppercase, and titlecase.
    /// Conflicts between recognized case forms are rejected; overlap with jump is allowed.
    /// Numeric arguments must be integers; floats and out-of-range values are rejected.
    /// Changes affect this configuration only; copied configurations remain independent.
    fn add_ampm(
        slf: &Bound<'_, Self>,
        token: &Bound<'_, PyAny>,
        flag: &Bound<'_, PyAny>,
    ) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.add_ampm")?;
        let result: PyResult<bool> = (|| {
            validate_token_type(token)?;
            let flag = c_int(flag)?;
            add(slf, 7, token, i64::from(flag))
        })();
        result.map_err(|error| edit_error(slf, "Configs.add_ampm", error))
    }
    /// Remove a ampm token and return whether it existed.
    ///
    /// :param token: A nonempty str; removal is case-insensitive. Real str subclasses use their stored text.
    /// :returns: True if the token was removed, or False if it was absent.
    /// The removal affects this configuration only.
    fn del_ampm(slf: &Bound<'_, Self>, token: &Bound<'_, PyAny>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.del_ampm")?;
        let result: PyResult<bool> = remove(slf, 7, token);
        result.map_err(|error| edit_error(slf, "Configs.del_ampm", error))
    }
}
