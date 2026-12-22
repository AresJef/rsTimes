//! Calendar target selection and field movement.

use super::create::build_selected;
use super::epoch::from_us;
use super::fields::parts;
use super::inputs::{FieldIndex, Integer};
use super::state::CLASS;
use crate::date_transform::{self, FIELDS, QUARTER_MONTH, Role, WEEKDAY};
use crate::epoch::offset_us;
use crate::host_zone::borrowed_timezone;
use crate::host_zone::{HostRegion, ordinary_zone, utc_offset, wall_us};
use pyo3::prelude::*;
use pyo3::types::PyTimeAccess;
use pyo3::types::{PyDateAccess, PyDateTime};
use rstimes_core::zone::regional;

/// Build an exact Pydt through datetime's C API; child classes keep construction hooks.
pub(super) fn result<'py>(
    value: &Bound<'py, PyDateTime>,
    fields: [i64; 7],
    local: bool,
) -> PyResult<Bound<'py, PyAny>> {
    result_from_fields::<false>(value, parts(value), fields, local)
}

pub(super) fn result_from_fields<'py, const SELECTION: bool>(
    value: &Bound<'py, PyDateTime>,
    source: [i64; 7],
    fields: [i64; 7],
    local: bool,
) -> PyResult<Bound<'py, PyAny>> {
    if !(1..=9999).contains(&fields[0]) {
        return Err(crate::error_context::overflow(
            "result is outside years 1 through 9999",
        ));
    }
    if source == fields {
        return Ok(value.clone().into_any());
    }
    let class = value.get_type();
    let tz = borrowed_timezone(value);
    let (fields, fold) = if local && !ordinary_zone(&tz) {
        regional_target::<SELECTION>(value, source, fields, &tz)?
    } else {
        (fields, i32::from(value.get_fold()))
    };
    build_selected(&class, fields, &tz, fold)
}

/// Prepare Pydt calendar results while retaining Delta's public subtype call.
pub(crate) fn delta_calendar_fields(
    value: &Bound<'_, PyDateTime>,
    fields: [i64; 7],
) -> PyResult<Option<([i64; 7], i32)>> {
    let Some(base) = CLASS.get(value.py()) else {
        return Ok(None);
    };
    if !value.get_type().is_subclass(base.bind(value.py()))? {
        return Ok(None);
    }
    if !(1..=9999).contains(&fields[0]) {
        return Ok(None);
    }
    let zone = borrowed_timezone(value);
    calendar_target::<false>(value, fields, &zone).map(Some)
}

pub(super) fn calendar_target<const RETAIN_DAY: bool>(
    original: &Bound<'_, PyDateTime>,
    fields: [i64; 7],
    tz: &Bound<'_, PyAny>,
) -> PyResult<([i64; 7], i32)> {
    if ordinary_zone(tz) {
        return Ok((fields, i32::from(original.get_fold())));
    }
    regional_target::<RETAIN_DAY>(original, parts(original), fields, tz)
}

pub(super) fn regional_target<const RETAIN_DAY: bool>(
    original: &Bound<'_, PyDateTime>,
    source: [i64; 7],
    fields: [i64; 7],
    tz: &Bound<'_, PyAny>,
) -> PyResult<([i64; 7], i32)> {
    let wall = i128::from(wall_us(fields)) * 1000;
    let source_wall = i128::from(wall_us(source)) * 1000;
    let region = HostRegion::<true>::new_scalar(tz);
    let (local, instant) =
        regional::automatic_local::<RETAIN_DAY, _>(wall, source_wall, &region, || {
            Ok(offset_us(&utc_offset(original)?)?.map(|offset| i128::from(offset) * 1000))
        })?;
    let selected = if local == wall {
        fields
    } else {
        from_us(
            i64::try_from(local.div_euclid(1000))
                .map_err(|_| crate::error_context::overflow("Pydt local adjustment overflow"))?,
        )?
    };
    Ok((selected, region.selected_fold(local, instant)?.unwrap_or(0)))
}

/// Keep short date movements on fields without adding work to ordinal-validated shifts.
#[inline(always)]
pub(super) fn shifted_days(
    fields: [i64; 3],
    days: i64,
    message: &'static str,
) -> PyResult<[i64; 3]> {
    let [y, m, d] = fields;
    if (-27..=27).contains(&days) {
        let result = crate::calendar::shift_small_days(y, m, d, days)
            .map_err(crate::error_context::overflow)?;
        if !(1..=9999).contains(&result[0]) {
            return Err(crate::error_context::overflow(message));
        }
        Ok(result)
    } else {
        let ordinal = crate::calendar::ordinal(y, m, d)
            .checked_add(days)
            .ok_or_else(|| crate::error_context::overflow(message))?;
        if !(1..=3_652_059).contains(&ordinal) {
            return Err(crate::error_context::overflow(message));
        }
        // The validated ordinal already proves the final year range.
        crate::calendar::from_ordinal(ordinal).map_err(crate::error_context::overflow)
    }
}

/// Shift calendar months/days, clamping the final day only after selecting the month.
#[pyfunction(signature=(value, month_delta=Integer(0), day_delta=Integer(0), month=None, day=None))]
pub(super) fn _pydt_shift<'py>(
    value: &Bound<'py, PyDateTime>,
    month_delta: Integer,
    day_delta: Integer,
    month: Option<FieldIndex>,
    day: Option<FieldIndex>,
) -> PyResult<Bound<'py, PyAny>> {
    let month = optional_field(month, FIELDS[1])?;
    let day = optional_field(day, FIELDS[2])?;
    shift(value, month_delta.0, day_delta.0, month, day)
}

// Keep the no-op decision in both public entries, outside the calendar frame.
#[inline(always)]
fn shift<'py>(
    value: &Bound<'py, PyDateTime>,
    month_delta: i64,
    day_delta: i64,
    month: Option<i64>,
    day: Option<i64>,
) -> PyResult<Bound<'py, PyAny>> {
    // Both entry points have validated all supplied selectors.
    if month_delta == 0 && day_delta == 0 && month.is_none() && day.is_none() {
        return Ok(value.clone().into_any());
    }
    shift_date(value, parts(value), month_delta, day_delta, month, day)
}

fn shift_date<'py>(
    value: &Bound<'py, PyDateTime>,
    source: [i64; 7],
    month_delta: i64,
    day_delta: i64,
    month: Option<i64>,
    day: Option<i64>,
) -> PyResult<Bound<'py, PyAny>> {
    let mut f = source;
    let date = crate::calendar::move_date(
        [f[0], f[1], f[2]],
        i128::from(month_delta),
        i128::from(day_delta),
        month,
        day,
    )
    .map_err(crate::error_context::overflow)?;
    f[..3].copy_from_slice(&date);
    result_from_fields::<true>(value, source, f, true)
}

/// Resolve an optional field once, before native calendar arithmetic.
fn optional_field(value: Option<FieldIndex>, role: Role) -> PyResult<Option<i64>> {
    let name = role.parameter;
    // The shared year is unbounded. Only the scalar carrier caps it.
    let (minimum, maximum) = role.bounds.unwrap_or((1, 9999));
    value
        .map(|value| {
            let number = value.0;
            if !(minimum..=maximum).contains(&number) {
                return Err(crate::error_context::value_error(format!(
                    "{name} must be from {minimum} through {maximum}, inclusive, or None; got {number}"
                )));
            }
            Ok(number)
        })
        .transpose()
}

/// Resolve a stored name or integer selector; only None preserves the field.
fn selector(value: Option<&Bound<'_, PyAny>>, weekday: bool) -> PyResult<Option<i64>> {
    let Some(value) = value.filter(|v| !v.is_none()) else {
        return Ok(None);
    };
    let role = if weekday { WEEKDAY } else { FIELDS[1] };
    let name = role.parameter;
    let n = if let Ok(text) = value.cast::<pyo3::types::PyString>() {
        i64::from(
            crate::date_input::lookup_selector_py(text, weekday)
                .map_err(|error| crate::error_context::location(value.py(), error, "", name))?,
        )
    } else if crate::py_ffi::has_index(value) {
        crate::numeric::index_i64(value)?
    } else {
        return Err(crate::error_context::argument(
            value.py(),
            crate::error_context::type_error("must be an integer, a stored name, or None"),
            "",
            name,
            value,
        ));
    };
    let Some((low, high)) = role.bounds else {
        return Err(crate::error_context::runtime("missing selector bounds"));
    };
    if (low..=high).contains(&n) {
        Ok(Some(n))
    } else {
        Err(crate::error_context::value_error(format!(
            "{name}={n} must be from {low} through {high}, inclusive; use None to retain it"
        )))
    }
}

#[inline]
pub(super) fn stored_weekday(value: &Bound<'_, PyDateTime>) -> i64 {
    (crate::calendar::ordinal(
        i64::from(value.get_year()),
        i64::from(value.get_month()),
        i64::from(value.get_day()),
    ) - 1)
        .rem_euclid(7)
}

/// Apply a year, quarter, month, week or day movement in one native operation.
#[pyfunction(signature=(value, kind, offset, selection=None, day=None))]
pub(super) fn _pydt_move<'py>(
    value: &Bound<'py, PyDateTime>,
    kind: u8,
    offset: Integer,
    selection: Option<&Bound<'py, PyAny>>,
    day: Option<FieldIndex>,
) -> PyResult<Bound<'py, PyAny>> {
    let offset = offset.0;
    let mut month = None;
    let mut months = 0;
    let mut days = 0;
    let overflow = || crate::error_context::overflow("Pydt calendar offset overflow");
    match kind {
        0 => {
            months = offset.checked_mul(12).ok_or_else(overflow)?;
            month = selector(selection, false)?;
        }
        1 => {
            months = offset.checked_mul(3).ok_or_else(overflow)?;
            let part = optional_field(
                selection
                    .filter(|v| !v.is_none())
                    .map(|v| v.extract::<FieldIndex>())
                    .transpose()?,
                Role {
                    parameter: "month within quarter",
                    ..QUARTER_MONTH
                },
            )?;
            month =
                part.map(|part| date_transform::quarter_month(i64::from(value.get_month()), part));
        }
        2 => months = offset,
        3 => {
            days = offset.checked_mul(7).ok_or_else(overflow)?;
            if let Some(target) = selector(selection, true)? {
                days = days
                    .checked_add(date_transform::weekday_shift(stored_weekday(value), target))
                    .ok_or_else(overflow)?;
            }
        }
        4 => days = offset,
        _ => {
            return Err(crate::error_context::runtime("unknown calendar movement"));
        }
    }
    let day = optional_field(day, FIELDS[2])?;
    shift(value, months, days, month, day)
}

/// Set optional fields and clamp only a valid requested day to the target month.
#[pyfunction(signature=(value, year=None, month=None, day=None, hour=None, minute=None, second=None, microsecond=None))]
#[expect(
    clippy::too_many_arguments,
    reason = "Mirrors the public date/time field interface"
)]
pub(super) fn _pydt_adjust<'py>(
    value: &Bound<'py, PyDateTime>,
    year: Option<FieldIndex>,
    month: Option<FieldIndex>,
    day: Option<FieldIndex>,
    hour: Option<FieldIndex>,
    minute: Option<FieldIndex>,
    second: Option<FieldIndex>,
    microsecond: Option<FieldIndex>,
) -> PyResult<Bound<'py, PyAny>> {
    let requested = [year, month, day, hour, minute, second, microsecond];
    if requested.iter().all(Option::is_none) {
        return Ok(value.clone().into_any());
    }
    let source = parts(value);
    let mut fields = source;
    for (index, value) in requested.into_iter().enumerate() {
        if let Some(number) = optional_field(value, FIELDS[index])? {
            fields[index] = number;
        }
    }
    fields[2] = fields[2].min(crate::calendar::days_in_month(fields[0], fields[1]));
    result_from_fields::<true>(value, source, fields, true)
}
