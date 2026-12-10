//! Calendar boundary, snap and rounding operations.

use super::calendar::_pydt_calendar;
use super::create::build_selected;
use super::epoch::from_us;
use super::existing_wall;
use super::fields::{_pydt_stored_timezone, parts};
use super::inputs::Integer;
use super::movement::{calendar_target, result, shifted_days};
use super::state::ZONEINFO;
use super::timezone::{
    builtin_with_fold, gap_edges, ordinary_zone, regional_offsets, roundtrip, standard_region,
    utc_offset, wall_carrier, wall_us,
};
use crate::calendar::dst;
use crate::epoch::offset_us;
use pyo3::exceptions::PyOverflowError;
use pyo3::ffi;
use pyo3::prelude::*;
use pyo3::types::PyDateAccess;
use pyo3::types::PyTimeAccess;
use pyo3::types::{PyDateTime, PyTzInfo};
use rstimes_core::parser::rules::boundary_names;

/// Select the first/last existing instant inside the requested native period.
fn optional_period_target(
    value: &Bound<'_, PyDateTime>,
    fields: [i64; 7],
    lower: i64,
    upper: i64,
    end: bool,
    clock_cycle: bool,
) -> PyResult<Option<([i64; 7], i32)>> {
    let zone = _pydt_stored_timezone(value);
    if ordinary_zone(&zone) {
        return Ok(Some((fields, i32::from(value.get_fold()))));
    }
    let carrier = wall_carrier(value.py(), fields, &zone)?;
    if let Some((before, after)) = regional_offsets(&carrier, &zone)? {
        if after <= before {
            let fold = if after < before && clock_cycle {
                let original = offset_us(&utc_offset(value)?)?;
                i32::from(original == Some(after) || original != Some(before) && end)
            } else {
                i32::from(end && after < before)
            };
            if !standard_region(&zone)? {
                let probe = wall_carrier(value.py(), fields, &zone)?;
                let selected = if fold == 0 {
                    probe
                } else {
                    builtin_with_fold(&probe, true)?
                };
                if let Some(back) = roundtrip(&selected, &zone)?
                    && parts(back.cast::<PyDateTime>()?) != fields
                {
                    return Err(crate::error_context::value_error(
                        "custom timezone cannot confirm the requested period boundary",
                    ));
                }
            }
            return Ok(Some((fields, fold)));
        }
        let (last, first) = gap_edges(wall_us(fields), after - before, &zone)?;
        let target = if end { last } else { first };
        if target < lower || target > upper {
            return Ok(None);
        }
        return Ok(Some((from_us(target)?, 0)));
    }
    // A timezone without an offset is timezone-naive by Python's own protocol.
    Ok(Some((fields, i32::from(value.get_fold()))))
}

fn period_target(
    value: &Bound<'_, PyDateTime>,
    fields: [i64; 7],
    lower: i64,
    upper: i64,
    end: bool,
    clock_cycle: bool,
) -> PyResult<([i64; 7], i32)> {
    optional_period_target(value, fields, lower, upper, end, clock_cycle)?.ok_or_else(|| {
        crate::error_context::value_error("the requested period has no existing local time")
    })
}

/// Enforce rounding direction after local-time selection, retaining aligned results.
fn rounded_target(
    value: &Bound<'_, PyDateTime>,
    fields: [i64; 7],
    factor: i64,
    mode: u8,
) -> PyResult<([i64; 7], i32)> {
    let zone = _pydt_stored_timezone(value);
    if ordinary_zone(&zone) {
        return Ok((fields, i32::from(value.get_fold())));
    }
    let carrier = wall_carrier(value.py(), fields, &zone)?;
    let Some((before, after)) = regional_offsets(&carrier, &zone)? else {
        return Ok((fields, i32::from(value.get_fold())));
    };
    let original = wall_us(parts(value)) - offset_us(&utc_offset(value)?)?.unwrap_or(0);
    let wall = wall_us(fields);
    if after <= before {
        let choices = [(before, 0), (after, 1)];
        let mut best = None;
        for (offset, fold) in choices {
            if !ZONEINFO
                .get(value.py())
                .is_some_and(|class| zone.get_type().is(class.bind(value.py())))
            {
                let selected = if fold == 0 {
                    carrier.clone()
                } else {
                    builtin_with_fold(&carrier, true)?
                };
                if let Some(back) = roundtrip(&selected, &zone)?
                    && parts(back.cast::<PyDateTime>()?) != fields
                {
                    continue;
                }
            }
            dst::consider(
                &mut best,
                (i128::from(wall - offset), fold),
                i128::from(original),
                mode,
                dst::Tie::Earlier,
            );
        }
        return best.map(|(_, fold)| (fields, fold)).ok_or_else(|| {
            crate::error_context::value_error(
                "no rounded local occurrence preserves the requested direction",
            )
        });
    }
    let (last, first) = gap_edges(wall, after - before, &zone)?;
    let [lower, upper] = dst::gap_grid(i128::from(last), i128::from(first), i128::from(factor));
    let mut best = None;
    for (wall, offset) in [(lower, before), (upper, after)] {
        dst::consider(
            &mut best,
            (wall - i128::from(offset), wall),
            i128::from(original),
            mode,
            dst::Tie::Later,
        );
    }
    let (_, wall) = best.ok_or_else(|| {
        crate::error_context::value_error(
            "no valid rounded boundary preserves the requested direction",
        )
    })?;
    let wall =
        i64::try_from(wall).map_err(|_| crate::error_context::overflow("rounded date overflow"))?;
    if !existing_wall(wall, &zone)? {
        return Err(crate::error_context::value_error(
            "timezone cannot confirm a valid rounded boundary",
        ));
    }
    Ok((from_us(wall)?, 0))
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
        "W" => days = if end { 6 } else { 0 } - _pydt_calendar(value, 12)?,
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
                days = i64::from(weekday) - _pydt_calendar(value, 12)?;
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
                fields,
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
        fields,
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
        "Y" => (0, 0, -1),
        "Q" => (1, 0, -1),
        "M" => (2, 0, -1),
        "W" => (3, 0, -1),
        "D" => (4, 0, -1),
        "h" => (5, 0, -1),
        "m" | "min" => (6, 0, -1),
        "s" => (7, 0, -1),
        "ms" => (8, 0, -1),
        "us" | "ns" => (9, 0, -1),
        _ => {
            let (month, weekday) = boundary_names(unit);
            if month >= 1 {
                (10, month, weekday)
            } else if clock && weekday >= 0 {
                (11, month, weekday)
            } else {
                return Err(crate::error_context::value_error(
                    "unknown or empty period, month or weekday name",
                ));
            }
        }
    };
    if !clock && (4..=9).contains(&kind) {
        return Err(crate::error_context::value_error(
            "first/last queries require a calendar period or month name",
        ));
    }
    if clock && kind == 9 {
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
            8 => return Ok(us % 1000 == if end { 999 } else { 0 }),
            7 => us == if end { 999_999 } else { 0 },
            6 => {
                us == if end { 999_999 } else { 0 }
                    && value.get_second() == if end { 59 } else { 0 }
            }
            5 => {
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
        if (4..=7).contains(&kind) {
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
    kind: i32,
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
        0 => {
            value.get_month() == if end { 12 } else { 1 }
                && value.get_day() == if end { 31 } else { 1 }
        }
        1 => (value.get_month() - 1) % 3 == if end { 2 } else { 0 } && month_edge(),
        2 => month_edge(),
        3 => weekday() == if end { 6 } else { 0 },
        10 => i32::from(value.get_month()) == named_month && month_edge(),
        11 => weekday() == i64::from(named_weekday),
        _ => false,
    }
}

/// Regional boundary probes keep their arrays and callback frame off ordinary queries.
#[inline(never)]
fn regional_is_boundary(
    value: &Bound<'_, PyDateTime>,
    unit: &str,
    end: bool,
    kind: i32,
    named_month: i32,
    named_weekday: i32,
) -> PyResult<bool> {
    if kind == 11 && _pydt_calendar(value, 12)? != i64::from(named_weekday)
        || kind == 10 && i32::from(value.get_month()) != named_month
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
    let selected = if end { last } else { first };
    let Some((fields, fold)) = optional_period_target(
        value,
        selected,
        wall_us(first),
        wall_us(last),
        end,
        (5..=8).contains(&kind),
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

/// Calendar-aligned starts; month names repeat annually, weekday names weekly.
#[derive(Clone, Copy)]
struct SnapPeriod {
    months: i64,
    step: i64,
    width_months: i64,
    width: i64,
}

fn shift_snap(start: i64, period: SnapPeriod, direction: i64) -> PyResult<i64> {
    if period.months != 0 {
        let [year, month, _] =
            crate::calendar::from_ordinal(start.div_euclid(86_400_000_000) + 719_163)
                .map_err(crate::error_context::overflow)?;
        let absolute = year * 12 + month - 1 + direction * period.months;
        Ok(
            (crate::calendar::ordinal(absolute.div_euclid(12), absolute.rem_euclid(12) + 1, 1)
                - 719_163)
                * 86_400_000_000,
        )
    } else {
        start
            .checked_add(direction * period.step)
            .ok_or_else(|| crate::error_context::overflow("period arithmetic overflow"))
    }
}

fn snap_period_end(start: i64, period: SnapPeriod) -> PyResult<i64> {
    if period.width_months != 0 {
        shift_snap(
            start,
            SnapPeriod {
                months: period.width_months,
                ..period
            },
            1,
        )
        .map(|end| end - 1)
    } else {
        Ok(start + period.width - 1)
    }
}

/// Find the adjacent existing start, skipping a wholly missing aligned period.
fn snap_candidate(
    value: &Bound<'_, PyDateTime>,
    mut start: i64,
    period: SnapPeriod,
    later: bool,
) -> PyResult<([i64; 7], i32)> {
    for _ in 0..4 {
        let fields = from_us(start)?;
        if let Some(result) = optional_period_target(
            value,
            fields,
            start,
            snap_period_end(start, period)?,
            false,
            false,
        )? {
            return Ok(result);
        }
        if period.months != 0 {
            start = shift_snap(start, period, if later { 1 } else { -1 })?;
        } else {
            let zone = _pydt_stored_timezone(value);
            let carrier = wall_carrier(value.py(), fields, &zone)?;
            let (before, after) = regional_offsets(&carrier, &zone)?.ok_or_else(|| {
                crate::error_context::value_error(
                    "timezone cannot confirm an existing adjacent period",
                )
            })?;
            let (last, first) = gap_edges(start, after - before, &zone)?;
            let edge = if later { first } else { last };
            let slots = (edge - start).div_euclid(period.step);
            let mut next = start + slots * period.step;
            // Keep the period containing the first existing instant. Its
            // beginning may be clipped by the gap, but is still a valid start.
            if next == start {
                next = shift_snap(start, period, if later { 1 } else { -1 })?;
            }
            start = next;
        }
    }
    Err(crate::error_context::value_error(
        "timezone cannot confirm adjacent existing periods",
    ))
}

/// Snap to an adjacent valid calendar start; an equal distance selects the later one.
#[pyfunction(signature=(value,unit="s"))]
pub(super) fn _pydt_snap<'py>(
    value: &Bound<'py, PyDateTime>,
    unit: &str,
) -> PyResult<Bound<'py, PyAny>> {
    if matches!(unit, "us" | "ns") {
        return Ok(value.clone().into_any());
    }
    let fields = parts(value);
    let wall = wall_us(fields);
    let day = 86_400_000_000;
    let mut period = SnapPeriod {
        months: 0,
        step: 0,
        width_months: 0,
        width: 0,
    };
    let lower = match unit {
        "Y" | "Q" | "M" => {
            let months = match unit {
                "Y" => 12,
                "Q" => 3,
                _ => 1,
            };
            period.months = months;
            period.width_months = months;
            let month = (fields[1] - 1) / months * months + 1;
            wall_us([fields[0], month, 1, 0, 0, 0, 0])
        }
        "W" => {
            period.step = 7 * day;
            period.width = 7 * day;
            (wall.div_euclid(day)
                - (crate::calendar::ordinal(fields[0], fields[1], fields[2]) - 1).rem_euclid(7))
                * day
        }
        "D" | "h" | "m" | "min" | "s" | "ms" => {
            let step = match unit {
                "D" => day,
                "h" => 3_600_000_000,
                "m" | "min" => 60_000_000,
                "s" => 1_000_000,
                _ => 1000,
            };
            period.step = step;
            period.width = step;
            wall.div_euclid(step) * step
        }
        _ => {
            let (month, weekday) = boundary_names(unit);
            if month >= 1 {
                period.months = 12;
                period.width_months = 1;
                let mut start = wall_us([fields[0], i64::from(month), 1, 0, 0, 0, 0]);
                if start > wall {
                    start = shift_snap(start, period, -1)?;
                }
                start
            } else if weekday >= 0 {
                period.step = 7 * day;
                period.width = day;
                let current =
                    (crate::calendar::ordinal(fields[0], fields[1], fields[2]) - 1).rem_euclid(7);
                let mut start = wall.div_euclid(day) * day + (i64::from(weekday) - current) * day;
                if start > wall {
                    start -= 7 * day;
                }
                start
            } else {
                return Err(crate::error_context::value_error(
                    "unit must be Y, Q, M, W, D, h, m, min, s, ms, us, or a stored month/weekday name",
                ));
            }
        }
    };
    let zone = _pydt_stored_timezone(value);
    if lower == wall && ordinary_zone(&zone) {
        return Ok(value.clone().into_any());
    }
    let upper = shift_snap(lower, period, 1)?;
    if ordinary_zone(&zone) {
        let chosen = if wall - lower < upper - wall {
            lower
        } else {
            upper
        };
        return build_selected(
            &value.get_type(),
            from_us(chosen)?,
            &zone,
            i32::from(value.get_fold()),
        );
    }
    // Outside the target range, a far endpoint cannot win even with a full offset change.
    if upper > 253_402_300_799_999_999 && wall - lower + 2 * day < upper - wall {
        let (fields, fold) = snap_candidate(value, lower, period, false)?;
        return build_selected(&value.get_type(), fields, &zone, fold);
    }
    if lower < -62_135_596_800_000_000 && upper - wall + 2 * day < wall - lower {
        let (fields, fold) = snap_candidate(value, upper, period, true)?;
        return build_selected(&value.get_type(), fields, &zone, fold);
    }
    let left = snap_candidate(value, lower, period, false)?;
    let right = snap_candidate(value, upper, period, true)?;
    let source_offset = offset_us(&utc_offset(value)?)?.unwrap_or(0);
    let source = wall - source_offset;
    let instant = |candidate: ([i64; 7], i32)| -> PyResult<i64> {
        let carrier = PyDateTime::new_with_fold(
            value.py(),
            candidate.0[0] as i32,
            candidate.0[1] as u8,
            candidate.0[2] as u8,
            candidate.0[3] as u8,
            candidate.0[4] as u8,
            candidate.0[5] as u8,
            candidate.0[6] as u32,
            Some(zone.cast::<PyTzInfo>()?),
            candidate.1 != 0,
        )?;
        Ok(wall_us(candidate.0) - offset_us(&utc_offset(&carrier)?)?.unwrap_or(0))
    };
    let mut chosen = left;
    let mut selected_instant = 0;
    let mut distance = i64::MAX;
    // A repeated clock boundary has two real occurrences. Calendar periods
    // still use their first existing start, as the boundary operations do.
    let clock_period = period.months == 0 && period.step > 0 && period.step < day;
    let mut candidates = vec![left, right];
    let mut raw_starts = vec![lower, upper];
    let mut expanded = false;
    let mut next = 0;
    while next < candidates.len() {
        let candidate = candidates[next];
        next += 1;
        let offsets = if clock_period {
            let carrier = wall_carrier(value.py(), candidate.0, &zone)?;
            regional_offsets(&carrier, &zone)?
        } else {
            None
        };
        let repeated = offsets.is_some_and(|(a, b)| b < a);
        if repeated && !expanded {
            expanded = true;
            let (before, after) = offsets
                .ok_or_else(|| crate::error_context::value_error("missing repeated offsets"))?;
            // Project the source instant into each offset regime, then include
            // its adjacent grid boundaries. One neighbour on either side
            // covers the clipped edge of the other regime at a backward jump.
            // The candidate count is fixed; no per-second or historical scan.
            for offset in [before, after] {
                let projected = wall + offset - source_offset;
                let aligned = projected.div_euclid(period.step) * period.step;
                for raw in [aligned - period.step, aligned, aligned + period.step] {
                    if !raw_starts.contains(&raw)
                        && (-62_135_596_800_000_000..=253_402_300_799_999_999).contains(&raw)
                    {
                        raw_starts.push(raw);
                        candidates.push(snap_candidate(value, raw, period, raw >= wall)?);
                    }
                }
            }
        }
        for fold in 0..=i32::from(repeated) {
            let candidate = (candidate.0, if repeated { fold } else { candidate.1 });
            let at = instant(candidate)?;
            let delta = (source - at).abs();
            if delta < distance || delta == distance && at > selected_instant {
                chosen = candidate;
                selected_instant = at;
                distance = delta;
            }
        }
    }
    if chosen.0 == fields && distance == 0 {
        return Ok(value.clone().into_any());
    }
    build_selected(&value.get_type(), chosen.0, &zone, chosen.1)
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
        0 => {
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
        1 => {
            if r != 0 {
                q += 1;
            }
        }
        2 => {}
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
    let (fields, fold) = rounded_target(value, fields, factor, mode)?;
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
