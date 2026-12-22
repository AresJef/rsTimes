//! Registered datetime class, retained Python descriptors and pickle state.

use super::fields::_pydt_stored_timezone;
use crate::interop::datetime_parts as parts;
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::PyTimeAccess;
use pyo3::types::{PyDateTime, PyDict, PyTuple, PyType};

pub(super) static DEFAULT_TIMETUPLE: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
pub(super) static DEFAULT_FROMDATETIME: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
pub(super) static CLASS: PyOnceLock<Py<PyType>> = PyOnceLock::new();
pub(super) static DATETIME_NEW: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
pub(super) static REPLACE_TIMEZONE: PyOnceLock<Py<PyAny>> = PyOnceLock::new();

/// Keep the original constructor identities and the live module namespace together.
/// The constructor attributes and local timezone resolver may change after import.
pub(super) struct Registration {
    pub(super) namespace: Py<PyDict>,
    pub(super) default_new: Py<PyAny>,
    pub(super) datetime_init: Py<PyAny>,
}

static REGISTRATION: PyOnceLock<Registration> = PyOnceLock::new();

pub(super) fn registration(py: Python<'_>) -> PyResult<&'static Registration> {
    REGISTRATION
        .get(py)
        .ok_or_else(|| crate::error_context::runtime("Pydt not registered"))
}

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
    // Only immutable base definitions are cached. The public class is mutable.
    let base = class.getattr("__base__")?.cast_into::<PyType>()?;
    for (name, cache) in [
        ("fromdatetime", &DEFAULT_FROMDATETIME),
        ("timetuple", &DEFAULT_TIMETUPLE),
    ] {
        crate::python_cache::get_or_prepare(cache, class.py(), || -> PyResult<_> {
            Ok(crate::protocol::method_definition(&base, name)?
                .ok_or_else(|| crate::error_context::runtime("missing Pydt descriptor"))?
                .unbind())
        })?;
    }
    let py = class.py();
    crate::python_cache::get_or_prepare(&REGISTRATION, py, || -> PyResult<_> {
        let module = py.import("rstimes.pydt")?;
        Ok(Registration {
            namespace: module.dict().unbind(),
            default_new: module.getattr("_DEFAULT_PYDT_NEW")?.unbind(),
            datetime_init: py.get_type::<PyDateTime>().getattr("__init__")?.unbind(),
        })
    })?;
    let _ = CLASS.set(class.py(), class.clone().unbind());
    crate::state::object_getstate(class.py())?;
    crate::python_cache::get_or_prepare(&REPLACE_TIMEZONE, class.py(), || -> PyResult<_> {
        Ok(resolve_timezone.clone().unbind())
    })?;
    Ok(())
}

/// Cheap exact native class gate for shared foreign-scalar adapters.
#[inline]
pub(crate) fn is_exact(value: &Bound<'_, PyAny>) -> bool {
    CLASS
        .get(value.py())
        .is_some_and(|base| crate::py_ffi::exact_type(value, base.bind(value.py())))
}

/// Build one date-first recipe using live definitions and normal user callbacks.
#[pyfunction]
pub(super) fn _pydt_reduce<'py>(
    value: &Bound<'py, PyDateTime>,
    restore: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = value.py();
    let fields = PyTuple::new(py, parts(value))?;
    let zone = _pydt_stored_timezone(value);
    let fold = i32::from(value.get_fold());
    let default = crate::state::object_getstate(py)?;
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
