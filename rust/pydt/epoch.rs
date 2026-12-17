//! Epoch and NumPy conversions and clock comparison.

use super::create::{allocate, build, call_datetime_fields, normalize_construct};
use super::fields::{_pydt_carrier, _pydt_stored_timezone, parts};
use super::inputs::WideInteger;
use super::state::{CLASS, REPLACE_TIMEZONE, ZONEINFO};
use super::timezone::{utc_offset, wall_us};
use crate::epoch::offset_us;
use crate::parser::Truth;
use pyo3::prelude::*;
use pyo3::types::PyTimeAccess;
use pyo3::types::{PyDateTime, PyInt, PyType};
use pyo3::{Borrowed, ffi};

/// Split epoch microseconds into calendar fields using the shared ordinal decoder.
pub(super) fn from_us(us: i64) -> PyResult<[i64; 7]> {
    let ordinal = us.div_euclid(86_400_000_000) + 719_163;
    if !(1..=3_652_059).contains(&ordinal) {
        return Err(crate::error_context::overflow(
            "result is outside years 1 through 9999",
        ));
    }
    let [y, m, d] =
        crate::calendar::from_ordinal(ordinal).map_err(crate::error_context::overflow)?;
    let t = us.rem_euclid(86_400_000_000);
    Ok([
        y,
        m,
        d,
        t / 3_600_000_000,
        t / 60_000_000 % 60,
        t / 1_000_000 % 60,
        t % 1_000_000,
    ])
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
