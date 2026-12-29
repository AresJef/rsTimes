//! One date-range sequence algorithm; target containers own localization/limits.
use crate::epoch::Unit;
use crate::range_calendar::{Frequency, Kind};
/// Return the generation coordinate and any known calendar instant.
/// A normalized endpoint loses its original instant. Resolve only when
/// stepping on instants or validating an explicitly requested resolution.
pub fn endpoint<E>(
    (wall, instant): (i128, Option<i128>),
    normalize: bool,
    calendar: bool,
    requested: Option<Unit>,
    map_error: impl FnOnce(Error) -> E,
    resolve: impl FnOnce(i128) -> Result<(i128, bool), E>,
    validate: impl FnOnce(i128, Unit) -> Result<(), E>,
) -> Result<(i128, Option<i128>), E> {
    const DAY: i128 = 86_400_000_000_000;
    let (wall, instant) = if normalize {
        let midnight = wall.div_euclid(DAY).checked_mul(DAY).ok_or_else(|| {
            map_error(Error::Capacity(
                "normalized endpoint exceeds native capacity",
            ))
        })?;
        (midnight, None)
    } else {
        (wall, instant)
    };
    if calendar && requested.is_none() {
        return Ok((wall, instant));
    }
    let (stored, known) = match instant {
        Some(value) => (value, true),
        None => resolve(wall)?,
    };
    if let Some(unit) = requested {
        validate(stored, unit)?;
    }
    Ok((
        if calendar { wall } else { stored },
        (calendar && known).then_some(stored),
    ))
}

#[derive(Debug)]
/// Failures in range arity, stepping or interpolation.
pub enum Error {
    /// The endpoints or frequency cannot define this range.
    Value(&'static str),
    /// A period count or coordinate exceeds the supported range.
    Capacity(&'static str),
}
/// Which requested endpoints are retained.
#[derive(Clone, Copy)]
pub enum Inclusive {
    /// Retain both endpoints.
    Both,
    /// Retain the start endpoint.
    Left,
    /// Retain the end endpoint.
    Right,
    /// Exclude both endpoints.
    Neither,
}

options!(
    Inclusive,
    &'static str, "inclusive must be 'both', 'left', 'right' or 'neither'",
    "both" => Self::Both,
    "left" => Self::Left,
    "right" => Self::Right,
    "neither" => Self::Neither,
);

impl Inclusive {
    const fn bounds(self) -> (bool, bool) {
        (
            matches!(self, Self::Both | Self::Left),
            matches!(self, Self::Both | Self::Right),
        )
    }
}

/// Prepared inputs to the common date range generator.
pub struct Input<'a> {
    /// Optional inclusive candidate at the start.
    pub start: Option<i128>,
    /// Optional inclusive candidate at the end.
    pub end: Option<i128>,
    /// Optional requested number of values.
    pub periods: Option<usize>,
    /// Prepared calendar plan or a linear interpolation request.
    pub frequency: Option<&'a Frequency>,
    /// Resolution of fixed stored ticks.
    pub unit: Unit,
    /// Whether to retain the left and right boundaries.
    pub inclusive: Inclusive,
    /// Known real instant for the start wall coordinate.
    pub known_start: Option<i128>,
    /// Known real instant for the end wall coordinate.
    pub known_end: Option<i128>,
}
/// Counts removed after generating the full range.
pub struct Trim {
    /// Number of leading values to omit.
    pub left: usize,
    /// Number of trailing values to omit.
    pub right: usize,
}

/// A complete, representable progression in the target's physical unit.
pub struct PhysicalRange {
    first: i64,
    step: i128,
    remainder: i128,
    /// Length before applying inclusive bounds.
    pub len: usize,
    /// Endpoint exclusions to apply after generation.
    pub trim: Trim,
}

impl PhysicalRange {
    /// Keep the uniform column loop independent of fractional carry state.
    pub fn extend_ticks(&self, output: &mut Vec<i64>) {
        if self.remainder == 0 {
            let step = self.step as i64;
            let first = self.first;
            // The endpoints bound each result. Modular arithmetic also covers
            // strides or intermediate products outside the signed domain.
            output.extend((0..self.len).map(|i| first.wrapping_add(step.wrapping_mul(i as i64))));
        } else {
            output.extend(self.ticks());
        }
    }
    /// Accumulate the fractional part of each step on the integer lattice.
    pub fn ticks(&self) -> impl ExactSizeIterator<Item = i64> {
        let mut tick = self.first;
        let mut fraction = 0;
        let denominator = (self.len - 1) as i128;
        (0..self.len).map(move |row| {
            if self.remainder == 0 {
                // Keep uniform strides on the original machine-width path.
                // Wrapping also represents a step spanning the signed domain.
                let value = tick;
                tick = tick.wrapping_add(self.step as i64);
                return value;
            }
            if row != 0 {
                // Both endpoints fit i64. The difference, quotient and carry
                // can exceed i64, but each emitted tick is between the endpoints.
                fraction += self.remainder;
                let carry = fraction >= denominator;
                if carry {
                    fraction -= denominator;
                }
                tick = (i128::from(tick) + self.step + i128::from(carry)) as i64;
            }
            tick
        })
    }
}

/// Prove a direct progression for physical coordinates without row policies.
///
/// Every unproven case returns to the original generator and error ordering.
/// The caller chooses whether the minimum tick is a valid value.
pub fn physical_range(input: &Input<'_>, minimum: i64) -> Option<PhysicalRange> {
    if input.known_start.is_some() || input.known_end.is_some() {
        return None;
    }
    let scale = input.unit.nanos();
    let physical = |ns| {
        crate::precision::epoch_tick(ns, scale, false)
            .ok()
            .filter(|&tick| tick >= minimum)
    };
    for endpoint in [input.start, input.end].into_iter().flatten() {
        physical(endpoint)?;
    }
    let mut remainder = 0;
    let (first, last, step, len) = if let Some(freq) = input.frequency {
        let Kind::Fixed(step_ns) = freq.kind else {
            return None;
        };
        if freq.normalize || freq.offset != 0 || step_ns == 0 || step_ns % scale != 0 {
            return None;
        }
        let step = step_ns / scale;
        let direction = if step > 0 { 1 } else { -1 };
        match (input.start, input.end, input.periods) {
            (Some(start), None, Some(len)) if len >= 2 => {
                let first = freq.roll(start, direction).ok()?;
                let last = freq.apply(first, i64::try_from(len).ok()? - 1).ok()?;
                (physical(first)?, physical(last)?, step, len)
            }
            (None, Some(end), Some(len)) if len >= 2 => {
                let last = freq.roll(end, -direction).ok()?;
                let first = freq.apply(last, 1 - i64::try_from(len).ok()?).ok()?;
                (physical(first)?, physical(last)?, step, len)
            }
            (Some(start), Some(end), None) => {
                let first = freq.roll(start, direction).ok()?;
                let delta = i128::from(physical(end)?) - i128::from(physical(first)?);
                if delta.signum() != step.signum() {
                    return None;
                }
                let count = delta / step;
                let last = first + count * step_ns;
                if last != end {
                    // The original generator steps once more past the bound.
                    freq.apply(last, 1).ok()?;
                }
                (
                    physical(first)?,
                    physical(last)?,
                    step,
                    usize::try_from(count + 1).ok()?,
                )
            }
            _ => return None,
        }
    } else {
        let (Some(start), Some(end), Some(len @ 2..)) = (input.start, input.end, input.periods)
        else {
            return None;
        };
        let (first, last) = (physical(start)?, physical(end)?);
        let delta = i128::from(last) - i128::from(first);
        let denominator = (len - 1) as i128;
        remainder = delta.rem_euclid(denominator);
        (first, last, delta.div_euclid(denominator), len)
    };
    if len < 2 {
        return None;
    }
    let (left, right) = trim_external_bounds(
        [input.start, input.end],
        Some(i128::from(first) * scale),
        Some(i128::from(last) * scale),
        len,
        input.inclusive,
    );
    Some(PhysicalRange {
        first,
        step,
        remainder,
        len,
        trim: Trim { left, right },
    })
}
/// Require exactly three of the four range operands.
pub fn arity(start: bool, end: bool, periods: bool, frequency: bool) -> Result<(), Error> {
    if usize::from(start) + usize::from(end) + usize::from(periods) + usize::from(frequency) != 3 {
        Err(Error::Value(
            "exactly three of start, end, periods and freq must be specified",
        ))
    } else {
        Ok(())
    }
}
/// Count excluded endpoints in an externally generated column.
pub fn trim_external_bounds(
    coordinates: [Option<i128>; 2],
    first: Option<i128>,
    last: Option<i128>,
    count: usize,
    inclusive: Inclusive,
) -> (usize, usize) {
    let same = coordinates[0].is_some() && coordinates[0] == coordinates[1];
    let trim = trim_bounds(same, coordinates, first, last, count, inclusive);
    (trim.left, trim.right)
}

// Equal requested walls can denote different instants across a fold. Use the
// original request for equality and the emitted coordinates for matching.
fn trim_bounds(
    same_request: bool,
    [start, end]: [Option<i128>; 2],
    first: Option<i128>,
    last: Option<i128>,
    count: usize,
    inclusive: Inclusive,
) -> Trim {
    let (left, right) = inclusive.bounds();
    if same_request {
        // A delegated calendar rule may roll away from the requested coordinate.
        return if !left && !right {
            Trim {
                left: usize::from(count > 0),
                right: usize::from(count > 1),
            }
        } else {
            Trim { left: 0, right: 0 }
        };
    }
    let trim_left = usize::from(count > 0 && !left && first.is_some() && first == start);
    let trim_right = usize::from(count > trim_left && !right && last.is_some() && last == end);
    Trim {
        left: trim_left,
        right: trim_right,
    }
}

/// Emit in declared order before localization/mask validation and inclusive trim.
/// The caller checks the presence of start, end, periods and frequency with arity.
pub fn generate<E: From<Error>>(
    input: Input<'_>,
    mut emit: impl FnMut(i128, bool) -> Result<(), E>,
) -> Result<Trim, E> {
    let Input {
        start,
        end,
        periods,
        frequency,
        unit,
        inclusive,
        known_start,
        known_end,
    } = input;
    if let Some(plan) = frequency {
        let fraction = match plan.kind {
            Kind::Fixed(value) => value,
            _ => plan.offset,
        };
        if fraction.rem_euclid(unit.nanos()) != 0 {
            return Err(Error::Value(
                "frequency cannot be preserved at this unit; choose a finer unit",
            )
            .into());
        }
    }
    let mut length = 0;
    let mut first_value = None;
    let mut last_value = None;
    let mut append = |value, instant| -> Result<(), E> {
        emit(value, instant)?;
        if length == 0 {
            first_value = Some(value);
        }
        last_value = Some(value);
        length += 1;
        Ok(())
    };
    if let Some(frequency) = frequency {
        let instant = matches!(frequency.kind, Kind::Fixed(_));
        let direction = if let Kind::Fixed(step) = frequency.kind {
            if step < 0 { -1 } else { 1 }
        } else {
            frequency.n.signum()
        };
        let mut first = start
            .map(|value| frequency.roll(value, direction))
            .transpose()
            .map_err(Error::Capacity)?;
        let mut last = end;
        if let (Some(value), Some(_)) = (last, periods) {
            last = Some(frequency.roll(value, -direction).map_err(Error::Capacity)?);
        }
        if let Some(length) = periods {
            let offset = i64::try_from(length)
                .map_err(|_| Error::Capacity("period count exceeds native range"))?
                - 1;
            if first.is_none() {
                first = Some(
                    frequency
                        .apply(last.ok_or(Error::Value("end is required"))?, -offset)
                        .map_err(Error::Capacity)?,
                );
            }
            if last.is_none() {
                last = Some(
                    frequency
                        .apply(first.ok_or(Error::Value("start is required"))?, offset)
                        .map_err(Error::Capacity)?,
                );
            }
        }
        let (Some(mut current), Some(last)) = (first, last) else {
            return Err(Error::Value("range requires enough endpoint information").into());
        };
        if periods != Some(0)
            || matches!(
                frequency.kind,
                Kind::Business { .. } | Kind::CustomBusinessMonth { .. }
            )
        {
            let mut advance = frequency.stepper(current);
            while if direction > 0 {
                current <= last
            } else {
                current >= last
            } {
                let known = if start == Some(current) {
                    known_start
                } else if end == Some(current) {
                    known_end
                } else {
                    None
                };
                append(known.unwrap_or(current), known.is_some() || instant)?;
                if current == last {
                    break;
                }
                let next = advance(current).map_err(Error::Capacity)?;
                if (direction > 0 && next <= current) || (direction < 0 && next >= current) {
                    return Err(Error::Value(
                        "frequency does not advance in its declared direction",
                    )
                    .into());
                }
                current = next;
            }
        }
    } else {
        let (Some(first), Some(last), Some(length)) = (start, end, periods) else {
            return Err(Error::Value("freq=None requires start, end and periods").into());
        };
        if first.rem_euclid(unit.nanos()) != 0 || last.rem_euclid(unit.nanos()) != 0 {
            return Err(Error::Value(
                "range endpoints cannot be preserved at this unit; choose a finer unit",
            )
            .into());
        }
        let (first, last) = (
            first.div_euclid(unit.nanos()),
            last.div_euclid(unit.nanos()),
        );
        let delta = last
            .checked_sub(first)
            .ok_or(Error::Capacity("range span exceeds native precision"))?;
        let denominator = length.saturating_sub(1) as i128;
        let (quotient, remainder) = if denominator > 0 {
            (delta.div_euclid(denominator), delta.rem_euclid(denominator))
        } else {
            (0, 0)
        };
        for row in 0..length {
            let value = if length == 1 {
                first
            } else {
                first
                    .checked_add(
                        quotient
                            .checked_mul(row as i128)
                            .and_then(|whole| {
                                remainder.checked_mul(row as i128).and_then(|part| {
                                    whole.checked_add(part.div_euclid(denominator))
                                })
                            })
                            .ok_or(Error::Capacity(
                                "range interpolation exceeds native precision",
                            ))?,
                    )
                    .ok_or(Error::Capacity("range interpolation overflow"))?
            };
            append(
                value
                    .checked_mul(unit.nanos())
                    .ok_or(Error::Capacity("range interpolation overflow"))?,
                true,
            )?;
        }
    }
    Ok(trim_bounds(
        start.is_some() && start == end,
        [known_start.or(start), known_end.or(end)],
        first_value,
        last_value,
        length,
        inclusive,
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn normalized_endpoint_checks_the_floor_before_resolution() {
        let result = endpoint(
            (i128::MIN, None),
            true,
            true,
            None,
            std::convert::identity,
            |_| panic!("unexpected resolution"),
            |_, _| panic!("unexpected validation"),
        );
        assert!(matches!(result, Err(Error::Capacity(_))));
    }

    #[test]
    fn trim_uses_request_equality_and_emitted_coordinates_separately() {
        use Inclusive::*;
        for (same, first, last, count, policy, expected) in [
            (true, None, None, 0, Neither, (0, 0)),
            (true, Some(4), Some(4), 1, Neither, (1, 0)),
            (true, Some(4), Some(6), 2, Neither, (1, 1)),
            (true, Some(1), Some(2), 2, Left, (0, 0)),
            (false, Some(1), Some(2), 2, Neither, (1, 1)),
            (false, Some(1), Some(2), 2, Right, (1, 0)),
            (false, Some(4), Some(2), 2, Neither, (0, 1)),
            (false, Some(4), Some(6), 2, Neither, (0, 0)),
            (false, Some(1), Some(2), 2, Both, (0, 0)),
        ] {
            let trim = trim_bounds(same, [Some(1), Some(2)], first, last, count, policy);
            assert_eq!((trim.left, trim.right), expected);
        }
    }
    #[test]
    fn signed_interpolation_uses_earlier_integer_lattice_and_zero_cases() {
        for (start, end, want) in [(0, 5, vec![0, 1, 3, 5]), (5, 0, vec![5, 3, 1, 0])] {
            let mut values = Vec::new();
            let result = generate::<Error>(
                Input {
                    start: Some(start),
                    end: Some(end),
                    periods: Some(4),
                    frequency: None,
                    unit: Unit::Nanosecond,
                    inclusive: Inclusive::Both,
                    known_start: None,
                    known_end: None,
                },
                |value, instant| {
                    assert!(instant);
                    values.push(value);
                    Ok(())
                },
            );
            assert!(result.is_ok());
            assert_eq!(values, want);
        }
    }
}

#[cfg(test)]
mod external_bounds_tests {
    use super::{Inclusive, trim_external_bounds};

    #[test]
    fn missing_rows_never_match_open_endpoints() {
        let minimum = Some(i128::from(i64::MIN));
        assert_eq!(
            trim_external_bounds([None, minimum], None, minimum, 2, Inclusive::Neither),
            (0, 1)
        );
        assert_eq!(
            trim_external_bounds([minimum, None], minimum, None, 2, Inclusive::Neither),
            (1, 0)
        );
        assert_eq!(
            trim_external_bounds([None, None], None, None, 2, Inclusive::Neither),
            (0, 0)
        );
        assert_eq!(
            trim_external_bounds([minimum, None], None, None, 1, Inclusive::Neither),
            (0, 0)
        );
        assert_eq!(
            trim_external_bounds([minimum, Some(1)], minimum, Some(1), 0, Inclusive::Neither),
            (0, 0)
        );
    }

    #[test]
    fn equal_endpoints_use_row_count_even_when_the_calendar_rule_rolls() {
        let endpoint = Some(42);
        let rolled = Some(43);
        for (inclusive, count, expected) in [
            (Inclusive::Left, 1, (0, 0)),
            (Inclusive::Right, 1, (0, 0)),
            (Inclusive::Neither, 0, (0, 0)),
            (Inclusive::Neither, 1, (1, 0)),
            (Inclusive::Neither, 2, (1, 1)),
            (Inclusive::Neither, 3, (1, 1)),
        ] {
            assert_eq!(
                trim_external_bounds([endpoint, endpoint], rolled, rolled, count, inclusive),
                expected
            );
        }
    }
}
