//! Shared transition decisions over native rules or a host timezone protocol.
use super::temporal_zone::{self, Zone, ZoneError};
use crate::calendar::{calendar_gap_forward, calendar_gap_targets, calendar_repeat, dst};
use crate::period::{self, Snap};

const DAY: i128 = 86_400_000_000_000;

/// Local resolution in actual UTC order. Gap offsets are in microseconds.
#[derive(Clone, Copy)]
pub enum Candidates {
    /// One valid occurrence.
    One(i128),
    /// Two valid occurrences, earlier first.
    Repeated(i128, i128),
    /// Wall time falls between two offset regimes.
    Gap {
        /// Offset before the jump.
        before: i64,
        /// Offset after the jump.
        after: i64,
    },
}

impl Candidates {
    fn repeated(self) -> Option<(i128, i128)> {
        match self {
            Self::Repeated(first, second) => Some((first, second)),
            _ => None,
        }
    }

    fn occurrences(self) -> [Option<i128>; 2] {
        match self {
            Self::One(value) => [Some(value), None],
            Self::Repeated(first, second) => [Some(first), Some(second)],
            Self::Gap { .. } => [None, None],
        }
    }
}

/// Timezone rules resolved by the engine owning their representation.
/// Epoch, wall and gap coordinates are nanoseconds throughout.
pub trait RegionalZone {
    /// Backend error, preserving an original host callback failure.
    type Error;

    /// Translate a shared timezone error.
    fn zone_error(error: ZoneError) -> Self::Error;
    /// Translate a shared period error.
    fn period_error(error: period::Error) -> Self::Error;

    /// Probe a local wall coordinate.
    fn candidates(&self, wall: i128) -> Result<Candidates, Self::Error>;
    /// Describe boundary choices. A host may defer validation to the winner.
    fn boundary_candidates(&self, wall: i128) -> Result<Candidates, Self::Error> {
        self.candidates(wall)
    }
    /// Confirm the chosen boundary through any required host protocol.
    fn validate_boundary(&self, _selected: Resolved) -> Result<(), Self::Error> {
        Ok(())
    }
    /// Return the inclusive beginning and exclusive end of the missing interval.
    fn gap_edges(&self, wall: i128, before: i64, after: i64) -> Result<(i128, i128), Self::Error>;
    /// Project a real instant onto the wall clock.
    fn wall(&self, instant: i128) -> Result<i128, Self::Error>;
    /// Project an aligned period boundary through the zone's wall protocol.
    fn boundary_wall(
        &self,
        aligned: i128,
        _candidate: i128,
        _wall: i128,
    ) -> Result<i128, Self::Error> {
        self.wall(aligned)
    }
    /// Limits of the backend's local coordinate representation, when required.
    fn wall_limits(&self) -> Option<(i128, i128)> {
        None
    }
}

/// Error from an operation on an immutable native regional timezone.
#[derive(Debug)]
pub enum NativeError {
    /// Timezone resolution failed.
    Zone(ZoneError),
    /// The period geometry failed.
    Period(period::Error),
}

impl RegionalZone for Zone {
    type Error = NativeError;

    fn zone_error(error: ZoneError) -> Self::Error {
        NativeError::Zone(error)
    }

    fn period_error(error: period::Error) -> Self::Error {
        NativeError::Period(error)
    }

    fn candidates(&self, wall: i128) -> Result<Candidates, Self::Error> {
        Ok(
            match Zone::candidates(self, wall).map_err(Self::zone_error)? {
                temporal_zone::Candidates::One(value) => Candidates::One(value),
                temporal_zone::Candidates::Repeated(a, b) => Candidates::Repeated(a, b),
                temporal_zone::Candidates::Gap { before, after } => Candidates::Gap {
                    before: i64::from(before) * 1_000_000,
                    after: i64::from(after) * 1_000_000,
                },
            },
        )
    }

    fn gap_edges(&self, wall: i128, before: i64, after: i64) -> Result<(i128, i128), Self::Error> {
        Zone::gap_edges(
            self,
            wall,
            (before / 1_000_000) as i32,
            (after / 1_000_000) as i32,
        )
        .map_err(Self::zone_error)
    }

    fn wall(&self, instant: i128) -> Result<i128, Self::Error> {
        Zone::wall(self, instant).map_err(Self::zone_error)
    }
}

/// A selected real occurrence and its corresponding local clock.
#[derive(Clone, Copy)]
pub struct Resolved {
    /// Actual UTC coordinate in nanoseconds.
    pub instant: i128,
    /// Local coordinate in nanoseconds.
    pub wall: i128,
}

fn edges<Z: RegionalZone>(
    (lower, upper): (i128, i128),
    end: bool,
    zone: &Z,
    quantum: i128,
    mut probe: impl FnMut(&Z, i128) -> Result<Candidates, Z::Error>,
) -> Result<[Option<Resolved>; 2], Z::Error> {
    let mut wall = if end { upper - 1 } else { lower };
    let mut candidate = probe(zone, wall)?;
    if let Candidates::Gap { before, after } = candidate {
        let (begin, finish) = zone.gap_edges(wall, before, after)?;
        let shifted = if end { begin - 1 } else { finish };
        if !(lower..upper).contains(&shifted) {
            return Ok([None, None]);
        }
        wall = shifted;
        candidate = probe(zone, wall)?;
        if matches!(candidate, Candidates::Gap { .. }) {
            return Err(Z::zone_error(ZoneError::Value(
                "timezone cannot confirm a valid period boundary",
            )));
        }
    }
    let mut choices = [None; 2];
    for (choice, value) in choices.iter_mut().zip(candidate.occurrences()) {
        if let Some(value) = value {
            let aligned = period::align(value, quantum, end).map_err(Z::period_error)?;
            let local = zone.boundary_wall(aligned, value, wall)?;
            *choice = (lower..upper).contains(&local).then_some(Resolved {
                instant: aligned,
                wall: local,
            });
        }
    }
    Ok(choices)
}

/// Select a boundary, reading the source offset only to resolve a repeated clock boundary.
pub fn boundary<Z: RegionalZone>(
    bounds: (i128, i128),
    end: bool,
    clock: bool,
    source_offset: impl FnOnce() -> Result<Option<i128>, Z::Error>,
    zone: &Z,
    quantum: i128,
) -> Result<Option<Resolved>, Z::Error> {
    let choices = edges(bounds, end, zone, quantum, Z::boundary_candidates)?;
    let mut selected = if end {
        choices
            .into_iter()
            .flatten()
            .max_by_key(|value| value.instant)
    } else {
        choices
            .into_iter()
            .flatten()
            .min_by_key(|value| value.instant)
    };
    if clock {
        let source_offset = match choices {
            [Some(_), Some(_)] => source_offset()?,
            _ => None,
        };
        for value in choices.into_iter().flatten() {
            let local = zone.boundary_wall(value.instant, value.instant, value.wall)?;
            if source_offset == Some(local - value.instant) {
                selected = Some(value);
                break;
            }
        }
    }
    if let Some(value) = selected {
        zone.validate_boundary(value)?;
    }
    Ok(selected)
}

/// Resolve a rounded wall coordinate, enforcing direction on real instants.
pub fn rounded<Z: RegionalZone>(
    wall: i128,
    source: i128,
    step: i128,
    mode: u8,
    zone: &Z,
) -> Result<Resolved, Z::Error> {
    rounded_with(wall, source, step, mode, zone, || zone.candidates(wall))
}

/// Resolve a rounded coordinate with a caller-supplied probe for its initial wall.
/// Each row still selects an occurrence relative to its own source instant.
#[inline]
pub fn rounded_with<Z: RegionalZone>(
    wall: i128,
    source: i128,
    step: i128,
    mode: u8,
    zone: &Z,
    probe: impl FnOnce() -> Result<Candidates, Z::Error>,
) -> Result<Resolved, Z::Error> {
    let select = |candidate: Candidates| dst::occurrence(candidate.occurrences(), source, mode);
    let candidate = probe()?;
    let Candidates::Gap { before, after } = candidate else {
        return select(candidate)
            .map(|instant| Resolved { instant, wall })
            .ok_or_else(|| {
                Z::zone_error(ZoneError::Value(
                    "no rounded local occurrence preserves the requested direction",
                ))
            });
    };
    let (begin, end) = zone.gap_edges(wall, before, after)?;
    let mut best = None;
    for wall in dst::gap_grid(begin - 1, end, step) {
        if let Some(instant) = select(zone.candidates(wall)?) {
            dst::consider(&mut best, (instant, wall), source, mode, dst::Tie::Later);
        }
    }
    best.map(|(instant, wall)| Resolved { instant, wall })
        .ok_or_else(|| {
            Z::zone_error(ZoneError::Value(
                "no valid rounded boundary preserves the requested direction",
            ))
        })
}

/// Choose the nearest start on a fixed-offset or naive wall clock.
pub fn fixed_snap(
    spec: Snap,
    wall: i128,
    source: i128,
    offset: i128,
    quantum: i128,
) -> Result<i128, period::Error> {
    let lower = spec.lower(wall)?;
    let first = period::align(lower - offset, quantum, false)?;
    if first == source {
        return Ok(source);
    }
    let second = period::align(spec.shift(lower, 1)? - offset, quantum, false)?;
    Ok(if period::preferred_start(source, second, first) {
        second
    } else {
        first
    })
}

#[derive(Clone, Copy)]
struct Start {
    wall: i128,
    later: bool,
    shifted: bool,
    repeated: Option<(i128, i128)>,
    choices: [Option<Resolved>; 2],
}

/// Three recently resolved starts for one Snap operation and immutable timezone.
pub struct SnapCache {
    enabled: bool,
    entries: [Option<Start>; 3],
    next: usize,
}

impl SnapCache {
    /// Enable reuse only for immutable rules for the operation's exact zone.
    pub const fn new(enabled: bool) -> Self {
        Self {
            enabled,
            entries: [None; 3],
            next: 0,
        }
    }

    #[inline]
    fn resolve<Z: RegionalZone>(
        &mut self,
        spec: Snap,
        wall: i128,
        later: bool,
        zone: &Z,
        quantum: i128,
    ) -> Result<Start, Z::Error> {
        if self.enabled {
            for entry in self.entries.iter().flatten() {
                if entry.wall == wall && (!entry.shifted || entry.later == later) {
                    return Ok(*entry);
                }
            }
        }
        let entry = adjacent(spec, wall, later, zone, quantum, self.enabled)?;
        if self.enabled {
            self.entries[self.next] = Some(entry);
            self.next = (self.next + 1) % self.entries.len();
        }
        Ok(entry)
    }
}

fn adjacent<Z: RegionalZone>(
    spec: Snap,
    wall: i128,
    later: bool,
    zone: &Z,
    quantum: i128,
    reusable: bool,
) -> Result<Start, Z::Error> {
    let mut start = wall;
    let mut repeated = None;
    for attempt in 0..4 {
        let end = spec.end(start).map_err(Z::period_error)?;
        // Expansion belongs to the original start, even when a gap moves
        // the probe within this period or skips an entire missing date.
        let mut first_probe = reusable && attempt == 0;
        let choices = edges((start, end), false, zone, quantum, |zone, at| {
            let candidate = zone.candidates(at)?;
            if first_probe {
                first_probe = false;
                repeated = candidate.repeated();
            }
            Ok(candidate)
        })?;
        if choices.iter().any(Option::is_some) {
            let choices = if spec.period.clock() {
                choices
            } else {
                [
                    choices
                        .into_iter()
                        .flatten()
                        .min_by_key(|value| value.instant),
                    None,
                ]
            };
            // The first attempt depends only on the requested wall period.
            return Ok(Start {
                wall,
                later,
                shifted: attempt > 0,
                repeated,
                choices,
            });
        }
        let direction = if later { 1 } else { -1 };
        if spec.months != 0 {
            start = spec.shift(start, direction).map_err(Z::period_error)?;
            continue;
        }
        let Candidates::Gap { before, after } = zone.candidates(start)? else {
            return Err(Z::zone_error(ZoneError::Value(
                "no representable adjacent Snap period at this unit",
            )));
        };
        let (begin, end) = zone.gap_edges(start, before, after)?;
        let edge = if later { end } else { begin - 1 };
        let next = start + (edge - start).div_euclid(spec.step) * spec.step;
        start = if next == start {
            spec.shift(start, direction).map_err(Z::period_error)?
        } else {
            next
        };
    }
    Err(Z::zone_error(ZoneError::Value(
        "timezone cannot confirm adjacent existing Snap periods",
    )))
}

/// Compare adjacent existing starts in UTC; only clock periods unfold both starts.
#[inline]
pub fn snap<Z: RegionalZone>(
    spec: Snap,
    wall: i128,
    source: i128,
    zone: &Z,
    quantum: i128,
    cache: &mut SnapCache,
) -> Result<Resolved, Z::Error> {
    let lower = spec.lower(wall).map_err(Z::period_error)?;
    let upper = spec.shift(lower, 1).map_err(Z::period_error)?;
    let limits = zone.wall_limits();
    // At a backend endpoint an out-of-range start can be omitted only if it
    // cannot win even with the greatest possible difference in UTC offsets.
    let lower_inside = limits.is_none_or(|(min, _)| lower >= min);
    let upper_inside = limits.is_none_or(|(_, max)| upper <= max);
    let include_lower = lower_inside || upper - wall + 2 * DAY >= wall - lower;
    let include_upper = upper_inside || wall - lower + 2 * DAY >= upper - wall;
    // Two adjacent starts, then at most three starts from each repeated offset.
    let mut starts = [
        if include_lower { lower } else { upper },
        upper,
        0,
        0,
        0,
        0,
        0,
        0,
    ];
    let mut len = usize::from(include_lower) + usize::from(include_upper);
    let mut best: Option<Resolved> = None;
    let mut may_expand = spec.period.clock();
    let mut next = 0;
    while let Some(&start) = starts.get(next).filter(|_| next < len) {
        next += 1;
        let entry = cache.resolve(spec, start, start >= wall, zone, quantum)?;
        for value in entry.choices.into_iter().flatten() {
            if value.instant == source {
                return Ok(value);
            }
            if best.is_none_or(|previous| {
                period::preferred_start(source, value.instant, previous.instant)
            }) {
                best = Some(value);
            }
        }
        if !may_expand {
            continue;
        }
        let repeated = if cache.enabled {
            entry.repeated
        } else {
            zone.candidates(start)?.repeated()
        };
        if let Some((first, second)) = repeated {
            may_expand = false;
            for offset in [start - first, start - second] {
                let aligned = spec
                    .period
                    .bounds(source + offset)
                    .map_err(Z::period_error)?
                    .0;
                for direction in [-1, 0, 1] {
                    let candidate = spec.shift(aligned, direction).map_err(Z::period_error)?;
                    if !starts.iter().take(len).any(|&start| start == candidate)
                        && limits.is_none_or(|(min, max)| (min..=max).contains(&candidate))
                    {
                        let slot = starts.get_mut(len).ok_or_else(|| {
                            Z::zone_error(ZoneError::Internal("too many adjacent Snap starts"))
                        })?;
                        *slot = candidate;
                        len += 1;
                    }
                }
            }
        }
    }
    best.ok_or_else(|| Z::zone_error(ZoneError::Value("no valid adjacent Snap start")))
}

/// Calendar movement to a selected date must stay on that date across a gap.
pub fn automatic<Z: RegionalZone>(
    wall: i128,
    source: i128,
    source_wall: i128,
    zone: &Z,
) -> Result<i128, Z::Error> {
    automatic_local::<true, Z>(wall, source_wall, zone, || Ok(Some(source_wall - source)))
        .map(|(_, instant)| instant)
}

/// Move a wall coordinate, preserving the original offset when it still applies.
/// An unrestricted calendar duration may cross into the adjacent day.
pub fn automatic_local<const RETAIN_DAY: bool, Z: RegionalZone>(
    wall: i128,
    source_wall: i128,
    zone: &Z,
    source_offset: impl FnOnce() -> Result<Option<i128>, Z::Error>,
) -> Result<(i128, i128), Z::Error> {
    let candidates = zone.candidates(wall)?;
    let select = |wall, offset: Option<i128>, first, second| {
        offset.map_or(first, |offset| calendar_repeat(wall, offset, first, second))
    };
    let (before_ns, after_ns) = match candidates {
        Candidates::One(instant) => return Ok((wall, instant)),
        Candidates::Repeated(first, second) => {
            return Ok((wall, select(wall, source_offset()?, first, second)));
        }
        Candidates::Gap { before, after } => (i128::from(before) * 1000, i128::from(after) * 1000),
    };
    let source_offset = source_offset()?;
    let gap = after_ns - before_ns;
    let forward = source_offset.map_or(wall >= source_wall, |offset| {
        calendar_gap_forward(wall, source_wall, offset, before_ns, after_ns)
    });
    let targets = if RETAIN_DAY {
        calendar_gap_targets(wall, gap, forward)
    } else {
        [wall.checked_add(if forward { gap } else { -gap }), None]
    };
    for shifted in targets.into_iter().flatten() {
        let instant = match zone.candidates(shifted)? {
            Candidates::One(instant) => instant,
            Candidates::Repeated(a, b) => select(shifted, source_offset, a, b),
            Candidates::Gap { .. } => continue,
        };
        return Ok((shifted, instant));
    }
    Err(Z::zone_error(ZoneError::Value(
        "the selected calendar day has no valid local result; choose another date",
    )))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::period::Period;
    use crate::zone::temporal_zone::ZoneData;

    const SECOND: i128 = 1_000_000_000;

    #[test]
    fn native_boundary_projects_through_two_close_offset_changes() {
        let mut data = b"TZif".to_vec();
        data.extend([0; 16]);
        for count in [0_i32, 0, 0, 2, 3, 6] {
            data.extend(count.to_be_bytes());
        }
        for instant in [-1800_i32, 1800] {
            data.extend(instant.to_be_bytes());
        }
        data.extend([1, 2]);
        for (offset, abbreviation) in [(-7200_i32, 0), (0, 2), (-7200, 4)] {
            data.extend(offset.to_be_bytes());
            data.extend([0, abbreviation]);
        }
        data.extend(b"A\0B\0C\0");
        let zone = Zone::from_data(ZoneData {
            key: "Test/CloseTransitions".into(),
            data,
            fixed_seconds: None,
        })
        .unwrap();
        let hour = 3600 * SECOND;
        let source = -1800 * SECOND;
        let wall = zone.wall(source).unwrap();
        let bounds = Period::Tick(hour).bounds(wall).unwrap();
        assert_eq!(bounds, (-hour, 0));
        assert_eq!(zone.wall(-hour).unwrap(), -3 * hour);
        for quantum in [1, 1000] {
            let selected = boundary(
                bounds,
                false,
                true,
                || Ok(Some(wall - source)),
                &zone,
                quantum,
            )
            .unwrap()
            .unwrap();
            assert_eq!((selected.instant, selected.wall), (hour, -hour));
            assert_eq!(zone.wall(selected.instant).unwrap(), selected.wall);
        }
    }

    #[test]
    fn snap_expansion_ignores_repeats_after_a_gap() {
        struct GapThenRepeat(i128);

        impl RegionalZone for GapThenRepeat {
            type Error = NativeError;

            fn zone_error(error: ZoneError) -> Self::Error {
                NativeError::Zone(error)
            }

            fn period_error(error: period::Error) -> Self::Error {
                NativeError::Period(error)
            }

            fn candidates(&self, wall: i128) -> Result<Candidates, Self::Error> {
                if wall < self.0 {
                    Ok(Candidates::Gap {
                        before: 0,
                        after: 1,
                    })
                } else {
                    Ok(Candidates::Repeated(wall, wall + SECOND))
                }
            }

            fn gap_edges(&self, _: i128, _: i64, _: i64) -> Result<(i128, i128), Self::Error> {
                Ok((0, self.0))
            }

            fn wall(&self, instant: i128) -> Result<i128, Self::Error> {
                Ok(instant)
            }
        }

        let spec = Snap::new(Period::Tick(3600 * SECOND));
        for finish in [SECOND, DAY] {
            let zone = GapThenRepeat(finish);
            let mut cache = SnapCache::new(true);
            let entry = cache.resolve(spec, 0, true, &zone, 1).unwrap();
            assert!(entry.choices.iter().all(Option::is_some));
            assert_eq!(entry.shifted, finish == DAY);
            assert_eq!(entry.repeated, None);
            let direct = cache.resolve(spec, DAY, true, &zone, 1).unwrap();
            assert_eq!(direct.repeated, Some((DAY, DAY + SECOND)));
        }
    }

    #[test]
    fn snap_cache_reuses_unshifted_starts_in_both_directions() {
        let zone = Zone::named("America/New_York").unwrap();
        let spec = Snap::new(Period::Day);
        let mut cache = SnapCache::new(true);
        for wall in [0, DAY, 2 * DAY] {
            let [Some(first), None] = cache
                .resolve(spec, wall, true, &zone, 1000)
                .unwrap()
                .choices
            else {
                panic!("expected one calendar start");
            };
            assert_eq!(zone.wall(first.instant).unwrap(), wall);
        }
        assert_eq!(cache.next, 0);
        for wall in [2 * DAY, DAY, 0] {
            let [Some(first), None] = cache
                .resolve(spec, wall, false, &zone, 1000)
                .unwrap()
                .choices
            else {
                panic!("expected the cached calendar start");
            };
            assert_eq!(first.wall, wall);
            assert_eq!(cache.next, 0);
        }
    }

    #[test]
    fn snap_cache_keeps_missing_day_search_directions_separate() {
        let zone = Zone::named("Pacific/Apia").unwrap();
        let spec = Snap::new(Period::Day);
        let missing = 1_325_203_200 * SECOND;
        for later in [true, false] {
            let mut cache = SnapCache::new(true);
            for direction in [later, !later, later, !later] {
                let [Some(choice), None] = cache
                    .resolve(spec, missing, direction, &zone, 1000)
                    .unwrap()
                    .choices
                else {
                    panic!("expected an adjacent existing calendar start");
                };
                let expected = missing + if direction { DAY } else { -DAY };
                assert_eq!(choice.wall, expected);
                assert_eq!(zone.wall(choice.instant).unwrap(), expected);
            }
            assert_eq!(cache.next, 2);
            assert!(cache.entries.iter().flatten().all(|entry| entry.shifted));
        }
    }
}
