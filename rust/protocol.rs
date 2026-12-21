//! Install checked CPython descriptors and numeric slots for Delta.
//!
//! Direct arithmetic methods retain their own operand contract even when CPython
//! numeric slots perform reflected dispatch. PyO3 owns allocation and payloads;
//! static descriptor tables retain names, documentation and callbacks for their
//! full lifetime. Every unsafe callback states its CPython preconditions.

use crate::delta::Delta;
use pyo3::PyTypeInfo;

use pyo3::ffi;
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{
    PyBool, PyDate, PyDateTime, PyDelta, PyDeltaAccess, PyDict, PyString, PyTuple, PyType,
};
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::ptr;
use std::sync::OnceLock;
static ORIGINAL_NEW: OnceLock<ffi::newfunc> = OnceLock::new();

/// Recognize the original Delta allocation slot without invoking Python hooks.
/// Pickle can use NEWOBJ only when that slot accepts complete native payloads.
pub(crate) fn uses_native_new(class: &Bound<'_, PyType>) -> bool {
    #[cfg(Py_GIL_DISABLED)]
    {
        // Use the public C API for a possibly mutable subclass. This does not
        // assert that a Python attachment is a lock on that subclass.
        let slot = unsafe { ffi::PyType_GetSlot(class.as_type_ptr(), ffi::Py_tp_new) };
        slot == allocate as *const () as *mut std::ffi::c_void
    }
    #[cfg(not(Py_GIL_DISABLED))]
    // SAFETY: The owned ready type is read while attached. A Python __new__
    // override replaces this slot and therefore selects explicit reconstruction.
    unsafe {
        (*class.as_type_ptr())
            .tp_new
            .is_some_and(|slot| slot as *const () == allocate as *const ())
    }
}

/// Allocate a complete Delta through the pinned PyO3 initializer.
/// # Safety
/// The caller must hold the interpreter's live exact Delta class (numeric
/// dispatch and bulk), or a verified subtype (state restoration). PyO3 owns
/// subtype dict and weakref initialization. The result owns one reference.
#[inline(always)]
pub(crate) unsafe fn new_delta(
    py: Python<'_>,
    value: Delta,
    class: *mut ffi::PyTypeObject,
) -> PyResult<*mut ffi::PyObject> {
    unsafe {
        pyo3::impl_::pymethods::tp_new_impl::<_, Delta>(
            py,
            pyo3::PyClassInitializer::from(value),
            class,
        )
    }
}

// CPython validates subtype before dispatching tp_new. Exact Delta uses PyO3's
// safe allocator (which calls tp_alloc, not tp_new); subclasses retain PyO3's
// original allocator and its Python subclass dictionary/weakref handling.
/// Allocate exact Delta through PyO3, preserving the original subtype allocator.
///
/// # Safety
/// CPython supplies a live ready subtype, live argument tuple and optional keyword
/// dictionary while attached to Python. Returned owned references follow tp_new
/// ownership rules; panics are translated to RuntimeError.
unsafe extern "C" fn allocate(
    class: *mut ffi::PyTypeObject,
    args: *mut ffi::PyObject,
    kwargs: *mut ffi::PyObject,
) -> *mut ffi::PyObject {
    let py = unsafe { Python::assume_attached() };
    let result = catch_unwind(AssertUnwindSafe(|| {
        // SAFETY: tp_new receives a validated Delta subtype, a live tuple and
        // an optional dict. PyO3 initializes subclass storage via its own slot.
        if class != Delta::type_object_raw(py) {
            let original = ORIGINAL_NEW
                .get()
                .ok_or_else(|| crate::error_context::runtime("Delta allocator is missing"))?;
            // SAFETY: forward the original tp_new arguments unchanged.
            return Ok(unsafe { original(class, args, kwargs) });
        }
        let args = unsafe { Borrowed::from_ptr(py, args).cast_unchecked::<PyTuple>() };
        let kwargs = if kwargs.is_null() {
            None
        } else {
            Some(unsafe { Borrowed::from_ptr(py, kwargs).cast_unchecked::<PyDict>() })
        };
        unsafe {
            new_delta(
                py,
                Delta::construct_tuple_dict(&args, kwargs.as_deref())?,
                class,
            )
        }
    }));
    match result {
        Ok(Ok(value)) => value,
        Ok(Err(error)) => {
            error.restore(py);
            ptr::null_mut()
        }
        Err(_) => {
            crate::error_context::runtime("Rust panic while allocating Delta").restore(py);
            ptr::null_mut()
        }
    }
}

// All state is immutable and already initialized by tp_new.
unsafe extern "C" fn noop_init(
    _: *mut ffi::PyObject,
    _: *mut ffi::PyObject,
    _: *mut ffi::PyObject,
) -> std::ffi::c_int {
    0
}

#[cfg(Py_3_14)]
unsafe extern "C" fn vectorcall_construct(
    callable: *mut ffi::PyObject,
    args: *const *mut ffi::PyObject,
    nargsf: usize,
    kwnames: *mut ffi::PyObject,
) -> *mut ffi::PyObject {
    // SAFETY: CPython invokes this slot on an attached thread.
    let py = unsafe { Python::assume_attached() };
    let result = catch_unwind(AssertUnwindSafe(|| -> PyResult<_> {
        let class = Delta::type_object_raw(py);
        let exact = callable == class.cast();
        // SAFETY: PEP 590 supplies an optional immutable tuple and one live
        // pointer per positional and named argument. Never read the offset cell.
        let count = unsafe { ffi::PyVectorcall_NARGS(nargsf) } as usize;
        let names = if kwnames.is_null() {
            None
        } else {
            // SAFETY: non-null kwnames is a tuple retained by the caller.
            Some(unsafe { Borrowed::from_ptr(py, kwnames).cast_unchecked::<PyTuple>() })
        };
        let owned = |index: usize| {
            // SAFETY: only called for indices in the frame, hence never for
            // null args. Promote each value before any numeric callback.
            unsafe { Borrowed::from_ptr(py, *args.add(index)).to_owned() }
        };
        let positional = (0..count).map(owned);
        let keywords = names
            .iter()
            .flat_map(|names| names.iter())
            .enumerate()
            .map(|(index, key)| (key, owned(count + index)));
        if !exact {
            let tuple = PyTuple::new(py, positional)?;
            let dict = PyDict::new(py);
            for (key, value) in keywords {
                dict.set_item(key, value)?;
            }
            // SAFETY: type's immutable tp_call implements standard new/init
            // dispatch without re-entering the callable's vectorcall slot.
            let call = unsafe { ffi::PyType_Type.tp_call }
                .ok_or_else(|| crate::error_context::runtime("missing type call slot"))?;
            // SAFETY: the subtype and both argument containers remain live.
            return Ok(unsafe { call(callable, tuple.as_ptr(), dict.as_ptr()) });
        }
        let value = Delta::construct_frame(py, count, positional, keywords)?;
        // SAFETY: class is the retained, ready, exact Delta type.
        unsafe { new_delta(py, value, class) }
    }));
    match result {
        Ok(Ok(value)) => value,
        Ok(Err(error)) => {
            error.restore(py);
            ptr::null_mut()
        }
        Err(_) => {
            crate::error_context::runtime("Rust panic while constructing Delta").restore(py);
            ptr::null_mut()
        }
    }
}

// CPython invokes this type's rich-comparison slot with a live Delta receiver
// (possibly a subclass). Direct-method descriptors retain their receiver checks.
/// Implement equality slots while retaining direct-method operand validation.
///
/// # Safety
/// CPython supplies live operands and a Delta receiver for this comparison slot.
/// Borrowed Rust payload references stay inside the attached callback. Returns
/// an owned Python result or null with an active exception.
unsafe extern "C" fn compare(
    receiver: *mut ffi::PyObject,
    other: *mut ffi::PyObject,
    operation: std::ffi::c_int,
) -> *mut ffi::PyObject {
    let py = unsafe { Python::assume_attached() };
    let result = catch_unwind(AssertUnwindSafe(|| -> PyResult<_> {
        let receiver = unsafe { Borrowed::from_ptr(py, receiver).cast_unchecked::<Delta>() };
        let other = unsafe { Borrowed::from_ptr(py, other) };
        if !matches!(operation, ffi::Py_EQ | ffi::Py_NE) {
            return Ok(py.NotImplemented().into_ptr());
        }
        if let Ok(right) = other.cast::<Delta>()
            && ((receiver.is_exact_instance_of::<Delta>() && right.is_exact_instance_of::<Delta>())
                || same_value_semantics(&receiver, &right, operation)?)
        {
            let equal = receiver.get().native_eq(right.get());
            return Ok(PyBool::new(
                py,
                if operation == ffi::Py_EQ {
                    equal
                } else {
                    !equal
                },
            )
            .to_owned()
            .into_ptr());
        }
        if operation == ffi::Py_NE
            && let Some(result) = inherited_inequality(&receiver, &other)?
        {
            return Ok(result.into_ptr());
        }
        Ok(py.NotImplemented().into_ptr())
    }));
    match result {
        Ok(Ok(value)) => value,
        Ok(Err(error)) => {
            error.restore(py);
            ptr::null_mut()
        }
        Err(_) => {
            crate::error_context::runtime("Rust panic while comparing Delta").restore(py);
            ptr::null_mut()
        }
    }
}

/// Check current comparison/hash slots before applying Delta's field equality.
/// Ordering-only overrides are allowed; custom equality or hashing is not assumed.
/// Match object.__ne__ for a child that supplies its own equality.
/// Explicit child __ne__ is dispatched by Python before this inherited method.
/// # Errors
/// Preserves equality callbacks and truth-conversion errors, including non-bool results.
#[inline(never)]
pub(crate) fn inherited_inequality<'py>(
    receiver: &Bound<'py, Delta>,
    other: &Bound<'py, PyAny>,
) -> PyResult<Option<Bound<'py, PyAny>>> {
    if receiver.is_exact_instance_of::<Delta>() {
        return Ok(None);
    }
    let py = receiver.py();
    let actual = receiver.get_type();
    let base = py.get_type::<Delta>();
    // Special methods are looked up in the real MRO, bypassing instance and
    // metaclass __getattribute__. Retain the tuple before descriptor callbacks.
    let mro = actual_mro(&actual)?;
    let mut equality = None;
    for ancestor in mro.cast::<PyTuple>()?.iter() {
        let ancestor = ancestor.cast::<PyType>()?;
        // Reaching Delta proves no ancestor supplied a different equality.
        // Avoid looking up its descriptor again for ordinary inherited children.
        if ancestor.is(&base) {
            return Ok(None);
        }
        if let Some(entry) = type_namespace(ancestor)?.get_item(pyo3::intern!(py, "__eq__"))? {
            equality = Some(entry);
            break;
        }
    }
    let equality = equality
        .ok_or_else(|| crate::error_context::runtime("Delta equality descriptor is missing"))?;
    if equality.is(py
        .get_type::<Delta>()
        .getattr(pyo3::intern!(py, "__eq__"))
        .map_err(crate::error_context::external)?)
    {
        return Ok(None);
    }
    // Bind arbitrary descriptors exactly like special-method dispatch. Plain
    // Python functions can skip an otherwise temporary bound-method object.
    let result = if unsafe { ffi::PyFunction_Check(equality.as_ptr()) != 0 } {
        equality
            .call1((receiver, other))
            .map_err(crate::error_context::external)?
    } else {
        let bound = bind_descriptor(&equality, receiver.as_any(), &actual)
            .map_err(crate::error_context::external)?;
        bound
            .call1((other,))
            .map_err(crate::error_context::external)?
    };
    if result.is(py.NotImplemented()) {
        return Ok(Some(result));
    }
    Ok(Some(
        PyBool::new(
            py,
            !result.is_truthy().map_err(crate::error_context::external)?,
        )
        .to_owned()
        .into_any(),
    ))
}

pub(crate) fn same_value_semantics(
    receiver: &Bound<'_, Delta>,
    other: &Bound<'_, Delta>,
    operation: std::ffi::c_int,
) -> PyResult<bool> {
    let py = receiver.py();
    let base = py.get_type::<Delta>();
    for class in [receiver.get_type(), other.get_type()] {
        #[cfg(Py_GIL_DISABLED)]
        {
            // The immutable exact base needs no mutable-slot inspection. A
            // subclass uses actual owned method definitions rather than racing
            // its live comparison/hash slots for a speculative shortcut.
            if !class.is(&base) && !inherits_value_methods(&class, &base, operation)? {
                return Ok(false);
            }
        }
        #[cfg(not(Py_GIL_DISABLED))]
        {
            let actual = class.as_type_ptr();
            let base_pointer = base.as_type_ptr();
            // SAFETY: Both owned ready types remain live under the GIL; reading
            // their slots invokes no metaclass hooks or user comparison methods.
            let (hash, comparison, base_hash, base_comparison) = unsafe {
                (
                    (*actual).tp_hash.map(|slot| slot as *const ()),
                    (*actual).tp_richcompare.map(|slot| slot as *const ()),
                    (*base_pointer).tp_hash.map(|slot| slot as *const ()),
                    (*base_pointer).tp_richcompare.map(|slot| slot as *const ()),
                )
            };
            if hash == base_hash && comparison == base_comparison {
                continue;
            }
            if !inherits_value_methods(&class, &base, operation)? {
                return Ok(false);
            }
        }
    }
    Ok(true)
}

/// Own a ready type's live namespace without invoking Python metaclass hooks.
#[inline]
fn type_namespace<'py>(class: &Bound<'py, PyType>) -> PyResult<Bound<'py, PyDict>> {
    let py = class.py();
    #[cfg(not(Py_GIL_DISABLED))]
    {
        // SAFETY: the live ready type owns its actual dictionary when this public
        // field is set. CPython may store builtin dictionaries per interpreter.
        let direct = unsafe { (*class.as_type_ptr()).tp_dict };
        if !direct.is_null() {
            return unsafe { Bound::from_borrowed_ptr(py, direct) }
                .cast_into::<PyDict>()
                .map_err(PyErr::from);
        }
    }
    // SAFETY: the ready type is retained and the API returns a new reference.
    unsafe { Bound::from_owned_ptr_or_err(py, ffi::PyType_GetDict(class.as_type_ptr())) }
        .and_then(|value| value.cast_into::<PyDict>().map_err(PyErr::from))
}

/// Retain the actual MRO without accepting a metaclass's replacement property.
///
/// The builtin type descriptor owns CPython's metadata lookup on t builds;
/// ordinary builds retain their direct, GIL-protected ready-type shortcut.
fn actual_mro<'py>(class: &Bound<'py, PyType>) -> PyResult<Bound<'py, PyTuple>> {
    let py = class.py();
    #[cfg(not(Py_GIL_DISABLED))]
    {
        // SAFETY: a live ready type owns its MRO under the conventional GIL.
        if let Some(mro) =
            unsafe { Bound::from_borrowed_ptr_or_opt(py, (*class.as_type_ptr()).tp_mro) }
        {
            return mro.cast_into::<PyTuple>().map_err(PyErr::from);
        }
    }
    static DESCRIPTOR: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
    let descriptor = crate::python_cache::get_or_prepare(&DESCRIPTOR, py, || {
        type_namespace(&py.get_type::<PyType>())?
            .get_item(pyo3::intern!(py, "__mro__"))?
            .map(Bound::unbind)
            .ok_or_else(|| crate::error_context::runtime("builtin type MRO descriptor is missing"))
    })?;
    descriptor
        .bind(py)
        .call_method1("__get__", (class, py.get_type::<PyType>()))?
        .cast_into::<PyTuple>()
        .map_err(PyErr::from)
}

// Use the synchronized slot reader for mutable types on free-threaded builds.
macro_rules! type_slot {
    ($name:ident, $slot:ident, $field:ident $(.$nested:ident)?, $signature:ty) => {
        /// Read the named slot from a live ready type on an attached thread.
        ///
        /// # Safety
        /// The caller owns a reference to the type or an instance of it.
        #[inline(always)]
        pub(crate) unsafe fn $name(kind: *mut ffi::PyTypeObject) -> Option<$signature> {
            #[cfg(Py_GIL_DISABLED)]
            {
                let slot = unsafe { ffi::PyType_GetSlot(kind, ffi::$slot) };
                if slot.is_null() {
                    None
                } else {
                    // SAFETY: CPython's slot ID fixes the callback signature.
                    Some(unsafe { std::mem::transmute::<*mut std::ffi::c_void, $signature>(slot) })
                }
            }
            #[cfg(not(Py_GIL_DISABLED))]
            // SAFETY: the caller retains the ready type and holds the GIL.
            unsafe {
                (*kind).$field$(.as_ref()?.$nested)?
            }
        }
    };
}

type_slot!(
    addition_slot,
    Py_nb_add,
    tp_as_number.nb_add,
    ffi::binaryfunc
);
type_slot!(
    comparison_slot,
    Py_tp_richcompare,
    tp_richcompare,
    ffi::richcmpfunc
);
type_slot!(
    descriptor_slot,
    Py_tp_descr_get,
    tp_descr_get,
    ffi::descrgetfunc
);

fn descriptor_get(value: &Bound<'_, PyAny>) -> Option<ffi::descrgetfunc> {
    // SAFETY: the retained descriptor keeps its actual type live.
    unsafe { descriptor_slot(ffi::Py_TYPE(value.as_ptr())) }
}

/// Reuse fixed lookup keys without caching any mutable method definition.
#[inline]
fn method_key<'py>(py: Python<'py>, name: &str) -> Bound<'py, PyString> {
    match name {
        "__getstate__" => pyo3::intern!(py, "__getstate__").clone(),
        "__setstate__" => pyo3::intern!(py, "__setstate__").clone(),
        "__reduce__" => pyo3::intern!(py, "__reduce__").clone(),
        "__reduce_ex__" => pyo3::intern!(py, "__reduce_ex__").clone(),
        "__add__" => pyo3::intern!(py, "__add__").clone(),
        "__sub__" => pyo3::intern!(py, "__sub__").clone(),
        "__eq__" => pyo3::intern!(py, "__eq__").clone(),
        "__ne__" => pyo3::intern!(py, "__ne__").clone(),
        "__hash__" => pyo3::intern!(py, "__hash__").clone(),
        "utcoffset" => pyo3::intern!(py, "utcoffset").clone(),
        "fromutc" => pyo3::intern!(py, "fromutc").clone(),
        "key" => pyo3::intern!(py, "key").clone(),
        "dst" => pyo3::intern!(py, "dst").clone(),
        "tzname" => pyo3::intern!(py, "tzname").clone(),
        "__getattribute__" => pyo3::intern!(py, "__getattribute__").clone(),
        "__getattr__" => pyo3::intern!(py, "__getattr__").clone(),
        "__dict__" => pyo3::intern!(py, "__dict__").clone(),
        "_unpickle" => pyo3::intern!(py, "_unpickle").clone(),
        _ => PyString::new(py, name),
    }
}

/// Check live inherited methods and locate instance storage in one MRO pass.
///
/// # Errors
/// Propagates actual metadata allocation/read failures. Owned namespaces keep
/// their entries alive on both ordinary and free-threaded interpreters.
pub(crate) fn inherited_methods<'py>(
    class: &Bound<'py, PyType>,
    base: &Bound<'_, PyType>,
    names: &[&str],
) -> PyResult<(bool, Option<Bound<'py, PyAny>>)> {
    let py = class.py();
    let mut storage = None;
    for ancestor in actual_mro(class)?.iter() {
        if ancestor.is(base) {
            return Ok((true, storage));
        }
        let namespace = type_namespace(ancestor.cast::<PyType>()?)?;
        if storage.is_none() {
            storage = namespace.get_item(pyo3::intern!(py, "__dict__"))?;
        }
        for name in names {
            let key = method_key(py, name);
            if let Some(method) = namespace.get_item(&key)? {
                let original = type_namespace(base)?.get_item(&key)?;
                if original.is_none_or(|original| !method.is(&original)) {
                    return Ok((false, None));
                }
            }
        }
    }
    Ok((false, None))
}

/// Read a special-method definition from the real MRO, bypassing metaclass hooks.
///
/// # Errors
/// Propagates allocation errors; retained MRO and dictionary entries stay owned.
pub(crate) fn method_definition<'py>(
    class: &Bound<'py, PyType>,
    name: &str,
) -> PyResult<Option<Bound<'py, PyAny>>> {
    let py = class.py();
    let key = method_key(py, name);
    let mro = actual_mro(class)?;
    for base in mro.cast::<PyTuple>()?.iter() {
        let base = base.cast::<PyType>()?;
        if let Some(method) = type_namespace(base)?.get_item(&key)? {
            return Ok(Some(method));
        }
    }
    Ok(None)
}

/// Bind an already-owned descriptor to its real receiver and actual type.
/// The caller retains the definition through use of the returned value.
/// # Errors
/// Preserves the actual binding callback's exception.
#[inline]
pub(crate) fn bind_descriptor<'py>(
    definition: &Bound<'py, PyAny>,
    receiver: &Bound<'py, PyAny>,
    actual: &Bound<'py, PyType>,
) -> PyResult<Bound<'py, PyAny>> {
    if let Some(get) = descriptor_get(definition) {
        // SAFETY: all three arguments are retained Python objects. The slot
        // returns an owned reference and remains live through its definition.
        unsafe {
            Bound::from_owned_ptr_or_err(
                receiver.py(),
                get(definition.as_ptr(), receiver.as_ptr(), actual.as_ptr()),
            )
        }
    } else {
        Ok(definition.clone())
    }
}

/// Execute a real special-method descriptor without consulting instance aliases.
///
/// # Errors
/// Keeps the descriptor binding and callback's original exception.
pub(crate) fn call_special<'py>(
    receiver: &Bound<'py, PyAny>,
    name: &str,
    other: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let actual = receiver.get_type();
    let definition = method_definition(&actual, name)?
        .ok_or_else(|| crate::error_context::type_error("arithmetic method is not defined"))?;
    if unsafe { ffi::PyFunction_Check(definition.as_ptr()) != 0 } {
        return definition
            .call1((receiver, other))
            .map_err(crate::error_context::external);
    }
    let bound =
        bind_descriptor(&definition, receiver, &actual).map_err(crate::error_context::external)?;
    bound
        .call1((other,))
        .map_err(crate::error_context::external)
}

/// Inspect only the relevant live inherited definitions, retaining their owners.
/// # Errors
/// Preserves type/attribute errors; retained MRO and entries survive callbacks.
#[inline(never)]
fn inherits_value_methods<'py>(
    class: &Bound<'py, PyType>,
    base: &Bound<'py, PyType>,
    operation: std::ffi::c_int,
) -> PyResult<bool> {
    // SAFETY: ready types own their MRO and namespace. Own the MRO tuple and
    // each selected entry before any later descriptor lookup can run Python.
    let mro = actual_mro(class)?;
    let names = ["__eq__", "__ne__", "__hash__"];
    let mut found = [false; 3];
    // Equality has no responsibility for a separate inequality override.
    if operation == ffi::Py_EQ {
        found[1] = true;
    }
    for ancestor in mro.iter() {
        let ancestor = ancestor.cast::<PyType>()?;
        if ancestor.is(base) {
            return Ok(true);
        }
        let namespace = type_namespace(ancestor)?;
        let mut entries: [Option<Bound<'py, PyAny>>; 3] = [None, None, None];
        for (index, name) in names.iter().enumerate() {
            if !found[index] {
                // PyO3's dictionary lookup retains the selected value on t too.
                // Unrelated attributes need no decoding or dictionary snapshot.
                entries[index] = namespace.get_item(method_key(class.py(), name))?;
            }
        }
        // All selected definitions are owned before any descriptor lookup.
        for (index, entry) in entries.into_iter().enumerate() {
            if let Some(entry) = entry {
                // Disabling hashing does not change inherited value equality.
                // A real custom hash retains the existing conservative rule.
                if index == 2 && entry.is_none() {
                    found[index] = true;
                    continue;
                }
                if !entry.is(base
                    .getattr(names[index])
                    .map_err(crate::error_context::external)?)
                {
                    return Ok(false);
                }
                found[index] = true;
            }
        }
        if found.iter().all(|value| *value) {
            return Ok(true);
        }
    }
    Ok(false)
}

/// Call one checked direct arithmetic method using its fixed operation index.
///
/// # Safety
/// METH_O supplies live receiver/operand pointers while attached to Python.
/// CPython's method descriptor has checked the actual Delta receiver type;
/// 0..=3 select add, reflected add, subtract and reflected subtract.
unsafe fn direct(
    receiver: *mut ffi::PyObject,
    other: *mut ffi::PyObject,
    operation: usize,
) -> *mut ffi::PyObject {
    // CPython calls METH_O with non-null live objects and an attached thread.
    // Borrowed references stay within the complete callback. CPython keeps
    // both objects alive. The method descriptor checks its d_type receiver before
    // invoking METH_O, including an explicit Delta.__add__(receiver, operand).
    let py = unsafe { Python::assume_attached() };
    let outcome = catch_unwind(AssertUnwindSafe(|| -> PyResult<_> {
        let receiver = unsafe { Borrowed::from_ptr(py, receiver) };
        let other = unsafe { Borrowed::from_ptr(py, other) };
        // SAFETY: this callback is installed only in Delta's METH_O descriptors;
        // their actual-subtype check precedes entry and rejects forged receivers.
        let checked = unsafe { receiver.cast_unchecked::<Delta>() };
        let value = checked.get();
        match operation {
            0 => value.__add__(&other),
            1 => value.__radd__(&other),
            2 => value.__sub__(&other),
            _ => value.__rsub__(&other),
        }
        .map(Bound::into_ptr)
    }));
    let result = match outcome {
        Ok(result) => result,
        Err(_) => Err(crate::error_context::runtime(
            "Rust panic while calling Delta arithmetic",
        )),
    };
    match result {
        Ok(value) => value,
        Err(error) => {
            // METH_O keeps both arguments alive even when a callback mutates a container.
            let other = unsafe { Borrowed::from_ptr(py, other) };
            crate::error_context::argument(
                py,
                error,
                [
                    "Delta.__add__",
                    "Delta.__radd__",
                    "Delta.__sub__",
                    "Delta.__rsub__",
                ][operation],
                "other",
                &other,
            )
            .restore(py);
            ptr::null_mut()
        }
    }
}

macro_rules! callback {
    ($name:ident, $operation:expr) => {
        unsafe extern "C" fn $name(
            receiver: *mut ffi::PyObject,
            other: *mut ffi::PyObject,
        ) -> *mut ffi::PyObject {
            unsafe { direct(receiver, other, $operation) }
        }
    };
}
callback!(add, 0);
callback!(radd, 1);
callback!(sub, 2);
callback!(rsub, 3);

/// Build a readonly method descriptor with process-lifetime name and doc text.
const fn definition(
    name: &'static std::ffi::CStr,
    function: ffi::PyCFunction,
    doc: &'static std::ffi::CStr,
) -> ffi::PyMethodDef {
    ffi::PyMethodDef {
        ml_name: name.as_ptr(),
        ml_meth: ffi::PyMethodDefPointer {
            PyCFunction: function,
        },
        ml_flags: ffi::METH_O | ffi::METH_COEXIST,
        ml_doc: doc.as_ptr(),
    }
}
const METHODS: [ffi::PyMethodDef; 4] = [
    definition(c"__add__", add, c"Apply this Delta to a date/datetime/NumPy datetime64, or combine it with another duration.\n\nParameters\n----------\nother : date | datetime | Delta | timedelta | relativedelta | numpy.datetime64 | numpy.timedelta64\n    Positional-only right-hand operand. NumPy arrays are not supported;\n    unsupported types return NotImplemented.\n\nReturns\n-------\nDelta | date | datetime | NotImplemented\n    - A new base Delta when adding Delta, timedelta, relativedelta, or\n      numpy.timedelta64.\n    - The input's concrete type when adding Python date, datetime, Pydt,\n      or pandas Timestamp.\n    - A naive standard-library datetime when adding numpy.datetime64.\n    - NotImplemented for unsupported operand types.\n\nRaises\n------\nTypeError\n    other uses an unsupported NumPy datetime64 or timedelta64 unit\n    (ps, fs, or as).\nValueError\n    other is NaT, a relativedelta sets weekday or nonzero leapdays, or\n    the adjusted date is invalid or outside the target type's year\n    range (such as year 10000 on date/datetime).\nOverflowError\n    Numeric conversion or internal 64-bit arithmetic overflows.\nException\n    Errors from third-party conversions or custom constructors propagate\n    unchanged.\n\nNotes\n-----\nWhen adding to a date or datetime, Delta replaces absolute fields first,\nadds relative amounts second, and adjusts weekday last. Standard\ndatetime results preserve tzinfo and fold and round sub-microsecond\ntotals once to microseconds (ties to even); Pydt results resolve\nregional local time via Pydt rules (preferring the original offset on\nrepeated times, setting fold=0 when unambiguous, and choosing an\nexisting local time across DST gaps); pandas Timestamp retains\nnanoseconds unless an absolute millisecond or microsecond setting\nreplaces the fractional second. When combining two Deltas, relative\namounts add and right-hand absolute fields take precedence over\nleft-hand settings on the same field."),
    definition(c"__radd__", radd, c"Apply reflected addition (other + self) to a date, duration, or NumPy scalar.\n\nFollows the same date, tzinfo/fold, and duration rules as __add__. In\nan expression other + self, NumPy converts coarse datetime64 units\n(Y, M, W, D) to datetime.date (returning datetime.date) and raises\nTypeError for Y/M timedelta64 before reflected dispatch; calling\nself.__radd__(other) directly returns a naive datetime or Delta,\nrespectively. Direct reflected calls with another Delta return\nNotImplemented.\n\nParameters\n----------\nother : date | datetime | timedelta | relativedelta | numpy.datetime64 | numpy.timedelta64\n    Positional-only left-hand operand. NumPy arrays are not supported;\n    unsupported types return NotImplemented.\n\nReturns\n-------\nDelta | date | datetime | NotImplemented\n    Adjusted date/datetime with the input's concrete type, a new base\n    Delta for duration operands, a naive datetime for direct\n    numpy.datetime64 calls, or NotImplemented.\n\nRaises\n------\nTypeError\n    other uses an unsupported NumPy datetime64 or timedelta64 unit\n    (ps, fs, or as), or NumPy rejects Y/M timedelta64 on the left of +.\nValueError\n    other is NaT, a relativedelta sets weekday or nonzero leapdays, or\n    the adjusted date is invalid or outside the target type's year\n    range (such as year 10000 on date/datetime).\nOverflowError\n    Numeric conversion or internal 64-bit arithmetic overflows.\nException\n    Errors from third-party conversions or custom constructors propagate\n    unchanged."),
    definition(c"__sub__", sub, c"Subtract another duration from this Delta, returning a new base Delta.\n\nSubtracts the right-hand relative amounts from self. Direct calls with\ndates, datetimes, or other unsupported operands return NotImplemented\n(so delta - date raises TypeError; use date - delta instead).\n\nParameters\n----------\nother : timedelta | Delta | relativedelta | numpy.timedelta64\n    Positional-only duration or relative adjustment to subtract. Dates\n    and unsupported types return NotImplemented.\n\nReturns\n-------\nDelta | NotImplemented\n    A new base Delta with subtracted relative amounts and merged\n    absolute fields, or NotImplemented for unsupported operands.\n\nRaises\n------\nTypeError\n    other uses an unsupported NumPy timedelta64 unit (ps, fs, or as), or\n    the - expression fails after NotImplemented.\nValueError\n    other is NaT, or a relativedelta sets weekday or nonzero leapdays.\nOverflowError\n    Subtraction or normalization exceeds the supported 64-bit range.\nException\n    Errors from third-party conversions or custom callbacks propagate\n    unchanged."),
    definition(c"__rsub__", rsub, c"Subtract this Delta from a left-hand date, duration, or NumPy scalar (other - self).\n\nFor dates and datetimes, replaces absolute fields first, subtracts\nrelative amounts second, and adjusts weekday last (standard datetime\npreserves tzinfo and fold; Pydt resolves regional local time via Pydt\nrules). In an expression other - self, NumPy converts coarse datetime64\nunits (Y, M, W, D) to datetime.date (returning datetime.date) and\nraises TypeError for Y/M timedelta64 before reflected dispatch; calling\nself.__rsub__(other) directly returns a naive datetime or Delta,\nrespectively. Direct reflected calls with another Delta return\nNotImplemented.\n\nParameters\n----------\nother : date | datetime | timedelta | relativedelta | numpy.datetime64 | numpy.timedelta64\n    Positional-only left-hand operand. NumPy arrays are not supported;\n    unsupported types return NotImplemented.\n\nReturns\n-------\nDelta | date | datetime | NotImplemented\n    Adjusted date/datetime with the input's concrete type, a new base\n    Delta for duration operands, a naive datetime for direct\n    numpy.datetime64 calls, or NotImplemented.\n\nRaises\n------\nTypeError\n    other uses an unsupported NumPy datetime64 or timedelta64 unit\n    (ps, fs, or as), or NumPy rejects Y/M timedelta64 on the left of -.\nValueError\n    other is NaT, a relativedelta sets weekday or nonzero leapdays, or\n    the adjusted date is invalid or outside the target type's year\n    range (such as year 10000 on date/datetime).\nOverflowError\n    Negation, subtraction, or internal 64-bit arithmetic overflows.\nException\n    Errors from third-party conversions or custom constructors propagate\n    unchanged."),
];

/// Return the immutable value hash through CPython's numeric slot.
///
/// # Safety
/// CPython supplies a live Delta subtype on an attached thread.
unsafe extern "C" fn hash(receiver: *mut ffi::PyObject) -> ffi::Py_hash_t {
    let py = unsafe { Python::assume_attached() };
    catch_unwind(AssertUnwindSafe(|| {
        // SAFETY: tp_hash receives a live Delta or subclass while attached.
        let receiver = unsafe { Borrowed::from_ptr(py, receiver).cast_unchecked::<Delta>() };
        receiver.get().__hash__()
    }))
    .unwrap_or_else(|_| {
        crate::error_context::runtime("Rust panic while hashing Delta").restore(py);
        -1
    })
}

/// Restore the original failure with its true public arithmetic direction.
///
/// # Safety
/// Both raw operands remain owned by the CPython caller and py is attached.
/// This branch must not enlarge the successful numeric slot's inlined body.
#[cold]
#[inline(never)]
unsafe fn restore_binary_error<const SUBTRACT: bool>(
    py: Python<'_>,
    error: PyErr,
    left: *mut ffi::PyObject,
    right: *mut ffi::PyObject,
) -> *mut ffi::PyObject {
    let left = unsafe { Borrowed::from_ptr(py, left) };
    let right = unsafe { Borrowed::from_ptr(py, right) };
    crate::error_context::binary(
        py,
        error,
        match (SUBTRACT, unsafe {
            ffi::PyObject_TypeCheck(left.as_ptr(), py.get_type::<Delta>().as_type_ptr()) == 0
        }) {
            (false, false) => "Delta.__add__",
            (false, true) => "Delta.__radd__",
            (true, false) => "Delta.__sub__",
            (true, true) => "Delta.__rsub__",
        },
        &left,
        &right,
    )
    .restore(py);
    ptr::null_mut()
}

// Numeric slots can receive Delta on either side. Check actual Python types
// before reading either Rust payload; a forged __class__ is never sufficient.
/// Dispatch a numeric add/subtract slot without changing reflected behavior.
///
/// # Safety
/// Both operands are live CPython objects while attached. Actual Python type
/// checks precede any Delta payload access. Returns an owned result or null with
/// an exception; unsupported combinations return owned NotImplemented.
unsafe fn binary<const SUBTRACT: bool>(
    left: *mut ffi::PyObject,
    right: *mut ffi::PyObject,
) -> *mut ffi::PyObject {
    let py = unsafe { Python::assume_attached() };
    let outcome = catch_unwind(AssertUnwindSafe(|| -> PyResult<_> {
        let left = unsafe { Borrowed::from_ptr(py, left) };
        let right = unsafe { Borrowed::from_ptr(py, right) };
        let class = Delta::type_object_raw(py);
        let left_type = left.get_type_ptr();
        let right_type = right.get_type_ptr();
        if left_type == class && right_type == class {
            // SAFETY: both operands have exact Delta storage and the ready
            // class stays live through allocation in this numeric callback.
            unsafe {
                let lhs = left.cast_unchecked::<Delta>();
                let rhs = right.cast_unchecked::<Delta>();
                return new_delta(py, lhs.get().combine(rhs.get(), SUBTRACT)?, class);
            }
        }
        // SAFETY: an initialized datetime API lives for the interpreter lifetime.
        if let Some(datetime_api) = unsafe { ffi::PyDateTimeAPI().as_ref() } {
            let duration_class = datetime_api.DeltaType;
            if (left_type == class && right_type == duration_class)
                || (right_type == class && left_type == duration_class)
            {
                let (delta, duration) = if left_type == class {
                    (left, right)
                } else {
                    (right, left)
                };
                // SAFETY: exact identities above prove both payload layouts.
                let delta = unsafe { delta.cast_unchecked::<Delta>() };
                // SAFETY: exact timedelta needs no subtype precision probe.
                let duration = unsafe { duration.cast_unchecked::<PyDelta>() };
                let result = delta.get().with_duration_parts(
                    i64::from(duration.get_days()),
                    i64::from(duration.get_seconds()),
                    i64::from(duration.get_microseconds()),
                    SUBTRACT,
                    SUBTRACT && right_type == class,
                )?;
                // SAFETY: class is the ready exact Delta type.
                return unsafe { new_delta(py, result, class) };
            }
            let date_class = datetime_api.DateType;
            let datetime_class = datetime_api.DateTimeType;
            let pair = if right_type == class {
                Some((&right, &left, left_type, if SUBTRACT { -1 } else { 1 }))
            } else if left_type == class && !SUBTRACT {
                Some((&left, &right, right_type, 1))
            } else {
                None
            };
            if let Some((delta, other, actual, sign)) = pair {
                let delta = unsafe { delta.cast_unchecked::<Delta>() };
                // Empty Delta returns a checked date subtype unchanged. This
                // includes Pydt, and avoids unrelated foreign-type dispatch.
                // Python's left-hand operation has already had its normal turn;
                // subclass constructors are not called by this identity result.
                if !delta.get().__bool__()
                    && (actual == datetime_class
                        || actual == date_class
                        || unsafe { ffi::PyObject_TypeCheck(other.as_ptr(), date_class) } != 0)
                {
                    if actual != datetime_class
                        && actual != date_class
                        && unsafe { ffi::PyDateTime_GET_YEAR(other.as_ptr()) } == 1
                    {
                        crate::interop::reject_nat(other, "Delta date arithmetic", "other")?;
                    }
                    // SAFETY: other is a live date/datetime subtype under the GIL;
                    // the numeric slot must return an owned reference.
                    return Ok(unsafe { ffi::Py_NewRef(other.as_ptr()) });
                }
                let result = if actual == datetime_class {
                    let datetime = unsafe { other.cast_unchecked::<PyDateTime>() };
                    let fields = delta.get().native_value();
                    // The prepared relative-hour kernel is addition-only. Use
                    // its existing calendar proof and checked fallback unchanged.
                    if !SUBTRACT && let Some(hours) = crate::calendar::batch_hours(&fields) {
                        let movement = if fields.absolute().is_empty() {
                            crate::civil::RelativeDateMove::prepare(&fields, 1)
                        } else {
                            None
                        };
                        crate::interop::apply_builtin_datetime_batch(
                            &fields,
                            false,
                            other,
                            &datetime,
                            sign,
                            Some(hours),
                            movement,
                        )?
                    } else {
                        crate::interop::apply_builtin_datetime_fields(
                            &fields, false, other, &datetime, sign,
                        )?
                    }
                } else if actual == date_class {
                    let date = unsafe { other.cast_unchecked::<PyDate>() };
                    crate::interop::apply_date_only(delta.get(), other, &date, sign)?
                } else {
                    None
                };
                if let Some(result) = result {
                    return Ok(result.into_ptr());
                }
            }
            let duration_pair = if left_type == class
                && unsafe { ffi::PyObject_TypeCheck(right.as_ptr(), duration_class) != 0 }
            {
                Some((&left, &right, false))
            } else if right_type == class
                && unsafe { ffi::PyObject_TypeCheck(left.as_ptr(), duration_class) != 0 }
            {
                Some((&right, &left, SUBTRACT))
            } else {
                None
            };
            if let Some((delta, duration, reverse)) = duration_pair {
                let delta = unsafe { delta.cast_unchecked::<Delta>() };
                let duration = unsafe { duration.cast_unchecked::<PyDelta>() };
                return unsafe {
                    duration_result::<SUBTRACT>(py, delta.get(), &duration, class, reverse)
                };
            }
        }
        unsafe { binary_foreign::<SUBTRACT>(py, left, right, class) }
    }));
    match outcome {
        Ok(Ok(value)) => value,
        Ok(Err(error)) => unsafe { restore_binary_error::<SUBTRACT>(py, error, left, right) },
        Err(_) => {
            crate::error_context::runtime("Rust panic while applying Delta").restore(py);
            ptr::null_mut()
        }
    }
}
/// Combine a genuine timedelta, retaining any pandas nanosecond remainder.
///
/// # Errors
/// Preserves checked final normalization and native result-allocation errors.
/// # Safety
/// The caller proves real duration ancestry and the live ready Delta class;
/// both immutable operands remain owned by the outer C call through completion.
#[inline(never)]
unsafe fn duration_result<const SUBTRACT: bool>(
    py: Python<'_>,
    delta: &Delta,
    duration: &Bound<'_, PyDelta>,
    class: *mut ffi::PyTypeObject,
    reverse: bool,
) -> PyResult<*mut ffi::PyObject> {
    let result = delta.with_duration(duration, SUBTRACT, reverse)?;
    unsafe { new_delta(py, result, class) }
}
/// Dispatch non-exact or foreign operands outside the compact Delta frame.
///
/// # Errors
/// Preserves checked arithmetic and actual conversion or callback failures.
/// Returns an owned result pointer, possibly NotImplemented, on success.
///
/// # Safety
/// Both caller-owned operands remain live on the attached thread. Every payload
/// read retains its original actual-type check; the caller catches any panic.
#[inline(never)]
unsafe fn binary_foreign<'py, const SUBTRACT: bool>(
    py: Python<'py>,
    left: Borrowed<'_, 'py, PyAny>,
    right: Borrowed<'_, 'py, PyAny>,
    class: *mut ffi::PyTypeObject,
) -> PyResult<*mut ffi::PyObject> {
    // Preserve original temporal scalar identity before NumPy item conversion.
    // The exact-type cache qualifies public layout; real subclasses retain the
    // existing reflected protocol below. Both orientations share the ns model.
    if unsafe { ffi::Py_TYPE(left.as_ptr()) } == class
        && let Some(source) = crate::numpy_scalar::exact_delta_scalar(&right, !SUBTRACT)?
    {
        let delta = unsafe { left.cast_unchecked::<Delta>() };
        return delta
            .get()
            .apply_numpy(py, source, SUBTRACT, false, false)
            .map(Bound::into_ptr);
    }
    // Exact native Delta/relativedelta operands bypass the generic date and
    // duration tests. Non-exact objects retain both original instance checks.
    if unsafe { ffi::Py_TYPE(left.as_ptr()) } == class {
        if let Some(fields) = crate::interop::exact_relative_fields(&right)? {
            let delta = unsafe { left.cast_unchecked::<Delta>() };
            return unsafe {
                new_delta(
                    py,
                    delta.get().with_relative_fields(fields, SUBTRACT, false)?,
                    class,
                )
            };
        }
    } else if unsafe { ffi::Py_TYPE(right.as_ptr()) } == class
        && let Some(fields) = crate::interop::exact_relative_fields(&left)?
    {
        let delta = unsafe { right.cast_unchecked::<Delta>() };
        return unsafe {
            new_delta(
                py,
                delta.get().with_relative_fields(fields, SUBTRACT, true)?,
                class,
            )
        };
    }
    let result = if unsafe { ffi::PyObject_TypeCheck(left.as_ptr(), class) } != 0 {
        let value = unsafe { left.cast_unchecked::<Delta>() };
        if SUBTRACT {
            value.get().__sub__(&right)
        } else {
            value.get().__add__(&right)
        }
    } else if unsafe { ffi::PyObject_TypeCheck(right.as_ptr(), class) } != 0 {
        let value = unsafe { right.cast_unchecked::<Delta>() };
        let types = match crate::numpy_scalar::ExactTypes::cached(py) {
            Some(types) => Some(types),
            None => crate::numpy_scalar::ExactTypes::for_value(&left)?,
        };
        if let Some(source) = types
            .map(|types| types.delta_scalar(&left, true))
            .transpose()?
            .flatten()
        {
            if matches!(
                source,
                crate::numpy_scalar::DeltaScalar::Duration {
                    calendar_unit: true,
                    ..
                }
            ) {
                return Ok(py.NotImplemented().into_ptr());
            }
            return value
                .get()
                .apply_numpy(py, source, SUBTRACT, true, true)
                .map(Bound::into_ptr);
        }
        if SUBTRACT {
            value.get().__rsub__(&left)
        } else {
            value.get().__radd__(&left)
        }
    } else {
        Ok(py.NotImplemented().into_bound(py))
    }?;
    Ok(result.into_ptr())
}
/// PyO3's methods retain error context. The slots allocate the base result
/// directly, just like binary arithmetic, even for an inherited unary method.
unsafe extern "C" fn unary<const ABSOLUTE: bool>(
    receiver: *mut ffi::PyObject,
) -> *mut ffi::PyObject {
    // SAFETY: CPython enters the numeric slot while attached.
    let py = unsafe { Python::assume_attached() };
    let result = catch_unwind(AssertUnwindSafe(|| {
        // SAFETY: the unary slot belongs to Delta. Its live receiver is a
        // Delta or subtype, including when called by a wrapper descriptor.
        let value = unsafe { Borrowed::from_ptr(py, receiver).cast_unchecked::<Delta>() };
        let result = if ABSOLUTE {
            Delta::__abs__(&value)?
        } else {
            Delta::__neg__(&value)?
        };
        // SAFETY: each operation returns an exact Delta, never a subtype.
        unsafe { new_delta(py, result, Delta::type_object_raw(py)) }
    }));
    match result {
        Ok(Ok(value)) => value,
        Ok(Err(error)) => {
            error.restore(py);
            ptr::null_mut()
        }
        Err(_) => {
            crate::error_context::runtime("Rust panic in unary Delta arithmetic").restore(py);
            ptr::null_mut()
        }
    }
}

/// Delegate the numeric addition slot to the checked binary dispatcher.
///
/// # Safety
/// Inherits binary's live-operand and attached-thread requirements.
unsafe extern "C" fn number_add(
    left: *mut ffi::PyObject,
    right: *mut ffi::PyObject,
) -> *mut ffi::PyObject {
    unsafe { binary::<false>(left, right) }
}
/// Delegate the numeric subtraction slot to the checked binary dispatcher.
///
/// # Safety
/// Inherits binary's live-operand and attached-thread requirements.
unsafe extern "C" fn number_sub(
    left: *mut ffi::PyObject,
    right: *mut ffi::PyObject,
) -> *mut ffi::PyObject {
    unsafe { binary::<true>(left, right) }
}

/// PyO3 0.29.3 generates a single method collector for #[pymethods].
/// Scope the #[pyclass] crate path to Delta so only its collector adds the
/// METH_O definitions missing from PyO3's public method constructors.
/// All class layout, allocation and freezing remain with PyO3.
pub(crate) mod delta_type {
    pub use pyo3::*;
    pub mod impl_ {
        pub use pyo3::impl_::*;
        pub mod pyclass {
            use crate::delta::Delta;
            pub use pyo3::impl_::pyclass::*;

            pub trait PyMethods {
                fn py_methods(self) -> &'static PyClassItems;
            }

            impl PyMethods for PyClassImplCollector<Delta> {
                fn py_methods(self) -> &'static PyClassItems {
                    static ITEMS: std::sync::OnceLock<&PyClassItems> = std::sync::OnceLock::new();
                    ITEMS.get_or_init(|| {
                        let generated = pyo3::impl_::pyclass::PyMethods::py_methods(self);
                        crate::protocol::delta_items(generated)
                    })
                }
            }
        }
    }
}

/// Assemble the method table and slots together, before PyType_FromSpec.
/// CPython retains method pointers, so all tables live for the process,
/// just like PyO3's generated static definitions. No Python values are cached.
fn delta_items(
    generated: &pyo3::impl_::pyclass::PyClassItems,
) -> &'static pyo3::impl_::pyclass::PyClassItems {
    use pyo3::impl_::{pyclass::PyClassItems, pymethods::PyMethodDefType};
    let mut methods = METHODS.to_vec();
    let mut attributes = Vec::new();
    for &item in generated.methods {
        match item {
            PyMethodDefType::Method(method) => methods.push(method.into_raw()),
            _ => attributes.push(item),
        }
    }
    // METH_COEXIST keeps the direct descriptors alongside nb_add/nb_subtract.
    methods.push(ffi::PyMethodDef::zeroed());
    let mut slots = generated.slots.to_vec();
    for slot in &mut slots {
        slot.pfunc = match slot.slot {
            ffi::Py_nb_negative => unary::<false> as ffi::unaryfunc as _,
            ffi::Py_nb_absolute => unary::<true> as ffi::unaryfunc as _,
            ffi::Py_tp_hash => hash as ffi::hashfunc as _,
            ffi::Py_tp_richcompare => compare as ffi::richcmpfunc as _,
            ffi::Py_tp_new => {
                // SAFETY: PyO3 emits the constructor as a Py_tp_new slot,
                // whose non-null function pointer has exactly the newfunc ABI.
                let original = unsafe {
                    std::mem::transmute::<*mut std::ffi::c_void, ffi::newfunc>(slot.pfunc)
                };
                let _ = ORIGINAL_NEW.set(original);
                allocate as ffi::newfunc as _
            }
            ffi::Py_tp_init => noop_init as ffi::initproc as _,
            _ => continue,
        };
    }
    #[cfg(Py_3_14)]
    slots.push(ffi::PyType_Slot {
        slot: ffi::Py_tp_vectorcall,
        pfunc: vectorcall_construct as ffi::vectorcallfunc as _,
    });
    // The four direct Rust methods intentionally live outside #[pymethods],
    // so these two numeric slots are additions, not generated replacements.
    slots.push(ffi::PyType_Slot {
        slot: ffi::Py_nb_add,
        pfunc: number_add as ffi::binaryfunc as _,
    });
    slots.push(ffi::PyType_Slot {
        slot: ffi::Py_nb_subtract,
        pfunc: number_sub as ffi::binaryfunc as _,
    });
    slots.push(ffi::PyType_Slot {
        slot: ffi::Py_tp_methods,
        pfunc: methods.leak().as_mut_ptr().cast(),
    });
    Box::leak(Box::new(PyClassItems {
        methods: attributes.leak(),
        slots: slots.leak(),
    }))
}

/// Registration is complete at add_class. Only verify the frozen type here.
pub fn install(module: &Bound<'_, PyModule>) -> PyResult<()> {
    let class = module.py().get_type::<Delta>();
    // SAFETY: the owned ready class is retained for the read-only slot checks.
    let frozen =
        unsafe { ffi::PyType_GetFlags(class.as_type_ptr()) & ffi::Py_TPFLAGS_IMMUTABLETYPE != 0 };
    // SAFETY: read only the live frozen class, never patch its slots.
    let add = unsafe { addition_slot(class.as_type_ptr()) };
    // SAFETY: class is a ready type retained across the query.
    let init = unsafe { ffi::PyType_GetSlot(class.as_type_ptr(), ffi::Py_tp_init) };
    // SAFETY: class owns the callable throughout this query.
    let vector = unsafe { ffi::PyVectorcall_Function(class.as_ptr()) };
    #[cfg(Py_3_14)]
    let vector_ok =
        vector.is_some_and(|call| call as *const () == vectorcall_construct as *const ());
    #[cfg(not(Py_3_14))]
    let vector_ok = vector.is_none();
    if !add.is_some_and(|slot| slot as *const () == number_add as *const ())
        || !vector_ok
        || init != noop_init as ffi::initproc as _
        || !frozen
        || ORIGINAL_NEW.get().is_none()
        || !uses_native_new(&class)
    {
        return Err(crate::error_context::runtime(
            "Delta type registration is incomplete",
        ));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use pyo3::impl_::pyclass::PyClassImpl;

    #[test]
    fn delta_has_direct_methods_and_numeric_slots_before_type_creation() {
        // Inspect exactly what PyO3 passes to its type builder, without importing
        // the module or running install. A post-freeze patch cannot satisfy this.
        const { assert!(Delta::IS_IMMUTABLE_TYPE) };
        let slots: Vec<_> = Delta::items_iter().flat_map(|items| items.slots).collect();
        #[cfg(not(Py_3_14))]
        assert!(!slots.iter().any(|slot| slot.slot == 82));
        for (id, callback) in [
            (
                ffi::Py_tp_init,
                noop_init as ffi::initproc as *mut std::ffi::c_void,
            ),
            #[cfg(Py_3_14)]
            (
                ffi::Py_tp_vectorcall,
                vectorcall_construct as ffi::vectorcallfunc as _,
            ),
            (
                ffi::Py_nb_add,
                number_add as ffi::binaryfunc as *mut std::ffi::c_void,
            ),
            (ffi::Py_nb_subtract, number_sub as ffi::binaryfunc as _),
            (ffi::Py_nb_negative, unary::<false> as ffi::unaryfunc as _),
            (ffi::Py_nb_absolute, unary::<true> as ffi::unaryfunc as _),
            (ffi::Py_tp_hash, hash as ffi::hashfunc as _),
            (ffi::Py_tp_richcompare, compare as ffi::richcmpfunc as _),
            (ffi::Py_tp_new, allocate as ffi::newfunc as _),
        ] {
            assert_eq!(slots.iter().filter(|s| s.slot == id).count(), 1);
            assert!(
                slots.iter().any(|s| s.slot == id && s.pfunc == callback),
                "missing Delta slot {id}"
            );
        }
        let tables: Vec<_> = slots
            .iter()
            .filter(|slot| slot.slot == ffi::Py_tp_methods)
            .collect();
        assert_eq!(tables.len(), 1);
        assert!(!tables[0].pfunc.is_null());
        // SAFETY: delta_items starts the static method table with the four
        // arithmetic entries, followed by all generated methods and a sentinel.
        let direct = unsafe { &*tables[0].pfunc.cast::<[ffi::PyMethodDef; 4]>() };
        for (method, expected) in direct.iter().zip(METHODS) {
            // SAFETY: both names point to static NUL-terminated C strings.
            unsafe {
                assert_eq!(
                    std::ffi::CStr::from_ptr(method.ml_name),
                    std::ffi::CStr::from_ptr(expected.ml_name)
                );
            }
            assert!(method.ml_meth == expected.ml_meth);
            assert_eq!(method.ml_flags, ffi::METH_O | ffi::METH_COEXIST);
        }
    }
}
