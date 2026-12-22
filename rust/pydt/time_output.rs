//! DST, time tuples and calendar dictionaries.

use super::epoch::from_us;
use super::fields::_pydt_stored_timezone;
use crate::epoch::offset_us;
use crate::host_zone::{utc_offset, wall_us};
use crate::interop::datetime_parts as parts;
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyDateTime, PyTuple};

/// Read one actual DST duration, retaining the callback's legal return object.
fn daylight<'py>(value: &Bound<'py, PyDateTime>) -> PyResult<(Bound<'py, PyAny>, i64)> {
    let zone = _pydt_stored_timezone(value);
    if zone.is_none() {
        return Ok((value.py().None().into_bound(value.py()), -1));
    }
    let adjustment = zone
        .call_method1(pyo3::intern!(value.py(), "dst"), (value,))
        .map_err(crate::error_context::external)?;
    let marker = crate::host_zone::daylight_marker(&adjustment)?;
    Ok((adjustment, marker))
}

/// Return the same legal duration after checking its actual value once.
#[pyfunction]
pub(super) fn _pydt_dst<'py>(value: &Bound<'py, PyDateTime>) -> PyResult<Bound<'py, PyAny>> {
    daylight(value).map(|(adjustment, _)| adjustment)
}

/// Ignore user-defined truthiness of timedelta subclasses.
#[pyfunction]
pub(super) fn _pydt_is_dst(value: &Bound<'_, PyDateTime>) -> PyResult<bool> {
    daylight(value).map(|(_, marker)| marker > 0)
}

/// Assemble the nine standard fields directly, calling DST only for local output.
fn tuple_fields(value: &Bound<'_, PyDateTime>, utc: bool) -> PyResult<[i64; 9]> {
    let fields = parts(value);
    let [y, m, d, h, minute, second, _] = if utc
        && let Some(offset) = offset_us(&utc_offset(value)?)?
        && offset != 0
    {
        from_us(wall_us(fields) - offset)?
    } else {
        fields
    };
    let ordinal = crate::calendar::ordinal(y, m, d);
    Ok([
        y,
        m,
        d,
        h,
        minute,
        second,
        (ordinal - 1).rem_euclid(7),
        ordinal - crate::calendar::ordinal(y, 1, 1) + 1,
        if utc { 0 } else { daylight(value)?.1 },
    ])
}

/// Build the standard tuple without reading datetime's foreign carrier duration.
#[pyfunction]
pub(super) fn _pydt_timetuple<'py>(value: &Bound<'py, PyDateTime>) -> PyResult<Bound<'py, PyAny>> {
    static STRUCT_TIME: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
    let py = value.py();
    let fields = tuple_fields(value, false)?;
    let constructor = crate::python_cache::get_or_prepare(&STRUCT_TIME, py, || {
        Ok::<_, PyErr>(
            py.import("time")?
                .getattr("struct_time")
                .map_err(crate::error_context::external)?
                .unbind(),
        )
    })?;
    constructor
        .bind(py)
        .call1((PyTuple::new(py, fields)?,))
        .map_err(crate::error_context::external)
}

/// Assemble a calendar dictionary without an intermediate time tuple.
#[pyfunction]
pub(super) fn _pydt_timedict<'py>(
    value: &Bound<'py, PyDateTime>,
    utc: bool,
) -> PyResult<Bound<'py, pyo3::types::PyDict>> {
    let py = value.py();
    let fields = tuple_fields(value, utc)?;
    let dictionary = pyo3::types::PyDict::new(py);
    static KEY_OBJECTS: PyOnceLock<Py<PyTuple>> = PyOnceLock::new();
    const KEYS: [&str; 9] = [
        "tm_year", "tm_mon", "tm_mday", "tm_hour", "tm_min", "tm_sec", "tm_wday", "tm_yday",
        "tm_isdst",
    ];
    let keys = crate::python_cache::get_or_prepare(&KEY_OBJECTS, py, || -> PyResult<_> {
        Ok(PyTuple::new(py, KEYS)?.unbind())
    })?
    .bind(py);
    for (key, field) in keys.iter().zip(fields) {
        dictionary.set_item(key, field)?;
    }
    Ok(dictionary)
}
