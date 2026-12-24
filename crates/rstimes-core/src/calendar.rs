//! Checked Gregorian calculations required by Delta.
//!
//! Ordinal 1 is 0001-01-01. Absolute replacements precede relative increments;
//! weekday adjustment runs last. Internal years may exceed Python's date range,
//! while integer widths and final Python constructor bounds are checked separately.

pub mod dst;
use crate::delta::value::DeltaValue;

const OVERFLOW: &str = "integer overflow in Delta date arithmetic";
const MONTH_STARTS: [i64; 12] = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334];

/// Return whether year is a leap year in the proleptic Gregorian calendar.
///
/// The same divisibility rules apply to temporary years outside Python's range.
#[inline]
pub fn leap(year: i64) -> bool {
    if let Ok(year) = u32::try_from(year) {
        return year.is_multiple_of(4) && (!year.is_multiple_of(100) || year.is_multiple_of(400));
    }
    year % 4 == 0 && (year % 100 != 0 || year % 400 == 0)
}

/// Return the Gregorian month length for a year and a month in 1..=12.
///
/// # Preconditions
/// Callers validate month before entering this internal helper; other values
/// fall through to 31 and are not an alternate input validation interface.
#[inline]
pub fn days_in_month(year: i64, month: i64) -> i64 {
    match month {
        2 => {
            if leap(year) {
                29
            } else {
                28
            }
        }
        4 | 6 | 9 | 11 => 30,
        _ => 31,
    }
}

/// Read the one-based year position from already valid Gregorian fields.
/// Month is1..=12 and day is valid in that month; target capacity stays with
/// the caller. Scalar and column queries need no whole-year ordinal round trip.
#[inline]
pub fn day_of_year(year: i64, month: i64, day: i64) -> i64 {
    MONTH_STARTS[(month - 1) as usize] + day + i64::from(month > 2 && leap(year))
}

/// Convert year, month and day to a day number where 0001-01-01 is 1.
///
/// Day is clamped to 1..=days_in_month(year, month), preserving Delta's
/// month-end behavior before relative days are added.
///
/// # Preconditions
/// Month must be in 1..=12 and year must fit the checked calendar path's i32
/// range. These invariants keep indexing and year arithmetic within bounds.
#[inline]
pub fn ordinal(year: i64, month: i64, day: i64) -> i64 {
    let previous = year - 1;
    // Ordinary positive years need no signed Euclidean correction. Widen the
    // product first; even u32::MAX previous years fit this native64 day count.
    let before = if let Ok(previous) = u32::try_from(previous) {
        i64::from(previous) * 365 + i64::from(previous / 4 - previous / 100 + previous / 400)
    } else {
        previous * 365 + previous.div_euclid(4) - previous.div_euclid(100)
            + previous.div_euclid(400)
    };
    before
        + MONTH_STARTS[(month - 1) as usize]
        + i64::from(month > 2 && leap(year))
        + if day > 28 {
            day.min(days_in_month(year, month))
        } else {
            day.max(1)
        }
}

/// Compute an ordinal for wide temporary years using checked arithmetic.
/// # Preconditions
/// Month is 1..12; day uses the same clamping as the bounded fast path.
/// # Errors
/// Rejects unrepresentable calendar intermediates before adding relative days.
pub fn checked_ordinal(year: i64, month: i64, day: i64) -> Result<i64, &'static str> {
    checked_ordinal_valid(year, month, day.clamp(1, days_in_month(year, month)))
}

/// Compute the proleptic Gregorian ordinal of a validated date without clamping.
///
/// # Preconditions
/// Month must be in 1..=12 and day in 1..=days_in_month(year, month).
/// Use [`checked_ordinal`] for dates with an inherited, potentially invalid day.
///
/// # Errors
/// Rejects any signed 64-bit overflow in the calendar intermediates or result.
pub fn checked_ordinal_valid(year: i64, month: i64, day: i64) -> Result<i64, &'static str> {
    let previous = year.checked_sub(1).ok_or(OVERFLOW)?;
    let before = if let Ok(previous) = u32::try_from(previous) {
        i64::from(previous) * 365 + i64::from(previous / 4 - previous / 100 + previous / 400)
    } else {
        previous
            .checked_mul(365)
            .ok_or(OVERFLOW)?
            .checked_add(previous.div_euclid(4))
            .ok_or(OVERFLOW)?
            .checked_sub(previous.div_euclid(100))
            .ok_or(OVERFLOW)?
            .checked_add(previous.div_euclid(400))
            .ok_or(OVERFLOW)?
    };
    before
        .checked_add(MONTH_STARTS[(month - 1) as usize])
        .ok_or(OVERFLOW)?
        .checked_add(i64::from(month > 2 && leap(year)))
        .ok_or(OVERFLOW)?
        .checked_add(day)
        .ok_or(OVERFLOW)
}

/// Decode a Gregorian day number into [year, month, day].
///
/// # Errors
/// Returns the calendar overflow error if subtracting one from value overflows.
/// The returned year may be outside Python's 1..=9999 range; Python constructors
/// validate that final range.
pub fn from_ordinal(value: i64) -> Result<[i64; 3], &'static str> {
    // March-based inverse of the Gregorian400year cycle; formulas documented
    // by Howard Hinnant (publicdomain):
    // https://howardhinnant.github.io/date_algorithms.html#civil_from_days
    // Split first so shifting January toMarch cannot overflow at either end
    // of the original signed64ordinal domain. All remaining indices are small.
    let number = value.checked_sub(1).ok_or(OVERFLOW)?;
    let mut era = number.div_euclid(146_097);
    let mut day_of_era = number.rem_euclid(146_097) as u32 + 306;
    if day_of_era >= 146_097 {
        day_of_era -= 146_097;
        era += 1;
    }
    let year_of_era =
        (day_of_era - day_of_era / 1460 + day_of_era / 36_524 - day_of_era / 146_096) / 365;
    let day_of_year = day_of_era - (365 * year_of_era + year_of_era / 4 - year_of_era / 100);
    let month_from_march = (5 * day_of_year + 2) / 153;
    let day = day_of_year - (153 * month_from_march + 2) / 5 + 1;
    let month = if month_from_march < 10 {
        month_from_march + 3
    } else {
        month_from_march - 9
    };
    let year = era * 400 + i64::from(year_of_era) + i64::from(month <= 2);
    Ok([year, i64::from(month), i64::from(day)])
}

/// Resolve the convenient high day-of-year selection on the shared calendar.
/// The public caller rejects days below one before entering this function.
pub fn year_day_ordinal(year: i64, day: i64) -> Result<i64, &'static str> {
    checked_ordinal(year, 1, 1)?
        .checked_add(day.min(365 + i64::from(leap(year))) - 1)
        .ok_or(OVERFLOW)
}

/// Prepare the checked January 1 ordinal and number of ISO weeks for the year.
pub fn iso_year_start(year: i64) -> Result<(i64, i64), &'static str> {
    let jan1 = checked_ordinal(year, 1, 1)?;
    let wd = jan1.checked_sub(1).ok_or(OVERFLOW)?.rem_euclid(7);
    Ok((jan1, 52 + i64::from(wd == 3 || (wd == 2 && leap(year)))))
}

/// Convert an already validated ISO week and weekday using their year's ordinal.
pub fn iso_ordinal_from_year_start(
    jan1: i64,
    week: i64,
    weekday: i64,
) -> Result<i64, &'static str> {
    let jan4 = jan1.checked_add(3).ok_or(OVERFLOW)?;
    let monday = jan4
        .checked_sub(jan4.checked_sub(1).ok_or(OVERFLOW)?.rem_euclid(7))
        .ok_or(OVERFLOW)?;
    monday
        .checked_add((week - 1) * 7 + weekday - 1)
        .ok_or(OVERFLOW)
}

/// Resolve an ISO week/day using the actual last week and convenient high limits.
/// The public caller validates positive week/day; wide years remain supported.
pub fn iso_ordinal(year: i64, week: i64, weekday: i64) -> Result<i64, &'static str> {
    let (jan1, last) = iso_year_start(year)?;
    iso_ordinal_from_year_start(jan1, week.min(last), weekday.min(7))
}

/// Add calendar values with checked i64 arithmetic.
///
/// # Errors
/// Returns the calendar overflow error when the sum is not representable.
fn add(left: i64, right: i64) -> Result<i64, &'static str> {
    left.checked_add(right).ok_or(OVERFLOW)
}

/// Add temporary calendar years using checked signed64 arithmetic.
///
/// # Errors
/// Rejects real signed64 addition overflow.
fn year_add(left: i64, right: i64) -> Result<i64, &'static str> {
    add(left, right)
}

/// Shift a normalized date by at most 27 days without an ordinal round trip.
///
/// Month must be1..=12, day1..=31 and offset-27..=27. Preserve the established
/// high-day fit; days1..=28 require no month-length lookup. Wide years retain
/// checked year carry; callers enforce final date bounds.
/// # Errors
/// Returns an error if crossing a year would overflow signed 64-bit storage.
#[inline(always)]
pub fn shift_small_days(
    mut year: i64,
    mut month: i64,
    mut day: i64,
    offset: i64,
) -> Result<[i64; 3], &'static str> {
    debug_assert!((1..=12).contains(&month));
    debug_assert!((1..=31).contains(&day));
    debug_assert!((-27..=27).contains(&offset));
    if day > 28 {
        day = day.min(days_in_month(year, month));
    }
    day += offset;
    if day < 1 {
        if month == 1 {
            year = year_add(year, -1)?;
            month = 12;
        } else {
            month -= 1;
        }
        day += days_in_month(year, month);
    } else if day > 28 {
        let length = days_in_month(year, month);
        if day > length {
            day -= length;
            if month == 12 {
                year = year_add(year, 1)?;
                month = 1;
            } else {
                month += 1;
            }
        }
    }
    Ok([year, month, day])
}

/// Select the destination month once, clamp its legal day intent, then move days.
/// Input/selection months and days have already passed their public ranges.
/// Output capacity belongs to the scalar or array caller, not this calendar.
pub fn move_date(
    date: [i64; 3],
    months: i128,
    days: i128,
    month: Option<i64>,
    day: Option<i64>,
) -> Result<[i64; 3], &'static str> {
    let total = i128::from(date[0]) * 12 + i128::from(month.unwrap_or(date[1])) - 1 + months;
    let year = i64::try_from(total.div_euclid(12)).map_err(|_| OVERFLOW)?;
    let month = (total.rem_euclid(12) + 1) as i64;
    let day = day.unwrap_or(date[2]);
    let day = if day > 28 {
        day.min(days_in_month(year, month))
    } else {
        day
    };
    if days == 0 {
        return Ok([year, month, day]);
    }
    if (-27..=27).contains(&days) {
        return shift_small_days(year, month, day, days as i64);
    }
    let ordinal = crate::civil::ordinal(i128::from(year), month as u8, day as u8)?
        .checked_add(days)
        .ok_or(OVERFLOW)?;
    from_ordinal(i64::try_from(ordinal).map_err(|_| OVERFLOW)?)
}

/// Repeated local time prefers the source actual offset, then the earlier instant.
pub fn calendar_repeat(wall: i128, source_offset: i128, first: i128, second: i128) -> i128 {
    if wall - second == source_offset {
        second
    } else {
        first
    }
}
/// Select the real-gap direction from source offset, then civil movement.
pub fn calendar_gap_forward(
    wall: i128,
    source_wall: i128,
    source_offset: i128,
    before: i128,
    after: i128,
) -> bool {
    if source_offset == before {
        true
    } else if source_offset == after {
        false
    } else {
        wall >= source_wall
    }
}

/// Gap alternatives remain in the explicitly selected local calendar day.
pub fn calendar_gap_targets(wall: i128, gap: i128, forward: bool) -> [Option<i128>; 2] {
    const DAY: i128 = 86_400_000_000_000;
    let day = wall.div_euclid(DAY);
    let preferred = if forward { gap } else { -gap };
    [wall.checked_add(preferred), wall.checked_sub(preferred)]
        .map(|value| value.filter(|v| v.div_euclid(DAY) == day))
}

/// Apply an exact Delta and project only at a builtin date/datetime exit.
/// The common civil kernel retains nanoseconds; this adapter deliberately returns
/// standard microsecond parts for datetime or the containing day for date.
/// # Preconditions
/// Source fields are already valid. Callers obtain them from real
/// date/datetime native storage. NumPy sources use their own checked ns boundary.
#[inline(always)]
pub fn apply(
    value: &crate::delta::value::DeltaValue,
    input: [i64; 7],
    sign: i64,
    datetime: bool,
) -> Result<([i64; 7], bool), &'static str> {
    if !datetime {
        let (year, month, day) = crate::civil::apply_midnight(
            value,
            (i128::from(input[0]), input[1] as u8, input[2] as u8),
            sign,
        )?;
        let result = [
            i64::try_from(year).map_err(|_| OVERFLOW)?,
            i64::from(month),
            i64::from(day),
            0,
            0,
            0,
            0,
        ];
        return Ok((result, result == input));
    }
    apply_datetime(value, input, sign)
}

/// Apply a single borrowed Delta to valid datetime parts without building a batch.
#[inline(always)]
pub fn apply_datetime(
    value: &DeltaValue,
    input: [i64; 7],
    sign: i64,
) -> Result<([i64; 7], bool), &'static str> {
    DeltaPath::classify(value, sign)?.apply(value, sign, input)
}

/// Immutable datetime operation. The direction is shared by every narrow and wide path.
#[derive(Clone, Copy)]
pub struct PreparedDelta {
    value: DeltaValue,
    sign: i64,
    path: DeltaPath,
}

/// Whole-hour clock before direction is applied, paired with the already signed date move.
#[derive(Clone, Copy)]
pub struct PreparedHours {
    hours: i64,
    relative_date: Option<crate::civil::RelativeDateMove>,
}

#[derive(Clone, Copy)]
enum DeltaPath {
    Identity,
    SmallDays,
    WholeHour(PreparedHours),
    WholeSecond(i64),
    General,
}

impl PreparedDelta {
    /// Prepare addition (+1) or subtraction (-1) once for valid datetime fields.
    pub fn new(value: DeltaValue, sign: i64) -> Result<Self, &'static str> {
        let path = DeltaPath::classify(&value, sign)?;
        Ok(Self { value, sign, path })
    }

    /// Borrow the original immutable operand for exact civil arithmetic.
    pub fn value(&self) -> &DeltaValue {
        &self.value
    }

    /// Direction shared by narrow paths and wide fallbacks.
    pub fn sign(&self) -> i64 {
        self.sign
    }

    /// Borrow both parts of the prepared whole-hour operation.
    pub fn whole_hours(&self) -> Option<&PreparedHours> {
        match &self.path {
            DeltaPath::WholeHour(prepared) => Some(prepared),
            _ => None,
        }
    }

    /// Apply to valid Gregorian datetime parts and report whether they are unchanged.
    #[inline]
    pub fn apply(&self, input: [i64; 7]) -> Result<([i64; 7], bool), &'static str> {
        self.path.apply(&self.value, self.sign, input)
    }
}

impl DeltaPath {
    // Keep the single-use classification local to the caller. Only a batch
    // retains an owned DeltaValue and its direction across multiple rows.
    #[inline(always)]
    fn classify(value: &DeltaValue, sign: i64) -> Result<Self, &'static str> {
        if !matches!(sign, -1 | 1) {
            return Err(OVERFLOW);
        }
        let absolute = value.absolute();
        let clock = value.clock_ns();
        let path = if absolute.is_empty()
            && value.years == 0
            && value.months() == 0
            && clock == 0
            && (-27..=27).contains(&value.days)
        {
            if value.days == 0 {
                DeltaPath::Identity
            } else {
                DeltaPath::SmallDays
            }
        } else if absolute.replaces_clock() {
            DeltaPath::General
        } else if clock.is_multiple_of(3_600_000_000_000) {
            let relative_date = if absolute.is_empty() {
                crate::civil::RelativeDateMove::prepare(value, sign)
            } else {
                None
            };
            DeltaPath::WholeHour(PreparedHours {
                hours: (clock / 3_600_000_000_000) as i64,
                relative_date,
            })
        } else if clock.is_multiple_of(1_000_000_000) {
            DeltaPath::WholeSecond((clock / 1_000_000_000) as i64 * sign)
        } else {
            DeltaPath::General
        };
        Ok(path)
    }

    #[inline(always)]
    fn apply(
        &self,
        value: &DeltaValue,
        sign: i64,
        input: [i64; 7],
    ) -> Result<([i64; 7], bool), &'static str> {
        match self {
            DeltaPath::Identity => Ok((input, true)),
            DeltaPath::SmallDays => {
                let date = shift_small_days(input[0], input[1], input[2], sign * value.days)?;
                let unchanged = date == [input[0], input[1], input[2]];
                Ok((
                    [
                        date[0], date[1], date[2], input[3], input[4], input[5], input[6],
                    ],
                    unchanged,
                ))
            }
            DeltaPath::WholeHour(prepared) => apply_whole_hours(value, input, sign, prepared),
            DeltaPath::WholeSecond(seconds) => {
                let result = apply_seconds(value, input, sign, *seconds)?;
                Ok((result, result == input))
            }
            DeltaPath::General => {
                let result = apply_general(value, input, sign)?;
                Ok((result, result == input))
            }
        }
    }
}

#[inline(never)]
fn apply_seconds(
    value: &DeltaValue,
    input: [i64; 7],
    sign: i64,
    seconds: i64,
) -> Result<[i64; 7], &'static str> {
    let clock = input[3] * 3600 + input[4] * 60 + input[5] + seconds;
    let [year, month, day] = resolve_date(
        value,
        [input[0], input[1], input[2]],
        sign,
        clock.div_euclid(86_400),
    )?;
    let clock = clock.rem_euclid(86_400);
    Ok([
        year,
        month,
        day,
        clock / 3600,
        clock / 60 % 60,
        clock % 60,
        input[6],
    ])
}

#[inline(never)]
fn apply_general(value: &DeltaValue, input: [i64; 7], sign: i64) -> Result<[i64; 7], &'static str> {
    let civil = crate::civil::CivilNs {
        year: i128::from(input[0]),
        month: input[1] as u8,
        day: input[2] as u8,
        clock_ns: ((input[3] * 3600 + input[4] * 60 + input[5]) * 1_000_000_000 + input[6] * 1000)
            as u64,
    };
    crate::civil::project_microseconds(crate::civil::apply(value, civil, sign)?)
}

// Both hours are canonical (0..=23), so the sum lies in -23..=46.
#[inline(always)]
fn hour_carry(hour: i64) -> (i64, i64) {
    if hour >= 24 {
        (hour - 24, 1)
    } else if hour < 0 {
        (hour + 24, -1)
    } else {
        (hour, 0)
    }
}

#[inline(always)]
fn apply_whole_hours(
    value: &DeltaValue,
    input: [i64; 7],
    sign: i64,
    prepared: &PreparedHours,
) -> Result<([i64; 7], bool), &'static str> {
    let (hour, carry) = hour_carry(input[3] + sign * prepared.hours);
    let date = [input[0], input[1], input[2]];
    let shifted = match prepared
        .relative_date
        .as_ref()
        .and_then(|relative| relative.apply(date, carry))
    {
        Some(result) => result,
        None => resolve_date(value, date, sign, carry)?,
    };
    let unchanged = hour == input[3] && shifted == date;
    Ok((
        [
            shifted[0], shifted[1], shifted[2], hour, input[4], input[5], input[6],
        ],
        unchanged,
    ))
}

#[inline(never)]
fn resolve_date(
    value: &DeltaValue,
    date: [i64; 3],
    sign: i64,
    carry: i64,
) -> Result<[i64; 3], &'static str> {
    let (year, month, day) = crate::civil::apply_date(
        value,
        (i128::from(date[0]), date[1] as u8, date[2] as u8),
        sign,
        carry,
    )?;
    Ok([
        i64::try_from(year).map_err(|_| OVERFLOW)?,
        i64::from(month),
        i64::from(day),
    ])
}

/// Apply a proven whole-hour clock without decoding the same Delta per row.
/// # Preconditions
/// `prepared` belongs to this value and sign. Source fields are valid.
/// # Errors
/// Preserves checked calendar overflow; final object capacity belongs to callers.
#[inline(always)]
pub fn apply_hours(
    value: &crate::delta::value::DeltaValue,
    input: [i64; 7],
    sign: i64,
    datetime: bool,
    prepared: &PreparedHours,
) -> Result<([i64; 7], bool), &'static str> {
    if datetime {
        return apply_whole_hours(value, input, sign, prepared);
    }
    let (_, carry) = hour_carry(sign * prepared.hours);
    let mut result = input;
    result[..3].copy_from_slice(&resolve_date(
        value,
        [input[0], input[1], input[2]],
        sign,
        carry,
    )?);
    Ok((result, result == input))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn single_and_prepared_datetime_boundaries() {
        use crate::delta::value::{AbsoluteField, AbsoluteFields, NS_PER_DAY};
        const HOUR: i128 = 3_600_000_000_000;
        let check = |value: DeltaValue, sign, input, expected| {
            let outcome = Ok((expected, expected == input));
            assert_eq!(apply(&value, input, sign, true), outcome);
            assert_eq!(
                PreparedDelta::new(value, sign).unwrap().apply(input),
                outcome
            );
        };
        let delta =
            |months, ns| DeltaValue::from_totals(months, ns, AbsoluteFields::EMPTY).unwrap();
        let midnight = [2024, 3, 1, 0, 0, 0, 0];
        check(DeltaValue::ZERO, 1, midnight, midnight);
        check(delta(0, HOUR), -1, midnight, [2024, 2, 29, 23, 0, 0, 0]);
        check(
            delta(1, 2 * HOUR),
            1,
            [2024, 1, 31, 23, 2, 3, 4],
            [2024, 3, 1, 1, 2, 3, 4],
        );
        check(
            delta(0, 27 * NS_PER_DAY + HOUR),
            1,
            [2024, 2, 1, 23, 0, 0, 0],
            [2024, 2, 29, 0, 0, 0, 0],
        );
        check(
            delta(0, 27 * NS_PER_DAY + HOUR),
            -1,
            midnight,
            [2024, 2, 2, 23, 0, 0, 0],
        );
        check(
            delta(0, 28 * NS_PER_DAY),
            1,
            midnight,
            [2024, 3, 29, 0, 0, 0, 0],
        );
        check(
            delta(0, 27 * NS_PER_DAY),
            -1,
            midnight,
            [2024, 2, 3, 0, 0, 0, 0],
        );
        check(
            delta(0, 1_000_000_000),
            -1,
            midnight,
            [2024, 2, 29, 23, 59, 59, 0],
        );
        check(delta(0, 500), 1, midnight, midnight);
        check(delta(0, 1500), 1, midnight, [2024, 3, 1, 0, 0, 0, 2]);
        check(
            delta(0, 501),
            1,
            [9999, 12, 31, 23, 59, 59, 999_999],
            [10000, 1, 1, 0, 0, 0, 0],
        );
        let mut absolute = delta(0, HOUR);
        absolute
            .set_absolute_field(AbsoluteField::Weekday, Some(0))
            .unwrap();
        check(absolute, 1, midnight, [2024, 2, 26, 1, 0, 0, 0]);
        absolute
            .set_absolute_field(AbsoluteField::Hour, Some(0))
            .unwrap();
        check(
            absolute,
            1,
            [2024, 3, 1, 12, 0, 0, 0],
            [2024, 2, 26, 1, 0, 0, 0],
        );
        assert_eq!(
            apply(&delta(0, HOUR), midnight, -1, false).unwrap().0,
            [2024, 2, 29, 0, 0, 0, 0]
        );
    }

    #[test]
    fn whole_hour_wide_year_cancellation_and_overflow() {
        use crate::delta::value::AbsoluteFields;
        let minimum = DeltaValue::from_canonical(i64::MIN, 0, 0, 0, AbsoluteFields::EMPTY);
        let source = [i64::MIN, 1, 1, 0, 0, 0, 0];
        let expected = Ok(([0, 1, 1, 0, 0, 0, 0], false));
        let prepared = PreparedDelta::new(minimum, -1).unwrap();
        assert_eq!(apply(&minimum, source, -1, true), expected);
        assert_eq!(prepared.apply(source), expected);
        let ordinary = [2024, 1, 1, 0, 0, 0, 0];
        assert_eq!(apply(&minimum, ordinary, -1, true), Err(OVERFLOW));
        assert_eq!(prepared.apply(ordinary), Err(OVERFLOW));
        let days = DeltaValue::from_canonical(0, 0, i64::MIN, 0, AbsoluteFields::EMPTY);
        let forward = apply(&days, ordinary, -1, true).unwrap().0;
        assert!(forward[0] > 9999);
        assert_eq!(
            PreparedDelta::new(days, 1)
                .unwrap()
                .apply(forward)
                .unwrap()
                .0,
            ordinary
        );
    }

    #[test]
    fn prepared_subtraction_keeps_direction_across_fallback() {
        use crate::delta::value::{AbsoluteField, AbsoluteFields, NS_PER_DAY};
        let march = [2024, 3, 1, 0, 0, 0, 0];
        let hour = DeltaValue::from_totals(0, 3_600_000_000_000, AbsoluteFields::EMPTY).unwrap();
        assert_eq!(
            PreparedDelta::new(hour, -1)
                .unwrap()
                .apply(march)
                .unwrap()
                .0,
            [2024, 2, 29, 23, 0, 0, 0]
        );
        let month = DeltaValue::from_totals(1, 28 * NS_PER_DAY, AbsoluteFields::EMPTY).unwrap();
        let prepared = PreparedDelta::new(month, -1).unwrap();
        assert!(matches!(
            prepared.path,
            DeltaPath::WholeHour(PreparedHours {
                hours: 0,
                relative_date: Some(_)
            })
        ));
        assert_eq!(
            prepared.apply([2024, 3, 31, 0, 0, 0, 0]).unwrap().0,
            [2024, 2, 1, 0, 0, 0, 0]
        );
        let mut reset = hour;
        reset
            .set_absolute_field(AbsoluteField::Hour, Some(0))
            .unwrap();
        let prepared = PreparedDelta::new(reset, -1).unwrap();
        assert!(matches!(prepared.path, DeltaPath::General));
        assert_eq!(
            prepared.apply([2024, 3, 1, 12, 0, 0, 0]).unwrap().0,
            [2024, 2, 29, 23, 0, 0, 0]
        );
        let ns = DeltaValue::from_totals(0, 1, AbsoluteFields::EMPTY).unwrap();
        assert_eq!(
            apply(&ns, [2024, 1, 1, 0, 0, 0, 0], -1, false).unwrap().0,
            [2023, 12, 31, 0, 0, 0, 0]
        );
    }

    #[test]
    fn complete_gregorian_cycles_cancel_before_ordinal_narrowing() {
        for date in [[0, 2, 29], [2024, 1, 31], [2024, 2, 29]] {
            for cycles in [-100_000_000_000_000i128, -1, 1, 100_000_000_000_000] {
                assert_eq!(
                    move_date(date, 4800 * cycles, -146_097 * cycles, None, None).unwrap(),
                    date,
                );
            }
        }
    }
    #[test]
    fn borrowed_hours_preserve_clamping_carry_and_direction() {
        use crate::delta::value::{AbsoluteField, AbsoluteFields, NS_PER_DAY};
        let january = [2024, 1, 31, 23, 0, 0, 0];
        let march = [2024, 3, 31, 1, 0, 0, 0];
        for (input, months, days, hours, sign, day, expected) in [
            (january, 1, 0, 0, 1, None, [2024, 2, 29, 23, 0, 0, 0]),
            (january, 1, 0, 2, 1, None, [2024, 3, 1, 1, 0, 0, 0]),
            (january, 0, 27, 2, 1, None, [2024, 2, 28, 1, 0, 0, 0]),
            (march, 0, 27, 2, -1, None, [2024, 3, 3, 23, 0, 0, 0]),
            (march, 1, 0, 0, -1, None, [2024, 2, 29, 1, 0, 0, 0]),
            (march, 1, 0, 2, -1, None, [2024, 2, 28, 23, 0, 0, 0]),
            (
                [2023, 2, 1, 0, 0, 0, 0],
                0,
                0,
                2,
                1,
                Some(31),
                [2023, 2, 28, 2, 0, 0, 0],
            ),
        ] {
            let mut absolute = AbsoluteFields::EMPTY;
            absolute.set(AbsoluteField::Day, day).unwrap();
            let value = DeltaValue::from_totals(
                months,
                days * NS_PER_DAY + hours * 3_600_000_000_000,
                absolute,
            )
            .unwrap();
            let delta = PreparedDelta::new(value, sign).unwrap();
            let prepared = delta.whole_hours().unwrap();
            assert_eq!(prepared.relative_date.is_some(), day.is_none());
            if days == 27 {
                let date = [input[0], input[1], input[2]];
                assert_eq!(
                    prepared.relative_date.as_ref().unwrap().apply(date, sign),
                    None
                );
            }
            let result = apply_hours(&value, input, sign, true, prepared);
            assert_eq!(result, Ok((expected, false)));
            assert_eq!(result, delta.apply(input));
            let midnight = [input[0], input[1], input[2], 0, 0, 0, 0];
            assert_eq!(
                apply_hours(&value, midnight, sign, false, prepared),
                apply(&value, midnight, sign, false)
            );
        }
    }

    #[test]
    fn borrowed_hours_check_tick_and_year_capacity() {
        use crate::civil::apply_fixed_hours_tick;
        use crate::delta::value::AbsoluteFields;
        use crate::epoch::Unit;
        let value = DeltaValue::from_totals(0, 3_600_000_000_000, AbsoluteFields::EMPTY).unwrap();
        let delta = PreparedDelta::new(value, 1).unwrap();
        let shift = |tick| {
            apply_fixed_hours_tick(
                tick,
                Unit::Nanosecond,
                0,
                &value,
                delta.whole_hours().unwrap(),
                1,
            )
        };
        assert_eq!(shift(i64::MIN), Ok(i64::MIN + 3_600_000_000_000));
        assert_eq!(
            shift(i64::MAX),
            Err("date is outside the requested unit; explicitly choose a coarser unit")
        );

        let value =
            DeltaValue::from_totals(i128::from(i64::MIN) * 12, 0, AbsoluteFields::EMPTY).unwrap();
        let delta = PreparedDelta::new(value, -1).unwrap();
        let prepared = delta.whole_hours().unwrap();
        assert!(prepared.relative_date.is_none());
        let input = [2024, 1, 1, 0, 0, 0, 0];
        assert_eq!(
            apply_hours(&value, input, -1, true, prepared),
            Err(OVERFLOW)
        );
        assert_eq!(delta.apply(input), Err(OVERFLOW));
        assert_eq!(
            apply_hours(&value, input, -1, false, prepared),
            Err(OVERFLOW)
        );
    }

    #[test]
    fn whole_hour_change_flag_matches_all_result_fields() {
        use crate::delta::value::{AbsoluteField as F, AbsoluteFields, DeltaValue};
        for total_months in [-13, -1, 0, 1, 13] {
            for relative_hours in [-25, -1, 0, 1, 25] {
                for selection in [None, Some(31)] {
                    let mut absolute = AbsoluteFields::EMPTY;
                    absolute.set(F::Day, selection).unwrap();
                    let value = DeltaValue::from_totals(
                        total_months,
                        relative_hours * 3_600_000_000_000,
                        absolute,
                    )
                    .unwrap();

                    for day in [1, 28, 29] {
                        for hour in [0, 23] {
                            let input = [2024, 2, day, hour, 17, 39, 123_456];
                            for sign in [-1, 1] {
                                let delta = PreparedDelta::new(value, sign).unwrap();
                                let Some(hours) = delta.whole_hours() else {
                                    assert_eq!(delta.apply(input), Ok((input, true)));
                                    continue;
                                };
                                for datetime in [false, true] {
                                    let (result, unchanged) =
                                        apply_hours(&value, input, sign, datetime, hours).unwrap();
                                    if datetime {
                                        assert_eq!(delta.apply(input), Ok((result, unchanged)));
                                    }
                                    assert_eq!(unchanged, result == input);
                                    assert_eq!(result[4..], input[4..]);
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    #[test]
    fn direct_year_position_matches_independent_month_totals() {
        for (year, leap_year) in [
            (0, true),
            (-4, true),
            (-1, false),
            (1900, false),
            (2000, true),
            (2100, false),
        ] {
            let lengths = [
                31,
                28 + i64::from(leap_year),
                31,
                30,
                31,
                30,
                31,
                31,
                30,
                31,
                30,
                31,
            ];
            let mut before = 0;
            for (index, length) in lengths.into_iter().enumerate() {
                assert_eq!(day_of_year(year, index as i64 + 1, 1), before + 1);
                assert_eq!(day_of_year(year, index as i64 + 1, length), before + length);
                before += length;
            }
            assert_eq!(before, if leap_year { 366 } else { 365 });
        }
    }

    #[test]
    fn gregorian_centuries_and_known_ordinals() {
        assert!(!leap(1900));
        assert!(leap(2000));
        for (ymd, expected) in [
            ([1, 1, 1], 1),
            ([1970, 1, 1], 719_163),
            ([2000, 2, 29], 730_179),
            ([9999, 12, 31], 3_652_059),
            ([0, 12, 31], 0),
            ([-1, 12, 31], -366),
        ] {
            assert_eq!(ordinal(ymd[0], ymd[1], ymd[2]), expected);
            assert_eq!(from_ordinal(expected).unwrap(), ymd);
        }
    }
    #[test]
    fn ordinal_clamps_month_end_before_adding_days() {
        assert_eq!(ordinal(2023, 2, 31), ordinal(2023, 2, 28));
        assert_eq!(
            from_ordinal(ordinal(2023, 2, 31) + 1).unwrap(),
            [2023, 3, 1]
        );
    }
    #[test]
    fn ordinal_decoder_matches_independent_gregorian_cycle_and_extreme_literals() {
        // Expected dates come from a literal month table and an increasing
        // ordinal counter, independently of this decoder and ordinal().
        let month_lengths = [31_i64, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
        let mut number = 1_i64;
        for year in 1_i64..=400 {
            let is_leap = year % 4 == 0 && (year % 100 != 0 || year % 400 == 0);
            for month in 1_i64..=12 {
                let days = month_lengths[(month - 1) as usize] + i64::from(month == 2 && is_leap);
                for day in 1..=days {
                    for cycle in [
                        -50_000_000_000_i64,
                        -1_000_000,
                        -1,
                        0,
                        24,
                        1_000_000,
                        50_000_000_000,
                    ] {
                        assert_eq!(
                            from_ordinal(number + cycle * 146_097).unwrap(),
                            [year + cycle * 400, month, day]
                        );
                    }
                    number += 1;
                }
            }
        }
        assert_eq!(number, 146_098);
        // Literal values independently generated by CPython's proleptic
        // Gregorian oracle, including both signed64 endpoints of the domain.
        for (number, expected) in [
            (-9223372036854775807_i64, [-25252734927766554, 6, 7]),
            (-9223372036854775806_i64, [-25252734927766554, 6, 8]),
            (-9223372036854629711_i64, [-25252734927766154, 6, 6]),
            (-146098_i64, [-400, 12, 30]),
            (-146097_i64, [-400, 12, 31]),
            (-146096_i64, [-399, 1, 1]),
            (-367_i64, [-1, 12, 30]),
            (-366_i64, [-1, 12, 31]),
            (-365_i64, [0, 1, 1]),
            (-1_i64, [0, 12, 30]),
            (0_i64, [0, 12, 31]),
            (1_i64, [1, 1, 1]),
            (59_i64, [1, 2, 28]),
            (60_i64, [1, 3, 1]),
            (61_i64, [1, 3, 2]),
            (36524_i64, [100, 12, 31]),
            (36525_i64, [101, 1, 1]),
            (73048_i64, [200, 12, 31]),
            (109572_i64, [300, 12, 31]),
            (146096_i64, [400, 12, 30]),
            (146097_i64, [400, 12, 31]),
            (146098_i64, [401, 1, 1]),
            (9223372036854629710_i64, [25252734927766155, 7, 27]),
            (9223372036854775806_i64, [25252734927766555, 7, 26]),
            (9223372036854775807_i64, [25252734927766555, 7, 27]),
        ] {
            assert_eq!(from_ordinal(number).unwrap(), expected);
        }
        assert!(from_ordinal(i64::MIN).is_err());
    }

    #[test]
    fn ordinal_extreme_is_rejected() {
        assert!(from_ordinal(i64::MIN).is_err());
    }

    #[test]
    fn small_day_shifts_match_gregorian_ordinals_and_keep_year_limits() {
        use crate::delta::value::{AbsoluteField, AbsoluteFields, DeltaValue, NS_PER_DAY};
        let mut fields = DeltaValue::ZERO;
        for year in [-1, 0, 1, 1900, 2000, 2024, 9999] {
            for month in 1..=12 {
                for day in [1, 28, days_in_month(year, month)] {
                    for shift in -27..=27 {
                        if shift == 0 {
                            continue;
                        }
                        fields = DeltaValue::from_totals(
                            0,
                            i128::from(shift) * NS_PER_DAY,
                            AbsoluteFields::EMPTY,
                        )
                        .unwrap();
                        let (actual, _) =
                            apply(&fields, [year, month, day, 0, 0, 0, 0], 1, false).unwrap();
                        let expected = from_ordinal(ordinal(year, month, day) + shift).unwrap();
                        assert_eq!(&actual[..3], &expected);
                    }
                }
            }
        }
        fields.days = 1;
        assert!(apply(&fields, [i64::MAX, 12, 31, 0, 0, 0, 0], 1, false).is_err());
        fields.days = -1;
        assert!(apply(&fields, [i64::MIN, 1, 1, 0, 0, 0, 0], 1, false).is_err());
        // Absolute day31 first clamps to February's last valid day.
        fields.days = 1;
        fields
            .set_absolute_field(AbsoluteField::Day, Some(31))
            .unwrap();
        assert_eq!(
            apply(&fields, [2023, 2, 10, 0, 0, 0, 0], 1, false)
                .unwrap()
                .0,
            [2023, 3, 1, 0, 0, 0, 0]
        );
    }
    #[test]
    fn whole_second_adapter_matches_independent_wide_tick_calendar() {
        use crate::delta::value::{AbsoluteField as F, AbsoluteFields, DeltaValue, NS_PER_DAY};
        for year in [-1, 0, 1, 2024, 9999, 1_000_000] {
            for month in [1, 2, 12] {
                for day in [1, days_in_month(year, month)] {
                    for source_second in [0_i64, 86_399] {
                        for micros in [0, 999_999] {
                            for seconds in [-86_401_i64, -7_200, -1, 0, 1, 7_200, 86_401] {
                                for months in [-13_i128, 0, 13] {
                                    for sign in [-1_i64, 1] {
                                        for choice in 0..4 {
                                            let mut absolute = AbsoluteFields::EMPTY;
                                            match choice {
                                                1 => {
                                                    absolute.set(F::Month, Some(2)).unwrap();
                                                    absolute.set(F::Day, Some(31)).unwrap();
                                                }
                                                2 => {
                                                    absolute.set(F::Year, Some(1)).unwrap();
                                                }
                                                3 => {
                                                    absolute.set(F::Weekday, Some(6)).unwrap();
                                                }
                                                _ => {}
                                            }
                                            let delta = DeltaValue::from_totals(
                                                months,
                                                i128::from(seconds) * 1_000_000_000,
                                                absolute,
                                            )
                                            .unwrap();
                                            for datetime in [false, true] {
                                                let input = [
                                                    year,
                                                    month,
                                                    day,
                                                    if datetime { source_second / 3600 } else { 0 },
                                                    if datetime {
                                                        source_second / 60 % 60
                                                    } else {
                                                        0
                                                    },
                                                    if datetime { source_second % 60 } else { 0 },
                                                    if datetime { micros } else { 0 },
                                                ];
                                                let source_year =
                                                    absolute.get(F::Year).unwrap_or(year);
                                                let source_month =
                                                    absolute.get(F::Month).unwrap_or(month);
                                                let selected_day =
                                                    absolute.get(F::Day).unwrap_or(day);
                                                let total_months = i128::from(source_year) * 12
                                                    + i128::from(source_month)
                                                    - 1
                                                    + i128::from(sign) * months;
                                                let expected_year =
                                                    total_months.div_euclid(12) as i64;
                                                let expected_month =
                                                    (total_months.rem_euclid(12) + 1) as i64;
                                                let source_ns = if datetime {
                                                    i128::from(source_second) * 1_000_000_000
                                                        + i128::from(micros) * 1000
                                                } else {
                                                    0
                                                };
                                                let total_ns = source_ns
                                                    + i128::from(sign)
                                                        * i128::from(seconds)
                                                        * 1_000_000_000;
                                                let mut number = i128::from(ordinal(
                                                    expected_year,
                                                    expected_month,
                                                    selected_day,
                                                )) + total_ns
                                                    .div_euclid(NS_PER_DAY);
                                                if let Some(weekday) = absolute.get(F::Weekday) {
                                                    number += i128::from(weekday)
                                                        - (number - 1).rem_euclid(7);
                                                }
                                                let [y, m, d] =
                                                    from_ordinal(number as i64).unwrap();
                                                let second = (total_ns.rem_euclid(NS_PER_DAY)
                                                    / 1_000_000_000)
                                                    as i64;
                                                let expected = [
                                                    y,
                                                    m,
                                                    d,
                                                    if datetime { second / 3600 } else { 0 },
                                                    if datetime { second / 60 % 60 } else { 0 },
                                                    if datetime { second % 60 } else { 0 },
                                                    if datetime { micros } else { 0 },
                                                ];
                                                assert_eq!(
                                                    apply(&delta, input, sign, datetime).unwrap().0,
                                                    expected,
                                                    "source={input:?} seconds={seconds} months={months} sign={sign} selection={choice}"
                                                );
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
