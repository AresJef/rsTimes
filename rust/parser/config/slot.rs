//! Assemble Configs slots before PyType_FromSpec freezes the class.
use super::Configs;
use pyo3::ffi;
use pyo3::impl_::pyclass::{PyClassImplCollector, PyClassItems, PyMethods};
use pyo3::prelude::*;

// Scope the generated #[pymethods] table to this trait. The ordinary
// #[pyclass] collector below publishes it with only constructor slots changed.
pub(super) mod generated {
    pub use pyo3::*;
    pub mod impl_ {
        pub use pyo3::impl_::*;
        pub mod pyclass {
            pub use pyo3::impl_::pyclass::*;
            pub trait PyMethods<T> {
                fn py_methods(self) -> &'static PyClassItems;
            }
        }
    }
}

impl PyMethods<Configs> for PyClassImplCollector<Configs> {
    fn py_methods(self) -> &'static PyClassItems {
        static ITEMS: std::sync::OnceLock<&PyClassItems> = std::sync::OnceLock::new();
        ITEMS.get_or_init(|| {
            let table = generated::impl_::pyclass::PyMethods::py_methods(self);
            let mut slots = table.slots.to_vec();
            for slot in &mut slots {
                if slot.slot == ffi::Py_tp_init {
                    slot.pfunc = noop_init as ffi::initproc as _;
                }
            }
            #[cfg(Py_3_14)]
            slots.push(ffi::PyType_Slot {
                slot: ffi::Py_tp_vectorcall,
                pfunc: construct as ffi::vectorcallfunc as _,
            });
            // PyO3 expects a process-lifetime table. It contains no Python objects.
            Box::leak(Box::new(PyClassItems {
                methods: table.methods,
                slots: slots.leak(),
            }))
        })
    }
}

// SAFETY: initproc ignores all borrowed pointers, including nullable kwargs.
// The existing *args/**kwargs initializer always succeeds (0, never -1).
unsafe extern "C" fn noop_init(
    _: *mut ffi::PyObject,
    _: *mut ffi::PyObject,
    _: *mut ffi::PyObject,
) -> std::ffi::c_int {
    0
}

#[cfg(Py_3_14)]
unsafe extern "C" fn construct(
    callable: *mut ffi::PyObject,
    args: *const *mut ffi::PyObject,
    nargsf: usize,
    names: *mut ffi::PyObject,
) -> *mut ffi::PyObject {
    let call = pyo3::get_trampoline_function!(fastcall_cfunction_with_keywords, bind);
    // SAFETY: CPython calls this final class on an attached thread. Removing
    // PEP 590's offset flag yields the FASTCALL frame, retained by the caller.
    // PyO3 catches panics and returns NULL with an exception on failure.
    unsafe { call(callable, args, ffi::PyVectorcall_NARGS(nargsf), names) }
}

#[cfg(Py_3_14)]
unsafe fn bind(
    py: Python<'_>,
    _: *mut ffi::PyObject,
    args: *const *mut ffi::PyObject,
    count: ffi::Py_ssize_t,
    names: *mut ffi::PyObject,
) -> PyResult<*mut ffi::PyObject> {
    use pyo3::impl_::extract_argument::{FunctionDescription, NoVarargs, NoVarkeywords};
    const NEW: FunctionDescription = FunctionDescription {
        cls_name: Some("Configs"),
        func_name: "__new__",
        positional_parameter_names: &["yearfirst", "dayfirst"],
        positional_only_parameters: 0,
        required_positional_parameters: 0,
        keyword_only_parameters: &[],
    };
    let mut values = [None; 2];
    // SAFETY: a non-null PEP 590 names pointer borrows an immutable tuple
    // retained by the caller for the entire call, including without the GIL.
    let names = if !names.is_null() && unsafe { ffi::PyTuple_GET_SIZE(names) } == 0 {
        std::ptr::null_mut()
    } else {
        names
    };
    // PyO3 0.29.3 constructs a slice even for an empty names tuple. Skip
    // extraction for every empty frame, where CPython permits NULL args.
    if count != 0 || !names.is_null() {
        // SAFETY: after normalization at least one argument exists. PEP 590
        // guarantees a non-null, aligned array of count + len(names) live
        // borrowed pointers (zero names for NULL), even for keyword-only
        // calls. The caller retains them until return. No borrow escapes
        // this call and each thread writes only its own two output slots.
        unsafe {
            NEW.extract_arguments_fastcall::<NoVarargs, NoVarkeywords>(
                py,
                args,
                count,
                names,
                &mut values,
            )?;
        }
    }
    let config = Configs::new(values[0].as_deref(), values[1].as_deref())?;
    // Transfer the new reference to CPython only after successful allocation.
    Ok(Bound::new(py, config)?.into_ptr())
}

pub(super) fn verify(py: Python<'_>) -> PyResult<()> {
    let class = py.get_type::<Configs>();
    // SAFETY: class retains the ready type throughout these read-only queries.
    // No slot is mutated or borrowed beyond the lifetime of the class.
    let (flags, init, vector) = unsafe {
        (
            ffi::PyType_GetFlags(class.as_type_ptr()),
            ffi::PyType_GetSlot(class.as_type_ptr(), ffi::Py_tp_init),
            ffi::PyVectorcall_Function(class.as_ptr()),
        )
    };
    #[cfg(Py_3_14)]
    let vector_ok = vector.is_some_and(|call| call as *const () == construct as *const ());
    #[cfg(not(Py_3_14))]
    let vector_ok = vector.is_none();
    if flags & ffi::Py_TPFLAGS_IMMUTABLETYPE == 0
        || init != noop_init as ffi::initproc as _
        || !vector_ok
    {
        return Err(crate::error_context::runtime(
            "Configs type registration is incomplete",
        ));
    }
    Ok(())
}
