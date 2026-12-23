//! Storage-free descriptors for the public Python subclass.
//! Bind the frame first. Each operation then chooses when to read its operands.
use super::boundary::RoundingMode;
use super::inputs::{FieldIndex, Integer};
use super::movement::MoveKind;
use super::state::{CLASS, DEFAULT_FROMDATETIME, DEFAULT_TIMETUPLE};
use super::{
    arithmetic, boundary, calendar, create, epoch, fields, movement, time_output, timezone,
};
use crate::error_context::{argument, external, runtime, type_error};
use crate::parser::Truth;
use pyo3::exceptions::{PyTypeError, PyUnicodeEncodeError};
use pyo3::prelude::*;
use pyo3::types::PyDateAccess;
use pyo3::types::{
    PyByteArray, PyBytes, PyDate, PyDateTime, PyDict, PyFloat, PyInt, PyString, PyType, PyTzInfo,
};
use pyo3::{Borrowed, IntoPyObjectExt, ffi, intern};
use rstimes_core::opcodes;
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::ptr;

type Object = *mut ffi::PyObject;

#[inline]
fn invoke(call: impl FnOnce(Python<'_>) -> PyResult<Py<PyAny>>) -> Object {
    match catch_unwind(AssertUnwindSafe(|| {
        // SAFETY: all descriptor callbacks run on an attached CPython thread.
        let py = unsafe { Python::assume_attached() };
        match call(py) {
            Ok(result) => result.into_ptr(),
            Err(error) => {
                error.restore(py);
                ptr::null_mut()
            }
        }
    })) {
        Ok(result) => result,
        Err(payload) => {
            // A foreign panic payload can itself panic when dropped.
            std::mem::forget(payload);
            // SAFETY: the interpreter is still attached and the message is static.
            unsafe {
                ffi::PyErr_SetString(ffi::PyExc_RuntimeError, c"Pydt native call failed".as_ptr())
            };
            ptr::null_mut()
        }
    }
}

/// Exact names use the stored UTF-8 view. Subclasses participate in Python
/// equality, including errors raised while comparing a mapping key.
#[inline]
fn keyword_index(key: &Bound<'_, PyString>, parameters: &[&str]) -> PyResult<Option<usize>> {
    if key.is_exact_instance_of::<PyString>() {
        return match key.to_str() {
            Ok(text) => Ok(parameters.iter().position(|&name| name == text)),
            // All parameter names are ASCII. A surrogate cannot match one.
            Err(error) if error.is_instance_of::<PyUnicodeEncodeError>(key.py()) => Ok(None),
            Err(error) => Err(error),
        };
    }
    for (index, &name) in parameters.iter().enumerate() {
        if key.as_any().eq(name)? {
            return Ok(Some(index));
        }
    }
    Ok(None)
}

// SAFETY: caller supplies a CPython FASTCALL frame. The frame owns all names
// and values until the callback returns. Never retain these borrows.
#[inline]
unsafe fn bind<'a, 'py, const N: usize>(
    py: Python<'py>,
    args: *const Object,
    nargs: isize,
    names: Object,
    method: &str,
    parameters: [&str; N],
    required: usize,
) -> PyResult<[Option<Borrowed<'a, 'py, PyAny>>; N]> {
    // SAFETY: non-null kwnames is an immutable tuple owned by the caller.
    let names = if names.is_null() || unsafe { ffi::PyTuple_GET_SIZE(names) } == 0 {
        ptr::null_mut()
    } else {
        names
    };
    let count = if names.is_null() {
        0
    } else {
        // SAFETY: the nonempty tuple is live throughout this frame.
        unsafe { ffi::PyTuple_GET_SIZE(names) as usize }
    };
    let positional = nargs as usize;
    if positional > N {
        return Err(PyTypeError::new_err(format!(
            "Pydt.{method}() takes at most {N} positional arguments ({positional} given)"
        )));
    }
    let total = positional + count;
    let values = if total == 0 {
        &[][..]
    } else {
        // SAFETY: FASTCALL supplies nargs followed by one value per keyword.
        unsafe { std::slice::from_raw_parts(args, total) }
    };
    let mut slots = [None; N];
    for (index, &value) in values.iter().enumerate() {
        let slot = if index < positional {
            index
        } else {
            // SAFETY: this index is within the immutable keyword tuple.
            let key = unsafe {
                Borrowed::<PyAny>::from_ptr(
                    py,
                    ffi::PyTuple_GET_ITEM(names, (index - positional) as isize),
                )
            };
            let key = key.cast::<PyString>()?;
            let Some(slot) = keyword_index(&key, &parameters)? else {
                let preview = crate::error_context::unicode_preview(&key)?;
                return Err(PyTypeError::new_err(format!(
                    "Pydt.{method}() got an unexpected keyword argument {preview}"
                )));
            };
            if slots[slot].is_some() {
                return Err(PyTypeError::new_err(format!(
                    "Pydt.{method}() got multiple values for argument '{}'",
                    parameters[slot]
                )));
            }
            slot
        };
        // SAFETY: frame entries are non-null, strong references held by CPython.
        slots[slot] = Some(unsafe { Borrowed::from_ptr(py, value) });
    }
    for index in 0..required {
        if slots[index].is_none() {
            return Err(PyTypeError::new_err(format!(
                "Pydt.{method}() missing required argument '{}'",
                parameters[index]
            )));
        }
    }
    Ok(slots)
}

// Preserve the extraction notes previously added by the PyO3 wrappers.
// Apply this only at the point of conversion, never while binding the frame.
pub(super) fn named<T>(py: Python<'_>, name: &str, result: PyResult<T>) -> PyResult<T> {
    match result {
        Ok(value) => Ok(value),
        Err(error) if crate::error_context::critical(py, &error)? => Err(error),
        Err(error) => Err(pyo3::impl_::extract_argument::argument_extraction_error(
            py, name, error,
        )),
    }
}

fn field(value: Option<&Bound<'_, PyAny>>) -> PyResult<Option<FieldIndex>> {
    value
        .filter(|v| !v.is_none())
        .map(|v| v.extract())
        .transpose()
}

fn integer(value: Option<&Bound<'_, PyAny>>) -> PyResult<Integer> {
    value.map_or(Ok(Integer(0)), |v| v.extract())
}

pub(super) fn public(py: Python<'_>) -> PyResult<&Bound<'_, PyType>> {
    CLASS
        .get(py)
        .map(|c| c.bind(py))
        .ok_or_else(|| runtime("Pydt not registered"))
}

fn zone<'py>(py: Python<'py>, value: Option<&Bound<'py, PyAny>>) -> PyResult<Bound<'py, PyAny>> {
    match value {
        Some(v) if !v.is_none() => epoch::resolve_zone(v),
        _ => Ok(py.None().into_bound(py)),
    }
}

pub(super) fn local_timezone(py: Python<'_>) -> PyResult<Bound<'_, PyAny>> {
    let dict = super::state::registration(py)?.namespace.bind(py);
    let key = intern!(py, "_local_timezone");
    let mut result = ptr::null_mut();
    // SAFETY: both inputs are live. On success CPython returns one owned reference.
    match unsafe { ffi::PyDict_GetItemRef(dict.as_ptr(), key.as_ptr(), &mut result) } {
        // SAFETY: status one transfers ownership of the non-null result.
        1 => unsafe { Bound::<PyAny>::from_owned_ptr(py, result) }.call0(),
        0 => Err(pyo3::exceptions::PyNameError::new_err(
            "name '_local_timezone' is not defined",
        )),
        _ => Err(PyErr::fetch(py)),
    }
}

fn from_datetime<'py>(
    class: &Bound<'py, PyType>,
    dt: &Bound<'py, PyAny>,
    tz: Option<&Bound<'py, PyAny>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = class.py();
    let value = dt.cast::<PyDateTime>().map_err(|_| {
        argument(
            py,
            type_error("must be datetime.datetime"),
            "Pydt.fromdatetime",
            "dt",
            dt,
        )
    })?;
    if tz.is_none_or(|v| v.is_none()) {
        if dt.get_type().is(class) {
            return Ok(dt.clone());
        }
        return create::_pydt_copy_datetime(class, value, None, false);
    }
    create::_pydt_copy_datetime(class, value, Some(&zone(py, tz)?), false)
}

/// Bind a retained class attribute as type.__getattribute__ would. The null
/// receiver distinguishes class access from binding to the None singleton.
fn class_attribute<'py>(
    definition: &Bound<'py, PyAny>,
    base: &Bound<'py, PyType>,
) -> PyResult<Bound<'py, PyAny>> {
    // SAFETY: the definition retains its real type. The slot uses the descriptor
    // ABI, borrows both live inputs and returns a new reference or an exception.
    unsafe {
        let Some(get) = crate::protocol::descriptor_slot(ffi::Py_TYPE(definition.as_ptr())) else {
            return Ok(definition.clone());
        };
        Bound::from_owned_ptr_or_err(
            base.py(),
            get(definition.as_ptr(), ptr::null_mut(), base.as_ptr()),
        )
    }
}

/// Saving and restoring Pydt.fromdatetime by assignment puts a bound builtin
/// in the class dictionary. Only the original C method bound to Pydt or a subtype may
/// bypass dispatch and copy into the actual subclass.
fn restored_default(
    bound: &Bound<'_, PyAny>,
    base: &Bound<'_, PyType>,
    original: &Bound<'_, PyAny>,
) -> PyResult<bool> {
    // SAFETY: the checked builtin retains its receiver. Check for null and
    // real type identity before passing the borrowed type to PyType_IsSubtype.
    let current = unsafe {
        if ffi::PyCFunction_Check(bound.as_ptr()) == 0 {
            return Ok(false);
        }
        let receiver = ffi::PyCFunction_GetSelf(bound.as_ptr());
        if receiver.is_null()
            || ffi::PyType_Check(receiver) == 0
            || ffi::PyType_IsSubtype(receiver.cast(), base.as_type_ptr()) == 0
        {
            return Ok(false);
        }
        ffi::PyCFunction_GetFunction(bound.as_ptr())
    };
    let default = class_attribute(original, base)?;
    // SAFETY: the immutable base classmethod descriptor returns a retained
    // builtin. Check its type before reading the function pointer.
    Ok(unsafe {
        ffi::PyCFunction_Check(default.as_ptr()) != 0
            && current
                .zip(ffi::PyCFunction_GetFunction(default.as_ptr()))
                .is_some_and(|(a, b)| ptr::fn_addr_eq(a, b))
    })
}

fn declares_copy_delegate(bound: &Bound<'_, PyAny>) -> PyResult<bool> {
    if crate::protocol::method_definition(&bound.get_type(), "__func__")?.is_some() {
        return Ok(true);
    }
    // For a class factory the lookup above covered its metaclass. Search
    // the factory's own MRO as well, including inherited descriptors.
    if let Ok(class) = bound.cast::<PyType>() {
        return Ok(crate::protocol::method_definition(class, "__func__")?.is_some());
    }
    let py = bound.py();
    // SAFETY: bound is live. GenericGetDict takes a null closure and returns
    // a new reference or an exception, bypassing arbitrary __dict__ hooks.
    let storage = unsafe {
        Bound::<PyAny>::from_owned_ptr_or_err(
            py,
            ffi::PyObject_GenericGetDict(bound.as_ptr(), ptr::null_mut()),
        )
    };
    match storage {
        Ok(dict) => dict.cast::<PyDict>()?.contains(intern!(py, "__func__")),
        Err(error) if error.is_instance_of::<pyo3::exceptions::PyAttributeError>(py) => Ok(false),
        Err(error) => Err(error),
    }
}

pub(super) fn base_copy<'py>(
    class: &Bound<'py, PyType>,
    dt: &Bound<'py, PyDateTime>,
    tz: impl FnOnce() -> PyResult<Option<Bound<'py, PyAny>>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = class.py();
    let base = public(py)?;
    let definition = crate::protocol::method_definition(base, "fromdatetime")?
        .ok_or_else(|| runtime("missing fromdatetime"))?;
    let original = DEFAULT_FROMDATETIME
        .get(py)
        .ok_or_else(|| runtime("missing default fromdatetime"))?
        .bind(py);
    if definition.is(original) {
        return from_datetime(class, dt, tz()?.as_ref());
    }
    let bound = class_attribute(&definition, base).map_err(external)?;
    if restored_default(&bound, base, original)? {
        return from_datetime(class, dt, tz()?.as_ref());
    }
    // Snapshot declarations before a getter can rebind or remove itself.
    let key = intern!(py, "__func__");
    let function = if declares_copy_delegate(&bound).map_err(external)? {
        Some(bound.getattr(key).map_err(external)?)
    } else {
        // Dynamic proxies can still provide a delegate through __getattr__.
        bound.getattr_opt(key).map_err(external)?
    };
    match (function, tz()?) {
        (Some(function), Some(zone)) => function.call1((class, dt, zone)),
        (Some(function), None) => function.call1((class, dt)),
        (None, Some(zone)) => bound.call1((dt, zone)),
        (None, None) => bound.call1((dt,)),
    }
    .map_err(external)
}

fn now<'py>(
    class: &Bound<'py, PyType>,
    tz: Option<&Bound<'py, PyAny>>,
    utc: bool,
) -> PyResult<Bound<'py, PyAny>> {
    let py = class.py();
    let exact = class.is(public(py)?);
    if utc && exact {
        return epoch::_pydt_utcnow(class);
    }
    let target = if utc {
        PyTzInfo::utc(py)?.to_owned().into_any()
    } else {
        zone(py, tz)?
    };
    let datetime = py.get_type::<PyDateTime>();
    if target.is_none()
        || crate::date_input::standard_fixed(&target)
        || crate::host_zone::is_exact_zoneinfo(&target)
    {
        let value = datetime.call_method1(intern!(py, "now"), (&target,))?;
        if exact {
            return create::_pydt_from_instant(value.cast()?);
        }
        return class
            .call_method1(intern!(py, "fromdatetime"), (value,))
            .map_err(external);
    }
    let value = datetime.call_method1(intern!(py, "now"), (PyTzInfo::utc(py)?,))?;
    timezone::_pydt_convert(value.cast()?, &target, None, false, false, Some(class))?
        .ok_or_else(|| runtime("invalid now class"))
}

static PARSER: pyo3::sync::PyOnceLock<Py<PyAny>> = pyo3::sync::PyOnceLock::new();

pub(super) fn register_parser(module: &Bound<'_, PyModule>) -> PyResult<()> {
    crate::python_cache::get_or_prepare(&PARSER, module.py(), || -> PyResult<_> {
        Ok(module.getattr("parse")?.unbind())
    })?;
    Ok(())
}

fn parser(py: Python<'_>) -> PyResult<&Bound<'_, PyAny>> {
    PARSER
        .get(py)
        .map(|f| f.bind(py))
        .ok_or_else(|| runtime("parser not registered"))
}

fn from_seconds<'py>(
    class: &Bound<'py, PyType>,
    value: &Bound<'py, PyAny>,
    tz: Option<&Bound<'py, PyAny>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = class.py();
    let converted;
    let numeric =
        if value.is_exact_instance_of::<PyInt>() || value.is_exact_instance_of::<PyFloat>() {
            value
        } else if crate::numeric::is_bool(value)
            || value.is_instance_of::<PyString>()
            || value.is_instance_of::<PyBytes>()
            || value.is_instance_of::<PyByteArray>()
        {
            return Err(argument(
                py,
                type_error("must be numeric"),
                "Pydt.fromseconds",
                "seconds",
                value,
            ));
        } else if value.is_instance_of::<PyInt>() || value.is_instance_of::<PyFloat>() {
            value
        } else {
            converted = py.get_type::<PyFloat>().call1((value,)).map_err(external)?;
            &converted
        };
    if class.is(public(py)?) {
        return epoch::_pydt_from_seconds(class, numeric, tz.unwrap_or(py.None().bind(py)));
    }
    let kwargs = PyDict::new(py);
    kwargs.set_item("dtclass", class)?;
    let result = parser(py)?.call((numeric,), Some(&kwargs))?;
    with_zone(result, tz)
}

fn with_zone<'py>(
    value: Bound<'py, PyAny>,
    tz: Option<&Bound<'py, PyAny>>,
) -> PyResult<Bound<'py, PyAny>> {
    if tz.is_none_or(|v| v.is_none()) {
        return Ok(value);
    }
    epoch::replace_zone(&value, || zone(value.py(), tz))
}

fn ordinary(value: &Bound<'_, PyDateTime>) -> PyResult<bool> {
    if !super::is_exact(value) {
        return Ok(false);
    }
    let py = value.py();
    let class = public(py)?;
    let key = intern!(py, "timetuple");
    let current = class.getattr(key)?;
    if !DEFAULT_TIMETUPLE
        .get(py)
        .is_some_and(|f| current.is(f.bind(py)))
    {
        return Ok(false);
    }
    let dict = value.getattr(intern!(py, "__dict__"))?;
    if let Ok(exact) = dict.cast_exact::<PyDict>() {
        return Ok(!exact.contains(key)?);
    }
    Ok(!dict.contains(key)?)
}

// Keep the C signature, flags and function pointer in the same expansion.
// The CPython descriptors validate the receiver before entering these callbacks.
macro_rules! simple {
    ($name:ident,$flags:expr,$doc:literal,|$py:ident,$receiver:ident:$kind:ty| $body:expr) => {{
        unsafe extern "C" fn call(raw: Object, _unused: Object) -> Object {
            invoke(|$py| {
                // SAFETY: CPython retains this receiver for the entire callback.
                let owner = unsafe { Borrowed::<PyAny>::from_ptr($py, raw) };
                let $receiver = &*owner.cast::<$kind>()?;
                let run = || -> PyResult<_> { ($body).into_py_any($py) };
                run().map_err(|error| {
                    argument(
                        $py,
                        error,
                        concat!("Pydt.", stringify!($name)),
                        "arguments",
                        $py.None().bind($py),
                    )
                })
            })
        }
        ffi::PyMethodDef {
            ml_name: concat!(stringify!($name), "\0").as_ptr().cast(),
            ml_doc: concat!($doc, "\0").as_ptr().cast(),
            ml_flags: ffi::METH_NOARGS | $flags,
            ml_meth: ffi::PyMethodDefPointer { PyCFunction: call },
        }
    }};
}

macro_rules! method {
    ($name:ident, $flags:expr, $doc:literal, $required:literal,
     |$py:ident, $receiver:ident: $kind:ty, $($param:ident),+| $body:expr,
     $role:literal, $preview:expr) => {{
        unsafe extern "C" fn call(
            raw: Object,
            args: *const Object,
            nargs: isize,
            names: Object,
        ) -> Object {
            invoke(|$py| {
                // SAFETY: the frame and receiver stay live until invoke returns.
                let owner = unsafe { Borrowed::<PyAny>::from_ptr($py, raw) };
                let $receiver = &*owner.cast::<$kind>()?;
                // SAFETY: the flags below guarantee FASTCALL with keyword names.
                let slots = unsafe {
                    bind(
                        $py, args, nargs, names, stringify!($name),
                        [$(stringify!($param)),+], $required,
                    )
                }?;
                let [$($param),+] = slots.each_ref().map(Option::as_deref);
                let run = || -> PyResult<_> { ($body).into_py_any($py) };
                run().map_err(|error| {
                    argument(
                        $py, error, concat!("Pydt.", stringify!($name)), $role,
                        $preview.unwrap_or($py.None().bind($py)),
                    )
                })
            })
        }
        ffi::PyMethodDef {
            ml_name: concat!(stringify!($name), "\0").as_ptr().cast(),
            ml_doc: concat!($doc, "\0").as_ptr().cast(),
            ml_flags: ffi::METH_FASTCALL | ffi::METH_KEYWORDS | $flags,
            ml_meth: ffi::PyMethodDefPointer { PyCFunctionFastWithKeywords: call },
        }
    }};
}

macro_rules! property {
    ($name:ident,$doc:literal,|$py:ident,$value:ident| $body:expr) => {{
        unsafe extern "C" fn get(raw: Object, _closure: *mut std::ffi::c_void) -> Object {
            invoke(|$py| {
                // SAFETY: the getset descriptor owns a live datetime receiver.
                let owner = unsafe { Borrowed::<PyAny>::from_ptr($py, raw) };
                let $value = &*owner.cast::<PyDateTime>()?;
                ($body).into_py_any($py)
            })
        }
        ffi::PyGetSetDef {
            name: concat!(stringify!($name), "\0").as_ptr().cast(),
            doc: concat!($doc, "\0").as_ptr().cast(),
            get: Some(get),
            set: None,
            closure: ptr::null_mut(),
        }
    }};
}

fn required<'a, 'py>(value: Option<&'a Bound<'py, PyAny>>) -> PyResult<&'a Bound<'py, PyAny>> {
    value.ok_or_else(|| runtime("missing bound argument"))
}

// Descriptor tables are never mutated. CPython's type-spec API takes mutable
// pointers and retains table entries for the entire lifetime of each type.
pub(crate) fn methods() -> ffi::PyType_Slot {
    ffi::PyType_Slot {
        slot: ffi::Py_tp_methods,
        pfunc: (&raw mut METHODS).cast(),
    }
}
pub(crate) fn properties() -> ffi::PyType_Slot {
    ffi::PyType_Slot {
        slot: ffi::Py_tp_getset,
        pfunc: (&raw mut PROPERTIES).cast(),
    }
}
static mut METHODS: [ffi::PyMethodDef; 96] = [
    simple!(
        isoyear,
        0,
        "isoyear($self, /)\n--\n\nReturn the ISO week-numbering year.",
        |py, value: PyDateTime| calendar::_pydt_iso(value, true)?
    ),
    simple!(
        isoweek,
        0,
        "isoweek($self, /)\n--\n\nReturn the ISO week number (1..53).",
        |py, value: PyDateTime| calendar::_pydt_iso(value, false)?
    ),
    method!(
        is_year,
        0,
        "is_year($self, /, year)\n--\n\nReturn True if this datetime's calendar year equals year.",
        1,
        |py, value: PyDateTime, year| calendar::_pydt_is_year(
            value,
            named(py, "expected", required(year)?.extract())?
        ),
        "arguments",
        None
    ),
    method!(
        leap_bt_year,
        0,
        "leap_bt_year($self, /, year)\n--\n\nCount leap years in the half-open range [min(self.year, year), max(self.year, year)).",
        1,
        |py, value: PyDateTime, year| calendar::_pydt_leaps(
            value,
            named(py, "year", required(year)?.extract())?
        )?,
        "arguments",
        None
    ),
    method!(
        is_quarter,
        0,
        "is_quarter($self, /, quarter)\n--\n\nReturn True if this datetime falls in the given calendar quarter (1..4).",
        1,
        |py, value: PyDateTime, quarter| calendar::_pydt_is_quarter(
            value,
            named(py, "expected", required(quarter)?.extract())?
        )?,
        "arguments",
        None
    ),
    method!(
        is_month,
        0,
        "is_month($self, /, month)\n--\n\nReturn True if this datetime's month matches a month number or name.",
        1,
        |py, value: PyDateTime, month| calendar::_pydt_name_matches(
            value,
            required(month)?,
            false
        )?,
        "month",
        month
    ),
    method!(
        is_weekday,
        0,
        "is_weekday($self, /, weekday)\n--\n\nReturn True if this datetime's weekday matches a number (0=Monday) or name.",
        1,
        |py, value: PyDateTime, weekday| calendar::_pydt_name_matches(
            value,
            required(weekday)?,
            true
        )?,
        "weekday",
        weekday
    ),
    method!(
        is_day,
        0,
        "is_day($self, /, day)\n--\n\nReturn True if this datetime's day of the month equals day.",
        1,
        |py, value: PyDateTime, day| calendar::_pydt_is_day(
            value,
            named(py, "expected", required(day)?.extract())?
        ),
        "arguments",
        None
    ),
    method!(
        month_name,
        0,
        "month_name($self, /, locale=None)\n--\n\nReturn the full month name in the requested locale (default English).",
        0,
        |py, value: PyDateTime, locale| crate::localization::calendar_name(
            py,
            crate::localization::name_group(py, locale)?,
            usize::from(value.get_month()) - 1
        )?,
        "locale",
        locale
    ),
    method!(
        weekday_name,
        0,
        "weekday_name($self, /, locale=None)\n--\n\nReturn the full weekday name in the requested locale (default English).",
        0,
        |py, value: PyDateTime, locale| crate::localization::calendar_name(
            py,
            crate::localization::name_group(py, locale)?,
            12 + movement::stored_weekday(value) as usize
        )?,
        "locale",
        locale
    ),
    simple!(
        is_long_year,
        0,
        "is_long_year($self, /)\n--\n\nReturn whether the local calendar year contains 53 ISO weeks.",
        |py, value: PyDateTime| calendar::_pydt_is_long_year(value)?
    ),
    simple!(
        days_in_year,
        0,
        "days_in_year($self, /)\n--\n\nReturn the total number of days in this datetime's calendar year (365 or 366).",
        |py, value: PyDateTime| calendar::_pydt_calendar(value, opcodes::QUERY_DAYS_IN_YEAR)?
    ),
    simple!(
        days_bf_year,
        0,
        "days_bf_year($self, /)\n--\n\nReturn the total number of calendar days before January 1 of this year, from year 1.",
        |py, value: PyDateTime| calendar::_pydt_calendar(value, opcodes::QUERY_DAYS_BEFORE_YEAR)?
    ),
    simple!(
        days_in_quarter,
        0,
        "days_in_quarter($self, /)\n--\n\nReturn the total number of days in this datetime's calendar quarter (90..92).",
        |py, value: PyDateTime| calendar::_pydt_calendar(value, opcodes::QUERY_DAYS_IN_QUARTER)?
    ),
    simple!(
        days_bf_quarter,
        0,
        "days_bf_quarter($self, /)\n--\n\nReturn the number of days in this year before the start of this quarter.",
        |py, value: PyDateTime| calendar::_pydt_calendar(
            value,
            opcodes::QUERY_DAYS_BEFORE_QUARTER
        )?
    ),
    simple!(
        day_of_quarter,
        0,
        "day_of_quarter($self, /)\n--\n\nReturn the one-based day number within this calendar quarter (1..92).",
        |py, value: PyDateTime| calendar::_pydt_calendar(value, opcodes::QUERY_DAY_OF_QUARTER)?
    ),
    simple!(
        days_bf_month,
        0,
        "days_bf_month($self, /)\n--\n\nReturn the number of days in this year before the first day of this month.",
        |py, value: PyDateTime| calendar::_pydt_calendar(value, opcodes::QUERY_DAYS_BEFORE_MONTH)?
    ),
    simple!(
        day_of_month,
        0,
        "day_of_month($self, /)\n--\n\nReturn the one-based day of the month (1..31).",
        |py, value: PyDateTime| calendar::_pydt_calendar(value, opcodes::QUERY_DAY_OF_MONTH)?
    ),
    method!(
        to_month,
        0,
        "to_month($self, /, offset, day=None)\n--\n\nShift by offset calendar months, clamping the day to the target month's length.",
        1,
        |py, value: PyDateTime, offset, day| movement::_pydt_shift(
            value,
            named(py, "month_delta", required(offset)?.extract())?,
            Integer(0),
            None,
            named(py, "day", field(day))?
        )?,
        "arguments",
        None
    ),
    method!(
        parse,
        ffi::METH_CLASS,
        "parse($type, /, dtobj, default=None, yearfirst=None, dayfirst=None, ignoretz=True, isoformat=True, strict=False, cfg=None)\n--\n\nParse text or a supported scalar date/time value into this Pydt class.",
        1,
        |py,
         class: PyType,
         dtobj,
         default,
         yearfirst,
         dayfirst,
         ignoretz,
         isoformat,
         strict,
         cfg| parser(py)?.call1((
            required(dtobj)?,
            default,
            yearfirst,
            dayfirst,
            ignoretz.unwrap_or(pyo3::types::PyBool::new(py, true).as_any()),
            isoformat.unwrap_or(pyo3::types::PyBool::new(py, true).as_any()),
            strict.unwrap_or(pyo3::types::PyBool::new(py, false).as_any()),
            cfg,
            class
        ))?,
        "dtobj",
        dtobj
    ),
    method!(
        now,
        ffi::METH_CLASS,
        "now($type, /, tz=None)\n--\n\nReturn the current time in tz, or naive local time when tz is None.",
        0,
        |py, class: PyType, tz| now(class, tz, false)?,
        "arguments",
        None
    ),
    simple!(
        utcnow,
        ffi::METH_CLASS,
        "utcnow($type, /)\n--\n\nReturn the current time with the standard UTC timezone attached.",
        |py, class: PyType| now(class, None, true)?
    ),
    method!(
        fromordinal,
        ffi::METH_CLASS,
        "fromordinal($type, /, ordinal, tz=None)\n--\n\nBuild a midnight Pydt from a Gregorian ordinal (ordinal 1 is 0001-01-01).",
        1,
        |py, class: PyType, ordinal, tz| {
            let target = zone(py, tz)?;
            create::_pydt_from_ordinal(
                class,
                named(py, "ordinal", required(ordinal)?.extract())?,
                &target,
            )?
        },
        "arguments",
        None
    ),
    method!(
        fromseconds,
        ffi::METH_CLASS,
        "fromseconds($type, /, seconds, tz=None)\n--\n\nBuild from naive epoch seconds since 1970-01-01, attaching tz without conversion.",
        1,
        |py, class: PyType, seconds, tz| from_seconds(class, required(seconds)?, tz)?,
        "arguments",
        None
    ),
    method!(
        frommicroseconds,
        ffi::METH_CLASS,
        "frommicroseconds($type, /, us, tz=None)\n--\n\nBuild from exact integer epoch microseconds since 1970-01-01, attaching tz without conversion.",
        1,
        |py, class: PyType, us, tz| {
            let target = zone(py, tz)?;
            epoch::_pydt_from_us(class, named(py, "us", required(us)?.extract())?, &target)?
        },
        "arguments",
        None
    ),
    method!(
        fromtimestamp,
        ffi::METH_CLASS,
        "fromtimestamp($type, /, ts, tz=None)\n--\n\nConvert a POSIX timestamp (seconds since UTC epoch) to tz or naive local time.",
        1,
        |py, class: PyType, ts, tz| {
            let target = zone(py, tz)?;
            epoch::_pydt_fromtimestamp(class, required(ts)?, &target)?
        },
        "arguments",
        None
    ),
    method!(
        utcfromtimestamp,
        ffi::METH_CLASS,
        "utcfromtimestamp($type, /, ts)\n--\n\nConvert a POSIX timestamp to an aware UTC Pydt without relying on OS CRT limits.",
        1,
        |py, class: PyType, ts| epoch::_pydt_utcfromtimestamp(class, required(ts)?)?,
        "arguments",
        None
    ),
    method!(
        fromisoformat,
        ffi::METH_CLASS,
        "fromisoformat($type, /, dtstr)\n--\n\nParse an ISO 8601 date or datetime string into this Pydt class.",
        1,
        |py, class: PyType, dtstr| epoch::_pydt_from_isoformat(
            class,
            named(py, "text", required(dtstr)?.cast().map_err(PyErr::from))?
        )?,
        "arguments",
        None
    ),
    method!(
        fromisocalendar,
        ffi::METH_CLASS,
        "fromisocalendar($type, /, year, week, weekday, tz=None)\n--\n\nBuild a midnight Pydt from an ISO year, week, and weekday, clamping high values.",
        3,
        |py, class: PyType, year, week, weekday, tz| {
            let target = zone(py, tz)?;
            create::_pydt_from_iso(
                class,
                named(py, "year", required(year)?.extract())?,
                named(py, "week", required(week)?.extract())?,
                named(py, "weekday", required(weekday)?.extract())?,
                &target,
            )?
        },
        "arguments",
        None
    ),
    method!(
        fromdayofyear,
        ffi::METH_CLASS,
        "fromdayofyear($type, /, year, doy, tz=None)\n--\n\nBuild a midnight Pydt from a year and 1-based day of year, clamping high days to Dec 31.",
        2,
        |py, class: PyType, year, doy, tz| {
            let target = zone(py, tz)?;
            create::_pydt_from_doy(
                class,
                named(py, "year", required(year)?.extract())?,
                named(py, "doy", required(doy)?.extract())?,
                &target,
            )?
        },
        "arguments",
        None
    ),
    method!(
        fromdate,
        ffi::METH_CLASS,
        "fromdate($type, /, date, tz=None)\n--\n\nCopy calendar date fields at midnight (00:00:00) with an optional timezone.",
        1,
        |py, class: PyType, date, tz| {
            let date = required(date)?;
            let date = date.cast::<PyDate>().map_err(|_| {
                argument(
                    py,
                    type_error("must be datetime.date"),
                    "Pydt.fromdate",
                    "date",
                    date,
                )
            })?;
            create::_pydt_copy_date(class, date, &zone(py, tz)?)?
        },
        "arguments",
        None
    ),
    method!(
        fromdatetime,
        ffi::METH_CLASS,
        "fromdatetime($type, /, dt, tz=None)\n--\n\nCopy a datetime into this Pydt class, optionally replacing its timezone without conversion.",
        1,
        |py, class: PyType, dt, tz| from_datetime(class, required(dt)?, tz)?,
        "arguments",
        None
    ),
    method!(
        fromdatetime64,
        ffi::METH_CLASS,
        "fromdatetime64($type, /, dt64, tz=None)\n--\n\nConvert a NumPy datetime64 scalar to a Pydt at microsecond precision.",
        1,
        |py, class: PyType, dt64, tz| {
            let dt = required(dt64)?;
            if class.is(public(py)?)
                && let Some(tz) = tz.filter(|v| !v.is_none())
            {
                epoch::_pydt_from_numpy_zoned(py, class, dt, tz)?
            } else {
                with_zone(epoch::_pydt_from_numpy(py, class, dt)?.into_bound(py), tz)?
            }
        },
        "arguments",
        None
    ),
    simple!(
        dst,
        0,
        "dst($self, /)\n--\n\nReturn the timezone's daylight-saving adjustment, or None.",
        |py, value: PyDateTime| time_output::_pydt_dst(value)?
    ),
    simple!(
        timetuple,
        0,
        "timetuple($self, /)\n--\n\nReturn local calendar fields as a time.struct_time.",
        |py, value: PyDateTime| time_output::_pydt_timetuple(value)?
    ),
    simple!(
        timedict,
        0,
        "timedict($self, /)\n--\n\nReturn local calendar fields under the standard tm_* names.",
        |py, value: PyDateTime| time_output::_pydt_timedict(value, false)?
    ),
    simple!(
        utctimedict,
        0,
        "utctimedict($self, /)\n--\n\nReturn UTC calendar fields under the standard tm_* names.",
        |py, value: PyDateTime| time_output::_pydt_timedict(value, true)?
    ),
    method!(
        tomicroseconds,
        0,
        "tomicroseconds($self, /, utc=False)\n--\n\nReturn exact integer microseconds since 1970-01-01T00:00:00.",
        0,
        |py, value: PyDateTime, utc| epoch::_pydt_to_us(
            value,
            named(py, "utc", utc.map_or(Ok(Truth(false)), |v| v.extract()))?
        )?,
        "arguments",
        None
    ),
    method!(
        toseconds,
        0,
        "toseconds($self, /, utc=False)\n--\n\nReturn floating-point seconds since 1970-01-01T00:00:00, including microseconds.",
        0,
        |py, value: PyDateTime, utc| epoch::_pydt_to_seconds(
            value,
            named(py, "utc", utc.map_or(Ok(Truth(false)), |v| v.extract()))?
        )?,
        "arguments",
        None
    ),
    method!(
        to_year,
        0,
        "to_year($self, /, offset, month=None, day=None)\n--\n\nShift by offset calendar years, optionally selecting month and day.",
        1,
        |py, value: PyDateTime, offset, month, day| movement::_pydt_move(
            value,
            MoveKind::Year,
            named(py, "offset", required(offset)?.extract())?,
            month,
            named(py, "day", field(day))?
        )?,
        "arguments",
        None
    ),
    method!(
        to_curr_year,
        0,
        "to_curr_year($self, /, month=None, day=None)\n--\n\nSelect a date in the current year, keeping the clock when valid in the timezone.",
        0,
        |py, value: PyDateTime, month, day| movement::_pydt_move(
            value,
            MoveKind::Year,
            Integer(0),
            month,
            named(py, "day", field(day))?
        )?,
        "arguments",
        None
    ),
    method!(
        to_prev_year,
        0,
        "to_prev_year($self, /, month=None, day=None)\n--\n\nSelect a date in the previous year, keeping the clock when valid in the timezone.",
        0,
        |py, value: PyDateTime, month, day| movement::_pydt_move(
            value,
            MoveKind::Year,
            Integer(-1),
            month,
            named(py, "day", field(day))?
        )?,
        "arguments",
        None
    ),
    method!(
        to_next_year,
        0,
        "to_next_year($self, /, month=None, day=None)\n--\n\nSelect a date in the next year, keeping the clock when valid in the timezone.",
        0,
        |py, value: PyDateTime, month, day| movement::_pydt_move(
            value,
            MoveKind::Year,
            Integer(1),
            month,
            named(py, "day", field(day))?
        )?,
        "arguments",
        None
    ),
    method!(
        to_quarter,
        0,
        "to_quarter($self, /, offset, month=None, day=None)\n--\n\nShift by offset calendar quarters, optionally selecting quarter month (1..3) and day.",
        1,
        |py, value: PyDateTime, offset, month, day| movement::_pydt_move(
            value,
            MoveKind::Quarter,
            named(py, "offset", required(offset)?.extract())?,
            month,
            named(py, "day", field(day))?
        )?,
        "arguments",
        None
    ),
    method!(
        to_curr_quarter,
        0,
        "to_curr_quarter($self, /, month=None, day=None)\n--\n\nSelect a date in the current quarter, keeping the clock when valid in the timezone.",
        0,
        |py, value: PyDateTime, month, day| movement::_pydt_move(
            value,
            MoveKind::Quarter,
            Integer(0),
            month,
            named(py, "day", field(day))?
        )?,
        "arguments",
        None
    ),
    method!(
        to_prev_quarter,
        0,
        "to_prev_quarter($self, /, month=None, day=None)\n--\n\nSelect a date in the previous quarter, keeping the clock when valid in the timezone.",
        0,
        |py, value: PyDateTime, month, day| movement::_pydt_move(
            value,
            MoveKind::Quarter,
            Integer(-1),
            month,
            named(py, "day", field(day))?
        )?,
        "arguments",
        None
    ),
    method!(
        to_next_quarter,
        0,
        "to_next_quarter($self, /, month=None, day=None)\n--\n\nSelect a date in the next quarter, keeping the clock when valid in the timezone.",
        0,
        |py, value: PyDateTime, month, day| movement::_pydt_move(
            value,
            MoveKind::Quarter,
            Integer(1),
            month,
            named(py, "day", field(day))?
        )?,
        "arguments",
        None
    ),
    method!(
        to_weekday,
        0,
        "to_weekday($self, /, offset, weekday=None)\n--\n\nShift by offset weeks (Monday..Sunday) and optionally pick a weekday.",
        1,
        |py, value: PyDateTime, offset, weekday| movement::_pydt_move(
            value,
            MoveKind::Week,
            named(py, "offset", required(offset)?.extract())?,
            weekday,
            None
        )?,
        "arguments",
        None
    ),
    method!(
        to_curr_weekday,
        0,
        "to_curr_weekday($self, /, weekday=None)\n--\n\nSelect a weekday in the current Monday..Sunday week, keeping the clock when valid.",
        0,
        |py, value: PyDateTime, weekday| movement::_pydt_move(
            value,
            MoveKind::Week,
            Integer(0),
            weekday,
            None
        )?,
        "arguments",
        None
    ),
    method!(
        to_prev_weekday,
        0,
        "to_prev_weekday($self, /, weekday=None)\n--\n\nSelect a weekday in the previous Monday..Sunday week, keeping the clock when valid.",
        0,
        |py, value: PyDateTime, weekday| movement::_pydt_move(
            value,
            MoveKind::Week,
            Integer(-1),
            weekday,
            None
        )?,
        "arguments",
        None
    ),
    method!(
        to_next_weekday,
        0,
        "to_next_weekday($self, /, weekday=None)\n--\n\nSelect a weekday in the next Monday..Sunday week, keeping the clock when valid.",
        0,
        |py, value: PyDateTime, weekday| movement::_pydt_move(
            value,
            MoveKind::Week,
            Integer(1),
            weekday,
            None
        )?,
        "arguments",
        None
    ),
    method!(
        to_curr_month,
        0,
        "to_curr_month($self, /, day=None)\n--\n\nSelect a day in the current month, clamping to the month's last day.",
        0,
        |py, value: PyDateTime, day| movement::_pydt_shift(
            value,
            Integer(0),
            Integer(0),
            None,
            named(py, "day", field(day))?
        )?,
        "arguments",
        None
    ),
    method!(
        to_prev_month,
        0,
        "to_prev_month($self, /, day=None)\n--\n\nSelect a day in the previous month, clamping to that month's last day.",
        0,
        |py, value: PyDateTime, day| movement::_pydt_shift(
            value,
            Integer(-1),
            Integer(0),
            None,
            named(py, "day", field(day))?
        )?,
        "arguments",
        None
    ),
    method!(
        to_next_month,
        0,
        "to_next_month($self, /, day=None)\n--\n\nSelect a day in the next month, clamping to that month's last day.",
        0,
        |py, value: PyDateTime, day| movement::_pydt_shift(
            value,
            Integer(1),
            Integer(0),
            None,
            named(py, "day", field(day))?
        )?,
        "arguments",
        None
    ),
    simple!(
        to_monday,
        0,
        "to_monday($self, /)\n--\n\nReturn Monday of this week, keeping the clock when valid in the timezone.",
        |py, value: PyDateTime| movement::_pydt_move(
            value,
            MoveKind::Week,
            Integer(0),
            Some(&PyInt::new(py, 0)),
            None
        )?
    ),
    simple!(
        to_tuesday,
        0,
        "to_tuesday($self, /)\n--\n\nReturn Tuesday of this week, keeping the clock when valid in the timezone.",
        |py, value: PyDateTime| movement::_pydt_move(
            value,
            MoveKind::Week,
            Integer(0),
            Some(&PyInt::new(py, 1)),
            None
        )?
    ),
    simple!(
        to_wednesday,
        0,
        "to_wednesday($self, /)\n--\n\nReturn Wednesday of this week, keeping the clock when valid in the timezone.",
        |py, value: PyDateTime| movement::_pydt_move(
            value,
            MoveKind::Week,
            Integer(0),
            Some(&PyInt::new(py, 2)),
            None
        )?
    ),
    simple!(
        to_thursday,
        0,
        "to_thursday($self, /)\n--\n\nReturn Thursday of this week, keeping the clock when valid in the timezone.",
        |py, value: PyDateTime| movement::_pydt_move(
            value,
            MoveKind::Week,
            Integer(0),
            Some(&PyInt::new(py, 3)),
            None
        )?
    ),
    simple!(
        to_friday,
        0,
        "to_friday($self, /)\n--\n\nReturn Friday of this week, keeping the clock when valid in the timezone.",
        |py, value: PyDateTime| movement::_pydt_move(
            value,
            MoveKind::Week,
            Integer(0),
            Some(&PyInt::new(py, 4)),
            None
        )?
    ),
    simple!(
        to_saturday,
        0,
        "to_saturday($self, /)\n--\n\nReturn Saturday of this week, keeping the clock when valid in the timezone.",
        |py, value: PyDateTime| movement::_pydt_move(
            value,
            MoveKind::Week,
            Integer(0),
            Some(&PyInt::new(py, 5)),
            None
        )?
    ),
    simple!(
        to_sunday,
        0,
        "to_sunday($self, /)\n--\n\nReturn Sunday of this week, keeping the clock when valid in the timezone.",
        |py, value: PyDateTime| movement::_pydt_move(
            value,
            MoveKind::Week,
            Integer(0),
            Some(&PyInt::new(py, 6)),
            None
        )?
    ),
    method!(
        to_day,
        0,
        "to_day($self, /, offset)\n--\n\nShift by offset whole calendar days, keeping the clock when valid in the timezone.",
        1,
        |py, value: PyDateTime, offset| movement::_pydt_shift(
            value,
            Integer(0),
            named(py, "day_delta", required(offset)?.extract())?,
            None,
            None
        )?,
        "arguments",
        None
    ),
    simple!(
        to_yesterday,
        0,
        "to_yesterday($self, /)\n--\n\nReturn the preceding calendar day, keeping the clock when valid in the timezone.",
        |py, value: PyDateTime| movement::_pydt_shift(value, Integer(0), Integer(-1), None, None)?
    ),
    simple!(
        to_tomorrow,
        0,
        "to_tomorrow($self, /)\n--\n\nReturn the next calendar day, keeping the clock when valid in the timezone.",
        |py, value: PyDateTime| movement::_pydt_shift(value, Integer(0), Integer(1), None, None)?
    ),
    simple!(
        normalize,
        0,
        "normalize($self, /)\n--\n\nReturn the first existing local time on this date, retaining the timezone.",
        |py, value: PyDateTime| boundary::_pydt_boundary(value, intern!(py, "D"), false, true)?
    ),
    method!(
        to_datetime,
        0,
        "to_datetime($self, /, year=None, month=None, day=None, hour=None, minute=None, second=None, microsecond=None)\n--\n\nSet selected date and clock fields, clamping day to the target month's length.",
        0,
        |py, value: PyDateTime, year, month, day, hour, minute, second, microsecond| {
            movement::_pydt_adjust(
                value,
                named(py, "year", field(year))?,
                named(py, "month", field(month))?,
                named(py, "day", field(day))?,
                named(py, "hour", field(hour))?,
                named(py, "minute", field(minute))?,
                named(py, "second", field(second))?,
                named(py, "microsecond", field(microsecond))?,
            )?
        },
        "arguments",
        None
    ),
    method!(
        to_date,
        0,
        "to_date($self, /, year=None, month=None, day=None)\n--\n\nSet selected date fields while keeping the clock, clamping day to month end.",
        0,
        |py, value: PyDateTime, year, month, day| movement::_pydt_adjust(
            value,
            named(py, "year", field(year))?,
            named(py, "month", field(month))?,
            named(py, "day", field(day))?,
            None,
            None,
            None,
            None
        )?,
        "arguments",
        None
    ),
    method!(
        to_time,
        0,
        "to_time($self, /, hour=None, minute=None, second=None, microsecond=None)\n--\n\nSet selected clock fields while keeping the calendar date; None keeps a field and 0 sets it to zero.",
        0,
        |py, value: PyDateTime, hour, minute, second, microsecond| movement::_pydt_adjust(
            value,
            None,
            None,
            None,
            named(py, "hour", field(hour))?,
            named(py, "minute", field(minute))?,
            named(py, "second", field(second))?,
            named(py, "microsecond", field(microsecond))?
        )?,
        "arguments",
        None
    ),
    method!(
        to_first_of,
        0,
        "to_first_of($self, /, unit)\n--\n\nMove to the first calendar day of the given period or named month, keeping the clock when valid.",
        1,
        |py, value: PyDateTime, unit| boundary::_pydt_boundary(
            value,
            named(py, "unit", required(unit)?.cast().map_err(PyErr::from))?,
            false,
            false
        )?,
        "arguments",
        None
    ),
    method!(
        is_first_of,
        0,
        "is_first_of($self, /, unit)\n--\n\nReturn True if this date is the first calendar day of unit, ignoring the clock.",
        1,
        |py, value: PyDateTime, unit| boundary::_pydt_is_boundary(
            value,
            named(py, "unit", required(unit)?.cast().map_err(PyErr::from))?,
            false,
            false
        )?,
        "arguments",
        None
    ),
    method!(
        to_last_of,
        0,
        "to_last_of($self, /, unit)\n--\n\nMove to the last calendar day of the given period or named month, keeping the clock when valid.",
        1,
        |py, value: PyDateTime, unit| boundary::_pydt_boundary(
            value,
            named(py, "unit", required(unit)?.cast().map_err(PyErr::from))?,
            true,
            false
        )?,
        "arguments",
        None
    ),
    method!(
        is_last_of,
        0,
        "is_last_of($self, /, unit)\n--\n\nReturn True if this date is the last calendar day of unit, ignoring the clock.",
        1,
        |py, value: PyDateTime, unit| boundary::_pydt_is_boundary(
            value,
            named(py, "unit", required(unit)?.cast().map_err(PyErr::from))?,
            true,
            false
        )?,
        "arguments",
        None
    ),
    method!(
        to_start_of,
        0,
        "to_start_of($self, /, unit)\n--\n\nMove to the first valid local instant of the selected period.",
        1,
        |py, value: PyDateTime, unit| boundary::_pydt_boundary(
            value,
            named(py, "unit", required(unit)?.cast().map_err(PyErr::from))?,
            false,
            true
        )?,
        "arguments",
        None
    ),
    method!(
        is_start_of,
        0,
        "is_start_of($self, /, unit)\n--\n\nReturn True if this datetime is the first existing local instant of unit.",
        1,
        |py, value: PyDateTime, unit| boundary::_pydt_is_boundary(
            value,
            named(py, "unit", required(unit)?.cast().map_err(PyErr::from))?,
            false,
            true
        )?,
        "arguments",
        None
    ),
    method!(
        to_end_of,
        0,
        "to_end_of($self, /, unit)\n--\n\nMove to the last valid local instant of the selected period.",
        1,
        |py, value: PyDateTime, unit| boundary::_pydt_boundary(
            value,
            named(py, "unit", required(unit)?.cast().map_err(PyErr::from))?,
            true,
            true
        )?,
        "arguments",
        None
    ),
    method!(
        is_end_of,
        0,
        "is_end_of($self, /, unit)\n--\n\nReturn True if this datetime is the last existing local instant of unit.",
        1,
        |py, value: PyDateTime, unit| boundary::_pydt_is_boundary(
            value,
            named(py, "unit", required(unit)?.cast().map_err(PyErr::from))?,
            true,
            true
        )?,
        "arguments",
        None
    ),
    method!(
        round,
        0,
        "round($self, /, freq)\n--\n\nRound local clock fields to the nearest freq boundary (ties to even).",
        1,
        |py, value: PyDateTime, freq| boundary::_pydt_round(
            value,
            named(py, "unit", required(freq)?.cast().map_err(PyErr::from))?,
            RoundingMode::Nearest
        )?,
        "arguments",
        None
    ),
    method!(
        ceil,
        0,
        "ceil($self, /, freq)\n--\n\nRound local clock fields up to the nearest existing freq boundary at or after self.",
        1,
        |py, value: PyDateTime, freq| boundary::_pydt_round(
            value,
            named(py, "unit", required(freq)?.cast().map_err(PyErr::from))?,
            RoundingMode::Ceil
        )?,
        "arguments",
        None
    ),
    method!(
        floor,
        0,
        "floor($self, /, freq)\n--\n\nRound local clock fields down to the nearest existing freq boundary at or before self.",
        1,
        |py, value: PyDateTime, freq| boundary::_pydt_round(
            value,
            named(py, "unit", required(freq)?.cast().map_err(PyErr::from))?,
            RoundingMode::Floor
        )?,
        "arguments",
        None
    ),
    method!(
        snap,
        0,
        "snap($self, /, unit='s')\n--\n\nSnap to the nearest existing period start; ties choose the later boundary.",
        0,
        |py, value: PyDateTime, unit| boundary::_pydt_snap(
            value,
            named(py, "unit", unit.map(boundary::snap_unit).transpose())?.unwrap_or("s")
        )?,
        "unit",
        unit
    ),
    method!(
        fsp,
        0,
        "fsp($self, /, precision)\n--\n\nTruncate stored microseconds to precision decimal places without rounding.",
        1,
        |py, value: PyDateTime, precision| boundary::_pydt_fsp(
            value,
            named(py, "precision", required(precision)?.extract())?
        )?,
        "arguments",
        None
    ),
    simple!(
        is_utc,
        0,
        "is_utc($self, /)\n--\n\nReturn True if this datetime uses datetime.timezone.utc.",
        |py, value: PyDateTime| timezone::_pydt_is_utc(value)
    ),
    simple!(
        is_dst,
        0,
        "is_dst($self, /)\n--\n\nReturn whether the daylight-saving adjustment is nonzero.",
        |py, value: PyDateTime| time_output::_pydt_is_dst(value)?
    ),
    simple!(
        utcoffset_seconds,
        0,
        "utcoffset_seconds($self, /)\n--\n\nReturn the UTC offset in whole seconds, or None for a naive value.",
        |py, value: PyDateTime| timezone::_pydt_offset_seconds(value)?
    ),
    method!(
        astimezone,
        0,
        "astimezone($self, /, tz=None)\n--\n\nConvert this instant to tz, or to the system local timezone when tz is None.",
        0,
        |py, value: PyDateTime, tz| timezone::astimezone(value, tz)?,
        "arguments",
        None
    ),
    method!(
        tz_localize,
        0,
        "tz_localize($self, /, tz)\n--\n\nAttach a timezone to a naive Pydt without shifting clock fields, or remove it with tz=None.",
        1,
        |py, value: PyDateTime, tz| timezone::localize(value, required(tz)?)?,
        "arguments",
        None
    ),
    method!(
        tz_convert,
        0,
        "tz_convert($self, /, tz)\n--\n\nConvert an aware Pydt to tz, preserving the UTC instant.",
        1,
        |py, value: PyDateTime, tz| timezone::convert(value, required(tz)?)?,
        "arguments",
        None
    ),
    method!(
        tz_switch,
        0,
        "tz_switch($self, /, targ_tz, base_tz=None, naive=False)\n--\n\nConvert to targ_tz, localizing a naive Pydt with base_tz first if needed.",
        1,
        |py, value: PyDateTime, targ_tz, base_tz, naive| timezone::switch(
            value,
            required(targ_tz)?,
            base_tz,
            naive
        )?,
        "arguments",
        None
    ),
    method!(
        add,
        0,
        "add($self, /, years=0, quarters=0, months=0, weeks=0, days=0, hours=0, minutes=0, seconds=0, milliseconds=0, microseconds=0)\n--\n\nAdd integer calendar and clock amounts on local wall time.",
        0,
        |py,
         value: PyDateTime,
         years,
         quarters,
         months,
         weeks,
         days,
         hours,
         minutes,
         seconds,
         milliseconds,
         microseconds| arithmetic::_pydt_add(
            value,
            false,
            named(py, "years", integer(years))?,
            named(py, "quarters", integer(quarters))?,
            named(py, "months", integer(months))?,
            named(py, "weeks", integer(weeks))?,
            named(py, "days", integer(days))?,
            named(py, "hours", integer(hours))?,
            named(py, "minutes", integer(minutes))?,
            named(py, "seconds", integer(seconds))?,
            named(py, "milliseconds", integer(milliseconds))?,
            named(py, "microseconds", integer(microseconds))?
        )?,
        "arguments",
        None
    ),
    method!(
        sub,
        0,
        "sub($self, /, years=0, quarters=0, months=0, weeks=0, days=0, hours=0, minutes=0, seconds=0, milliseconds=0, microseconds=0)\n--\n\nSubtract integer calendar and clock amounts on local wall time.",
        0,
        |py,
         value: PyDateTime,
         years,
         quarters,
         months,
         weeks,
         days,
         hours,
         minutes,
         seconds,
         milliseconds,
         microseconds| arithmetic::_pydt_add(
            value,
            true,
            named(py, "years", integer(years))?,
            named(py, "quarters", integer(quarters))?,
            named(py, "months", integer(months))?,
            named(py, "weeks", integer(weeks))?,
            named(py, "days", integer(days))?,
            named(py, "hours", integer(hours))?,
            named(py, "minutes", integer(minutes))?,
            named(py, "seconds", integer(seconds))?,
            named(py, "milliseconds", integer(milliseconds))?,
            named(py, "microseconds", integer(microseconds))?
        )?,
        "arguments",
        None
    ),
    method!(
        __add__,
        0,
        "__add__($self, /, other)\n--\n\nAdd a duration or calendar adjustment, returning the same Pydt subclass.",
        1,
        |py, value: PyDateTime, other| arithmetic::binary(value, required(other)?, false)?,
        "arguments",
        None
    ),
    method!(
        __radd__,
        0,
        "__radd__($self, /, other)\n--\n\nAdd a left-hand duration or calendar adjustment (other + self), keeping this Pydt subclass.",
        1,
        |py, value: PyDateTime, other| arithmetic::binary(value, required(other)?, false)?,
        "arguments",
        None
    ),
    method!(
        __sub__,
        0,
        "__sub__($self, /, other)\n--\n\nSubtract a date-like value to get a timedelta, or a duration or calendar adjustment to get a Pydt.",
        1,
        |py, value: PyDateTime, other| arithmetic::binary(value, required(other)?, true)?,
        "arguments",
        None
    ),
    method!(
        diff,
        0,
        "diff($self, /, dtobj, unit, absolute=False, inclusive='one')\n--\n\nCount crossed unit boundaries from dtobj to self.",
        2,
        |py, value: PyDateTime, dtobj, unit, absolute, inclusive| arithmetic::_pydt_diff(
            value,
            required(dtobj)?,
            required(unit)?,
            absolute.unwrap_or(pyo3::types::PyBool::new(py, false).as_any()),
            inclusive.unwrap_or(intern!(py, "one"))
        )?,
        "arguments",
        None
    ),
    method!(
        strftime,
        0,
        "strftime($self, /, format)\n--\n\nFormat with shared strftime directives plus %.0f through %.9f fractional seconds.",
        1,
        |py, value: PyDateTime, format| crate::strftime_output::_pydt_strftime(
            value,
            required(format)?,
            ordinary(value)?
        )?,
        "format",
        format
    ),
    ffi::PyMethodDef::zeroed(),
];
static mut PROPERTIES: [ffi::PyGetSetDef; 4] = [
    property!(quarter, "Calendar quarter, 1 through 4.", |py, value| {
        calendar::_pydt_calendar(value, opcodes::QUERY_QUARTER)?
    }),
    property!(
        millisecond,
        "Millisecond part of the current second, from 0 through 999.",
        |py, value| fields::_pydt_millisecond(value)
    ),
    property!(
        tz,
        "Timezone attached to this value; an alias of tzinfo.",
        |py, value| fields::_pydt_stored_timezone(value)
    ),
    ffi::PyGetSetDef {
        name: ptr::null(),
        doc: ptr::null(),
        get: None,
        set: None,
        closure: ptr::null_mut(),
    },
];
