//! Non-owning probes on attached objects. No pointer escapes a check.
use pyo3::ffi;
use pyo3::prelude::*;
use pyo3::types::PyType;

#[inline(always)]
pub(crate) fn is_bool(value: &Bound<'_, PyAny>) -> bool {
    // SAFETY: Bound keeps the attached object live. PyBool_Check only inspects its type.
    unsafe { ffi::PyBool_Check(value.as_ptr()) != 0 }
}

#[inline(always)]
pub(crate) fn is_long(value: &Bound<'_, PyAny>) -> bool {
    // SAFETY: Bound keeps the attached object live. PyLong_Check only inspects its type.
    unsafe { ffi::PyLong_Check(value.as_ptr()) != 0 }
}

#[inline(always)]
pub(crate) fn exact_long(value: &Bound<'_, PyAny>) -> bool {
    // SAFETY: Bound keeps the attached object live. PyLong_CheckExact only inspects its type.
    unsafe { ffi::PyLong_CheckExact(value.as_ptr()) != 0 }
}

#[inline(always)]
pub(crate) fn is_float(value: &Bound<'_, PyAny>) -> bool {
    // SAFETY: Bound keeps the attached object live. PyFloat_Check only inspects its type.
    unsafe { ffi::PyFloat_Check(value.as_ptr()) != 0 }
}

#[inline(always)]
pub(crate) fn has_index(value: &Bound<'_, PyAny>) -> bool {
    // SAFETY: Bound keeps the attached object live. PyIndex_Check only inspects its index slot without invoking it.
    unsafe { ffi::PyIndex_Check(value.as_ptr()) != 0 }
}

#[inline(always)]
pub(crate) fn is_date(value: &Bound<'_, PyAny>) -> bool {
    // SAFETY: Bound keeps the attached object live. PyDate_Check only inspects its type.
    unsafe { ffi::PyDate_Check(value.as_ptr()) != 0 }
}

#[inline(always)]
pub(crate) fn is_datetime(value: &Bound<'_, PyAny>) -> bool {
    // SAFETY: Bound keeps the attached object live. PyDateTime_Check only inspects its type.
    unsafe { ffi::PyDateTime_Check(value.as_ptr()) != 0 }
}

#[inline(always)]
pub(crate) fn exact_type(value: &Bound<'_, PyAny>, class: &Bound<'_, PyType>) -> bool {
    // SAFETY: both objects are retained while attached. Compare identities immediately.
    unsafe { ffi::Py_TYPE(value.as_ptr()) == class.as_type_ptr() }
}

#[inline(always)]
pub(crate) fn has_float(value: &Bound<'_, PyAny>) -> bool {
    // SAFETY: the bound value keeps its real type alive. Looking up the
    // numeric protocol slot does not invoke Python conversion.
    unsafe { !ffi::PyType_GetSlot(ffi::Py_TYPE(value.as_ptr()), ffi::Py_nb_float).is_null() }
}
