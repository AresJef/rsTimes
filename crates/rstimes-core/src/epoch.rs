//! Exact nanosecond coordinates and NumPy dtype tick decoding.
use crate::error::CoreError;

/// Supported output resolutions, ordered from coarse to fine.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub enum Unit {
    /// Whole seconds.
    Second,
    /// Whole milliseconds.
    Millisecond,
    /// Whole microseconds.
    Microsecond,
    /// Whole nanoseconds.
    Nanosecond,
}
options!(
    Unit,
    CoreError, CoreError::value("unit must be 's', 'ms', 'us' or 'ns'"),
    "s" => Self::Second,
    "ms" => Self::Millisecond,
    "us" => Self::Microsecond,
    "ns" => Self::Nanosecond,
);

impl Unit {
    /// Polars has no whole-second storage resolution.
    pub const POLARS_SPELLINGS: &'static [&'static str] = Self::SPELLINGS.split_at(1).1;

    /// Exact denominator for seconds measured in this resolution.
    pub fn ticks_per_second(self) -> u64 {
        (1_000_000_000 / self.nanos()) as u64
    }
    /// Number of nanoseconds in one tick of this resolution.
    #[inline]
    pub fn nanos(self) -> i128 {
        match self {
            Self::Second => 1_000_000_000,
            Self::Millisecond => 1_000_000,
            Self::Microsecond => 1000,
            Self::Nanosecond => 1,
        }
    }
    /// Project an exact coordinate once, flooring toward the earlier tick.
    /// A checked narrow coordinate needs no wide division; wide dates retain
    /// the full integer path and are never constrained to an int64 container.
    #[inline]
    pub fn ticks(self, nanos: i128) -> i128 {
        if self == Self::Nanosecond {
            return nanos;
        }
        if let Ok(nanos) = i64::try_from(nanos) {
            return i128::from(match self {
                Self::Second => nanos.div_euclid(1_000_000_000),
                Self::Millisecond => nanos.div_euclid(1_000_000),
                Self::Microsecond => nanos.div_euclid(1000),
                Self::Nanosecond => nanos,
            });
        }
        if self == Self::Microsecond
            && let Ok(high) = i64::try_from(nanos >> 10)
            && let Some(correction) = high
                .checked_mul(24)
                .and_then(|value| value.checked_add((nanos & 1023) as i64))
        {
            // n = 1024*high + low = 1000*high + (24*high + low).
            // This exact floor identity also holds for negative n. Ordinary
            // wide calendar outputs need only one constant native division;
            // failed intermediate checks retain the original full-width path.
            return i128::from(high) + i128::from(correction.div_euclid(1000));
        }
        nanos.div_euclid(self.nanos())
    }
    /// NumPy/pandas spelling for this resolution.
    #[inline]
    pub fn name(self) -> &'static str {
        match self {
            Self::Second => Self::SPELLINGS[0],
            Self::Millisecond => Self::SPELLINGS[1],
            Self::Microsecond => Self::SPELLINGS[2],
            Self::Nanosecond => Self::SPELLINGS[3],
        }
    }
}

/// NumPy's unitless datetime dtype, used for NaT.
pub const NUMPY_GENERIC_CODE: i32 = 14;

macro_rules! numpy_units {
    ($( $(#[$doc:meta])* $variant:ident = $code:literal => $name:literal ),+ $(,)?) => {
        /// Supported NumPy temporal units, using their public dtype codes.
        #[derive(Clone, Copy, Debug, PartialEq, Eq)]
        #[repr(i32)]
        pub enum NumpyUnit {
            $( $(#[$doc])* $variant = $code, )+
        }

        impl NumpyUnit {
            /// Supported date dtypes, including the generic NaT dtype.
            pub const DATE_CODES: &[(&str, i32)] =
                &[$(($name, $code),)+ ("generic", NUMPY_GENERIC_CODE)];

            /// Identify a supported unit from its native dtype code.
            pub fn from_code(code: i32) -> Option<Self> {
                match code {
                    $($code => Some(Self::$variant),)+
                    _ => None,
                }
            }

            /// Identify a supported unit from its dtype spelling.
            pub fn from_name(name: &str) -> Option<Self> {
                match name {
                    $($name => Some(Self::$variant),)+
                    _ => None,
                }
            }
        }
    };
}

numpy_units! {
    /// Calendar years.
    Year = 0 => "Y",
    /// Calendar months.
    Month = 1 => "M",
    /// Weeks.
    Week = 2 => "W",
    /// Days.
    Day = 4 => "D",
    /// Hours.
    Hour = 5 => "h",
    /// Minutes.
    Minute = 6 => "m",
    /// Seconds.
    Second = 7 => "s",
    /// Milliseconds.
    Millisecond = 8 => "ms",
    /// Microseconds.
    Microsecond = 9 => "us",
    /// Nanoseconds.
    Nanosecond = 10 => "ns",
}

impl NumpyUnit {
    /// Finest supported output resolution for a tick in this dtype.
    pub fn resolution(self) -> Unit {
        match self {
            Self::Millisecond => Unit::Millisecond,
            Self::Microsecond => Unit::Microsecond,
            Self::Nanosecond => Unit::Nanosecond,
            _ => Unit::Second,
        }
    }

    /// Nanoseconds per fixed tick. Calendar years and months have no fixed scale.
    pub fn fixed_scale(self) -> Option<i128> {
        match self {
            Self::Year | Self::Month => None,
            _ => Some(self.average_duration_scale()),
        }
    }

    /// NumPy's Gregorian-cycle averages for duration years and months.
    pub fn average_duration_scale(self) -> i128 {
        match self {
            Self::Year => 31_556_952_000_000_000,
            Self::Month => 2_629_746_000_000_000,
            Self::Week => 604_800_000_000_000,
            Self::Day => 86_400_000_000_000,
            Self::Hour => 3_600_000_000_000,
            Self::Minute => 60_000_000_000,
            Self::Second => 1_000_000_000,
            Self::Millisecond => 1_000_000,
            Self::Microsecond => 1_000,
            Self::Nanosecond => 1,
        }
    }

    /// Split scaled ticks into whole days and a nanosecond remainder.
    ///
    /// The input is an i64 tick times a positive i32 multiplier.
    pub fn split_days(self, ticks: i128) -> (i128, u64) {
        const DAY_NS: i128 = 86_400_000_000_000;
        match self {
            Self::Day => return (ticks, 0),
            Self::Week => return (ticks * 7, 0),
            _ => {}
        }
        let scale = self.average_duration_scale();
        if scale > DAY_NS {
            let seconds = ticks * (scale / 1_000_000_000);
            return (
                seconds.div_euclid(86_400),
                (seconds.rem_euclid(86_400) * 1_000_000_000) as u64,
            );
        }
        let per_day = (DAY_NS / scale) as i64;
        if let Ok(narrow) = i64::try_from(ticks) {
            return (
                i128::from(narrow.div_euclid(per_day)),
                narrow.rem_euclid(per_day) as u64 * scale as u64,
            );
        }
        let per_day = i128::from(per_day);
        (
            ticks.div_euclid(per_day),
            (ticks.rem_euclid(per_day) * scale) as u64,
        )
    }

    /// Resolve calendar year and month ticks to the first day of their period.
    pub fn calendar_parts(self, ticks: i128) -> Option<(i128, u8)> {
        match self {
            Self::Year => Some((1970_i128.checked_add(ticks)?, 1)),
            Self::Month => Some((
                1970_i128.checked_add(ticks.div_euclid(12))?,
                (ticks.rem_euclid(12) + 1) as u8,
            )),
            _ => None,
        }
    }
}

/// Decoded epoch with the source dtype's finest supported resolution.
#[derive(Debug, PartialEq, Eq)]
pub struct DecodedEpoch {
    /// Signed nanoseconds since the Unix epoch.
    pub nanos: i128,
    /// Resolution of the source dtype.
    pub unit: Unit,
}

/// Classify a NumPy date dtype, including the generic NaT code.
#[inline]
pub fn numpy_date_unit(code: i32) -> Result<Unit, CoreError> {
    if code == NUMPY_GENERIC_CODE {
        // The generic dtype is used by NaT, which callers handle separately.
        return Ok(Unit::Second);
    }
    NumpyUnit::from_code(code)
        .map(NumpyUnit::resolution)
        .ok_or_else(unsupported_date_unit)
}

fn unsupported_date_unit() -> CoreError {
    CoreError::value("unsupported NumPy date unit; use years through nanoseconds")
}

/// Apply NumPy's positive dtype multiplier before precision conversion.
/// The input widths prove the product fits i128, even when it exceeds i64.
#[inline]
pub fn scaled_ticks(ticks: i64, multiplier: i32) -> Result<i128, CoreError> {
    if multiplier <= 0 {
        return Err(CoreError::value("invalid NumPy unit multiplier"));
    }
    Ok(i128::from(ticks) * i128::from(multiplier))
}

/// Decode a physically valid native date tick. Its caller has already applied
/// the source's sentinel or independent validity rule; MIN itself is a value.
pub fn decode_numpy_ticks(
    ticks: i64,
    code: i32,
    multiplier: i32,
) -> Result<DecodedEpoch, CoreError> {
    let ticks = scaled_ticks(ticks, multiplier)?;
    let unit = NumpyUnit::from_code(code).ok_or_else(unsupported_date_unit)?;
    let nanos = if let Some(scale) = unit.fixed_scale() {
        ticks.checked_mul(scale)
    } else {
        let (year, month) = unit
            .calendar_parts(ticks)
            .ok_or_else(|| CoreError::overflow("NumPy year overflow"))?;
        let ordinal = crate::civil::ordinal(year, month, 1).map_err(CoreError::overflow)?;
        ordinal
            .checked_sub(719_163)
            .and_then(|days| days.checked_mul(86_400_000_000_000))
    }
    .ok_or_else(|| CoreError::overflow("NumPy datetime epoch overflow"))?;
    Ok(DecodedEpoch {
        nanos,
        unit: unit.resolution(),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn wide_projection_floors_signed_remainders_at_every_resolution() {
        for nanos in [
            i128::MIN,
            i128::MIN + 1,
            i128::from(i64::MIN) - 1,
            i128::from(i64::MIN),
            -1001,
            -1000,
            -999,
            -1,
            0,
            1,
            999,
            1000,
            1001,
            i128::from(i64::MAX),
            i128::from(i64::MAX) + 1,
            i128::MAX,
        ] {
            for (unit, scale) in [
                (Unit::Second, 1_000_000_000),
                (Unit::Millisecond, 1_000_000),
                (Unit::Microsecond, 1000),
                (Unit::Nanosecond, 1),
            ] {
                let expected = nanos / scale - i128::from(nanos % scale < 0);
                assert_eq!(unit.ticks(nanos), expected);
            }
        }
    }

    #[test]
    fn wide_leap_day_preserves_the_last_nanosecond() {
        let days = crate::calendar::ordinal(2400, 2, 29) - 719_163;
        let midnight = i128::from(days + 1) * 86_400_000_000_000;
        assert_eq!(midnight, 13_574_649_600_000_000_000);
        assert_eq!(
            Unit::Microsecond.ticks(midnight - 1),
            13_574_649_599_999_999
        );
        assert_eq!(Unit::Nanosecond.ticks(midnight - 1), midnight - 1);
    }

    #[test]
    fn day_ticks_preserve_wide_signed_counts() {
        for ticks in [i128::from(i64::MIN) * 2, -1, 0, 1, i128::from(i64::MAX) * 2] {
            assert_eq!(NumpyUnit::Day.split_days(ticks), (ticks, 0));
        }
    }

    #[test]
    fn wide_year_overflow_uses_the_native_error_channel() {
        let error = decode_numpy_ticks(i64::MAX, 0, 1_000_000).unwrap_err();
        assert!(matches!(error, CoreError::Overflow(_)));
        assert_eq!(error.to_string(), "NumPy datetime epoch overflow");
    }

    #[test]
    fn valid_minimum_tick_keeps_independent_validity() {
        assert_eq!(
            decode_numpy_ticks(i64::MIN, 10, 1).unwrap(),
            DecodedEpoch {
                nanos: i128::from(i64::MIN),
                unit: Unit::Nanosecond
            },
        );
    }
}
