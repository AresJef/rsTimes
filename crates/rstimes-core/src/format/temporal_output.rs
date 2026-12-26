//! Pure numeric and ISO output shared by typed date containers.

/// Exact ASCII missing words accepted by temporal column inputs.
pub const MISSING_TEXT: [&std::ffi::CStr; 6] = [c"NaT", c"NAT", c"nat", c"NaN", c"NAN", c"nan"];

/// Recognize the empty string and the exact missing words.
pub fn missing_text(value: &str) -> bool {
    value.is_empty()
        || (value.len() == 3
            && MISSING_TEXT
                .iter()
                .any(|word| word.to_bytes() == value.as_bytes()))
}
use std::fmt::Write as _;

macro_rules! iso_precisions {
    ($($precision:literal => $($name:literal)|+),+ $(,)?) => {
        /// Accepted timespec spellings for ISO output.
        pub const TIMESPEC_SPELLINGS: &[&str] = &[$($($name,)+)+];

        /// Decode the accepted ISO output precision names.
        pub fn iso_precision(timespec: &str) -> Option<u8> {
            match timespec {
                $($($name)|+ => Some($precision),)+
                _ => None,
            }
        }
    }
}

iso_precisions!(
    0 => "auto",
    1 => "hours" | "h",
    2 => "minutes" | "m" | "min",
    3 => "seconds" | "s",
    4 => "milliseconds" | "ms",
    5 => "microseconds" | "us",
    6 => "nanoseconds" | "ns",
);

/// Exact integer ratio, rounded once to binary64, retaining the reference algorithm.
/// Source ticks plus a legal offset fit 95 bits; the scaled significand fits u128.
#[inline]
pub fn seconds_float(tick: i128, denominator: u64) -> f64 {
    if tick == 0 {
        return 0.0;
    }
    let numerator = tick.unsigned_abs();
    if denominator == 1 {
        return tick as f64;
    }
    if denominator <= 1 << 53 && numerator <= 1 << 53 {
        return tick as i64 as f64 / denominator as f64;
    }
    let denominator = u128::from(denominator);
    let mut exponent =
        (127 - numerator.leading_zeros()) as i32 - (127 - denominator.leading_zeros()) as i32;
    if (exponent >= 0 && numerator < (denominator << exponent as u32))
        || (exponent < 0 && (numerator << (-exponent) as u32) < denominator)
    {
        exponent -= 1;
    }
    let shift = 52 - exponent;
    let (n, d) = if shift >= 0 {
        (numerator << shift as u32, denominator)
    } else {
        (numerator, denominator << (-shift) as u32)
    };
    let mut significand = n / d;
    let remainder = n % d;
    if remainder > d - remainder || remainder == d - remainder && significand & 1 != 0 {
        significand += 1;
    }
    if significand == 1_u128 << 53 {
        significand >>= 1;
        exponent += 1;
    }
    f64::from_bits(
        (u64::from(tick < 0) << 63)
            | (((exponent + 1023) as u64) << 52)
            | (significand as u64 & ((1_u64 << 52) - 1)),
    )
}

/// Preserve fractions from offsets finer than the input unit.
pub fn wall_seconds(nanos: i128, unit: crate::epoch::Unit) -> f64 {
    let ticks = unit.ticks(nanos);
    if ticks * unit.nanos() == nanos {
        seconds_float(ticks, unit.ticks_per_second())
    } else {
        seconds_float(nanos, 1_000_000_000)
    }
}

/// Write a sign followed by at least four decimal digits.
pub fn write_signed_year(out: &mut impl std::fmt::Write, year: i64) {
    if year < 0 {
        let _ = out.write_char('-');
    }
    let magnitude = year.unsigned_abs();
    if magnitude < 10_000 {
        push_padded_digits::<4>(out, magnitude);
    } else {
        let _ = write!(out, "{magnitude}");
    }
}

/// Render validated local fields as ctime text.
pub fn ctime_text(output: &mut String, fields: &[i64; 8], weekday: usize) {
    const DAYS: [&str; 7] = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
    const MONTHS: [&str; 12] = [
        "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
    ];
    let [year, month, day, hour, minute, second, ..] = *fields;
    let day_name = DAYS[weekday];
    let month_name = MONTHS[(month - 1) as usize];
    output.clear();
    output.push_str(day_name);
    output.push(' ');
    output.push_str(month_name);
    output.push(' ');
    if day < 10 {
        output.push(' ');
        output.push(char::from(b'0' + day as u8));
    } else {
        push_padded_digits::<2>(output, day as u64);
    }
    for (sep, part) in [(' ', hour), (':', minute), (':', second)] {
        output.push(sep);
        push_padded_digits::<2>(output, part as u64);
    }
    output.push(' ');
    write_signed_year(output, year);
}

fn write_offset(result: &mut String, offset: i64) {
    let sign = if offset < 0 { '-' } else { '+' };
    let offset = offset.unsigned_abs();
    let second = offset / 1_000_000;
    let micros = offset % 1_000_000;
    let _ = write!(result, "{sign}{:02}:{:02}", second / 3600, second / 60 % 60);
    if !second.is_multiple_of(60) || micros != 0 {
        let _ = write!(result, ":{:02}", second % 60);
    }
    if micros != 0 {
        let _ = write!(result, ".{micros:06}");
    }
}
// Only validated calendar fields and already-truncated fractional
// seconds reach this writer. Require the whole number to fit its width.
#[inline]
pub(super) fn push_padded_digits<const WIDTH: usize>(
    result: &mut impl std::fmt::Write,
    mut number: u64,
) {
    let mut digits = [b'0'; WIDTH];
    for digit in digits.iter_mut().rev() {
        *digit += (number % 10) as u8;
        number /= 10;
    }
    assert_eq!(number, 0, "calendar component exceeds its digit width");
    for digit in digits {
        let _ = result.write_char(char::from(digit));
    }
}

/// Write the ISO date and time using the selected fraction width and optional offset.
pub fn iso_text(
    result: &mut String,
    fields: [i64; 8],
    sep: &str,
    precision: u8,
    offset: Option<i64>,
) {
    let [
        year,
        month,
        day,
        hour,
        minute,
        second,
        microsecond,
        nanosecond,
    ] = fields;
    result.clear();
    result.reserve(40);
    write_signed_year(result, year);
    result.push('-');
    push_padded_digits::<2>(result, month as u64);
    result.push('-');
    push_padded_digits::<2>(result, day as u64);
    result.push_str(sep);
    push_padded_digits::<2>(result, hour as u64);
    if precision != 1 {
        result.push(':');
        push_padded_digits::<2>(result, minute as u64);
    }
    if precision != 1 && precision != 2 {
        result.push(':');
        push_padded_digits::<2>(result, second as u64);
    }

    let fraction = (microsecond * 1_000 + nanosecond) as u64;
    match precision {
        4 => {
            result.push('.');
            push_padded_digits::<3>(result, fraction / 1_000_000);
        }
        5 => {
            result.push('.');
            push_padded_digits::<6>(result, fraction / 1_000);
        }
        6 => {
            result.push('.');
            push_padded_digits::<9>(result, fraction);
        }
        0 if nanosecond != 0 => {
            result.push('.');
            push_padded_digits::<9>(result, fraction);
        }
        0 if microsecond != 0 => {
            result.push('.');
            push_padded_digits::<6>(result, fraction / 1_000);
        }
        _ => {}
    }
    if let Some(offset) = offset {
        write_offset(result, offset);
    }
}
