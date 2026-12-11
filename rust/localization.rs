//! Independent Gregorian names and native system timezone discovery.
//! CLDR is compiled data; neither service imports date classes from this library.

use cldr::ENGLISH as ENGLISH_GROUP;
pub(crate) use cldr::native_name;
use pyo3::ffi;
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyDateAccess, PyDateTime, PyInt, PyString, PyTuple, PyType, PyTzInfo};
use rstimes_core::format::localization as cldr;
use rstimes_core::zone::{etc_gmt, local};
static PYTZ_TYPES: PyOnceLock<Vec<Py<PyType>>> = PyOnceLock::new();
static ENGLISH: PyOnceLock<[Py<PyString>; 19]> = PyOnceLock::new();
// Only compiled CLDR groups can occupy a slot; arbitrary locale text is never retained.
static GROUP_NAMES: [PyOnceLock<[Py<PyString>; 19]>; cldr::GROUP_COUNT] =
    [const { PyOnceLock::new() }; cldr::GROUP_COUNT];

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
    if name.len()? == 0 {
        return Err(crate::error_context::value_error(
            "pytz input must have a nonempty ZoneInfo name",
        ));
    }
    named.call1((name,)).map_err(crate::error_context::external)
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
    calendar_name(py, group, position)
}

/// Resolve one CLDR group before an array loop, preserving scalar locale rules.
pub(crate) fn name_group(py: Python<'_>, locale: Option<&Bound<'_, PyAny>>) -> PyResult<usize> {
    let Some(locale) = locale.filter(|locale| !locale.is_none()) else {
        return Ok(ENGLISH_GROUP);
    };
    let text = locale
        .cast::<PyString>()
        .map_err(|_| {
            crate::error_context::type_error(
                "locale must be a string identifier or None, for example 'en_US'",
            )
        })?
        .to_str()?;
    if let Some(group) = cldr::group(text) {
        return Ok(group);
    }
    Err(crate::error_context::value_error(format!(
        "unknown locale {}; use a supported CLDR identifier such as 'en_US' or 'zh_CN'",
        crate::error_context::text_preview(py, text)?,
    )))
}

/// Return one compiled wide month or weekday name without parsing locale again.
pub(crate) fn calendar_name(
    py: Python<'_>,
    group: usize,
    position: usize,
) -> PyResult<Bound<'_, PyString>> {
    if group == ENGLISH_GROUP {
        let names = ENGLISH.get_or_init(py, || {
            std::array::from_fn(|index| PyString::new(py, cldr::names(group)[index]).unbind())
        });
        return Ok(names[position].bind(py).clone());
    }
    let names = GROUP_NAMES[group].get_or_init(py, || {
        std::array::from_fn(|index| PyString::new(py, cldr::names(group)[index]).unbind())
    });
    Ok(names[position].bind(py).clone())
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
    module.add_function(wrap_pyfunction!(_utc_aliases, module)?)?;
    module.add_function(wrap_pyfunction!(_fixed_offset_to_iana, module)?)?;
    module.add_function(wrap_pyfunction!(_local_timezone_name, module)?)?;
    module.add_function(wrap_pyfunction!(local_timezone_identity, module)?)?;
    module.add_function(wrap_pyfunction!(publish_local_timezone_identity, module)?)?;
    module.add_function(wrap_pyfunction!(_localized_name, module)?)?;
    module.add_function(wrap_pyfunction!(_resolve_optional_timezone, module)?)?;
    Ok(())
}
