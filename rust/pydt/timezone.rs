//! Timezone provenance and local-time or UTC conversion.

use super::create::{allocate, build};
use super::epoch::{epoch_microseconds, from_us};
use super::fields::{_pydt_carrier, _pydt_stored_timezone, parts};
use super::state::{
    CLASS, REGION_METHODS, REGION_OFFSET, TZINFO_FROMUTC, UTC_REGIONS, ZONEINFO, ZONEINFO_KEY,
};
use crate::epoch::offset_us;
use pyo3::prelude::*;
use pyo3::types::PyDateAccess;
use pyo3::types::PyTimeAccess;
use pyo3::types::{PyDateTime, PyType, PyTzInfo};
use pyo3::{Borrowed, ffi};

/// Only exact standard ZoneInfo can prove a date-independent offset with None.
/// CPython's fixed rule is checked once when Configs registers/restores a zone;
/// custom tzinfo and mutable ZoneInfo subtypes must remain dynamic.
pub(crate) fn is_zoneinfo_instance(zone: &Bound<'_, PyAny>) -> bool {
    ZONEINFO.get(zone.py()).is_some_and(|base| {
        // SAFETY: retained actual types belong to the attached interpreter.
        unsafe {
            ffi::PyType_IsSubtype(
                ffi::Py_TYPE(zone.as_ptr()),
                base.bind(zone.py()).as_type_ptr(),
            ) != 0
        }
    })
}

/// Borrow the original retained class for shared native provenance checks.
pub(crate) fn zoneinfo_class(py: Python<'_>) -> Option<&Bound<'_, PyType>> {
    ZONEINFO.get(py).map(|base| base.bind(py))
}

pub(crate) fn is_exact_zoneinfo(zone: &Bound<'_, PyAny>) -> bool {
    ZONEINFO
        .get(zone.py())
        .is_some_and(|base| zone.get_type().is(base.bind(zone.py())))
}

pub(crate) fn fixed_zoneinfo_offset(zone: &Bound<'_, PyAny>) -> PyResult<Option<i64>> {
    let py = zone.py();
    let Some(base) = ZONEINFO.get(py) else {
        return Ok(None);
    };
    if !zone.get_type().is(base.bind(py)) {
        return Ok(None);
    }
    let offset = zone
        .call_method1(pyo3::intern!(py, "utcoffset"), (py.None(),))
        .map_err(crate::error_context::external)?;
    offset_us(&offset)
}

/// Read a real region's stored key, without a subclass display-property facade.
/// The outer option distinguishes non-regions; a real unkeyed region stays None.
pub(crate) fn zoneinfo_key(zone: &Bound<'_, PyAny>) -> PyResult<Option<Option<String>>> {
    let py = zone.py();
    let Some(base) = ZONEINFO.get(py) else {
        return Ok(None);
    };
    // SAFETY: both retained base and live input type belong to this interpreter.
    if unsafe { ffi::PyType_IsSubtype(ffi::Py_TYPE(zone.as_ptr()), base.bind(py).as_type_ptr()) }
        == 0
    {
        return Ok(None);
    }
    ZONEINFO_KEY
        .get(py)
        .ok_or_else(|| crate::error_context::runtime("ZoneInfo key descriptor is unavailable"))?
        .bind(py)
        .call_method1("__get__", (zone, base.bind(py)))
        .map_err(crate::error_context::external)?
        .extract::<Option<String>>()
        .map(Some)
}

/// Call the stored timezone protocol, bypassing datetime-subclass method overrides.
pub(crate) fn utc_offset<'py>(value: &Bound<'py, PyDateTime>) -> PyResult<Bound<'py, PyAny>> {
    let py = value.py();
    // SAFETY: the checked live datetime retains its tzinfo for this call.
    let tz =
        unsafe { Bound::from_borrowed_ptr(py, ffi::PyDateTime_DATE_GET_TZINFO(value.as_ptr())) };
    if tz.is_none() {
        Ok(py.None().into_bound(py))
    } else {
        tz.call_method1(pyo3::intern!(py, "utcoffset"), (value,))
            .map_err(crate::error_context::external)
    }
}

/// Compare the two regional occurrences using builtin carriers only.
pub(crate) fn regional_offsets(
    value: &Bound<'_, PyDateTime>,
    tz: &Bound<'_, PyAny>,
) -> PyResult<Option<(i64, i64)>> {
    let opposite = PyDateTime::new_with_fold(
        value.py(),
        value.get_year(),
        value.get_month(),
        value.get_day(),
        value.get_hour(),
        value.get_minute(),
        value.get_second(),
        value.get_microsecond(),
        Some(tz.cast::<PyTzInfo>()?),
        !value.get_fold(),
    )?;
    // Exact standard regions have an immutable public method descriptor. Keep
    // subclass attribute lookup on its original protocol path.
    let direct = ZONEINFO
        .get(value.py())
        .filter(|kind| tz.get_type().is(kind.bind(value.py())))
        .and_then(|_| REGION_OFFSET.get(value.py()));
    let read_offset = |dt: &Bound<'_, PyDateTime>| -> PyResult<Option<i64>> {
        let result = match direct {
            Some(method) => method
                .bind(value.py())
                .call1((tz, dt))
                .map_err(crate::error_context::external),
            None => utc_offset(dt),
        }?;
        offset_us(&result)
    };
    let (first, second) = if value.get_fold() {
        (&opposite, value)
    } else {
        (value, &opposite)
    };
    let Some(before) = read_offset(first)? else {
        return Ok(None);
    };
    Ok(read_offset(second)?.map(|after| (before, after)))
}

/// Whether the resolved live method is datetime's default fromutc.
pub(crate) fn uses_builtin_fromutc(tz: &Bound<'_, PyAny>) -> PyResult<bool> {
    let method = tz
        .getattr(pyo3::intern!(tz.py(), "fromutc"))
        .map_err(crate::error_context::external)?;
    Ok(builtin_fromutc(tz, &method))
}

pub(super) fn builtin_fromutc(tz: &Bound<'_, PyAny>, method: &Bound<'_, PyAny>) -> bool {
    // SAFETY: only a live, bound C method passes the predicate and receiver test.
    unsafe {
        ffi::PyCFunction_Check(method.as_ptr()) != 0
            && ffi::PyCFunction_GetSelf(method.as_ptr()) == tz.as_ptr()
            && ffi::PyCFunction_GetFunction(method.as_ptr()).is_some_and(|actual| {
                TZINFO_FROMUTC
                    .get()
                    .is_some_and(|base| std::ptr::fn_addr_eq(actual, *base))
            })
    }
}

/// An unmodified ZoneInfo subtype has the same fold rules as its base. Keep
/// custom overrides on the protocol path instead of silently replacing them.
pub(crate) fn standard_region(zone: &Bound<'_, PyAny>) -> PyResult<bool> {
    let Some(base) = ZONEINFO.get(zone.py()) else {
        return Ok(false);
    };
    let base = base.bind(zone.py());
    let actual = zone.get_type();
    if actual.is(base) {
        return Ok(true);
    }
    if !actual.is_subclass(base)? {
        return Ok(false);
    }
    let originals =
        crate::python_cache::get_or_prepare(&REGION_METHODS, zone.py(), || -> PyResult<_> {
            // SAFETY: base is a live type. C methods can be reused only while its
            // public immutable-type flag forbids replacing these definitions.
            if unsafe { ffi::PyType_HasFeature(base.as_type_ptr(), ffi::Py_TPFLAGS_IMMUTABLETYPE) }
                == 0
            {
                return Ok(None);
            }
            let mut methods = Vec::with_capacity(2);
            for name in [
                pyo3::intern!(zone.py(), "fromutc"),
                pyo3::intern!(zone.py(), "utcoffset"),
            ] {
                let Some(descriptor) = crate::protocol::method_definition(base, name.to_str()?)?
                else {
                    return Ok(None);
                };
                // SAFETY: only an exact standard C descriptor can supply reusable
                // code. A custom descriptor remains on the dynamic protocol path.
                if unsafe {
                    ffi::Py_TYPE(descriptor.as_ptr())
                        != std::ptr::addr_of_mut!(ffi::PyMethodDescr_Type)
                } {
                    return Ok(None);
                }
                let bound = descriptor
                    .call_method1("__get__", (zone, &actual))
                    .map_err(crate::error_context::external)?;
                // SAFETY: the public predicate proves the accessor's C-function layout.
                if unsafe { ffi::PyCFunction_Check(bound.as_ptr()) } == 0 {
                    return Ok(None);
                }
                let Some(function) = (unsafe { ffi::PyCFunction_GetFunction(bound.as_ptr()) })
                else {
                    return Ok(None);
                };
                methods.push((descriptor.unbind(), function));
            }
            Ok(methods.try_into().ok())
        })?;
    let Some(originals) = originals else {
        return Ok(false);
    };
    for (name, (_, expected)) in [
        pyo3::intern!(zone.py(), "fromutc"),
        pyo3::intern!(zone.py(), "utcoffset"),
    ]
    .into_iter()
    .zip(originals)
    {
        // Ordinary bound-method lookup is observable: an instance or a dynamic
        // __getattribute__ can override a method inherited unchanged by its class.
        let effective = zone.getattr(name).map_err(crate::error_context::external)?;
        // The builtin C-function family includes CPython's bound C methods;
        // both forms support these public accessors (neither is a Python hook).
        // identity of both function and receiver proves the current binding.
        let original = unsafe {
            ffi::PyCFunction_Check(effective.as_ptr()) != 0
                && ffi::PyCFunction_GetSelf(effective.as_ptr()) == zone.as_ptr()
                && ffi::PyCFunction_GetFunction(effective.as_ptr())
                    .is_some_and(|function| std::ptr::fn_addr_eq(function, *expected))
        };
        if !original {
            return Ok(false);
        }
    }
    Ok(true)
}

/// Reject a regional gap after the caller has already selected its timezone.
pub(super) fn validate_regional(dt: &Bound<'_, PyDateTime>, tz: &Bound<'_, PyAny>) -> PyResult<()> {
    if regional_offsets(dt, tz)?.is_some_and(|(before, after)| after > before) {
        return Err(crate::error_context::value_error(format!(
            "local time {:04}-{:02}-{:02} {:02}:{:02}:{:02} does not exist in {}; choose an existing local time. fold selects repeated times only",
            dt.get_year(),
            dt.get_month(),
            dt.get_day(),
            dt.get_hour(),
            dt.get_minute(),
            dt.get_second(),
            crate::error_context::preview(tz)?
        )));
    }
    Ok(())
}

/// Strict wall-time validation; None and standard fixed offsets need no work.
pub(super) fn normalize_local<'py>(value: Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let dt = value.cast::<PyDateTime>()?;
    let py = value.py();
    // SAFETY: the live datetime owns its timezone and registration imported the API.
    let tz = unsafe { Bound::from_borrowed_ptr(py, ffi::PyDateTime_DATE_GET_TZINFO(dt.as_ptr())) };
    if ordinary_zone(&tz) {
        return Ok(value);
    }
    if standard_region(&tz)? {
        validate_regional(dt, &tz)?;
    } else if let Some(back) = roundtrip(dt, &tz)?
        && parts(back.cast::<PyDateTime>()?) != parts(dt)
    {
        return Err(crate::error_context::value_error(
            "local time does not exist according to tzinfo.fromutc(); choose an existing local time",
        ));
    }
    Ok(value)
}

/// Select a valid calendar target using the original offset, not numeric fold.
/// Ordinary None/fixed-offset paths do no regional probing or round trips.
/// Native wall-clock microseconds for already validated calendar fields.
pub(super) fn wall_us(fields: [i64; 7]) -> i64 {
    (crate::calendar::ordinal(fields[0], fields[1], fields[2]) - 719_163) * 86_400_000_000
        + fields[3] * 3_600_000_000
        + fields[4] * 60_000_000
        + fields[5] * 1_000_000
        + fields[6]
}

/// Create a builtin probe; user subclass construction is reserved for the result.
pub(crate) fn wall_carrier<'py>(
    py: Python<'py>,
    fields: [i64; 7],
    tz: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyDateTime>> {
    PyDateTime::new_with_fold(
        py,
        fields[0] as i32,
        fields[1] as u8,
        fields[2] as u8,
        fields[3] as u8,
        fields[4] as u8,
        fields[5] as u8,
        fields[6] as u32,
        Some(tz.cast::<PyTzInfo>()?),
        false,
    )
}

/// Change only a builtin probe's fold; its date fields were already validated.
pub(super) fn builtin_with_fold<'py>(
    value: &Bound<'py, PyDateTime>,
    fold: bool,
) -> PyResult<Bound<'py, PyDateTime>> {
    let zone = _pydt_stored_timezone(value);
    PyDateTime::new_with_fold(
        value.py(),
        value.get_year(),
        value.get_month(),
        value.get_day(),
        value.get_hour(),
        value.get_minute(),
        value.get_second(),
        value.get_microsecond(),
        Some(zone.cast::<PyTzInfo>()?),
        fold,
    )
}

/// Standard immutable offsets and None never need local-time existence checks.
#[inline]
pub(super) fn ordinary_zone(zone: &Bound<'_, PyAny>) -> bool {
    // SAFETY: registration initialized the datetime API; both type pointers are live.
    if zone.is_none()
        || unsafe {
            ffi::Py_TYPE(zone.as_ptr()) == ffi::Py_TYPE((*ffi::PyDateTimeAPI()).TimeZone_UTC)
        }
    {
        return true;
    }
    // Keep canonical UTC objects alive: a from_file() object can advertise an
    // arbitrary key, and key text alone does not prove fixed UTC rules.
    UTC_REGIONS
        .get(zone.py())
        .is_some_and(|zones| zones.iter().any(|known| known.as_ptr() == zone.as_ptr()))
}

/// Check fold sensitivity directly for immutable standard timezone rules.
/// The caller must already have proven that the stored datetime fields are real.
/// Dynamic timezone protocols retain their original replacement path instead.
pub(crate) fn standard_fold_dependent(value: &Bound<'_, PyDateTime>) -> PyResult<Option<bool>> {
    let py = value.py();
    // SAFETY: the checked datetime keeps its stored timezone alive throughout.
    let zone = unsafe { Borrowed::from_ptr(py, ffi::PyDateTime_DATE_GET_TZINFO(value.as_ptr())) };
    if ordinary_zone(&zone) {
        return Ok(Some(false));
    }
    if !standard_region(&zone)? {
        return Ok(None);
    }
    Ok(Some(
        regional_offsets(value, &zone)?.is_some_and(|(before, after)| before != after),
    ))
}

/// Whether native wall fields denote an existing time, without creating Pydt.
pub(crate) fn existing_wall(wall: i64, tz: &Bound<'_, PyAny>) -> PyResult<bool> {
    let carrier = wall_carrier(tz.py(), from_us(wall)?, tz)?;
    if standard_region(tz)? {
        return Ok(regional_offsets(&carrier, tz)?.is_none_or(|(before, after)| after <= before));
    }
    Ok(roundtrip(&carrier, tz)?.is_none_or(|back| {
        back.cast::<PyDateTime>()
            .is_ok_and(|dt| parts(dt) == parts(&carrier))
    }))
}

/// Find the exact valid edges of a missing interval; never assume an hour-long gap.
pub(crate) fn gap_edges(wall: i64, gap: i64, tz: &Bound<'_, PyAny>) -> PyResult<(i64, i64)> {
    let mut low = wall
        .checked_sub(gap)
        .ok_or_else(|| crate::error_context::overflow("gap boundary overflow"))?;
    let mut high = wall;
    if !existing_wall(low, tz)? {
        return Err(crate::error_context::value_error(
            "timezone cannot confirm the beginning of a missing interval",
        ));
    }
    while high - low > 1 {
        let middle = low + (high - low) / 2;
        if existing_wall(middle, tz)? {
            low = middle;
        } else {
            high = middle;
        }
    }
    let before = low;
    low = wall;
    high = wall
        .checked_add(gap)
        .ok_or_else(|| crate::error_context::overflow("gap boundary overflow"))?;
    if !existing_wall(high, tz)? {
        return Err(crate::error_context::value_error(
            "timezone cannot confirm the end of a missing interval",
        ));
    }
    while high - low > 1 {
        let middle = low + (high - low) / 2;
        if existing_wall(middle, tz)? {
            high = middle;
        } else {
            low = middle;
        }
    }
    Ok((before, high))
}

/// Perform one standard fromutc round trip without local-time repair recursion.
pub(super) fn roundtrip<'py>(
    value: &Bound<'py, PyDateTime>,
    tz: &Bound<'py, PyAny>,
) -> PyResult<Option<Bound<'py, PyAny>>> {
    let Some(offset) = offset_us(&utc_offset(value)?)? else {
        return Ok(None);
    };
    roundtrip_offset(value, tz, offset).map(Some)
}

/// Round-trip one candidate using its already consumed, validated offset.
pub(crate) fn roundtrip_offset<'py>(
    value: &Bound<'py, PyDateTime>,
    tz: &Bound<'py, PyAny>,
    offset: i64,
) -> PyResult<Bound<'py, PyAny>> {
    let method = tz
        .getattr(pyo3::intern!(value.py(), "fromutc"))
        .map_err(crate::error_context::external)?;
    roundtrip_method(value, tz, offset, &method)
}

/// Invoke the method retained after offset consumption, without looking it up twice.
pub(super) fn roundtrip_method<'py>(
    value: &Bound<'py, PyDateTime>,
    tz: &Bound<'py, PyAny>,
    offset: i64,
    method: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let fields = from_us(epoch_microseconds(value, false)? - offset)?;
    // An internal UTC carrier must not invoke a child's public constructor.
    let carrier = PyDateTime::new_with_fold(
        value.py(),
        fields[0] as i32,
        fields[1] as u8,
        fields[2] as u8,
        fields[3] as u8,
        fields[4] as u8,
        fields[5] as u8,
        fields[6] as u32,
        Some(tz.cast::<PyTzInfo>()?),
        false,
    )?;
    let returned = method
        .call1((carrier,))
        .map_err(crate::error_context::external)?;
    let dt = returned
        .cast::<PyDateTime>()
        .map_err(|_| crate::error_context::type_error("tzinfo.fromutc() must return a datetime"))?;
    // SAFETY: the live returned object was checked as a real datetime.
    if unsafe { ffi::PyDateTime_DATE_GET_TZINFO(dt.as_ptr()) } != tz.as_ptr() {
        return Err(crate::error_context::value_error(
            "tzinfo.fromutc() returned a different timezone",
        ));
    }
    Ok(returned)
}

/// Apply the local-time policy to an explicitly localized convenience value.
#[pyfunction]
pub(super) fn _pydt_normalize<'py>(value: &Bound<'py, PyDateTime>) -> PyResult<Bound<'py, PyAny>> {
    normalize_local(value.clone().into_any())
}

/// Compare the stored zone directly with the standard UTC singleton.
#[pyfunction]
pub(super) fn _pydt_is_utc(value: &Bound<'_, PyDateTime>) -> bool {
    // SAFETY: datetime registration initialized the capsule and the value is live.
    unsafe {
        ffi::PyDateTime_DATE_GET_TZINFO(value.as_ptr()) == (*ffi::PyDateTimeAPI()).TimeZone_UTC
    }
}

/// Only resolve the local zone when a stored timezone can actually match it.
#[pyfunction]
pub(super) fn _pydt_is_local(
    value: &Bound<'_, PyDateTime>,
    local: &Bound<'_, PyAny>,
) -> PyResult<bool> {
    // SAFETY: the live datetime owns this timezone throughout the resolver call.
    let zone = unsafe { ffi::PyDateTime_DATE_GET_TZINFO(value.as_ptr()) };
    if zone == unsafe { ffi::Py_None() } {
        return Ok(false);
    }
    Ok(local
        .call0()
        .map_err(crate::error_context::external)?
        .as_ptr()
        == zone)
}

/// Read a validated complete offset before flooring to whole seconds.
#[pyfunction]
pub(super) fn _pydt_offset_seconds(value: &Bound<'_, PyDateTime>) -> PyResult<Option<i64>> {
    Ok(offset_us(&utc_offset(value)?)?.map(|n| n.div_euclid(1_000_000)))
}

/// Convert Pydt values with standard timezones, keeping UTC work raw.
/// Children retain their public constructor; dynamic timezone protocols keep
/// the Python carrier path used by datetime.astimezone.
#[pyfunction(signature=(value, target, offset=None, strip_timezone=false, astimezone=false, output_class=None))]
pub(super) fn _pydt_convert<'py>(
    value: &Bound<'py, PyDateTime>,
    target: &Bound<'py, PyAny>,
    offset: Option<&Bound<'py, PyAny>>,
    strip_timezone: bool,
    astimezone: bool,
    output_class: Option<&Bound<'py, PyType>>,
) -> PyResult<Option<Bound<'py, PyAny>>> {
    let py = value.py();
    let Some(base) = CLASS.get(py) else {
        return Ok(None);
    };
    if astimezone {
        let source = _pydt_stored_timezone(value);
        if source.is(target) && (ordinary_zone(&source) || standard_region(&source)?) {
            return Ok(Some(value.clone().into_any()));
        }
        if source.is_none() {
            return Ok(None);
        }
    }
    let class = output_class.cloned().unwrap_or_else(|| value.get_type());
    // A child's precomputed offset must keep the existing caller's carrier
    // semantics: custom tzinfo may distinguish the child from builtin datetime.
    if !class.is(base.bind(py)) && (offset.is_some() || !class.is_subclass(base.bind(py))?) {
        if let Some(offset) = offset {
            offset_us(offset)?;
        }
        return Ok(None);
    }
    // SAFETY: the datetime capsule was initialized at module registration.
    let utc = unsafe { ffi::PyDateTime_TimeZone_UTC() };
    let implicit_offset;
    let offset = match offset {
        Some(offset) => offset,
        None => {
            // astimezone's dynamic source protocol receives a builtin carrier.
            // Keep that path intact; only standard immutable zones come here.
            // SAFETY: this checked live datetime retains its source timezone.
            let source = unsafe {
                Bound::from_borrowed_ptr(py, ffi::PyDateTime_DATE_GET_TZINFO(value.as_ptr()))
            };
            let source_fixed = unsafe { ffi::Py_TYPE(source.as_ptr()) == ffi::Py_TYPE(utc) };
            let source_zone = ZONEINFO
                .get(py)
                .is_some_and(|class| source.get_type().is(class.bind(py)));
            implicit_offset = if source_fixed || source_zone {
                utc_offset(value)?
            } else {
                // Keep datetime.astimezone's established builtin-carrier
                // callback receiver, then consume that one validated result.
                utc_offset(&_pydt_carrier(value)?)?
            };
            &implicit_offset
        }
    };
    let Some(source_offset) = offset_us(offset)? else {
        if astimezone {
            return Ok(None);
        }
        return Err(crate::error_context::value_error(
            "timezone-naive value requires tz_localize first",
        ));
    };
    if strip_timezone {
        if !class.is(base.bind(py)) || target.as_ptr() != utc {
            return Ok(None);
        }
        // The old UTC-identity route kept fold before removing the zone.
        // Every converted UTC value has fold=0. Preserve both cases directly.
        let same_zone = unsafe { ffi::PyDateTime_DATE_GET_TZINFO(value.as_ptr()) == utc };
        let fields = from_us(epoch_microseconds(value, false)? - source_offset)?;
        return build(
            &class,
            fields,
            py.None().bind(py),
            if same_zone {
                i32::from(value.get_fold())
            } else {
                0
            },
        )
        .map(Some);
    }
    let fixed = unsafe { ffi::Py_TYPE(target.as_ptr()) == ffi::Py_TYPE(utc) };
    let zone = ZONEINFO
        .get(py)
        .is_some_and(|class| target.get_type().is(class.bind(py)));
    // SAFETY: a real live datetime owns its borrowed timezone.
    if output_class.is_none()
        && unsafe { ffi::PyDateTime_DATE_GET_TZINFO(value.as_ptr()) } == target.as_ptr()
    {
        return Ok(Some(value.clone().into_any()));
    }
    let utc_us = epoch_microseconds(value, false)? - source_offset;
    if fixed {
        let target_offset = if target.as_ptr() == utc {
            0
        } else {
            offset_us(
                &target
                    .call_method1("utcoffset", (py.None(),))
                    .map_err(crate::error_context::external)?,
            )?
            .ok_or_else(|| crate::error_context::value_error("fixed timezone has no UTC offset"))?
        };
        // Validate the UTC intermediate too, matching datetime's supported range.
        let utc_fields = from_us(utc_us)?;
        let fields = if target_offset == 0 {
            utc_fields
        } else {
            from_us(utc_us + target_offset)?
        };
        return build(&value.get_type(), fields, target, 0).map(Some);
    }
    let f = from_us(utc_us)?;
    let tz = target.cast::<PyTzInfo>()?;
    let carrier = PyDateTime::new_with_fold(
        py,
        f[0] as i32,
        f[1] as u8,
        f[2] as u8,
        f[3] as u8,
        f[4] as u8,
        f[5] as u8,
        f[6] as u32,
        Some(tz),
        false,
    )?;
    let local = target
        .call_method1("fromutc", (carrier,))
        .map_err(crate::error_context::external)?;
    let local = local.cast::<PyDateTime>()?;
    // SAFETY: local is a checked datetime; its timezone must be the requested one.
    if zone && unsafe { ffi::PyDateTime_DATE_GET_TZINFO(local.as_ptr()) } != target.as_ptr() {
        return Err(crate::error_context::value_error(
            "tzinfo.fromutc() returned a different timezone",
        ));
    }
    if !zone {
        // A custom fromutc implementation may use the stdlib's narrow duration
        // carrier internally. Validate its actual resulting offset before use.
        offset_us(&utc_offset(local)?)?;
        if output_class.is_some() {
            return class
                .call_method1("fromdatetime", (local,))
                .map_err(crate::error_context::external)
                .map(Some);
        }
        let from = base
            .bind(py)
            .getattr("fromdatetime")
            .map_err(crate::error_context::external)?
            .getattr("__func__")
            .map_err(crate::error_context::external)?;
        return from
            .call1((&class, local))
            .map_err(crate::error_context::external)
            .map(Some);
    }
    if class.is(base.bind(py)) {
        // ZoneInfo.fromutc already supplied a valid instant and stored fold.
        // Copy the verified native fields once, without localizing them again.
        return allocate(&class, parts(local), target, i32::from(local.get_fold())).map(Some);
    }
    build(&class, parts(local), target, i32::from(local.get_fold())).map(Some)
}
