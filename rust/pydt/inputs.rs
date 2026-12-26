//! Integer extraction for Python argument conversion.

use pyo3::Borrowed;
use pyo3::prelude::*;

/// All scalar integer parameters share the signed 64-bit boundary.
#[derive(Clone, Copy)]
pub(super) struct Integer(pub(super) i64);
impl<'a, 'py> FromPyObject<'a, 'py> for Integer {
    type Error = PyErr;
    fn extract(value: Borrowed<'a, 'py, PyAny>) -> PyResult<Self> {
        crate::numeric::index_i64(&value).map(Self)
    }
}
