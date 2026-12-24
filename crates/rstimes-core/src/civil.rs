//! Exact civil calendar application shared by scalar and column adapters.
//!
//! This layer knows neither Python capacity nor missing-value encodings. Source
//! and final-container validation stay at their respective boundaries.

use crate::delta::value::{AbsoluteField as Field, DeltaValue, NS_PER_DAY};
use crate::epoch::Unit;
use crate::parser::fields::{Fields, Policy, Precision};

const OVERFLOW: &str = "integer overflow in Delta date arithmetic";

/// Wide calendar fields with a canonical nanosecond clock within one civil day.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct CivilNs {
    /// Wide signed Gregorian year.
    pub year: i128,
    /// One-based month.
    pub month: u8,
    /// One-based day of the month.
    pub day: u8,
    /// Nanoseconds elapsed since local midnight.
    pub clock_ns: u64,
}

/// Split signed Unix microseconds into Gregorian fields without imposing a host year range.
#[inline]
pub fn epoch_microsecond_fields(micros: i128) -> Result<[i64; 7], &'static str> {
    if let Ok(value) = i64::try_from(micros) {
        return epoch_microsecond_fields_i64(value);
    }
    let day = i128::from(MICROS_PER_DAY);
    let days = i64::try_from(micros.div_euclid(day))
        .map_err(|_| "epoch day exceeds the supported calendar range")?;
    microsecond_fields(
        days.checked_add(719_163).ok_or("epoch day overflow")?,
        micros.rem_euclid(day) as i64,
    )
}

const MICROS_PER_DAY: i64 = 86_400_000_000;

/// Split signed 64-bit epoch microseconds without widening the clock.
#[inline]
pub fn epoch_microsecond_fields_i64(micros: i64) -> Result<[i64; 7], &'static str> {
    // Even the extreme i64 ticks are fewer than 107 million days from 1970.
    microsecond_fields(
        micros.div_euclid(MICROS_PER_DAY) + 719_163,
        micros.rem_euclid(MICROS_PER_DAY),
    )
}

/// Decode a validated ordinal and clock without scaling wide epoch microseconds.
#[inline]
pub fn microsecond_fields(ordinal: i64, clock: i64) -> Result<[i64; 7], &'static str> {
    let [y, m, d] = crate::calendar::from_ordinal(ordinal)?;
    Ok([
        y,
        m,
        d,
        clock / 3_600_000_000,
        clock / 60_000_000 % 60,
        clock / 1_000_000 % 60,
        clock % 1_000_000,
    ])
}

/// Ordinary text preserves declared fractional precision even for a zero tail.
/// Completed i32 years fit within 7e16 seconds. Widen only for nanoseconds.
#[inline]
pub fn text_coordinates<P: Policy>(
    completed: [i32; 7],
    fields: &Fields<P>,
) -> Result<(i128, Unit), &'static str> {
    let fraction = &fields.fraction;
    let [y, m, d, h, minute, s, us] = completed.map(i64::from);
    if !(1..=12).contains(&m) {
        return Err("parsed date is outside the supported calendar range");
    }
    let days = crate::calendar::ordinal(y, m, d) - 719_163;
    let seconds = days * 86_400 + h * 3600 + minute * 60 + s;
    let ns =
        i128::from(seconds) * 1_000_000_000 + i128::from(us * 1000 + i64::from(fraction.tail()));
    Ok((
        ns,
        if fraction.has_nanos() {
            Unit::Nanosecond
        } else {
            Unit::Microsecond
        },
    ))
}

/// Compute an exact signed tick displacement, leaving wider cancellations to the caller.
pub fn fixed_span_tick_delta(span_ns: i128, unit: Unit, sign: i128) -> Option<i64> {
    let scale = unit.nanos();
    if span_ns % scale != 0 {
        return None;
    }
    i64::try_from((span_ns / scale).checked_mul(sign)?).ok()
}

/// Apply a prepared whole-hour shift at a fixed offset. Finer ticks cancel
/// unchanged, including when the offset is a fraction of a source tick.
#[inline]
pub fn apply_fixed_hours_tick(
    tick: i64,
    unit: Unit,
    offset_us: i64,
    fields: &DeltaValue,
    hours: &crate::calendar::PreparedHours,
    sign: i64,
) -> Result<i64, &'static str> {
    // Split at the source resolution before adding the offset. The remainder
    // is under an hour, so converting it to ns never scales the whole epoch.
    let per_hour = unit.ticks_per_second() as i64 * 3600;
    let mut wall_hour = tick.div_euclid(per_hour);
    if offset_us != 0 {
        let remainder = tick.rem_euclid(per_hour) * unit.nanos() as i64;
        wall_hour += offset_us.div_euclid(3_600_000_000);
        wall_hour += (remainder + offset_us.rem_euclid(3_600_000_000) * 1000) / 3_600_000_000_000;
    }
    // Even seconds at either i64 endpoint plus an i64 us offset use < 2^47 days.
    let source_day = wall_hour.div_euclid(24);
    let [y, m, d] = crate::calendar::from_ordinal(source_day + 719_163)?;
    let hour = wall_hour.rem_euclid(24);
    let (output, _) =
        crate::calendar::apply_hours(fields, [y, m, d, hour, 0, 0, 0], sign, true, hours)?;
    // A final ordinal outside i64 cannot fit even a seconds container.
    let day = crate::calendar::checked_ordinal_valid(output[0], output[1], output[2])
        .map_err(|_| "date is outside the requested unit; explicitly choose a coarser unit")?;
    let days = i128::from(day) - 719_163 - i128::from(source_day);
    (days * 24 + i128::from(output[3] - hour))
        .checked_mul(i128::from(per_hour))
        .and_then(|delta| i128::from(tick).checked_add(delta))
        .and_then(|v| i64::try_from(v).ok())
        .ok_or("date is outside the requested unit; explicitly choose a coarser unit")
}

/// Round a normalized clock once to even microseconds and return its day carry.
#[inline]
pub fn rounded_clock(clock: u64) -> (bool, u64) {
    let quotient = clock / 1000;
    let remainder = clock % 1000;
    let micros =
        quotient + u64::from(remainder > 500 || (remainder == 500 && !quotient.is_multiple_of(2)));
    if micros == 86_400_000_000 {
        (true, 0)
    } else {
        (false, micros)
    }
}

/// Assemble validated civil fields into a wide epoch coordinate. No Python
/// capacity, timezone interpretation or final-unit rounding belongs here.
#[inline]
pub fn fields_nanos(fields: [i64; 7], tail: i64) -> Result<i128, &'static str> {
    let [year, month, day, hour, minute, second, microsecond] = fields;
    // Days 1..=28 fit every month. Other values still need the calendar
    // clamp, including a zero day in an independently supplied plugin default.
    let ordinal = if (1..=28).contains(&day) {
        crate::calendar::checked_ordinal_valid(year, month, day)?
    } else {
        crate::calendar::checked_ordinal(year, month, day)?
    };
    Ok((i128::from(ordinal) - 719_163) * NS_PER_DAY
        + ((i128::from(hour) * 60 + i128::from(minute)) * 60 + i128::from(second)) * 1_000_000_000
        + i128::from(microsecond) * 1000
        + i128::from(tail))
}

/// Month length on a wide Gregorian year. Month is already validated1..=12.
fn month_length(year: i128, month: u8) -> u8 {
    match month {
        2 => {
            let leap = if let Ok(year) = i64::try_from(year) {
                crate::calendar::leap(year)
            } else {
                year % 4 == 0 && (year % 100 != 0 || year % 400 == 0)
            };
            if leap { 29 } else { 28 }
        }
        4 | 6 | 9 | 11 => 30,
        _ => 31,
    }
}

/// Wide ordinal with an ordinary signed64 fast path, sharing the400-year cycle.
pub fn ordinal(year: i128, month: u8, day: u8) -> Result<i128, &'static str> {
    if let Ok(year) = i64::try_from(year)
        && let Ok(value) = crate::calendar::checked_ordinal(year, i64::from(month), i64::from(day))
    {
        return Ok(i128::from(value));
    }
    let previous = year.checked_sub(1).ok_or(OVERFLOW)?;
    let cycles = previous.div_euclid(400);
    let within = (previous.rem_euclid(400) + 1) as i64;
    let rest = crate::calendar::checked_ordinal(within, i64::from(month), i64::from(day))?;
    cycles
        .checked_mul(146_097)
        .and_then(|number| number.checked_add(i128::from(rest)))
        .ok_or(OVERFLOW)
}

/// Decode a wide ordinal using the existing bounded Gregorian decoder.
pub fn from_ordinal(ordinal: i128) -> Result<(i128, u8, u8), &'static str> {
    if let Ok(value) = i64::try_from(ordinal)
        && let Ok([year, month, day]) = crate::calendar::from_ordinal(value)
    {
        return Ok((i128::from(year), month as u8, day as u8));
    }
    let before = ordinal.checked_sub(1).ok_or(OVERFLOW)?;
    let cycles = before.div_euclid(146_097);
    let within = (before.rem_euclid(146_097) + 1) as i64;
    let [year, month, day] = crate::calendar::from_ordinal(within)?;
    let year = cycles
        .checked_mul(400)
        .and_then(|value| value.checked_add(i128::from(year)))
        .ok_or(OVERFLOW)?;
    Ok((year, month as u8, day as u8))
}

/// Signed relative fields prepared once for a scalar or immutable batch.
/// Callers prove that no absolute fields are set. A failed narrow proof still
/// delegates to the original wide resolver, including cancelling large values.
#[derive(Clone, Copy)]
pub struct RelativeDateMove {
    years: i64,
    months: i64,
    days: i64,
}

impl RelativeDateMove {
    /// Prepare a delta that moves only the calendar date.
    #[inline(always)]
    pub fn prepare(value: &DeltaValue, sign: i64) -> Option<Self> {
        debug_assert!(matches!(sign, -1 | 1));
        Some(Self {
            years: value.years.checked_mul(sign)?,
            months: i64::from(value.months()) * sign,
            days: value.days.checked_mul(sign)?,
        })
    }

    /// Resolve a valid source date and bounded clock carry without wide casts.
    #[inline(always)]
    pub fn apply(&self, input: [i64; 3], clock_carry: i64) -> Option<[i64; 3]> {
        let mut year = input[0].checked_add(self.years)?;
        let mut month = input[1] + self.months;
        if month > 12 {
            month -= 12;
            year = year.checked_add(1)?;
        } else if month < 1 {
            month += 12;
            year = year.checked_sub(1)?;
        }
        let days = self.days.checked_add(clock_carry)?;
        if !(-27..=27).contains(&days) {
            return None;
        }
        // shift_small_days already fits the original high day to this month.
        // Fitting here too would repeat the same month-length calculation.
        crate::calendar::shift_small_days(year, month, input[2], days).ok()
    }
}

#[inline(always)]
fn small_relative_date(
    value: &DeltaValue,
    input: (i128, u8, u8),
    sign: i64,
    clock_carry: i64,
) -> Option<(i128, u8, u8)> {
    let movement = RelativeDateMove::prepare(value, sign)?;
    let input = [
        i64::try_from(input.0).ok()?,
        i64::from(input.1),
        i64::from(input.2),
    ];
    let [year, month, day] = movement.apply(input, clock_carry)?;
    Some((i128::from(year), month as u8, day as u8))
}

/// Resolve the date portion once for every precision-specific adapter.
/// Input fields and direction have already passed the caller's invariants;
/// clock_carry is the exact bounded day carry from that adapter's clock.
#[inline(always)]
pub fn apply_date(
    value: &DeltaValue,
    input: (i128, u8, u8),
    sign: i64,
    clock_carry: i64,
) -> Result<(i128, u8, u8), &'static str> {
    let absolute = value.absolute();
    if absolute.is_empty()
        && let Some(date) = small_relative_date(value, input, sign, clock_carry)
    {
        return Ok(date);
    }
    let (mut year, mut month, day, weekday) = if !absolute.replaces_date() {
        (input.0, i64::from(input.1), input.2, None)
    } else {
        (
            absolute.get(Field::Year).map_or(input.0, i128::from),
            absolute.get(Field::Month).unwrap_or(i64::from(input.1)),
            absolute.get(Field::Day).map_or(input.2, |day| day as u8),
            absolute.get(Field::Weekday),
        )
    };
    if value.years != 0 {
        year = year
            .checked_add(i128::from(sign) * i128::from(value.years))
            .ok_or(OVERFLOW)?;
    }
    month += sign * i64::from(value.months());
    if month > 12 {
        month -= 12;
        year = year.checked_add(1).ok_or(OVERFLOW)?;
    } else if month < 1 {
        month += 12;
        year = year.checked_sub(1).ok_or(OVERFLOW)?;
    }
    let month = month as u8;
    let day = if day > 28 {
        day.min(month_length(year, month))
    } else {
        day
    };

    let days = i128::from(sign) * i128::from(value.days) + i128::from(clock_carry);
    let small = if days != 0 && (-27..=27).contains(&days) && weekday.is_none() {
        i64::try_from(year).ok().and_then(|year| {
            crate::calendar::shift_small_days(year, i64::from(month), i64::from(day), days as i64)
                .ok()
                .map(|[year, month, day]| (i128::from(year), month as u8, day as u8))
        })
    } else {
        None
    };
    let (year, month, day) = if days == 0 && weekday.is_none() {
        (year, month, day)
    } else if let Some(date) = small {
        date
    } else {
        let number = ordinal(year, month, day)?
            .checked_add(days)
            .ok_or(OVERFLOW)?;
        let number = if let Some(weekday) = weekday {
            let actual = number.checked_sub(1).ok_or(OVERFLOW)?.rem_euclid(7);
            number
                .checked_add(i128::from(weekday) - actual)
                .ok_or(OVERFLOW)?
        } else {
            number
        };
        from_ordinal(number)?
    };
    Ok((year, month, day))
}

#[inline]
fn adjusted_clock(value: &DeltaValue, original: u64, sign: i64) -> i64 {
    // Both canonical clocks are below a day. The signed combination and one
    // carry fit i64; the large day group remains wide until the target exit.
    let absolute = value.absolute();
    let replaced_clock = if absolute.replaces_clock() {
        let hour = absolute
            .get(Field::Hour)
            .unwrap_or((original / 3_600_000_000_000) as i64);
        let minute = absolute
            .get(Field::Minute)
            .unwrap_or((original / 60_000_000_000 % 60) as i64);
        let second = absolute
            .get(Field::Second)
            .unwrap_or((original / 1_000_000_000 % 60) as i64);
        let fraction = if let Some(microsecond) = absolute.get(Field::Microsecond) {
            microsecond * 1000 + absolute.get(Field::Nanosecond).unwrap_or(0)
        } else {
            (original / 1000 % 1_000_000) as i64 * 1000
                + absolute
                    .get(Field::Nanosecond)
                    .unwrap_or((original % 1000) as i64)
        };
        hour * 3_600_000_000_000 + minute * 60_000_000_000 + second * 1_000_000_000 + fraction
    } else {
        original as i64
    };
    replaced_clock + sign * value.clock_ns() as i64
}

/// Apply to midnight, retaining only the containing date after exact clock carry.
#[inline(always)]
pub fn apply_midnight(
    value: &DeltaValue,
    input: (i128, u8, u8),
    sign: i64,
) -> Result<(i128, u8, u8), &'static str> {
    if !matches!(sign, -1 | 1) {
        return Err(OVERFLOW);
    }
    // A canonical relative clock is in [0, one day). Starting at midnight,
    // only subtraction of a nonzero clock can reach the preceding day.
    if value.absolute().is_empty() {
        let carry = -i64::from(sign < 0 && value.clock_ns() != 0);
        if let Some(date) = small_relative_date(value, input, sign, carry) {
            return Ok(date);
        }
    }
    apply_midnight_wide(value, input, sign)
}

#[cold]
#[inline(never)]
fn apply_midnight_wide(
    value: &DeltaValue,
    input: (i128, u8, u8),
    sign: i64,
) -> Result<(i128, u8, u8), &'static str> {
    let carry = adjusted_clock(value, 0, sign).div_euclid(NS_PER_DAY as i64);
    apply_date(value, input, sign, carry)
}

/// Apply one canonical Delta, preserving ns until a separate final projection.
pub fn apply(value: &DeltaValue, input: CivilNs, sign: i64) -> Result<CivilNs, &'static str> {
    if !matches!(sign, -1 | 1) {
        return Err(OVERFLOW);
    }
    let absolute = value.absolute();
    if absolute.is_empty()
        && value.years == 0
        && value.months() == 0
        && value.clock_ns() == 0
        && (-27..=27).contains(&value.days)
        && let Ok(year) = i64::try_from(input.year)
        && let Ok([year, month, day]) = crate::calendar::shift_small_days(
            year,
            i64::from(input.month),
            i64::from(input.day),
            sign * value.days,
        )
    {
        // Exact integral-day motion needs no clock decode or ns rounding.
        // Wide/carry cases still use the full checked civil calculation below.
        return Ok(CivilNs {
            year: i128::from(year),
            month: month as u8,
            day: day as u8,
            clock_ns: input.clock_ns,
        });
    }
    let clock = adjusted_clock(value, input.clock_ns, sign);
    let clock_ns = clock.rem_euclid(NS_PER_DAY as i64) as u64;
    let (year, month, day) = apply_date(
        value,
        (input.year, input.month, input.day),
        sign,
        clock.div_euclid(NS_PER_DAY as i64),
    )?;
    Ok(CivilNs {
        year,
        month,
        day,
        clock_ns,
    })
}

/// Project an exact clock to microseconds once, with ties to the full even tick.
/// A day contains an even number of microseconds, so clock parity is sufficient.
pub fn project_microseconds(mut value: CivilNs) -> Result<[i64; 7], &'static str> {
    let (carry, micros) = rounded_clock(value.clock_ns);
    if carry {
        (value.year, value.month, value.day) = from_ordinal(
            ordinal(value.year, value.month, value.day)?
                .checked_add(1)
                .ok_or(OVERFLOW)?,
        )?;
    }
    Ok([
        i64::try_from(value.year).map_err(|_| OVERFLOW)?,
        i64::from(value.month),
        i64::from(value.day),
        (micros / 3_600_000_000) as i64,
        (micros / 60_000_000 % 60) as i64,
        (micros / 1_000_000 % 60) as i64,
        (micros % 1_000_000) as i64,
    ])
}

/// Apply a canonical calendar delta to a local coordinate.
pub fn apply_wall_delta(value: &DeltaValue, wall: i128, sign: i64) -> Result<i128, &'static str> {
    // Split the native nanosecond domain without wide division. Coarser
    // containers and large offsets still use the full signed coordinate.
    let (days, clock_ns) = if let Ok(ns) = i64::try_from(wall) {
        (
            i128::from(ns.div_euclid(NS_PER_DAY as i64)),
            ns.rem_euclid(NS_PER_DAY as i64) as u64,
        )
    } else {
        (
            wall.div_euclid(NS_PER_DAY),
            wall.rem_euclid(NS_PER_DAY) as u64,
        )
    };
    let (year, month, day) = from_ordinal(days + 719_163)?;
    let result = apply(
        value,
        CivilNs {
            year,
            month,
            day,
            clock_ns,
        },
        sign,
    )?;
    // apply already resolved inherited month ends and weekday adjustment.
    let ordinal = if let Ok(year) = i64::try_from(result.year)
        && let Ok(day) = crate::calendar::checked_ordinal_valid(
            year,
            i64::from(result.month),
            i64::from(result.day),
        ) {
        i128::from(day)
    } else {
        ordinal(result.year, result.month, result.day)?
    };
    ordinal
        .checked_sub(719_163)
        .and_then(|value| value.checked_mul(NS_PER_DAY))
        .and_then(|value| value.checked_add(i128::from(result.clock_ns)))
        .ok_or("Delta result exceeds native calendar range")
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::delta::value::AbsoluteFields;

    #[test]
    fn epoch_microseconds_preserve_proleptic_dates_and_negative_clocks() {
        for (micros, fields) in [
            (-62_135_596_800_000_001, [0, 12, 31, 23, 59, 59, 999_999]),
            (-62_135_596_800_000_000, [1, 1, 1, 0, 0, 0, 0]),
            (-1, [1969, 12, 31, 23, 59, 59, 999_999]),
            (951_782_400_000_000, [2000, 2, 29, 0, 0, 0, 0]),
            (253_402_300_799_999_999, [9999, 12, 31, 23, 59, 59, 999_999]),
            (253_402_300_800_000_000, [10000, 1, 1, 0, 0, 0, 0]),
        ] {
            assert_eq!(epoch_microsecond_fields(micros), Ok(fields));
        }
    }

    #[test]
    fn epoch_microseconds_cross_native_width_and_day_limits() {
        for edge in [i64::MIN, i64::MAX] {
            for offset in -1..=1 {
                let micros = i128::from(edge) + offset;
                let fields = epoch_microsecond_fields(micros).unwrap();
                assert_eq!(fields_nanos(fields, 0), Ok(micros * 1000));
            }
        }
        for micros in [i128::MIN, i128::MAX] {
            assert_eq!(
                epoch_microsecond_fields(micros),
                Err("epoch day exceeds the supported calendar range")
            );
        }
        assert_eq!(
            epoch_microsecond_fields(i128::from(i64::MAX) * 86_400_000_000),
            Err("epoch day overflow")
        );
    }

    #[test]
    fn small_relative_dates_match_independent_ordinal_movement() {
        for year in [-10_000, -1, 0, 1, 1900, 2000, 2024, 9999, 10_000, 1_000_000] {
            for month in [1, 2, 6, 12] {
                for day in [1, month_length(year, month)] {
                    for total_months in [-13, -1, 0, 1, 13] {
                        for days in [-30, -27, -1, 0, 1, 27, 30] {
                            let value = DeltaValue::from_totals(
                                total_months,
                                days * NS_PER_DAY,
                                AbsoluteFields::EMPTY,
                            )
                            .unwrap();
                            for sign in [-1, 1] {
                                for carry in [-1, 0, 1] {
                                    let selected = year * 12 + i128::from(month) - 1
                                        + i128::from(sign) * total_months;
                                    let target_year = selected.div_euclid(12);
                                    let target_month = (selected.rem_euclid(12) + 1) as u8;
                                    let target_day =
                                        day.min(month_length(target_year, target_month));
                                    let number = ordinal(target_year, target_month, target_day)
                                        .unwrap()
                                        + i128::from(sign) * days
                                        + i128::from(carry);
                                    assert_eq!(
                                        apply_date(&value, (year, month, day), sign, carry)
                                            .unwrap(),
                                        from_ordinal(number).unwrap(),
                                    );
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    #[test]
    fn unproved_small_intermediates_retain_the_wide_result() {
        let value = DeltaValue::from_canonical(i64::MIN, 0, 0, 0, AbsoluteFields::EMPTY);
        assert!(small_relative_date(&value, (1, 1, 1), -1, 0).is_none());
        assert_eq!(
            apply_date(&value, (1, 1, 1), -1, 0).unwrap(),
            (1 - i128::from(i64::MIN), 1, 1),
        );
        let value = DeltaValue::from_canonical(0, 0, i64::MAX, 0, AbsoluteFields::EMPTY);
        assert!(small_relative_date(&value, (2024, 1, 1), 1, 1).is_none());
        assert_eq!(
            apply_date(&value, (2024, 1, 1), 1, 1).unwrap(),
            from_ordinal(ordinal(2024, 1, 1).unwrap() + i128::from(i64::MAX) + 1).unwrap(),
        );
    }

    #[test]
    fn final_coordinate_controls_half_even_projection() {
        let delta = DeltaValue::from_totals(0, 500, AbsoluteFields::EMPTY).unwrap();
        let input = CivilNs {
            year: 2024,
            month: 1,
            day: 1,
            clock_ns: 1000,
        };
        assert_eq!(
            project_microseconds(apply(&delta, input, 1).unwrap()).unwrap()[6],
            2
        );
        let input = CivilNs {
            clock_ns: 0,
            ..input
        };
        assert_eq!(
            project_microseconds(apply(&delta, input, 1).unwrap()).unwrap()[6],
            0
        );
    }

    #[test]
    fn negative_ns_selects_previous_date_but_may_round_back_as_datetime() {
        let delta = DeltaValue::from_totals(0, -1, AbsoluteFields::EMPTY).unwrap();
        let input = CivilNs {
            year: 2024,
            month: 1,
            day: 1,
            clock_ns: 0,
        };
        let result = apply(&delta, input, 1).unwrap();
        assert_eq!((result.year, result.month, result.day), (2023, 12, 31));
        assert_eq!(result.clock_ns, 86_399_999_999_999);
        assert_eq!(
            project_microseconds(result).unwrap(),
            [2024, 1, 1, 0, 0, 0, 0]
        );
    }

    #[test]
    fn relative_months_finish_before_month_end_fitting() {
        let mut absolute = AbsoluteFields::EMPTY;
        absolute.set(Field::Month, Some(2)).unwrap();
        absolute.set(Field::Day, Some(31)).unwrap();
        let delta = DeltaValue::from_totals(1, 0, absolute).unwrap();
        let input = CivilNs {
            year: 2024,
            month: 1,
            day: 1,
            clock_ns: 123_456_789,
        };
        assert_eq!(
            apply(&delta, input, 1).unwrap(),
            CivilNs {
                year: 2024,
                month: 3,
                day: 31,
                ..input
            }
        );
    }

    #[test]
    fn explicit_microsecond_clears_only_unspecified_source_tail() {
        let input = CivilNs {
            year: 2024,
            month: 1,
            day: 1,
            clock_ns: 123_456_789,
        };
        let mut delta = DeltaValue::ZERO;
        delta
            .set_absolute_field(Field::Microsecond, Some(1))
            .unwrap();
        assert_eq!(apply(&delta, input, 1).unwrap().clock_ns, 1000);
        delta
            .set_absolute_field(Field::Nanosecond, Some(2))
            .unwrap();
        assert_eq!(apply(&delta, input, 1).unwrap().clock_ns, 1002);
    }
}
