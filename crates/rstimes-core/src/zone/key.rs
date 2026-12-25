//! Structural checks for timezone snapshots and portable filesystem lookups.

/// Maximum UTF-8 byte length of a lookup key, including separators.
pub const MAX_KEY_BYTES: usize = 128;
/// Maximum UTF-8 byte length of one lookup path component.
pub const MAX_SEGMENT_BYTES: usize = 64;

/// Check the relative path structure shared by snapshots and lookup keys.
pub fn is_normalized_relative_key(key: &str) -> bool {
    !key.contains('\0') && key.split('/').all(|part| !matches!(part, "" | "." | ".."))
}

fn is_reserved_device(segment: &str) -> bool {
    let stem = segment
        .split_once('.')
        .map_or(segment, |(name, _)| name)
        .trim_end_matches(' ');
    if ["CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"]
        .iter()
        .any(|name| stem.eq_ignore_ascii_case(name))
    {
        return true;
    }
    let Some((prefix, number)) = stem.split_at_checked(3) else {
        return false;
    };
    (prefix.eq_ignore_ascii_case("COM") || prefix.eq_ignore_ascii_case("LPT"))
        && matches!(
            number,
            "1" | "2" | "3" | "4" | "5" | "6" | "7" | "8" | "9" | "¹" | "²" | "³"
        )
}

/// Check filesystem safety without requiring membership in the bundled database.
pub fn is_valid_lookup_key(key: &str) -> bool {
    key.len() <= MAX_KEY_BYTES
        && is_normalized_relative_key(key)
        && key.split('/').all(|segment| {
            segment.len() <= MAX_SEGMENT_BYTES
                && !segment.ends_with([' ', '.'])
                && !segment.bytes().any(|byte| {
                    byte.is_ascii_control()
                        || matches!(byte, b'\\' | b':' | b'*' | b'?' | b'"' | b'<' | b'>' | b'|')
                })
                && !is_reserved_device(segment)
        })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::zone::etc_gmt::UTC_ALIASES;

    #[test]
    fn lookup_accepts_bundled_names_aliases_and_custom_paths() {
        for key in tzdb_data::TZ_NAMES
            .iter()
            .copied()
            .chain(UTC_ALIASES)
            .chain([
                "local",
                "rsTimes/HostOnly",
                "~edge",
                "étoile",
                "Custom/Zone.v1",
                "Not/Zone",
                "CONSOLE",
                "COM0",
                "COM10",
                "LPT0",
                "NULX",
                "Custom/a+b-c_d~e",
            ])
        {
            assert!(is_valid_lookup_key(key), "{key:?}");
        }
    }

    #[test]
    fn lookup_limits_count_utf8_bytes_and_separators() {
        let segment = format!("{}a", "語".repeat(21));
        assert!(is_valid_lookup_key(&segment));
        assert!(!is_valid_lookup_key(&format!("{segment}b")));
        let prefix = "x".repeat(63);
        assert!(is_valid_lookup_key(&format!("{prefix}/{segment}")));
        assert!(!is_valid_lookup_key(&format!("{prefix}x/{segment}")));
    }

    #[test]
    fn snapshots_and_lookups_require_normalized_relative_paths() {
        for key in ["", "/a", "a/", "a//b", ".", "..", "a/./b", "a/../b", "a\0b"] {
            assert!(!is_normalized_relative_key(key), "{key:?}");
            assert!(!is_valid_lookup_key(key), "{key:?}");
        }
    }

    #[test]
    fn lookup_rejects_invalid_characters_and_segment_endings() {
        for ch in ('\0'..='\x1f').chain("\x7f\\:*?\"<>|".chars()) {
            assert!(!is_valid_lookup_key(&format!("a{ch}b")), "{ch:?}");
        }
        for key in ["a./b", "a /b", "a/b.", "a/b "] {
            assert!(!is_valid_lookup_key(key), "{key:?}");
        }
    }

    #[test]
    fn lookup_rejects_device_stems_in_any_component() {
        for device in ["CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"] {
            assert!(!is_valid_lookup_key(device), "{device}");
            let lower = device.to_ascii_lowercase();
            assert!(!is_valid_lookup_key(&format!("a/{lower}.txt/b")));
            assert!(!is_valid_lookup_key(&format!("{lower}  .txt")));
        }
        for prefix in ["CoM", "lpt"] {
            for number in "123456789¹²³".chars() {
                let device = format!("{prefix}{number}");
                assert!(!is_valid_lookup_key(&device), "{device}");
                assert!(!is_valid_lookup_key(&format!("a/{device}.foo")));
            }
        }
    }
}
