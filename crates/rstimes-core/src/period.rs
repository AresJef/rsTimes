//! Common pure calendar periods, output-lattice alignment and Snap geometry.
use crate::opcodes as op;
use crate::zone::regional::{self, Candidates, RegionalZone, SnapCache};

const NS_DAY: i128 = 86_400_000_000_000;

/// Snap compares real coordinates and chooses the later start on a tie.
pub fn preferred_start(source: i128, value: i128, previous: i128) -> bool {
    let distance = value.abs_diff(source);
    let previous_distance = previous.abs_diff(source);
    distance < previous_distance || (distance == previous_distance && value > previous)
}
#[derive(Debug)]
/// Failure in native period geometry.
pub enum Error {
    /// The requested period or operation is invalid.
    Value(String),
    /// A period coordinate exceeds the supported range.
    Capacity(&'static str),
    /// A prepared period invariant failed.
    Internal(&'static str),
}
impl Error {
    fn value(message: impl Into<String>) -> Self {
        Self::Value(message.into())
    }
}
impl From<crate::date_transform::Error> for Error {
    fn from(error: crate::date_transform::Error) -> Self {
        match error {
            crate::date_transform::Error::Value(message) => Self::Value(message),
            crate::date_transform::Error::Capacity(message) => Self::Capacity(message),
        }
    }
}
/// Supported named clock ticks in nanoseconds. Round accepts arbitrary positive steps.
pub fn valid_tick_step(step: i128) -> bool {
    matches!(
        step,
        1 | 1000 | 1_000_000 | 1_000_000_000 | 60_000_000_000 | 3_600_000_000_000
    )
}

fn floor_grid(wall: i128, step: i128) -> Result<i128, Error> {
    wall.div_euclid(step)
        .checked_mul(step)
        .ok_or(Error::Capacity("period boundary overflow"))
}

/// Boundaries of a local calendar period or fixed wall-clock grid.
#[derive(Clone, Copy, serde::Serialize, serde::Deserialize)]
pub enum Period {
    /// Gregorian year.
    Year,
    /// Three-month Gregorian quarter.
    Quarter,
    /// Gregorian month.
    Month,
    /// Monday-based calendar week.
    Week,
    /// Local calendar day.
    Day,
    /// Fixed-width grid measured in nanoseconds.
    Tick(#[serde(with = "crate::serde_values::signed_128")] i128),
    /// Annual occurrence of a one-based month.
    NamedMonth(i64),
    /// Weekly occurrence of a Monday-zero weekday.
    NamedWeekday(i64),
}
impl Period {
    /// Closed scalar rounding frequencies, from days through nanoseconds.
    pub const PYDT_ROUND_SPELLINGS: &'static [&'static str] =
        crate::boundary_count::Bucket::SPELLINGS.split_at(4).1;

    /// Decode a period, checking whether clock-level boundaries are accepted.
    #[inline(always)]
    pub fn parse(text: &str, clock: bool) -> Result<Self, Error> {
        let value = match text {
            "Y" => Self::Year,
            "Q" => Self::Quarter,
            "M" => Self::Month,
            "W" => Self::Week,
            "D" => Self::Day,
            "h" => Self::Tick(3_600_000_000_000),
            "m" | "min" => Self::Tick(60_000_000_000),
            "s" => Self::Tick(1_000_000_000),
            "ms" => Self::Tick(1_000_000),
            "us" => Self::Tick(1000),
            "ns" => Self::Tick(1),
            _ => {
                let (month, weekday) = crate::parser::rules::boundary_names(text);
                if month > 0 {
                    Self::NamedMonth(i64::from(month))
                } else if clock && weekday >= 0 {
                    Self::NamedWeekday(i64::from(weekday))
                } else {
                    return Err(Error::value(
                        "unknown or empty period or stored name; use Y, Q, M, W and supported clock units or stored names",
                    ));
                }
            }
        };
        if !clock && matches!(value, Self::Day | Self::Tick(_) | Self::NamedWeekday(_)) {
            return Err(Error::value(
                "first/last require Y, Q, M, W or a stored month name",
            ));
        }
        Ok(value)
    }
    /// Report whether this is a fixed clock grid.
    pub fn clock(self) -> bool {
        matches!(self, Self::Tick(_))
    }
    /// Return inclusive lower and exclusive upper local bounds.
    pub fn bounds(self, wall: i128) -> Result<(i128, i128), Error> {
        let grid_bounds = |step| {
            let lower = floor_grid(wall, step)?;
            let upper = lower
                .checked_add(step)
                .ok_or(Error::Capacity("period boundary overflow"))?;
            Ok((lower, upper))
        };
        match self {
            Self::Tick(step) => return grid_bounds(step),
            Self::Day => return grid_bounds(NS_DAY),
            _ => {}
        }
        let day = wall.div_euclid(NS_DAY);
        if matches!(self, Self::Week | Self::NamedWeekday(_)) {
            let weekday = (day + 3).rem_euclid(7);
            let monday = day - weekday;
            let (first, width) = match self {
                Self::NamedWeekday(value) => (monday + i128::from(value), 1),
                _ => (monday, 7),
            };
            let midnight = |day: i128| {
                day.checked_mul(NS_DAY)
                    .ok_or(Error::Capacity("period boundary overflow"))
            };
            return Ok((midnight(first)?, midnight(first + width)?));
        }
        // Calendar bounds depend only on the ordinal. No clock components
        // or inherited day need to be split, clamped or shifted.
        let ordinal = i64::try_from(day + 719_163)
            .map_err(|_| Error::Capacity("calendar day exceeds native range"))?;
        let [year, month, _] = crate::calendar::from_ordinal(ordinal).map_err(Error::Capacity)?;
        let (month, width) = match self {
            Self::Year => (1, 12),
            Self::Quarter => ((month - 1) / 3 * 3 + 1, 3),
            Self::Month => (month, 1),
            Self::NamedMonth(month) => (month, 1),
            _ => return Err(Error::Internal("invalid calendar period")),
        };
        let first =
            crate::calendar::checked_ordinal_valid(year, month, 1).map_err(Error::Capacity)?;
        // A year decoded from an i64 ordinal has ample space for this carry.
        let (next_year, next_month) = if month + width > 12 {
            (year + 1, 1)
        } else {
            (year, month + width)
        };
        let last = crate::calendar::checked_ordinal_valid(next_year, next_month, 1)
            .map_err(Error::Capacity)?;
        Ok((
            (i128::from(first) - 719_163) * NS_DAY,
            (i128::from(last) - 719_163) * NS_DAY,
        ))
    }
}

#[derive(Clone, Copy)]
/// Geometry for choosing the nearest period start.
pub struct Snap {
    /// Source period specification.
    pub period: Period,
    /// Month stride between calendar starts.
    pub months: i64,
    /// Nanosecond stride between fixed starts.
    pub step: i128,
    /// Width of an individual named calendar occurrence in months.
    pub width_months: i64,
    /// Width of an individual fixed occurrence in nanoseconds.
    pub width: i128,
}

/// An exact, positive regular lattice in the caller's native storage unit.
/// Missingness and final int64 capacity belong to the respective output adapter.
#[derive(Clone, Copy)]
pub struct SnapGrid {
    anchor: i64,
    step: i64,
}
impl SnapGrid {
    /// Choose the nearest aligned fixed-grid start in native ticks.
    pub fn nearest(self, tick: i64) -> i128 {
        let remainder = match tick.checked_sub(self.anchor) {
            Some(relative) => i128::from(relative.rem_euclid(self.step)),
            None => (i128::from(tick) - i128::from(self.anchor)).rem_euclid(i128::from(self.step)),
        };
        // The remainder is at most one prepared week. Both candidates are
        // therefore within one week of int64 and cannot overflow int128.
        let lower = i128::from(tick) - remainder;
        if remainder < i128::from(self.step) - remainder {
            lower
        } else {
            lower + i128::from(self.step)
        }
    }
}

impl Snap {
    /// Determine the period's stride and occurrence width once.
    pub const fn new(period: Period) -> Self {
        let (months, step, width_months, width) = match period {
            Period::Year => (12, 0, 12, 0),
            Period::Quarter => (3, 0, 3, 0),
            Period::Month => (1, 0, 1, 0),
            Period::NamedMonth(_) => (12, 0, 1, 0),
            Period::Week => (0, 7 * NS_DAY, 0, 7 * NS_DAY),
            Period::NamedWeekday(_) => (0, 7 * NS_DAY, 0, NS_DAY),
            Period::Day => (0, NS_DAY, 0, NS_DAY),
            Period::Tick(step) => (0, step, 0, step),
        };
        Self {
            period,
            months,
            step,
            width_months,
            width,
        }
    }
    /// Find the nearest period start on or before the wall coordinate.
    pub fn lower(self, wall: i128) -> Result<i128, Error> {
        let mut lower = self.period.bounds(wall)?.0;
        if lower > wall {
            lower = self.shift(lower, -1)?;
        }
        Ok(lower)
    }
    /// Prepare a fixed grid if the source precision can represent it.
    pub fn grid(self, offset_ns: i128, quantum: i128) -> Result<Option<SnapGrid>, Error> {
        if quantum <= 0 || self.step <= 0 || self.step > 7 * NS_DAY || self.step % quantum != 0 {
            return Ok(None);
        }
        let anchor = match self.period {
            Period::Week => -3 * NS_DAY,
            Period::NamedWeekday(day) if (0..=6).contains(&day) => (i128::from(day) - 3) * NS_DAY,
            Period::Day | Period::Tick(_) => 0,
            _ => return Ok(None),
        };
        let anchor = anchor
            .checked_sub(offset_ns)
            .ok_or(Error::Capacity("Snap grid overflow"))?;
        let anchor = anchor
            .div_euclid(quantum)
            .checked_add(i128::from(anchor.rem_euclid(quantum) != 0))
            .ok_or(Error::Capacity("Snap grid overflow"))?;
        Ok(Some(SnapGrid {
            anchor: i64::try_from(anchor).map_err(|_| Error::Capacity("Snap grid overflow"))?,
            step: i64::try_from(self.step / quantum)
                .map_err(|_| Error::Capacity("Snap grid overflow"))?,
        }))
    }
    /// Move a start by the declared number of period steps.
    pub fn shift(self, start: i128, direction: i64) -> Result<i128, Error> {
        if self.months != 0 {
            self.month_boundary(start, self.months * direction)
        } else {
            start
                .checked_add(self.step * i128::from(direction))
                .ok_or(Error::Capacity("Snap period overflow"))
        }
    }
    /// Move a calendar start by a given number of months.
    pub fn month_boundary(self, start: i128, months: i64) -> Result<i128, Error> {
        let f = crate::date_transform::fields(start).map_err(Error::from)?;
        let date = crate::calendar::move_date([f[0], f[1], 1], i128::from(months), 0, None, None)
            .map_err(Error::Capacity)?;
        crate::date_transform::nanos([date[0], date[1], date[2], 0, 0, 0, 0, 0])
            .map_err(Error::from)
    }
    /// Return the exclusive end of an occurrence.
    pub fn end(self, start: i128) -> Result<i128, Error> {
        if self.width_months != 0 {
            self.month_boundary(start, self.width_months)
        } else {
            start
                .checked_add(self.width)
                .ok_or(Error::Capacity("Snap period overflow"))
        }
    }
}

/// Earlier/end or later/start lattice point; capacity is checked at the output.
pub fn align(value: i128, unit: i128, end: bool) -> Result<i128, Error> {
    let q = value.div_euclid(unit);
    q.checked_add(i128::from(!end && value.rem_euclid(unit) != 0))
        .and_then(|value| value.checked_mul(unit))
        .ok_or(Error::Capacity("period output overflow"))
}
/// A fixed wall-time lattice expressed in whole storage ticks.
#[derive(Clone, Copy)]
pub struct RoundGrid {
    offset: i64,
    step: i64,
    mode: u8,
}

impl RoundGrid {
    /// Leave fractional coordinates and wide steps to the nanosecond driver.
    pub fn new(step_ns: i128, mode: u8, offset_ns: i128, quantum: i128) -> Option<Self> {
        if quantum <= 0
            || step_ns <= 0
            || mode > op::ROUNDING_FLOOR
            || step_ns % quantum != 0
            || offset_ns % quantum != 0
        {
            return None;
        }
        Some(Self {
            offset: (offset_ns / quantum).try_into().ok()?,
            step: (step_ns / quantum).try_into().ok()?,
            mode,
        })
    }

    /// Zero-offset floor can share the checked subtraction loop used by
    /// day boundaries and fractional truncation without per-row mode tests.
    pub fn floor_step(self) -> Option<i64> {
        (self.mode == op::ROUNDING_FLOOR && self.offset == 0).then_some(self.step)
    }

    /// Check alignment without materializing a result column.
    #[inline]
    pub fn is_aligned(self, tick: i64) -> bool {
        match tick.checked_add(self.offset) {
            Some(wall) => wall % self.step == 0,
            None => self.apply(tick) == i128::from(tick),
        }
    }

    /// Keep the final projection wide for the host's capacity and sentinel checks.
    #[inline]
    pub fn apply(self, tick: i64) -> i128 {
        let Some(wall) = tick.checked_add(self.offset) else {
            // The sum of two i64s rounded by at most one i64 step fits in i128.
            let offset = i128::from(self.offset);
            #[expect(
                clippy::expect_used,
                reason = "Two i64 operands and at most one i64 rounding step fit in i128"
            )]
            return rounded(i128::from(tick) + offset, i128::from(self.step), self.mode)
                .expect("bounded tick grid fits i128")
                - offset;
        };
        let remainder = wall.rem_euclid(self.step);
        let distance = self.step - remainder;
        let up = round_up(remainder as u128, self.step as u128, self.mode, || {
            wall.div_euclid(self.step) & 1 != 0
        });
        i128::from(tick) + i128::from(if up { distance } else { -remainder })
    }
}

/// A fixed wall-clock boundary represented in whole storage ticks.
///
/// Only non-query start/end transforms with exactly representable edges
/// qualify. The caller retains responsibility for nulls and output capacity.
#[derive(Clone, Copy)]
pub struct BoundaryGrid {
    floor: RoundGrid,
    adjustment: i64,
}

impl BoundaryGrid {
    /// Prepare a day, Monday-based week or fixed clock boundary. Return
    /// `None` for calendar periods, predicates and fractional grids so the
    /// general driver can align each edge to the source precision.
    pub fn new(operation: Operation, offset_ns: i128, quantum: i128) -> Option<Self> {
        let Operation::Boundary {
            period,
            mode: mode @ (op::BOUNDARY_START | op::BOUNDARY_END),
            query: false,
        } = operation
        else {
            return None;
        };
        let (step, offset) = match period {
            Period::Day => (NS_DAY, offset_ns),
            // The epoch falls on Thursday, three days after Monday.
            Period::Week => (7 * NS_DAY, offset_ns.checked_add(3 * NS_DAY)?),
            Period::Tick(step) => (step, offset_ns),
            _ => return None,
        };
        let floor = RoundGrid::new(step, op::ROUNDING_FLOOR, offset, quantum)?;
        Some(Self {
            floor,
            adjustment: if mode == op::BOUNDARY_END {
                floor.step - 1
            } else {
                0
            },
        })
    }

    /// Return the zero-offset floor stride for adapters with a dedicated loop.
    pub fn floor_step(self) -> Option<i64> {
        self.floor.floor_step().filter(|_| self.adjustment == 0)
    }

    /// Select the inclusive edge, keeping even an out-of-range intermediate
    /// midnight wide until the host checks the final tick.
    #[inline]
    pub fn apply(self, tick: i64) -> i128 {
        self.floor.apply(tick) + i128::from(self.adjustment)
    }
}

/// Round ties to even; ceil/floor refer to integer wall coordinates here.
pub fn rounded(wall: i128, step: i128, mode: u8) -> Result<i128, Error> {
    let q = wall.div_euclid(step);
    let r = wall.rem_euclid(step);
    if r == 0 {
        return Ok(wall);
    }
    let up = round_up(r as u128, step as u128, mode, || q & 1 != 0);
    q.checked_add(i128::from(up))
        .and_then(|value| value.checked_mul(step))
        .ok_or(Error::Capacity("rounded date overflow"))
}
/// Preserve true-instant direction after the caller has resolved a local grid.
pub fn direction(value: i128, source: i128, mode: u8) -> bool {
    (mode != op::ROUNDING_CEIL || value >= source)
        && (mode != op::ROUNDING_FLOOR || value <= source)
}

#[derive(Clone, Copy)]
/// Operation selector for the prepared batch.
pub enum Operation {
    /// Select boundary processing.
    Boundary {
        /// Prepared period for this operation.
        period: Period,
        /// Prepared mode for this operation.
        mode: u8,
        /// Prepared query for this operation.
        query: bool,
    },
    /// Select round processing.
    Round {
        /// Prepared step for this operation.
        step: i128,
        /// Prepared mode for this operation.
        mode: u8,
    },
    /// Select snap processing.
    Snap(Period),
    /// Select fsp processing.
    Fsp(i64),
}

/// Decide whether to advance from the Euclidean quotient of a positive step.
/// Only a half-way nearest rounding needs the quotient parity.
#[inline(always)]
pub fn round_up(
    remainder: u128,
    step: u128,
    mode: u8,
    quotient_odd: impl FnOnce() -> bool,
) -> bool {
    match mode {
        op::ROUNDING_NEAREST => {
            remainder > step - remainder || (remainder == step - remainder && quotient_odd())
        }
        op::ROUNDING_CEIL => remainder != 0,
        _ => false,
    }
}

impl Operation {
    /// Every representable tick is already aligned at every whole-second offset.
    pub fn is_whole_second_no_op(self, unit: crate::epoch::Unit) -> bool {
        let quantum = unit.nanos();
        match self {
            Self::Boundary {
                period: Period::Tick(step),
                mode: op::BOUNDARY_START | op::BOUNDARY_END,
                ..
            }
            | Self::Snap(Period::Tick(step))
            | Self::Round { step, .. } => {
                step > 0 && step <= quantum && quantum % step == 0 && 1_000_000_000 % step == 0
            }
            Self::Fsp(p @ 0..=9) => 10_i128.pow((9 - p) as u32) <= quantum,
            _ => false,
        }
    }

    /// These operations stay in the source second even across a zone transition.
    pub fn is_whole_second_invariant(self) -> bool {
        match self {
            Self::Fsp(_) => true,
            Self::Round {
                step,
                mode: op::ROUNDING_FLOOR,
            }
            | Self::Boundary {
                period: Period::Tick(step),
                mode: op::BOUNDARY_START | op::BOUNDARY_END,
                ..
            } => step > 0 && 1_000_000_000 % step == 0,
            _ => false,
        }
    }
}

fn project_fixed(target: i128, offset_ns: i128) -> Result<i128, Error> {
    target
        .checked_sub(offset_ns)
        .ok_or(Error::Capacity("rounded date overflow"))
}

/// Half-open wall interval and its aligned UTC edge, if representable.
pub type FixedBoundary = ((i128, i128), Option<i128>);

/// Resolve one fixed-offset period at a positive storage quantum.
pub fn fixed_boundary(
    period: Period,
    end: bool,
    offset: i128,
    quantum: i128,
    wall: i128,
) -> Result<FixedBoundary, Error> {
    let bounds = period.bounds(wall)?;
    Ok((bounds, fixed_point(bounds, end, offset, quantum)?))
}

// The driver can already have bounds from a previous row.
fn fixed_point(
    (lower, upper): (i128, i128),
    end: bool,
    offset: i128,
    quantum: i128,
) -> Result<Option<i128>, Error> {
    let start = project_fixed(lower, offset)?;
    let value = if start % quantum == 0 && (upper - lower) % quantum == 0 {
        if end { upper - quantum - offset } else { start }
    } else {
        let edge = if end { upper - 1 } else { lower };
        align(project_fixed(edge, offset)?, quantum, end)?
    };
    Ok((lower..upper).contains(&(value + offset)).then_some(value))
}

/// Last half-open wall interval in UTC coordinates and its projected result.
pub struct FixedBoundaryCache<T> {
    period: Period,
    offset: i128,
    quantum: i128,
    end: bool,
    aligned: bool,
    last: Option<((i128, u128), T)>,
}

impl<T: Copy> FixedBoundaryCache<T> {
    /// Cache only full calendar boundaries on a positive storage quantum.
    pub fn new(operation: Operation, offset: i128, quantum: i128) -> Option<Self> {
        if quantum <= 0 {
            return None;
        }
        let Operation::Boundary {
            period: period @ (Period::Year | Period::Quarter | Period::Month | Period::Week),
            mode: mode @ (op::BOUNDARY_START | op::BOUNDARY_END),
            ..
        } = operation
        else {
            return None;
        };
        Some(Self {
            period,
            offset,
            quantum,
            end: mode == op::BOUNDARY_END,
            // Every calendar edge is a wall midnight. Prove the entire
            // operation is on the UTC storage grid once, including misses.
            aligned: NS_DAY % quantum == 0 && offset % quantum == 0,
            last: None,
        })
    }

    /// Reuse the same projection for every row. Predicates retain the wide instant.
    #[inline(always)]
    pub fn resolve<E>(
        &mut self,
        instant: i128,
        project: impl FnOnce(Result<Option<i128>, Error>) -> Result<T, E>,
    ) -> Result<T, E> {
        // A negative displacement wraps above every possible interval width.
        // One unsigned comparison covers both edges, including pre-epoch dates.
        if let Some(((lower, width), value)) = self.last
            && (instant.wrapping_sub(lower) as u128) < width
        {
            return Ok(value);
        }
        let (lower, upper) = match self.period.bounds(instant + self.offset) {
            Ok((start, stop)) => (start - self.offset, stop - self.offset),
            Err(error) => return project(Err(error)),
        };
        let point = if self.aligned {
            Ok(Some(if self.end {
                upper - self.quantum
            } else {
                lower
            }))
        } else {
            fixed_point((lower, upper), self.end, 0, self.quantum)
        };
        let value = project(point)?;
        self.last = Some(((lower, upper.abs_diff(lower)), value));
        Ok(value)
    }
}

/// Prepared period calculation over valid epoch nanoseconds. The caller
/// owns missing values, physical capacity checks and row diagnostics.
pub struct Driver<Z> {
    operation: Operation,
    quantum: i128,
    zone: Projection<Z>,
    reusable: bool,
    previous_wall: Option<(i128, i128)>,
    candidates: Option<(i128, Candidates)>,
    month: Option<(i128, i128)>,
    snap: Option<(Snap, SnapCache)>,
}

enum Projection<Z> {
    Fixed(i128),
    Region(Z),
}

impl<Z: RegionalZone> Driver<Z> {
    /// A naive column has offset zero. Enable caching only for immutable rules.
    pub fn new(
        operation: Operation,
        quantum: i128,
        fixed_ns: Option<i128>,
        region: Option<Z>,
        reusable: bool,
    ) -> Result<Self, Z::Error> {
        let zone = match (fixed_ns, region) {
            (Some(offset), _) => Projection::Fixed(offset),
            (None, Some(zone)) => Projection::Region(zone),
            _ => return Err(Z::period_error(Error::Internal("missing period region"))),
        };
        let snap = match operation {
            Operation::Snap(period) => Some((Snap::new(period), SnapCache::new(reusable))),
            _ => None,
        };
        Ok(Self {
            operation,
            quantum,
            zone,
            reusable,
            previous_wall: None,
            candidates: None,
            month: None,
            snap,
        })
    }

    /// Return the selected instant. A predicate matches when this equals
    /// Some(source), including first/last-day queries that preserve the clock.
    pub fn point(&mut self, source: i128) -> Result<Option<i128>, Z::Error> {
        let wall = match &self.zone {
            Projection::Fixed(offset) => source + offset,
            Projection::Region(zone) => {
                if let Some((previous, wall)) = self.previous_wall
                    && previous == source
                {
                    wall
                } else {
                    let wall = zone.wall(source)?;
                    if self.reusable {
                        self.previous_wall = Some((source, wall));
                    }
                    wall
                }
            }
        };
        let target = match self.operation {
            Operation::Boundary {
                period,
                mode,
                query,
            } => 'boundary: {
                let (lower, upper) = if let Some(month) = self.month
                    && (month.0..month.1).contains(&wall)
                {
                    month
                } else {
                    let bounds = period.bounds(wall).map_err(Z::period_error)?;
                    if matches!(period, Period::Month) {
                        self.month = Some(bounds);
                    }
                    bounds
                };
                let end = mode % 2 == 1;
                let edge = if end { upper - 1 } else { lower };
                if mode < op::BOUNDARY_START || query {
                    let day = edge.div_euclid(NS_DAY);
                    if mode < op::BOUNDARY_START {
                        if query {
                            return Ok((day == wall.div_euclid(NS_DAY)).then_some(source));
                        }
                        break 'boundary day * NS_DAY + wall.rem_euclid(NS_DAY);
                    }
                    let source_day = wall.div_euclid(NS_DAY);
                    if !(lower..upper).contains(&wall)
                        || (day != source_day
                            && (matches!(self.zone, Projection::Fixed(_))
                                || day.abs_diff(source_day) > 2))
                    {
                        return Ok(None);
                    }
                }
                return match &self.zone {
                    Projection::Fixed(offset) => {
                        fixed_point((lower, upper), end, *offset, self.quantum)
                            .map_err(Z::period_error)
                    }
                    Projection::Region(zone) => Ok(regional::boundary(
                        (lower, upper),
                        end,
                        period.clock(),
                        || Ok(Some(wall - source)),
                        zone,
                        self.quantum,
                    )?
                    .map(|value| value.instant)),
                };
            }
            Operation::Round { step, mode } => {
                rounded(wall, step, mode).map_err(Z::period_error)?
            }
            Operation::Fsp(precision) => {
                let step = 10_i128.pow((9 - precision) as u32);
                floor_grid(wall, step).map_err(Z::period_error)?
            }
            Operation::Snap(_) => {
                let (spec, cache) = self
                    .snap
                    .as_mut()
                    .ok_or_else(|| Z::period_error(Error::Internal("Snap preparation was lost")))?;
                return Ok(Some(match &self.zone {
                    Projection::Fixed(offset) => {
                        regional::fixed_snap(*spec, wall, source, *offset, self.quantum)
                            .map_err(Z::period_error)?
                    }
                    Projection::Region(zone) => {
                        regional::snap(*spec, wall, source, zone, self.quantum, cache)?.instant
                    }
                }));
            }
        };
        if target == wall {
            return Ok(Some(source));
        }
        let value = match &self.zone {
            Projection::Fixed(offset) => project_fixed(target, *offset).map_err(Z::period_error)?,
            Projection::Region(zone) => {
                if let Operation::Round { step, mode } = self.operation {
                    regional::rounded_with(target, source, step, mode, zone, || {
                        if let Some((previous, candidates)) = self.candidates
                            && previous == target
                        {
                            return Ok(candidates);
                        }
                        let candidates = zone.candidates(target)?;
                        if self.reusable {
                            self.candidates = Some((target, candidates));
                        }
                        Ok(candidates)
                    })?
                    .instant
                } else {
                    regional::automatic(target, source, wall, zone)?
                }
            }
        };
        Ok(Some(value))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn floor_grid_checks_both_period_edges() {
        use crate::zone::temporal_zone::Zone;
        let mut driver = Driver::<Zone>::new(Operation::Fsp(6), 1, Some(0), None, false).unwrap();
        assert!(matches!(
            driver.point(i128::MIN),
            Err(regional::NativeError::Period(Error::Capacity(_)))
        ));
        for period in [Period::Tick(1000), Period::Day, Period::Week] {
            for wall in [i128::MIN, i128::MAX] {
                assert!(matches!(period.bounds(wall), Err(Error::Capacity(_))));
            }
        }
    }

    #[test]
    fn fixed_calendar_edges_match_the_utc_lattice_and_driver() {
        use crate::zone::temporal_zone::Zone;
        // 1970-01-01 is a Thursday. Use independent wall bounds around epoch.
        for (period, days) in [
            (Period::Year, (0, 365)),
            (Period::Quarter, (0, 90)),
            (Period::Month, (0, 31)),
            (Period::Week, (-3, 4)),
        ] {
            let bounds = (days.0 * NS_DAY, days.1 * NS_DAY);
            for offset in [0, -18_000_000_000_000, 28_800_000_000_000, -501, 501] {
                for end in [false, true] {
                    let quantum = 1000;
                    let expected = if end {
                        (bounds.1 - offset - 1).div_euclid(quantum) * quantum
                    } else {
                        (bounds.0 - offset + quantum - 1).div_euclid(quantum) * quantum
                    };
                    let edge = fixed_boundary(period, end, offset, quantum, 0).unwrap();
                    assert_eq!(edge, (bounds, Some(expected)));
                    let operation = Operation::Boundary {
                        period,
                        mode: if end { 3 } else { 2 },
                        query: false,
                    };
                    let mut cache = FixedBoundaryCache::new(operation, offset, quantum).unwrap();
                    assert_eq!(cache.resolve(-offset, |result| result).unwrap(), edge.1);
                    assert_eq!(
                        cache
                            .resolve(bounds.1 - 1 - offset, |result| result)
                            .unwrap(),
                        edge.1
                    );
                    let next = cache.resolve(bounds.1 - offset, |result| result).unwrap();
                    assert_ne!(next, edge.1);
                    let mut driver =
                        Driver::<Zone>::new(operation, quantum, Some(offset), None, true).unwrap();
                    assert_eq!(driver.point(-offset).unwrap(), edge.1);
                }
            }
        }
        assert_eq!(
            fixed_boundary(Period::Month, false, -1, 40 * NS_DAY, 0)
                .unwrap()
                .1,
            None
        );
    }

    #[test]
    fn boundary_grid_requires_exact_edges_and_checks_only_final_ticks() {
        let boundary = |period, mode, query| Operation::Boundary {
            period,
            mode,
            query,
        };
        let day_end = boundary(Period::Day, 3, false);
        assert!(BoundaryGrid::new(day_end, 500, 1000).is_none());
        assert!(BoundaryGrid::new(boundary(Period::Day, 3, true), 0, 1).is_none());
        let millis = boundary(Period::Tick(1_000_000), 3, false);
        assert!(BoundaryGrid::new(millis, 0, 1_000_000_000).is_none());

        let grid = BoundaryGrid::new(day_end, 0, 1).unwrap();
        let minimum = i128::from(i64::MIN);
        assert_eq!(
            grid.apply(i64::MIN),
            (minimum.div_euclid(NS_DAY) + 1) * NS_DAY - 1
        );
        let week = BoundaryGrid::new(boundary(Period::Week, 2, false), 0, 1).unwrap();
        assert_eq!(week.apply(-1), -3 * NS_DAY);
        let offset = 8 * 3_600_000_000_000;
        let start = BoundaryGrid::new(boundary(Period::Day, 2, false), offset, 1).unwrap();
        let wall = i128::from(i64::MAX) + offset;
        assert_eq!(
            start.apply(i64::MAX),
            wall.div_euclid(NS_DAY) * NS_DAY - offset
        );
    }

    #[test]
    fn round_grid_matches_fixed_driver() {
        use crate::zone::temporal_zone::Zone;
        for (step, mode, offset, quantum) in [
            (0, 0, 0, 1),
            (1, 3, 0, 1),
            (1, 0, 0, 0),
            (3, 1, 0, 2),
            (4, 1, 1, 2),
            (i128::MAX, 2, 0, 1),
            (1, 0, i128::MIN, 1),
        ] {
            assert!(RoundGrid::new(step, mode, offset, quantum).is_none());
        }
        for mode in 0..=2 {
            for offset in [-3000, 0, 3000] {
                for step in [2000, 5000, 10000, i128::from(i64::MAX) * 1000] {
                    let grid = RoundGrid::new(step, mode, offset, 1000).unwrap();
                    let mut driver = Driver::<Zone>::new(
                        Operation::Round { step, mode },
                        1000,
                        Some(offset),
                        None,
                        false,
                    )
                    .unwrap();
                    for tick in [
                        i64::MIN,
                        i64::MIN + 1,
                        -15,
                        -5,
                        -3,
                        -1,
                        0,
                        1,
                        3,
                        5,
                        15,
                        i64::MAX,
                    ] {
                        let expected = driver.point(i128::from(tick) * 1000).unwrap().unwrap();
                        assert_eq!(grid.apply(tick) * 1000, expected);
                        assert_eq!(grid.is_aligned(tick), expected == i128::from(tick) * 1000);
                    }
                }
            }
        }
    }

    #[test]
    fn extreme_grids_check_the_offset_after_rounding() {
        let step = i128::MAX / 1000 * 1000;
        for (wall, offset, mode) in [(1, -3_600_000_000_000, 1), (-1, 3_600_000_000_000, 2)] {
            let target = rounded(wall, step, mode).unwrap();
            assert!(matches!(
                project_fixed(target, offset),
                Err(Error::Capacity(_))
            ));
            assert_eq!(
                project_fixed(rounded(wall, step, 0).unwrap(), offset).unwrap(),
                -offset
            );
        }
    }

    #[test]
    fn period_math_needs_no_python_thread_and_handles_signed_grid() {
        std::thread::spawn(|| {
            assert_eq!(Period::Month.bounds(0).unwrap(), (0, 31 * NS_DAY));
            let zero_year = crate::date_transform::nanos([0, 2, 15, 1, 2, 3, 4, 5]).unwrap();
            let (begin, end) = Period::Month.bounds(zero_year).unwrap();
            assert_eq!(end - begin, 29 * NS_DAY);
            let snap = Snap::new(Period::Month);
            let start = snap.lower(zero_year).unwrap();
            assert_eq!(snap.shift(start, 1).unwrap(), end);
            assert_eq!(rounded(500, 1000, 0).unwrap(), 0);
            assert_eq!(rounded(1500, 1000, 0).unwrap(), 2000);
            assert_eq!(rounded(-500, 1000, 0).unwrap(), 0);
            assert_eq!(rounded(-1500, 1000, 0).unwrap(), -2000);
            assert_eq!(rounded(-1, 1000, 1).unwrap(), 0);
            assert_eq!(rounded(-1, 1000, 2).unwrap(), -1000);
            assert_eq!(align(-1, 1000, true).unwrap(), -1000);
            assert_eq!(align(-1, 1000, false).unwrap(), 0);
        })
        .join()
        .unwrap();
    }

    #[test]
    fn one_prepared_snap_template_serves_independent_wall_dates() {
        std::thread::spawn(|| {
            let monday = Snap::new(Period::NamedWeekday(0));
            let october = Snap::new(Period::NamedMonth(10));
            for (input, week, month) in [
                ([2024, 1, 2], [2024, 1, 1], [2023, 10, 1]),
                ([2024, 7, 8], [2024, 7, 8], [2023, 10, 1]),
                ([2024, 12, 31], [2024, 12, 30], [2024, 10, 1]),
            ] {
                let wall =
                    crate::date_transform::nanos([input[0], input[1], input[2], 12, 0, 0, 0, 0])
                        .unwrap();
                for (template, want) in [(monday, week), (october, month)] {
                    let fields =
                        crate::date_transform::fields(template.lower(wall).unwrap()).unwrap();
                    assert_eq!(fields[..3], want);
                }
            }
        })
        .join()
        .unwrap();
    }

    #[test]
    fn regular_snap_grid_keeps_ties_signed_extremes_and_original_lattice_alignment() {
        let monday = Snap::new(Period::NamedWeekday(0));
        let grid = monday.grid(0, 1_000_000).unwrap().unwrap();
        assert_eq!(grid.nearest(0), -259_200_000);
        assert_eq!(grid.nearest(43_200_000), 345_600_000);
        assert_eq!(
            monday
                .grid(28_800_000_000_000, 1_000_000)
                .unwrap()
                .unwrap()
                .nearest(14_400_000),
            316_800_000
        );
        assert!(Snap::new(Period::Month).grid(0, 1).unwrap().is_none());
        assert!(Snap::new(Period::Tick(1)).grid(0, 1000).unwrap().is_none());
        for offset in [
            0,
            1000,
            123_456_789,
            28_800_000_000_000,
            -18_030_000_000_000,
        ] {
            for quantum in [1, 1000, 1_000_000, 1_000_000_000] {
                for period in [
                    Period::Week,
                    Period::NamedWeekday(0),
                    Period::NamedWeekday(4),
                    Period::Day,
                    Period::Tick(3_600_000_000_000),
                    Period::Tick(1_000_000_000),
                    Period::Tick(1_000_000),
                ] {
                    let spec = Snap::new(period);
                    let Some(grid) = spec.grid(offset, quantum).unwrap() else {
                        continue;
                    };
                    for tick in [i64::MIN, i64::MIN + 1, -1, 0, 1, i64::MAX - 1, i64::MAX] {
                        let source = i128::from(tick) * quantum;
                        let lower = spec.lower(source + offset).unwrap();
                        let upper = spec.shift(lower, 1).unwrap();
                        let a = align(lower - offset, quantum, false).unwrap();
                        let b = align(upper - offset, quantum, false).unwrap();
                        let want = if (source - a).abs() < (b - source).abs() {
                            a
                        } else {
                            b
                        };
                        assert_eq!(grid.nearest(tick), want / quantum);
                    }
                }
            }
        }
    }
}
