//! Calendar boundary, snap and rounding operations.

use super::calendar::_pydt_calendar;
use super::create::build_selected;
use super::epoch::from_us;
use super::fields::{_pydt_stored_timezone, parts};
use super::inputs::Integer;
use super::movement::{calendar_target, result, shifted_days};
use super::timezone::{builtin_with_fold, ordinary_zone, utc_offset, wall_us};
use crate::epoch::offset_us;
use crate::error_context::{argument_text, period_error};
use crate::host_zone::HostRegion;
use crate::opcodes as op;
use pyo3::ffi;
use pyo3::prelude::*;
use pyo3::types::PyDateAccess;
use pyo3::types::PyDateTime;
use pyo3::types::PyString;
use pyo3::types::PyTimeAccess;
use rstimes_core::period::{Period, Snap, round_up};
use rstimes_core::zone::regional::{self, SnapCache};

fn scalar_fields(wall: i128) -> PyResult<[i64; 7]> {
    let us = i64::try_from(wall.div_euclid(1000))
        .map_err(|_| crate::error_context::overflow("result is outside years 1 through 9999"))?;
    from_us(us)
}

fn local_fields(
    result: regional::Resolved,
    region: &HostRegion<'_, '_>,
    value: &Bound<'_, PyDateTime>,
    is_naive: bool,
) -> PyResult<([i64; 7], i32)> {
    let fold = if is_naive {
        i32::from(value.get_fold())
    } else {
        region
            .selected_fold(result.wall, result.instant)?
            .unwrap_or_else(|| i32::from(value.get_fold()))
    };
    Ok((scalar_fields(result.wall)?, fold))
}

/// Select the first or last existing instant on datetime's microsecond lattice.
fn optional_period_target(
    value: &Bound<'_, PyDateTime>,
    bounds: (i128, i128),
    end: bool,
    clock_cycle: bool,
) -> PyResult<Option<([i64; 7], i32)>> {
    let zone = _pydt_stored_timezone(value);
    let region = HostRegion::scalar(&zone);

    let source_offset =
        || Ok(offset_us(&utc_offset(value)?)?.map(|offset| i128::from(offset) * 1000));
    regional::boundary(bounds, end, clock_cycle, source_offset, &region, 1000)?
        .map(|result| local_fields(result, &region, value, false))
        .transpose()
}

fn period_target(
    value: &Bound<'_, PyDateTime>,
    bounds: (i128, i128),
    end: bool,
    clock_cycle: bool,
) -> PyResult<([i64; 7], i32)> {
    optional_period_target(value, bounds, end, clock_cycle)?.ok_or_else(|| {
        crate::error_context::value_error("the requested period has no existing local time")
    })
}

fn rounded_target(
    value: &Bound<'_, PyDateTime>,
    fields: [i64; 7],
    factor: i64,
    mode: u8,
    zone: &Bound<'_, PyAny>,
) -> PyResult<([i64; 7], i32)> {
    let source_wall = wall_us(parts(value));
    let offset = offset_us(&utc_offset(value)?)?;
    let source = i128::from(source_wall - offset.unwrap_or(0)) * 1000;
    let region = HostRegion::scalar(zone);
    let selected = regional::rounded(
        i128::from(wall_us(fields)) * 1000,
        source,
        i128::from(factor) * 1000,
        mode,
        &region,
    )?;
    local_fields(selected, &region, value, offset.is_none())
}

/// Compute a period boundary and optionally its clock boundary without chained calls.
fn boundary_fields<'py>(
    value: &Bound<'py, PyDateTime>,
    period: Period,
    end: bool,
    clock: bool,
) -> PyResult<[i64; 7]> {
    let mut f = parts(value);
    let mut days = 0;
    match period {
        Period::Year => {
            f[1] = if end { 12 } else { 1 };
            f[2] = if end { 31 } else { 1 };
        }
        Period::Quarter => {
            f[1] = (f[1] - 1) / 3 * 3 + if end { 3 } else { 1 };
            f[2] = if end {
                crate::calendar::days_in_month(f[0], f[1])
            } else {
                1
            };
        }
        Period::Month => {
            f[2] = if end {
                crate::calendar::days_in_month(f[0], f[1])
            } else {
                1
            }
        }
        Period::Week => days = if end { 6 } else { 0 } - _pydt_calendar(value, op::QUERY_WEEKDAY)?,
        Period::Day | Period::Tick(_) => {}
        Period::NamedMonth(month) => {
            f[1] = month;
            f[2] = if end {
                crate::calendar::days_in_month(f[0], month)
            } else {
                1
            };
        }
        Period::NamedWeekday(weekday) => days = weekday - _pydt_calendar(value, op::QUERY_WEEKDAY)?,
    }
    if days != 0 {
        let date = shifted_days(
            [f[0], f[1], f[2]],
            days,
            "Pydt boundary outside years 1..9999",
        )?;
        f[..3].copy_from_slice(&date);
    }
    if clock {
        let first = match period {
            Period::Tick(3_600_000_000_000) => 4,
            Period::Tick(60_000_000_000) => 5,
            Period::Tick(1_000_000_000) => 6,
            Period::Tick(_) => 7,
            _ => 3,
        };
        let last = [23, 59, 59, 999999];
        for index in first..7 {
            f[index] = if end { last[index - 3] } else { 0 };
        }
        if matches!(period, Period::Tick(1_000_000)) {
            f[6] = (f[6] / 1000) * 1000 + if end { 999 } else { 0 };
        }
    }
    Ok(f)
}

/// Build the same native period definition used by the boundary predicates.
#[pyfunction]
pub(super) fn _pydt_boundary<'py>(
    value: &Bound<'py, PyDateTime>,
    unit: &Bound<'_, PyString>,
    end: bool,
    clock: bool,
) -> PyResult<Bound<'py, PyAny>> {
    let period = Period::parse(argument_text(unit, "unit")?, clock).map_err(period_error)?;
    if matches!(period, Period::Tick(1 | 1000)) {
        return Ok(value.clone().into_any());
    }
    let zone = _pydt_stored_timezone(value);
    if !clock {
        let fields = boundary_fields(value, period, end, false)?;
        if ordinary_zone(&zone) {
            return result(value, fields, false);
        }
        let (mut selected, mut fold) = calendar_target::<false>(value, fields, &zone)?;
        if selected[..3] != fields[..3] {
            let start = i128::from(wall_us([fields[0], fields[1], fields[2], 0, 0, 0, 0])) * 1000;
            (selected, fold) = period_target(
                value,
                (start, start + 86_400_000_000_000),
                selected[..3] > fields[..3],
                false,
            )?;
        }
        if selected == parts(value) && fold == i32::from(value.get_fold()) {
            return Ok(value.clone().into_any());
        }
        return build_selected(&value.get_type(), selected, &zone, fold);
    }
    if ordinary_zone(&zone) {
        return result(value, boundary_fields(value, period, end, true)?, false);
    }
    let bounds = scalar_bounds(value, period, end)?
        .ok_or_else(|| crate::error_context::overflow("Pydt boundary outside years 1..9999"))?;
    let (fields, fold) = period_target(value, bounds, end, period.clock())?;
    if fields == parts(value) && fold == i32::from(value.get_fold()) {
        return Ok(value.clone().into_any());
    }
    build_selected(&value.get_type(), fields, &zone, fold)
}

/// Only the selected edge must fit datetime. The opposite edge of a week
/// containing 9999-12-27 may be in year 10000.
fn scalar_bounds(
    value: &Bound<'_, PyDateTime>,
    period: Period,
    end: bool,
) -> PyResult<Option<(i128, i128)>> {
    let bounds = period
        .bounds(i128::from(wall_us(parts(value))) * 1000)
        .map_err(period_error)?;
    let edge = if end { bounds.1 - 1 } else { bounds.0 };
    let ordinal = edge.div_euclid(86_400_000_000_000) + 719_163;
    Ok((1..=3_652_059).contains(&ordinal).then_some(bounds))
}

/// Inspect native fields directly; regional boundaries additionally confirm validity.
#[pyfunction]
pub(super) fn _pydt_is_boundary(
    value: &Bound<'_, PyDateTime>,
    unit: &Bound<'_, PyString>,
    end: bool,
    clock: bool,
) -> PyResult<bool> {
    let kind = Period::parse(argument_text(unit, "unit")?, clock).map_err(period_error)?;
    if matches!(kind, Period::Tick(1 | 1000)) {
        return Ok(true);
    }
    if clock {
        // SAFETY: the checked live datetime retains this timezone pointer.
        let timezone = unsafe { ffi::PyDateTime_DATE_GET_TZINFO(value.as_ptr()) };
        if timezone != unsafe { ffi::Py_None() } {
            let zone = _pydt_stored_timezone(value);
            if !ordinary_zone(&zone) {
                return regional_is_boundary(value, end, kind);
            }
        }
        let us = value.get_microsecond();
        let matches = match kind {
            Period::Tick(1_000_000) => return Ok(us % 1000 == if end { 999 } else { 0 }),
            Period::Tick(1_000_000_000) => us == if end { 999_999 } else { 0 },
            Period::Tick(60_000_000_000) => {
                us == if end { 999_999 } else { 0 }
                    && value.get_second() == if end { 59 } else { 0 }
            }
            Period::Tick(3_600_000_000_000) => {
                us == if end { 999_999 } else { 0 }
                    && value.get_second() == if end { 59 } else { 0 }
                    && value.get_minute() == if end { 59 } else { 0 }
            }
            _ => {
                us == if end { 999_999 } else { 0 }
                    && value.get_second() == if end { 59 } else { 0 }
                    && value.get_minute() == if end { 59 } else { 0 }
                    && value.get_hour() == if end { 23 } else { 0 }
            }
        };
        if !matches {
            return Ok(false);
        }
        if matches!(kind, Period::Day | Period::Tick(_)) {
            return Ok(true);
        }
    }
    Ok(calendar_boundary_matches(value, kind, end))
}

/// Inspect only the calendar fields needed by the already validated period.
#[inline(always)]
fn calendar_boundary_matches(value: &Bound<'_, PyDateTime>, kind: Period, end: bool) -> bool {
    let month_edge = || {
        i64::from(value.get_day())
            == if end {
                crate::calendar::days_in_month(
                    i64::from(value.get_year()),
                    i64::from(value.get_month()),
                )
            } else {
                1
            }
    };
    let weekday = || {
        (crate::calendar::ordinal(
            i64::from(value.get_year()),
            i64::from(value.get_month()),
            i64::from(value.get_day()),
        ) - 1)
            .rem_euclid(7)
    };
    match kind {
        Period::Year => {
            value.get_month() == if end { 12 } else { 1 }
                && value.get_day() == if end { 31 } else { 1 }
        }
        Period::Quarter => (value.get_month() - 1) % 3 == if end { 2 } else { 0 } && month_edge(),
        Period::Month => month_edge(),
        Period::Week => weekday() == if end { 6 } else { 0 },
        Period::NamedMonth(month) => i64::from(value.get_month()) == month && month_edge(),
        Period::NamedWeekday(day) => weekday() == day,
        _ => false,
    }
}

/// Regional boundary probes keep their arrays and callback frame off ordinary queries.
#[inline(never)]
fn regional_is_boundary(value: &Bound<'_, PyDateTime>, end: bool, kind: Period) -> PyResult<bool> {
    if matches!(kind, Period::NamedWeekday(day) if _pydt_calendar(value, op::QUERY_WEEKDAY)? != day)
        || matches!(kind, Period::NamedMonth(month) if i64::from(value.get_month()) != month)
    {
        return Ok(false);
    }
    let Some(bounds) = scalar_bounds(value, kind, end)? else {
        return Ok(false);
    };
    let Some((fields, fold)) = optional_period_target(value, bounds, end, kind.clock())? else {
        return Ok(false);
    };
    if parts(value) != fields {
        return Ok(false);
    }
    if fold == i32::from(value.get_fold()) {
        return Ok(true);
    }
    // An unused fold flag is not a different instant. Only compare offsets
    // after the actual boundary fields match and the fold flags differ.
    let zone = _pydt_stored_timezone(value);
    let candidate = builtin_with_fold(value, fold != 0)?;
    Ok(offset_us(&utc_offset(value)?)? == offset_us(&utc_offset(&candidate)?)? && !zone.is_none())
}

fn snap_unit<'a>(value: &'a Bound<'_, PyAny>) -> PyResult<&'a str> {
    argument_text(value.cast::<PyString>()?, "unit")
}

/// Choose a shared Snap boundary and allocate a single scalar datetime.
#[pyfunction(signature=(value,unit="s"))]
pub(super) fn _pydt_snap<'py>(
    value: &Bound<'py, PyDateTime>,
    #[pyo3(from_py_with = snap_unit)] unit: &str,
) -> PyResult<Bound<'py, PyAny>> {
    let period = Period::parse(unit, true).map_err(period_error)?;
    if matches!(period, Period::Tick(1 | 1000)) {
        return Ok(value.clone().into_any());
    }
    let spec = Snap::new(period);
    let wall_us = wall_us(parts(value));
    let wall = i128::from(wall_us) * 1000;
    let zone = _pydt_stored_timezone(value);
    let (fields, fold) = if ordinary_zone(&zone) {
        let instant = if let Some(grid) = spec
            .grid(0, 1000)
            .map_err(crate::error_context::period_error)?
        {
            grid.nearest(wall_us) * 1000
        } else {
            regional::fixed_snap(spec, wall, wall, 0, 1000)
                .map_err(crate::error_context::period_error)?
        };
        if instant == wall {
            return Ok(value.clone().into_any());
        }
        (scalar_fields(instant)?, i32::from(value.get_fold()))
    } else {
        let offset = offset_us(&utc_offset(value)?)?;
        let source = wall - i128::from(offset.unwrap_or(0)) * 1000;
        let region = HostRegion::scalar(&zone);
        let selected = regional::snap(
            spec,
            wall,
            source,
            &region,
            1000,
            &mut SnapCache::new(false),
        )?;
        if selected.instant == source {
            return Ok(value.clone().into_any());
        }
        local_fields(selected, &region, value, offset.is_none())?
    };
    build_selected(&value.get_type(), fields, &zone, fold)
}

/// Round wall-clock epoch microseconds with integer half-to-even arithmetic.
#[pyfunction]
pub(super) fn _pydt_round<'py>(
    value: &Bound<'py, PyDateTime>,
    unit: &Bound<'_, PyString>,
    mode: u8,
) -> PyResult<Bound<'py, PyAny>> {
    let freq = argument_text(unit, "freq")?;
    if mode > op::ROUNDING_FLOOR {
        return Err(crate::error_context::value_error("invalid rounding mode"));
    }
    // Read only the suffix that can change. Every parent clock field
    // contains an even number of child units, so ties need one field only.
    let us = i64::from(value.get_microsecond());
    let minute_us = || i64::from(value.get_second()) * 1_000_000 + us;
    let hour_us = || i64::from(value.get_minute()) * 60_000_000 + minute_us();
    let (factor, remainder) = match Period::parse(freq, true) {
        Ok(Period::Day) => (
            86_400_000_000,
            i64::from(value.get_hour()) * 3_600_000_000 + hour_us(),
        ),
        Ok(Period::Tick(3_600_000_000_000)) => (3_600_000_000, hour_us()),
        Ok(Period::Tick(60_000_000_000)) => (60_000_000, minute_us()),
        Ok(Period::Tick(1_000_000_000)) => (1_000_000, us),
        Ok(Period::Tick(1_000_000)) => (1000, us % 1000),
        Ok(Period::Tick(1 | 1000)) => return Ok(value.clone().into_any()),
        _ => {
            return Err(crate::error_context::value_error(
                "freq must be D, h, m, min, s, ms, us or ns",
            ));
        }
    };
    if remainder == 0 {
        return Ok(value.clone().into_any());
    }
    let mut fields = parts(value);
    let up = round_up(remainder as u128, factor as u128, mode, || {
        let quotient = match factor {
            1000 => us / 1000,
            1_000_000 => fields[5],
            60_000_000 => fields[4],
            3_600_000_000 => fields[3],
            _ => crate::calendar::ordinal(fields[0], fields[1], fields[2]) - 719_163,
        };
        quotient & 1 != 0
    });
    fields[6] += if up { factor - remainder } else { -remainder };
    // Carry or borrow only when rounding leaves the current second.
    if !(0..1_000_000).contains(&fields[6]) {
        let seconds =
            fields[3] * 3600 + fields[4] * 60 + fields[5] + fields[6].div_euclid(1_000_000);
        fields[6] = fields[6].rem_euclid(1_000_000);
        if seconds == 86_400 {
            let date = shifted_days(
                [fields[0], fields[1], fields[2]],
                1,
                "Pydt rounding is outside years 1 through 9999",
            )?;
            fields[..3].copy_from_slice(&date);
        }
        fields[3] = seconds / 3600 % 24;
        fields[4] = seconds / 60 % 60;
        fields[5] = seconds % 60;
    }
    let zone = _pydt_stored_timezone(value);
    if ordinary_zone(&zone) {
        return build_selected(
            &value.get_type(),
            fields,
            &zone,
            i32::from(value.get_fold()),
        );
    }
    let (fields, fold) = rounded_target(value, fields, factor, mode, &zone)?;
    build_selected(&value.get_type(), fields, &zone, fold)
}

/// Trim fractional second digits directly, retaining date/timezone/fold.
#[pyfunction]
pub(super) fn _pydt_fsp<'py>(
    value: &Bound<'py, PyDateTime>,
    precision: Integer,
) -> PyResult<Bound<'py, PyAny>> {
    let precision = precision.0;
    if precision < 0 {
        return Err(crate::error_context::value_error(
            "precision must be nonnegative",
        ));
    }
    if precision >= 6 {
        return Ok(value.clone().into_any());
    }
    let mut f = parts(value);
    let factor = 10_i64.pow((6 - precision) as u32);
    f[6] = f[6] / factor * factor;
    result(value, f, false)
}
