//! Independent Gregorian names and native system timezone discovery.
//! CLDR is compiled data; neither service imports date classes from this library.

use crate::parser::text::TextView;
use cldr::ENGLISH as ENGLISH_GROUP;
pub(crate) use cldr::native_name;
use pyo3::ffi;
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyDateAccess, PyDateTime, PyInt, PyString, PyTuple, PyType, PyTzInfo};
use rstimes_core::format::localization as cldr;
use rstimes_core::zone::key::{MAX_KEY_BYTES, is_valid_lookup_key};
use rstimes_core::zone::{etc_gmt, local};
static PYTZ_TYPES: PyOnceLock<Vec<Py<PyType>>> = PyOnceLock::new();
// Only compiled CLDR groups can occupy a slot; arbitrary locale text is never retained.
static GROUP_NAMES: [PyOnceLock<[Py<PyString>; 19]>; cldr::GROUP_COUNT] =
    [const { PyOnceLock::new() }; cldr::GROUP_COUNT];

#[pyfunction]
fn _valid_timezone_key(key: &Bound<'_, PyString>) -> bool {
    let view = TextView::new(key);
    if view.len() == 0 || view.len() > MAX_KEY_BYTES {
        return false;
    }
    match view.as_ascii_str() {
        Some(text) => is_valid_lookup_key(text),
        None => key.to_str().is_ok_and(is_valid_lookup_key),
    }
}

#[pyfunction]
fn _is_tzdata_directory_error(
    py: Python<'_>,
    error: &Bound<'_, PyAny>,
    key: &Bound<'_, PyString>,
) -> bool {
    key.to_str()
        .is_ok_and(|key| is_tzdata_directory_error(py, error, key))
}

// CPython gh-85702 added is_dir() to zoneinfo._common.load_tzdata in 3.14.
// Remove this compatibility probe when support for CPython 3.13 ends.
#[cfg(Py_3_14)]
pub(crate) fn is_tzdata_directory_error(_: Python<'_>, _: &Bound<'_, PyAny>, _: &str) -> bool {
    false
}

#[cfg(not(Py_3_14))]
pub(crate) fn is_tzdata_directory_error(
    py: Python<'_>,
    error: &Bound<'_, PyAny>,
    key: &str,
) -> bool {
    use pyo3::exceptions::{PyIsADirectoryError, PyPermissionError};
    use std::path::Path;

    if !is_valid_lookup_key(key)
        || !(error.is_instance_of::<PyIsADirectoryError>()
            || cfg!(windows) && error.is_instance_of::<PyPermissionError>())
    {
        return false;
    }
    let Ok(filename) = error
        .getattr("filename")
        .and_then(|v| v.extract::<String>())
    else {
        return false;
    };
    let path = Path::new(&filename);
    if filename.is_empty() || !path.is_dir() {
        return false;
    }
    let Ok(actual) = path.canonicalize() else {
        return false;
    };
    let Some(module) = crate::interop::loaded_module(py, pyo3::intern!(py, "tzdata.zoneinfo"))
    else {
        return false;
    };
    let Ok(Some(roots)) = module.dict().get_item("__path__") else {
        return false;
    };
    let Ok(paths) = roots.try_iter() else {
        return false;
    };
    for root in paths {
        let Ok(root) = root.and_then(|v| v.extract::<String>()) else {
            return false;
        };
        if root.is_empty() {
            return false;
        }
        let mut expected = std::path::PathBuf::from(root);
        expected.extend(key.split('/'));
        if expected.is_dir() && expected.canonicalize().is_ok_and(|path| path == actual) {
            return true;
        }
    }
    false
}

/// Adapt only genuine, already loaded pytz types; absence is not cached.
#[pyfunction]
fn _resolve_optional_timezone<'py>(
    value: &Bound<'py, PyTzInfo>,
    named: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    if !loaded_pytz(value)? {
        return Ok(value.clone().into_any());
    }
    let name = value
        .getattr("zone")
        .map_err(crate::error_context::external)?;
    let name = name.cast::<pyo3::types::PyString>().map_err(|_| crate::error_context::value_error(
        "pytz input must have a valid ZoneInfo name; pass a standard timezone for a fixed offset"))?;
    if TextView::new(name).len() == 0 {
        return Err(crate::error_context::value_error(
            "pytz input must have a nonempty ZoneInfo name",
        ));
    }
    named.call1((name,))
}

/// Recognize actual loaded pytz types without forcing that optional import.
pub(crate) fn loaded_pytz(value: &Bound<'_, PyAny>) -> PyResult<bool> {
    let py = value.py();
    let cached = if let Some(types) = PYTZ_TYPES.get(py) {
        Some(types)
    } else {
        // An incomplete import remains retryable.
        let Some(module) = crate::interop::loaded_module(py, pyo3::intern!(py, "pytz")) else {
            return Ok(false);
        };
        let Some(tzinfo) = crate::interop::loaded_module(py, pyo3::intern!(py, "pytz.tzinfo"))
        else {
            return Ok(false);
        };
        let (Some(utc), Some(fixed), Some(base)) = (
            module.dict().get_item("utc")?,
            module.dict().get_item("_FixedOffset")?,
            tzinfo.dict().get_item("BaseTzInfo")?,
        ) else {
            return Ok(false);
        };
        let types = vec![
            utc.get_type().unbind(),
            fixed.cast_into::<PyType>()?.unbind(),
            base.cast_into::<PyType>()?.unbind(),
        ];
        let _ = PYTZ_TYPES.set(py, types);
        PYTZ_TYPES.get(py)
    };
    let genuine = cached.is_some_and(|types| {
        types.iter().any(|kind| {
            // SAFETY: all candidate references and the actual receiver are retained.
            unsafe {
                ffi::PyType_IsSubtype(value.get_type().as_type_ptr(), kind.bind(py).as_type_ptr())
                    != 0
            }
        })
    });
    Ok(genuine)
}

/// Read the first successful local identity without triggering discovery.
#[pyfunction(name = "_local_timezone_identity")]
fn local_timezone_identity() -> Option<&'static str> {
    local::local_timezone_identity()
}

/// Publish only after the caller's needed backend validated the candidate.
/// A competing successful caller may already own the immutable winning name.
#[pyfunction(name = "_publish_local_timezone_identity")]
fn publish_local_timezone_identity(name: &str) -> &'static str {
    local::publish_local_timezone_identity(name)
}

/// Resolve a process system IANA name only when the Python local service asks.
#[pyfunction]
fn _local_timezone_name() -> PyResult<String> {
    local::system_timezone_name().map_err(|error| crate::error_context::value_error(format!(
        "local timezone could not be identified: {error}; set TZ to an installed IANA timezone name")))
}

/// Read a true stored month or weekday and return its compiled wide name.
#[pyfunction(signature=(value, locale, weekday))]
fn _localized_name<'py>(
    value: &Bound<'py, PyDateTime>,
    locale: Option<&Bound<'py, PyAny>>,
    weekday: bool,
) -> PyResult<Bound<'py, PyString>> {
    let py = value.py();
    let position = if weekday {
        12 + (crate::calendar::ordinal(
            i64::from(value.get_year()),
            i64::from(value.get_month()),
            i64::from(value.get_day()),
        ) - 1)
            .rem_euclid(7) as usize
    } else {
        usize::from(value.get_month()) - 1
    };
    let group = name_group(py, locale)?;
    Ok(compiled_name(py, group, position))
}

/// Resolve one CLDR group before an array loop, preserving scalar locale rules.
pub(crate) fn name_group(py: Python<'_>, locale: Option<&Bound<'_, PyAny>>) -> PyResult<usize> {
    let Some(locale) = locale.filter(|locale| !locale.is_none()) else {
        return Ok(ENGLISH_GROUP);
    };
    let locale = locale.cast::<PyString>().map_err(|_| {
        let error = crate::error_context::type_error(
            "locale must be a string identifier or None, for example 'en_US'",
        );
        crate::error_context::argument(py, error, "", "locale", locale)
    })?;
    let text = crate::error_context::argument_text(locale, "locale")?;
    if let Some(group) = cldr::group(text) {
        return Ok(group);
    }
    let error = crate::error_context::value_error(
        "unknown locale; use a supported CLDR identifier such as 'en_US' or 'zh_CN'",
    );
    Err(crate::error_context::unicode_argument(
        locale, error, "", "locale",
    ))
}

/// Return one compiled wide month or weekday name without parsing locale again.
pub(crate) fn calendar_name(
    py: Python<'_>,
    group: usize,
    position: usize,
) -> PyResult<Bound<'_, PyString>> {
    // Preserve the fallible Pddt element callback signature.
    Ok(compiled_name(py, group, position))
}

fn compiled_name(py: Python<'_>, group: usize, position: usize) -> Bound<'_, PyString> {
    let names = GROUP_NAMES[group].get_or_init(py, || {
        std::array::from_fn(|index| PyString::new(py, cldr::names(group)[index]).unbind())
    });
    names[position].bind(py).clone()
}

#[pyfunction]
fn _utc_aliases(py: Python<'_>) -> PyResult<Bound<'_, PyTuple>> {
    PyTuple::new(py, etc_gmt::UTC_ALIASES)
}

#[pyfunction]
fn _fixed_offset_to_iana(offset_us: &Bound<'_, PyInt>) -> Option<String> {
    // Out-of-range Python integers cannot encode an Etc/GMT offset.
    etc_gmt::fixed_offset_to_iana(offset_us.extract::<i64>().ok()?)
}

/// Register the small independent services; registration does not probe local time.
pub(crate) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add("_TIMEZONE_KEY_MAX_BYTES", MAX_KEY_BYTES)?;
    module.add_function(wrap_pyfunction!(_valid_timezone_key, module)?)?;
    module.add_function(wrap_pyfunction!(_is_tzdata_directory_error, module)?)?;
    module.add_function(wrap_pyfunction!(_utc_aliases, module)?)?;
    module.add_function(wrap_pyfunction!(_fixed_offset_to_iana, module)?)?;
    module.add_function(wrap_pyfunction!(_local_timezone_name, module)?)?;
    module.add_function(wrap_pyfunction!(local_timezone_identity, module)?)?;
    module.add_function(wrap_pyfunction!(publish_local_timezone_identity, module)?)?;
    module.add_function(wrap_pyfunction!(_localized_name, module)?)?;
    module.add_function(wrap_pyfunction!(_resolve_optional_timezone, module)?)?;
    Ok(())
}
