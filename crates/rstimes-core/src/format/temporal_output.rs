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

/// Decode the accepted ISO output precision names.
pub fn iso_precision(timespec: &str) -> Option<u8> {
    Some(match timespec {
        "auto" => 0,
        "hours" | "h" => 1,
        "minutes" | "m" | "min" => 2,
        "seconds" | "s" => 3,
        "milliseconds" | "ms" => 4,
        "microseconds" | "us" => 5,
        "nanoseconds" | "ns" => 6,
        _ => return None,
    })
}

/// Exact integer ratio, rounded once to binary64, retaining the reference algorithm.
/// Source ticks plus a legal offset fit 95 bits; the scaled significand fits u128.
pub fn seconds_float(tick: i128, denominator: u64) -> f64 {
    if tick == 0 {
        return 0.0;
    }
    let numerator = tick.unsigned_abs();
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

/// Render validated local fields as ctime text.
pub fn ctime_text(fields: &[i64; 8], weekday: usize) -> String {
    const DAYS: [&str; 7] = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
    const MONTHS: [&str; 12] = [
        "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
    ];
    let [year, month, day, hour, minute, second, ..] = *fields;
    let day_name = DAYS[weekday];
    let month_name = MONTHS[(month - 1) as usize];
    let mut output = String::with_capacity(36);
    let _ = write!(
        output,
        "{day_name} {month_name} {day:2} {hour:02}:{minute:02}:{second:02} {year:04}"
    );
    output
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
// Only validated calendar fields (0..=60) and already-truncated fractional
// seconds reach this writer. Require the whole number to fit its width.
fn push_padded_digits<const WIDTH: usize>(result: &mut String, mut number: u64) {
    let mut digits = [b'0'; WIDTH];
    for digit in digits.iter_mut().rev() {
        *digit += (number % 10) as u8;
        number /= 10;
    }
    assert_eq!(number, 0, "ISO component exceeds its digit width");
    result.extend(digits.into_iter().map(char::from));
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
    let _ = write!(result, "{year:04}-");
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
