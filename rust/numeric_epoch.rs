//! Shared numeric epoch protocols; each public boundary chooses its date roles.
use pyo3::prelude::*;
use pyo3::types::{PyByteArray, PyBytes, PyDelta, PyDeltaAccess, PyString};

/// Input quantity, independent of a date column's final storage unit.
#[derive(Clone, Copy)]
pub(crate) enum Quantity {
    Seconds,
    Microseconds,
}

/// Native errors that can cross a worker without a Python exception.
pub(crate) enum Error {
    Type(&'static str),
    Capacity(&'static str),
}

/// Convert ordinary floating seconds or reject a finite float integer quantity.
pub(crate) fn float_number(value: f64, quantity: Quantity) -> Result<Option<i128>, Error> {
    if value.is_nan() {
        return Ok(None);
    }
    if matches!(quantity, Quantity::Microseconds) {
        return Err(Error::Type(
            "microseconds require integer index values, not floats",
        ));
    }
    crate::precision::float_epoch_nanos(value, 1_000_000_000)
        .map(Some)
        .map_err(|_| Error::Capacity("numeric epoch is too large"))
}
/// Build an exception only at a host adapter.
pub(crate) fn error(value: Error) -> PyErr {
    match value {
        Error::Type(message) => crate::error_context::type_error(message),
        Error::Capacity(message) => crate::error_context::overflow(message),
    }
}

/// The already adopted numeric-factory missing protocol, without float coercion.
pub(crate) fn missing(value: &Bound<'_, PyAny>) -> PyResult<bool> {
    if crate::date_input::missing(value) {
        return Ok(true);
    }
    if let Ok(text) = value.cast::<PyString>() {
        return Ok(crate::date_input::missing_text(text));
    }
    if let Some((ticks, code, _)) = crate::numpy_scalar::datetime_ticks(value)? {
        crate::date_input::scalar_unit(code)?;
        return Ok(ticks == i64::MIN);
    }
    Ok(false)
}
/// Real protocol slots classify a scalar without executing its conversion.
pub(crate) fn scalar(value: &Bound<'_, PyAny>) -> PyResult<bool> {
    crate::date_input::InputRole::NumericEpoch.scalar(value, false)
}
/// Read the existing index/number-float protocol once; do not parse text numbers.
pub(crate) fn read(value: &Bound<'_, PyAny>, quantity: Quantity) -> PyResult<Option<i128>> {
    if missing(value)? {
        return Ok(None);
    }
    if crate::numeric::is_bool(value) {
        return Err(crate::error_context::type_error(
            "boolean values are not numeric dates",
        ));
    }
    if matches!(quantity, Quantity::Microseconds) {
        if crate::numeric::try_float_value(value)?.is_some_and(f64::is_nan) {
            return Ok(None);
        }
        return crate::numeric::index_i128(value)?
            .checked_mul(1000)
            .map(Some)
            .ok_or_else(|| crate::error_context::overflow("microseconds exceed native range"));
    }
    // SAFETY: the live bound object is inspected without executing its index.
    if crate::date_input::has_index(value) {
        return crate::numeric::index_i128(value)?
            .checked_mul(1_000_000_000)
            .map(Some)
            .ok_or_else(|| crate::error_context::overflow("seconds exceed native range"));
    }
    if value.is_instance_of::<PyString>()
        || value.is_instance_of::<PyBytes>()
        || value.is_instance_of::<PyByteArray>()
    {
        return Err(crate::error_context::type_error(
            "seconds must be numeric, not text or byte strings",
        ));
    }
    let number = unsafe {
        Bound::from_owned_ptr_or_err(value.py(), pyo3::ffi::PyNumber_Float(value.as_ptr()))
    }
    .map_err(crate::error_context::external)?
    .extract::<f64>()?;
    float_number(number, quantity).map_err(error)
}

/// Read normalized native timedelta fields with enough width for the full domain.
pub(crate) fn timedelta_nanoseconds(value: &Bound<'_, PyDelta>) -> i128 {
    (i128::from(value.get_days()) * 86_400 + i128::from(value.get_seconds())) * 1_000_000_000
        + i128::from(value.get_microseconds()) * 1_000
}

/// Preserve exact integer seconds and separate them from binary rounding.
pub(crate) enum ScalarSeconds {
    Integer(i128),
    Float(f64),
}

pub(crate) fn read_scalar_seconds(value: &Bound<'_, PyAny>) -> PyResult<ScalarSeconds> {
    let invalid =
        || crate::error_context::type_error("ts requires numeric seconds, excluding booleans");
    if crate::numeric::is_bool(value)
        || value.is_none()
        || value.is_instance_of::<PyString>()
        || value.is_instance_of::<PyBytes>()
        || value.is_instance_of::<PyByteArray>()
    {
        return Err(invalid());
    }
    if crate::py_ffi::has_index(value) {
        // _operator.index invokes PyNumber_Index once. Keep callback failures
        // separate from overflow while narrowing the resulting integer.
        let py = value.py();
        let indexed;
        let integer = if value.is_instance_of::<pyo3::types::PyInt>() {
            value
        } else {
            indexed = py
                .import("_operator")?
                .call_method1("index", (value,))
                .map_err(crate::error_context::external)?;
            indexed.cast::<pyo3::types::PyInt>()?.as_any()
        };
        return integer
            .extract::<i128>()
            .map(ScalarSeconds::Integer)
            .map_err(|err| {
                if err.is_instance_of::<pyo3::exceptions::PyOverflowError>(py) {
                    crate::error_context::overflow("timestamp outside years 1 through 9999")
                } else {
                    err
                }
            });
    }
    if let Ok(number) = value.cast::<pyo3::types::PyFloat>() {
        return Ok(ScalarSeconds::Float(number.value()));
    }
    if !crate::py_ffi::has_float(value) {
        return Err(invalid());
    }
    value
        .extract::<f64>()
        .map(ScalarSeconds::Float)
        .map_err(crate::error_context::external)
}
