//! Shared pure calendar facts; container, validity and timezone are adapters.
use crate::opcodes as op;
/// Fractional clock fields are unchanged by any integral second offset.
pub fn is_whole_second_invariant(code: u8) -> bool {
    matches!(
        code,
        op::QUERY_MILLISECOND | op::QUERY_MICROSECOND | op::QUERY_NANOSECOND
    )
}

const DAY: i128 = 86_400_000_000_000;
#[derive(Debug)]
/// Failure while deriving a calendar fact.
pub enum Error {
    /// The ordinal or coordinate exceeds the supported range.
    Capacity(&'static str),
    /// An unsupported const query reached the kernel.
    Internal(&'static str),
}
/// Return ISO year, week and weekday for the Gregorian date.
pub fn iso_at(year: i64, ordinal: i64) -> Result<[i64; 3], Error> {
    let start = crate::calendar::checked_ordinal(year, 1, 1).map_err(Error::Capacity)?;
    iso_from_start(year, ordinal, start)
}

/// Share ISO arithmetic when the caller has already prepared this year's start.
/// Both ordinals must belong to the same valid Gregorian calendar context.
/// # Errors
/// Preserves capacity errors when resolving an adjacent ISO year.
#[inline]
pub fn iso_from_start(year: i64, ordinal: i64, start: i64) -> Result<[i64; 3], Error> {
    let weekday = (ordinal - 1).rem_euclid(7) + 1;
    let mut week = (ordinal - start + 1 - weekday + 10).div_euclid(7);
    let mut iso_year = year;
    if week < 1 {
        iso_year = year
            .checked_sub(1)
            .ok_or(Error::Capacity("ISO year overflow"))?;
        week = 52 + i64::from(long_year(iso_year)?);
    } else if week == 53 && !long_year(year)? {
        iso_year = year
            .checked_add(1)
            .ok_or(Error::Capacity("ISO year overflow"))?;
        week = 1;
    }
    Ok([iso_year, week, weekday])
}
const fn long_year_cycle() -> [bool; 400] {
    let mut result = [false; 400];
    let mut year = 0;
    while year < 400 {
        let previous = year as i64 - 1;
        let before = previous * 365 + previous.div_euclid(4) - previous.div_euclid(100)
            + previous.div_euclid(400);
        let weekday = before.rem_euclid(7);
        let leap = year % 4 == 0 && (year % 100 != 0 || year % 400 == 0);
        result[year] = weekday == 3 || (weekday == 2 && leap);
        year += 1;
    }
    result
}

const LONG_YEAR_CYCLE: [bool; 400] = long_year_cycle();

/// Return whether the ISO year contains week 53.
pub fn long_year(year: i64) -> Result<bool, Error> {
    if let Ok(bounded) = i32::try_from(year) {
        // The Gregorian400-year cycle also repeats weekdays. This range's
        // January1 always fits the existing ordinal type; preserve the original
        // checked calculation and errors for wider temporary calendar years.
        return Ok(LONG_YEAR_CYCLE[bounded.rem_euclid(400) as usize]);
    }
    let start = crate::calendar::checked_ordinal(year, 1, 1).map_err(Error::Capacity)?;
    let weekday = (start - 1).rem_euclid(7);
    Ok(weekday == 3 || (weekday == 2 && crate::calendar::leap(year)))
}
/// Count Gregorian leap years strictly before the given year.
pub fn leap_count(year: i64) -> i128 {
    let before = i128::from(year) - 1;
    before.div_euclid(4) - before.div_euclid(100) + before.div_euclid(400)
}

/// One resolved local day and its last expensive, target-independent fact.
/// Clock and external timezone/DST work happen before this cache is consulted.
#[derive(Clone, Copy)]
pub struct DayFactCache {
    ordinal: i64,
    fields: [i64; 3],
    result: Option<(u8, i64)>,
}

/// Gregorian fields shared by all wall times on a local day.
#[derive(Clone, Copy)]
pub struct CalendarDay {
    ordinal: i64,
    /// Year, month and day of month.
    pub fields: [i64; 3],
    /// Monday is zero.
    pub weekday: u8,
    /// January first is one.
    pub yearday: u16,
}

impl CalendarDay {
    /// Reuse only the date. Clock fields and daylight status belong to each instant.
    pub fn resolve(ordinal: i64, cache: &mut Option<Self>) -> Result<Self, Error> {
        if let Some(day) = *cache
            && day.ordinal == ordinal
        {
            return Ok(day);
        }
        let fields = crate::calendar::from_ordinal(ordinal).map_err(Error::Capacity)?;
        let [year, month, day] = fields;
        let result = Self {
            ordinal,
            fields,
            weekday: (ordinal.rem_euclid(7) + 6).rem_euclid(7) as u8,
            yearday: crate::calendar::day_of_year(year, month, day) as u16,
        };
        *cache = Some(result);
        Ok(result)
    }
}

/// Prepared conversion from native UTC ticks to local Gregorian ordinals.
/// The fixed offset is stored exactly even for sub-tick time zones.
#[derive(Clone, Copy)]
pub struct LocalDay {
    unit: crate::epoch::Unit,
    offset_ns: i128,
    offset_ticks: Option<i64>,
    ticks_per_day: i64,
}

impl LocalDay {
    /// Prepare a fixed offset in microseconds east of UTC once per column.
    pub fn new(unit: crate::epoch::Unit, offset_us: i64) -> Self {
        let offset_ns = i128::from(offset_us) * 1000;
        let quantum = unit.nanos();
        let offset_ticks = if offset_ns % quantum == 0 {
            i64::try_from(offset_ns / quantum).ok()
        } else {
            None
        };
        Self {
            unit,
            offset_ns,
            offset_ticks,
            ticks_per_day: (DAY / quantum) as i64,
        }
    }

    /// Apply the local offset before flooring, including before the Unix epoch.
    /// Misaligned offsets and overflowing sums use exact wide nanoseconds.
    /// Even signed 64-bit seconds plus an i64 microsecond offset fit in i64 days.
    #[inline]
    pub fn ordinal(self, tick: i64) -> i64 {
        if let Some(offset) = self.offset_ticks
            && let Some(local) = tick.checked_add(offset)
        {
            return local.div_euclid(self.ticks_per_day) + 719_163;
        }
        let wall = i128::from(tick) * self.unit.nanos() + self.offset_ns;
        (wall.div_euclid(DAY) + 719_163) as i64
    }

    /// Query date fields by local ordinal and clock fields by exact wall time.
    #[inline]
    pub fn fact<const Q: u8>(
        self,
        tick: i64,
        target: Option<i64>,
        cached: &mut Option<DayFactCache>,
    ) -> Result<i64, Error> {
        if matches!(
            Q,
            op::QUERY_MILLISECOND | op::QUERY_HOUR..=op::QUERY_NANOSECOND
        ) {
            return fact::<Q>(
                i128::from(tick) * self.unit.nanos() + self.offset_ns,
                target,
                cached,
            );
        }
        date_fact::<Q>(self.ordinal(tick), target, cached)
    }
}

/// Resolve one calendar fact with a const-specialized query selector.
pub fn fact<const Q: u8>(
    wall: i128,
    target: Option<i64>,
    cached: &mut Option<DayFactCache>,
) -> Result<i64, Error> {
    // Scalar clock and weekday requests need no full calendar decomposition.
    let clock = wall.rem_euclid(DAY);
    match Q {
        op::QUERY_MILLISECOND => return Ok((clock / 1_000_000 % 1000) as i64),
        op::QUERY_HOUR => return Ok((clock / 3_600_000_000_000) as i64),
        op::QUERY_MINUTE => return Ok((clock / 60_000_000_000 % 60) as i64),
        op::QUERY_SECOND => return Ok((clock / 1_000_000_000 % 60) as i64),
        op::QUERY_MICROSECOND => return Ok((clock / 1000 % 1_000_000) as i64),
        op::QUERY_NANOSECOND => return Ok((clock % 1000) as i64),
        _ => {}
    }
    let ordinal = i64::try_from(wall.div_euclid(DAY) + 719_163)
        .map_err(|_| Error::Capacity("calendar day overflow"))?;
    date_fact::<Q>(ordinal, target, cached)
}

/// Query a local Gregorian ordinal from the supported timestamp range.
pub fn date_fact<const Q: u8>(
    ordinal: i64,
    target: Option<i64>,
    cached: &mut Option<DayFactCache>,
) -> Result<i64, Error> {
    if Q == op::QUERY_ISO_WEEKDAY || Q == op::QUERY_WEEKDAY {
        return Ok((ordinal - 1).rem_euclid(7) + i64::from(Q == op::QUERY_ISO_WEEKDAY));
    }
    if Q == op::QUERY_IS_WEEKDAY {
        return Ok(i64::from(Some((ordinal - 1).rem_euclid(7)) == target));
    }
    // The query is fixed in ordinary column loops, while formatted output may
    // reuse the day across different queries. Keep that identity explicit.
    let cache_result = matches!(Q, op::QUERY_ISO_YEAR | op::QUERY_ISO_WEEK | op::QUERY_DAYS_IN_YEAR..=op::QUERY_DAYS_BEFORE_MONTH | op::QUERY_DAY_OF_YEAR..=op::QUERY_QUARTER | op::QUERY_IS_LONG_YEAR | op::QUERY_IS_LEAP_YEAR);
    let [year, month, day] = match cached.as_ref() {
        Some(previous) if previous.ordinal == ordinal => {
            if cache_result
                && let Some((query, result)) = previous.result
                && query == Q
            {
                return Ok(result);
            }
            previous.fields
        }
        _ => {
            let fields = crate::calendar::from_ordinal(ordinal).map_err(Error::Capacity)?;
            *cached = Some(DayFactCache {
                ordinal,
                fields,
                result: None,
            });
            fields
        }
    };
    let result = field_fact(Q, [year, month, day], || Ok(ordinal), target)?;
    if cache_result && let Some(previous) = cached.as_mut() {
        previous.result = Some((Q, result));
    }
    Ok(result)
}

/// Resolve a date query from validated Gregorian fields. Only queries needing
/// a day number invoke the ordinal provider.
#[inline]
pub fn field_fact(
    query: u8,
    [year, month, day]: [i64; 3],
    ordinal: impl FnOnce() -> Result<i64, Error>,
    target: Option<i64>,
) -> Result<i64, Error> {
    let start = || crate::calendar::checked_ordinal(year, 1, 1).map_err(Error::Capacity);
    let quarter = (month - 1) / 3 * 3 + 1;
    let month_start = || crate::calendar::checked_ordinal(year, month, 1).map_err(Error::Capacity);
    let quarter_start =
        || crate::calendar::checked_ordinal(year, quarter, 1).map_err(Error::Capacity);
    Ok(match query {
        op::QUERY_WEEKDAY => (ordinal()? - 1).rem_euclid(7),
        op::QUERY_ISO_YEAR..=op::QUERY_ISO_WEEKDAY => iso_at(year, ordinal()?)?[usize::from(query)],
        op::QUERY_DAYS_IN_YEAR => 365 + i64::from(crate::calendar::leap(year)),
        op::QUERY_DAYS_BEFORE_YEAR => start()? - 1,
        op::QUERY_DAYS_IN_QUARTER => (quarter..quarter + 3)
            .map(|m| crate::calendar::days_in_month(year, m))
            .sum(),
        op::QUERY_DAYS_BEFORE_QUARTER => quarter_start()? - start()?,
        op::QUERY_DAY_OF_QUARTER => ordinal()? - quarter_start()? + 1,
        op::QUERY_DAYS_BEFORE_MONTH => month_start()? - start()?,
        op::QUERY_DAY_OF_MONTH | op::QUERY_DAY => day,
        op::QUERY_LEAP_BETWEEN => i64::try_from(
            (leap_count(year) - leap_count(target.ok_or(Error::Internal("missing year target"))?))
                .abs(),
        )
        .map_err(|_| Error::Capacity("leap count overflow"))?,
        op::QUERY_YEAR | op::QUERY_INDEX_YEAR => year,
        op::QUERY_MONTH => month,
        op::QUERY_DAY_OF_YEAR => crate::calendar::day_of_year(year, month, day),
        op::QUERY_DAYS_IN_MONTH => crate::calendar::days_in_month(year, month),
        op::QUERY_QUARTER => (month - 1) / 3 + 1,
        op::QUERY_IS_YEAR => i64::from(Some(year) == target),
        op::QUERY_IS_QUARTER => i64::from(Some((month - 1) / 3 + 1) == target),
        op::QUERY_IS_MONTH => i64::from(Some(month) == target),
        op::QUERY_IS_DAY => i64::from(Some(day) == target),
        op::QUERY_IS_LONG_YEAR => i64::from(long_year(year)?),
        op::QUERY_IS_LEAP_YEAR => i64::from(crate::calendar::leap(year)),
        _ => return Err(Error::Internal("unknown calendar fact")),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn local_day_matches_wide_floor_at_both_limits_and_sub_tick_offsets() {
        use crate::epoch::Unit::*;
        for unit in [Second, Millisecond, Microsecond, Nanosecond] {
            for offset in [-28_800_000_000_i64, -1, 0, 1, 28_800_000_000] {
                let local = LocalDay::new(unit, offset);
                for tick in [i64::MIN, -1, 0, 1, i64::MAX] {
                    let wall = i128::from(tick) * unit.nanos() + i128::from(offset) * 1000;
                    assert_eq!(
                        i128::from(local.ordinal(tick)),
                        wall.div_euclid(DAY) + 719_163
                    );
                }
            }
        }
    }

    #[test]
    fn prepared_iso_start_matches_checked_and_gregorian_cycle() {
        for year in [
            i64::from(i32::MIN),
            -400,
            -1,
            0,
            1,
            400,
            2021,
            i64::from(i32::MAX),
        ] {
            let start = crate::calendar::checked_ordinal(year, 1, 1).unwrap();
            assert_eq!(crate::calendar::ordinal(year, 1, 1), start);
            // Gregorian weekdays and ISO weeks repeat every400 years.
            let canonical = year.rem_euclid(400) + 2000;
            let canonical_start = crate::calendar::checked_ordinal(canonical, 1, 1).unwrap();
            for day_offset in [0, 1, 2, 3, 4, 358, 359, 360, 361, 362, 363, 364] {
                let mut expected = iso_at(canonical, canonical_start + day_offset).unwrap();
                expected[0] += year - canonical;
                assert_eq!(iso_at(year, start + day_offset).unwrap(), expected);
                assert_eq!(
                    iso_from_start(year, start + day_offset, start).unwrap(),
                    expected
                );
            }
        }
        assert!(iso_at(i64::MIN, 0).is_err());
        assert!(iso_at(i64::MAX, 0).is_err());
    }
    #[test]
    fn signed_iso_and_direct_facts_run_without_python() {
        std::thread::spawn(|| {
            let day = crate::calendar::ordinal(2021, 1, 1);
            assert_eq!(iso_at(2021, day).unwrap(), [2020, 53, 5]);
            let zero = crate::calendar::ordinal(0, 1, 4);
            assert_eq!(iso_at(0, zero).unwrap(), [0, 1, 2]);
            let mut memo = None;
            assert_eq!(
                fact::<{ op::QUERY_WEEKDAY }>(-1, None, &mut memo).unwrap(),
                2
            );
            assert!(memo.is_none());
            assert_eq!(
                fact::<{ op::QUERY_NANOSECOND }>(-1, None, &mut memo).unwrap(),
                999
            );
            assert!(memo.is_none());
        })
        .join()
        .unwrap();
    }
}
