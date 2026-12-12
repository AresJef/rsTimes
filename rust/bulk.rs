//! Ordered bulk addition with shared immutable Delta fields.
//!
//! Only exact builtin operands use the checked native kernels directly.
//! Subclasses and foreign objects retain Python's full reflected dispatch.
//! Owned item references survive user callbacks that mutate an input list.

use crate::delta::{Delta, PreparedAddition};

use pyo3::prelude::*;
use pyo3::types::{PyDate, PyDateTime, PyDelta, PyList, PyString, PyTuple};
use pyo3::{PyTypeInfo, ffi};
use std::marker::PhantomData;
use std::panic::{AssertUnwindSafe, catch_unwind};

#[inline(always)]
fn type_ptr(object: &Bound<'_, PyAny>) -> *mut ffi::PyTypeObject {
    // SAFETY: the attached Bound keeps the object alive for the type read.
    unsafe { ffi::Py_TYPE(object.as_ptr()) }
}

// Each pointer denotes the ready type for T in the current interpreter.
// CPython's datetime capsule and PyO3's class cache retain these types.
struct ExactType<T>(*mut ffi::PyTypeObject, PhantomData<fn() -> T>);

impl<T: PyTypeInfo> ExactType<T> {
    #[inline(always)]
    fn of(py: Python<'_>) -> Self {
        Self(T::type_object_raw(py), PhantomData)
    }

    #[inline(always)]
    fn has_instance(&self, object: &Bound<'_, PyAny>) -> bool {
        // SAFETY: the attached Bound and interpreter-owned type are both live.
        unsafe { ffi::PyObject_TypeCheck(object.as_ptr(), self.0) != 0 }
    }
}

impl ExactType<Delta> {
    #[inline(always)]
    fn from_receiver(receiver: &Bound<'_, Delta>) -> (Self, bool) {
        let exact = receiver.is_exact_instance_of::<Delta>();
        let ty = if exact {
            Self(type_ptr(receiver.as_any()), PhantomData)
        } else {
            Self::of(receiver.py())
        };
        (ty, exact)
    }

    #[inline(always)]
    fn allocate<'py>(&self, py: Python<'py>, value: Delta) -> PyResult<Bound<'py, PyAny>> {
        // SAFETY: this is the attached interpreter's ready exact Delta type.
        // The SDK initializes its complete payload and returns an owned
        // reference on success, which is transferred to Bound.
        unsafe {
            let pointer = crate::protocol::new_delta(py, value, self.0)?;
            Ok(Bound::from_owned_ptr(py, pointer))
        }
    }
}

// Read the actual type once and keep it paired with the same operand.
struct Operand<'a, 'py> {
    value: &'a Bound<'py, PyAny>,
    actual: *mut ffi::PyTypeObject,
}

impl<'a, 'py> Operand<'a, 'py> {
    #[inline(always)]
    fn new(value: &'a Bound<'py, PyAny>) -> Self {
        Self {
            value,
            actual: type_ptr(value),
        }
    }

    #[inline(always)]
    fn cast<T: PyTypeInfo>(&self, exact: &ExactType<T>) -> Option<&'a Bound<'py, T>> {
        if self.actual != exact.0 {
            return None;
        }
        // SAFETY: the exact ready type proves T's layout for this live operand.
        // The cast sites use only Delta and builtin date/time types, whose
        // instances cannot switch class. No Python dispatch occurs here.
        Some(unsafe { self.value.cast_unchecked::<T>() })
    }
}

#[inline(always)]
fn datetime_api<'py>(_: Python<'py>) -> Option<&'py ffi::PyDateTime_CAPI> {
    // SAFETY: module registration initializes the datetime capsule, which owns
    // the table for this interpreter. If unavailable, callers use PyO3 types.
    unsafe { ffi::PyDateTimeAPI().as_ref() }
}

struct Types {
    delta: ExactType<Delta>,
    datetime: ExactType<PyDateTime>,
    date: ExactType<PyDate>,
    duration: ExactType<PyDelta>,
}

#[inline(always)]
fn python_add<'py>(
    left: &Bound<'py, PyAny>,
    right: &Bound<'py, Delta>,
) -> PyResult<Bound<'py, PyAny>> {
    // SAFETY: the caller keeps both operands alive across the callback.
    // PyNumber_Add does not steal inputs and returns an owned result or null.
    unsafe {
        Bound::from_owned_ptr_or_err(left.py(), ffi::PyNumber_Add(left.as_ptr(), right.as_ptr()))
    }
    .map_err(crate::error_context::external)
}

/// Shared batch context, kept visible to the loop rather than behind a closure call.
struct Batch<'a, 'py> {
    slf: &'a Bound<'py, Delta>,
    fields: &'a crate::delta::value::DeltaValue,
    empty: bool,
    hours: Option<i64>,
    relative_date: Option<crate::civil::RelativeDateMove>,
    native: bool,
    dates: bool,
    relative: Option<(*mut ffi::PyTypeObject, &'static [Py<PyString>; 16])>,
    types: &'a Types,
    addition: &'a PreparedAddition,
    numpy: Option<crate::numpy_scalar::ExactTypes>,
}

impl<'py> Batch<'_, 'py> {
    /// Allocate an independent base Delta using the batch's already checked type.
    ///
    /// # Errors
    /// Propagates the same PyO3 allocation and initialization errors as Bound::new.
    #[inline(always)]
    fn allocate_delta(&self, value: Delta) -> PyResult<Bound<'py, PyAny>> {
        self.types.delta.allocate(self.slf.py(), value)
    }

    /// Compute an item from primitive native data, preserving foreign callbacks.
    /// # Errors
    /// Preserves overflow, date boundaries, allocation and Python exceptions.
    #[inline(always)]
    fn add(&self, value: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        if self.native {
            let operand = Operand::new(value);
            if let Some(delta) = operand.cast(&self.types.delta) {
                return self.allocate_delta(self.addition.add_delta(delta.get())?);
            }
            if let Some(datetime) = operand.cast(&self.types.datetime) {
                return crate::interop::apply_builtin_datetime_batch(
                    self.fields,
                    self.empty,
                    value,
                    datetime,
                    1,
                    self.hours,
                    self.relative_date,
                )?
                .ok_or_else(|| {
                    crate::error_context::runtime("Datetime kernel returned no result")
                });
            }
            if let Some(date) = operand.cast(&self.types.date) {
                return crate::interop::apply_date_only_fields(
                    self.fields,
                    self.empty,
                    value,
                    date,
                    1,
                )?
                .ok_or_else(|| crate::error_context::runtime("Date kernel returned no result"));
            }
            if let Some(duration) = operand.cast(&self.types.duration) {
                return self.allocate_delta(self.addition.add_duration(duration)?);
            }
        }
        if self.native
            && let Some(numpy) = &self.numpy
            && let Some(source) = numpy.delta_scalar(value, true)?
        {
            match source {
                crate::numpy_scalar::DeltaScalar::Date(source) => {
                    return crate::numpy_scalar::apply_delta_date_batch(
                        self.slf.py(),
                        self.fields,
                        source,
                        1,
                        source.coarse(),
                        self.hours,
                    );
                }
                crate::numpy_scalar::DeltaScalar::Duration {
                    days,
                    clock_ns,
                    calendar_unit: false,
                } => {
                    return self.allocate_delta(self.addition.add_fixed_parts(days, clock_ns)?);
                }
                crate::numpy_scalar::DeltaScalar::Duration {
                    calendar_unit: true,
                    ..
                } => {}
            }
        }
        if self.dates && self.types.date.has_instance(value) {
            return add_date_subclass(self, value);
        }
        if let Some((class, keys)) = &self.relative
            && type_ptr(value) == *class
        {
            return add_relative(self, value, keys);
        }
        self.add_foreign(value)
    }

    fn apply_item(&self, index: usize, value: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        self.add(value).map_err(|error| {
            crate::error_context::item(
                value.py(),
                error,
                "Delta.apply_many",
                "values",
                index,
                Some(value),
                false,
            )
        })
    }

    /// Retain the current item and run the complete Python addition protocol.
    /// # Errors
    /// Preserves callback, allocation and reflected-operation errors.
    #[inline(always)]
    fn add_foreign(&self, value: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        // Foreign callbacks may resize the input list and remove its current item.
        // Own a reference before dispatch; exact native kernels finish all input
        // reads before allocation and do not call user arithmetic methods.
        crate::interop::reject_nat(value, "Delta.apply_many", "value")?;
        python_add(value, self.slf)
    }
}

/// Run both required addition turns for a date subtype and an exact Delta.
///
/// These native layouts cannot inherit from each other, so Python always gives
/// the date's live addition slot the first turn. Patched methods, user results,
/// errors and NotImplemented all retain that order. The immutable Delta then
/// uses the same reflected method as its numeric slot, without redispatching.
/// # Errors
/// Propagates either operation's exception; preserves the numeric panic policy.
#[inline(never)]
fn add_date_subclass<'py>(
    batch: &Batch<'_, 'py>,
    value: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    crate::interop::reject_nat(value, "Delta.apply_many", "value")?;
    let slf = batch.slf;
    if let Some(result) = first_addition_turn(value, slf)? {
        return Ok(result);
    }
    catch_unwind(AssertUnwindSafe(|| {
        if let Ok(dt) = value.cast::<PyDateTime>() {
            crate::interop::apply_datetime_fields_vector(batch.fields, batch.empty, value, dt, 1)?
                .ok_or_else(|| crate::error_context::runtime("Datetime kernel returned no result"))
        } else {
            slf.get().__radd__(value)
        }
    }))
    .unwrap_or_else(|_| {
        Err(crate::error_context::runtime(
            "Rust panic while applying Delta",
        ))
    })
}

/// Preserve the live foreign addition turn, then use the prepared native fallback.
///
/// Exact identity is rechecked after callbacks; a changed class uses the same
/// reflected method as ordinary addition. Both operands remain live throughout.
/// # Errors
/// Propagates foreign callback, normalization, arithmetic and allocation errors.
#[inline(never)]
fn add_relative<'py>(
    batch: &Batch<'_, 'py>,
    value: &Bound<'py, PyAny>,
    keys: &[Py<PyString>; 16],
) -> PyResult<Bound<'py, PyAny>> {
    if let Some(result) = first_addition_turn(value, batch.slf)? {
        return Ok(result);
    }
    catch_unwind(AssertUnwindSafe(|| {
        if crate::interop::exact_relative_type(value.py())
            .is_some_and(|class| type_ptr(value) == class)
        {
            let fields = crate::interop::relative_fields_named(value, keys)?;
            batch.allocate_delta(batch.addition.add_fields(fields)?)
        } else {
            batch.slf.get().__radd__(value)
        }
    }))
    .unwrap_or_else(|_| {
        Err(crate::error_context::runtime(
            "Rust panic while applying Delta",
        ))
    })
}

/// Apply value + Delta in input order and return a complete Python list.
///
/// Exact lists use live indexed iteration, matching list iteration after a
/// callback changes their length. Tuple and general iterables preserve their
/// normal iteration. The immutable Delta snapshot is safe across all callbacks.
/// # Errors
/// Propagates iteration/addition errors and translates allocation failures.
pub(crate) fn apply<'py>(
    slf: &Bound<'py, Delta>,
    values: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyList>> {
    let py = slf.py();
    let list = values.cast_exact::<PyList>().ok();
    let tuple = values.cast_exact::<PyTuple>().ok();
    let first = match list {
        Some(list) if !list.is_empty() => match list.get_item(0) {
            Ok(value) => Some(value),
            Err(error) if error.is_instance_of::<pyo3::exceptions::PyIndexError>(py) => None,
            Err(error) => return Err(error),
        },
        _ => None,
    };
    let addition = PreparedAddition::new(slf.get());
    let (delta_type, exact_delta) = ExactType::from_receiver(slf);
    let fields = slf.get().native_value();
    let empty = !slf.get().__bool__();
    let types = match datetime_api(py) {
        Some(api) => Types {
            delta: delta_type,
            datetime: ExactType(api.DateTimeType, PhantomData),
            date: ExactType(api.DateType, PhantomData),
            duration: ExactType(api.DeltaType, PhantomData),
        },
        None => Types {
            delta: delta_type,
            datetime: ExactType::of(py),
            date: ExactType::of(py),
            duration: ExactType::of(py),
        },
    };
    // The first retained item selects the dispatch mode, never the type of
    // later inputs. A mixed list still verifies every item independently.
    let mut native = exact_delta;
    let mut numpy = None;
    let mut dates = false;
    let mut relative = None;
    if exact_delta && let Some(first) = &first {
        let actual = type_ptr(first);
        let builtin = [
            types.delta.0,
            types.datetime.0,
            types.date.0,
            types.duration.0,
        ]
        .contains(&actual);
        numpy = match crate::numpy_scalar::ExactTypes::cached(py) {
            Some(types) => Some(types),
            None if !builtin => crate::numpy_scalar::ExactTypes::for_value(first)?,
            None => None,
        };
        native = builtin || numpy.as_ref().is_some_and(|types| types.matches(first));
        dates = !native && types.date.has_instance(first);
        if !native && !dates && crate::interop::exact_relative_type(py) == Some(actual) {
            relative = Some((actual, crate::interop::relative_keys(py)?));
        }
    }
    let batch = Batch {
        slf,
        fields: &fields,
        empty,
        hours: if native {
            crate::calendar::batch_hours(&fields)
        } else {
            None
        },
        relative_date: if native && fields.absolute().is_empty() {
            crate::civil::RelativeDateMove::prepare(&fields, 1)
        } else {
            None
        },
        native,
        dates,
        relative,
        types: &types,
        addition: &addition,
        numpy,
    };
    let capacity = list.map_or_else(
        || tuple.map_or(0, |values| values.len()),
        |values| values.len(),
    );
    let mut output = Vec::with_capacity(capacity);
    if let Some(list) = list {
        if let Some(first) = first {
            output.push(batch.apply_item(0, &first)?);
        }
        // Read the live length after callbacks, and own each item before any
        // Python operation can remove it. Concurrent truncation ends iteration.
        let mut index = output.len();
        while index < list.len() {
            let value = match list.get_item(index) {
                Ok(value) => value,
                Err(error) if error.is_instance_of::<pyo3::exceptions::PyIndexError>(py) => break,
                Err(error) => return Err(error),
            };
            output.push(batch.apply_item(index, &value)?);
            index += 1;
        }
    } else if let Some(tuple) = tuple {
        for (index, value) in tuple.iter().enumerate() {
            output.push(batch.apply_item(index, &value)?);
        }
    } else {
        for (index, value) in values
            .try_iter()
            .map_err(crate::error_context::external)
            .map_err(|error| {
                crate::error_context::argument(py, error, "Delta.apply_many", "values", values)
            })?
            .enumerate()
        {
            let value = value
                .map_err(crate::error_context::external)
                .map_err(|error| {
                    crate::error_context::item(
                        py,
                        error,
                        "Delta.apply_many",
                        "values",
                        index,
                        None,
                        true,
                    )
                })?;
            output.push(batch.apply_item(index, &value)?);
        }
    }
    PyList::new(py, output)
}

/// Invoke the first turn when the caller has established Python's operand order.
#[inline(always)]
fn first_addition_turn<'py>(
    left: &Bound<'py, PyAny>,
    right: &Bound<'py, Delta>,
) -> PyResult<Option<Bound<'py, PyAny>>> {
    let Some(slot) = addition_slot(left) else {
        return Ok(None);
    };
    // SAFETY: the attached thread holds both operands alive across the numeric
    // slot. The slot returns a new reference, including for NotImplemented,
    // or null with an exception. Consume that reference exactly once.
    unsafe {
        let result = slot(left.as_ptr(), right.as_ptr());
        if result == ffi::Py_NotImplemented() {
            ffi::Py_DECREF(result);
            Ok(None)
        } else {
            Bound::from_owned_ptr_or_err(left.py(), result)
                .map(Some)
                .map_err(crate::error_context::external)
        }
    }
}

/// Read a real numeric addition slot without direct mutable type-field access on t.
fn addition_slot(value: &Bound<'_, PyAny>) -> Option<ffi::binaryfunc> {
    #[cfg(Py_GIL_DISABLED)]
    {
        let ty = value.get_type();
        // SAFETY: ty owns a reference to the live type during the SDK lookup.
        let slot = unsafe { ffi::PyType_GetSlot(ty.as_type_ptr(), ffi::Py_nb_add) };
        if slot.is_null() {
            None
        } else {
            // SAFETY: Py_nb_add denotes exactly binaryfunc; value retains its type.
            Some(unsafe { std::mem::transmute::<*mut std::ffi::c_void, ffi::binaryfunc>(slot) })
        }
    }
    #[cfg(not(Py_GIL_DISABLED))]
    {
        // SAFETY: the conventional GIL protects the retained value's live slots.
        unsafe { (*type_ptr(value)).tp_as_number.as_ref() }.and_then(|number| number.nb_add)
    }
}
