//! Calendar boundary, snap and rounding operations.

use super::calendar::_pydt_calendar;
use super::create::build_selected;
use super::epoch::from_us;
use super::fields::{_pydt_stored_timezone, parts};
use super::inputs::Integer;
use super::movement::{calendar_target, result, shifted_days};
use super::timezone::{builtin_with_fold, ordinary_zone, utc_offset, wall_us};
use crate::epoch::offset_us;
use crate::host_zone::HostRegion;
use crate::opcodes as op;
use pyo3::exceptions::PyOverflowError;
use pyo3::ffi;
use pyo3::prelude::*;
use pyo3::types::PyDateAccess;
use pyo3::types::PyDateTime;
use pyo3::types::PyTimeAccess;
use rstimes_core::parser::rules::boundary_names;
use rstimes_core::period::{Period, Snap};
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
    lower: i64,
    upper: i64,
    end: bool,
    clock_cycle: bool,
) -> PyResult<Option<([i64; 7], i32)>> {
    let zone = _pydt_stored_timezone(value);
    let region = HostRegion::scalar(&zone);
    let bounds = (i128::from(lower) * 1000, (i128::from(upper) + 1) * 1000);
    let source_offset =
        || Ok(offset_us(&utc_offset(value)?)?.map(|offset| i128::from(offset) * 1000));
    regional::boundary(bounds, end, clock_cycle, source_offset, &region, 1000)?
        .map(|result| local_fields(result, &region, value, false))
        .transpose()
}

fn period_target(
    value: &Bound<'_, PyDateTime>,
    lower: i64,
    upper: i64,
    end: bool,
    clock_cycle: bool,
) -> PyResult<([i64; 7], i32)> {
    optional_period_target(value, lower, upper, end, clock_cycle)?.ok_or_else(|| {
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
    unit: &str,
    end: bool,
    clock: bool,
) -> PyResult<[i64; 7]> {
    let mut f = parts(value);
    let mut days = 0;
    match unit {
        "Y" => {
            f[1] = if end { 12 } else { 1 };
            f[2] = if end { 31 } else { 1 };
        }
        "Q" => {
            f[1] = (f[1] - 1) / 3 * 3 + if end { 3 } else { 1 };
            f[2] = if end {
                crate::calendar::days_in_month(f[0], f[1])
            } else {
                1
            };
        }
        "M" => {
            f[2] = if end {
                crate::calendar::days_in_month(f[0], f[1])
            } else {
                1
            }
        }
        "W" => days = if end { 6 } else { 0 } - _pydt_calendar(value, op::QUERY_WEEKDAY)?,
        "D" | "h" | "m" | "min" | "s" | "ms" | "us" | "ns" if clock => {}
        _ => {
            let (month, weekday_name) = boundary_names(unit);
            if month >= 1 {
                f[1] = i64::from(month);
                f[2] = if end {
                    crate::calendar::days_in_month(f[0], f[1])
                } else {
                    1
                };
            } else if clock {
                let weekday = weekday_name;
                if weekday < 0 {
                    return Err(crate::error_context::value_error(
                        "unknown period, month or weekday name",
                    ));
                }
                days = i64::from(weekday) - _pydt_calendar(value, op::QUERY_WEEKDAY)?;
            } else {
                return Err(crate::error_context::value_error(
                    "unknown period or month name",
                ));
            }
        }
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
        let first = match unit {
            "h" => 4,
            "m" | "min" => 5,
            "s" | "ms" => 6,
            "us" | "ns" => 7,
            _ => 3,
        };
        let last = [23, 59, 59, 999999];
        for index in first..7 {
            f[index] = if end { last[index - 3] } else { 0 };
        }
        if unit == "ms" {
            f[6] = (parts(value)[6] / 1000) * 1000 + if end { 999 } else { 0 };
        }
    }
    Ok(f)
}

/// Build the same native period definition used by the boundary predicates.
#[pyfunction]
pub(super) fn _pydt_boundary<'py>(
    value: &Bound<'py, PyDateTime>,
    unit: &str,
    end: bool,
    clock: bool,
) -> PyResult<Bound<'py, PyAny>> {
    if clock && matches!(unit, "us" | "ns") {
        return Ok(value.clone().into_any());
    }
    let fields = boundary_fields(value, unit, end, clock)?;
    if !clock {
        let zone = _pydt_stored_timezone(value);
        if ordinary_zone(&zone) {
            return result(value, fields, false);
        }
        let (mut selected, mut fold) = calendar_target::<false>(value, fields, &zone)?;
        if selected[..3] != fields[..3] {
            let start = wall_us([fields[0], fields[1], fields[2], 0, 0, 0, 0]);
            (selected, fold) = period_target(
                value,
                start,
                start + 86_400_000_000 - 1,
                selected[..3] > fields[..3],
                false,
            )?;
        }
        if selected == parts(value) && fold == i32::from(value.get_fold()) {
            return Ok(value.clone().into_any());
        }
        return build_selected(&value.get_type(), selected, &zone, fold);
    }
    let zone = _pydt_stored_timezone(value);
    if ordinary_zone(&zone) {
        return result(value, fields, false);
    }
    let start = boundary_fields(value, unit, false, true)?;
    let finish = boundary_fields(value, unit, true, true)?;
    let (fields, fold) = period_target(
        value,
        wall_us(start),
        wall_us(finish),
        end,
        matches!(unit, "h" | "m" | "min" | "s" | "ms"),
    )?;
    if fields == parts(value) && fold == i32::from(value.get_fold()) {
        return Ok(value.clone().into_any());
    }
    build_selected(&value.get_type(), fields, &zone, fold)
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum BoundaryKind {
    Year,
    Quarter,
    Month,
    Week,
    Day,
    Hour,
    Minute,
    Second,
    Millisecond,
    Exact,
    NamedMonth,
    NamedWeekday,
}

/// Inspect native fields directly; regional boundaries additionally confirm validity.
#[pyfunction]
pub(super) fn _pydt_is_boundary(
    value: &Bound<'_, PyDateTime>,
    unit: &str,
    end: bool,
    clock: bool,
) -> PyResult<bool> {
    // Classify once. The same compact kind drives validation, clock precision
    // and the final calendar predicate; names are looked up only on this miss.
    let (kind, named_month, named_weekday) = match unit {
        "Y" => (BoundaryKind::Year, 0, -1),
        "Q" => (BoundaryKind::Quarter, 0, -1),
        "M" => (BoundaryKind::Month, 0, -1),
        "W" => (BoundaryKind::Week, 0, -1),
        "D" => (BoundaryKind::Day, 0, -1),
        "h" => (BoundaryKind::Hour, 0, -1),
        "m" | "min" => (BoundaryKind::Minute, 0, -1),
        "s" => (BoundaryKind::Second, 0, -1),
        "ms" => (BoundaryKind::Millisecond, 0, -1),
        "us" | "ns" => (BoundaryKind::Exact, 0, -1),
        _ => {
            let (month, weekday) = boundary_names(unit);
            if month >= 1 {
                (BoundaryKind::NamedMonth, month, weekday)
            } else if clock && weekday >= 0 {
                (BoundaryKind::NamedWeekday, month, weekday)
            } else {
                return Err(crate::error_context::value_error(
                    "unknown or empty period, month or weekday name",
                ));
            }
        }
    };
    if !clock
        && matches!(
            kind,
            BoundaryKind::Day
                | BoundaryKind::Hour
                | BoundaryKind::Minute
                | BoundaryKind::Second
                | BoundaryKind::Millisecond
                | BoundaryKind::Exact
        )
    {
        return Err(crate::error_context::value_error(
            "first/last queries require a calendar period or month name",
        ));
    }
    if clock && kind == BoundaryKind::Exact {
        return Ok(true);
    }
    if clock {
        // SAFETY: the checked live datetime retains this timezone pointer.
        let timezone = unsafe { ffi::PyDateTime_DATE_GET_TZINFO(value.as_ptr()) };
        if timezone != unsafe { ffi::Py_None() } {
            let zone = _pydt_stored_timezone(value);
            if !ordinary_zone(&zone) {
                return regional_is_boundary(value, unit, end, kind, named_month, named_weekday);
            }
        }
        let us = value.get_microsecond();
        let matches = match kind {
            BoundaryKind::Millisecond => return Ok(us % 1000 == if end { 999 } else { 0 }),
            BoundaryKind::Second => us == if end { 999_999 } else { 0 },
            BoundaryKind::Minute => {
                us == if end { 999_999 } else { 0 }
                    && value.get_second() == if end { 59 } else { 0 }
            }
            BoundaryKind::Hour => {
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
        if matches!(
            kind,
            BoundaryKind::Day | BoundaryKind::Hour | BoundaryKind::Minute | BoundaryKind::Second
        ) {
            return Ok(true);
        }
    }
    Ok(calendar_boundary_matches(
        value,
        kind,
        named_month,
        named_weekday,
        end,
    ))
}

/// Inspect only the calendar fields needed by the already validated period.
#[inline(always)]
fn calendar_boundary_matches(
    value: &Bound<'_, PyDateTime>,
    kind: BoundaryKind,
    named_month: i32,
    named_weekday: i32,
    end: bool,
) -> bool {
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
        BoundaryKind::Year => {
            value.get_month() == if end { 12 } else { 1 }
                && value.get_day() == if end { 31 } else { 1 }
        }
        BoundaryKind::Quarter => {
            (value.get_month() - 1) % 3 == if end { 2 } else { 0 } && month_edge()
        }
        BoundaryKind::Month => month_edge(),
        BoundaryKind::Week => weekday() == if end { 6 } else { 0 },
        BoundaryKind::NamedMonth => i32::from(value.get_month()) == named_month && month_edge(),
        BoundaryKind::NamedWeekday => weekday() == i64::from(named_weekday),
        _ => false,
    }
}

/// Regional boundary probes keep their arrays and callback frame off ordinary queries.
#[inline(never)]
fn regional_is_boundary(
    value: &Bound<'_, PyDateTime>,
    unit: &str,
    end: bool,
    kind: BoundaryKind,
    named_month: i32,
    named_weekday: i32,
) -> PyResult<bool> {
    if kind == BoundaryKind::NamedWeekday
        && _pydt_calendar(value, op::QUERY_WEEKDAY)? != i64::from(named_weekday)
        || kind == BoundaryKind::NamedMonth && i32::from(value.get_month()) != named_month
    {
        return Ok(false);
    }
    // These native calendar helpers have no user callbacks. A boundary beyond
    // datetime's range cannot equal the checked current value; it is a nonmatch.
    let boundary = |end| -> PyResult<Option<[i64; 7]>> {
        match boundary_fields(value, unit, end, true) {
            Ok(fields) => Ok(Some(fields)),
            Err(error) if error.is_instance_of::<PyOverflowError>(value.py()) => Ok(None),
            Err(error) => Err(error),
        }
    };
    let (Some(first), Some(last)) = (boundary(false)?, boundary(true)?) else {
        return Ok(false);
    };
    let Some((fields, fold)) = optional_period_target(
        value,
        wall_us(first),
        wall_us(last),
        end,
        matches!(
            kind,
            BoundaryKind::Hour
                | BoundaryKind::Minute
                | BoundaryKind::Second
                | BoundaryKind::Millisecond
        ),
    )?
    else {
        return Ok(false);
    };
    if parts(value) != fields {
        return Ok(false);
    }
    if fields == first && first == last || fold == i32::from(value.get_fold()) {
        return Ok(true);
    }
    // An unused fold flag is not a different instant. Only compare offsets
    // after the actual boundary fields match and the fold flags differ.
    let zone = _pydt_stored_timezone(value);
    let candidate = builtin_with_fold(value, fold != 0)?;
    Ok(offset_us(&utc_offset(value)?)? == offset_us(&utc_offset(&candidate)?)? && !zone.is_none())
}

/// Choose a shared Snap boundary and allocate a single scalar datetime.
#[pyfunction(signature=(value,unit="s"))]
pub(super) fn _pydt_snap<'py>(
    value: &Bound<'py, PyDateTime>,
    unit: &str,
) -> PyResult<Bound<'py, PyAny>> {
    if matches!(unit, "us" | "ns") {
        return Ok(value.clone().into_any());
    }
    let period = Period::parse(unit, true).map_err(crate::error_context::period_error)?;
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
    unit: &str,
    mode: u8,
) -> PyResult<Bound<'py, PyAny>> {
    let factor = match unit {
        "D" => 86_400_000_000,
        "h" => 3_600_000_000,
        "m" | "min" => 60_000_000,
        "s" => 1_000_000,
        "ms" => 1000,
        "us" | "ns" => 1,
        _ => {
            return Err(crate::error_context::value_error(
                "freq must be D, h, m, min, s, ms, us or ns",
            ));
        }
    };
    let clock = i64::from(value.get_hour()) * 3_600_000_000
        + i64::from(value.get_minute()) * 60_000_000
        + i64::from(value.get_second()) * 1_000_000
        + i64::from(value.get_microsecond());
    let mut q = clock / factor;
    let r = clock % factor;
    match mode {
        op::ROUNDING_NEAREST => {
            // Every sub-day factor occurs an even number of times per day.
            // Only a noon tie needs the epoch day's parity, including pre-1970.
            let odd = r * 2 == factor
                && if factor == 86_400_000_000 {
                    (crate::calendar::ordinal(
                        i64::from(value.get_year()),
                        i64::from(value.get_month()),
                        i64::from(value.get_day()),
                    ) - 719_163)
                        % 2
                        != 0
                } else {
                    q % 2 != 0
                };
            if r * 2 > factor || odd {
                q += 1;
            }
        }
        op::ROUNDING_CEIL => {
            if r != 0 {
                q += 1;
            }
        }
        op::ROUNDING_FLOOR => {}
        _ => return Err(crate::error_context::value_error("invalid rounding mode")),
    }
    if r == 0 {
        return Ok(value.clone().into_any());
    }
    let mut fields = parts(value);
    let mut rounded = q * factor;
    if rounded == 86_400_000_000 {
        let date = shifted_days(
            [fields[0], fields[1], fields[2]],
            1,
            "Pydt rounding is outside years 1 through 9999",
        )?;
        fields[..3].copy_from_slice(&date);
        rounded = 0;
    }
    fields[3] = rounded / 3_600_000_000;
    fields[4] = rounded / 60_000_000 % 60;
    fields[5] = rounded / 1_000_000 % 60;
    fields[6] = rounded % 1_000_000;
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
