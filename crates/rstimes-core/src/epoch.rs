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
impl Unit {
    /// Validate a public unit name before processing any input.
    pub fn parse(value: &str) -> Result<Self, CoreError> {
        match value {
            "s" => Ok(Self::Second),
            "ms" => Ok(Self::Millisecond),
            "us" => Ok(Self::Microsecond),
            "ns" => Ok(Self::Nanosecond),
            _ => Err(CoreError::value("unit must be 's', 'ms', 'us' or 'ns'")),
        }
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
            Self::Second => "s",
            Self::Millisecond => "ms",
            Self::Microsecond => "us",
            Self::Nanosecond => "ns",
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
    match code {
        0..=2 | 4..=7 | 14 => Ok(Unit::Second),
        8 => Ok(Unit::Millisecond),
        9 => Ok(Unit::Microsecond),
        10 => Ok(Unit::Nanosecond),
        _ => Err(CoreError::value(
            "unsupported NumPy date unit; use years through nanoseconds",
        )),
    }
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
    let (ns, unit) = match code {
        0 | 1 => {
            let months = if code == 0 {
                ticks
                    .checked_mul(12)
                    .ok_or_else(|| CoreError::overflow("NumPy year overflow"))?
            } else {
                ticks
            };
            let year = months
                .div_euclid(12)
                .checked_add(1970)
                .ok_or_else(|| CoreError::overflow("NumPy year overflow"))?;
            let month = (months.rem_euclid(12) + 1) as u8;
            let ordinal = crate::civil::ordinal(year, month, 1).map_err(CoreError::overflow)?;
            let nanos = ordinal
                .checked_sub(719_163)
                .and_then(|days| days.checked_mul(86_400_000_000_000))
                .ok_or_else(|| CoreError::overflow("NumPy datetime epoch overflow"))?;
            (nanos, Unit::Second)
        }
        2 | 4..=10 => {
            let (scale, unit) = match code {
                2 => (604_800_000_000_000, Unit::Second),
                4 => (86_400_000_000_000, Unit::Second),
                5 => (3_600_000_000_000, Unit::Second),
                6 => (60_000_000_000, Unit::Second),
                7 => (1_000_000_000, Unit::Second),
                8 => (1_000_000, Unit::Millisecond),
                9 => (1000, Unit::Microsecond),
                _ => (1, Unit::Nanosecond),
            };
            (
                ticks
                    .checked_mul(scale)
                    .ok_or_else(|| CoreError::overflow("NumPy datetime epoch overflow"))?,
                unit,
            )
        }
        _ => {
            return Err(CoreError::value(
                "unsupported NumPy datetime unit; use years through nanoseconds",
            ));
        }
    };
    Ok(DecodedEpoch { nanos: ns, unit })
}

#[cfg(test)]
mod tests {
    use super::*;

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
