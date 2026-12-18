//! Pure field merge and local calendar transforms, independent of containers.
#[derive(Debug)]
/// Rejected calendar transform or input outside the supported coordinate range.
pub enum Error {
    /// The requested field or transform is invalid.
    Value(String),
    /// The date exceeds the calendar or arithmetic range.
    Capacity(&'static str),
}

/// Whether a calendar field accepts a stored selector name.
#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Selector {
    /// Only numeric field values are accepted.
    Numeric,
    /// Recognize a month name.
    Month,
    /// Recognize a weekday name.
    Weekday,
}

/// A component's public parameter label and accepted values.
#[derive(Clone, Copy, PartialEq, Eq)]
pub struct Role {
    /// Public component label.
    pub parameter: &'static str,
    /// Whether None can retain this field.
    pub optional: bool,
    /// Recognized name family.
    pub selector: Selector,
    /// Inclusive numeric limits when the field is bounded.
    pub bounds: Option<(i64, i64)>,
}

const fn required(parameter: &'static str) -> Role {
    Role {
        parameter,
        optional: false,
        selector: Selector::Numeric,
        bounds: None,
    }
}

const fn bounded(parameter: &'static str, low: i64, high: i64) -> Role {
    Role {
        optional: true,
        bounds: Some((low, high)),
        ..required(parameter)
    }
}

/// Ordered roles for field replacement and adjustment.
pub const FIELDS: &[Role] = &[
    Role {
        optional: true,
        ..required("year")
    },
    bounded("month", 1, 12),
    bounded("day", 1, 31),
    bounded("hour", 0, 23),
    bounded("minute", 0, 59),
    bounded("second", 0, 59),
    bounded("microsecond", 0, 999_999),
    bounded("nanosecond", 0, 999),
];
const INCREMENTS: &[Role] = &[
    required("years"),
    required("quarters"),
    required("months"),
    required("weeks"),
    required("days"),
    required("hours"),
    required("minutes"),
    required("seconds"),
    required("milliseconds"),
    required("microseconds"),
    required("nanoseconds"),
];
const OFFSET: Role = required("offset");
const DAY: Role = FIELDS[2];
/// Month position within a quarter.
pub const QUARTER_MONTH: Role = bounded("month", 1, 3);
/// Monday-based weekday selector.
pub const WEEKDAY: Role = Role {
    selector: Selector::Weekday,
    ..bounded("weekday", 0, 6)
};

/// Resolve a one-based month in the source quarter.
#[inline]
pub fn quarter_month(month: i64, part: i64) -> i64 {
    (month - 1) / 3 * 3 + part
}

/// Signed displacement within the current Monday-based week.
#[inline]
pub fn weekday_shift(current: i64, target: i64) -> i64 {
    target - current
}

/// Look up the ordered component roles of a transform.
pub const fn roles(kind: &str) -> Option<&'static [Role]> {
    Some(match kind.as_bytes() {
        b"replace" | b"adjust" => FIELDS,
        b"add" | b"sub" => INCREMENTS,
        b"year" => {
            const {
                &[
                    OFFSET,
                    Role {
                        selector: Selector::Month,
                        ..FIELDS[1]
                    },
                    DAY,
                ]
            }
        }
        b"quarter" => const { &[OFFSET, QUARTER_MONTH, DAY] },
        b"month" => const { &[OFFSET, DAY] },
        b"weekday" => const { &[OFFSET, WEEKDAY] },
        b"day" => const { &[OFFSET] },
        b"is_year" => const { &[required("year")] },
        b"is_quarter" => const { &[required("quarter")] },
        b"is_month" => {
            const {
                &[Role {
                    selector: Selector::Month,
                    ..required("month")
                }]
            }
        }
        b"is_weekday" => {
            const {
                &[Role {
                    selector: Selector::Weekday,
                    ..required("weekday")
                }]
            }
        }
        b"is_day" => const { &[required("day")] },
        _ => return None,
    })
}

const NS_DAY: i128 = 86_400_000_000_000;
fn split_wall(ns: i128) -> Result<([i64; 3], i128), Error> {
    let ordinal = i64::try_from(ns.div_euclid(NS_DAY) + 719_163)
        .map_err(|_| Error::Capacity("calendar day exceeds native range"))?;
    let date = crate::calendar::from_ordinal(ordinal).map_err(Error::Capacity)?;
    Ok((date, ns.rem_euclid(NS_DAY)))
}

fn compose_wall(date: [i64; 3], clock: i128) -> Result<i128, Error> {
    let [year, month, day] = date;
    let ordinal = crate::calendar::checked_ordinal(year, month, day).map_err(Error::Capacity)?;
    Ok((i128::from(ordinal) - 719_163) * NS_DAY + clock)
}

/// Split a wall coordinate into calendar fields and separate microsecond and nanosecond components.
pub fn fields(ns: i128) -> Result<[i64; 8], Error> {
    let (date, clock) = split_wall(ns)?;
    Ok([
        date[0],
        date[1],
        date[2],
        (clock / 3_600_000_000_000) as i64,
        (clock / 60_000_000_000 % 60) as i64,
        (clock / 1_000_000_000 % 60) as i64,
        (clock / 1000 % 1_000_000) as i64,
        (clock % 1000) as i64,
    ])
}
/// Convert canonical calendar and clock fields to integer nanoseconds since the epoch.
pub fn nanos(f: [i64; 8]) -> Result<i128, Error> {
    let clock = ((i128::from(f[3]) * 60 + i128::from(f[4])) * 60 + i128::from(f[5]))
        * 1_000_000_000
        + i128::from(f[6]) * 1000
        + i128::from(f[7]);
    compose_wall([f[0], f[1], f[2]], clock)
}

/// Relative calendar and clock displacement prepared for repeated application.
pub struct Increment {
    months: i128,
    days: i128,
    clock: i128,
}

impl Increment {
    /// Return whether every component is zero.
    pub fn is_zero(&self) -> bool {
        self.months == 0 && self.days == 0 && self.clock == 0
    }

    /// A month shift depends on the source date, but not its time of day.
    pub fn shifts_months(&self) -> bool {
        self.months != 0
    }
}

fn read_increment(subtract: bool, get: impl Fn(usize) -> Option<i64>) -> Result<Increment, Error> {
    let required = |i| get(i).ok_or(Error::Capacity("required component was not prepared"));
    let sign = if subtract { -1 } else { 1 };
    let months =
        (i128::from(required(0)?) * 12 + i128::from(required(1)?) * 3 + i128::from(required(2)?))
            * sign;
    let days = (i128::from(required(3)?) * 7 + i128::from(required(4)?)) * sign;
    let clock = ((((i128::from(required(5)?) * 60 + i128::from(required(6)?)) * 60
        + i128::from(required(7)?))
        * 1000
        + i128::from(required(8)?))
        * 1000
        + i128::from(required(9)?))
        * 1000
        + i128::from(required(10)?);
    Ok(Increment {
        months,
        days,
        clock: clock * sign,
    })
}

/// Combine public scalar increment fields using checked calendar and clock arithmetic.
pub fn scalar_increment(kind: &str, get: impl Fn(usize) -> Option<i64>) -> Option<Increment> {
    match kind {
        "add" | "sub" => read_increment(kind == "sub", get).ok(),
        _ => None,
    }
}

/// Fold a short, purely relative local move once for the whole column.
pub fn short_wall_shift(
    kind: &str,
    increment: Option<&Increment>,
    scalar_day: impl FnOnce() -> Option<i64>,
) -> Option<i128> {
    let (days, clock) = if let Some(increment) = increment.filter(|value| value.months == 0) {
        (increment.days, increment.clock)
    } else if kind == "day" {
        (i128::from(scalar_day()?), 0)
    } else {
        return None;
    };
    (-27..=27).contains(&days).then_some(days * NS_DAY + clock)
}

/// Convert a short wall displacement and fixed UTC offsets (all in nanos)
/// to an exact signed tick displacement. Fall back to wide arithmetic if
/// the displacement itself does not fit: the final instant may still fit.
/// The caller supplies the positive tick size of the selected epoch unit.
pub fn fixed_tick_shift(
    delta_ns: i128,
    source_ns: i128,
    output_ns: i128,
    tick_ns: i128,
) -> Option<i64> {
    let total = delta_ns.checked_add(source_ns)?.checked_sub(output_ns)?;
    crate::precision::epoch_tick(total, tick_ns, false).ok()
}

/// Prepare a per-call calendar move for naive or fixed-offset inputs only.
/// The getter must distinguish a column (None) from an omitted scalar
/// (Some(None)). Reuse the translation only within the source local day,
/// even when the clock increment carries the result into another day.
pub fn fixed_day_move(
    kind: &str,
    increment: Option<&Increment>,
    scalar: impl Fn(usize) -> Option<Option<i64>>,
) -> Option<impl FnMut(i128) -> Result<i128, Error>> {
    if !(increment.is_some_and(Increment::shifts_months)
        || matches!(kind, "year" | "quarter" | "month" | "weekday"))
        || !(0..roles(kind)?.len()).all(|i| scalar(i).is_some())
    {
        return None;
    }
    let mut previous = None;
    Some(move |wall| {
        if let Some((begin, end, delta)) = previous
            && begin <= wall
            && wall < end
        {
            // The cached target is an i64 ordinal in nanos plus at most
            // i64 hours and smaller components (< 10^33 ns in total).
            // Within one source day the result differs by less than NS_DAY.
            return Ok(wall + delta);
        }
        let (target, clock) = moved_wall(wall, kind, increment, |i| scalar(i).flatten())?;
        let begin = wall - clock;
        previous = Some((begin, begin + NS_DAY, target - wall));
        Ok(target)
    })
}

/// A source in either host is at most an i64 second coordinate with a
/// subday offset. A short shift preserves the old intermediate day capacity.
#[inline(always)]
pub fn shift_wall(wall: i128, delta: i128) -> Result<i128, Error> {
    wall.checked_add(delta)
        .ok_or(Error::Capacity("calendar clock increment overflow"))
}

/// Apply one field replacement or additive calendar transform to a local coordinate.
pub fn transform(
    wall: i128,
    kind: &str,
    increment: Option<&Increment>,
    get: impl Fn(usize) -> Option<i64>,
) -> Result<i128, Error> {
    if matches!(kind, "replace" | "adjust") {
        let mut f = fields(wall)?;
        for (i, field) in f.iter_mut().enumerate() {
            if let Some(value) = get(i) {
                *field = value;
            }
        }
        if get(6).is_some() && get(7).is_none() {
            f[7] = 0;
        }
        let last = crate::calendar::days_in_month(f[0], f[1]);
        if f[2] > last {
            if kind == "replace" {
                return Err(Error::Value(format!(
                    "day {} is invalid for year {} and month {}",
                    f[2], f[0], f[1]
                )));
            }
            f[2] = last;
        }
        return nanos(f);
    }
    moved_wall(wall, kind, increment, get).map(|(value, _)| value)
}

/// Calendar movement and its established source time within the day.
/// A caller with immutable scalar arguments may reuse this split for its run.
pub fn moved_wall(
    wall: i128,
    kind: &str,
    increment: Option<&Increment>,
    get: impl Fn(usize) -> Option<i64>,
) -> Result<(i128, i128), Error> {
    let (date, source_clock) = split_wall(wall)?;
    let required = |i| get(i).ok_or(Error::Capacity("required component was not prepared"));
    let (months, days, clock_delta, month, day) = if matches!(kind, "add" | "sub") {
        let row;
        let prepared = match increment {
            Some(prepared) => prepared,
            None => {
                row = read_increment(kind == "sub", &get)?;
                &row
            }
        };
        (prepared.months, prepared.days, prepared.clock, None, None)
    } else {
        let offset = i128::from(required(0)?);
        match kind {
            "year" => (offset * 12, 0, 0, get(1), get(2)),
            "quarter" => (
                offset * 3,
                0,
                0,
                get(1).map(|v| quarter_month(date[1], v)),
                get(2),
            ),
            "month" => (offset, 0, 0, None, get(1)),
            "weekday" => {
                let ordinal = crate::calendar::checked_ordinal(date[0], date[1], date[2])
                    .map_err(Error::Capacity)?;
                (
                    0,
                    offset * 7
                        + get(1).map_or(0, |v| {
                            i128::from(weekday_shift((ordinal - 1).rem_euclid(7), v))
                        }),
                    0,
                    None,
                    None,
                )
            }
            "day" => (0, offset, 0, None, None),
            _ => return Err(Error::Capacity("unknown calendar transform")),
        }
    };
    let moved =
        crate::calendar::move_date(date, months, days, month, day).map_err(Error::Capacity)?;
    let value = compose_wall(moved, source_clock)?
        .checked_add(clock_delta)
        .ok_or(Error::Capacity("calendar clock increment overflow"))?;
    Ok((value, source_clock))
}

#[cfg(test)]
mod tests {
    #[test]
    fn tick_shift_checks_only_the_combined_displacement() {
        use super::fixed_tick_shift;
        assert_eq!(fixed_tick_shift(999_000, 2_000, 1_000, 1_000_000), Some(1));
        assert_eq!(fixed_tick_shift(-1, 0, 0, 1_000), None);
        let wide = i128::from(i64::MAX) + 1;
        assert_eq!(fixed_tick_shift(wide, 0, 0, 1), None);
        assert_eq!(fixed_tick_shift(wide, 0, 1, 1), Some(i64::MAX));
    }

    #[test]
    fn local_field_math_is_native_and_keeps_exact_nanoseconds() {
        std::thread::spawn(|| {
            let source = super::nanos([2024, 1, 31, 12, 0, 0, 123456, 789]).unwrap();
            let shifted = super::transform(source, "month", None, |i| [Some(1), None][i]).unwrap();
            assert_eq!(
                super::fields(shifted).unwrap(),
                [2024, 2, 29, 12, 0, 0, 123456, 789]
            );
            let leap = super::nanos([2024, 2, 29, 12, 0, 0, 0, 0]).unwrap();
            let args = [1, 0, -12, 0, 0, 0, 0, 0, 0, 1, -1000];
            assert_eq!(
                super::transform(leap, "add", None, |i| Some(args[i])).unwrap(),
                leap
            );
        })
        .join()
        .unwrap();
    }
}
