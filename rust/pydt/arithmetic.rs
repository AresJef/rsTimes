//! Duration, Delta and NumPy arithmetic and boundary counts.

use super::create::_pydt_from_calendar;
use super::epoch::{epoch_microseconds, from_us};
use super::fields::_pydt_carrier;
use super::fields::_pydt_stored_timezone;
use super::inputs::Integer;
use super::movement::{result, shifted_days};
use crate::boundary_count::{self, Bucket, TickBucket};
use crate::epoch::{Unit, offset_us};
use crate::host_zone::utc_offset;
use crate::interop::datetime_parts as parts;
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
pub(crate) fn _pydt_timedelta<'py>(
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
            if super::is_exact(value) && _pydt_stored_timezone(value).is_none() {
                let days = crate::calendar::ordinal(
                    i64::from(date.get_year()),
                    i64::from(date.get_month()),
                    i64::from(date.get_day()),
                ) - 719_163;
                return naive_difference(value, days * 86_400_000_000);
            }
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
            return crate::pydt_compare::_pydt_datetime_sub(
                value,
                parsed.bind(value.py()).cast::<PyDateTime>()?,
            );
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
    let (out, _) = crate::calendar::apply_datetime(&fields, parts(value), 1)
        .map_err(crate::error_context::overflow)?;
    result(value, out, true)
}

/// Adapt NumPy operands through the same checked native decoder as Delta/Parser.
pub(crate) fn _pydt_numpy<'py>(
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
    if super::is_exact(value) && _pydt_stored_timezone(value).is_none() {
        // Validate the original datetime range before subtracting in i64.
        super::epoch::checked_ordinal(us)?;
        return naive_difference(value, us);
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
    };
    crate::pydt_compare::_pydt_datetime_sub(value, &other)
}

/// Both operands are within years 1..9999, so the difference fits i64 us.
fn naive_difference<'py>(
    value: &Bound<'py, PyDateTime>,
    other: i64,
) -> PyResult<Bound<'py, PyAny>> {
    let us = epoch_microseconds(value, false)? - other;
    Ok(crate::interop::standard_timedelta(
        value.py(),
        i128::from(us.div_euclid(86_400_000_000)),
        us.rem_euclid(86_400_000_000) as u64,
    )?
    .into_any())
}

/// Apply the frozen boundary-count inclusive rule without datetime subtraction.
#[pyfunction]
pub(super) fn _pydt_diff(
    value: &Bound<'_, PyDateTime>,
    dtobj: &Bound<'_, PyAny>,
    unit: &Bound<'_, PyAny>,
    absolute: &Bound<'_, PyAny>,
    inclusive: &Bound<'_, PyAny>,
) -> PyResult<i64> {
    let py = dtobj.py();
    let parsed;
    let other = if super::is_exact(dtobj) || dtobj.is_exact_instance_of::<PyDateTime>() {
        dtobj
    } else {
        parsed = crate::parser::pydt_diff_input(py, dtobj)
            .map_err(|err| crate::error_context::argument(py, err, "Pydt.diff", "dtobj", dtobj))?;
        parsed.bind(py)
    };
    let absolute = crate::numeric::boolean(absolute).map_err(|err| {
        crate::error_context::argument(py, err, "Pydt.diff", "absolute", absolute)
    })?;
    // Delay PyO3 argument extraction until both earlier public checks have run.
    let other = other.cast::<PyDateTime>()?;
    let unit = unit
        .extract::<&str>()
        .map_err(|err| pyo3::impl_::extract_argument::argument_extraction_error(py, "unit", err))?;
    let inclusive = inclusive.extract::<&str>().map_err(|err| {
        pyo3::impl_::extract_argument::argument_extraction_error(py, "inclusive", err)
    })?;
    // A custom tzinfo can observe the type of its callback argument. Keep
    // the parser's builtin carrier for that case only.
    let carrier;
    let other = if super::is_exact(other)
        && !crate::host_zone::ordinary_zone(&_pydt_stored_timezone(other))
        && !crate::host_zone::is_exact_zoneinfo(&_pydt_stored_timezone(other))
    {
        carrier = _pydt_carrier(other)?;
        &carrier
    } else {
        other
    };
    let off1 = offset_us(&utc_offset(value)?)?;
    let off2 = offset_us(&utc_offset(other)?)?;
    if off1.is_some() != off2.is_some() {
        return Err(crate::error_context::type_error(
            "cannot mix naive and aware datetimes",
        ));
    }
    let bucket = Bucket::parse(unit)
        .ok()
        .filter(|_| unit != "ns")
        .ok_or_else(|| {
            crate::error_context::value_error("unit must be Y, Q, M, W, D, h, m, min, s, ms or us")
        })?;
    let plan = TickBucket::new(bucket, Unit::Microsecond);
    let count = |date: &Bound<'_, PyDateTime>, offset: Option<i64>| {
        if let (Bucket::Calendar(kind), None) = (bucket, offset) {
            Ok(boundary_count::month_index(
                kind,
                i128::from(date.get_year()),
                date.get_month(),
            ))
        } else {
            plan.index(epoch_microseconds(date, false)? - offset.unwrap_or(0))
                .map_err(crate::error_context::boundary_count_error)
        }
    };
    let left = count(value, off1)?;
    let right = count(other, off2)?;
    let adjustment = boundary_count::Inclusive::parse(inclusive)
        .map_err(crate::error_context::boundary_count_error)?
        .adjustment();
    boundary_count::finish(left, right, absolute, adjustment)
        .map_err(crate::error_context::boundary_count_error)
}
