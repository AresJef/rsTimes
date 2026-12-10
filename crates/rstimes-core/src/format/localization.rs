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
        let owned;
        let key = if code
            .bytes()
            .any(|byte| byte == b'_' || byte.is_ascii_uppercase())
        {
            // ASCII normalization cannot change the length or any UTF8
            // multibyte codepoint. Compare bytes directly: str ordering is
            // the same byte ordering. Long identifiers remain complete.
            let normalize = |byte: u8| {
                if byte == b'_' {
                    b'-'
                } else {
                    byte.to_ascii_lowercase()
                }
            };
            if code.len() <= inline.len() {
                for (slot, byte) in inline.iter_mut().zip(code.bytes().map(normalize)) {
                    *slot = byte;
                }
                &inline[..code.len()]
            } else {
                owned = code.bytes().map(normalize).collect::<Vec<_>>();
                owned.as_slice()
            }
        } else {
            code.as_bytes()
        };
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
