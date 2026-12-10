//! Duration, Delta and NumPy arithmetic and boundary counts.

use super::create::_pydt_from_calendar;
use super::epoch::{epoch_microseconds, from_us};
use super::fields::{_pydt_carrier, parts};
use super::inputs::Integer;
use super::movement::{result, shifted_days};
use super::state::SUB;
use super::timezone::utc_offset;
use crate::epoch::offset_us;
use pyo3::prelude::*;
use pyo3::types::PyDateAccess;
use pyo3::types::PyDeltaAccess;
use pyo3::types::{PyDate, PyDateTime, PyDelta};

/// Add a checked duration to wall-clock fields before one local-time repair.
fn duration_result<'py>(value: &Bound<'py, PyDateTime>, us: i128) -> PyResult<Bound<'py, PyAny>> {
    if us == 0 {
        return Ok(value.clone().into_any());
    }
    let mut fields = parts(value);
    let clock =
        fields[3] * 3_600_000_000 + fields[4] * 60_000_000 + fields[5] * 1_000_000 + fields[6];
    let total = i128::from(clock) + us;
    let clock = if (0..86_400_000_000).contains(&total) {
        total as i64
    } else {
        // Any valid date displacement is under 3652059 days, far inside i64
        // microseconds. Wider values cannot produce a year in 1..=9999.
        let total = i64::try_from(total).map_err(|_| {
            crate::error_context::overflow("Pydt arithmetic result is outside years 1 through 9999")
        })?;
        let days = total.div_euclid(86_400_000_000);
        let date = shifted_days(
            [fields[0], fields[1], fields[2]],
            days,
            "Pydt arithmetic result is outside years 1 through 9999",
        )?;
        fields[..3].copy_from_slice(&date);
        total.rem_euclid(86_400_000_000)
    };
    fields[3] = clock / 3_600_000_000;
    fields[4] = clock / 60_000_000 % 60;
    fields[5] = clock / 1_000_000 % 60;
    fields[6] = clock % 1_000_000;
    result(value, fields, true)
}

/// Read timedelta's native fields, preserving the input datetime's fold.
#[pyfunction]
pub(super) fn _pydt_timedelta<'py>(
    value: &Bound<'py, PyDateTime>,
    duration: &Bound<'py, PyDelta>,
    subtract: bool,
) -> PyResult<Bound<'py, PyAny>> {
    let mut us = i128::from(duration.get_days()) * 86_400_000_000
        + i128::from(duration.get_seconds()) * 1_000_000
        + i128::from(duration.get_microseconds());
    // pandas' coarse out-of-bounds durations have a zero builtin carrier.
    // Preserve the ordinary native read; only that ambiguous carrier needs ticks.
    if us == 0
        && !duration.is_exact_instance_of::<PyDelta>()
        && let Some(nanos) = crate::interop::duration_nanoseconds(duration.as_any())?
    {
        us = nanos.div_euclid(1000);
    }
    duration_result(value, if subtract { -us } else { us })
}

/// Dispatch public Pydt arithmetic by real types in the existing native call.
///
/// # Errors
/// Preserves arithmetic and callback errors; unsupported operands negotiate via
/// NotImplemented instead of trusting an object's displayed __class__.
#[pyfunction]
pub(super) fn _pydt_binary<'py>(
    value: &Bound<'py, PyDateTime>,
    operand: &Bound<'py, PyAny>,
    subtract: bool,
) -> PyResult<Bound<'py, PyAny>> {
    if subtract && let Ok(other) = operand.cast::<PyDateTime>() {
        return crate::pydt_compare::_pydt_datetime_sub(value, other);
    }
    if let Ok(duration) = operand.cast::<PyDelta>() {
        return _pydt_timedelta(value, duration, subtract);
    }
    if crate::interop::is_relativedelta(operand)? {
        let carrier = _pydt_carrier(value)?;
        let answer = operand
            .call_method1(if subtract { "__rsub__" } else { "__radd__" }, (carrier,))
            .map_err(crate::error_context::external)?;
        return if let Ok(date) = answer.cast::<PyDateTime>() {
            _pydt_from_calendar(value, date)
        } else {
            Ok(answer)
        };
    }
    if subtract {
        if let Ok(date) = operand.cast::<PyDate>() {
            let date = PyDateTime::new(
                value.py(),
                date.get_year(),
                date.get_month(),
                date.get_day(),
                0,
                0,
                0,
                0,
                None,
            )?;
            return crate::pydt_compare::_pydt_datetime_sub(value, &date);
        }
        if operand.cast::<pyo3::types::PyString>().is_ok() {
            let Some(parsed) = crate::parser::arithmetic_date(operand)? else {
                return Ok(value.py().NotImplemented().into_bound(value.py()));
            };
            let py = value.py();
            let parsed = parsed.bind(py);
            // This remains datetime's standard string-subtraction result rule.
            let standard = SUB.get(py).ok_or_else(|| {
                crate::error_context::runtime("datetime subtraction is unavailable")
            })?;
            return standard
                .bind(py)
                .call1((value, parsed))
                .map_err(crate::error_context::external);
        }
    }
    _pydt_numpy(value, operand, subtract)
}

/// Normalize relative integers before sharing Delta's checked calendar algorithm.
#[pyfunction]
#[expect(
    clippy::too_many_arguments,
    reason = "Mirrors the existing calendar-duration interface"
)]
pub(super) fn _pydt_add<'py>(
    value: &Bound<'py, PyDateTime>,
    subtract: bool,
    years: Integer,
    quarters: Integer,
    months: Integer,
    weeks: Integer,
    days: Integer,
    hours: Integer,
    minutes: Integer,
    seconds: Integer,
    milliseconds: Integer,
    microseconds: Integer,
) -> PyResult<Bound<'py, PyAny>> {
    let sign = if subtract { -1_i64 } else { 1 };
    // Each original input fits signed32. These scaled sums therefore fit i64,
    // including the negation of i32::MIN. Normalize before calendar::apply,
    // whose compact clock/month fields are not an arbitrary-duration interface.
    let months = (years.0 * 12 + quarters.0 * 3 + months.0) * sign;
    let clock = ((hours.0 * 60 + minutes.0) * 60 + seconds.0) * 1_000_000
        + milliseconds.0 * 1000
        + microseconds.0;
    if months == 0 {
        let total = i128::from(weeks.0 * 7 + days.0) * 86_400_000_000 + i128::from(clock);
        return duration_result(value, total * i128::from(sign));
    }
    let clock = clock * sign;
    let days = (weeks.0 * 7 + days.0) * sign + clock.div_euclid(86_400_000_000);
    let clock = clock.rem_euclid(86_400_000_000);
    let fields = crate::delta::value::DeltaValue::from_totals(
        i128::from(months),
        i128::from(days) * crate::delta::value::NS_PER_DAY + i128::from(clock) * 1000,
        crate::delta::value::AbsoluteFields::EMPTY,
    )
    .map_err(|_| crate::error_context::overflow("calendar duration overflow"))?;
    let (out, _) = crate::calendar::apply(&fields, parts(value), 1, true)
        .map_err(crate::error_context::overflow)?;
    result(value, out, true)
}

/// Adapt NumPy operands through the same checked native decoder as Delta/Parser.
#[pyfunction]
pub(super) fn _pydt_numpy<'py>(
    value: &Bound<'py, PyDateTime>,
    operand: &Bound<'py, PyAny>,
    subtract: bool,
) -> PyResult<Bound<'py, PyAny>> {
    let py = value.py();
    let Some((us, date)) = crate::numpy_scalar::microseconds(operand, true)? else {
        return Ok(py.NotImplemented().into_bound(py));
    };
    if date && !subtract {
        return Ok(py.NotImplemented().into_bound(py));
    }
    if !date {
        return duration_result(
            value,
            if subtract {
                -i128::from(us)
            } else {
                i128::from(us)
            },
        );
    }
    let other = {
        let f = from_us(us)?;
        PyDateTime::new(
            py,
            f[0] as i32,
            f[1] as u8,
            f[2] as u8,
            f[3] as u8,
            f[4] as u8,
            f[5] as u8,
            f[6] as u32,
            None,
        )?
        .into_any()
    };
    let method = SUB
        .get(py)
        .ok_or_else(|| crate::error_context::runtime("datetime arithmetic unavailable"))?;
    method
        .bind(py)
        .call1((value, other))
        .map_err(crate::error_context::external)
}

/// Count a unit's calendar buckets, using integer UTC adjustment for aware values.
fn bucket(value: &Bound<'_, PyDateTime>, unit: &str, us: i64, aware: bool) -> PyResult<i64> {
    match unit {
        "Y" | "Q" | "M" => {
            let f = if aware {
                crate::parser::objects::wide_microsecond_fields(i128::from(us))?
            } else {
                parts(value)
            };
            let year = f[0] - 1970;
            Ok(match unit {
                "Y" => year,
                "Q" => year * 4 + (f[1] - 1) / 3,
                _ => year * 12 + f[1] - 1,
            })
        }
        "W" => Ok((us.div_euclid(86_400_000_000) + 3).div_euclid(7)),
        "D" => Ok(us.div_euclid(86_400_000_000)),
        "h" => Ok(us.div_euclid(3_600_000_000)),
        "m" | "min" => Ok(us.div_euclid(60_000_000)),
        "s" => Ok(us.div_euclid(1_000_000)),
        "ms" => Ok(us.div_euclid(1000)),
        "us" => Ok(us),
        _ => Err(crate::error_context::value_error(
            "unit must be Y, Q, M, W, D, h, m, min, s, ms or us",
        )),
    }
}

/// Apply the frozen boundary-count inclusive rule without datetime subtraction.
#[pyfunction]
pub(super) fn _pydt_diff(
    value: &Bound<'_, PyDateTime>,
    other: &Bound<'_, PyDateTime>,
    unit: &str,
    absolute: bool,
    inclusive: &str,
) -> PyResult<i64> {
    let off1 = offset_us(&utc_offset(value)?)?;
    let off2 = offset_us(&utc_offset(other)?)?;
    if off1.is_some() != off2.is_some() {
        return Err(crate::error_context::type_error(
            "cannot mix naive and aware datetimes",
        ));
    }
    let (a, b) = if off1.is_none() && matches!(unit, "Y" | "Q" | "M") {
        // Calendar buckets consume only year/month for naive inputs.
        (0, 0)
    } else {
        (
            epoch_microseconds(value, false)? - off1.unwrap_or(0),
            epoch_microseconds(other, false)? - off2.unwrap_or(0),
        )
    };
    let difference =
        bucket(value, unit, a, off1.is_some())? - bucket(other, unit, b, off2.is_some())?;
    let adjustment = match inclusive {
        "one" => 0,
        "both" => 1,
        "neither" => -1,
        _ => {
            return Err(crate::error_context::value_error(
                "inclusive must be one, both or neither",
            ));
        }
    };
    Ok(if absolute {
        difference.abs() + adjustment
    } else if difference < 0 {
        difference - adjustment
    } else {
        difference + adjustment
    })
}
