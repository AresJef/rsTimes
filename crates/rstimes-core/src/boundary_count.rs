//! Pure boundary-count plans and exact final integer result, shared by columns.
use crate::epoch::Unit;
use crate::opcodes as op;
const NS_DAY: i128 = 86_400_000_000_000;
#[derive(Debug)]
/// Failure during boundary count preparation or arithmetic.
pub enum Error {
    /// The unit or requested result is invalid.
    Value(&'static str),
    /// The coordinate or result exceeds the supported range.
    Capacity(&'static str),
}
/// Which endpoints a boundary difference counts.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Inclusive {
    /// Count one endpoint.
    One,
    /// Count both endpoints.
    Both,
    /// Count neither endpoint.
    Neither,
}

macro_rules! options {
    ($kind:ident, $message:literal, $($name:literal => $value:expr),+ $(,)?) => {
        impl $kind {
            /// Public spellings, also exported for creation-time checks.
            pub const SPELLINGS: &'static [&'static str] = &[$($name),+];

            /// Decode an option independently at each input boundary.
            pub fn parse(value: &str) -> Result<Self, Error> {
                match value {
                    $($name => Ok($value),)+
                    _ => Err(Error::Value($message)),
                }
            }
        }
    };
}

options!(
    Inclusive,
    "inclusive must be 'one', 'both' or 'neither'",
    "one" => Self::One,
    "both" => Self::Both,
    "neither" => Self::Neither,
);

impl Inclusive {
    /// Adjustment applied by the signed boundary difference.
    pub fn adjustment(self) -> i128 {
        match self {
            Self::One => 0,
            Self::Both => 1,
            Self::Neither => -1,
        }
    }
}

#[derive(Clone, Copy)]
/// A unit's boundary lattice.
pub enum Bucket {
    /// Month-based boundaries with a fixed month stride.
    Calendar(u8),
    /// Monday-based week boundaries.
    Week,
    /// Fixed step in nanoseconds.
    Fixed(i128),
}
options!(
    Bucket,
    "unit must be Y, Q, M, W, D, h, m, min, s, ms, us or ns",
    "Y" => Self::Calendar(op::BUCKET_YEAR),
    "Q" => Self::Calendar(op::BUCKET_QUARTER),
    "M" => Self::Calendar(op::BUCKET_MONTH),
    "W" => Self::Week,
    "D" => Self::Fixed(NS_DAY),
    "h" => Self::Fixed(3_600_000_000_000),
    "m" => Self::Fixed(60_000_000_000),
    "min" => Self::Fixed(60_000_000_000),
    "s" => Self::Fixed(1_000_000_000),
    "ms" => Self::Fixed(1_000_000),
    "us" => Self::Fixed(1000),
    "ns" => Self::Fixed(1),
);
impl Bucket {
    /// Compute the boundary index of an epoch coordinate.
    pub fn index(self, value: i128) -> Result<i128, Error> {
        match self {
            Self::Fixed(step) => Ok(value.div_euclid(step)),
            Self::Week => Ok((value.div_euclid(NS_DAY) + 3).div_euclid(7)),
            Self::Calendar(kind) => calendar_index(kind, calendar_ordinal(value)),
        }
    }
}

fn calendar_ordinal(value: i128) -> i128 {
    // Division by a complete nanosecond day leaves room for the epoch offset.
    value.div_euclid(NS_DAY) + 719_163
}

fn calendar_index(kind: u8, ordinal: i128) -> Result<i128, Error> {
    let (year, month, _) = crate::civil::from_ordinal(ordinal).map_err(Error::Capacity)?;
    Ok(month_index(kind, year, month))
}

/// Index a checked Gregorian year and month without constructing an epoch coordinate.
pub fn month_index(kind: u8, year: i128, month: u8) -> i128 {
    let year = year - 1970;
    match kind {
        op::BUCKET_YEAR => year,
        op::BUCKET_QUARTER => year * 4 + i128::from((month - 1) / 3),
        _ => year * 12 + i128::from(month - 1),
    }
}

/// One operation owns its calendar kind and last completed day result.
/// Target reads and errors still occur before this pure integer lookup.
#[derive(Clone, Copy)]
struct CalendarMemo {
    kind: u8,
    last: Option<(i128, i128)>,
}
impl CalendarMemo {
    pub fn new(kind: u8) -> Self {
        Self { kind, last: None }
    }
    fn index(&mut self, ordinal: i128) -> Result<i128, Error> {
        if let Some((previous, index)) = self.last
            && previous == ordinal
        {
            return Ok(index);
        }
        let index = calendar_index(self.kind, ordinal)?;
        self.last = Some((ordinal, index));
        Ok(index)
    }
}

/// A fixed boundary can be counted in storage ticks without a wide division per row.
#[derive(Clone, Copy)]
pub enum TickBucket {
    /// Multiply native ticks by an integral scale.
    Scale(i128),
    /// Divide native ticks by an integral step.
    Divide(i64),
    /// Resolve Monday-based weeks through integral native days.
    Week(i64),
    /// Resolve the boundary through the Gregorian calendar.
    Calendar(Bucket, Unit),
}
impl TickBucket {
    /// Prepare the boundary index for the native storage unit.
    pub fn new(bucket: Bucket, unit: Unit) -> Self {
        // Supported fixed steps and storage units divide exactly; the largest
        // quotient is one day in nanoseconds, comfortably inside i64.
        match bucket {
            Bucket::Fixed(step) if unit.nanos() >= step => Self::Scale(unit.nanos() / step),
            Bucket::Fixed(step) => Self::Divide((step / unit.nanos()) as i64),
            Bucket::Week => Self::Week((NS_DAY / unit.nanos()) as i64),
            _ => Self::Calendar(bucket, unit),
        }
    }
    /// Map one native tick to its boundary index.
    pub fn index(self, tick: i64) -> Result<i128, Error> {
        match self {
            Self::Scale(factor) => Ok(i128::from(tick) * factor),
            Self::Divide(divisor) => Ok(i128::from(tick.div_euclid(divisor))),
            Self::Week(day) => Ok(i128::from((tick.div_euclid(day) + 3).div_euclid(7))),
            Self::Calendar(bucket, unit) => bucket.index(i128::from(tick) * unit.nanos()),
        }
    }
}

/// These two native plans are chosen once, keeping calendar state out of the
/// fixed-unit loop. Static dispatch preserves one shared result/error writer.
pub trait BoundaryIndex {
    /// Read a source boundary index from native ticks.
    fn source(&mut self, tick: i64) -> Result<i128, Error>;
    /// Read a target boundary index from epoch nanoseconds.
    fn target(&mut self, nanos: i128) -> Result<i128, Error>;
}

/// Source and target indexers for a fixed-width boundary lattice.
pub struct FixedIndex {
    /// Indexing rule for stored ticks.
    pub source: TickBucket,
    /// Indexing rule for the target coordinate.
    pub target: Bucket,
}
impl BoundaryIndex for FixedIndex {
    #[inline]
    fn source(&mut self, tick: i64) -> Result<i128, Error> {
        self.source.index(tick)
    }
    #[inline]
    fn target(&mut self, nanos: i128) -> Result<i128, Error> {
        self.target.index(nanos)
    }
}

/// Calendar boundary indexer with reusable month bounds.
pub struct CalendarIndex {
    ticks_per_day: i64,
    source: CalendarMemo,
    target: CalendarMemo,
}
impl CalendarIndex {
    /// Prepare a month stride for a native source unit.
    pub fn new(kind: u8, unit: Unit) -> Self {
        // All four storage resolutions divide a day exactly within i64.
        Self {
            ticks_per_day: (NS_DAY / unit.nanos()) as i64,
            source: CalendarMemo::new(kind),
            target: CalendarMemo::new(kind),
        }
    }
}
impl BoundaryIndex for CalendarIndex {
    #[inline]
    fn source(&mut self, tick: i64) -> Result<i128, Error> {
        // Every source unit has at least 86,400 ticks per day, so even an
        // extreme signed64 tick leaves room for the epoch offset.
        let ordinal = tick.div_euclid(self.ticks_per_day) + 719_163;
        self.source.index(i128::from(ordinal))
    }
    #[inline]
    fn target(&mut self, nanos: i128) -> Result<i128, Error> {
        self.target.index(calendar_ordinal(nanos))
    }
}

/// Compute the signed or absolute distance and apply the inclusion adjustment.
pub fn finish(left: i128, right: i128, absolute: bool, adjustment: i128) -> Result<i64, Error> {
    let mut value = left
        .checked_sub(right)
        .ok_or(Error::Capacity("date difference exceeds native range"))?;
    if absolute {
        value = value
            .checked_abs()
            .ok_or(Error::Capacity("absolute difference exceeds native range"))?;
    }
    value = value
        .checked_add(if value < 0 { -adjustment } else { adjustment })
        .ok_or(Error::Capacity("inclusive difference exceeds native range"))?;
    i64::try_from(value).map_err(|_| {
        Error::Capacity("difference exceeds the full int64 range; choose a coarser diff unit")
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn inclusive_names_and_adjustments() {
        for (name, adjustment) in [("one", 0), ("both", 1), ("neither", -1)] {
            assert_eq!(Inclusive::parse(name).unwrap().adjustment(), adjustment);
        }
        assert!(matches!(
            Inclusive::parse("One"),
            Err(Error::Value("inclusive must be 'one', 'both' or 'neither'"))
        ));
    }

    #[test]
    fn wide_calendar_target_is_narrowed_only_at_the_result() {
        let target = -(1i128 << 80) * 1_000_000_000;
        let year = Bucket::Calendar(0).index(target).unwrap();
        assert_eq!(finish(0, year, false, 0).unwrap(), 38_309_334_171_900_670);
        let day = Bucket::Fixed(NS_DAY).index(target).unwrap();
        assert!(finish(0, day, false, 0).is_err());
    }
    #[test]
    fn exact_boundary_math_is_python_free_and_checks_only_final_capacity() {
        std::thread::spawn(|| {
            assert_eq!(Bucket::parse("W").unwrap().index(0).unwrap(), 0);
            assert_eq!(Bucket::parse("D").unwrap().index(-1).unwrap(), -1);
            assert_eq!(Bucket::parse("M").unwrap().index(0).unwrap(), 0);
            assert_eq!(
                TickBucket::new(Bucket::Fixed(NS_DAY), Unit::Microsecond)
                    .index(i64::MIN)
                    .unwrap(),
                i128::from(i64::MIN.div_euclid(86_400_000_000))
            );
            assert_eq!(finish(0, 0, false, -1).unwrap(), -1);
            assert_eq!(finish(-2, 0, true, 1).unwrap(), 3);
            assert_eq!(
                finish(i128::from(i64::MAX) + 1, 0, false, -1).unwrap(),
                i64::MAX
            );
            assert_eq!(finish(i128::from(i64::MIN), 0, false, 0).unwrap(), i64::MIN);
            assert!(finish(i128::from(i64::MIN), 0, true, 0).is_err());
        })
        .join()
        .unwrap();
    }
}
