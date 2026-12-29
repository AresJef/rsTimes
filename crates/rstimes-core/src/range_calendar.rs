//! Integer calendar frequencies, independent of pandas versions and date objects.
use crate::epoch::Unit;

const NS_DAY: i128 = 86_400_000_000_000;
const OVERFLOW: &str = "date_range calendar arithmetic overflow";

#[derive(Clone)]
/// Working weekdays and explicit dates excluded from a business calendar.
pub struct Business {
    /// Active weekdays indexed from Monday.
    pub mask: [bool; 7],
    /// Sorted epoch-day coordinates of excluded dates.
    pub holidays: Vec<i64>,
}
impl Business {
    /// Return the Monday-zero weekday of an epoch day.
    #[inline]
    pub fn weekday(day: i128) -> usize {
        ((day.rem_euclid(7) + 3) % 7) as usize
    }
    /// Check whether a day is part of this business calendar.
    #[inline]
    pub fn valid(&self, day: i64) -> bool {
        self.mask[Self::weekday(i128::from(day))] && self.holidays.binary_search(&day).is_err()
    }
    /// Find the next valid business day in the given direction.
    #[inline]
    pub fn roll(&self, mut day: i64, direction: i64) -> Result<i64, &'static str> {
        if direction == 0 || !self.mask.iter().any(|&active| active) {
            return Err("business roll requires a direction and an active weekday");
        }
        while !self.valid(day) {
            day = day.checked_add(direction).ok_or(OVERFLOW)?;
        }
        Ok(day)
    }
    #[inline]
    fn before(&self, day: i128) -> i128 {
        let full = day.div_euclid(7);
        let rest = day.rem_euclid(7) as usize;
        let count = self.mask.iter().filter(|v| **v).count() as i128;
        let weekdays = (0..rest).filter(|i| self.mask[(i + 3) % 7]).count() as i128;
        let holidays = if day > i128::from(i64::MAX) {
            self.holidays.len()
        } else if day <= i128::from(i64::MIN) {
            0
        } else {
            self.holidays.partition_point(|v| i128::from(*v) < day)
        };
        full * count + weekdays - holidays as i128
    }
    /// Move by a signed number of valid business days.
    #[inline]
    pub fn shift(&self, mut day: i64, mut count: i64) -> Result<i64, &'static str> {
        if !self.valid(day) {
            let direction = if count < 0 { -1 } else { 1 };
            day = self.roll(day, direction)?;
            if count != 0 {
                count = count.checked_sub(direction).ok_or(OVERFLOW)?;
            }
        }
        if count == 0 {
            return Ok(day);
        }
        let target = self.before(i128::from(day)) + i128::from(count);
        let span = i128::from(count).abs() * 7 + self.holidays.len() as i128 * 7 + 14;
        let mut low = i128::from(day) - span;
        let mut high = i128::from(day) + span;
        while low < high {
            let middle = low + (high - low) / 2;
            if self.before(middle + 1) > target {
                high = middle;
            } else {
                low = middle + 1;
            }
        }
        i64::try_from(low).map_err(|_| OVERFLOW)
    }
}

#[derive(Clone)]
/// Native calendar or clock stepping rule.
pub enum Kind {
    /// Fixed nanoseconds per base step.
    Fixed(i128),
    /// Whole local days.
    Days,
    /// Weeks with an optional anchored weekday.
    Week(Option<i64>),
    /// Business days from the configured calendar.
    Business {
        /// Whether this is an explicit custom business calendar.
        custom: bool,
    },
    /// Monthly, quarterly or annual calendar boundaries.
    Boundary {
        /// Number of months per step.
        stride: i64,
        /// Month residue used to anchor the calendar cycle.
        anchor: i64,
        /// Whether to select the start rather than the end.
        start: bool,
        /// Whether to move the boundary to a business day.
        business: bool,
    },
    /// First or last day of a custom business month.
    CustomBusinessMonth {
        /// Whether to select the first working day.
        start: bool,
    },
    /// A pair of anchors per calendar month.
    Semi {
        /// Whether to use the start form of the semi-month offset.
        start: bool,
        /// Day of month of the interior anchor.
        day: i64,
    },
    /// Weekday occurrence within a calendar month.
    WeekOfMonth {
        /// Monday-zero weekday to select.
        weekday: i64,
        /// Zero-based weekly occurrence.
        week: i64,
        /// Whether to select the last occurrence.
        last: bool,
    },
}

#[derive(Clone)]
/// Prepared frequency and its calendar operands.
pub struct Frequency {
    /// Stepping rule.
    pub kind: Kind,
    /// Signed frequency multiplier.
    pub n: i64,
    /// Whether to reset the local time of day to midnight.
    pub normalize: bool,
    /// Additional signed nanoseconds applied after the date step.
    pub offset: i128,
    /// Working calendar used by business-day rules.
    pub business: Business,
}

fn split(value: i128) -> Result<(i64, i128), &'static str> {
    Ok((
        i64::try_from(value.div_euclid(NS_DAY)).map_err(|_| OVERFLOW)?,
        value.rem_euclid(NS_DAY),
    ))
}
fn fields(day: i64) -> Result<[i64; 3], &'static str> {
    crate::calendar::from_ordinal(day.checked_add(719_163).ok_or(OVERFLOW)?)
}
fn month_day(month: i64, day: i64) -> Result<i64, &'static str> {
    crate::calendar::checked_ordinal(month.div_euclid(12), month.rem_euclid(12) + 1, day)?
        .checked_sub(719_163)
        .ok_or(OVERFLOW)
}
fn month_index(year: i64, month: i64) -> Result<i64, &'static str> {
    year.checked_mul(12)
        .and_then(|v| v.checked_add(month - 1))
        .ok_or(OVERFLOW)
}

impl Frequency {
    fn point(&self, month: i64) -> Result<i64, &'static str> {
        let year = month.div_euclid(12);
        let m = month.rem_euclid(12) + 1;
        let length = crate::calendar::days_in_month(year, m);
        match self.kind {
            Kind::Boundary {
                start, business, ..
            } => {
                let day = month_day(month, if start { 1 } else { length })?;
                if business {
                    self.business.roll(day, if start { 1 } else { -1 })
                } else {
                    Ok(day)
                }
            }
            Kind::WeekOfMonth {
                weekday,
                week,
                last,
            } => {
                if last {
                    let end = month_day(month, length)?;
                    end.checked_sub(
                        (Business::weekday(i128::from(end)) as i64 - weekday).rem_euclid(7),
                    )
                    .ok_or(OVERFLOW)
                } else {
                    let first = month_day(month, 1)?;
                    first
                        .checked_add(
                            (weekday - Business::weekday(i128::from(first)) as i64).rem_euclid(7)
                                + week * 7,
                        )
                        .ok_or(OVERFLOW)
                }
            }
            _ => Err("frequency does not have a monthly anchor"),
        }
    }
    fn month_stride(&self) -> i64 {
        if let Kind::Boundary { stride, .. } = self.kind {
            stride
        } else {
            1
        }
    }
    fn eligible_month(&self, month: i64, direction: i64) -> Result<i64, &'static str> {
        if let Kind::Boundary { stride, anchor, .. } = self.kind {
            let rest = (month - (anchor - 1)).rem_euclid(stride);
            month
                .checked_add(if rest == 0 {
                    0
                } else if direction > 0 {
                    stride - rest
                } else {
                    -rest
                })
                .ok_or(OVERFLOW)
        } else {
            Ok(month)
        }
    }
    /// Roll by the generation direction, independent of the multiplier magnitude.
    pub fn roll(&self, value: i128, direction: i64) -> Result<i128, &'static str> {
        let (day, clock) = split(value)?;
        if let Kind::CustomBusinessMonth { .. } = self.kind {
            // Backward rolling normalizes before the membership check and
            // step. Forward rolling keeps the supplied clock for the step.
            let (value, clock) = if self.normalize && direction < 0 {
                (i128::from(day) * NS_DAY, 0)
            } else {
                (value, clock)
            };
            if (!self.normalize || clock == 0) && self.apply(self.apply(value, 1)?, -1)? == value {
                return Ok(value);
            }
            return self.apply_calendar(value, direction);
        }
        let had_clock = clock != 0;
        // Forward workday rolling applies the offset to the original clock
        // before normalizing to midnight.
        let clock =
            if self.normalize && !(direction > 0 && matches!(self.kind, Kind::Business { .. })) {
                0
            } else {
                clock
            };
        let mut rolled = match self.kind {
            Kind::Fixed(_) | Kind::Days | Kind::Week(None) => day,
            Kind::Week(Some(weekday)) => {
                let wd = Business::weekday(i128::from(day)) as i64;
                day.checked_add(if direction > 0 {
                    (weekday - wd).rem_euclid(7)
                } else {
                    -(wd - weekday).rem_euclid(7)
                })
                .ok_or(OVERFLOW)?
            }
            Kind::Business { .. } => self.business.roll(day, direction)?,
            Kind::Semi { start, day: middle } => {
                let [y, m, d] = fields(day)?;
                let mut month = month_index(y, m)?;
                let last = crate::calendar::days_in_month(y, m);
                let candidates = if start { [1, middle] } else { [middle, last] };
                let target = if direction > 0 {
                    if d <= candidates[0] {
                        candidates[0]
                    } else if d <= candidates[1] {
                        candidates[1]
                    } else {
                        month = month.checked_add(1).ok_or(OVERFLOW)?;
                        if start { 1 } else { middle }
                    }
                } else if d >= candidates[1] {
                    candidates[1]
                } else if d >= candidates[0] {
                    candidates[0]
                } else {
                    month = month.checked_sub(1).ok_or(OVERFLOW)?;
                    if start {
                        middle
                    } else {
                        crate::calendar::days_in_month(
                            month.div_euclid(12),
                            month.rem_euclid(12) + 1,
                        )
                    }
                };
                month_day(month, target)?
            }
            _ => {
                let [y, m, _] = fields(day)?;
                let mut month = self.eligible_month(month_index(y, m)?, direction)?;
                let mut candidate = self.point(month)?;
                if (direction > 0 && candidate < day) || (direction < 0 && candidate > day) {
                    month = month
                        .checked_add(direction * self.month_stride())
                        .ok_or(OVERFLOW)?;
                    candidate = self.point(month)?;
                }
                candidate
            }
        };
        if self.normalize && had_clock && direction > 0 && rolled == day {
            rolled = self.advance_day(day, 1)?;
        }
        let result = i128::from(rolled)
            .checked_mul(NS_DAY)
            .and_then(|v| v.checked_add(clock))
            .ok_or(OVERFLOW)?;
        let result = if rolled != day {
            self.add_offset(result, clock)?
        } else {
            result
        };
        Ok(if self.normalize {
            result.div_euclid(NS_DAY) * NS_DAY
        } else {
            result
        })
    }
    // Only ordinary boundaries stay in their indexed month. In particular,
    // sparse working calendars can roll a boundary into a different month.
    pub(crate) fn stepper(
        &self,
        first: i128,
    ) -> impl FnMut(i128) -> Result<i128, &'static str> + '_ {
        let mut cursor = match self.kind {
            Kind::Boundary {
                stride: 1 | 3 | 12,
                business: false,
                ..
            } if self.offset == 0 && !self.normalize => {
                split(first).ok().and_then(|(day, clock)| {
                    let [year, month, _] = fields(day).ok()?;
                    let step = self.n.checked_mul(self.month_stride())?;
                    Some((month_index(year, month).ok()?, step, clock))
                })
            }
            _ => None,
        };
        move |current| {
            let Some((month, step, clock)) = &mut cursor else {
                return self.apply(current, 1);
            };
            *month = month.checked_add(*step).ok_or(OVERFLOW)?;
            Ok(i128::from(self.point(*month)?) * NS_DAY + *clock)
        }
    }

    fn advance_day(&self, day: i64, n: i64) -> Result<i64, &'static str> {
        let target = match self.kind {
            Kind::Days => day.checked_add(n).ok_or(OVERFLOW)?,
            Kind::Week(_) => day
                .checked_add(n.checked_mul(7).ok_or(OVERFLOW)?)
                .ok_or(OVERFLOW)?,
            Kind::Business { .. } => self.business.shift(day, n)?,
            Kind::CustomBusinessMonth { start } => self.advance_custom_month(day, n, start)?,
            Kind::Semi { start, day: middle } => {
                let [y, m, d] = fields(day)?;
                let month = month_index(y, m)?;
                let slot = if start {
                    i64::from(d >= middle)
                } else {
                    i64::from(d > middle)
                };
                let position = month
                    .checked_mul(2)
                    .and_then(|v| v.checked_add(slot))
                    .and_then(|v| v.checked_add(n))
                    .ok_or(OVERFLOW)?;
                let target = position.div_euclid(2);
                let slot = position.rem_euclid(2);
                let day = if start {
                    if slot == 0 { 1 } else { middle }
                } else if slot == 0 {
                    middle
                } else {
                    crate::calendar::days_in_month(target.div_euclid(12), target.rem_euclid(12) + 1)
                };
                month_day(target, day)?
            }
            _ => {
                let [y, m, _] = fields(day)?;
                let month = month_index(y, m)?
                    .checked_add(n.checked_mul(self.month_stride()).ok_or(OVERFLOW)?)
                    .ok_or(OVERFLOW)?;
                self.point(month)?
            }
        };
        Ok(target)
    }
    fn advance_custom_month(&self, day: i64, n: i64, start: bool) -> Result<i64, &'static str> {
        let [year, month, date] = fields(day)?;
        let current = month_index(year, month)?;
        let length = crate::calendar::days_in_month(year, month);
        let first = day.checked_sub(date - 1).ok_or(OVERFLOW)?;
        let edge = if start {
            first
        } else {
            day.checked_add(length - date).ok_or(OVERFLOW)?
        };
        let direction = if start { 1 } else { -1 };
        let anchor = self.business.roll(edge, direction)?;
        let anchor_date = match anchor.checked_sub(first) {
            Some(index) if (0..length).contains(&index) => index + 1,
            // A sparse work calendar can put the anchor in another month.
            // The frequency compares day-of-month even in that case.
            _ => fields(anchor)?[2],
        };
        let shift = if n > 0 && date < anchor_date {
            n - 1
        } else if n <= 0 && date > anchor_date {
            n + 1
        } else {
            n
        };
        if shift == 0 {
            return Ok(anchor);
        }
        let target = current.checked_add(shift).ok_or(OVERFLOW)?;
        let date = if start {
            1
        } else {
            crate::calendar::days_in_month(target.div_euclid(12), target.rem_euclid(12) + 1)
        };
        self.business.roll(month_day(target, date)?, direction)
    }
    /// Advance one whole frequency, keeping the full native clock and ns tail.
    pub fn apply(&self, value: i128, multiplier: i64) -> Result<i128, &'static str> {
        let n = self.n.checked_mul(multiplier).ok_or(OVERFLOW)?;
        if let Kind::Fixed(step) = self.kind {
            return step
                .checked_mul(i128::from(multiplier))
                .and_then(|v| value.checked_add(v))
                .ok_or(OVERFLOW);
        }
        if matches!(self.kind, Kind::Days) && !self.normalize && self.offset == 0 {
            // Moving a whole local day keeps the clock. Check the same
            // source and result day bounds as split and advance_day.
            const FIRST: i128 = (i64::MIN as i128) * NS_DAY;
            const LIMIT: i128 = (i64::MAX as i128 + 1) * NS_DAY;
            if !(FIRST..LIMIT).contains(&value) {
                return Err(OVERFLOW);
            }
            // A sum of two signed-64-bit day coordinates fits i128.
            let shifted = value + i128::from(n) * NS_DAY;
            return (FIRST..LIMIT)
                .contains(&shifted)
                .then_some(shifted)
                .ok_or(OVERFLOW);
        }
        self.apply_calendar(value, n)
    }
    fn apply_calendar(&self, value: i128, n: i64) -> Result<i128, &'static str> {
        let (day, clock) = split(value)?;
        let target = self.advance_day(day, n)?;
        let result = i128::from(target) * NS_DAY + clock;
        let shifted = self.add_offset(result, clock)?;
        Ok(if self.normalize {
            shifted.div_euclid(NS_DAY) * NS_DAY
        } else {
            shifted
        })
    }

    #[inline]
    fn add_offset(&self, value: i128, clock: i128) -> Result<i128, &'static str> {
        let offset = self.offset;
        if offset == 0 {
            return Ok(value);
        }
        let submicro = offset.rem_euclid(1_000);
        if submicro != 0 && matches!(self.kind, Kind::Business { custom: true }) {
            // CustomBusinessDay applies its offset to a microsecond wall clock.
            let effective = offset.checked_sub(submicro).ok_or(OVERFLOW)?;
            return value.checked_add(effective).ok_or(OVERFLOW);
        }
        let shifted = value.checked_add(offset).ok_or(OVERFLOW)?;
        if submicro != 0
            && !self.normalize
            && matches!(
                self.kind,
                Kind::Business { custom: false } | Kind::CustomBusinessMonth { .. }
            )
        {
            // The pinned timestamp offset restores the source tail if the
            // applied offset changed it. A whole microsecond never changes it.
            return shifted.checked_add(clock % 1_000).ok_or(OVERFLOW);
        }
        Ok(shifted)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn business_roll_requires_progress() {
        let mut business = Business {
            mask: [false; 7],
            holidays: vec![],
        };
        assert!(business.roll(0, 1).is_err());
        business.mask[3] = true;
        assert!(business.roll(0, 0).is_err());
    }

    #[test]
    fn whole_local_days_preserve_clock_and_calendar_capacity() {
        let frequency = Frequency {
            kind: Kind::Days,
            n: 1,
            normalize: false,
            offset: 0,
            business: Business {
                mask: [true; 7],
                holidays: Vec::new(),
            },
        };
        let first = i128::from(i64::MIN) * NS_DAY;
        let last = i128::from(i64::MAX) * NS_DAY + NS_DAY - 1;
        assert_eq!(frequency.apply(-1, 1), Ok(NS_DAY - 1));
        assert_eq!(frequency.apply(NS_DAY - 1, -1), Ok(-1));
        assert_eq!(frequency.apply(last - NS_DAY, 1), Ok(last));
        assert_eq!(frequency.apply(last, 1), Err(OVERFLOW));
        assert_eq!(frequency.apply(first, -1), Err(OVERFLOW));
        assert_eq!(frequency.apply(first - 1, 1), Err(OVERFLOW));
        assert_eq!(frequency.apply(last + 1, -1), Err(OVERFLOW));
    }

    #[test]
    fn sparse_business_month_anchors_match_independent_day_coordinates() {
        // January 2024 has no working day in this Monday-only calendar.
        // Each row records the date returned for Jan 1..31 in pandas 3.0.6
        // before adding -1 µs, for successive multipliers -2 through 2.
        let anchors = [
            19_667, 19_688, 19_695, 19_716, 19_758, 19_779, 19_786, 19_807,
        ];
        let begin = [
            b"AAAAACCCCCCCCCCCCCCCCCCCCCCCCCC",
            b"CCCCCEEEEEEEEEEEEEEEEEEEEEEEEEE",
            b"EEEEEEEEEEEEEEEEEEEEEEEEEEEEEEE",
            b"EEEEEEEEEEEEEEEEEEEEEEEEEEEEEEE",
            b"EEEEGGGGGGGGGGGGGGGGGGGGGGGGGGG",
        ];
        let end = [
            b"BBBBBBBBBBBBBBBBBBBBBBBBBDDDDDD",
            b"DDDDDDDDDDDDDDDDDDDDDDDDDDDDDDD",
            b"DDDDDDDDDDDDDDDDDDDDDDDDDFFFFFF",
            b"DDDDDDDDDDDDDDDDDDDDDDDDFFFFFFF",
            b"FFFFFFFFFFFFFFFFFFFFFFFFHHHHHHH",
        ];
        for (start, table) in [(true, begin), (false, end)] {
            let frequency = Frequency {
                kind: Kind::CustomBusinessMonth { start },
                n: 1,
                normalize: false,
                offset: -1_000,
                business: Business {
                    mask: [true, false, false, false, false, false, false],
                    holidays: (0..5).map(|week| 19_723 + 7 * week).collect(),
                },
            };
            for (multiplier, choices) in (-2_i64..=2).zip(table) {
                for (i, &choice) in choices.iter().enumerate() {
                    let source = (19_723 + i as i128) * NS_DAY;
                    let expected = anchors[usize::from(choice - b'A')] * NS_DAY - 1_000;
                    if multiplier == 1 {
                        assert_eq!(frequency.stepper(source)(source), Ok(expected));
                    }
                    assert_eq!(
                        frequency.apply(source, multiplier),
                        Ok(expected),
                        "start={start}, Jan {}, multiplier={multiplier}",
                        i + 1,
                    );
                }
            }
        }
    }
}

#[derive(Debug)]
/// A syntax or arithmetic failure while reading a frequency string.
pub enum FrequencyError {
    /// The string does not describe a supported nonzero frequency.
    Value(&'static str),
    /// A numeric component exceeds native arithmetic capacity.
    Capacity(&'static str),
}
/// A checked native frequency decoded from text.
pub struct TextFrequency {
    /// Shared calendar rule.
    pub frequency: Frequency,
    /// Finest storage unit explicitly named in the text.
    pub precision: Unit,
    /// Finest fixed segment scale, for the host's frequency metadata.
    pub metadata_scale: i128,
}

fn text_frequency(
    kind: Kind,
    n: i64,
    precision: Unit,
    metadata_scale: i128,
) -> Result<TextFrequency, FrequencyError> {
    if n == 0 || matches!(kind, Kind::Fixed(0)) {
        return Err(FrequencyError::Value("frequency must not be zero"));
    }
    Ok(TextFrequency {
        frequency: Frequency {
            kind,
            n,
            normalize: false,
            offset: 0,
            business: Business {
                mask: [true, true, true, true, true, false, false],
                holidays: Vec::new(),
            },
        },
        precision,
        metadata_scale,
    })
}

fn fixed_text(step: i128, precision: Unit, scale: i128) -> Result<TextFrequency, FrequencyError> {
    text_frequency(
        Kind::Fixed(step),
        if step < 0 { -1 } else { 1 },
        precision,
        scale,
    )
}

fn number(text: &str) -> Result<i64, FrequencyError> {
    match text {
        "" | "+" => Ok(1),
        "-" => Ok(-1),
        _ => text
            .parse()
            .map_err(|_| FrequencyError::Capacity("frequency multiplier exceeds signed64")),
    }
}
fn month(text: &str) -> Result<i64, FrequencyError> {
    [
        "JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC",
    ]
    .iter()
    .position(|value| *value == text)
    .map(|value| value as i64 + 1)
    .ok_or(FrequencyError::Value(
        "frequency month anchor must be JAN through DEC",
    ))
}
fn weekday(text: &str) -> Result<i64, FrequencyError> {
    ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"]
        .iter()
        .position(|value| *value == text)
        .map(|value| value as i64)
        .ok_or(FrequencyError::Value(
            "weekly frequency requires MON through SUN",
        ))
}
const FIXED_CAPACITY: FrequencyError =
    FrequencyError::Capacity("frequency exceeds native precision");

fn decimal_parts(text: &str) -> Result<(u128, &str), FrequencyError> {
    let (whole, fraction) = text.split_once('.').unwrap_or((text, ""));
    if (whole.is_empty() && fraction.is_empty())
        || !fraction.bytes().all(|byte| byte.is_ascii_digit())
    {
        return Err(FrequencyError::Value("invalid decimal frequency"));
    }
    let whole = if whole.is_empty() {
        0
    } else {
        whole.parse().map_err(|_| FIXED_CAPACITY)?
    };
    Ok((whole, fraction.trim_end_matches('0')))
}

fn fractional_nanos(fraction: &str, scale: u128) -> Result<u128, FrequencyError> {
    let mut nanos = 0;
    for digit in fraction.bytes().rev() {
        // Higher digits contribute whole multiples of ten at this position.
        // The carry stays below scale, even for long fractional spellings.
        let scaled = u128::from(digit - b'0') * scale + nanos;
        if !scaled.is_multiple_of(10) {
            return Err(FrequencyError::Value(
                "frequency is finer than one nanosecond",
            ));
        }
        nanos = scaled / 10;
    }
    Ok(nanos)
}

fn signed_magnitude(value: u128, negative: bool) -> Option<i128> {
    if negative && value == i128::MIN.unsigned_abs() {
        Some(i128::MIN)
    } else {
        i128::try_from(value)
            .ok()
            .map(|value| if negative { -value } else { value })
    }
}
fn scale(unit: &str) -> Option<(i128, Unit)> {
    match unit {
        "D" => Some((86_400_000_000_000, Unit::Second)),
        "h" => Some((3_600_000_000_000, Unit::Second)),
        "min" => Some((60_000_000_000, Unit::Second)),
        "s" => Some((1_000_000_000, Unit::Second)),
        "ms" => Some((1_000_000, Unit::Millisecond)),
        "us" => Some((1000, Unit::Microsecond)),
        "ns" => Some((1, Unit::Nanosecond)),
        _ => None,
    }
}
/// Validate the day of month for a semi-month start or end rule.
pub fn validate_semi_month(start: bool, day: i64) -> Result<(), FrequencyError> {
    let first = if start { 2 } else { 1 };
    if (first..=27).contains(&day) {
        Ok(())
    } else {
        Err(FrequencyError::Value(if start {
            "freq 'SMS' requires a day anchor from 2 through 27"
        } else {
            "freq 'SME' requires a day anchor from 1 through 27"
        }))
    }
}

fn fiscal_anchor(code: &str, anchor: &str) -> Result<(), FrequencyError> {
    let mut parts = anchor.split('-');
    let (Some("N" | "L"), Some(month_name), Some(weekday_name)) =
        (parts.next(), parts.next(), parts.next())
    else {
        return Err(FrequencyError::Value("invalid fiscal frequency anchor"));
    };
    month(month_name)?;
    weekday(weekday_name)?;
    match (code, parts.next(), parts.next()) {
        ("RE", None, None) => Ok(()),
        ("REQ", Some(quarter), None)
            if quarter.bytes().all(|byte| byte.is_ascii_digit())
                && quarter.parse::<u8>().is_ok_and(|value| value <= 4) =>
        {
            Ok(())
        }
        _ => Err(FrequencyError::Value("invalid fiscal frequency anchor")),
    }
}

/// Decode a compact ASCII frequency; `None` marks a validated delegated rule.
pub fn parse_frequency(text: &str) -> Result<Option<TextFrequency>, FrequencyError> {
    if text.is_empty() {
        return Err(FrequencyError::Value("frequency must not be empty"));
    }
    if !text.bytes().all(|byte| byte.is_ascii_graphic()) {
        return Err(FrequencyError::Value(
            "frequency must be ASCII without whitespace",
        ));
    }
    let negative = text.starts_with('-');
    let unsigned = text.strip_prefix(['+', '-']).unwrap_or(text);
    let bytes = unsigned.as_bytes();
    let mut position = 0;
    let mut parts = Vec::new();
    let mut fixed_valid = true;
    while position < bytes.len() {
        let start = position;
        while bytes
            .get(position)
            .is_some_and(|value| value.is_ascii_digit() || *value == b'.')
        {
            position += 1;
        }
        if position == start {
            fixed_valid = false;
            break;
        }
        let coefficient = &unsigned[start..position];
        let unit = ["min", "ms", "us", "ns", "D", "h", "s"]
            .into_iter()
            .find(|unit| unsigned[position..].starts_with(unit));
        let Some(unit) = unit else {
            fixed_valid = false;
            break;
        };
        position += unit.len();
        parts.push((coefficient, unit));
    }
    if fixed_valid && position == bytes.len() && !parts.is_empty() {
        let calendar_day = parts.len() == 1 && parts[0].1 == "D";
        let mut total = 0_u128;
        let mut precision = Unit::Second;
        let mut metadata_scale = i128::MAX;
        for (coefficient, unit) in parts {
            let (whole, fraction) = decimal_parts(coefficient)?;
            if calendar_day && fraction.is_empty() {
                let days = signed_magnitude(whole, negative)
                    .and_then(|value| i64::try_from(value).ok())
                    .ok_or(FrequencyError::Capacity("day multiplier exceeds signed64"))?;
                return text_frequency(Kind::Days, days, Unit::Second, 0).map(Some);
            }
            let (scale, unit) =
                scale(unit).ok_or(FrequencyError::Value("unknown fixed frequency"))?;
            let fractional = fractional_nanos(fraction, scale.unsigned_abs())?;
            total = whole
                .checked_mul(scale.unsigned_abs())
                .and_then(|value| value.checked_add(fractional))
                .and_then(|value| total.checked_add(value))
                .ok_or(FIXED_CAPACITY)?;
            precision = precision.max(unit);
            metadata_scale = metadata_scale.min(scale);
        }
        let step = signed_magnitude(total, negative).ok_or(FIXED_CAPACITY)?;
        return fixed_text(step, precision, metadata_scale).map(Some);
    }
    let mut split = 0;
    let bytes = text.as_bytes();
    if matches!(bytes.first(), Some(b'+' | b'-')) {
        split += 1;
    }
    while bytes.get(split).is_some_and(u8::is_ascii_digit) {
        split += 1;
    }
    let n = number(&text[..split])?;
    let rest = &text[split..];
    let (code, anchor) = rest
        .split_once('-')
        .map_or((rest, None), |(code, anchor)| (code, Some(anchor)));
    if matches!(code, "bh" | "cbh" | "RE" | "REQ") {
        if n == 0 {
            return Err(FrequencyError::Value("frequency must not be zero"));
        }
        match (code, anchor) {
            ("bh" | "cbh", None) => {}
            ("RE" | "REQ", Some(anchor)) => fiscal_anchor(code, anchor)?,
            _ => return Err(FrequencyError::Value("invalid delegated frequency anchor")),
        }
        return Ok(None);
    }
    let kind = match code {
        "h" | "min" | "s" | "ms" | "us" | "ns" if anchor.is_none() => {
            let (scale, unit) =
                scale(code).ok_or(FrequencyError::Value("unknown fixed frequency"))?;
            return fixed_text(i128::from(n) * scale, unit, scale).map(Some);
        }
        "D" if anchor.is_none() => Kind::Days,
        "W" => Kind::Week(Some(weekday(anchor.unwrap_or("SUN"))?)),
        "B" | "C" if anchor.is_none() => Kind::Business {
            custom: code == "C",
        },
        "MS" | "ME" | "BMS" | "BME" if anchor.is_none() => Kind::Boundary {
            stride: 1,
            anchor: 1,
            start: code.ends_with('S'),
            business: code.starts_with('B'),
        },
        "CBMS" | "CBME" if anchor.is_none() => Kind::CustomBusinessMonth {
            start: code.ends_with('S'),
        },
        "QS" | "QE" | "BQS" | "BQE" | "YS" | "YE" | "BYS" | "BYE" => {
            let start = code.ends_with('S');
            let stride = if code.contains('Q') { 3 } else { 12 };
            Kind::Boundary {
                stride,
                anchor: anchor
                    .map(month)
                    .transpose()?
                    .unwrap_or(if start { 1 } else { 12 }),
                start,
                business: code.starts_with('B'),
            }
        }
        "SMS" | "SME" => {
            let start = code == "SMS";
            let day = if let Some(anchor) = anchor {
                if anchor.is_empty() || !anchor.bytes().all(|value| value.is_ascii_digit()) {
                    return Err(FrequencyError::Value(
                        "semi-month frequency needs a numeric day anchor",
                    ));
                }
                anchor
                    .parse::<i64>()
                    .map_err(|_| FrequencyError::Capacity("semi-month anchor exceeds signed64"))?
            } else {
                15
            };
            validate_semi_month(start, day)?;
            Kind::Semi { start, day }
        }
        "WOM" => {
            let anchor = anchor.ok_or(FrequencyError::Value("WOM needs 1MON through 4SUN"))?;
            if anchor.len() != 4 || !matches!(anchor.as_bytes()[0], b'1'..=b'4') {
                return Err(FrequencyError::Value("WOM needs 1MON through 4SUN"));
            }
            Kind::WeekOfMonth {
                weekday: weekday(&anchor[1..])?,
                week: i64::from(anchor.as_bytes()[0] - b'1'),
                last: false,
            }
        }
        "LWOM" => Kind::WeekOfMonth {
            weekday: weekday(anchor.ok_or(FrequencyError::Value("LWOM needs MON through SUN"))?)?,
            week: 0,
            last: true,
        },
        _ => {
            return Err(FrequencyError::Value(
                "unsupported frequency; use current names such as '15min', 'ME' or 'QS-JAN', or a pandas DateOffset for a custom rule",
            ));
        }
    };
    text_frequency(kind, n, Unit::Second, 0).map(Some)
}

#[cfg(test)]
mod frequency_tests {
    use super::*;

    #[test]
    fn strict_ascii_frequency_syntax_and_anchors() {
        for text in [
            "",
            " D",
            "D ",
            "1h 30min",
            "1h\t30min",
            "1\nD",
            "1\u{000b}D",
            "1\u{00a0}D",
            "١D",
            "1h2",
            "1h-30min",
            "M",
            "H",
            "m",
            "T",
            "0ns",
            "0D",
            "WOM-5MON",
            "QS-XYZ",
            "SMS-1",
            "SME-28",
            "bh-FOO",
            "cbh-FOO",
            "RE",
            "REQ-L-DEC-SAT",
            "RE-L-dec-SAT",
        ] {
            assert!(
                matches!(parse_frequency(text), Err(FrequencyError::Value(_))),
                "{text:?}"
            );
        }
        for text in ["bh", "-cbh", "RE-L-DEC-SAT", "2REQ-N-JAN-SUN-4"] {
            assert!(matches!(parse_frequency(text), Ok(None)), "{text}");
        }
        for (text, start, day) in [("SMS-2", true, 2), ("SME-1", false, 1)] {
            let parsed = parse_frequency(text).unwrap().unwrap();
            assert!(
                matches!(parsed.frequency.kind, Kind::Semi { start: s, day: d } if s == start && d == day)
            );
        }
    }

    #[test]
    fn fixed_segments_keep_exact_ticks_and_metadata_scale() {
        for (text, nanos, precision, scale) in [
            ("-1h30min", -5_400_000_000_000, Unit::Second, 60_000_000_000),
            ("+0.5us", 500, Unit::Microsecond, 1000),
            ("1.5D", 129_600_000_000_000, Unit::Second, NS_DAY),
        ] {
            let parsed = parse_frequency(text).unwrap().unwrap();
            assert!(matches!(parsed.frequency.kind, Kind::Fixed(step) if step == nanos));
            assert_eq!(parsed.precision, precision);
            assert_eq!(parsed.metadata_scale, scale);
        }
        let parsed = parse_frequency("1.0D").unwrap().unwrap();
        assert!(matches!(parsed.frequency.kind, Kind::Days));
        assert_eq!(parsed.frequency.n, 1);
    }

    #[test]
    fn decimal_scaling_accepts_padding_and_exact_native_limits() {
        let zeros = "0".repeat(4096);
        for (coefficient, unit, nanos) in [
            ("0.25", "h", 900_000_000_000),
            ("-.5", "us", -500),
            ("1.", "h", 3_600_000_000_000),
            ("0.0000000000025", "h", 9),
        ] {
            let parsed = parse_frequency(&format!("{coefficient}{zeros}{unit}"))
                .unwrap()
                .unwrap();
            assert!(matches!(parsed.frequency.kind, Kind::Fixed(step) if step == nanos));
        }
        let day = parse_frequency(&format!("1.{zeros}D")).unwrap().unwrap();
        assert!(matches!(day.frequency.kind, Kind::Days));
        assert_eq!(day.frequency.n, 1);
        for (text, limit) in [
            ("170141183460469231731687303715884105.727us", i128::MAX),
            ("-170141183460469231731687303715884105.728us", i128::MIN),
        ] {
            let parsed = parse_frequency(text).unwrap().unwrap();
            assert!(matches!(parsed.frequency.kind, Kind::Fixed(step) if step == limit));
        }
        assert!(matches!(
            parse_frequency("170141183460469231731687303715884105.728us"),
            Err(FrequencyError::Capacity(_))
        ));
        assert!(matches!(
            parse_frequency(&format!("0.{zeros}1h")),
            Err(FrequencyError::Value(
                "frequency is finer than one nanosecond"
            ))
        ));
    }
}
