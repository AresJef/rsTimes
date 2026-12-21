//! Shared, role-specific scalar preparation at Python API boundaries.

use pyo3::exceptions::PyOverflowError;
use pyo3::ffi;
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::PyInt;
use pyo3::types::{PyFloat, PyType};

struct NumpyFloat {
    kind: Py<PyType>,
    read: Py<PyAny>,
}

struct NumpyScalars {
    boolean: Py<PyType>,
    floats: [NumpyFloat; 3],
}

static NUMPY: PyOnceLock<NumpyScalars> = PyOnceLock::new();

/// Identify real boolean scalars before any integer/float protocol is invoked.
pub(crate) fn is_bool(value: &Bound<'_, PyAny>) -> bool {
    if crate::py_ffi::is_bool(value) {
        return true;
    }
    // Real int/float values cannot be NumPy boolean scalars.
    if crate::py_ffi::is_long(value) || crate::py_ffi::is_float(value) {
        return false;
    }
    NUMPY
        .get(value.py())
        .is_some_and(|types| value.get_type_ptr() == types.boolean.bind(value.py()).as_type_ptr())
}

/// Read only Python/NumPy boolean scalars, without arbitrary truth callbacks.
#[inline]
pub(crate) fn boolean(value: &Bound<'_, PyAny>) -> PyResult<bool> {
    // SAFETY: value is live, and these checks do not invoke Python callbacks.
    unsafe {
        if ffi::Py_IsTrue(value.as_ptr()) != 0 {
            return Ok(true);
        }
        if ffi::Py_IsFalse(value.as_ptr()) != 0 {
            return Ok(false);
        }
    }
    if is_bool(value) {
        return value.is_truthy().map_err(crate::error_context::external);
    }
    Err(crate::error_context::type_error(
        "must be a Python bool or NumPy bool scalar; pass True or False",
    ))
}

/// Read an integer protocol once, rejecting boolean values before conversion.
#[inline]
pub(crate) fn index_i64(value: &Bound<'_, PyAny>) -> PyResult<i64> {
    // Exact int excludes both boolean families and cannot invoke an index hook.
    // Keep its checked full-width conversion, without reclassifying it twice.
    if crate::py_ffi::exact_long(value) {
        return converted_integer(value);
    }
    if is_bool(value) {
        return Err(crate::error_context::type_error(
            "must be an integer; boolean values are not accepted",
        ));
    }
    // Reuse the checked converter, including its original callback exceptions.
    index_integer(value)
}

/// Read wide factory integers once; final date-buffer capacity is checked later.
pub(crate) fn index_i128(value: &Bound<'_, PyAny>) -> PyResult<i128> {
    if is_bool(value) {
        return Err(crate::error_context::type_error(
            "boolean values are not integers here",
        ));
    }
    if value.is_instance_of::<pyo3::types::PyInt>() {
        return value.extract::<i128>();
    }
    if !crate::py_ffi::has_index(value) {
        return Err(crate::error_context::type_error(
            "an integer index value is required",
        ));
    }
    // SAFETY: the live index protocol returns one owned integer or its original error.
    let number =
        unsafe { Bound::from_owned_ptr_or_err(value.py(), ffi::PyNumber_Index(value.as_ptr())) }
            .map_err(crate::error_context::external)?;
    number.extract::<i128>()
}

/// Recognize the explicitly supported floating types, without coercing others.
pub(crate) fn supported_float(value: &Bound<'_, PyAny>) -> bool {
    if value.is_instance_of::<PyFloat>() {
        return true;
    }
    NUMPY.get(value.py()).is_some_and(|types| {
        types
            .floats
            .iter()
            .any(|kind| numpy_float_instance(value, kind))
    })
}

/// Check real NumPy floating ancestry; names and conversion methods are not gates.
fn numpy_float_instance(value: &Bound<'_, PyAny>, kind: &NumpyFloat) -> bool {
    // SAFETY: the input and retained type belong to the attached interpreter.
    unsafe {
        ffi::PyType_IsSubtype(
            ffi::Py_TYPE(value.as_ptr()),
            kind.kind.bind(value.py()).as_type_ptr(),
        ) != 0
    }
}

/// Read a supported floating value once, with None for another actual type.
pub(crate) fn try_float_value(value: &Bound<'_, PyAny>) -> PyResult<Option<f64>> {
    if let Ok(number) = value.cast::<PyFloat>() {
        return Ok(Some(number.value()));
    }
    let Some(kind) = NUMPY.get(value.py()).and_then(|types| {
        types
            .floats
            .iter()
            .find(|kind| numpy_float_instance(value, kind))
    }) else {
        return Ok(None);
    };
    kind.read
        .bind(value.py())
        .call1((value,))
        .map_err(crate::error_context::external)?
        .extract::<f64>()
        .map(Some)
}

/// Expose strict preparation to thin Python wrappers; errors stay cold.
#[pyfunction]
fn _bool_option(value: &Bound<'_, PyAny>, entry: &str, parameter: &str) -> PyResult<bool> {
    boolean(value)
        .map_err(|error| crate::error_context::argument(value.py(), error, entry, parameter, value))
}

/// Share integer preparation with thin wrappers without a second conversion.
#[pyfunction]
fn _integer_arg(value: &Bound<'_, PyAny>, entry: &str, parameter: &str) -> PyResult<i64> {
    index_i64(value)
        .map_err(|error| crate::error_context::argument(value.py(), error, entry, parameter, value))
}

/// Prepare mandatory NumPy identities once, outside ordinary computation.
pub(crate) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    let py = module.py();
    let numpy = py.import("numpy").map_err(crate::error_context::external)?;
    let kind = |name: &str| -> PyResult<Py<PyType>> {
        Ok(numpy.getattr(name)?.cast_into::<PyType>()?.unbind())
    };
    let float_kind = |name: &str| -> PyResult<NumpyFloat> {
        let kind = kind(name)?;
        let read = kind.bind(py).getattr("__float__")?.unbind();
        Ok(NumpyFloat { kind, read })
    };
    let _ = NUMPY.set(
        py,
        NumpyScalars {
            boolean: kind("bool_")?,
            floats: [
                float_kind("float16")?,
                float_kind("float32")?,
                float_kind("float64")?,
            ],
        },
    );
    module.add_function(wrap_pyfunction!(_bool_option, module)?)?;
    module.add_function(wrap_pyfunction!(_integer_arg, module)?)?;
    Ok(())
}

/// Read an integer without accepting truncating float or text conversions.
///
/// Native integers keep the direct extraction path. Other values may implement
/// Python's integer index protocol; its callback completes before native work.
#[inline]
pub(crate) fn index_integer(value: &Bound<'_, PyAny>) -> PyResult<i64> {
    if value.is_instance_of::<PyInt>() {
        return converted_integer(value);
    }
    // No callback exists in this case; this is our unsupported-input error.
    if !crate::py_ffi::has_index(value) {
        return Err(crate::error_context::type_error("an integer is required"));
    }
    index_protocol_integer(value)
}

/// Run an already-proven index protocol once and preserve its original failure.
#[inline]
fn index_protocol_integer(value: &Bound<'_, PyAny>) -> PyResult<i64> {
    // SAFETY: the live input is borrowed while attached. PyNumber_Index returns
    // a new owned integer or an exception; Bound takes that ownership exactly once.
    let integer = unsafe {
        Bound::from_owned_ptr_or_err(value.py(), pyo3::ffi::PyNumber_Index(value.as_ptr()))
    }
    .map_err(crate::error_context::external)?;
    converted_integer(&integer)
}

/// Extract an already-qualified integer using the frozen width and error text.
///
/// The caller established PyInt membership or completed the numeric conversion.
/// # Errors
/// Propagates conversion errors and rejects inputs outside signed 64-bit range.
#[inline(always)]
pub(crate) fn converted_integer(value: &Bound<'_, PyAny>) -> PyResult<i64> {
    // SAFETY: the caller qualified this live value as an integer while attached.
    // The public API checks signed 64-bit range without reading private payloads.
    let number = unsafe { pyo3::ffi::PyLong_AsLongLong(value.as_ptr()) };
    // SAFETY: still attached to the same thread state immediately after conversion.
    if number == -1 && unsafe { !pyo3::ffi::PyErr_Occurred().is_null() } {
        let error = crate::error_context::fetch(value.py());
        if error.is_instance_of::<PyOverflowError>(value.py()) {
            return Err(crate::error_context::overflow(
                "Python int too large to convert to C long",
            ));
        }
        return Err(error);
    }
    Ok(number as i64)
}
