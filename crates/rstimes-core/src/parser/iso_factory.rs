//! Dedicated ISO factory grammar; ordinary text parsing retains its own policy.
//! No Python date carrier is needed to retain zero/wide years or nanoseconds.
use super::text::{CharacterRead, digit};
use crate::epoch::Unit;

#[derive(Debug)]
/// Failure when reading a dedicated ISO factory value.
pub enum Error {
    /// The input violates ISO calendar or clock syntax.
    Invalid,
    /// The parsed date exceeds supported calendar capacity.
    Overflow(&'static str),
}
impl std::fmt::Display for Error {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Invalid => f.write_str(
                "expected a complete ISO date/time with valid calendar and clock fields",
            ),
            Self::Overflow(message) => f.write_str(message),
        }
    }
}
/// Exact coordinate and offset from the ISO factory grammar.
pub struct NativeParsed {
    /// Parsed local nanoseconds since the epoch.
    pub nanos: i128,
    /// A local 24:00 was carried into the following date.
    pub end_of_day: bool,
    /// Source precision required to store the coordinate.
    pub unit: Unit,
    /// Optional signed offset in microseconds.
    pub offset: Option<i64>,
}
fn invalid() -> Error {
    Error::Invalid
}

#[inline]
fn digits(input: &impl CharacterRead, position: &mut usize, count: usize) -> Result<i64, Error> {
    if count <= 4 {
        let value = input.number(*position, count, 0, 9_999);
        if value < 0 {
            return Err(invalid());
        }
        *position += count;
        return Ok(i64::from(value));
    }
    wide_digits(input, position, count)
}

fn wide_digits(
    input: &impl CharacterRead,
    position: &mut usize,
    count: usize,
) -> Result<i64, Error> {
    let end = position.checked_add(count).ok_or_else(invalid)?;
    if end > input.len() {
        return Err(invalid());
    }
    let mut value = 0_i64;
    for index in *position..end {
        let ch = input.get(index);
        if !digit(ch) {
            return Err(invalid());
        }
        value = value
            .checked_mul(10)
            .and_then(|v| v.checked_add(i64::from(ch - 48)))
            .ok_or(Error::Overflow("ISO year exceeds native integer range"))?;
    }
    *position = end;
    Ok(value)
}

/// Read every fractional digit, retaining only the target's meaningful prefix.
#[inline]
fn fraction(
    input: &impl CharacterRead,
    position: &mut usize,
    precision: u32,
) -> Result<(i64, usize), Error> {
    let start = *position;
    let (value, used, end) = input.fractional_digits(start, precision);
    if used == 0 {
        return Err(invalid());
    }
    *position = end;
    Ok((i64::from(value) * 10_i64.pow(precision - used), end - start))
}

#[inline]
fn clock(
    input: &impl CharacterRead,
    position: &mut usize,
    precision: u32,
) -> Result<(i64, i64, usize), Error> {
    let start = *position;
    let hour = digits(input, position, 2)?;
    let mut minute = 0;
    let mut second = 0;
    let mut compact_seconds = false;
    if input.get(*position) == 58 {
        *position += 1;
        minute = digits(input, position, 2)?;
        if input.get(*position) == 58 {
            *position += 1;
            second = digits(input, position, 2)?;
        }
    } else if digit(input.get(*position)) {
        minute = digits(input, position, 2)?;
        if digit(input.get(*position)) {
            second = digits(input, position, 2)?;
            compact_seconds = true;
        }
    }
    if hour > 24 || minute > 59 || second > 59 {
        return Err(invalid());
    }
    let fields_len = *position - start;
    let seconds = (hour * 60 + minute) * 60 + second;
    let next = input.get(*position);
    let (part, count) = if matches!(next, 46 | 44) {
        *position += 1;
        fraction(input, position, precision)?
    } else if compact_seconds && digit(next) && digit(input.get(*position + 1)) {
        // The common compact form accepts a fractional tail after HHMMSS.
        fraction(input, position, precision)?
    } else {
        (0, 0)
    };
    // Inspect even digits beyond retained precision before carrying midnight.
    if hour == 24
        && (minute != 0
            || second != 0
            || (count != 0
                && (fields_len < 6 || (*position - count..*position).any(|i| input.get(i) != 48))))
    {
        return Err(invalid());
    }
    Ok((seconds, part, count))
}

/// Decode one complete ISO factory value into local native fields and timezone.
pub fn read_native(input: &impl CharacterRead) -> Result<NativeParsed, Error> {
    read_native_with(input, true).and_then(column_date)
}

// A wide candidate must satisfy the column clock grammar before it can
// displace a compact date. For example, -023024 can be an offset rather
// than ordinal day 023 followed by a digit separator and hour 24.
fn column_date(parsed: NativeParsed) -> Result<NativeParsed, Error> {
    if parsed.end_of_day {
        return Err(invalid());
    }
    Ok(parsed)
}

/// Decode ISO syntax, optionally giving complete extended years precedence.
pub fn read_native_with(
    input: &impl CharacterRead,
    wide_year: bool,
) -> Result<NativeParsed, Error> {
    let mut run = 0;
    let year = digits(input, &mut run, 4)?;
    if !wide_year {
        // A valid compact date (including a digit separator) takes precedence.
        let compact_zero = match read_date(input, run, year) {
            Ok(parsed) if year != 0 => {
                let ordinal = parsed.nanos.div_euclid(86_400_000_000_000) + 719_163;
                if !(1..=3_652_059).contains(&ordinal) {
                    return Err(Error::Overflow("ISO date outside years 1 through 9999"));
                }
                return Ok(parsed);
            }
            Ok(_) => true,
            Err(Error::Invalid) => false,
            Err(error) => return Err(error),
        };
        // Width alone cannot distinguish a padded in-range year from overflow.
        // Cap the magnitude independently of the Gregorian validation cycle.
        let mut magnitude = year;
        while digit(input.get(run)) {
            magnitude = (magnitude * 10 + i64::from(input.get(run) - 48)).min(10_000);
            run += 1;
        }
        if run > 4 && input.get(run) == 45 {
            // A compact year-zero date can also spell a padded in-range year.
            // Only a complete extended interpretation can displace that date.
            match read_date(input, run, cycle_year(input, run)) {
                Ok(_) if (1..=9999).contains(&magnitude) => return Err(invalid()),
                Err(error) if !compact_zero => return Err(error),
                _ => {}
            }
        } else if !compact_zero {
            return Err(invalid());
        }
        return Err(Error::Overflow("ISO year outside years 1 through 9999"));
    }
    if !digit(input.get(run)) {
        return read_date(input, run, year);
    }
    while digit(input.get(run)) {
        run += 1;
    }
    if input.get(run) != 45 {
        return read_date(input, 4, year);
    }
    // A dash can also follow a compact date or its clock after a digit
    // separator. The clock may include an arbitrarily long fraction.
    if !matches!(run, 7 | 8 | 10..) {
        return read_width(input, run);
    }
    match read_width(input, run).and_then(column_date) {
        Err(Error::Invalid) => read_date(input, 4, year),
        Err(error @ Error::Overflow(_)) => wide_overflow(input, run, error),
        result => result,
    }
}

#[cold]
fn wide_overflow(
    input: &impl CharacterRead,
    width: usize,
    error: Error,
) -> Result<NativeParsed, Error> {
    match read_date(input, width, cycle_year(input, width)).and_then(column_date) {
        Err(Error::Invalid) => read_width(input, 4),
        _ => Err(error),
    }
}

// The Gregorian 400-year cycle preserves leap dates and ISO week counts.
fn cycle_year(input: &impl CharacterRead, width: usize) -> i64 {
    (0..width).fold(0_i64, |year, i| {
        (year * 10 + i64::from(input.get(i) - 48)) % 400
    })
}

fn read_width(input: &impl CharacterRead, width: usize) -> Result<NativeParsed, Error> {
    let mut position = 0;
    let year = digits(input, &mut position, width)?;
    read_date(input, position, year)
}

fn read_date(
    input: &impl CharacterRead,
    mut position: usize,
    year: i64,
) -> Result<NativeParsed, Error> {
    let dashed = input.get(position) == 45;
    if dashed {
        position += 1;
    }
    if matches!(input.get(position), 87 | 119) {
        position += 1;
        let week = digits(input, &mut position, 2)?;
        return read_week(input, position, year, week, dashed);
    }
    // A second dash after MM rules out an ordinal date. Do not scan the
    // month twice before decoding a delimited calendar date.
    if dashed && input.get(position + 2) == 45 {
        return read_calendar(input, position, year, true);
    }
    let remaining = (position..input.len())
        .take(4)
        .take_while(|&index| digit(input.get(index)))
        .count();
    if remaining == 3 || (dashed && remaining > 3) {
        return read_year_day(input, position, year);
    }
    match read_calendar(input, position, year, dashed) {
        Err(Error::Invalid) if !dashed && remaining > 3 => read_year_day(input, position, year),
        value => value,
    }
}

fn read_week(
    input: &impl CharacterRead,
    position: usize,
    year: i64,
    week: i64,
    dashed: bool,
) -> Result<NativeParsed, Error> {
    let (first, last) = crate::calendar::iso_year_start(year).map_err(Error::Overflow)?;
    if !(1..=last).contains(&week) {
        return Err(invalid());
    }
    let weekday_end = match input.get(position) {
        45 => position + 2,
        ch if digit(ch) => position + 1,
        _ => position,
    };
    // Select the same separator as Pydt for shared ISO week spellings. A
    // digit used as separator changes the parity of a compact week suffix.
    let common_end = if dashed {
        if input.get(position) == 45 && !digit(input.get(position + 2)) {
            weekday_end
        } else {
            position
        }
    } else if digit(input.get(position)) {
        let count = (position..input.len())
            .take_while(|&index| digit(input.get(index)))
            .count();
        position + usize::from(count == 1 || count % 2 == 0)
    } else {
        position
    };
    let finish = |end| {
        let day = if end == position {
            1
        } else {
            match input.get(end - 1) {
                ch @ 49..=55 => i64::from(ch - 48),
                _ => return Err(invalid()),
            }
        };
        let ordinal = crate::calendar::iso_ordinal_from_year_start(first, week, day)
            .map_err(Error::Overflow)?;
        read_tail(input, end, ordinal)
    };
    match finish(common_end) {
        // Preserve column extensions such as a dashed weekday on basic weeks
        // when the shared spelling does not provide a complete interpretation.
        Err(Error::Invalid) if weekday_end != common_end => finish(weekday_end),
        value => value,
    }
}

fn read_year_day(
    input: &impl CharacterRead,
    mut position: usize,
    year: i64,
) -> Result<NativeParsed, Error> {
    let day = digits(input, &mut position, 3)?;
    if !(1..=365 + i64::from(crate::calendar::leap(year))).contains(&day) {
        return Err(invalid());
    }
    let ordinal = crate::calendar::year_day_ordinal(year, day).map_err(Error::Overflow)?;
    read_tail(input, position, ordinal)
}

fn read_calendar(
    input: &impl CharacterRead,
    mut position: usize,
    year: i64,
    dashed: bool,
) -> Result<NativeParsed, Error> {
    let month = digits(input, &mut position, 2)?;
    if dashed {
        if input.get(position) != 45 {
            return Err(invalid());
        }
        position += 1;
    }
    let day = digits(input, &mut position, 2)?;
    if !(1..=12).contains(&month)
        || !(1..=crate::calendar::days_in_month(year, month)).contains(&day)
    {
        return Err(invalid());
    }
    let ordinal =
        crate::calendar::checked_ordinal_valid(year, month, day).map_err(Error::Overflow)?;
    read_tail(input, position, ordinal)
}

fn read_tail(
    input: &impl CharacterRead,
    mut position: usize,
    ordinal: i64,
) -> Result<NativeParsed, Error> {
    let mut nanos = (i128::from(ordinal) - 719_163) * 86_400_000_000_000;
    let mut unit = Unit::Microsecond;
    let mut end_of_day = false;
    let mut offset = None;
    if position < input.len() {
        // Exactly one separator code point; the view retains its input owner.
        position += 1;
        let (seconds, part, count) = clock(input, &mut position, 9)?;
        end_of_day = seconds == 86_400;
        nanos += i128::from(seconds * 1_000_000_000 + part);
        if count > 6 {
            unit = Unit::Nanosecond;
        }
        match input.get(position) {
            90 | 122 => {
                position += 1;
                offset = Some(0);
            }
            43 | 45 => {
                let negative = input.get(position) == 45;
                position += 1;
                let (seconds, part, _) = clock(input, &mut position, 6)?;
                if seconds >= 86_400 {
                    return Err(invalid());
                }
                let value = seconds * 1_000_000 + part;
                offset = Some(if negative { -value } else { value });
            }
            _ => {}
        }
    }
    if position != input.len() {
        return Err(invalid());
    }
    Ok(NativeParsed {
        nanos,
        end_of_day,
        unit,
        offset,
    })
}

#[cfg(test)]
mod native_tests {
    use super::*;

    fn read_native(text: &str) -> Result<NativeParsed, Error> {
        let mut scratch = Vec::new();
        super::read_native(&crate::parser::text::Utf8View::new(
            text,
            &mut scratch,
            Default::default(),
        ))
    }
    #[test]
    fn narrow_capacity_follows_complete_iso_validation() {
        use crate::parser::text::{ByteView, CodepointSlice};
        let narrow =
            |text: &str| read_native_with(&ByteView(text.as_bytes(), Default::default()), false);
        for text in [
            "02024-02-29",
            "00001-01-01",
            "000001-001",
            "00000101-01-01",
            "0000001-01-01",
            "09999-W01-1",
            "09999-12-31T24:00",
            "02024-02-30",
            "00000-02-30",
            "00000-01-01T24:01",
            "010000-01-01T00:00+24:00",
            "0000-02-30",
            "0000-01-01T25:00",
            "10000-02-30",
            "10000-01-01T00:00+24:00",
            "99999999999999999999999-01-01T25",
        ] {
            assert!(matches!(narrow(text), Err(Error::Invalid)), "{text}");
        }
        for text in [
            "0000-01-01",
            "00000-01-01",
            "00000101-12:30",
            "010000-01-01",
            "10000-01-01",
            "9999-12-31T24:00",
            "10000-02-29",
            "99999999999999999999999-01-01",
        ] {
            assert!(matches!(narrow(text), Err(Error::Overflow(_))), "{text}");
        }
        assert_eq!(
            narrow("20000229-023024").unwrap().nanos,
            951_791_424_000_000_000
        );
        assert!(narrow("0001-01-01").is_ok());
        assert!(narrow("9999-12-31T23:59:59").is_ok());
        let mut points: Vec<_> = "2024-02-29T12:00".chars().map(u32::from).collect();
        points[10] = 0xd800;
        let parsed = read_native_with(&CodepointSlice(&points, Default::default()), false).unwrap();
        assert_eq!(parsed.nanos, 1_709_208_000_000_000_000);
    }

    #[test]
    fn padded_years_do_not_change_compact_or_wide_interpretations() {
        use crate::parser::text::ByteView;
        let narrow =
            |text: &str| read_native_with(&ByteView(text.as_bytes(), Default::default()), false);
        for year in 1..=9999 {
            let padded = format!("{year:05}-01-01");
            assert!(matches!(narrow(&padded), Err(Error::Invalid)), "{padded}");
            let compact = narrow(&format!("{year:04}0101-01-02")).unwrap();
            let explicit = narrow(&format!("{year:04}-01-01T01-02")).unwrap();
            assert_eq!(compact.nanos, explicit.nanos);
            assert_eq!(compact.offset, Some(-7_200_000_000));
            assert_eq!(compact.unit, Unit::Microsecond);
            assert!(!compact.end_of_day);
        }
        let zeros = "0".repeat(4096);
        for suffix in ["2024-02-29", "1-001", "9999-W01-1"] {
            assert!(matches!(
                narrow(&format!("{zeros}{suffix}")),
                Err(Error::Invalid)
            ));
        }
        for suffix in ["0-01-01", "10000-02-29"] {
            assert!(matches!(
                narrow(&format!("{zeros}{suffix}")),
                Err(Error::Overflow(_))
            ));
        }
        assert_eq!(
            read_native("02024-02-29").unwrap().nanos,
            1_709_164_800_000_000_000
        );
        let compact = narrow("20000229-01-02").unwrap();
        assert_eq!(compact.nanos, 951_786_000_000_000_000);
        assert_eq!(compact.offset, Some(-7_200_000_000));
    }

    #[test]
    fn invalid_wide_clock_does_not_mask_compact_time_or_offset() {
        let clock = read_native("20000229-023024").unwrap();
        assert_eq!(clock.nanos, 951_791_424_000_000_000);
        let offset = read_native("2000022902021234567890123-023024").unwrap();
        assert_eq!(offset.offset, Some(-9_024_000_000));
        assert!(read_native("2024-02-29T24").is_err());
        assert!(read_native("2024-02-29T24:00").is_err());
    }

    #[test]
    fn strict_iso_and_source_width_run_without_python_on_a_worker() {
        std::thread::spawn(|| {
            let p = read_native("2024-01-02T00:00:00.000000001+00:00")
                .unwrap_or_else(|error| panic!("{error}"));
            assert_eq!(p.nanos, 1_704_153_600_000_000_001);
            assert_eq!(p.offset, Some(0));
            assert_eq!(p.unit, Unit::Nanosecond);
            let p = read_native("0000-01-01").unwrap_or_else(|error| panic!("{error}"));
            assert_eq!(p.nanos, -62_167_219_200_000_000_000);
            let p = read_native("2024-01-02🕓12:30").unwrap_or_else(|error| panic!("{error}"));
            assert_eq!(p.nanos / 1_000_000_000, 1_704_198_600);
            let p = read_native("2024-01-02T00:00:00.123456789999")
                .unwrap_or_else(|error| panic!("{error}"));
            assert_eq!(p.nanos.rem_euclid(1_000_000_000), 123_456_789);
            for text in [
                "2024-02-30",
                "2021-W53-7",
                "2023-366",
                "Jan 2 2024",
                "2024-01-02 tail",
            ] {
                assert!(read_native(text).is_err(), "{text}");
            }
        })
        .join()
        .expect("native ISO worker must not panic");
    }
}
