//! Fixed-offset names shared by the timezone database and column encoders.

/// UTC aliases accepted by the Python name boundary and native fixed rules.
pub const UTC_ALIASES: [&str; 17] = [
    "z",
    "utc",
    "gmt",
    "gmt0",
    "gmt+0",
    "gmt-0",
    "zulu",
    "universal",
    "greenwich",
    "etc/utc",
    "etc/gmt",
    "etc/gmt0",
    "etc/gmt+0",
    "etc/gmt-0",
    "etc/zulu",
    "etc/universal",
    "etc/greenwich",
];

/// Return the canonical IANA encoding of an exact offset in microseconds.
pub fn fixed_offset_to_iana(offset_us: i64) -> Option<String> {
    const HOUR: i64 = 3_600_000_000;
    if offset_us % HOUR != 0 || !(-12 * HOUR..=14 * HOUR).contains(&offset_us) {
        return None;
    }
    Some(if offset_us == 0 {
        "UTC".into()
    } else {
        let sign = if offset_us > 0 { '-' } else { '+' };
        format!("Etc/GMT{sign}{}", offset_us.abs() / HOUR)
    })
}

/// Decode a UTC alias or canonical Etc/GMT fixed key to seconds east of UTC.
pub fn iana_to_fixed_offset(key: &str) -> Option<i32> {
    if UTC_ALIASES
        .iter()
        .any(|alias| key.eq_ignore_ascii_case(alias))
    {
        return Some(0);
    }
    let (sign, max, digits) = if let Some(digits) = key.strip_prefix("Etc/GMT-") {
        (1, 14, digits)
    } else {
        (-1, 12, key.strip_prefix("Etc/GMT+")?)
    };
    let hours = digits.parse::<i32>().ok()?;
    if !(1..=max).contains(&hours) || !digits.starts_with(|ch: char| ('1'..='9').contains(&ch)) {
        return None;
    }
    Some(sign * hours * 3600)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn canonical_whole_hours_round_trip() {
        for hour in -24..=24 {
            let actual = fixed_offset_to_iana(hour * 3_600_000_000);
            if (-12..=14).contains(&hour) {
                let key = actual.unwrap();
                assert_eq!(iana_to_fixed_offset(&key), Some(hour as i32 * 3600));
                assert_eq!(
                    super::super::temporal_zone::Zone::named(&key)
                        .unwrap()
                        .fixed_seconds(),
                    Some(hour as i32 * 3600)
                );
            } else {
                assert!(actual.is_none());
            }
        }
        for key in [
            "Etc/GMT+13",
            "Etc/GMT+15",
            "Etc/GMT-15",
            "Etc/GMT--1",
            "Etc/GMT+01",
            "Etc/GMT-+1",
        ] {
            assert_eq!(iana_to_fixed_offset(key), None);
        }
        assert_eq!(iana_to_fixed_offset("Etc/GMT-13"), Some(46_800));
        assert_eq!(fixed_offset_to_iana(1), None);
    }
}
