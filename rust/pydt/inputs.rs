//! Integer extraction for Python argument conversion.

use pyo3::Borrowed;
use pyo3::prelude::*;

/// Integer-only public arguments retain their established signed32 boundary.
#[derive(Clone, Copy)]
pub(super) struct Integer(pub(super) i64);
impl<'a, 'py> FromPyObject<'a, 'py> for Integer {
    type Error = PyErr;
    fn extract(value: Borrowed<'a, 'py, PyAny>) -> PyResult<Self> {
        let n = crate::numeric::index_i64(&value)?;
        i32::try_from(n).map_err(|_| {
            crate::error_context::overflow("Pydt integer exceeds the signed 32-bit range")
        })?;
        Ok(Self(n))
    }
}
/// Checked integer protocol for exact epoch microseconds.
pub(super) struct WideInteger(pub(super) i64);
impl<'a, 'py> FromPyObject<'a, 'py> for WideInteger {
    type Error = PyErr;
    fn extract(value: Borrowed<'a, 'py, PyAny>) -> PyResult<Self> {
        crate::numeric::index_i64(&value).map(Self)
    }
}

/// Optional replacement fields use checked wide extraction before calendar bounds.
#[derive(Clone, Copy)]
pub(super) struct FieldIndex(pub(super) i64);
impl<'a, 'py> FromPyObject<'a, 'py> for FieldIndex {
    type Error = PyErr;
    fn extract(value: Borrowed<'a, 'py, PyAny>) -> PyResult<Self> {
        crate::numeric::index_i64(&value).map(Self)
    }
}
