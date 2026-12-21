//! The exact nanosecond Delta value; independent of Python and date containers.
//!
//! A calendar-month group and a fixed-day/clock group are canonicalized
//! separately. Absolute field presence is intrinsic, including explicit zero.

/// Nanoseconds in one civil day.
pub const NS_PER_DAY: i128 = 86_400_000_000_000;

/// Public and serialized field order for the 17 normalized Delta values.
pub const FIELD_NAMES: [&str; 17] = [
    "years",
    "months",
    "days",
    "hours",
    "minutes",
    "seconds",
    "microseconds",
    "nanoseconds",
    "year",
    "month",
    "day",
    "weekday",
    "hour",
    "minute",
    "second",
    "microsecond",
    "nanosecond",
];

/// An absolute field in canonical, serialized order.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
#[repr(usize)]
pub enum AbsoluteField {
    /// Absolute Gregorian year.
    Year,
    /// Absolute calendar month.
    Month,
    /// Absolute day of the month.
    Day,
    /// Absolute weekday selector.
    Weekday,
    /// Absolute clock hour.
    Hour,
    /// Absolute minute.
    Minute,
    /// Absolute second.
    Second,
    /// Absolute microsecond component.
    Microsecond,
    /// Absolute submicrosecond nanosecond component.
    Nanosecond,
}

impl AbsoluteField {
    /// All fields, in the version-two state order.
    pub const ALL: [Self; 9] = [
        Self::Year,
        Self::Month,
        Self::Day,
        Self::Weekday,
        Self::Hour,
        Self::Minute,
        Self::Second,
        Self::Microsecond,
        Self::Nanosecond,
    ];

    const fn bounds(self) -> (i64, i64) {
        match self {
            Self::Year => (1, 9999),
            Self::Month => (1, 12),
            Self::Day => (1, 31),
            Self::Weekday => (0, 6),
            Self::Hour => (0, 23),
            Self::Minute | Self::Second => (0, 59),
            Self::Microsecond => (0, 999_999),
            Self::Nanosecond => (0, 999),
        }
    }
}

/// Native errors; public adapters supply their own exception and context.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ValueError {
    /// The relative value exceeds its integer capacity.
    Overflow,
    /// NaN is invalid as a numeric delta component.
    NotANumber,
    /// An absolute field is outside its permitted range.
    AbsoluteRange(AbsoluteField),
    /// Stored delta fields are not canonical.
    NonCanonical,
}

/// Compact absolute values with a separate unset encoding for every field.
///
/// Each lane stores value+1, or zero when absent. No lane is inferred from
/// another field, so microsecond=1 does not imply nanosecond=0 in the value.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Hash)]
pub struct AbsoluteFields {
    low: u64,
    nanosecond: u16,
}

// The largest encoded value is maximum + 1. The ninth offset marks
// the end of the low word, not a shift to perform on it.
const OFFSETS: [u32; 10] = {
    let mut offsets = [0; 10];
    let mut index = 0;
    while index < AbsoluteField::ALL.len() {
        let maximum = AbsoluteField::ALL[index].bounds().1 as u64 + 1;
        offsets[index + 1] = offsets[index] + maximum.ilog2() + 1;
        index += 1;
    }
    assert!(offsets[8] == 64 && offsets[9] - offsets[8] <= 16);
    offsets
};

const fn lane_mask(index: usize) -> u64 {
    (1 << (OFFSETS[index + 1] - OFFSETS[index])) - 1
}

impl AbsoluteFields {
    /// No absolute replacements.
    pub const EMPTY: Self = Self {
        low: 0,
        nanosecond: 0,
    };

    /// Return a field, preserving absent versus explicit zero.
    #[inline]
    pub fn get(self, field: AbsoluteField) -> Option<i64> {
        let index = field as usize;
        let lane = if field == AbsoluteField::Nanosecond {
            u64::from(self.nanosecond)
        } else {
            // Every other lane is wholly in the low native word.
            (self.low >> OFFSETS[index]) & lane_mask(index)
        };
        (lane != 0).then_some(lane as i64 - 1)
    }

    /// Set a validated absolute field; convenience clamping belongs at input.
    #[inline]
    pub fn set(&mut self, field: AbsoluteField, value: Option<i64>) -> Result<(), ValueError> {
        let index = field as usize;
        let encoded = if let Some(value) = value {
            let (minimum, maximum) = field.bounds();
            if !(minimum..=maximum).contains(&value) {
                return Err(ValueError::AbsoluteRange(field));
            }
            (value + 1) as u64
        } else {
            0
        };
        if field == AbsoluteField::Nanosecond {
            self.nanosecond = encoded as u16;
        } else {
            let shift = OFFSETS[index];
            self.low = (self.low & !(lane_mask(index) << shift)) | (encoded << shift);
        }
        Ok(())
    }

    /// Whether any date or weekday replacement is present.
    pub fn replaces_date(self) -> bool {
        self.low & ((1 << OFFSETS[AbsoluteField::Hour as usize]) - 1) != 0
    }

    /// Whether any replacement, including a zero clock field, is present.
    #[inline]
    pub fn is_empty(self) -> bool {
        self.low == 0 && self.nanosecond == 0
    }

    /// Whether any absolute clock lane is present, including explicit zero.
    #[inline]
    pub fn replaces_clock(self) -> bool {
        self.low >> OFFSETS[AbsoluteField::Hour as usize] != 0 || self.nanosecond != 0
    }

    /// Merge each absolute field independently. Right wins for addition;
    /// left wins for subtraction. Neither operation changes absolute signs.
    fn merge(self, other: Self, subtract: bool) -> Self {
        let (preferred, fallback) = if subtract {
            (self, other)
        } else {
            (other, self)
        };
        if preferred.is_empty() {
            return fallback;
        }
        if fallback.is_empty() {
            return preferred;
        }
        let mut result = preferred;
        for (index, shift) in OFFSETS[..8].iter().enumerate() {
            let mask = lane_mask(index) << shift;
            if preferred.low & mask == 0 {
                result.low |= fallback.low & mask;
            }
        }
        if result.nanosecond == 0 {
            result.nanosecond = fallback.nanosecond;
        }
        result
    }
}

/// One immutable canonical Delta value, used by every container adapter.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub struct DeltaValue {
    /// Signed whole relative years.
    pub years: i64,
    /// Signed whole relative days.
    pub days: i64,
    clock_ns: u64,
    abs_low: u64,
    abs_ns: u16,
    months: u8,
}

const _: () = {
    assert!(core::mem::size_of::<DeltaValue>() == 40);
    assert!(core::mem::align_of::<DeltaValue>() == 8);
};

impl DeltaValue {
    /// Empty Delta; no relative quantity and no absolute setting.
    pub const ZERO: Self = Self::from_canonical(0, 0, 0, 0, AbsoluteFields::EMPTY);

    /// Store already validated canonical groups. Normalization and public
    /// range checks happen before this private representation boundary.
    #[inline]
    pub const fn from_canonical(
        years: i64,
        months: u8,
        days: i64,
        clock_ns: u64,
        absolute: AbsoluteFields,
    ) -> Self {
        debug_assert!(months < 12);
        debug_assert!(clock_ns < NS_PER_DAY as u64);
        Self {
            years,
            months,
            days,
            clock_ns,
            abs_low: absolute.low,
            abs_ns: absolute.nanosecond,
        }
    }

    /// The only canonical relative clock, in nanoseconds within its day.
    #[inline]
    pub const fn clock_ns(&self) -> u64 {
        self.clock_ns
    }

    /// Calendar-month remainder, independent of fixed days and clock.
    #[inline]
    pub const fn months(&self) -> u8 {
        self.months
    }

    /// Return the independently present absolute fields without re-encoding.
    #[inline]
    pub const fn absolute(&self) -> AbsoluteFields {
        AbsoluteFields {
            low: self.abs_low,
            nanosecond: self.abs_ns,
        }
    }

    #[inline]
    /// Set the normalized residual relative months.
    pub fn set_months(&mut self, months: u8) {
        debug_assert!(months < 12);
        self.months = months;
    }

    #[inline]
    /// Set the normalized sub-day nanosecond remainder.
    pub fn set_clock_ns(&mut self, clock_ns: u64) {
        debug_assert!(clock_ns < NS_PER_DAY as u64);
        self.clock_ns = clock_ns;
    }

    #[inline]
    /// Replace the absolute field overrides of a normalized delta.
    pub const fn with_absolute(mut self, absolute: AbsoluteFields) -> Self {
        self.abs_low = absolute.low;
        self.abs_ns = absolute.nanosecond;
        self
    }

    /// Update one validated lane, keeping representation changes local.
    #[inline]
    pub fn set_absolute_field(
        &mut self,
        field: AbsoluteField,
        value: Option<i64>,
    ) -> Result<(), ValueError> {
        let mut absolute = self.absolute();
        absolute.set(field, value)?;
        *self = self.with_absolute(absolute);
        Ok(())
    }

    /// Normalize sufficiently wide totals, then check final signed64 groups.
    #[inline]
    pub fn from_totals(
        calendar_months: i128,
        fixed_ns: i128,
        absolute: AbsoluteFields,
    ) -> Result<Self, ValueError> {
        // Common totals fit signed64 even though preparation is deliberately
        // wide. Choose the cheaper division width without reducing precision;
        // wide sources/cancellations retain the same final checked fallback.
        let (years, months) = if let Ok(total) = i64::try_from(calendar_months) {
            if (0..12).contains(&total) {
                (0, total as u8)
            } else {
                (total.div_euclid(12), total.rem_euclid(12) as u8)
            }
        } else {
            (
                i64::try_from(calendar_months.div_euclid(12)).map_err(|_| ValueError::Overflow)?,
                calendar_months.rem_euclid(12) as u8,
            )
        };
        let (days, clock_ns) = if let Ok(total) = i64::try_from(fixed_ns) {
            if (0..NS_PER_DAY as i64).contains(&total) {
                (0, total as u64)
            } else {
                (
                    total.div_euclid(NS_PER_DAY as i64),
                    total.rem_euclid(NS_PER_DAY as i64) as u64,
                )
            }
        } else {
            (
                i64::try_from(fixed_ns.div_euclid(NS_PER_DAY)).map_err(|_| ValueError::Overflow)?,
                fixed_ns.rem_euclid(NS_PER_DAY) as u64,
            )
        };
        Ok(Self::from_canonical(
            years, months, days, clock_ns, absolute,
        ))
    }

    /// Combine already canonical groups using at most one carry per group.
    /// Inputs arise only from adding, subtracting or negating canonical values:
    /// months are in -11..=22 and clock is strictly between -day and 2*day.
    /// Keep years/days wide until the carry, so boundary cancellation is valid.
    #[inline]
    fn from_near_canonical(
        years: i128,
        months: i64,
        days: i128,
        clock_ns: i64,
        absolute: AbsoluteFields,
    ) -> Result<Self, ValueError> {
        debug_assert!((-11..=22).contains(&months));
        debug_assert!((-(NS_PER_DAY as i64)..2 * NS_PER_DAY as i64).contains(&clock_ns));
        let year_carry = if months < 0 {
            -1
        } else {
            i128::from(months >= 12)
        };
        let day_carry = if clock_ns < 0 {
            -1
        } else {
            i128::from(clock_ns >= NS_PER_DAY as i64)
        };
        let years = years.checked_add(year_carry).ok_or(ValueError::Overflow)?;
        let days = days.checked_add(day_carry).ok_or(ValueError::Overflow)?;
        Ok(Self::from_canonical(
            i64::try_from(years).map_err(|_| ValueError::Overflow)?,
            (months - year_carry as i64 * 12) as u8,
            i64::try_from(days).map_err(|_| ValueError::Overflow)?,
            (clock_ns - day_carry as i64 * NS_PER_DAY as i64) as u64,
            absolute,
        ))
    }

    /// Full calendar quantity for independent canonical-value test checks.
    #[cfg(test)]
    #[inline]
    pub fn calendar_months(self) -> i128 {
        i128::from(self.years) * 12 + i128::from(self.months())
    }

    /// Full fixed quantity for canonical-value test checks, safe in i128.
    #[cfg(test)]
    #[inline]
    pub fn fixed_ns(self) -> i128 {
        i128::from(self.days) * NS_PER_DAY + i128::from(self.clock_ns())
    }

    /// Combine a wide fixed source after its own safe day/clock split. Calendar
    /// months and independent absolute fields still belong to this Delta.
    #[inline]
    pub fn with_fixed_parts(
        self,
        days: i128,
        clock_ns: u64,
        subtract: bool,
        reverse: bool,
    ) -> Result<Self, ValueError> {
        debug_assert!(clock_ns < NS_PER_DAY as u64);
        if !subtract {
            // Fixed addition leaves the already canonical calendar group alone.
            // The two clocks fit below two days; retain wide source days until
            // their one possible carry and the final signed64 capacity check.
            let clock = self.clock_ns() + clock_ns;
            let carry = u64::from(clock >= NS_PER_DAY as u64);
            let days = days
                .checked_add(i128::from(self.days))
                .and_then(|days| days.checked_add(i128::from(carry)))
                .ok_or(ValueError::Overflow)?;
            return Ok(Self::from_canonical(
                self.years,
                self.months(),
                i64::try_from(days).map_err(|_| ValueError::Overflow)?,
                clock - carry * NS_PER_DAY as u64,
                self.absolute(),
            ));
        }
        let (left_days, left_clock, right_days, right_clock) = if reverse {
            (
                days,
                clock_ns as i64,
                i128::from(self.days),
                self.clock_ns() as i64,
            )
        } else {
            (
                i128::from(self.days),
                self.clock_ns() as i64,
                days,
                clock_ns as i64,
            )
        };
        let clock = left_clock - right_clock;
        let days = left_days
            .checked_sub(right_days)
            .ok_or(ValueError::Overflow)?;
        if !reverse {
            let borrow = i128::from(clock < 0);
            let days = days.checked_sub(borrow).ok_or(ValueError::Overflow)?;
            return Ok(Self::from_canonical(
                self.years,
                self.months,
                i64::try_from(days).map_err(|_| ValueError::Overflow)?,
                (clock + borrow as i64 * NS_PER_DAY as i64) as u64,
                self.absolute(),
            ));
        }
        Self::from_near_canonical(
            -i128::from(self.years),
            -i64::from(self.months),
            days,
            clock,
            self.absolute(),
        )
    }

    /// Add/subtract values with final, rather than narrow intermediate, bounds.
    #[inline(always)]
    pub fn combine(self, other: Self, subtract: bool) -> Result<Self, ValueError> {
        let sign = if subtract { -1 } else { 1 };
        let combine_wide = |left: i64, right: i64| {
            if subtract {
                i128::from(left) - i128::from(right)
            } else {
                i128::from(left) + i128::from(right)
            }
        };
        Self::from_near_canonical(
            combine_wide(self.years, other.years),
            i64::from(self.months()) + sign * i64::from(other.months()),
            combine_wide(self.days, other.days),
            self.clock_ns() as i64 + sign * other.clock_ns() as i64,
            self.absolute().merge(other.absolute(), subtract),
        )
    }

    /// Negate relative groups while preserving absolute settings.
    pub fn negated(self) -> Result<Self, ValueError> {
        Self::from_near_canonical(
            -i128::from(self.years),
            -i64::from(self.months()),
            -i128::from(self.days),
            -(self.clock_ns() as i64),
            self.absolute(),
        )
    }

    /// Absolute magnitude by calendar and fixed groups, preserving replacements.
    pub fn magnitude(self) -> Result<Self, ValueError> {
        if self.years >= 0 && self.days >= 0 {
            return Ok(self);
        }
        let calendar_sign = if self.years < 0 { -1 } else { 1 };
        let fixed_sign = if self.days < 0 { -1 } else { 1 };
        Self::from_near_canonical(
            i128::from(self.years).abs(),
            i64::from(self.months()) * calendar_sign,
            i128::from(self.days).abs(),
            self.clock_ns() as i64 * fixed_sign,
            self.absolute(),
        )
    }

    /// True for a nonzero relative value or any explicit absolute replacement.
    #[inline]
    pub fn is_nonzero(self) -> bool {
        self.years != 0
            || self.months != 0
            || self.days != 0
            || self.clock_ns != 0
            || !self.absolute().is_empty()
    }

    /// Expand only at the explicit version-two state/representation boundary.
    #[inline]
    pub fn core17(&self) -> [i64; 17] {
        CanonicalRecord::from(*self).fields()
    }

    /// Hash the six canonical fields without reading padding or expanding a record.
    pub fn canonical_hash(&self) -> u64 {
        let mut hash = 0x27d4_eb2f_1656_67c5_u64;
        for field in [
            self.years as u64,
            u64::from(self.months),
            self.days as u64,
            self.clock_ns,
            self.abs_low,
            u64::from(self.abs_ns),
        ] {
            hash = hash
                .wrapping_add(field.wrapping_mul(0xc2b2_ae3d_27d4_eb4f))
                .rotate_left(31)
                .wrapping_mul(0x9e37_79b1_85eb_ca87);
        }
        hash ^ (hash >> 33)
    }

    /// Relative hours, minutes, seconds, microseconds and remaining nanoseconds.
    pub fn clock_parts(&self) -> (u8, u8, u8, u32, u16) {
        let clock = self.clock_ns;
        (
            (clock / 3_600_000_000_000) as u8,
            (clock / 60_000_000_000 % 60) as u8,
            (clock / 1_000_000_000 % 60) as u8,
            (clock / 1000 % 1_000_000) as u32,
            (clock % 1000) as u16,
        )
    }

    /// Exact elapsed nanoseconds when no calendar anchor is required.
    pub fn fixed_duration_ns(&self) -> Option<i128> {
        if self.years != 0 || self.months != 0 || !self.absolute().is_empty() {
            return None;
        }
        Some(i128::from(self.days) * NS_PER_DAY + i128::from(self.clock_ns))
    }
}

/// An invalid canonical record layout or an out-of-range field.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum RecordError {
    /// A packed record must contain exactly 136 bytes.
    Length,
    /// A normalized field does not satisfy its bounds.
    Field {
        /// Index in [FIELD_NAMES].
        index: usize,
        /// The invalid value.
        value: i64,
        /// Smallest ordinary value.
        minimum: i64,
        /// Largest ordinary value.
        maximum: i64,
        /// Whether -1 also represents an unset value.
        unset: bool,
    },
}

/// Version-two Delta record shared by pickle and native Polars plugins.
#[derive(Clone, Copy)]
pub struct CanonicalRecord(DeltaValue);

impl From<DeltaValue> for CanonicalRecord {
    fn from(value: DeltaValue) -> Self {
        Self(value)
    }
}

impl CanonicalRecord {
    /// Length of the packed little-endian body.
    pub const SIZE: usize = 17 * size_of::<i64>();

    /// Return the already-validated native value.
    pub const fn value(self) -> DeltaValue {
        self.0
    }

    /// Return the normalized fields in serialized order.
    pub fn fields(self) -> [i64; 17] {
        let (hours, minutes, seconds, micros, nanos) = self.0.clock_parts();
        let absolute = self.0.absolute();
        let mut fields = [
            self.0.years,
            i64::from(self.0.months()),
            self.0.days,
            i64::from(hours),
            i64::from(minutes),
            i64::from(seconds),
            i64::from(micros),
            i64::from(nanos),
            -1,
            -1,
            -1,
            -1,
            -1,
            -1,
            -1,
            -1,
            -1,
        ];
        if !absolute.is_empty() {
            for (index, field) in AbsoluteField::ALL.into_iter().enumerate() {
                fields[index + 8] = absolute.get(field).unwrap_or(-1);
            }
        }
        fields
    }

    /// Validate an external field array and store its native value.
    pub fn from_fields(fields: [i64; 17]) -> Result<Self, RecordError> {
        for (index, maximum) in [(1, 11), (3, 23), (4, 59), (5, 59), (6, 999_999), (7, 999)] {
            let value = fields[index];
            if !(0..=maximum).contains(&value) {
                return Err(RecordError::Field {
                    index,
                    value,
                    minimum: 0,
                    maximum,
                    unset: false,
                });
            }
        }
        let mut absolute = AbsoluteFields::EMPTY;
        for (offset, field) in AbsoluteField::ALL.into_iter().enumerate() {
            let index = offset + 8;
            let value = fields[index];
            if value != -1 {
                absolute.set(field, Some(value)).map_err(|_| {
                    let (minimum, maximum) = field.bounds();
                    RecordError::Field {
                        index,
                        value,
                        minimum,
                        maximum,
                        unset: true,
                    }
                })?;
            }
        }
        Ok(Self(DeltaValue::from_canonical(
            fields[0],
            fields[1] as u8,
            fields[2],
            (fields[3] * 3_600_000_000_000
                + fields[4] * 60_000_000_000
                + fields[5] * 1_000_000_000
                + fields[6] * 1000
                + fields[7]) as u64,
            absolute,
        )))
    }

    /// Pack the validated record in fixed little-endian order.
    pub fn pack(&self) -> [u8; Self::SIZE] {
        let mut bytes = [0; Self::SIZE];
        self.pack_into(&mut bytes);
        bytes
    }

    /// Write the canonical little-endian body directly into caller storage.
    pub fn pack_into(&self, dst: &mut [u8; Self::SIZE]) {
        Self::write_fields(self.fields(), dst);
    }

    /// Read and validate exactly one packed record.
    pub fn unpack(bytes: &[u8]) -> Result<Self, RecordError> {
        let bytes: &[u8; Self::SIZE] = bytes.try_into().map_err(|_| RecordError::Length)?;
        let chunks = bytes.as_chunks::<8>().0;
        Self::from_fields(std::array::from_fn(|index| {
            i64::from_le_bytes(chunks[index])
        }))
    }

    /// Pack fields already expanded from a canonical native value.
    pub fn pack_fields(fields: [i64; 17]) -> [u8; Self::SIZE] {
        let mut bytes = [0; CanonicalRecord::SIZE];
        Self::write_fields(fields, &mut bytes);
        bytes
    }

    fn write_fields(fields: [i64; 17], bytes: &mut [u8; Self::SIZE]) {
        for (chunk, value) in bytes.as_chunks_mut::<8>().0.iter_mut().zip(fields) {
            *chunk = value.to_le_bytes();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn total_width_specialization_matches_wide_euclidean_coordinates() {
        let months = [
            i128::from(i64::MIN) - 1,
            i128::from(i64::MIN),
            -1,
            0,
            1,
            i128::from(i64::MAX),
            i128::from(i64::MAX) + 1,
            11,
            12,
            13,
            i128::from(i64::MAX) * 12 + 11,
            i128::from(i64::MAX) * 12 + 12,
        ];
        let fixed = [
            i128::from(i64::MIN) - 1,
            i128::from(i64::MIN),
            -NS_PER_DAY - 1,
            -1,
            0,
            1,
            NS_PER_DAY - 1,
            NS_PER_DAY,
            NS_PER_DAY + 1,
            i128::from(i64::MAX),
            i128::from(i64::MAX) + 1,
            i128::from(i64::MAX) * NS_PER_DAY + NS_PER_DAY - 1,
            i128::from(i64::MAX) * NS_PER_DAY + NS_PER_DAY,
        ];
        for calendar in months {
            for ns in fixed {
                let year = i64::try_from(calendar.div_euclid(12));
                let day = i64::try_from(ns.div_euclid(NS_PER_DAY));
                let actual = DeltaValue::from_totals(calendar, ns, AbsoluteFields::EMPTY);
                match (year, day) {
                    (Ok(years), Ok(days)) => assert_eq!(
                        actual.unwrap(),
                        DeltaValue::from_canonical(
                            years,
                            calendar.rem_euclid(12) as u8,
                            days,
                            ns.rem_euclid(NS_PER_DAY) as u64,
                            AbsoluteFields::EMPTY,
                        )
                    ),
                    _ => assert_eq!(actual, Err(ValueError::Overflow)),
                }
            }
        }
    }

    #[test]
    fn negative_one_ns_borrows_a_day() {
        let value = DeltaValue::from_totals(0, -1, AbsoluteFields::EMPTY).unwrap();
        assert_eq!(value.days, -1);
        assert_eq!(value.clock_ns(), 86_399_999_999_999);
        assert_eq!(&value.core17()[3..8], &[23, 59, 59, 999_999, 999]);
        assert_eq!(value.fixed_ns(), -1);
    }

    #[test]
    fn exact_units_cancel_and_compare() {
        let one_us = DeltaValue::from_totals(0, 1000, AbsoluteFields::EMPTY).unwrap();
        let minus = DeltaValue::from_totals(0, -1000, AbsoluteFields::EMPTY).unwrap();
        assert_eq!(one_us.combine(minus, false).unwrap(), DeltaValue::ZERO);
        assert_ne!(
            DeltaValue::from_totals(0, 1, AbsoluteFields::EMPTY).unwrap(),
            DeltaValue::ZERO
        );
    }

    #[test]
    fn independent_absolute_fields_merge_without_clearing_ns() {
        let mut first = DeltaValue::ZERO;
        first
            .set_absolute_field(AbsoluteField::Nanosecond, Some(2))
            .unwrap();
        let mut second = DeltaValue::ZERO;
        second
            .set_absolute_field(AbsoluteField::Microsecond, Some(1))
            .unwrap();
        for result in [
            first.combine(second, false).unwrap(),
            second.combine(first, false).unwrap(),
        ] {
            assert_eq!(result.absolute().get(AbsoluteField::Microsecond), Some(1));
            assert_eq!(result.absolute().get(AbsoluteField::Nanosecond), Some(2));
        }
        assert_eq!(second.absolute().get(AbsoluteField::Nanosecond), None);
    }

    #[test]
    fn explicit_absolute_zero_is_not_unset() {
        let mut value = DeltaValue::ZERO;
        value
            .set_absolute_field(AbsoluteField::Nanosecond, Some(0))
            .unwrap();
        assert!(value.is_nonzero());
        assert_ne!(value, DeltaValue::ZERO);
        assert_eq!(
            CanonicalRecord::from_fields(value.core17())
                .unwrap()
                .value(),
            value
        );
    }

    #[test]
    fn minimum_days_can_be_negated_after_clock_carry() {
        let value = DeltaValue::from_canonical(0, 0, i64::MIN, 1, AbsoluteFields::EMPTY);
        let opposite = value.negated().unwrap();
        assert_eq!(opposite.days, i64::MAX);
        assert_eq!(opposite.clock_ns(), 86_399_999_999_999);
        assert!(
            DeltaValue::from_canonical(0, 0, i64::MIN, 0, AbsoluteFields::EMPTY)
                .negated()
                .is_err()
        );
        assert_eq!(value.magnitude().unwrap(), opposite);
    }

    #[test]
    fn canonical_carries_match_full_wide_totals_at_signed_boundaries() {
        let groups = [i64::MIN, i64::MIN + 1, -1, 0, 1, i64::MAX - 1, i64::MAX];
        let clocks = [0, 1, NS_PER_DAY as u64 / 2, NS_PER_DAY as u64 - 1];
        for (index, &years) in groups.iter().enumerate() {
            for &months in &[0, 1, 11] {
                for &days in &groups {
                    for &clock_ns in &clocks {
                        let a = DeltaValue::from_canonical(
                            years,
                            months,
                            days,
                            clock_ns,
                            AbsoluteFields::EMPTY,
                        );
                        for &other_years in &groups {
                            let b = DeltaValue::from_canonical(
                                other_years,
                                11 - months,
                                groups[(index + 3) % groups.len()],
                                clocks[(index + 1) % clocks.len()],
                                AbsoluteFields::EMPTY,
                            );
                            for subtract in [false, true] {
                                let sign = if subtract { -1 } else { 1 };
                                let expected = DeltaValue::from_totals(
                                    a.calendar_months() + sign * b.calendar_months(),
                                    a.fixed_ns() + sign * b.fixed_ns(),
                                    AbsoluteFields::EMPTY,
                                );
                                assert_eq!(
                                    a.combine(b, subtract),
                                    expected,
                                    "a={a:?} b={b:?} subtract={subtract}"
                                );
                            }
                        }
                        assert_eq!(
                            a.negated(),
                            DeltaValue::from_totals(
                                -a.calendar_months(),
                                -a.fixed_ns(),
                                a.absolute()
                            )
                        );
                        assert_eq!(
                            a.magnitude(),
                            DeltaValue::from_totals(
                                a.calendar_months().abs(),
                                a.fixed_ns().abs(),
                                a.absolute()
                            )
                        );
                    }
                }
            }
        }
    }

    #[test]
    fn absolute_clock_presence_preserves_explicit_zero_and_calendar_only() {
        assert!(!AbsoluteFields::EMPTY.replaces_clock());
        for field in AbsoluteField::ALL {
            let mut absolute = AbsoluteFields::EMPTY;
            absolute.set(field, Some(field.bounds().0)).unwrap();
            assert_eq!(
                absolute.replaces_clock(),
                field as usize >= AbsoluteField::Hour as usize,
                "{field:?}"
            );
        }
    }

    #[test]
    fn all_abs_lanes_are_independent_at_their_limits() {
        let mut absolute = AbsoluteFields::EMPTY;
        for field in AbsoluteField::ALL {
            absolute.set(field, Some(field.bounds().1)).unwrap();
        }
        for field in AbsoluteField::ALL {
            assert_eq!(absolute.get(field), Some(field.bounds().1));
        }
        let value = DeltaValue::ZERO.with_absolute(absolute);
        assert_eq!(
            CanonicalRecord::from_fields(value.core17())
                .unwrap()
                .value(),
            value
        );
        assert!(absolute.set(AbsoluteField::Nanosecond, Some(1000)).is_err());
        assert!(absolute.set(AbsoluteField::Nanosecond, Some(-1)).is_err());
    }

    #[test]
    fn subtraction_keeps_left_absolute() {
        let mut left = DeltaValue::ZERO;
        left.set_absolute_field(AbsoluteField::Nanosecond, Some(0))
            .unwrap();
        let mut right = DeltaValue::ZERO;
        right
            .set_absolute_field(AbsoluteField::Nanosecond, Some(999))
            .unwrap();
        assert_eq!(
            left.combine(right, true)
                .unwrap()
                .absolute()
                .get(AbsoluteField::Nanosecond),
            Some(0)
        );
    }

    #[test]
    fn compact_fields_preserve_wire_bytes_and_anchor_requirements() {
        let mut fields = [
            -2, 11, -1, 23, 59, 59, 999_999, 999, 9999, 12, 31, 6, 0, 0, 0, 0, 0,
        ];
        let record = CanonicalRecord::from_fields(fields).unwrap();
        let mut bytes = [0xff; 136];
        record.pack_into(&mut bytes);
        for (chunk, field) in bytes.as_chunks::<8>().0.iter().zip(fields) {
            assert_eq!(*chunk, field.to_le_bytes());
        }
        assert_eq!(bytes, record.pack());
        let restored = CanonicalRecord::unpack(&bytes).unwrap().value();
        assert_eq!(restored.canonical_hash(), record.value().canonical_hash());
        assert_eq!(restored.fixed_duration_ns(), None);
        fields[16] = -1;
        let absent = CanonicalRecord::from_fields(fields).unwrap().value();
        assert_ne!(restored.canonical_hash(), absent.canonical_hash());
        let fixed = DeltaValue::from_totals(0, -1, AbsoluteFields::EMPTY).unwrap();
        assert_eq!(fixed.fixed_duration_ns(), Some(-1));
        assert_eq!(fixed.clock_parts(), (23, 59, 59, 999_999, 999));
    }

    #[test]
    fn malformed_state_does_not_get_normalized() {
        let mut fields = DeltaValue::ZERO.core17();
        fields[7] = 1000;
        assert!(matches!(
            CanonicalRecord::from_fields(fields),
            Err(RecordError::Field { index: 7, .. })
        ));
    }
}
