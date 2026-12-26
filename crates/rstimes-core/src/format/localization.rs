//! Immutable CLDR Gregorian names and locale lookup.
#[path = "localization_data.rs"]
mod data;

/// The compiled English name group.
pub const ENGLISH: usize = data::ENGLISH;
/// The number of distinct compiled name groups.
pub const GROUP_COUNT: usize = data::GROUPS.len();

/// Resolve a normalized locale identifier to its compiled name group.
pub fn group(text: &str) -> Option<usize> {
    if matches!(text, "en_US" | "en") {
        Some(ENGLISH)
    } else {
        let code = text.split(['.', '@']).next().unwrap_or("");
        let mut inline = [0u8; 32];
        if code.len() > inline.len() {
            return None;
        }
        for (slot, byte) in inline.iter_mut().zip(code.bytes()) {
            *slot = if byte == b'_' {
                b'-'
            } else {
                byte.to_ascii_lowercase()
            };
        }
        let key = &inline[..code.len()];
        data::LOCALES
            .binary_search_by(|entry| entry.0.as_bytes().cmp(key))
            .ok()
            .map(|i| data::LOCALES[i].1)
    }
}

/// Borrow a validated group for constructing a host-side cache.
pub fn names(group: usize) -> &'static [&'static str; 19] {
    &data::GROUPS[group]
}

/// Immutable compiled names for Python-free native column workers.
pub fn native_name(group: usize, position: usize) -> Option<&'static str> {
    data::GROUPS
        .get(group)
        .and_then(|names| names.get(position))
        .copied()
}

#[test]
fn locale_length_limit_covers_every_compiled_identifier() {
    assert!(data::LOCALES.iter().all(|(name, _)| name.len() <= 32));
    assert_eq!(group(&"A".repeat(33)), None);
    assert_eq!(group("en_US.UTF-8"), Some(ENGLISH));
}
