//! Datetime allocation, construction, copy and replacement.

use super::fields::{_pydt_stored_timezone, parts};
use super::inputs::Integer;
use super::movement::calendar_target;
use super::state::{CLASS, DATETIME_NEW, REPLACE_TIMEZONE, ZONEINFO};
use super::timezone::{
    is_zoneinfo_instance, normalize_local, ordinary_zone, regional_offsets, utc_offset,
    validate_regional, wall_carrier,
};
use crate::epoch::offset_us;
use pyo3::ffi;
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::PyDateAccess;
use pyo3::types::PyTimeAccess;
use pyo3::types::{PyDate, PyDateTime, PyInt, PyTime, PyTuple, PyType, PyTzInfo};

/// Finish an external calendar computation without reparsing its native fields.
#[pyfunction]
pub(super) fn _pydt_from_calendar<'py>(
    original: &Bound<'py, PyDateTime>,
    target: &Bound<'py, PyDateTime>,
) -> PyResult<Bound<'py, PyAny>> {
    let zone = _pydt_stored_timezone(target);
    let (fields, fold) = calendar_target::<false>(original, parts(target), &zone)?;
    if fields == parts(original)
        && fold == i32::from(original.get_fold())
        && zone.is(_pydt_stored_timezone(original))
    {
        return Ok(original.clone().into_any());
    }
    build_selected(&original.get_type(), fields, &zone, fold)
}

/// Validate regional construction, including genuine ZoneInfo subtypes.
/// Arbitrary tzinfo construction retains datetime's no-callback behavior.
pub(super) fn normalize_construct<'py>(value: Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let dt = value.cast::<PyDateTime>()?;
    let py = value.py();
    let zone = _pydt_stored_timezone(dt);
    if ordinary_zone(&zone) {
        return Ok(value);
    }
    if let Some(kind) = ZONEINFO.get(py) {
        let actual = zone.get_type();
        if actual.is(kind.bind(py)) {
            validate_regional(dt, &zone)?;
        } else if actual.is_subclass(kind.bind(py))? {
            return normalize_local(value);
        }
    }
    Ok(value)
}

/// Invoke the public Python constructor with retained positional and keyword values.
pub(super) fn call_datetime_fields<'py>(
    class: &Bound<'py, PyType>,
    fields: [Bound<'py, PyAny>; 7],
    zone: &Bound<'py, PyAny>,
    fold: i32,
) -> PyResult<Bound<'py, PyAny>> {
    static KEYWORDS: PyOnceLock<Py<PyTuple>> = PyOnceLock::new();
    let py = class.py();
    let names = crate::python_cache::get_or_prepare(&KEYWORDS, py, || -> PyResult<_> {
        Ok(PyTuple::new(py, ["tzinfo", "fold"])?.unbind())
    })?;
    let [year, month, day, hour, minute, second, microsecond] = fields;
    let args = [
        year,
        month,
        day,
        hour,
        minute,
        second,
        microsecond,
        zone.clone(),
        PyInt::new(py, fold).into_any(),
    ];
    let pointers = args.each_ref().map(Bound::as_ptr);
    // SAFETY: the class, nine values and two keyword names remain owned for
    // the whole public call. Seven arguments are positional; no reference is stolen.
    unsafe {
        Bound::from_owned_ptr_or_err(
            py,
            ffi::PyObject_Vectorcall(
                class.as_ptr(),
                pointers.as_ptr(),
                7,
                names.bind(py).as_ptr(),
            ),
        )
    }
}

/// Allocate calendar fields for the registered ordinary datetime subclass.
/// Callers must verify the exact registered class before entering: arbitrary
/// native subclasses require their own constructors to initialize their payload.
pub(super) fn allocate<'py>(
    class: &Bound<'py, PyType>,
    fields: [i64; 7],
    tz: &Bound<'py, PyAny>,
    fold: i32,
) -> PyResult<Bound<'py, PyAny>> {
    let py = class.py();
    // SAFETY: value is a checked live datetime and registration accepts only
    // the ordinary Python subclass. It has no foreign native instance tail.
    // Fields are normalized by the shared calendar; the SDK validates them.
    let pointer = unsafe {
        let api = ffi::PyDateTimeAPI()
            .as_ref()
            .ok_or_else(|| crate::error_context::runtime("datetime API unavailable"))?;
        (api.DateTime_FromDateAndTimeAndFold)(
            fields[0] as i32,
            fields[1] as i32,
            fields[2] as i32,
            fields[3] as i32,
            fields[4] as i32,
            fields[5] as i32,
            fields[6] as i32,
            tz.as_ptr(),
            fold,
            class.as_type_ptr(),
        )
    };
    unsafe { Bound::from_owned_ptr_or_err(py, pointer) }
}

/// Prepare public integer fields once; subclasses retain datetime's allocator.
#[pyfunction]
#[expect(
    clippy::too_many_arguments,
    reason = "One datetime constructor boundary"
)]
pub(super) fn _pydt_create<'py>(
    class: &Bound<'py, PyType>,
    year: &Bound<'py, PyAny>,
    month: &Bound<'py, PyAny>,
    day: &Bound<'py, PyAny>,
    hour: &Bound<'py, PyAny>,
    minute: &Bound<'py, PyAny>,
    second: &Bound<'py, PyAny>,
    microsecond: &Bound<'py, PyAny>,
    zone: &Bound<'py, PyAny>,
    fold: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let value = (|| {
        let py = class.py();
        let mut fields = [0_i64; 7];
        for (i, item) in [year, month, day, hour, minute, second, microsecond]
            .iter()
            .enumerate()
        {
            // Read protocols inside this boundary: generic argument extraction would
            // add its own note to a callback exception before our public context.
            fields[i] = Integer::extract(item.as_borrowed())?.0;
        }
        let fold = if crate::numeric::is_bool(fold) {
            i64::from(crate::numeric::boolean(fold)?)
        } else {
            crate::numeric::index_i64(fold)?
        };
        if !(0..=1).contains(&fold) {
            return Err(crate::error_context::value_error("fold must be 0 or 1"));
        }
        if CLASS.get(py).is_some_and(|base| class.is(base.bind(py))) {
            return allocate(class, fields, zone, fold as i32);
        }
        let kwargs = pyo3::types::PyDict::new(py);
        kwargs.set_item("fold", fold)?;
        DATETIME_NEW
            .get(py)
            .ok_or_else(|| crate::error_context::runtime("datetime allocator is unavailable"))?
            .bind(py)
            .call(
                (
                    class, fields[0], fields[1], fields[2], fields[3], fields[4], fields[5],
                    fields[6], zone,
                ),
                Some(&kwargs),
            )
            .map_err(crate::error_context::external)
    })()
    .map_err(crate::error_context::external)?;
    if is_zoneinfo_instance(zone) {
        normalize_local(value)
    } else {
        Ok(value)
    }
}

/// Construct one validated result with a live timezone and class.
pub(super) fn build<'py>(
    class: &Bound<'py, PyType>,
    fields: [i64; 7],
    tz: &Bound<'py, PyAny>,
    fold: i32,
) -> PyResult<Bound<'py, PyAny>> {
    let py = class.py();
    if !(1..=9999).contains(&fields[0]) {
        return Err(crate::error_context::overflow(
            "result is outside years 1 through 9999",
        ));
    }
    if CLASS.get(py).is_some_and(|base| class.is(base.bind(py))) {
        return normalize_construct(allocate(class, fields, tz, fold)?);
    }
    call_datetime_fields(
        class,
        fields.map(|field| PyInt::new(py, field).into_any()),
        tz,
        fold,
    )
}

/// Finish fields whose local validity was already established by the calendar,
/// period, rounding or instant path. Python subclass constructors still run.
#[inline]
pub(super) fn build_selected<'py>(
    class: &Bound<'py, PyType>,
    fields: [i64; 7],
    tz: &Bound<'py, PyAny>,
    fold: i32,
) -> PyResult<Bound<'py, PyAny>> {
    if CLASS
        .get(class.py())
        .is_some_and(|base| class.is(base.bind(class.py())))
    {
        allocate(class, fields, tz, fold)
    } else {
        build(class, fields, tz, fold)
    }
}

/// Finish a copied value; child constructors retain full ownership of their result.
fn copied<'py>(
    class: &Bound<'py, PyType>,
    fields: [i64; 7],
    tz: &Bound<'py, PyAny>,
    fold: i32,
) -> PyResult<Bound<'py, PyAny>> {
    build(class, fields, tz, fold)
}

/// Allocate the library's exact base type; dynamic constructors stay with Parser.
pub(crate) fn try_from_fields<'py>(
    class: &Bound<'py, PyAny>,
    fields: [i64; 7],
    zone: &Bound<'py, PyAny>,
    fold: i32,
) -> PyResult<Option<Bound<'py, PyAny>>> {
    let py = class.py();
    let Some(base) = CLASS.get(py).filter(|base| class.is(base.bind(py))) else {
        return Ok(None);
    };
    // SAFETY: Parser initialized the datetime capsule before constructing values.
    let fixed = unsafe {
        ffi::Py_TYPE(zone.as_ptr()) == ffi::Py_TYPE((*ffi::PyDateTimeAPI()).TimeZone_UTC)
    };
    if !zone.is_none()
        && !fixed
        && !ZONEINFO
            .get(py)
            .is_some_and(|kind| zone.get_type().is(kind.bind(py)))
    {
        return Ok(None);
    }
    // This is a parsed input boundary, rather than a calendar arithmetic result.
    // Preserve datetime's invalid-field category without narrowing wide parser
    // fields before the target class has been selected.
    if !(1..=9999).contains(&fields[0]) {
        return Err(crate::error_context::value_error(
            "year must be in 1 through 9999",
        ));
    }
    normalize_construct(allocate(base.bind(py), fields, zone, fold)?).map(Some)
}

/// Copy the result of a standard instant factory without wall-time repair.
/// The Python wrapper selects only the exact base Pydt and standard factory
/// sources; user subclasses and custom timezone protocols retain their hooks.
#[pyfunction]
pub(crate) fn _pydt_from_instant<'py>(
    value: &Bound<'py, PyDateTime>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = value.py();
    let class = CLASS
        .get(py)
        .ok_or_else(|| crate::error_context::runtime("Pydt class is unavailable"))?;
    // SAFETY: this live datetime owns the borrowed timezone. build retains it
    // on the new instance before the borrowed source can be released.
    let zone =
        unsafe { Bound::from_borrowed_ptr(py, ffi::PyDateTime_DATE_GET_TZINFO(value.as_ptr())) };
    allocate(
        class.bind(py),
        parts(value),
        &zone,
        i32::from(value.get_fold()),
    )
}

/// Copy stored datetime fields without creating seven Python integers first.
#[pyfunction]
#[pyo3(signature=(class, value, tz=None, preserve_instant=false))]
pub(super) fn _pydt_copy_datetime<'py>(
    class: &Bound<'py, PyType>,
    value: &Bound<'py, PyDateTime>,
    tz: Option<&Bound<'py, PyAny>>,
    mut preserve_instant: bool,
) -> PyResult<Bound<'py, PyAny>> {
    let zone = match tz {
        Some(zone) => zone.clone(),
        // SAFETY: the checked, live datetime owns its timezone reference.
        None => {
            let stored = unsafe {
                Bound::from_borrowed_ptr(
                    value.py(),
                    ffi::PyDateTime_DATE_GET_TZINFO(value.as_ptr()),
                )
            };
            if ordinary_zone(&stored)
                || ZONEINFO
                    .get(value.py())
                    .is_some_and(|kind| stored.get_type().is(kind.bind(value.py())))
            {
                stored
            } else {
                let resolved = REPLACE_TIMEZONE
                    .get(value.py())
                    .ok_or_else(|| crate::error_context::runtime("timezone resolver unavailable"))?
                    .bind(value.py())
                    .call1((&stored,))
                    .map_err(crate::error_context::external)?;
                preserve_instant |= !resolved.is(&stored);
                resolved
            }
        }
    };
    let fields = if crate::interop::needs_true_year(value.get_year())
        && !value.is_exact_instance_of::<PyDateTime>()
    {
        crate::interop::reject_nat(value.as_any(), "Pydt.fromdatetime", "dt")?;
        crate::interop::timestamp_parts(value.as_any())?
            .map_or_else(|| parts(value), |parts| parts.0)
    } else {
        parts(value)
    };
    let fold = if preserve_instant {
        copied_fold(value, fields, &zone)?
    } else {
        i32::from(value.get_fold())
    };
    if preserve_instant
        && (ordinary_zone(&zone)
            || ZONEINFO
                .get(value.py())
                .is_some_and(|kind| zone.get_type().is(kind.bind(value.py()))))
    {
        // copied_fold already rejected a gap and matched the actual source
        // offset. Standard immutable zones need no second fold probe; child
        // constructors still run through build_selected's public-class branch.
        return build_selected(class, fields, &zone, fold);
    }
    copied(class, fields, &zone, fold)
}

/// Match a copied aware source to a valid occurrence in its resolved region.
fn copied_fold(
    value: &Bound<'_, PyDateTime>,
    fields: [i64; 7],
    zone: &Bound<'_, PyAny>,
) -> PyResult<i32> {
    if !(1..=9999).contains(&fields[0]) {
        return Err(crate::error_context::overflow(
            "result is outside years 1 through 9999",
        ));
    }
    let original_offset = offset_us(&utc_offset(value)?)?
        .ok_or_else(|| crate::error_context::value_error("source timezone has no usable offset"))?;
    let probe = wall_carrier(value.py(), fields, zone)?;
    let (before, after) = regional_offsets(&probe, zone)?
        .ok_or_else(|| crate::error_context::value_error("target timezone has no usable offset"))?;
    if after > before || (original_offset != before && original_offset != after) {
        return Err(crate::error_context::value_error(
            "source offset does not match a valid occurrence in the target ZoneInfo",
        ));
    }
    Ok(i32::from(
        before != original_offset && after == original_offset,
    ))
}

/// Supply the same copied-fold rule to the Python child combine boundary.
#[pyfunction]
pub(super) fn _pydt_copy_fold(
    value: &Bound<'_, PyDateTime>,
    zone: &Bound<'_, PyAny>,
) -> PyResult<i32> {
    copied_fold(value, parts(value), zone)
}

/// Adapt a copied datetime only when the requested output is a real Pydt class.
pub(crate) fn try_pytz_copy<'py>(
    value: &Bound<'py, PyDateTime>,
    target: Option<&Bound<'py, PyAny>>,
) -> PyResult<Option<Bound<'py, PyAny>>> {
    let zone = _pydt_stored_timezone(value);
    if ordinary_zone(&zone) {
        return Ok(None);
    }
    let Some(target) = target.and_then(|target| target.cast::<PyType>().ok()) else {
        return Ok(None);
    };
    let Some(base) = CLASS.get(value.py()) else {
        return Ok(None);
    };
    if !target.is_subclass(base.bind(value.py()))? {
        return Ok(None);
    }
    if !crate::localization::loaded_pytz(&zone)? {
        return Ok(None);
    }
    let resolve = REPLACE_TIMEZONE
        .get(value.py())
        .ok_or_else(|| crate::error_context::runtime("timezone resolver is unavailable"))?;
    let target_zone = resolve
        .bind(value.py())
        .call1((&zone,))
        .map_err(crate::error_context::external)?;
    _pydt_copy_datetime(target, value, Some(&target_zone), true).map(Some)
}

/// Read a real calendar date without changing child factory call shapes.
#[inline(always)]
fn calendar_date_parts(
    value: &Bound<'_, PyDate>,
    entry: &str,
    parameter: &str,
) -> PyResult<[i64; 3]> {
    if crate::interop::needs_true_year(value.get_year()) {
        crate::interop::reject_nat(value.as_any(), entry, parameter)?;
        if let Some((fields, _)) = crate::interop::timestamp_parts(value.as_any())? {
            return Ok([fields[0], fields[1], fields[2]]);
        }
    }
    Ok([
        i64::from(value.get_year()),
        i64::from(value.get_month()),
        i64::from(value.get_day()),
    ])
}

/// Supply actual date fields to the Python child combine path; never construct a date.
#[pyfunction]
pub(super) fn _pydt_calendar_date(value: &Bound<'_, PyDate>) -> PyResult<[i64; 3]> {
    calendar_date_parts(value, "Pydt.combine", "date")
}

/// Copy a date's stored fields at midnight, retaining child constructor hooks.
#[pyfunction]
pub(super) fn _pydt_copy_date<'py>(
    class: &Bound<'py, PyType>,
    value: &Bound<'py, PyDate>,
    tz: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = class.py();
    let [year, month, day] = calendar_date_parts(value, "Pydt.fromdate", "date")?;
    if !CLASS.get(py).is_some_and(|base| class.is(base.bind(py))) {
        static KEYWORDS: PyOnceLock<Py<PyTuple>> = PyOnceLock::new();
        let names = crate::python_cache::get_or_prepare(&KEYWORDS, py, || -> PyResult<_> {
            Ok(PyTuple::new(py, ["tzinfo"])?.unbind())
        })?;
        let args = [
            PyInt::new(py, year).into_any(),
            PyInt::new(py, month).into_any(),
            PyInt::new(py, day).into_any(),
            tz.clone(),
        ];
        let pointers = args.each_ref().map(Bound::as_ptr);
        // SAFETY: all four argument values, the callable and its single keyword
        // name outlive the public call. Preserve three positional fields and no fold.
        return unsafe {
            Bound::from_owned_ptr_or_err(
                py,
                ffi::PyObject_Vectorcall(
                    class.as_ptr(),
                    pointers.as_ptr(),
                    3,
                    names.bind(py).as_ptr(),
                ),
            )
        };
    }
    copied(class, [year, month, day, 0, 0, 0, 0], tz, 0)
}

/// Combine stored date and clock fields after the wrapper resolves the timezone.
#[pyfunction(signature=(class, date, time, zone=None, preserve_instant=false))]
pub(super) fn _pydt_combine<'py>(
    class: &Bound<'py, PyType>,
    date: &Bound<'py, PyDate>,
    time: &Bound<'py, PyAny>,
    zone: Option<&Bound<'py, PyAny>>,
    preserve_instant: bool,
) -> PyResult<Option<Bound<'py, PyAny>>> {
    let (clock, fold, clock_zone) = if let Ok(clock) = time.cast::<PyTime>() {
        // SAFETY: a checked live time retains its timezone throughout this call.
        (
            [
                u32::from(clock.get_hour()),
                u32::from(clock.get_minute()),
                u32::from(clock.get_second()),
                clock.get_microsecond(),
            ],
            clock.get_fold(),
            unsafe { ffi::PyDateTime_TIME_GET_TZINFO(clock.as_ptr()) },
        )
    } else if let Ok(clock) = time.cast::<PyDateTime>() {
        crate::interop::reject_nat(clock, "Pydt.combine", "time")?;
        // Date fields are intentionally ignored: combine copies its clock
        // directly, without allocating an intermediate Python time object.
        (
            [
                u32::from(clock.get_hour()),
                u32::from(clock.get_minute()),
                u32::from(clock.get_second()),
                clock.get_microsecond(),
            ],
            clock.get_fold(),
            unsafe { ffi::PyDateTime_DATE_GET_TZINFO(clock.as_ptr()) },
        )
    } else {
        return Err(crate::error_context::type_error(
            "time must provide time or datetime fields",
        ));
    };
    let stored;
    let zone = match zone {
        Some(zone) => zone,
        None => {
            // SAFETY: the validated live clock retains this timezone pointer.
            stored = unsafe { Bound::from_borrowed_ptr(time.py(), clock_zone) };
            let fixed = unsafe {
                ffi::Py_TYPE(stored.as_ptr()) == ffi::Py_TYPE((*ffi::PyDateTimeAPI()).TimeZone_UTC)
            };
            if !stored.is_none()
                && !fixed
                && !ZONEINFO
                    .get(time.py())
                    .is_some_and(|kind| stored.get_type().is(kind.bind(time.py())))
            {
                return Ok(None);
            }
            &stored
        }
    };
    let [year, month, day] = calendar_date_parts(date, "Pydt.combine", "date")?;
    let fold = if preserve_instant {
        if let Ok(original) = time.cast::<PyDateTime>() {
            let original_date =
                calendar_date_parts(original.as_any().cast::<PyDate>()?, "Pydt.combine", "time")?;
            if original_date == [year, month, day] {
                copied_fold(
                    original,
                    [
                        year,
                        month,
                        day,
                        i64::from(clock[0]),
                        i64::from(clock[1]),
                        i64::from(clock[2]),
                        i64::from(clock[3]),
                    ],
                    zone,
                )?
            } else {
                i32::from(fold)
            }
        } else {
            i32::from(fold)
        }
    } else {
        i32::from(fold)
    };
    copied(
        class,
        [
            year,
            month,
            day,
            i64::from(clock[0]),
            i64::from(clock[1]),
            i64::from(clock[2]),
            i64::from(clock[3]),
        ],
        zone,
        fold,
    )
    .map(Some)
}

/// Replace base Pydt fields in one native entry, sharing the stored field snapshot.
#[pyfunction]
pub(super) fn _pydt_replace<'py>(
    value: &Bound<'py, PyDateTime>,
    supplied: &Bound<'py, PyTuple>,
    zone: &Bound<'py, PyAny>,
    fold: &Bound<'py, PyAny>,
    unset: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let original = parts(value);
    if let Some(result) = replace_fast(value, supplied, zone, fold, unset, original)? {
        return Ok(result);
    }
    replace_general(
        value,
        supplied,
        zone,
        fold,
        unset,
        REPLACE_TIMEZONE
            .get(value.py())
            .ok_or_else(|| {
                crate::error_context::runtime("replacement timezone resolver unavailable")
            })?
            .bind(value.py()),
        original,
    )
}

/// Replace ordinary fields without invoking Python conversion callbacks.
fn replace_fast<'py>(
    value: &Bound<'py, PyDateTime>,
    supplied: &Bound<'py, PyTuple>,
    zone: &Bound<'py, PyAny>,
    fold: &Bound<'py, PyAny>,
    unset: &Bound<'py, PyAny>,
    original: [i64; 7],
) -> PyResult<Option<Bound<'py, PyAny>>> {
    let py = value.py();
    if supplied.len() != 7 {
        return Ok(None);
    }
    let mut fields = original;
    for (i, item) in supplied.iter().enumerate() {
        if item.is_none() || item.is(unset) {
            continue;
        }
        if crate::numeric::is_bool(&item) {
            return Err(crate::error_context::type_error(
                "replacement fields must be integers; boolean values are not accepted",
            ));
        }
        if !item.is_exact_instance_of::<PyInt>() {
            return Ok(None);
        }
        let mut overflow = 0;
        // SAFETY: item is a live exact int. The overflow flag avoids creating
        // or swallowing an exception before the general path validates inputs.
        let number = unsafe { ffi::PyLong_AsLongLongAndOverflow(item.as_ptr(), &mut overflow) };
        if unsafe { !ffi::PyErr_Occurred().is_null() } {
            return Err(crate::error_context::fetch(py));
        }
        if overflow != 0 || i32::try_from(number).is_err() {
            return Ok(None);
        }
        fields[i] = number;
    }
    // The public constructor reports invalid calendar years as ValueError;
    // build's OverflowError is reserved for computed results, not replacements.
    if !(1..=9999).contains(&fields[0]) {
        return Ok(None);
    }
    // SAFETY: the checked live datetime owns its timezone reference.
    let previous_zone =
        unsafe { Bound::from_borrowed_ptr(py, ffi::PyDateTime_DATE_GET_TZINFO(value.as_ptr())) };
    let zone = if zone.is(unset) { &previous_zone } else { zone };
    let fixed = unsafe {
        ffi::Py_TYPE(zone.as_ptr()) == ffi::Py_TYPE((*ffi::PyDateTimeAPI()).TimeZone_UTC)
    };
    if !zone.is_none()
        && !fixed
        && !ZONEINFO
            .get(py)
            .is_some_and(|class| zone.get_type().is(class.bind(py)))
    {
        return Ok(None);
    }
    let previous_fold = value.get_fold();
    let new_fold = if fold.is_none() || fold.is(unset) {
        previous_fold
    } else if fold.is_exact_instance_of::<PyInt>() {
        if fold.eq(0)? {
            false
        } else if fold.eq(1)? {
            true
        } else {
            return Ok(None);
        }
    } else if crate::numeric::is_bool(fold) {
        crate::numeric::boolean(fold)?
    } else {
        return Ok(None);
    };
    if fields == original && zone.is(&previous_zone) && new_fold == previous_fold {
        return Ok(Some(value.clone().into_any()));
    }
    copied(&value.get_type(), fields, zone, i32::from(new_fold)).map(Some)
}

/// Prepare replacement fields natively while preserving dynamic constructor hooks.
/// Index values remain Python integers until construction so timezone and fold
/// validation retain their established precedence over calendar range errors.
#[pyfunction]
pub(super) fn _pydt_replace_general<'py>(
    value: &Bound<'py, PyDateTime>,
    supplied: &Bound<'py, PyTuple>,
    zone: &Bound<'py, PyAny>,
    fold: &Bound<'py, PyAny>,
    unset: &Bound<'py, PyAny>,
    resolve_timezone: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    replace_general(
        value,
        supplied,
        zone,
        fold,
        unset,
        resolve_timezone,
        parts(value),
    )
}

/// Retain dynamic index and timezone validation before constructing a replacement.
fn replace_general<'py>(
    value: &Bound<'py, PyDateTime>,
    supplied: &Bound<'py, PyTuple>,
    zone: &Bound<'py, PyAny>,
    fold: &Bound<'py, PyAny>,
    unset: &Bound<'py, PyAny>,
    resolve_timezone: &Bound<'py, PyAny>,
    original: [i64; 7],
) -> PyResult<Bound<'py, PyAny>> {
    let py = value.py();
    if supplied.len() != 7 {
        return Err(crate::error_context::type_error(
            "replacement requires seven fields",
        ));
    }
    let mut fields = original.map(|field| PyInt::new(py, field).into_any());
    let mut unchanged = true;
    for (i, item) in supplied.iter().enumerate() {
        if item.is_none() || item.is(unset) {
            continue;
        }
        if crate::numeric::is_bool(&item) {
            return Err(crate::error_context::type_error(
                "replacement fields must be integers; boolean values are not accepted",
            ));
        }
        // SAFETY: item is live and PyNumber_Index returns a new reference or
        // exception. Unset fields already own their stored Python integers.
        let field = unsafe { Bound::from_owned_ptr_or_err(py, ffi::PyNumber_Index(item.as_ptr())) }
            .map_err(crate::error_context::external)?;
        unchanged &= field.eq(original[i])?;
        fields[i] = field;
    }
    // SAFETY: the live datetime owns its stored timezone reference.
    let previous_zone =
        unsafe { Bound::from_borrowed_ptr(py, ffi::PyDateTime_DATE_GET_TZINFO(value.as_ptr())) };
    let zone = if zone.is(unset) {
        previous_zone.clone()
    } else {
        resolve_timezone
            .call1((zone, "tzinfo"))
            .map_err(crate::error_context::external)?
    };
    let previous_fold = i32::from(value.get_fold());
    let new_fold = if fold.is_none() || fold.is(unset) {
        previous_fold
    } else if crate::numeric::is_bool(fold) {
        i32::from(crate::numeric::boolean(fold)?)
    } else {
        // SAFETY: fold is live; the owned integer remains valid for comparison.
        let number =
            unsafe { Bound::from_owned_ptr_or_err(py, ffi::PyNumber_Index(fold.as_ptr())) }
                .map_err(crate::error_context::external)?;
        if number.eq(0)? {
            0
        } else if number.eq(1)? {
            1
        } else {
            return Err(crate::error_context::value_error(format!(
                "fold={number} must be 0 or 1",
                number = crate::error_context::preview(&number)?
            )));
        }
    };
    if unchanged && zone.is(&previous_zone) && new_fold == previous_fold {
        return Ok(value.clone().into_any());
    }
    let class = value.get_type();
    if CLASS.get(py).is_some_and(|base| class.is(base.bind(py))) {
        // Failed construction retains the public constructor's error context.
        if let Ok(values) = (|| -> PyResult<[i32; 7]> {
            Ok([
                fields[0].extract()?,
                fields[1].extract()?,
                fields[2].extract()?,
                fields[3].extract()?,
                fields[4].extract()?,
                fields[5].extract()?,
                fields[6].extract()?,
            ])
        })() {
            let [y, m, d, h, minute, second, us] = &values;
            if (1..=9999).contains(y)
                && (1..=12).contains(m)
                && (1..=crate::calendar::days_in_month(i64::from(*y), i64::from(*m)))
                    .contains(&i64::from(*d))
                && (0..24).contains(h)
                && (0..60).contains(minute)
                && (0..60).contains(second)
                && (0..1_000_000).contains(us)
            {
                let final_zone = if zone.is_none() {
                    zone.clone()
                } else {
                    resolve_timezone
                        .call1((&zone, "tzinfo"))
                        .map_err(crate::error_context::external)?
                };
                return normalize_construct(allocate(
                    &class,
                    values.map(i64::from),
                    &final_zone,
                    new_fold,
                )?);
            }
        }
    }
    call_datetime_fields(&class, fields, &zone, new_fold)
}

/// Parse native fields, then preserve the existing final child fromdatetime hook.
#[pyfunction]
#[pyo3(signature=(class,text,format,cfg=None))]
pub(super) fn _pydt_strptime<'py>(
    class: &Bound<'py, PyType>,
    text: &Bound<'py, PyAny>,
    format: PyRef<'_, crate::parser::formatted::Format>,
    cfg: Option<&Bound<'py, PyAny>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = text.py();
    let text = text.cast::<pyo3::types::PyString>().map_err(|_| {
        crate::error_context::expected_type(text, "Pydt.strptime", "dtstr", "a string")
    })?;
    let context = crate::parser::formatted::Context::prepare(&format, cfg)?;
    let parsed = crate::parser::formatted::read(&context, text)?;
    let fields = parsed.fields;
    if !(1..=9999).contains(&fields[0]) {
        return Err(crate::error_context::value_error(format!(
            "year {} is out of range",
            fields[0]
        )));
    }
    let zone = crate::epoch::zone_object(py, &parsed.zone)?;
    let zone = zone.bind(py);
    if CLASS.get(py).is_some_and(|base| class.is(base.bind(py))) {
        return normalize_construct(allocate(class, fields, zone, 0)?);
    }
    // A builtin datetime is the required input to the real child's fromdatetime
    // hook; bypassing it would change already approved callback semantics.
    let carrier = PyDateTime::new(
        py,
        fields[0] as i32,
        fields[1] as u8,
        fields[2] as u8,
        fields[3] as u8,
        fields[4] as u8,
        fields[5] as u8,
        fields[6] as u32,
        if zone.is_none() {
            None
        } else {
            Some(zone.cast::<PyTzInfo>()?)
        },
    )?;
    class
        .getattr("fromdatetime")
        .map_err(crate::error_context::external)?
        .call1((carrier,))
        .map_err(crate::error_context::external)
}

/// Create midnight from an ordinal, keeping the original integer conversion.
#[pyfunction]
pub(super) fn _pydt_from_ordinal<'py>(
    class: &Bound<'py, PyType>,
    ordinal: Integer,
    tz: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    if !(1..=3_652_059).contains(&ordinal.0) {
        return Err(crate::error_context::value_error(
            "ordinal must be in 1..3652059",
        ));
    }
    let [y, m, d] =
        crate::calendar::from_ordinal(ordinal.0).map_err(crate::error_context::overflow)?;
    build(class, [y, m, d, 0, 0, 0, 0], tz, 0)
}
/// Clamp a day-of-year only after validating the requested calendar year.
#[pyfunction]
pub(super) fn _pydt_from_doy<'py>(
    class: &Bound<'py, PyType>,
    year: Integer,
    doy: Integer,
    tz: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let year = year.0;
    if !(1..=9999).contains(&year) {
        return Err(crate::error_context::value_error("year must be in 1..9999"));
    }
    if doy.0 < 1 {
        return Err(crate::error_context::value_error("doy must be at least 1"));
    }
    let ordinal =
        crate::calendar::year_day_ordinal(year, doy.0).map_err(crate::error_context::overflow)?;
    let [y, m, d] =
        crate::calendar::from_ordinal(ordinal).map_err(crate::error_context::overflow)?;
    build(class, [y, m, d, 0, 0, 0, 0], tz, 0)
}

/// Select the final ISO week/day for high convenience inputs; reject low values.
#[pyfunction]
pub(super) fn _pydt_from_iso<'py>(
    class: &Bound<'py, PyType>,
    year: Integer,
    week: Integer,
    weekday: Integer,
    tz: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let year = year.0;
    if !(1..=9999).contains(&year) {
        return Err(crate::error_context::value_error("year must be in 1..9999"));
    }
    if week.0 < 1 || weekday.0 < 1 {
        return Err(crate::error_context::value_error(
            "week and weekday must be at least 1",
        ));
    }
    let ordinal = crate::calendar::iso_ordinal(year, week.0, weekday.0)
        .map_err(crate::error_context::overflow)?;
    let [y, m, d] =
        crate::calendar::from_ordinal(ordinal).map_err(crate::error_context::overflow)?;
    build(class, [y, m, d, 0, 0, 0, 0], tz, 0)
}
