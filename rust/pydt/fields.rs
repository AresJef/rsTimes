//! Stored calendar, clock and timezone fields.

pub(super) use crate::interop::datetime_parts as parts;
use pyo3::prelude::*;
use pyo3::types::PyDateAccess;
use pyo3::types::PyTimeAccess;
use pyo3::types::PyTzInfoAccess;
use pyo3::types::{PyDateTime, PyTime};

/// Borrow the stored timezone without invoking a subclass's visible properties.
#[pyfunction]
pub(super) fn _pydt_stored_timezone<'py>(value: &Bound<'py, PyDateTime>) -> Bound<'py, PyAny> {
    crate::host_zone::borrowed_timezone(value).to_owned()
}

/// Read and divide the stored microseconds in one native call.
#[pyfunction]
pub(super) fn _pydt_millisecond(value: &Bound<'_, PyDateTime>) -> u32 {
    value.get_microsecond() / 1000
}

/// Extract a real datetime's clock only after rejecting a missing pandas value.
#[pyfunction]
pub(super) fn _pydt_clock<'py>(value: &Bound<'py, PyDateTime>) -> PyResult<Bound<'py, PyTime>> {
    crate::interop::reject_nat(value, "Pydt.combine", "time")?;
    PyTime::new_with_fold(
        value.py(),
        value.get_hour(),
        value.get_minute(),
        value.get_second(),
        value.get_microsecond(),
        value.get_tzinfo().as_ref(),
        value.get_fold(),
    )
}

/// Format only stored numeric fields; Python retains timezone and class hooks.
#[pyfunction]
pub(super) fn _pydt_repr_fields(value: &Bound<'_, PyDateTime>) -> String {
    let [year, month, day, hour, minute, second, microsecond] = parts(value);
    if microsecond == 0 {
        format!("{year}, {month}, {day}, {hour}, {minute}, {second}")
    } else {
        format!("{year}, {month}, {day}, {hour}, {minute}, {second}, {microsecond}")
    }
}

/// Create a builtin carrier directly; never invoke a public child constructor.
pub(crate) fn _pydt_carrier<'py>(
    value: &Bound<'py, PyDateTime>,
) -> PyResult<Bound<'py, PyDateTime>> {
    PyDateTime::new_with_fold(
        value.py(),
        value.get_year(),
        value.get_month(),
        value.get_day(),
        value.get_hour(),
        value.get_minute(),
        value.get_second(),
        value.get_microsecond(),
        value.get_tzinfo().as_ref(),
        value.get_fold(),
    )
}
