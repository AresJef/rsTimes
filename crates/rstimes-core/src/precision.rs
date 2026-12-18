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

/// Exact signed64 conversion between two positive tick sizes.
///
/// Missing sentinels and validity belong to the calling container.
#[derive(Clone, Copy, Debug)]
pub struct TickScale(Scale);

#[derive(Clone, Copy, Debug)]
enum Scale {
    Same,
    Multiply(i64),
    Divide(i64),
}

impl TickScale {
    /// Prepare a conversion once per column. Return `None` for non-integral
    /// ratios or factors outside signed64, which require wide arithmetic.
    pub fn new(source: i128, target: i128) -> Option<Self> {
        debug_assert!(source > 0 && target > 0);
        if source == target {
            Some(Self(Scale::Same))
        } else if source % target == 0 {
            Some(Self(Scale::Multiply(i64::try_from(source / target).ok()?)))
        } else if target % source == 0 {
            Some(Self(Scale::Divide(i64::try_from(target / source).ok()?)))
        } else {
            None
        }
    }

    /// Convert one valid tick, rounding toward the earlier tick only if allowed.
    #[inline]
    pub fn convert(self, tick: i64, round_ok: bool) -> Result<i64, TickError> {
        match self.0 {
            Scale::Same => Ok(tick),
            Scale::Multiply(factor) => tick.checked_mul(factor).ok_or(TickError::Capacity),
            Scale::Divide(divisor) => {
                if !round_ok && tick.rem_euclid(divisor) != 0 {
                    return Err(TickError::Precision);
                }
                Ok(tick.div_euclid(divisor))
            }
        }
    }
}

/// Scale the exact binary value once, rounding halfway cases to even microseconds.
pub fn float_seconds_rounded_us(value: f64) -> Result<i128, FloatEpochError> {
    crate::delta::fixed::BinaryTerm::scaled(value, 1_000_000)
        .and_then(|term| term.rounded(0))
        .map_err(|_| {
            if value.is_nan() {
                FloatEpochError::NaN
            } else {
                FloatEpochError::Capacity
            }
        })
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

// Divide a wide coordinate in base 2^32. The signed high word gives the
// floor quotient even before the two unsigned digits are brought down.
// Each remainder is below 10^9, so the next dividend always fits i64.
fn wide_unit_tick(nanos: i128, quantum: i64, round_ok: bool) -> Result<i64, TickError> {
    let high = (nanos >> 64) as i64;
    let mut ticks = i128::from(high.div_euclid(quantum));
    let mut remainder = high.rem_euclid(quantum);
    for digit in [(nanos >> 32) as u32, nanos as u32] {
        let dividend = (remainder << 32) + i64::from(digit);
        ticks = (ticks << 32) + i128::from(dividend / quantum);
        remainder = dividend % quantum;
    }
    if !round_ok && remainder != 0 {
        return Err(TickError::Precision);
    }
    i64::try_from(ticks).map_err(|_| TickError::Capacity)
}

/// Encode an epoch coordinate at a known storage unit with constant quanta.
#[inline]
pub fn unit_tick(nanos: i128, unit: crate::epoch::Unit, round_ok: bool) -> Result<i64, TickError> {
    use crate::epoch::Unit;
    let quantum = match unit {
        Unit::Nanosecond => return i64::try_from(nanos).map_err(|_| TickError::Capacity),
        Unit::Microsecond => 1_000,
        Unit::Millisecond => 1_000_000,
        Unit::Second => 1_000_000_000,
    };
    match i64::try_from(nanos) {
        Ok(value) => TickScale(Scale::Divide(quantum)).convert(value, round_ok),
        Err(_) => wide_unit_tick(nanos, quantum, round_ok),
    }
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
    fn unit_ticks_match_epoch_ticks_at_precision_and_capacity_boundaries() {
        use crate::epoch::Unit;
        for unit in [
            Unit::Second,
            Unit::Millisecond,
            Unit::Microsecond,
            Unit::Nanosecond,
        ] {
            let quantum = unit.nanos();
            let check = |nanos| {
                for round_ok in [false, true] {
                    assert_eq!(
                        unit_tick(nanos, unit, round_ok),
                        epoch_tick(nanos, quantum, round_ok)
                    );
                }
            };
            for nanos in [i128::MIN, i128::MAX, -(1_i128 << 64), 1_i128 << 64] {
                check(nanos);
            }
            for tick in [i64::MIN, -1, 0, 1, i64::MAX] {
                let nanos = i128::from(tick) * quantum;
                assert_eq!(unit_tick(nanos, unit, false), Ok(tick));
                for value in [
                    nanos - quantum,
                    nanos - 1,
                    nanos,
                    nanos + 1,
                    nanos + quantum,
                ] {
                    check(value);
                }
            }
        }
    }

    #[test]
    fn integer_factors_match_wide_ticks_or_defer() {
        assert!(TickScale::new(3, 1000).is_none());
        assert!(TickScale::new(1_i128 << 63, 1).is_none());
        for (source, target) in [(1, 1), (1000, 1), (1, 1000), (2, 1)] {
            let scale = TickScale::new(source, target).unwrap();
            for tick in [i64::MIN, i64::MIN / 2, -1500, 0, i64::MAX] {
                for round_ok in [false, true] {
                    assert_eq!(
                        scale.convert(tick, round_ok),
                        epoch_tick(i128::from(tick) * source, target, round_ok)
                    );
                }
            }
        }
    }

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
