//! Calendar target selection and field movement.

use super::calendar::{_pydt_calendar, lookup_selector};
use super::create::build_selected;
use super::epoch::from_us;
use super::fields::{_pydt_stored_timezone, parts};
use super::inputs::{FieldIndex, Integer};
use super::state::CLASS;
use super::timezone::{
    builtin_fromutc, builtin_with_fold, ordinary_zone, roundtrip_method, roundtrip_offset,
    utc_offset, wall_us,
};
use crate::epoch::offset_us;
use crate::host_zone::{HostRegion, custom_candidates_from_validity};
use pyo3::ffi;
use pyo3::prelude::*;
use pyo3::types::PyDateAccess;
use pyo3::types::PyDateTime;
use pyo3::types::PyTimeAccess;
use rstimes_core::zone::regional::{self, Candidates};

/// Build an exact Pydt through datetime's C API; child classes keep construction hooks.
pub(super) fn result<'py>(
    value: &Bound<'py, PyDateTime>,
    fields: [i64; 7],
    local: bool,
) -> PyResult<Bound<'py, PyAny>> {
    result_inner::<false>(value, fields, local)
}
fn selected_result<'py>(
    value: &Bound<'py, PyDateTime>,
    fields: [i64; 7],
) -> PyResult<Bound<'py, PyAny>> {
    result_inner::<true>(value, fields, true)
}
fn result_inner<'py, const SELECTION: bool>(
    value: &Bound<'py, PyDateTime>,
    fields: [i64; 7],
    local: bool,
) -> PyResult<Bound<'py, PyAny>> {
    let py = value.py();
    if !(1..=9999).contains(&fields[0]) {
        return Err(crate::error_context::overflow(
            "result is outside years 1 through 9999",
        ));
    }
    if parts(value) == fields {
        return Ok(value.clone().into_any());
    }
    let class = value.get_type();
    // SAFETY: the checked live datetime owns its timezone reference.
    let tz =
        unsafe { Bound::from_borrowed_ptr(py, ffi::PyDateTime_DATE_GET_TZINFO(value.as_ptr())) };
    let (fields, fold) = if local && !ordinary_zone(&tz) {
        calendar_target::<SELECTION>(value, fields, &tz)?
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
    let zone = _pydt_stored_timezone(value);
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
    let wall = i128::from(wall_us(fields)) * 1000;
    let source_wall = i128::from(wall_us(parts(original))) * 1000;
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

type CalendarProbe = (Option<(i64, i64)>, Candidates);

impl<const CALENDAR: bool> HostRegion<'_, '_, CALENDAR> {
    // Calendar movement observes fold 0 before consulting the opposite fold.
    #[inline(never)]
    pub(crate) fn custom_calendar_probe(
        wall: i128,
        fields: &[i64; 7],
        carrier: &Bound<'_, PyDateTime>,
        zone: &Bound<'_, PyAny>,
    ) -> PyResult<CalendarProbe> {
        let Some(before) = offset_us(&utc_offset(carrier)?)? else {
            return Ok((None, Candidates::One(wall)));
        };
        let method = zone
            .getattr(pyo3::intern!(zone.py(), "fromutc"))
            .map_err(crate::error_context::external)?;
        let back = roundtrip_method(carrier, zone, before, &method)?;
        let back = back.cast::<PyDateTime>()?;
        let same_wall = &parts(back) == fields;
        let first = Candidates::One(wall - i128::from(before) * 1000);
        if same_wall && !back.get_fold() && builtin_fromutc(zone, &method) {
            return Ok((Some((before, before)), first));
        }

        let opposite = builtin_with_fold(carrier, true)?;
        let Some(after) = offset_us(&utc_offset(&opposite)?)? else {
            return Ok((None, Candidates::One(wall)));
        };
        let first_valid = same_wall && offset_us(&utc_offset(back)?)? == Some(before);
        let offsets = Some((before, after));
        if first_valid && before == after {
            return Ok((offsets, first));
        }
        let later = roundtrip_offset(&opposite, zone, after)?;
        let later = later.cast::<PyDateTime>()?;
        let second_valid =
            &parts(later) == fields && offset_us(&utc_offset(later)?)? == Some(after);
        let candidates =
            custom_candidates_from_validity(wall, before, after, first_valid, second_valid)?;
        Ok((offsets, candidates))
    }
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
    let month = optional_field(month, 1, 12, "month")?;
    let day = optional_field(day, 1, 31, "day")?;
    let mut f = parts(value);
    let date = crate::calendar::move_date(
        [f[0], f[1], f[2]],
        i128::from(month_delta.0),
        i128::from(day_delta.0),
        month,
        day,
    )
    .map_err(crate::error_context::overflow)?;
    if !(1..=9999).contains(&date[0]) {
        return Err(crate::error_context::overflow(
            "result is outside years 1 through 9999",
        ));
    }
    f[..3].copy_from_slice(&date);
    selected_result(value, f)
}

/// Resolve an optional field once, before native calendar arithmetic.
fn optional_field(
    value: Option<FieldIndex>,
    minimum: i64,
    maximum: i64,
    name: &str,
) -> PyResult<Option<i64>> {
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
fn selector(value: Option<&Bound<'_, PyAny>>, weekday: bool) -> PyResult<i64> {
    let Some(value) = value.filter(|v| !v.is_none()) else {
        return Ok(-1);
    };
    let name = if weekday { "weekday" } else { "month" };
    let n = if value.is_instance_of::<pyo3::types::PyString>() {
        let text = value.extract::<&str>()?;
        i64::from(
            lookup_selector(value.py(), text, weekday)
                .map_err(|error| crate::error_context::location(value.py(), error, "", name))?,
        )
    } else if unsafe { ffi::PyIndex_Check(value.as_ptr()) != 0 } {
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
    let (low, high) = if weekday { (0, 6) } else { (1, 12) };
    if (low..=high).contains(&n) {
        Ok(n)
    } else {
        Err(crate::error_context::value_error(format!(
            "{name}={n} must be from {low} through {high}, inclusive; use None to retain it"
        )))
    }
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
    let mut month = -1;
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
                1,
                3,
                "month within quarter",
            )?
            .unwrap_or(-1);
            if part > 0 {
                month = (i64::from(value.get_month()) - 1) / 3 * 3 + part;
            }
        }
        2 => months = offset,
        3 => {
            days = offset.checked_mul(7).ok_or_else(overflow)?;
            let target = selector(selection, true)?;
            if target >= 0 {
                days = days
                    .checked_add(target - _pydt_calendar(value, 12)?)
                    .ok_or_else(overflow)?;
            }
        }
        4 => days = offset,
        _ => {
            return Err(crate::error_context::runtime("unknown calendar movement"));
        }
    }
    // All supplied selectors are already checked. An unchanged movement needs
    // neither date-field work nor another shared shift call.
    if months == 0 && days == 0 && month < 0 && day.is_none() {
        return Ok(value.clone().into_any());
    }
    _pydt_shift(
        value,
        Integer(months),
        Integer(days),
        (month >= 0).then_some(FieldIndex(month)),
        day,
    )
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
    let mut fields = parts(value);
    let requested = [year, month, day, hour, minute, second, microsecond];
    let names = [
        "year",
        "month",
        "day",
        "hour",
        "minute",
        "second",
        "microsecond",
    ];
    let maximum = [9999, 12, 31, 23, 59, 59, 999999];
    for (index, value) in requested.into_iter().enumerate() {
        if let Some(number) =
            optional_field(value, i64::from(index < 3), maximum[index], names[index])?
        {
            fields[index] = number;
        }
    }
    fields[2] = fields[2].min(crate::calendar::days_in_month(fields[0], fields[1]));
    selected_result(value, fields)
}
