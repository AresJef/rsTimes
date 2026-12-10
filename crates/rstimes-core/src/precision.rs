//! Small integer output rules shared by scalar and column container adapters.

/// Python timezone offsets are strictly inside one day, in microseconds.
/// Comparisons alone also handle the full signed64 domain without abs/negation.
#[inline]
pub fn valid_offset_us(value: i64) -> bool {
    -86_400_000_000 < value && value < 86_400_000_000
}

/// Failure after a real value has reached its final target resolution.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum TickError {
    /// An exact conversion would discard a nonzero remainder.
    Precision,
    /// The final tick cannot fit signed64.
    Capacity,
}

/// Scalar epoch conversion has a distinct NaN rejection from date-missing input.
#[derive(Clone, Copy, Debug)]
pub enum FloatEpochError {
    /// NaN cannot identify a date coordinate.
    NaN,
    /// The floating-point coordinate exceeds integer capacity.
    Capacity,
}

/// Preserve whole numeric ticks before the approved fractional floor operation.
#[inline]
pub fn float_epoch_nanos(number: f64, scale: i128) -> Result<i128, FloatEpochError> {
    if number.is_nan() {
        return Err(FloatEpochError::NaN);
    }
    if !number.is_finite() || number < i128::MIN as f64 || number >= i128::MAX as f64 {
        return Err(FloatEpochError::Capacity);
    }
    let whole = number.trunc();
    let fraction = ((number - whole) * scale as f64).floor() as i128;
    (whole as i128)
        .checked_mul(scale)
        .and_then(|value| value.checked_add(fraction))
        .ok_or(FloatEpochError::Capacity)
}

/// Encode an epoch value at a positive, already prepared tick size.
///
/// This function has no missing sentinel: each container applies that boundary.
/// Explicit rounding means the earlier tick, including negative epochs.
#[inline]
pub fn epoch_tick(nanos: i128, tick_ns: i128, round_ok: bool) -> Result<i64, TickError> {
    debug_assert!(tick_ns > 0);
    if !round_ok && nanos.rem_euclid(tick_ns) != 0 {
        return Err(TickError::Precision);
    }
    i64::try_from(nanos.div_euclid(tick_ns)).map_err(|_| TickError::Capacity)
}

/// Finest storage resolution needed by a duration's actual integer quantum.
pub fn quantum_unit(nanos: i128) -> crate::epoch::Unit {
    use crate::epoch::Unit;
    if nanos.rem_euclid(1000) != 0 {
        Unit::Nanosecond
    } else if nanos.rem_euclid(1_000_000) != 0 {
        Unit::Microsecond
    } else if nanos.rem_euclid(1_000_000_000) != 0 {
        Unit::Millisecond
    } else {
        Unit::Second
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn timezone_offset_bounds_are_strict_and_do_not_overflow() {
        for value in [i64::MIN, -86_400_000_000, 86_400_000_000, i64::MAX] {
            assert!(!valid_offset_us(value));
        }
        for value in [-86_399_999_999, 0, 86_399_999_999] {
            assert!(valid_offset_us(value));
        }
    }

    #[test]
    fn epoch_float_rules_preserve_fraction_until_nanoseconds() {
        assert!(matches!(
            float_epoch_nanos(f64::NAN, 1_000_000_000),
            Err(FloatEpochError::NaN)
        ));
        assert!(matches!(
            float_epoch_nanos(f64::INFINITY, 1_000_000_000),
            Err(FloatEpochError::Capacity)
        ));
        assert_eq!(float_epoch_nanos(1e-9, 1_000_000_000).unwrap(), 1);
        assert_eq!(float_epoch_nanos(-1e-9, 1_000_000_000).unwrap(), -1);
        assert_eq!(
            float_epoch_nanos(1.5, 1_000_000_000).unwrap(),
            1_500_000_000
        );
    }

    #[test]
    fn exact_or_earlier_tick_and_full_domain() {
        assert_eq!(epoch_tick(1500, 1000, false), Err(TickError::Precision));
        assert_eq!(epoch_tick(-1500, 1000, false), Err(TickError::Precision));
        assert_eq!(epoch_tick(1500, 1000, true), Ok(1));
        assert_eq!(epoch_tick(-1500, 1000, true), Ok(-2));
        assert_eq!(epoch_tick(i128::from(i64::MIN), 1, false), Ok(i64::MIN));
        assert_eq!(epoch_tick(i128::from(i64::MAX), 1, false), Ok(i64::MAX));
        assert_eq!(
            epoch_tick(i128::from(i64::MAX) + 1, 1, true),
            Err(TickError::Capacity)
        );
    }
}
