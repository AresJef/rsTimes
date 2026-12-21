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
///
/// Plural parameters shift a date or clock by a relative amount (such as
/// months=1 or hours=-2). Singular parameters replace specific fields in the
/// result (such as day=15 or hour=0).
///
/// Parameters
/// ----------
/// years, quarters, months : int, default 0
///     Calendar units to add or subtract. Require integers (booleans and
///     floats are rejected).
/// weeks, days, hours, minutes, seconds, milliseconds, microseconds : int | float, default 0
///     Fixed-duration units to add or subtract. Integer inputs stay exact;
///     float fractions are combined and rounded once to the nearest
///     nanosecond, with ties to even. Booleans are rejected.
/// nanoseconds : int | float, keyword-only, default 0
///     Relative nanoseconds combined with the other fixed-duration units.
/// year, month, day : int | None, default None
///     Replace the date's year, month, or day. Must be positive integers when
///     set; values above 9999, 12, or 31 are clamped to those upper bounds.
///     None leaves the field unchanged.
/// weekday : int | None, default None
///     Move the result to a weekday in its ISO week: 0 (Monday) through
///     6 (Sunday). None leaves the weekday unchanged.
/// hour, minute, second : int | None, default None
///     Replace clock fields: hour (0..23), minute (0..59), and second
///     (0..59). None leaves a field unchanged; 0 sets it explicitly to zero.
/// millisecond : int | None, default None
///     Replace the millisecond field (0..999). Setting millisecond replaces
///     the fractional second and, when nanosecond is None, clears any
///     sub-microsecond tail on the target (and sub-millisecond microseconds
///     unless microsecond is also set).
/// microsecond : int | None, default None
///     Replace the microsecond field (0..999999). When millisecond is also
///     set, only the last three digits of microsecond are used. Setting
///     microsecond without nanosecond clears any sub-microsecond tail on the
///     target.
/// nanosecond : int | None, keyword-only, default None
///     Replace the sub-microsecond tail after the six microsecond digits
///     (0..999). None leaves the tail unchanged only when neither millisecond
///     nor microsecond is set; 0 clears it explicitly.
///
/// Returns
/// -------
/// Delta
///     A new immutable Delta with normalized relative fields and any explicit
///     field replacements.
///
/// Raises
/// ------
/// TypeError
///     A numeric argument is a bool, a float is passed to a calendar or
///     absolute field, or an unsupported numeric type is supplied.
/// ValueError
///     A float argument is NaN, or an absolute field is outside its valid
///     range.
/// OverflowError
///     A numeric value or normalized total exceeds the supported 64-bit
///     range.
///
/// Notes
/// -----
/// When applied to a date or datetime, Delta replaces absolute fields first,
/// adds relative calendar and clock amounts second, and adjusts weekday last.
/// Moving into a shorter month clamps the day to that month's last day, so
/// adding a month and subtracting a month may not return to the start date.
///
/// Target precision depends on the operand:
///
/// - Python datetime and Pydt round the complete result once to microseconds
///   (ties to even).
/// - Python date selects the calendar day of the exact result from midnight.
/// - pandas Timestamp, Pddt, Pldt, and Expr.pldt retain nanosecond precision;
///   existing Pddt and Pldt columns keep their fixed unit and raise
///   ValueError if the result does not fit without rounding.
///
/// Delta values are immutable, hashable, and comparable for equality only
/// (ordering with < or > raises TypeError). Calling __init__ again leaves an
/// existing instance unchanged.
///
/// Examples
/// --------
/// >>> from datetime import date, datetime
/// >>> from rstimes import Delta
/// >>> date(2024, 1, 31) + Delta(months=1)
/// datetime.date(2024, 2, 29)
/// >>> date(2024, 1, 31) + Delta(months=1, day=15)
/// datetime.date(2024, 2, 15)
/// >>> datetime(2024, 1, 1, microsecond=1) + Delta(nanoseconds=500)
/// datetime.datetime(2024, 1, 1, 0, 0, 0, 2)
/// >>> (Delta(hour=None).hour is None, Delta(hour=0).hour)
/// (True, 0)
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
    ///
    /// Requires the optional python-dateutil package (install rsTimes[dateutil]
    /// and restart Python if it is not already available). Rules that Delta
    /// cannot represent accurately, such as weekday selectors or nonzero leapdays,
    /// raise ValueError instead of being silently dropped.
    ///
    /// Parameters
    /// ----------
    /// rd : relativedelta
    ///     A dateutil.relativedelta instance whose relative amounts and absolute
    ///     field settings can be represented by Delta.
    ///
    /// Returns
    /// -------
    /// Delta
    ///     A new Delta (always the base Delta type, even when called on a
    ///     subclass).
    ///
    /// Raises
    /// ------
    /// ImportError
    ///     python-dateutil is not installed. Install rsTimes[dateutil] and
    ///     restart Python.
    /// TypeError
    ///     rd is not a dateutil.relativedelta instance.
    /// ValueError
    ///     rd sets weekday or nonzero leapdays, or contains an out-of-range
    ///     field value.
    /// OverflowError
    ///     A converted field or normalized total exceeds the supported 64-bit
    ///     range.
    ///
    /// Notes
    /// -----
    /// - Source fields are read directly without calling rd.normalized().
    /// - Following dateutil's conventions, zero on an absolute date field (year,
    ///   month, day) means unset, whereas zero on a clock field (hour, minute,
    ///   second, microsecond) is an explicit replacement.
    /// - Fractional fixed durations (days through microseconds) are combined and
    ///   rounded once to nanoseconds, matching Delta(...).
    /// - The returned Delta uses Delta's own date, fold, and arithmetic rules;
    ///   it is not a drop-in substitute for every relativedelta behavior.
    ///
    /// Examples
    /// --------
    /// >>> from dateutil.relativedelta import relativedelta
    /// >>> from rstimes import Delta
    /// >>> change = Delta.from_relativedelta(relativedelta(months=1, hours=1.5))
    /// >>> (change.months, change.hours, change.minutes)
    /// (1, 1, 30)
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
    ///
    /// Call with no arguments when this Delta contains only fixed-duration units
    /// (weeks through nanoseconds). Pass start whenever years, months, or
    /// absolute field settings are present so the length can be measured from a
    /// concrete date or timestamp.
    ///
    /// Parameters
    /// ----------
    /// start : date | datetime | None, default None
    ///     Starting date or datetime used to compute (start + self) - start.
    ///     Required when this Delta sets years, months, or any absolute field.
    ///
    /// Returns
    /// -------
    /// timedelta
    ///     A standard-library datetime.timedelta. Any sub-microsecond remainder
    ///     is rounded once at the end to the nearest microsecond, with ties to
    ///     even.
    ///
    /// Raises
    /// ------
    /// ValueError
    ///     start is None while this Delta contains years, months, or an absolute
    ///     field; or applying this Delta to start fails validation (for example,
    ///     pandas NaT).
    /// TypeError
    ///     start is neither None nor a date/datetime instance, or custom
    ///     arithmetic on start does not return a timedelta.
    /// OverflowError
    ///     The resulting span exceeds datetime.timedelta's supported range.
    ///
    /// Notes
    /// -----
    /// - A date anchor produces whole days.
    /// - A Python datetime anchor uses Python's standard subtraction rules
    ///   (wall-clock subtraction when both endpoints share the same tzinfo
    ///   object).
    /// - A pandas Timestamp anchor measures elapsed instant time, retains
    ///   nanosecond precision until the single final microsecond rounding, and
    ///   supports spans larger than pandas Timedelta if datetime.timedelta can
    ///   hold them.
    /// - Months are never approximated as a fixed number of days. Custom
    ///   subclasses that override arithmetic keep control of their results and
    ///   exceptions.
    ///
    /// Examples
    /// --------
    /// >>> from datetime import date
    /// >>> from rstimes import Delta
    /// >>> Delta(hours=25).to_timedelta()
    /// datetime.timedelta(days=1, seconds=3600)
    /// >>> Delta(months=1).to_timedelta(date(2024, 1, 31))
    /// datetime.timedelta(days=29)
    /// >>> Delta(nanoseconds=1500).to_timedelta()
    /// datetime.timedelta(microseconds=2)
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
    ///
    /// Each item is evaluated with the same rules, return types, and exceptions
    /// as value + self, including Python dates, datetimes, timedeltas, Deltas,
    /// and supported NumPy scalars.
    ///
    /// Parameters
    /// ----------
    /// values : Iterable[object]
    ///     Iterable of items supporting value + self (for example, a list,
    ///     tuple, or generator).
    ///
    /// Returns
    /// -------
    /// list[object]
    ///     Results in input order, matching [value + self for value in values].
    ///     An empty iterable returns [].
    ///
    /// Raises
    /// ------
    /// TypeError
    ///     values is not iterable, or an item does not support value + self.
    /// ValueError
    ///     An item fails date or NaT validation during value + self.
    /// OverflowError
    ///     An item's result overflows its target date or duration range.
    /// Exception
    ///     Errors raised by iteration or a custom __add__ method propagate
    ///     unchanged. No partial list is returned, and an iterator stays
    ///     consumed up to the failing item.
    ///
    /// Examples
    /// --------
    /// >>> from datetime import date
    /// >>> from rstimes import Delta
    /// >>> Delta(months=1).apply_many([date(2024, 1, 31), date(2024, 5, 31)])
    /// [datetime.date(2024, 2, 29), datetime.date(2024, 6, 30)]
    fn apply_many<'py>(
        slf: &Bound<'py, Self>,
        values: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyList>> {
        crate::bulk::apply(slf, values)
    }

    /// Allocate and initialize an immutable Delta (or subclass) instance.
    ///
    /// Accepts the same relative and absolute field parameters as Delta(...).
    /// All validation and normalization happen here; calling __new__ directly
    /// returns a complete instance with no separate empty initialization step.
    ///
    /// Parameters
    /// ----------
    /// years, quarters, months : int, default 0
    ///     Calendar units to add or subtract. Booleans and floats are rejected.
    /// weeks, days, hours, minutes, seconds, milliseconds, microseconds : int | float, default 0
    ///     Fixed-duration units to add or subtract. Fractions are rounded once
    ///     to nanoseconds (ties to even). Booleans are rejected.
    /// nanoseconds : int | float, keyword-only, default 0
    ///     Relative nanoseconds combined with the other fixed-duration units.
    /// year, month, day : int | None, default None
    ///     Positive integer replacements clamped to 9999, 12, and 31, or None.
    /// weekday : int | None, default None
    ///     ISO weekday replacement (0=Monday through 6=Sunday), or None.
    /// hour, minute, second, millisecond : int | None, default None
    ///     Clock field replacements (0..23, 0..59, 0..59, 0..999), or None.
    /// microsecond : int | None, default None
    ///     Microsecond replacement (0..999999), or None.
    /// nanosecond : int | None, keyword-only, default None
    ///     Sub-microsecond replacement (0..999), or None.
    ///
    /// Returns
    /// -------
    /// Delta
    ///     A complete immutable instance of cls.
    ///
    /// Raises
    /// ------
    /// TypeError
    ///     A numeric argument is a bool, a float is passed to an integer-only
    ///     field, or an unsupported numeric type is supplied.
    /// ValueError
    ///     A float argument is NaN, or an absolute field is out of range.
    /// OverflowError
    ///     A numeric value or normalized total exceeds 64-bit storage.
    #[new]
    #[pyo3(signature = (*args, **kwargs), text_signature = "(years=0, quarters=0, months=0, weeks=0, days=0, hours=0, minutes=0, seconds=0, milliseconds=0, microseconds=0, year=None, month=None, day=None, weekday=None, hour=None, minute=None, second=None, millisecond=None, microsecond=None, *, nanoseconds=0, nanosecond=None)")]
    fn new(args: &Bound<'_, PyTuple>, kwargs: Option<&Bound<'_, PyDict>>) -> PyResult<Self> {
        Self::construct_tuple_dict(args, kwargs)
    }

    /// Leave an already constructed immutable Delta unchanged.
    ///
    /// Delta fields are validated and frozen in __new__. Calling __init__
    /// again on an existing instance ignores the supplied arguments and
    /// preserves its fields and hash.
    ///
    /// Parameters
    /// ----------
    /// years, quarters, months : int, default 0
    ///     Applied in __new__; ignored on repeated __init__ calls.
    /// weeks, days, hours, minutes, seconds, milliseconds, microseconds : int | float, default 0
    ///     Applied in __new__; ignored on repeated __init__ calls.
    /// nanoseconds : int | float, keyword-only, default 0
    ///     Applied in __new__; ignored on repeated __init__ calls.
    /// year, month, day, weekday, hour, minute, second, millisecond, microsecond : int | None, default None
    ///     Applied in __new__; ignored on repeated __init__ calls.
    /// nanosecond : int | None, keyword-only, default None
    ///     Applied in __new__; ignored on repeated __init__ calls.
    ///
    /// Returns
    /// -------
    /// None
    ///     Always returns None without modifying the instance.
    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(&self, args: &Bound<'_, PyTuple>, kwargs: Option<&Bound<'_, PyDict>>) {
        let _ = (args, kwargs);
    }

    /// Return True if any relative amount is nonzero or any absolute field is set.
    ///
    /// An explicit zero on an absolute field (such as hour=0 or nanosecond=0) is
    /// a real setting, so it makes the Delta truthy. Only an empty Delta with
    /// all relative amounts equal to zero and all absolute fields unset is False.
    ///
    /// Returns
    /// -------
    /// bool
    ///     True if applying this Delta can change a date or clock; False if it
    ///     is a no-op Delta().
    ///
    /// Examples
    /// --------
    /// >>> from rstimes import Delta
    /// >>> (bool(Delta()), bool(Delta(hour=0)), bool(Delta(nanosecond=0)))
    /// (False, True, True)
    pub(crate) fn __bool__(&self) -> bool {
        self.value.is_nonzero()
    }

    /// Return True if another Delta has identical normalized fields.
    ///
    /// Compares all 8 relative fields and all 9 absolute fields; subclass
    /// attributes do not affect equality. Direct calls with non-Delta operands
    /// return NotImplemented, which Python evaluates as False for ==.
    ///
    /// Parameters
    /// ----------
    /// o : object
    ///     Positional-only object to compare against this Delta.
    ///
    /// Returns
    /// -------
    /// bool
    ///     True if o is a Delta with identical relative and absolute fields,
    ///     False if o is a Delta with different fields, or NotImplemented when
    ///     called directly with a non-Delta operand.
    ///
    /// Notes
    /// -----
    /// A subclass that inherits __eq__ keeps value equality even when
    /// __hash__ is set to None or only __ne__ is overridden. A subclass that
    /// defines its own __eq__ keeps standard Python comparison dispatch.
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
    ///
    /// Direct calls with non-Delta operands return NotImplemented, which
    /// Python evaluates as True for !=.
    ///
    /// Parameters
    /// ----------
    /// o : object
    ///     Positional-only object to compare against this Delta.
    ///
    /// Returns
    /// -------
    /// bool
    ///     True if o is a Delta with different relative or absolute fields,
    ///     False if all fields match, or NotImplemented when called directly
    ///     with a non-Delta operand.
    ///
    /// Notes
    /// -----
    /// A subclass that overrides __eq__ without overriding __ne__ delegates
    /// here to the negation of its own __eq__, preserving NotImplemented and
    /// any exception raised by __eq__.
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
    ///
    /// Returns
    /// -------
    /// tuple[str, int, tuple[int, ...], dict[str, object] | tuple[dict[str, object] | None, dict[str, object]] | None]
    ///     A four-item tuple: ("rstimes.delta", 2, fields, subclass_attrs),
    ///     where fields is a tuple of 17 normalized integers (8 relative fields
    ///     followed by 9 absolute fields, using -1 for unset absolute fields)
    ///     and subclass_attrs holds any subclass __dict__ or slot attributes
    ///     (None for a plain Delta). Derived caches are excluded.
    ///
    /// Notes
    /// -----
    /// Use pickle or copy rather than editing this tuple manually. Only unpickle
    /// data from trusted sources. Version 1 and older microsecond-only state
    /// formats are rejected when restoring; re-save values with the current
    /// version instead.
    ///
    /// Examples
    /// --------
    /// >>> from rstimes import Delta
    /// >>> tag, version, fields, attrs = Delta(days=1, nanosecond=0).__getstate__()
    /// >>> (tag, version, len(fields), fields[2], fields[-1], attrs)
    /// ('rstimes.delta', 2, 17, 1, 0, None)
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
    ///
    /// Parameters
    /// ----------
    /// state : object
    ///     Version 2 state tuple produced by __getstate__, or subclass attribute
    ///     state passed by pickle.
    ///
    /// Returns
    /// -------
    /// None
    ///     Restores subclass attributes in place without modifying the Delta's
    ///     frozen relative or absolute fields.
    ///
    /// Raises
    /// ------
    /// TypeError
    ///     state has an unsupported container or field type.
    /// ValueError
    ///     state is malformed, uses an unsupported version, or does not match
    ///     this Delta's existing fields.
    /// OverflowError
    ///     A saved field integer exceeds 64-bit storage.
    ///
    /// Notes
    /// -----
    /// Only unpickle data from trusted sources. Slot entries are captured
    /// before attribute setters run, and errors raised by subclass attribute
    /// setters propagate unchanged.
    fn __setstate__(slf: &Bound<'_, Self>, state: &Bound<'_, PyAny>) -> PyResult<()> {
        crate::state::restore(slf, state).map_err(|error| {
            crate::error_context::argument(slf.py(), error, "Delta.__setstate__", "state", state)
        })
    }
    /// Return the pickle reconstruction recipe for the requested protocol.
    ///
    /// Parameters
    /// ----------
    /// protocol : int
    ///     Pickle protocol version requested by the caller.
    ///
    /// Returns
    /// -------
    /// tuple[object, ...]
    ///     Pickle reconstruction tuple preserving all 17 normalized fields and
    ///     any subclass attributes.
    ///
    /// Notes
    /// -----
    /// Use pickle or copy rather than editing this tuple manually. Only
    /// unpickle data from trusted sources.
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
    ///
    /// Returns
    /// -------
    /// tuple[object, ...]
    ///     Pickle reconstruction tuple preserving all 17 normalized fields and
    ///     any subclass attributes.
    ///
    /// Notes
    /// -----
    /// Use pickle or copy rather than editing this tuple manually. Only
    /// unpickle data from trusted sources.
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
    ///
    /// Equal Delta instances always share the same hash. Additional subclass
    /// attributes are not included in the hash.
    ///
    /// Returns
    /// -------
    /// int
    ///     Integer hash value for dictionary keys and set membership.
    #[inline]
    pub(crate) fn __hash__(&self) -> isize {
        let cached = self.cached_hash();
        if cached != -1 {
            return cached;
        }
        self.compute_hash()
    }

    /// Return a readable summary of the class name and all active fields.
    ///
    /// Zero relative fields and unset absolute fields are omitted; weekday is
    /// shown as MO through SU. str(delta) returns the same string.
    ///
    /// Returns
    /// -------
    /// str
    ///     Summary in the form <'Delta' (field=value, ...)>.
    ///
    /// Examples
    /// --------
    /// >>> from rstimes import Delta
    /// >>> repr(Delta(days=2, weekday=0))
    /// "<'Delta' (days=2, weekday=MO)>"
    pub(crate) fn __repr__<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyString>> {
        representation(slf)
    }

    /// Negate all relative fields while keeping absolute field replacements unchanged.
    ///
    /// Returns
    /// -------
    /// Delta
    ///     A new base Delta with negated relative amounts and the same
    ///     absolute field settings.
    ///
    /// Raises
    /// ------
    /// OverflowError
    ///     Negating a minimum-boundary years or days value overflows 64-bit
    ///     storage.
    ///
    /// Examples
    /// --------
    /// >>> from rstimes import Delta
    /// >>> -Delta(days=2, hours=3, hour=9)
    /// <'Delta' (days=-3, hours=21, hour=9)>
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
    ///
    /// If the normalized calendar total (years and months) is negative, it is
    /// negated as a group; if the normalized fixed-duration total (days through
    /// nanoseconds) is negative, it is negated as a group. Absolute field
    /// settings (year through nanosecond) are kept unchanged.
    ///
    /// Returns
    /// -------
    /// Delta
    ///     A new Delta whose calendar total and fixed-duration total are both
    ///     non-negative, with all absolute field settings preserved.
    ///
    /// Raises
    /// ------
    /// OverflowError
    ///     Negating a minimum-boundary years or days value overflows 64-bit
    ///     storage.
    ///
    /// Examples
    /// --------
    /// >>> from rstimes import Delta
    /// >>> abs(Delta(days=-2, hours=3))
    /// <'Delta' (days=1, hours=21)>
    /// >>> abs(Delta(months=-1, days=2))
    /// <'Delta' (months=1, days=2)>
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
    ///
    /// Negative calendar totals borrow from years so months stays in 0..11.
    ///
    /// Returns
    /// -------
    /// int
    ///     Signed whole years.
    #[getter]
    fn years(&self) -> i64 {
        self.value.years
    }
    /// Normalized relative months remaining after whole years (0..11).
    ///
    /// Negative month totals borrow from years, so months is always non-negative.
    ///
    /// Returns
    /// -------
    /// int
    ///     Integer from 0 through 11.
    #[getter]
    fn months(&self) -> i64 {
        i64::from(self.value.months())
    }
    /// Normalized relative days, including weeks and whole days carried from clock units.
    ///
    /// Negative fixed durations borrow from days so sub-day fields (hours
    /// through nanoseconds) remain non-negative.
    ///
    /// Returns
    /// -------
    /// int
    ///     Signed whole days.
    #[getter]
    fn days(&self) -> i64 {
        self.value.days
    }
    /// Normalized relative hours remaining after whole days (0..23).
    ///
    /// Returns
    /// -------
    /// int
    ///     Integer from 0 through 23.
    #[getter]
    fn hours(&self) -> i64 {
        i64::from(self.value.clock_parts().0)
    }
    /// Normalized relative minutes remaining after whole hours (0..59).
    ///
    /// Returns
    /// -------
    /// int
    ///     Integer from 0 through 59.
    #[getter]
    fn minutes(&self) -> i64 {
        i64::from(self.value.clock_parts().1)
    }
    /// Normalized relative seconds remaining after whole minutes (0..59).
    ///
    /// Returns
    /// -------
    /// int
    ///     Integer from 0 through 59.
    #[getter]
    fn seconds(&self) -> i64 {
        i64::from(self.value.clock_parts().2)
    }
    /// Normalized relative microseconds remaining after whole seconds (0..999999).
    ///
    /// Returns
    /// -------
    /// int
    ///     Integer from 0 through 999999.
    #[getter]
    fn microseconds(&self) -> i64 {
        i64::from(self.value.clock_parts().3)
    }
    /// Absolute year replacement (1..9999), or None when unset.
    ///
    /// Returns
    /// -------
    /// int | None
    ///     Positive integer up to 9999 when set, or None when unset.
    #[getter]
    fn year(&self) -> Option<i64> {
        self.value.absolute().get(value::AbsoluteField::Year)
    }
    /// Absolute month replacement (1..12), or None when unset.
    ///
    /// Returns
    /// -------
    /// int | None
    ///     Integer from 1 through 12 when set, or None when unset.
    #[getter]
    fn month(&self) -> Option<i64> {
        self.value.absolute().get(value::AbsoluteField::Month)
    }
    /// Absolute day-of-month replacement (1..31), or None when unset.
    ///
    /// Returns
    /// -------
    /// int | None
    ///     Integer from 1 through 31 when set, or None when unset.
    #[getter]
    fn day(&self) -> Option<i64> {
        self.value.absolute().get(value::AbsoluteField::Day)
    }
    /// Absolute ISO weekday replacement (0=Monday through 6=Sunday), or None.
    ///
    /// Returns
    /// -------
    /// int | None
    ///     Integer from 0 through 6 when set, or None when unset.
    #[getter]
    fn weekday(&self) -> Option<i64> {
        self.value.absolute().get(value::AbsoluteField::Weekday)
    }
    /// Absolute hour replacement (0..23), or None when unset.
    ///
    /// Returns
    /// -------
    /// int | None
    ///     Integer from 0 through 23 when set, or None when unset.
    #[getter]
    fn hour(&self) -> Option<i64> {
        self.value.absolute().get(value::AbsoluteField::Hour)
    }
    /// Absolute minute replacement (0..59), or None when unset.
    ///
    /// Returns
    /// -------
    /// int | None
    ///     Integer from 0 through 59 when set, or None when unset.
    #[getter]
    fn minute(&self) -> Option<i64> {
        self.value.absolute().get(value::AbsoluteField::Minute)
    }
    /// Absolute second replacement (0..59), or None when unset.
    ///
    /// Returns
    /// -------
    /// int | None
    ///     Integer from 0 through 59 when set, or None when unset.
    #[getter]
    fn second(&self) -> Option<i64> {
        self.value.absolute().get(value::AbsoluteField::Second)
    }
    /// Absolute microsecond replacement (0..999999), or None when unset.
    ///
    /// Returns
    /// -------
    /// int | None
    ///     Integer from 0 through 999999 when set, or None when unset.
    #[getter]
    fn microsecond(&self) -> Option<i64> {
        self.value.absolute().get(value::AbsoluteField::Microsecond)
    }
    /// Normalized relative nanoseconds remaining after whole microseconds (0..999).
    ///
    /// Negative fixed durations borrow from days, so sub-day fields (hours
    /// through nanoseconds) are always non-negative.
    ///
    /// Returns
    /// -------
    /// int
    ///     Integer from 0 through 999.
    ///
    /// Examples
    /// --------
    /// >>> from rstimes import Delta
    /// >>> Delta(nanoseconds=1500).nanoseconds
    /// 500
    /// >>> (Delta(nanoseconds=-1).days, Delta(nanoseconds=-1).nanoseconds)
    /// (-1, 999)
    #[getter]
    fn nanoseconds(&self) -> i64 {
        i64::from(self.value.clock_parts().4)
    }
    /// Absolute nanosecond replacement after the microsecond digits (0..999), or None.
    ///
    /// None leaves a target's sub-microsecond tail unchanged only when neither
    /// millisecond nor microsecond is set; setting either millisecond or
    /// microsecond with nanosecond=None clears the tail. Setting nanosecond=0
    /// explicitly clears the tail and makes the Delta truthy.
    ///
    /// Returns
    /// -------
    /// int | None
    ///     Integer from 0 through 999 when set, or None when unset.
    ///
    /// Examples
    /// --------
    /// >>> from rstimes import Delta
    /// >>> (Delta().nanosecond is None, Delta(nanosecond=0).nanosecond)
    /// (True, 0)
    /// >>> bool(Delta(nanosecond=0))
    /// True
    #[getter]
    fn nanosecond(&self) -> Option<i64> {
        self.value.absolute().get(value::AbsoluteField::Nanosecond)
    }
}

impl Delta {
    /// Apply this Delta to a date/datetime/NumPy datetime64, or combine it with another duration.
    ///
    /// Parameters
    /// ----------
    /// other : date | datetime | Delta | timedelta | relativedelta | numpy.datetime64 | numpy.timedelta64
    ///     Positional-only right-hand operand. NumPy arrays are not supported;
    ///     unsupported types return NotImplemented.
    ///
    /// Returns
    /// -------
    /// Delta | date | datetime | NotImplemented
    ///     - A new base Delta when adding Delta, timedelta, relativedelta, or
    ///       numpy.timedelta64.
    ///     - The input's concrete type when adding Python date, datetime, Pydt,
    ///       or pandas Timestamp.
    ///     - A naive standard-library datetime when adding numpy.datetime64.
    ///     - NotImplemented for unsupported operand types.
    ///
    /// Raises
    /// ------
    /// TypeError
    ///     other uses an unsupported NumPy datetime64 or timedelta64 unit
    ///     (ps, fs, or as).
    /// ValueError
    ///     other is NaT, a relativedelta sets weekday or nonzero leapdays, or
    ///     the adjusted date is invalid or outside the target type's year
    ///     range (such as year 10000 on date/datetime).
    /// OverflowError
    ///     Numeric conversion or internal 64-bit arithmetic overflows.
    /// Exception
    ///     Errors from third-party conversions or custom constructors propagate
    ///     unchanged.
    ///
    /// Notes
    /// -----
    /// When adding to a date or datetime, Delta replaces absolute fields first,
    /// adds relative amounts second, and adjusts weekday last. Standard
    /// datetime results preserve tzinfo and fold and round sub-microsecond
    /// totals once to microseconds (ties to even); Pydt results resolve
    /// regional local time via Pydt rules (preferring the original offset on
    /// repeated times, setting fold=0 when unambiguous, and choosing an
    /// existing local time across DST gaps); pandas Timestamp retains
    /// nanoseconds unless an absolute millisecond or microsecond setting
    /// replaces the fractional second. When combining two Deltas, relative
    /// amounts add and right-hand absolute fields take precedence over
    /// left-hand settings on the same field.
    pub(crate) fn __add__<'py>(&self, other: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        self.binary_op(other, false, false)
    }

    /// Apply reflected addition (other + self) to a date, duration, or NumPy scalar.
    ///
    /// Follows the same date, tzinfo/fold, and duration rules as __add__. In
    /// an expression other + self, NumPy converts coarse datetime64 units
    /// (Y, M, W, D) to datetime.date (returning datetime.date) and raises
    /// TypeError for Y/M timedelta64 before reflected dispatch; calling
    /// self.__radd__(other) directly returns a naive datetime or Delta,
    /// respectively. Direct reflected calls with another Delta return
    /// NotImplemented.
    ///
    /// Parameters
    /// ----------
    /// other : date | datetime | timedelta | relativedelta | numpy.datetime64 | numpy.timedelta64
    ///     Positional-only left-hand operand. NumPy arrays are not supported;
    ///     unsupported types return NotImplemented.
    ///
    /// Returns
    /// -------
    /// Delta | date | datetime | NotImplemented
    ///     Adjusted date/datetime with the input's concrete type, a new base
    ///     Delta for duration operands, a naive datetime for direct
    ///     numpy.datetime64 calls, or NotImplemented.
    ///
    /// Raises
    /// ------
    /// TypeError
    ///     other uses an unsupported NumPy datetime64 or timedelta64 unit
    ///     (ps, fs, or as), or NumPy rejects Y/M timedelta64 on the left of +.
    /// ValueError
    ///     other is NaT, a relativedelta sets weekday or nonzero leapdays, or
    ///     the adjusted date is invalid or outside the target type's year
    ///     range (such as year 10000 on date/datetime).
    /// OverflowError
    ///     Numeric conversion or internal 64-bit arithmetic overflows.
    /// Exception
    ///     Errors from third-party conversions or custom constructors propagate
    ///     unchanged.
    pub(crate) fn __radd__<'py>(&self, other: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        self.binary_op(other, false, true)
    }

    /// Subtract this Delta from a left-hand date, duration, or NumPy scalar (other - self).
    ///
    /// For dates and datetimes, replaces absolute fields first, subtracts
    /// relative amounts second, and adjusts weekday last (standard datetime
    /// preserves tzinfo and fold; Pydt resolves regional local time via Pydt
    /// rules). In an expression other - self, NumPy converts coarse datetime64
    /// units (Y, M, W, D) to datetime.date (returning datetime.date) and
    /// raises TypeError for Y/M timedelta64 before reflected dispatch; calling
    /// self.__rsub__(other) directly returns a naive datetime or Delta,
    /// respectively. Direct reflected calls with another Delta return
    /// NotImplemented.
    ///
    /// Parameters
    /// ----------
    /// other : date | datetime | timedelta | relativedelta | numpy.datetime64 | numpy.timedelta64
    ///     Positional-only left-hand operand. NumPy arrays are not supported;
    ///     unsupported types return NotImplemented.
    ///
    /// Returns
    /// -------
    /// Delta | date | datetime | NotImplemented
    ///     Adjusted date/datetime with the input's concrete type, a new base
    ///     Delta for duration operands, a naive datetime for direct
    ///     numpy.datetime64 calls, or NotImplemented.
    ///
    /// Raises
    /// ------
    /// TypeError
    ///     other uses an unsupported NumPy datetime64 or timedelta64 unit
    ///     (ps, fs, or as), or NumPy rejects Y/M timedelta64 on the left of -.
    /// ValueError
    ///     other is NaT, a relativedelta sets weekday or nonzero leapdays, or
    ///     the adjusted date is invalid or outside the target type's year
    ///     range (such as year 10000 on date/datetime).
    /// OverflowError
    ///     Negation, subtraction, or internal 64-bit arithmetic overflows.
    /// Exception
    ///     Errors from third-party conversions or custom constructors propagate
    ///     unchanged.
    pub(crate) fn __rsub__<'py>(&self, other: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        self.binary_op(other, true, true)
    }

    /// Subtract another duration from this Delta, returning a new base Delta.
    ///
    /// Subtracts the right-hand relative amounts from self. Direct calls with
    /// dates, datetimes, or other unsupported operands return NotImplemented
    /// (so delta - date raises TypeError; use date - delta instead).
    ///
    /// Parameters
    /// ----------
    /// other : timedelta | Delta | relativedelta | numpy.timedelta64
    ///     Positional-only duration or relative adjustment to subtract. Dates
    ///     and unsupported types return NotImplemented.
    ///
    /// Returns
    /// -------
    /// Delta | NotImplemented
    ///     A new base Delta with subtracted relative amounts and merged
    ///     absolute fields, or NotImplemented for unsupported operands.
    ///
    /// Raises
    /// ------
    /// TypeError
    ///     other uses an unsupported NumPy timedelta64 unit (ps, fs, or as), or
    ///     the - expression fails after NotImplemented.
    /// ValueError
    ///     other is NaT, or a relativedelta sets weekday or nonzero leapdays.
    /// OverflowError
    ///     Subtraction or normalization exceeds the supported 64-bit range.
    /// Exception
    ///     Errors from third-party conversions or custom callbacks propagate
    ///     unchanged.
    pub(crate) fn __sub__<'py>(&self, other: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        self.binary_op(other, true, false)
    }
}
