//! Pure candidate filtering and grid decisions around timezone transitions.

/// How to choose between equally distant instants.
#[derive(Clone, Copy)]
pub enum Tie {
    /// Prefer the earlier repeated occurrence.
    Earlier,
    /// Prefer the later candidate across a gap.
    Later,
}

/// Find the closest candidate that preserves the requested instant direction.
///
/// Mode 1 requires a ceiling and mode 2 requires a floor. Candidates carry
/// the caller's own wall coordinate or fold without altering its precision.
#[inline]
pub fn consider<T>(
    best: &mut Option<(i128, T)>,
    candidate: (i128, T),
    source: i128,
    mode: u8,
    tie: Tie,
) {
    let instant = candidate.0;
    if !crate::period::direction(instant, source, mode) {
        return;
    }
    if best.as_ref().is_none_or(|(previous, _)| {
        let distance = instant.abs_diff(source);
        let previous_distance = previous.abs_diff(source);
        distance < previous_distance
            || (distance == previous_distance
                && match tie {
                    Tie::Earlier => instant < *previous,
                    Tie::Later => instant > *previous,
                })
    }) {
        *best = Some(candidate);
    }
}

/// Select the nearest directional occurrence on either side of a fold.
#[inline]
pub fn occurrence(choices: [Option<i128>; 2], source: i128, mode: u8) -> Option<i128> {
    let mut best = None;
    for instant in choices.into_iter().flatten() {
        consider(&mut best, (instant, ()), source, mode, Tie::Earlier);
    }
    best.map(|(instant, ())| instant)
}

/// Find the adjacent grid points on each side of a local gap.
///
/// The caller supplies the last valid and first valid wall coordinates in
/// its native precision. The step is a positive grid width in that precision.
#[inline]
pub fn gap_grid(last: i128, first: i128, step: i128) -> [i128; 2] {
    [
        last.div_euclid(step) * step,
        (first.div_euclid(step) + i128::from(first.rem_euclid(step) != 0)) * step,
    ]
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn gap_grid_floors_negative_boundaries_and_retains_aligned_ceiling() {
        assert_eq!(gap_grid(-11, 20, 10), [-20, 20]);
        assert_eq!(gap_grid(-1, 1, 10), [-10, 10]);
    }

    #[test]
    fn folds_and_gaps_choose_opposite_sides_of_an_equal_distance() {
        assert_eq!(occurrence([Some(20), Some(0)], 10, 0), Some(0));
        assert_eq!(occurrence([Some(0), Some(20)], 10, 1), Some(20));
        assert_eq!(occurrence([Some(20), None], 10, 2), None);
        let mut best = None;
        for instant in [20, 0] {
            consider(&mut best, (instant, ()), 10, 0, Tie::Later);
        }
        assert_eq!(best, Some((20, ())));
    }
}
