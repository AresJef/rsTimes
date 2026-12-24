//! Exact nanosecond Delta values with checked Python protocol boundaries.
//! Storage and arithmetic have one native model; target adapters decide capacity
//! and final date/datetime/column precision. No legacy packed-us representation.

pub(crate) use crate::numeric::index_integer;
use crate::numpy_scalar::{ExactDeltaScalar, ExactTypes};
use core::fmt::{self, Write};
use pyo3::prelude::*;
use pyo3::types::{
    PyBool, PyDate, PyDateAccess, PyDateTime, PyDelta, PyDict, PyList, PyString, PyTuple, PyType,
};
use std::borrow::Cow;
use std::sync::atomic::{AtomicIsize, Ordering};

use rstimes_core::delta::fixed;
mod prepare;
mod runtime;
pub(crate) use prepare::{
    FixedFractions, configure_names, normalize_relative_fields, python_error, relative_input,
};
pub(crate) use rstimes_core::delta::value;

/// Immutable calendar and clock adjustment for dates, datetimes, and rsTimes columns.
#[pyclass(
    frozen,
    subclass,
    immutable_type,
    module = "rstimes.delta",
    crate = "crate::protocol::delta_type"
)]
pub struct Delta {
    value: value::DeltaValue,
    hash_code: AtomicIsize,
}

impl Delta {
    /// CPython reserves -1 for errors, so it alone denotes an empty cache.
    #[inline(always)]
    pub(crate) fn cached_hash(&self) -> isize {
        self.hash_code.load(Ordering::Relaxed)
    }

    fn binary_op<'py>(
        &self,
        other: &Bound<'py, PyAny>,
        subtract: bool,
        reverse: bool,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = other.py();
        let accepts_date = !subtract || reverse;
        // Exact scalar types are disjoint from the builtin and dateutil operands.
        // On a cold cache, let builtin operations finish without importing NumPy.
        let checked_exact_numpy = if let Some(types) = ExactTypes::cached(py) {
            match types.classify_exact_delta_scalar(other, accepts_date)? {
                ExactDeltaScalar::Matched(value) => {
                    return self.apply_numpy(py, value, subtract, reverse, false);
                }
                ExactDeltaScalar::RejectedDate => return Ok(py.NotImplemented().into_bound(py)),
                ExactDeltaScalar::NotExact => true,
            }
        } else {
            false
        };
        if !accepts_date
            && let Ok(date) = other.cast::<PyDateTime>()
            && date.get_year() == 1
        {
            crate::interop::reject_nat(other, "Delta.__sub__", "other")?;
        }
        if let Ok(rhs) = other.cast::<Self>() {
            if reverse {
                return Ok(py.NotImplemented().into_bound(py));
            }
            return Bound::new(py, self.combine(&rhs.borrow(), subtract)?).map(Bound::into_any);
        }
        if accepts_date
            && let Some(result) =
                crate::interop::apply_date(self, other, if subtract { -1 } else { 1 })?
        {
            return Ok(result);
        }
        if let Ok(rhs) = other.cast::<PyDelta>() {
            return Bound::new(py, self.with_duration(rhs, subtract, subtract && reverse)?)
                .map(Bound::into_any);
        }
        // Even rejected exact dates must bypass the optional dateutil lookup.
        if !checked_exact_numpy {
            match crate::numpy_scalar::classify_exact_delta_scalar(other, accepts_date)? {
                ExactDeltaScalar::Matched(value) => {
                    return self.apply_numpy(py, value, subtract, reverse, false);
                }
                ExactDeltaScalar::RejectedDate => return Ok(py.NotImplemented().into_bound(py)),
                ExactDeltaScalar::NotExact => {}
            }
        }
        if crate::interop::is_relativedelta(other)? {
            return Bound::new(
                py,
                self.with_relative_fields(
                    crate::interop::read_relative_fields(other)?,
                    subtract,
                    reverse,
                )?,
            )
            .map(Bound::into_any);
        }
        if let Some(value) = crate::numpy_scalar::delta_scalar(other, accepts_date)? {
            return self.apply_numpy(py, value, subtract, reverse, false);
        }
        Ok(py.NotImplemented().into_bound(py))
    }
}

struct ReprBuffer {
    bytes: [u8; 320],
    used: usize,
}

impl Write for ReprBuffer {
    #[inline]
    fn write_str(&mut self, text: &str) -> fmt::Result {
        let end = self.used + text.len();
        self.bytes
            .get_mut(self.used..end)
            .ok_or(fmt::Error)?
            .copy_from_slice(text.as_bytes());
        self.used = end;
        Ok(())
    }
}

fn write_fields(text: &mut impl Write, value: &value::DeltaValue) -> fmt::Result {
    let (hours, minutes, seconds, micros, nanos) = value.clock_parts();
    let relative = [
        value.years,
        i64::from(value.months()),
        value.days,
        i64::from(hours),
        i64::from(minutes),
        i64::from(seconds),
        i64::from(micros),
        i64::from(nanos),
    ];
    let mut separator = "";
    for (name, number) in value::FIELD_NAMES.iter().zip(relative) {
        if number != 0 {
            text.write_str(separator)?;
            text.write_str(name)?;
            text.write_char('=')?;
            write!(text, "{number}")?;
            separator = ", ";
        }
    }
    let absolute = value.absolute();
    if !absolute.is_empty() {
        for (name, field) in value::FIELD_NAMES[relative.len()..]
            .iter()
            .zip(value::AbsoluteField::ALL)
        {
            let Some(number) = absolute.get(field) else {
                continue;
            };
            text.write_str(separator)?;
            text.write_str(name)?;
            text.write_char('=')?;
            if field == value::AbsoluteField::Weekday {
                text.write_str(["MO", "TU", "WE", "TH", "FR", "SA", "SU"][number as usize])?;
            } else {
                write!(text, "{number}")?;
            }
            separator = ", ";
        }
    }
    text.write_str(")>")
}

fn representation<'py>(slf: &Bound<'py, Delta>) -> PyResult<Bound<'py, PyString>> {
    let py = slf.py();
    let failure = |_| crate::error_context::runtime("Delta representation exceeds buffer");
    if slf.is_exact_instance_of::<Delta>() {
        let mut text = ReprBuffer {
            bytes: [0; 320],
            used: 0,
        };
        text.write_str("<'Delta' (").map_err(failure)?;
        write_fields(&mut text, &slf.get().value).map_err(failure)?;
        // SAFETY: write_str is the only writer. It appends complete UTF-8
        // strings and advances used only after copying all their bytes.
        let output = unsafe { std::str::from_utf8_unchecked(&text.bytes[..text.used]) };
        return Ok(PyString::new(py, output));
    }
    let class_name = slf
        .as_any()
        .getattr(pyo3::intern!(py, "__class__"))
        .map_err(crate::error_context::external)?
        .getattr(pyo3::intern!(py, "__name__"))
        .map_err(crate::error_context::external)?;
    let class = class_name.extract::<Cow<'_, str>>()?;
    let mut text = format!("<'{class}' (");
    write_fields(&mut text, &slf.get().value).map_err(failure)?;
    Ok(PyString::new(py, &text))
}

#[pymethods]
impl Delta {
    /// Keep NumPy scalar operands intact until reflected Delta dispatch.
    #[classattr]
    fn __array_priority__() -> f64 {
        1000.0
    }
    /// Convert a dateutil.relativedelta into a Delta.
    #[classmethod]
    pub(crate) fn from_relativedelta(
        _class: &Bound<'_, PyType>,
        rd: &Bound<'_, PyAny>,
    ) -> PyResult<Self> {
        crate::interop::relativedelta_fields(rd)
            .map(Self::from_value)
            .map_err(|error| {
                crate::error_context::argument(rd.py(), error, "Delta.from_relativedelta", "rd", rd)
            })
    }
    /// Convert this Delta to a datetime.timedelta, measured from start when needed.
    #[pyo3(signature = (start=None))]
    pub(crate) fn to_timedelta<'py>(
        slf: &Bound<'py, Self>,
        start: Option<&Bound<'py, PyAny>>,
    ) -> PyResult<Bound<'py, PyDelta>> {
        let py = slf.py();
        (|| {
            if let Some(start) = start {
                crate::interop::reject_nat(start, "Delta.to_timedelta", "start")?;
                if !start.is_instance_of::<PyDate>() {
                    return Err(crate::error_context::type_error(
                        "start must be a date or datetime",
                    ));
                }
                if slf.is_exact_instance_of::<Self>()
                    && let Some(span) = crate::interop::builtin_span(slf.get(), start)?
                {
                    return Ok(span);
                }
                if let Some(span) = crate::interop::timestamp_span(slf, start)? {
                    return Ok(span);
                }
                let target = start.add(slf).map_err(crate::error_context::external)?;
                let difference = target.sub(start).map_err(crate::error_context::external)?;
                let difference = difference.cast_into::<PyDelta>().map_err(|_| {
                    crate::error_context::type_error("start arithmetic did not produce a timedelta")
                })?;
                return crate::interop::standard_span(&difference);
            }
            slf.get().fixed_timedelta(py)
        })()
        .map_err(|error| {
            let none = py.None();
            crate::error_context::argument(
                py,
                error,
                "Delta.to_timedelta",
                "start",
                start.unwrap_or(none.bind(py)),
            )
        })
    }
    /// Add this Delta to every item in values and return a list in input order.
    fn apply_many<'py>(
        slf: &Bound<'py, Self>,
        values: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyList>> {
        crate::bulk::apply(slf, values)
    }

    /// Allocate and initialize an immutable Delta (or subclass) instance.
    #[new]
    #[pyo3(signature = (*args, **kwargs), text_signature = "(years=0, quarters=0, months=0, weeks=0, days=0, hours=0, minutes=0, seconds=0, milliseconds=0, microseconds=0, year=None, month=None, day=None, weekday=None, hour=None, minute=None, second=None, millisecond=None, microsecond=None, *, nanoseconds=0, nanosecond=None)")]
    fn new(args: &Bound<'_, PyTuple>, kwargs: Option<&Bound<'_, PyDict>>) -> PyResult<Self> {
        Self::construct_tuple_dict(args, kwargs)
    }

    /// Leave an already constructed immutable Delta unchanged.
    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(&self, args: &Bound<'_, PyTuple>, kwargs: Option<&Bound<'_, PyDict>>) {
        let _ = (args, kwargs);
    }

    /// Return True if any relative amount is nonzero or any absolute field is set.
    pub(crate) fn __bool__(&self) -> bool {
        self.value.is_nonzero()
    }

    /// Return True if another Delta has identical normalized fields.
    pub(crate) fn __eq__<'py>(
        slf: &Bound<'py, Self>,
        other: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = other.py();
        let Ok(rhs) = other.cast::<Self>() else {
            return Ok(py.NotImplemented().into_bound(py));
        };
        if !(slf.is_exact_instance_of::<Self>() && rhs.is_exact_instance_of::<Self>())
            && !crate::protocol::same_value_semantics(slf, rhs, pyo3::ffi::Py_EQ)?
        {
            return Ok(py.NotImplemented().into_bound(py));
        }
        Ok(PyBool::new(py, slf.get().native_eq(rhs.get()))
            .to_owned()
            .into_any())
    }

    /// Return True if another Delta differs in any normalized field.
    pub(crate) fn __ne__<'py>(
        slf: &Bound<'py, Self>,
        other: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = other.py();
        // Ordinary inherited values need only their existing semantic check.
        // Delegate to Python equality only when that native path does not apply.
        if let Ok(rhs) = other.cast::<Self>()
            && ((slf.is_exact_instance_of::<Self>() && rhs.is_exact_instance_of::<Self>())
                || crate::protocol::same_value_semantics(slf, rhs, pyo3::ffi::Py_NE)?)
        {
            return Ok(PyBool::new(py, !slf.get().native_eq(rhs.get()))
                .to_owned()
                .into_any());
        }
        if let Some(result) = crate::protocol::inherited_inequality(slf, other)? {
            return Ok(result);
        }
        Ok(py.NotImplemented().into_bound(py))
    }

    /// Return the version 2 serialization tuple used by pickle and copy.
    fn __getstate__<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        crate::state::capture(slf).map_err(|error| {
            crate::error_context::argument(
                slf.py(),
                error,
                "Delta.__getstate__",
                "arguments",
                slf.as_any(),
            )
        })
    }
    /// Restore saved subclass attributes while keeping this Delta's fields unchanged.
    fn __setstate__(slf: &Bound<'_, Self>, state: &Bound<'_, PyAny>) -> PyResult<()> {
        crate::state::restore(slf, state).map_err(|error| {
            crate::error_context::argument(slf.py(), error, "Delta.__setstate__", "state", state)
        })
    }
    /// Return the pickle reconstruction recipe for the requested protocol.
    fn __reduce_ex__<'py>(slf: &Bound<'py, Self>, _protocol: i32) -> PyResult<Bound<'py, PyAny>> {
        crate::state::reduce_ex(slf).map_err(|error| {
            crate::error_context::argument(
                slf.py(),
                error,
                "Delta.__reduce_ex__",
                "arguments",
                slf.as_any(),
            )
        })
    }
    /// Return the pickle reconstruction recipe for this Delta.
    fn __reduce__<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        crate::state::reduce(slf).map_err(|error| {
            crate::error_context::argument(
                slf.py(),
                error,
                "Delta.__reduce__",
                "arguments",
                slf.as_any(),
            )
        })
    }

    /// Return a hash derived from the normalized relative and absolute fields.
    #[inline]
    pub(crate) fn __hash__(&self) -> isize {
        let cached = self.cached_hash();
        if cached != -1 {
            return cached;
        }
        self.compute_hash()
    }

    /// Return a readable summary of the class name and all active fields.
    pub(crate) fn __repr__<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyString>> {
        representation(slf)
    }

    /// Negate all relative fields while keeping absolute field replacements unchanged.
    #[inline(always)]
    pub(crate) fn __neg__(slf: &Bound<'_, Self>) -> PyResult<Self> {
        slf.get()
            .value
            .negated()
            .map(Self::from_value)
            .map_err(|error| {
                crate::error_context::argument(
                    slf.py(),
                    prepare::python_error(error),
                    "Delta.__neg__",
                    "value",
                    slf.as_any(),
                )
            })
    }

    /// Make the calendar group and fixed-duration group non-negative independently.
    #[inline(always)]
    pub(crate) fn __abs__(slf: &Bound<'_, Self>) -> PyResult<Self> {
        slf.get()
            .value
            .magnitude()
            .map(Self::from_value)
            .map_err(|error| {
                crate::error_context::argument(
                    slf.py(),
                    prepare::python_error(error),
                    "Delta.__abs__",
                    "value",
                    slf.as_any(),
                )
            })
    }

    /// Normalized relative years, including whole years carried from months and quarters.
    #[getter]
    fn years(&self) -> i64 {
        self.value.years
    }
    /// Normalized relative months remaining after whole years (0..11).
    #[getter]
    fn months(&self) -> i64 {
        i64::from(self.value.months())
    }
    /// Normalized relative days, including weeks and whole days carried from clock units.
    #[getter]
    fn days(&self) -> i64 {
        self.value.days
    }
    /// Normalized relative hours remaining after whole days (0..23).
    #[getter]
    fn hours(&self) -> i64 {
        i64::from(self.value.clock_parts().0)
    }
    /// Normalized relative minutes remaining after whole hours (0..59).
    #[getter]
    fn minutes(&self) -> i64 {
        i64::from(self.value.clock_parts().1)
    }
    /// Normalized relative seconds remaining after whole minutes (0..59).
    #[getter]
    fn seconds(&self) -> i64 {
        i64::from(self.value.clock_parts().2)
    }
    /// Normalized relative microseconds remaining after whole seconds (0..999999).
    #[getter]
    fn microseconds(&self) -> i64 {
        i64::from(self.value.clock_parts().3)
    }
    /// Absolute year replacement (1..9999), or None when unset.
    #[getter]
    fn year(&self) -> Option<i64> {
        self.value.absolute().get(value::AbsoluteField::Year)
    }
    /// Absolute month replacement (1..12), or None when unset.
    #[getter]
    fn month(&self) -> Option<i64> {
        self.value.absolute().get(value::AbsoluteField::Month)
    }
    /// Absolute day-of-month replacement (1..31), or None when unset.
    #[getter]
    fn day(&self) -> Option<i64> {
        self.value.absolute().get(value::AbsoluteField::Day)
    }
    /// Absolute ISO weekday replacement (0=Monday through 6=Sunday), or None.
    #[getter]
    fn weekday(&self) -> Option<i64> {
        self.value.absolute().get(value::AbsoluteField::Weekday)
    }
    /// Absolute hour replacement (0..23), or None when unset.
    #[getter]
    fn hour(&self) -> Option<i64> {
        self.value.absolute().get(value::AbsoluteField::Hour)
    }
    /// Absolute minute replacement (0..59), or None when unset.
    #[getter]
    fn minute(&self) -> Option<i64> {
        self.value.absolute().get(value::AbsoluteField::Minute)
    }
    /// Absolute second replacement (0..59), or None when unset.
    #[getter]
    fn second(&self) -> Option<i64> {
        self.value.absolute().get(value::AbsoluteField::Second)
    }
    /// Absolute microsecond replacement (0..999999), or None when unset.
    #[getter]
    fn microsecond(&self) -> Option<i64> {
        self.value.absolute().get(value::AbsoluteField::Microsecond)
    }
    /// Normalized relative nanoseconds remaining after whole microseconds (0..999).
    #[getter]
    fn nanoseconds(&self) -> i64 {
        i64::from(self.value.clock_parts().4)
    }
    /// Absolute nanosecond replacement after the microsecond digits (0..999), or None.
    #[getter]
    fn nanosecond(&self) -> Option<i64> {
        self.value.absolute().get(value::AbsoluteField::Nanosecond)
    }
}

impl Delta {
    /// Apply this Delta to a date/datetime/NumPy datetime64, or combine it with another duration.
    pub(crate) fn __add__<'py>(&self, other: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        self.binary_op(other, false, false)
    }

    /// Apply reflected addition (other + self) to a date, duration, or NumPy scalar.
    pub(crate) fn __radd__<'py>(&self, other: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        self.binary_op(other, false, true)
    }

    /// Subtract this Delta from a left-hand date, duration, or NumPy scalar (other - self).
    pub(crate) fn __rsub__<'py>(&self, other: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        self.binary_op(other, true, true)
    }

    /// Subtract another duration from this Delta, returning a new base Delta.
    pub(crate) fn __sub__<'py>(&self, other: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        self.binary_op(other, true, false)
    }
}
