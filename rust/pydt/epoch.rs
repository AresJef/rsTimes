//! Epoch and NumPy conversions and clock comparison.

use super::create::{allocate, build, call_datetime_fields, normalize_construct};
use super::fields::{_pydt_carrier, _pydt_stored_timezone};
use super::inputs::WideInteger;
use super::state::{CLASS, REPLACE_TIMEZONE};
use crate::epoch::offset_us;
use crate::host_zone::ZONEINFO;
use crate::host_zone::{utc_offset, wall_us};
use crate::interop::datetime_parts as parts;
use crate::parser::Truth;
use pyo3::prelude::*;
use pyo3::types::PyTimeAccess;
use pyo3::types::{PyByteArray, PyBytes, PyDateTime, PyInt, PyString, PyType, PyTzInfo};
use pyo3::{Borrowed, ffi};

/// Check the datetime year range before decoding or subtracting epoch ticks.
pub(super) fn checked_ordinal(us: i64) -> PyResult<i64> {
    let ordinal = us.div_euclid(86_400_000_000) + 719_163;
    if !(1..=3_652_059).contains(&ordinal) {
        return Err(crate::error_context::overflow(
            "result is outside years 1 through 9999",
        ));
    }
    Ok(ordinal)
}

pub(super) fn from_us(us: i64) -> PyResult<[i64; 7]> {
    crate::civil::microsecond_fields(checked_ordinal(us)?, us.rem_euclid(86_400_000_000))
        .map_err(crate::error_context::overflow)
}

fn resolve_zone<'py>(tz: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = tz.py();
    REPLACE_TIMEZONE
        .get(py)
        .ok_or_else(|| crate::error_context::value_error("Pydt not registered"))?
        .bind(py)
        .call1((tz,))
        .map_err(crate::error_context::external)
}

/// Construct once for immutable standard zones; dynamic zones retain replace callbacks.
fn factory_result<'py>(
    class: &Bound<'py, PyType>,
    fields: [i64; 7],
    tz: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = class.py();
    // Publicly reachable private entry points must never allocate a foreign
    // datetime subclass's native payload without its own constructor.
    if !CLASS.get(py).is_some_and(|base| class.is(base.bind(py))) {
        return normalize_construct(call_datetime_fields(
            class,
            fields.map(|n| PyInt::new(py, n).into_any()),
            tz,
            0,
        )?);
    }
    // These exact immutable classes are returned unchanged by the public
    // timezone adapter. Keep names, pytz and custom tzinfo on that adapter.
    // SAFETY: configure() initialized the datetime API; tz and its type are live.
    let direct = tz.is_none()
        || unsafe { ffi::Py_TYPE(tz.as_ptr()) == ffi::Py_TYPE(ffi::PyDateTime_TimeZone_UTC()) }
        || ZONEINFO
            .get(py)
            .is_some_and(|known| tz.get_type().is(known.bind(py)));
    let zone = if direct {
        tz.clone()
    } else {
        resolve_zone(tz)?
    };
    let fixed =
        unsafe { ffi::Py_TYPE(zone.as_ptr()) == ffi::Py_TYPE(ffi::PyDateTime_TimeZone_UTC()) };
    let regional = ZONEINFO
        .get(py)
        .is_some_and(|class| zone.get_type().is(class.bind(py)));
    if zone.is_none() || fixed || regional {
        return normalize_construct(allocate(class, fields, &zone, 0)?);
    }
    let naive = allocate(class, fields, py.None().bind(py), 0)?;
    replace_zone(&naive, &zone)
}

fn replace_zone<'py>(
    value: &Bound<'py, PyAny>,
    zone: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = value.py();
    let kwargs = pyo3::types::PyDict::new(py);
    kwargs.set_item("tzinfo", zone)?;
    value
        .call_method("replace", (), Some(&kwargs))
        .map_err(crate::error_context::external)
}

/// Build ordinary numeric factories directly; child classes keep the parser route.
#[pyfunction]
pub(super) fn _pydt_from_seconds<'py>(
    class: &Bound<'py, PyType>,
    value: &Bound<'py, PyAny>,
    tz: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = class.py();
    // Python's public adapter preserves the original numeric coercion policy.
    let numeric = unsafe {
        ffi::PyLong_Check(value.as_ptr()) != 0 || ffi::PyFloat_Check(value.as_ptr()) != 0
    };
    if !numeric {
        let parsed =
            crate::parser::objects::convert(py, value, Some(class.as_any()))?.into_bound(py);
        if tz.is_none() {
            return Ok(parsed);
        }
        return replace_zone(&parsed, &resolve_zone(tz)?);
    }
    let fields = (|| -> PyResult<_> {
        let micros = crate::parser::objects::numeric_microseconds(value)?;
        crate::parser::objects::microsecond_fields(micros)
    })()
    .map_err(|error| crate::parser::entry_error(py, "Pydt.fromseconds", "seconds", value, error))?;
    factory_result(class, fields, tz)
}

/// Create an epoch-wall-clock value without floating point or a Python timedelta.
#[pyfunction]
pub(super) fn _pydt_from_us<'py>(
    class: &Bound<'py, PyType>,
    us: WideInteger,
    tz: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    build(class, from_us(us.0)?, tz, 0)
}

/// Compute native epoch microseconds after the public bool conversion is complete.
pub(super) fn epoch_microseconds(value: &Bound<'_, PyDateTime>, utc: bool) -> PyResult<i64> {
    let mut us = wall_us(parts(value));
    if utc && let Some(offset) = offset_us(&utc_offset(value)?)? {
        us -= offset;
    }
    Ok(us)
}

/// Return exact epoch microseconds, consulting timezone callbacks only when requested.
#[pyfunction(signature=(value, utc=Truth(false)), text_signature="(value, utc=False)")]
pub(super) fn _pydt_to_us(value: &Bound<'_, PyDateTime>, utc: Truth) -> PyResult<i64> {
    epoch_microseconds(value, utc.0)
}

/// Compare with one clock reading, keeping ordinary timezone rules in native code.
/// Dynamic offsets are read once; queries never require their fromutc protocol.
#[pyfunction]
pub(super) fn _pydt_compare_now(
    value: &Bound<'_, PyDateTime>,
    clock: &Bound<'_, PyAny>,
    future: bool,
) -> PyResult<bool> {
    let py = value.py();
    let zone = _pydt_stored_timezone(value);
    let fixed = zone.is_none()
        // SAFETY: registration initialized the datetime API and its UTC singleton.
        || unsafe {
            ffi::Py_TYPE(zone.as_ptr()) == ffi::Py_TYPE((*ffi::PyDateTimeAPI()).TimeZone_UTC)
        };
    let region = ZONEINFO
        .get(py)
        .is_some_and(|class| zone.get_type().is(class.bind(py)));
    let order = if fixed || region {
        let current = clock
            .call1((&zone,))
            .map_err(crate::error_context::external)?;
        let current = current.cast::<PyDateTime>()?;
        if fixed || value.get_fold() == current.get_fold() {
            // For an existing ZoneInfo wall time, selecting the same occurrence
            // preserves wall ordering. Only opposite folds can reverse its sign.
            parts(value).cmp(&parts(current))
        } else {
            let wall = epoch_microseconds(value, false)?;
            let now_wall = epoch_microseconds(current, false)?;
            if (wall - now_wall).abs() > 172_800_000_000 {
                // Every legal UTC offset is inside +/-24h, so larger wall gaps
                // have the same sign without consuming either regional offset.
                wall.cmp(&now_wall)
            } else {
                let carrier = _pydt_carrier(value)?;
                let offset = offset_us(&utc_offset(&carrier)?)?.unwrap_or(0);
                let now_offset = offset_us(&utc_offset(current)?)?.unwrap_or(0);
                (wall - offset).cmp(&(now_wall - now_offset))
            }
        }
    } else {
        let offset = offset_us(&utc_offset(value)?)?;
        let current = match offset {
            Some(_) => {
                // SAFETY: the datetime API retains this immutable UTC singleton.
                let utc = unsafe { Borrowed::from_ptr(py, (*ffi::PyDateTimeAPI()).TimeZone_UTC) };
                clock.call1((utc,))
            }
            None => clock.call0(),
        }
        .map_err(crate::error_context::external)?;
        let current = current.cast::<PyDateTime>()?;
        let value_us = epoch_microseconds(value, false)? - offset.unwrap_or(0);
        value_us.cmp(&epoch_microseconds(current, false)?)
    };
    Ok(if future { order.is_gt() } else { order.is_lt() })
}

/// Return floating-point seconds without an intermediate Python integer.
#[pyfunction(signature=(value, utc=Truth(false)), text_signature="(value, utc=False)")]
pub(super) fn _pydt_to_seconds(value: &Bound<'_, PyDateTime>, utc: Truth) -> PyResult<f64> {
    epoch_microseconds(value, utc.0)
        .map(|us| crate::temporal_output::seconds_float(i128::from(us), 1_000_000))
}

/// Reuse NumPy's checked scalar decoder and Parser's established constructor shape.
#[pyfunction]
pub(super) fn _pydt_from_numpy<'py>(
    py: Python<'py>,
    class: &Bound<'py, PyAny>,
    value: &Bound<'py, PyAny>,
) -> PyResult<Py<PyAny>> {
    let Some(micros) = crate::numpy_scalar::datetime_microseconds(value).map_err(|error| {
        crate::parser::entry_error(py, "Pydt.fromdatetime64", "dt64", value, error)
    })?
    else {
        return Err(crate::error_context::type_error(format!(
            "Pydt.fromdatetime64(): dt64 must be numpy.datetime64; got {}",
            crate::error_context::preview(value)?
        )));
    };
    crate::parser::objects::from_microseconds(py, micros, Some(class)).map_err(|error| {
        crate::parser::entry_error(py, "Pydt.fromdatetime64", "dt64", value, error)
    })
}

/// Apply an explicit timezone without adding arguments to the ordinary NumPy entry.
#[pyfunction]
pub(super) fn _pydt_from_numpy_zoned<'py>(
    py: Python<'py>,
    class: &Bound<'py, PyType>,
    value: &Bound<'py, PyAny>,
    tz: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let Some(micros) = crate::numpy_scalar::datetime_microseconds(value).map_err(|error| {
        crate::parser::entry_error(py, "Pydt.fromdatetime64", "dt64", value, error)
    })?
    else {
        return Err(crate::error_context::type_error(format!(
            "Pydt.fromdatetime64(): dt64 must be numpy.datetime64; got {}",
            crate::error_context::preview(value)?
        )));
    };
    let fields = crate::parser::objects::microsecond_fields(micros).map_err(|error| {
        crate::parser::entry_error(py, "Pydt.fromdatetime64", "dt64", value, error)
    })?;
    factory_result(class, fields, tz)
}

fn checked_fields(us: i128) -> PyResult<[i64; 7]> {
    from_us(
        i64::try_from(us).map_err(|_| {
            crate::error_context::overflow("timestamp outside years 1 through 9999")
        })?,
    )
}

/// Finalize validated fields once. Only a subclass needs a builtin carrier.
fn instant_result<'py>(
    class: &Bound<'py, PyType>,
    fields: [i64; 7],
    zone: &Bound<'py, PyAny>,
    fold: bool,
) -> PyResult<Bound<'py, PyAny>> {
    let py = class.py();
    if CLASS.get(py).is_some_and(|base| class.is(base.bind(py))) {
        return allocate(class, fields, zone, i32::from(fold));
    }
    let [y, m, d, h, min, s, us] = fields;
    let tz = if zone.is_none() {
        None
    } else {
        Some(zone.cast::<PyTzInfo>()?)
    };
    let carrier = PyDateTime::new_with_fold(
        py, y as i32, m as u8, d as u8, h as u8, min as u8, s as u8, us as u32, tz, fold,
    )?;
    class
        .call_method1("fromdatetime", (carrier,))
        .map_err(crate::error_context::external)
}

#[pyfunction]
pub(super) fn _pydt_from_isoformat<'py>(
    class: &Bound<'py, PyType>,
    text: &Bound<'py, PyString>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = class.py();
    let view = crate::parser::text::TextView::new(text);
    let invalid = || {
        crate::error_context::value_error("invalid ISO date or time outside years 1 through 9999")
    };
    let parsed =
        rstimes_core::parser::iso_factory::read_native_with(&view, false).map_err(|_| invalid())?;
    let fields = checked_fields(parsed.nanos.div_euclid(1000)).map_err(|_| invalid())?;
    let zone = match parsed.offset {
        None => py.None(),
        Some(0) => PyTzInfo::utc(py)?.to_owned().into_any().unbind(),
        Some(us) => crate::epoch::zone_object(py, &crate::epoch::Zone::Offset(us))?,
    };
    instant_result(class, fields, zone.bind(py), false)
}

/// Preserve exact integer seconds and separate them from binary rounding.
enum ScalarSeconds {
    Integer(i128),
    Float(f64),
}

fn read_scalar_seconds(value: &Bound<'_, PyAny>) -> PyResult<ScalarSeconds> {
    let invalid =
        || crate::error_context::type_error("ts requires numeric seconds, excluding booleans");
    if crate::numeric::is_bool(value)
        || value.is_none()
        || value.is_instance_of::<PyString>()
        || value.is_instance_of::<PyBytes>()
        || value.is_instance_of::<PyByteArray>()
    {
        return Err(invalid());
    }
    let integer_seconds = |integer: &Bound<'_, PyAny>| {
        let py = integer.py();
        // PyO3's i128 extraction calls PyNumber_Index even for exact ints.
        // All supported timestamps fit i64 seconds (even their microseconds
        // must fit i64). Widen before scaling to preserve checked arithmetic.
        integer
            .extract::<i64>()
            .map(|seconds| ScalarSeconds::Integer(i128::from(seconds)))
            .map_err(|err| {
                if err.is_instance_of::<pyo3::exceptions::PyOverflowError>(py) {
                    crate::error_context::overflow("timestamp outside years 1 through 9999")
                } else {
                    err
                }
            })
    };
    if value.is_exact_instance_of::<PyInt>() {
        return integer_seconds(value);
    }
    if crate::py_ffi::has_index(value) {
        let py = value.py();
        // SAFETY: value is live while attached. PyNumber_Index returns an owned
        // integer or the original callback error, before any range conversion.
        let integer =
            unsafe { Bound::from_owned_ptr_or_err(py, ffi::PyNumber_Index(value.as_ptr())) }
                .map_err(crate::error_context::external)?;
        return integer_seconds(&integer);
    }
    if let Ok(number) = value.cast::<pyo3::types::PyFloat>() {
        return Ok(ScalarSeconds::Float(number.value()));
    }
    if !crate::py_ffi::has_float(value) {
        return Err(invalid());
    }
    value
        .extract::<f64>()
        .map(ScalarSeconds::Float)
        .map_err(crate::error_context::external)
}

fn timestamp_us(value: &Bound<'_, PyAny>) -> PyResult<i128> {
    use rstimes_core::precision::{FloatEpochError, float_seconds_rounded_us};
    let overflow = || crate::error_context::overflow("timestamp outside years 1 through 9999");
    match read_scalar_seconds(value)? {
        ScalarSeconds::Integer(seconds) => seconds.checked_mul(1_000_000).ok_or_else(overflow),
        ScalarSeconds::Float(seconds) => {
            float_seconds_rounded_us(seconds).map_err(|error| match error {
                FloatEpochError::NaN => {
                    crate::error_context::value_error("timestamp cannot be NaN")
                }
                FloatEpochError::Capacity => overflow(),
            })
        }
    }
}

#[pyfunction]
pub(super) fn _pydt_utcfromtimestamp<'py>(
    class: &Bound<'py, PyType>,
    value: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let fields = checked_fields(timestamp_us(value)?)?;
    instant_result(class, fields, PyTzInfo::utc(class.py())?.as_any(), false)
}

#[pyfunction]
pub(super) fn _pydt_fromtimestamp<'py>(
    class: &Bound<'py, PyType>,
    value: &Bound<'py, PyAny>,
    zone: &Bound<'py, PyAny>,
    local_timezone: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = class.py();
    let us = timestamp_us(value)?;
    let utc_fields = checked_fields(us)?;
    let utc = PyTzInfo::utc(py)?;
    // Resolving local time can publish a process-wide identity. Only a
    // validated UTC instant needs that choice.
    let local_zone;
    let target = if zone.is_none() {
        local_zone = local_timezone.call0()?;
        &local_zone
    } else {
        zone
    };
    if crate::date_input::standard_fixed(target) {
        let fields = if target.is(utc) {
            utc_fields
        } else {
            let offset =
                offset_us(&target.call_method1("utcoffset", (py.None(),))?)?.ok_or_else(|| {
                    crate::error_context::value_error("fixed timezone has no UTC offset")
                })?;
            checked_fields(us + i128::from(offset))?
        };
        return instant_result(class, fields, zone, false);
    }
    if crate::host_zone::is_exact_zoneinfo(target) {
        let carrier = crate::host_zone::wall_carrier(py, utc_fields, target)?;
        let local = target.call_method1("fromutc", (carrier,))?;
        let local = local.cast::<PyDateTime>()?;
        return instant_result(class, parts(local), zone, local.get_fold());
    }
    let carrier = crate::host_zone::wall_carrier(py, utc_fields, utc.as_any())?;
    super::timezone::_pydt_convert(&carrier, target, None, false, false, Some(class))?
        .ok_or_else(|| crate::error_context::type_error("invalid timestamp output class"))
}

#[pyfunction]
pub(super) fn _pydt_utcnow<'py>(class: &Bound<'py, PyType>) -> PyResult<Bound<'py, PyAny>> {
    let nanos = rstimes_core::zone::clock::system_nanos(std::time::SystemTime::now());
    instant_result(
        class,
        checked_fields(nanos.div_euclid(1000))?,
        PyTzInfo::utc(class.py())?.as_any(),
        false,
    )
}
