//! Registered datetime class, retained Python descriptors and pickle state.

use super::fields::{_pydt_stored_timezone, parts};
use pyo3::ffi;
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::PyTimeAccess;
use pyo3::types::{PyDateTime, PyTuple, PyType, PyTzInfo};

pub(super) static CLASS: PyOnceLock<Py<PyType>> = PyOnceLock::new();
pub(super) static DATETIME_NEW: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
pub(super) static REPLACE_TIMEZONE: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
pub(super) static ZONEINFO: PyOnceLock<Py<PyType>> = PyOnceLock::new();
pub(super) static ZONEINFO_KEY: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
pub(super) static REGION_OFFSET: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
// Only immutable standard-base descriptors are retained. A mutable child's
// effective bound methods are still read on every qualification.
type RegionMethod = (Py<PyAny>, ffi::PyCFunction);
pub(super) static REGION_METHODS: PyOnceLock<Option<[RegionMethod; 2]>> = PyOnceLock::new();
pub(super) static UTC_REGIONS: PyOnceLock<Vec<Py<PyAny>>> = PyOnceLock::new();
pub(super) static SUB: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
static ORIGINAL_REDUCE: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
static OBJECT_STATE: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
pub(super) static TZINFO_FROMUTC: std::sync::OnceLock<ffi::PyCFunction> =
    std::sync::OnceLock::new();

/// Register the ordinary Python subclass; no PyO3 object tail is allocated.
#[pyfunction]
pub(super) fn _pydt_register(
    class: &Bound<'_, PyType>,
    resolve_timezone: &Bound<'_, PyAny>,
) -> PyResult<()> {
    if !class.is_subclass_of::<PyDateTime>()? {
        return Err(crate::error_context::type_error(
            "Pydt must inherit datetime",
        ));
    }
    CLASS.get_or_try_init(class.py(), || -> PyResult<_> { Ok(class.clone().unbind()) })?;
    let registered = CLASS
        .get(class.py())
        .ok_or_else(|| crate::error_context::runtime("Pydt class is unavailable"))?;
    let original = crate::protocol::method_definition(registered.bind(class.py()), "__reduce__")?
        .ok_or_else(|| crate::error_context::runtime("Pydt reduction is unavailable"))?;
    let _ = ORIGINAL_REDUCE.set(class.py(), original.unbind());
    crate::python_cache::get_or_prepare(&OBJECT_STATE, class.py(), || {
        Ok::<_, PyErr>(
            class
                .py()
                .import("builtins")?
                .getattr("object")
                .map_err(crate::error_context::external)?
                .getattr("__getstate__")
                .map_err(crate::error_context::external)?
                .unbind(),
        )
    })?;
    crate::python_cache::get_or_prepare(&REPLACE_TIMEZONE, class.py(), || -> PyResult<_> {
        Ok(resolve_timezone.clone().unbind())
    })?;
    let builtin = class
        .py()
        .get_type::<PyTzInfo>()
        .call0()
        .map_err(crate::error_context::external)?
        .getattr("fromutc")
        .map_err(crate::error_context::external)?;
    // SAFETY: this is the immutable builtin tzinfo instance's bound C method.
    if let Some(function) = unsafe { ffi::PyCFunction_GetFunction(builtin.as_ptr()) } {
        let _ = TZINFO_FROMUTC.set(function);
    }
    Ok(())
}

/// Cheap exact native class gate for shared foreign-scalar adapters.
#[inline]
pub(crate) fn is_exact(value: &Bound<'_, PyAny>) -> bool {
    CLASS
        .get(value.py())
        .is_some_and(|base| value.get_type().is(base.bind(value.py())))
}

/// Borrow checked date fields without invoking overridable Python properties.
/// Build one date-first recipe using live definitions and normal user callbacks.
#[pyfunction]
pub(super) fn _pydt_reduce<'py>(
    value: &Bound<'py, PyDateTime>,
    restore: &Bound<'py, PyAny>,
    check_reduce: bool,
) -> PyResult<Bound<'py, PyAny>> {
    let py = value.py();
    let original = ORIGINAL_REDUCE
        .get(py)
        .ok_or_else(|| crate::error_context::runtime("Pydt state methods are unavailable"))?;
    if check_reduce
        && crate::protocol::method_definition(&value.get_type(), "__reduce__")?
            .is_none_or(|method| !method.is(original.bind(py)))
    {
        return value
            .call_method0("__reduce__")
            .map_err(crate::error_context::external);
    }
    let fields = PyTuple::new(py, parts(value))?;
    let zone = _pydt_stored_timezone(value);
    let fold = i32::from(value.get_fold());
    let default = OBJECT_STATE
        .get(py)
        .ok_or_else(|| crate::error_context::runtime("object state method is unavailable"))?;
    let ordinary = crate::protocol::method_definition(&value.get_type(), "__getstate__")?
        .is_some_and(|method| method.is(default.bind(py)));
    let state = if ordinary {
        crate::state::capture_object_metadata(value.as_any())?
    } else {
        value
            .call_method0("__getstate__")
            .map_err(crate::error_context::external)?
    };
    (restore, (value.get_type(), 1, fields, zone, fold), state)
        .into_pyobject(py)
        .map(Bound::into_any)
}
