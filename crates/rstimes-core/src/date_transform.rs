//! Pure field merge and local calendar transforms, independent of containers.
#[derive(Debug)]
/// Rejected calendar transform or input outside the supported coordinate range.
pub enum Error {
    /// The requested field or transform is invalid.
    Value(String),
    /// The date exceeds the calendar or arithmetic range.
    Capacity(&'static str),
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

    /// Return whether the increment contains a calendar month or whole-day component.
    pub fn shifts_months_and_days(&self) -> bool {
        // The prepared clock delta belongs to the same calendar shift
        // from each time on a given source day, even across midnight.
        self.months != 0 && self.days != 0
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
                get(1).map(|v| (date[1] - 1) / 3 * 3 + v),
                get(2),
            ),
            "month" => (offset, 0, 0, None, get(1)),
            "weekday" => {
                let ordinal = crate::calendar::checked_ordinal(date[0], date[1], date[2])
                    .map_err(Error::Capacity)?;
                (
                    0,
                    offset * 7 + get(1).map_or(0, |v| i128::from(v - (ordinal - 1).rem_euclid(7))),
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
