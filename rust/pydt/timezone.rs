//! Timezone provenance and local-time or UTC conversion.

use super::create::{allocate, build};
use super::epoch::{epoch_microseconds, from_us};
use super::fields::_pydt_carrier;
use super::state::CLASS;
use crate::epoch::offset_us;
use crate::host_zone::{
    borrowed_timezone, is_exact_zoneinfo, normalize_local, ordinary_zone, standard_region,
    utc_offset, zone_fromutc,
};
use crate::interop::datetime_parts as parts;
use pyo3::prelude::*;
use pyo3::types::PyTimeAccess;
use pyo3::types::{PyDateTime, PyType, PyTzInfo};
use pyo3::{ffi, intern};

/// Apply the local-time policy to an explicitly localized convenience value.
#[pyfunction]
pub(super) fn _pydt_normalize<'py>(value: &Bound<'py, PyDateTime>) -> PyResult<Bound<'py, PyAny>> {
    normalize_local(value.clone().into_any())
}

/// Compare the stored zone directly with the standard UTC singleton.
pub(super) fn _pydt_is_utc(value: &Bound<'_, PyDateTime>) -> bool {
    // SAFETY: datetime registration initialized the capsule and the value is live.
    borrowed_timezone(value).as_ptr() == unsafe { ffi::PyDateTime_TimeZone_UTC() }
}

/// Only resolve the local zone when a stored timezone can actually match it.
#[pyfunction]
pub(super) fn _pydt_is_local(
    value: &Bound<'_, PyDateTime>,
    local: &Bound<'_, PyAny>,
) -> PyResult<bool> {
    let zone = borrowed_timezone(value);
    if zone.is_none() {
        return Ok(false);
    }
    Ok(local
        .call0()
        .map_err(crate::error_context::external)?
        .as_ptr()
        == zone.as_ptr())
}

/// Read a validated complete offset before flooring to whole seconds.
pub(super) fn _pydt_offset_seconds(value: &Bound<'_, PyDateTime>) -> PyResult<Option<i64>> {
    Ok(offset_us(&utc_offset(value)?)?.map(|n| n.div_euclid(1_000_000)))
}

/// Convert Pydt values with standard timezones, keeping UTC work raw.
/// Children retain their public constructor; dynamic timezone protocols keep
/// the Python carrier path used by datetime.astimezone.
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
        let source = borrowed_timezone(value);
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
            let source = borrowed_timezone(value);
            let source_fixed = crate::date_input::standard_fixed(&source);
            let source_zone = is_exact_zoneinfo(&source);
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
        let same_zone = borrowed_timezone(value).as_ptr() == utc;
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
    let fixed = crate::date_input::standard_fixed(target);
    let zone = is_exact_zoneinfo(target);
    if output_class.is_none() && borrowed_timezone(value).is(target) {
        return Ok(Some(value.clone().into_any()));
    }
    let utc_us = epoch_microseconds(value, false)? - source_offset;
    if fixed {
        let target_offset = if target.as_ptr() == utc {
            0
        } else {
            offset_us(
                &target
                    .call_method1(intern!(py, "utcoffset"), (py.None(),))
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
        return build(&class, fields, target, 0).map(Some);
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
    let local = zone_fromutc(target, &carrier)?;
    let local = local.cast::<PyDateTime>()?;
    if zone && !borrowed_timezone(local).is(target) {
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
                .call_method1(intern!(py, "fromdatetime"), (local,))
                .map_err(crate::error_context::external)
                .map(Some);
        }
        return super::slots::base_copy(&class, local, None).map(Some);
    }
    if class.is(base.bind(py)) {
        // ZoneInfo.fromutc already supplied a valid instant and stored fold.
        // Copy the verified native fields once, without localizing them again.
        return allocate(&class, parts(local), target, i32::from(local.get_fold())).map(Some);
    }
    build(&class, parts(local), target, i32::from(local.get_fold())).map(Some)
}

pub(super) fn astimezone<'py>(
    value: &Bound<'py, PyDateTime>,
    tz: Option<&Bound<'py, PyAny>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = value.py();
    let target = match tz {
        Some(tz) if !tz.is_none() => super::epoch::resolve_zone(tz)?,
        _ => super::slots::local_timezone(py)?,
    };
    if let Some(result) = _pydt_convert(value, &target, None, false, true, None)? {
        return Ok(result);
    }
    let local = super::slots::base_copy(
        &value.get_type(),
        value,
        Some(&super::slots::local_timezone(py)?),
    )?;
    _pydt_convert(local.cast()?, &target, None, false, true, None)?
        .ok_or_else(|| crate::error_context::value_error("local timezone has no usable UTC offset"))
}

fn replace_zone<'py>(
    value: &Bound<'py, PyAny>,
    zone: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = value.py();
    let kwargs = pyo3::types::PyDict::new(py);
    kwargs.set_item(intern!(py, "tzinfo"), zone)?;
    py.get_type::<PyDateTime>()
        .call_method(intern!(py, "replace"), (value,), Some(&kwargs))
}

fn strip<'py>(value: &Bound<'py, PyDateTime>) -> PyResult<Bound<'py, PyAny>> {
    if borrowed_timezone(value).is_none() {
        return Ok(value.clone().into_any());
    }
    replace_zone(value, value.py().None().bind(value.py()))
}

fn offset<'py>(value: &Bound<'py, PyDateTime>) -> PyResult<Bound<'py, PyAny>> {
    let py = value.py();
    let stored = borrowed_timezone(value);
    if stored.is_none() {
        return Ok(py.None().into_bound(py));
    }
    if crate::date_input::standard_fixed(&stored) || is_exact_zoneinfo(&stored) {
        return utc_offset(value);
    }
    // datetime validates both the return type and the range of a custom offset.
    py.get_type::<PyDateTime>()
        .call_method1(intern!(py, "utcoffset"), (value,))
        .map_err(crate::error_context::external)
}

pub(super) fn localize<'py>(
    value: &Bound<'py, PyDateTime>,
    tz: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    if tz.is_none() {
        return strip(value);
    }
    let zone = super::epoch::resolve_zone(tz)?;
    let py = value.py();
    if super::is_exact(value) && is_exact_zoneinfo(&zone) && borrowed_timezone(value).is_none() {
        let class = value.get_type();
        let defaults = super::state::registration(py)?;
        if class
            .getattr(intern!(py, "__new__"))?
            .is(defaults.default_new.bind(py))
            && class
                .getattr(intern!(py, "__init__"))?
                .is(defaults.datetime_init.bind(py))
        {
            return super::create::_pydt_copy_datetime(&class, value, Some(&zone), false);
        }
    }
    if !offset(value)?.is_none() {
        return Err(crate::error_context::value_error(
            "value is already timezone-aware; use tz_convert()",
        ));
    }
    normalize_local(replace_zone(value, &zone)?)
}

pub(super) fn convert<'py>(
    value: &Bound<'py, PyDateTime>,
    tz: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = value.py();
    let original = offset(value)?;
    if original.is_none() {
        return Err(crate::error_context::value_error(
            "value is timezone-naive; use tz_localize() first",
        ));
    }
    let zone = super::epoch::resolve_zone(tz)?;
    let utc;
    let target = if zone.is_none() {
        utc = PyTzInfo::utc(py)?;
        utc.as_any()
    } else {
        &zone
    };
    if let Some(result) =
        _pydt_convert(value, target, Some(&original), zone.is_none(), false, None)?
    {
        return Ok(result);
    }
    let result =
        super::slots::public(py)?.call_method1(intern!(py, "astimezone"), (value, target))?;
    if zone.is_none() {
        replace_zone(&result, &zone)
    } else {
        Ok(result)
    }
}

pub(super) fn switch<'py>(
    value: &Bound<'py, PyDateTime>,
    target: &Bound<'py, PyAny>,
    base: Option<&Bound<'py, PyAny>>,
    naive: Option<&Bound<'py, PyAny>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = value.py();
    let naive = match naive {
        None => false,
        Some(v) => crate::numeric::boolean(v)
            .map_err(|e| crate::error_context::argument(py, e, "Pydt.tz_switch", "naive", v))?,
    };
    if target.is_none() {
        return strip(value);
    }
    let resolver = super::state::REPLACE_TIMEZONE
        .get(py)
        .ok_or_else(|| crate::error_context::runtime("missing timezone resolver"))?
        .bind(py);
    let target = resolver.call1((target, "targ_tz"))?;
    let original = offset(value)?;
    let result = if original.is_none() {
        let base = resolver.call1((base, "base_tz"))?;
        if base.is_none() {
            return Err(crate::error_context::value_error(
                "a naive value requires base_tz before timezone conversion",
            ));
        }
        let localized = value.call_method1(intern!(py, "tz_localize"), (base,))?;
        super::slots::public(py)?.call_method1(intern!(py, "astimezone"), (localized, target))?
    } else if let Some(result) = _pydt_convert(value, &target, Some(&original), false, false, None)?
    {
        result
    } else {
        super::slots::public(py)?.call_method1(intern!(py, "astimezone"), (value, target))?
    };
    if naive {
        replace_zone(&result, py.None().bind(py))
    } else {
        Ok(result)
    }
}
