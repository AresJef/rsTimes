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
        // SAFETY: the receiver is live and attached. Both checks compare real
        // type identity, including the installed conventional-GIL cache.
        let exact = unsafe { crate::protocol::is_cached_exact_delta(receiver.as_ptr()) }
            || receiver.is_exact_instance_of::<Delta>();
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

#[cfg(not(Py_GIL_DISABLED))]
#[inline(always)]
unsafe fn borrow_list_item<'a, 'py>(
    values: &'a Bound<'py, PyList>,
    index: usize,
) -> Borrowed<'a, 'py, PyAny> {
    // SAFETY: the caller holds the GIL and checked the live length without
    // intervening Python code. Finish all reads or take ownership of the item
    // before a callback or allocation can remove it from the list.
    unsafe {
        Borrowed::from_ptr(
            values.py(),
            ffi::PyList_GET_ITEM(values.as_ptr(), index as isize),
        )
    }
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
        self.add_foreign(value)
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
        let value = value.clone();
        python_add(&value, self.slf)
    }
}

/// Fill a live exact list using one fixed batch dispatch mode.
///
/// Foreign-first batches already select full Python dispatch for every item.
/// Keep their loop frame independent of the unused native calendar/Delta paths;
/// both modes still own items across callbacks and reread the live input size.
/// # Errors
/// Propagates the same input, arithmetic and output errors as the general loop.
#[inline(never)]
fn fill_list<'py, const NATIVE: bool>(
    batch: &Batch<'_, 'py>,
    values: &Bound<'py, PyList>,
    mut output: Output<'py>,
    start: usize,
) -> PyResult<Bound<'py, PyList>> {
    let mut index = start;
    while index < values.len() {
        // SAFETY: The live length was checked under the GIL. No callback runs
        // before borrowing this slot; foreign dispatch owns it before calling
        // Python, and native kernels finish reads before any allocation.
        #[cfg(not(Py_GIL_DISABLED))]
        let value = unsafe { borrow_list_item(values, index) };
        #[cfg(Py_GIL_DISABLED)]
        let value = values.get_item(index)?;
        let result = if NATIVE {
            batch.add(&value)
        } else {
            batch.add_foreign(&value)
        }
        .map_err(|error| {
            // A foreign callback may have removed this borrowed slot. Its
            // item was owned during that callback and its error was fetched
            // before release; reporting the index needs no later item access.
            crate::error_context::item(
                values.py(),
                error,
                "Delta.apply_many",
                "values",
                index,
                None,
                false,
            )
        })?;
        output.push(result)?;
        index += 1;
    }
    output.finish()
}

/// Keep native arithmetic lists ahead of calendar and foreign preparation.
///
/// Each item is checked independently. A later foreign item still receives full
/// dispatch, and the live input length is reread after every possible callback.
/// Calendar preparation is deferred until the first mixed item; the remaining
/// suffix then uses the ordinary loop without assuming a homogeneous list.
///
/// # Errors
/// Preserves checked arithmetic, foreign callbacks and output allocation errors.
#[inline(never)]
fn fill_arithmetic_list<'py>(
    slf: &Bound<'py, Delta>,
    values: &Bound<'py, PyList>,
    addition: &PreparedAddition,
    arithmetic_types: (ExactType<Delta>, ExactType<PyDelta>),
    numpy: Option<crate::numpy_scalar::ExactTypes>,
    mut output: Output<'py>,
    first: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyList>> {
    let (delta_type, duration_type) = arithmetic_types;
    // The first item was already taken before preparation/output allocation.
    // Keep that object even if a collection callback changed the live list.
    let operand = Operand::new(first);
    let first_result = (|| -> PyResult<Bound<'py, PyAny>> {
        Ok(if let Some(delta) = operand.cast(&delta_type) {
            delta_type.allocate(slf.py(), addition.add_delta(delta.get())?)?
        } else if let Some(duration) = operand.cast(&duration_type) {
            delta_type.allocate(slf.py(), addition.add_duration(duration)?)?
        } else {
            first.add(slf).map_err(crate::error_context::external)?
        })
    })()
    .map_err(|error| {
        crate::error_context::argument(
            values.py(),
            error,
            "Delta.apply_many",
            "values[0]",
            values.as_any(),
        )
    })?;
    output.push(first_result)?;
    let mut index = 1;
    while index < values.len() {
        // SAFETY: The live input list owns this slot under the GIL. The exact
        // type check proves the Delta layout; its complete payload is read
        // before allocation. Other items enter the ordinary loop at this index,
        // retaining Batch::add's callback ownership.
        #[cfg(not(Py_GIL_DISABLED))]
        let value = unsafe { borrow_list_item(values, index) };
        #[cfg(Py_GIL_DISABLED)]
        let value = values.get_item(index)?;
        let operand = Operand::new(&value);
        let result = if let Some(delta) = operand.cast(&delta_type) {
            addition.add_delta(delta.get())
        } else if let Some(duration) = operand.cast(&duration_type) {
            addition.add_duration(duration)
        } else {
            break;
        }
        .map_err(|error| {
            // A foreign callback may have removed this borrowed slot. Its
            // item was owned during that callback and its error was fetched
            // before release; reporting the index needs no later item access.
            crate::error_context::item(
                values.py(),
                error,
                "Delta.apply_many",
                "values",
                index,
                None,
                false,
            )
        })?;
        output.push(delta_type.allocate(slf.py(), result)?)?;
        index += 1;
    }
    if index >= values.len() {
        return output.finish();
    }
    // Build the complete context once at the first mixed item, then retain
    // ordinary native/foreign dispatch for the remaining live list.
    let fields = slf.get().native_value();
    let types = Types {
        delta: delta_type,
        datetime: ExactType::of(slf.py()),
        date: ExactType::of(slf.py()),
        duration: duration_type,
    };
    let batch = Batch {
        slf,
        fields: &fields,
        empty: !slf.get().__bool__(),
        hours: crate::calendar::batch_hours(&fields),
        relative_date: fields
            .absolute()
            .is_empty()
            .then(|| crate::civil::RelativeDateMove::prepare(&fields, 1))
            .flatten(),
        native: true,
        types: &types,
        addition,
        numpy,
    };
    fill_list::<true>(&batch, values, output, index)
}

/// Fill a foreign-first list using the public Python addition protocol.
///
/// Every input has a strong reference across callbacks. Errors are fetched
/// before releasing it; the visible output always contains complete objects.
/// # Errors
/// Propagates Python operation and output allocation errors unchanged.
#[inline(never)]
fn fill_foreign_list<'py, const DATE: bool, const RELATIVE: bool>(
    batch: &Batch<'_, 'py>,
    values: &Bound<'py, PyList>,
    mut output: Output<'py>,
) -> PyResult<Bound<'py, PyList>> {
    let slf = batch.slf;
    let py = values.py();
    let relative_type = crate::interop::exact_relative_type(py).unwrap_or(std::ptr::null_mut());
    let relative_keys = RELATIVE.then(|| crate::interop::relative_keys(py));
    let date_type = DATE.then(|| ExactType::<PyDate>::of(py));
    // used is also the number of consumed inputs; callbacks can change Python
    // lists, but cannot change this Rust counter. Keep only one live index.
    while output.used < values.len() {
        // SAFETY: The GIL and freshly checked live size protect the slot.
        // Its new reference survives callbacks which remove it from the list.
        #[cfg(not(Py_GIL_DISABLED))]
        let value = unsafe { borrow_list_item(values, output.used) }.to_owned();
        #[cfg(Py_GIL_DISABLED)]
        let value = values.get_item(output.used)?;
        let result = if date_type.as_ref().is_some_and(|ty| ty.has_instance(&value)) {
            add_date_subclass(batch, &value)
        } else if RELATIVE && type_ptr(&value) == relative_type {
            add_relative(
                batch,
                &value,
                relative_keys
                    .as_ref()
                    .ok_or_else(|| crate::error_context::runtime("Missing relative names"))?,
            )
        } else {
            crate::interop::reject_nat(&value, "Delta.apply_many", "value")
                .and_then(|()| python_add(&value, slf))
        };
        // Keep the current item alive while formatting failure context. Python
        // callbacks may already have removed this item from the input list.
        let result = result.map_err(|error| {
            crate::error_context::item(
                py,
                error,
                "Delta.apply_many",
                "values",
                output.used,
                Some(&value),
                false,
            )
        });
        // Preserve error-fetch-before-destructor ordering of the Bound path.
        drop(value);
        output.push(result?)?;
    }
    output.finish()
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
    let initial_output =
        if values.is_exact_instance_of::<PyList>() && values.cast::<PyList>()?.is_empty() {
            let output = Output::new(py, 0)?;
            // Allocation may permit collection callbacks. Recheck the live input;
            // if it grew, reuse this output and retain ordinary dynamic traversal.
            if values.cast::<PyList>()?.is_empty() {
                return output.finish();
            }
            Some(output)
        } else {
            None
        };
    let list = values.cast_exact::<PyList>().ok();
    let first = list
        .filter(|list| !list.is_empty())
        .map(|list| list.get_item(0))
        .transpose()?;
    let addition = PreparedAddition::new(slf.get());
    // The installed exact-base cache already proves the receiver's live type;
    // other builds and subclasses retain the normal SDK identity lookup.
    let (delta_type, exact_delta) = ExactType::from_receiver(slf);
    if exact_delta && values.is_exact_instance_of::<PyList>() {
        let values = values.cast::<PyList>()?;
        if !values.is_empty() {
            let duration_type = match datetime_api(py) {
                Some(api) => ExactType(api.DeltaType, PhantomData),
                None => ExactType::of(py),
            };
            // SAFETY: The nonempty exact list owns its first item under the GIL.
            // This selects a loop only; each later item is checked independently.
            let initial = first
                .as_ref()
                .ok_or_else(|| crate::error_context::runtime("missing initial list item"))?;
            let actual = type_ptr(initial);
            if actual == delta_type.0 || actual == duration_type.0 {
                // Capture existing NumPy identities before any result allocation,
                // preserving the original first-item preparation across callbacks.
                // Exact arithmetic inputs reuse the proven native identities.
                let numpy = crate::numpy_scalar::ExactTypes::cached(py);
                let output = match initial_output {
                    Some(output) => output,
                    None => Output::new(py, values.len())?,
                };
                return fill_arithmetic_list(
                    slf,
                    values,
                    &addition,
                    (delta_type, duration_type),
                    numpy,
                    output,
                    initial,
                );
            }
        }
    }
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
    let capacity = if values.is_exact_instance_of::<PyList>() {
        values.cast::<PyList>()?.len()
    } else if values.is_exact_instance_of::<PyTuple>() {
        values.cast::<PyTuple>()?.len()
    } else {
        0
    };
    // A first foreign operand chooses full Python dispatch for the whole
    // sequence. This is correct for later builtin values too, and avoids four
    // redundant type comparisons per item in ordinary foreign batches.
    let numpy = if exact_delta && values.is_exact_instance_of::<PyList>() && capacity > 0 {
        let first = first
            .as_ref()
            .ok_or_else(|| crate::error_context::runtime("missing initial list item"))?;
        match crate::numpy_scalar::ExactTypes::cached(py) {
            Some(types) => Some(types),
            None => crate::numpy_scalar::ExactTypes::for_value(first)?,
        }
    } else {
        None
    };
    let native = if exact_delta && values.is_exact_instance_of::<PyList>() && capacity > 0 {
        let first = first
            .as_ref()
            .ok_or_else(|| crate::error_context::runtime("missing initial list item"))?;
        let actual = type_ptr(first);
        numpy.as_ref().is_some_and(|types| types.matches(first))
            || [
                types.delta.0,
                types.datetime.0,
                types.date.0,
                types.duration.0,
            ]
            .contains(&actual)
    } else {
        exact_delta
    };
    // Callback-free native results benefit from one initialized allocation.
    // For subclasses/foreign operands, a growing list avoids initializing None
    // and makes cyclic GC scan only the completed prefix during callbacks.
    // An exact tuple has a stable length. Output still publishes only complete
    // objects, so callbacks may safely inspect or change its initialized prefix.
    let reserved = if exact_delta
        && (values.is_exact_instance_of::<PyTuple>()
            || (native && values.is_exact_instance_of::<PyList>()))
    {
        capacity
    } else {
        0
    };
    let mut output = match initial_output {
        Some(output) => output,
        None => Output::new(py, reserved)?,
    };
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
        types: &types,
        addition: &addition,
        numpy,
    };
    if values.is_exact_instance_of::<PyList>() {
        let values = values.cast::<PyList>()?;
        if let Some(first) = &first {
            output.push(batch.add(first).map_err(|error| {
                crate::error_context::item(
                    py,
                    error,
                    "Delta.apply_many",
                    "values",
                    0,
                    Some(first),
                    false,
                )
            })?)?;
        }
        return if native {
            fill_list::<true>(&batch, values, output, usize::from(first.is_some()))
        } else {
            if exact_delta
                && first
                    .as_ref()
                    .is_some_and(|item| types.date.has_instance(item))
            {
                fill_foreign_list::<true, false>(&batch, values, output)
            } else if exact_delta
                && first.as_ref().is_some_and(|item| {
                    crate::interop::exact_relative_type(py)
                        .is_some_and(|class| type_ptr(item) == class)
                })
            {
                fill_foreign_list::<false, true>(&batch, values, output)
            } else {
                fill_foreign_list::<false, false>(&batch, values, output)
            }
        };
    } else if values.is_exact_instance_of::<PyTuple>() {
        for (index, value) in values.cast::<PyTuple>()?.iter().enumerate() {
            output.push(batch.add(&value).map_err(|error| {
                crate::error_context::item(
                    py,
                    error,
                    "Delta.apply_many",
                    "values",
                    index,
                    Some(&value),
                    false,
                )
            })?)?;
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
            output.push(batch.add(&value).map_err(|error| {
                crate::error_context::item(
                    py,
                    error,
                    "Delta.apply_many",
                    "values",
                    index,
                    Some(&value),
                    false,
                )
            })?)?;
        }
    }
    output.finish()
}

/// A result list publishing only initialized result slots.
///
/// Spare capacity stays outside the visible size. Checked replacement also
/// handles callbacks that discover and modify the published list through GC.
struct Output<'py> {
    list: Bound<'py, PyList>,
    reserved: usize,
    used: usize,
}

impl<'py> Output<'py> {
    /// Allocate the expected list once, checking allocation before any writes.
    /// # Errors
    /// Propagates Python allocation failure.
    fn new(py: Python<'py>, length: usize) -> PyResult<Self> {
        #[cfg(Py_GIL_DISABLED)]
        let list = PyList::empty(py);
        #[cfg(not(Py_GIL_DISABLED))]
        let list = {
            // SAFETY: The input length fits Py_ssize_t. PyList_New returns a
            // new reference or null with an exception, both handled by Bound.
            let list =
                unsafe { Bound::from_owned_ptr_or_err(py, ffi::PyList_New(length as isize))? }
                    .cast_into::<PyList>()?;
            // SAFETY: PyList_New allocated null slots, and no Python callback runs
            // before this full-ABI size update. No slot owns a reference yet. GC and
            // error cleanup must see size zero while allocated capacity is retained.
            unsafe {
                (*list.as_ptr().cast::<ffi::PyListObject>()).ob_base.ob_size = 0;
            }
            list
        };
        Ok(Self {
            list,
            reserved: length,
            used: 0,
        })
    }

    /// Install an owned result or append if callbacks expanded the input.
    /// # Errors
    /// Preserves growth allocation errors without exposing a partial result.
    #[inline(always)]
    fn push(&mut self, value: Bound<'py, PyAny>) -> PyResult<()> {
        #[cfg(Py_GIL_DISABLED)]
        {
            // The initialized prefix remains observable to actual callbacks.
            // Public list operations synchronize their storage. We retain no
            // raw slot or native guard across any destructor callback; CPython
            // owns its internal critical-section and reentry protocol.
            if self.used < self.list.len() {
                self.list.set_item(self.used, value)?;
            } else {
                self.list.append(value)?;
            }
        }
        #[cfg(not(Py_GIL_DISABLED))]
        {
            // SAFETY: the exact list is live under the GIL. Read its current size
            // once before any callback; publication below still owns every slot.
            let list = self.list.as_ptr().cast::<ffi::PyListObject>();
            let length = unsafe { (*list).ob_base.ob_size };
            if self.used < length as usize {
                // SAFETY: Every visible slot is initialized before callbacks. The GIL
                // and freshly checked live size protect GET/SET with no intervening
                // callback. Install the new owned reference before decref can run a
                // destructor; no access to old follows that decref.
                unsafe {
                    let old = ffi::PyList_GET_ITEM(self.list.as_ptr(), self.used as isize);
                    ffi::PyList_SET_ITEM(self.list.as_ptr(), self.used as isize, value.into_ptr());
                    ffi::Py_DECREF(old);
                }
            } else {
                // SAFETY: This owned exact CPython list is accessed with the GIL.
                // Its live size/capacity are read after callbacks. An allocated
                // slot beyond size has no owned reference. Store the owned result
                // before publishing size; neither action invokes Python, so GC can
                // only observe the fully initialized prefix. Public append handles
                // growth and allocation errors when no spare capacity remains.
                unsafe {
                    if (*list).allocated > length {
                        (*list).ob_item.add(length as usize).write(value.into_ptr());
                        (*list).ob_base.ob_size = length + 1;
                    } else {
                        self.list.append(value)?;
                    }
                }
            }
        }
        self.used += 1;
        Ok(())
    }

    /// Preserve final reservation-based trimming after a shortened input.
    /// # Errors
    /// Propagates truncation allocation errors.
    fn finish(self) -> PyResult<Bound<'py, PyList>> {
        if self.used < self.reserved {
            self.list.del_slice(self.used, self.reserved)?;
        }
        Ok(self.list)
    }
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
