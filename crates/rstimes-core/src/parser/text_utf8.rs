//! Code point access, reusable token storage and native UTF-8 views.
/// Decode four little-endian ASCII digits with one checked native word.
/// The two masks reject bytes outside 0..9 before combining decimal pairs.
#[inline(always)]
fn ascii_four(word: u32) -> Option<i32> {
    let digits = word.wrapping_sub(0x3030_3030);
    if (word.wrapping_add(0x4646_4646) | digits) & 0x8080_8080 != 0 {
        return None;
    }
    let pairs = (digits & 0x00ff_00ff) * 10 + ((digits >> 8) & 0x00ff_00ff);
    Some(((pairs & 0xffff) * 100 + (pairs >> 16)) as i32)
}

/// Borrowed u32 storage, one element per Unicode code point.
#[derive(Clone, Copy)]
pub struct CodepointSlice<'a>(pub &'a [u32], pub UnicodeVersion);
impl CharacterRead for CodepointSlice<'_> {
    fn unicode(&self) -> UnicodeVersion {
        self.1
    }
    fn len(&self) -> usize {
        self.0.len()
    }
    fn get(&self, index: usize) -> u32 {
        self.0.get(index).copied().unwrap_or_default()
    }
    fn truncate(&mut self, end: usize) {
        self.0 = &self.0[..end.min(self.len())];
    }
}

/// Borrowed u8 storage, one element per Unicode code point.
#[derive(Clone, Copy)]
pub struct ByteView<'a>(pub &'a [u8], pub UnicodeVersion);
impl CharacterRead for ByteView<'_> {
    fn unicode(&self) -> UnicodeVersion {
        self.1
    }
    fn len(&self) -> usize {
        self.0.len()
    }
    fn get(&self, index: usize) -> u32 {
        self.0.get(index).copied().unwrap_or_default().into()
    }
    fn truncate(&mut self, end: usize) {
        self.0 = &self.0[..end.min(self.len())];
    }
    fn byte_slice(&self) -> Option<&[u8]> {
        Some(self.0)
    }
}

/// Static character access for the one grammar. Indices are Unicode code
/// points; one-byte storage exposes the existing ASCII numeric shortcuts.
pub trait CharacterRead {
    /// Unicode classification shared by all readers of this input.
    fn unicode(&self) -> UnicodeVersion {
        UnicodeVersion::default()
    }

    /// Whether the logical view contains no code points.
    #[inline]
    fn is_empty(&self) -> bool {
        self.len() == 0
    }

    /// Length in Unicode code points.
    fn len(&self) -> usize;
    /// Read a code point or return zero beyond the logical end.
    fn get(&self, index: usize) -> u32;
    /// Shorten the logical view without changing its owner.
    fn truncate(&mut self, end: usize);
    /// Borrow one-byte storage when this view exposes it.
    fn byte_slice(&self) -> Option<&[u8]> {
        None
    }

    /// Copy a bounded range into exact Unicode code points.
    fn range(&self, start: usize, end: usize) -> Vec<u32> {
        (start..end.min(self.len()))
            .map(|index| self.get(index))
            .collect()
    }

    #[inline(always)]
    /// Read a digit run, returning its bounded fraction, count and next position.
    fn fractional_digits(&self, start: usize, digits: u32) -> (i32, u32, usize) {
        let (mut value, mut count, mut pos) = (0, 0, start);
        if let Some(bytes) = self.byte_slice() {
            if start >= bytes.len() {
                return (value, count, pos);
            }
            for &ch in &bytes[start..] {
                if !ch.is_ascii_digit() {
                    break;
                }
                if count < digits {
                    value = value * 10 + i32::from(ch - b'0');
                    count += 1;
                }
                pos += 1;
            }
        } else {
            while pos < self.len() {
                let ch = self.get(pos);
                if !digit(ch) {
                    break;
                }
                if count < digits {
                    value = value * 10 + (ch - 48) as i32;
                    count += 1;
                }
                pos += 1;
            }
        }
        (value, count, pos)
    }

    #[inline(always)]
    /// Decode exactly the requested ASCII digits, returning -1 outside the range.
    fn number(&self, start: usize, count: usize, min: i32, max: i32) -> i32 {
        let Some(end) = start.checked_add(count) else {
            return -1;
        };
        let mut value = 0;
        if let Some(bytes) = self.byte_slice() {
            let Some(digits) = bytes.get(start..end) else {
                return -1;
            };
            if let [a, b, c, d] = digits {
                let Some(value) = ascii_four(u32::from_le_bytes([*a, *b, *c, *d])) else {
                    return -1;
                };
                return if (min..=max).contains(&value) {
                    value
                } else {
                    -1
                };
            }
            for &ch in digits {
                if !ch.is_ascii_digit() {
                    return -1;
                }
                value = value * 10 + i32::from(ch - b'0');
            }
        } else {
            if end > self.len() {
                return -1;
            }
            for index in start..end {
                let ch = self.get(index);
                if !digit(ch) {
                    return -1;
                }
                value = value * 10 + (ch - 48) as i32;
            }
        }
        if (min..=max).contains(&value) {
            value
        } else {
            -1
        }
    }
}

enum Utf8Storage<'a> {
    Bytes(&'a [u8]),
    Points(&'a [u32]),
}

/// A worker-local UTF8 view. ASCII borrows the native string; other input is
/// decoded once into a caller-owned reusable arena, never per random access.
pub struct Utf8View<'a> {
    unicode: UnicodeVersion,
    storage: Utf8Storage<'a>,
    length: usize,
}

impl<'a> Utf8View<'a> {
    /// Borrow ASCII directly or decode UTF-8 into the supplied reusable scratch buffer.
    pub fn new(input: &'a str, scratch: &'a mut Vec<u32>, unicode: UnicodeVersion) -> Self {
        if input.is_ascii() {
            Self {
                unicode,
                storage: Utf8Storage::Bytes(input.as_bytes()),
                length: input.len(),
            }
        } else {
            scratch.clear();
            scratch.extend(input.chars().map(u32::from));
            Self {
                unicode,
                length: scratch.len(),
                storage: Utf8Storage::Points(scratch),
            }
        }
    }
}

impl CharacterRead for Utf8View<'_> {
    #[inline]
    fn unicode(&self) -> UnicodeVersion {
        self.unicode
    }
    #[inline]
    fn len(&self) -> usize {
        self.length
    }
    #[inline]
    fn get(&self, index: usize) -> u32 {
        if index >= self.length {
            return 0;
        }
        match self.storage {
            Utf8Storage::Bytes(bytes) => u32::from(bytes[index]),
            Utf8Storage::Points(points) => points[index],
        }
    }
    fn truncate(&mut self, end: usize) {
        self.length = self.length.min(end);
    }
    #[inline]
    fn byte_slice(&self) -> Option<&[u8]> {
        match self.storage {
            Utf8Storage::Bytes(bytes) => Some(&bytes[..self.length]),
            Utf8Storage::Points(_) => None,
        }
    }
}

#[cfg(test)]
mod ascii_tests {
    use super::ascii_four;

    #[test]
    fn four_digit_reader_preserves_decimal_values_and_rejects_other_bytes() {
        for number in 0..10_000 {
            let text = format!("{number:04}");
            let bytes: [u8; 4] = text.as_bytes().try_into().unwrap();
            assert_eq!(ascii_four(u32::from_le_bytes(bytes)), Some(number));
        }
        for template in [*b"0000", *b"9999", *b"1234", *b"8080"] {
            for position in 0..4 {
                for byte in 0..=u8::MAX {
                    let mut bytes = template;
                    bytes[position] = byte;
                    let expected = bytes.iter().all(u8::is_ascii_digit).then(|| {
                        bytes
                            .iter()
                            .fold(0, |value, byte| value * 10 + i32::from(byte - b'0'))
                    });
                    assert_eq!(ascii_four(u32::from_le_bytes(bytes)), expected);
                }
            }
        }
    }
}

#[inline]
/// Classify an ASCII decimal digit.
pub fn digit(ch: u32) -> bool {
    (48..=57).contains(&ch)
}
#[inline]
/// Recognize the grammar's ASCII control and space delimiters.
pub fn space(ch: u32) -> bool {
    ch <= 32 || ch == 127
}
#[inline]
/// Classify an ASCII letter.
pub fn ascii_letter(ch: u32) -> bool {
    (65..=90).contains(&ch) || (97..=122).contains(&ch)
}
#[path = "unicode_data.rs"]
mod data;

/// CPython's character database version, selected by the host once per input.
#[derive(Clone, Copy, Debug, Default)]
pub enum UnicodeVersion {
    /// CPython 3.13.
    V15_1,
    /// CPython 3.14.
    V16_0,
    /// CPython 3.15.
    #[default]
    V17_0,
}

impl UnicodeVersion {
    #[inline]
    fn non_ascii_alpha(self, ch: u32) -> bool {
        if ch > 0x10ffff {
            return false;
        }
        let blocks = match self {
            Self::V15_1 => data::LETTER_BLOCKS_13,
            Self::V16_0 => data::LETTER_BLOCKS_14,
            Self::V17_0 => data::LETTER_BLOCKS_15,
        };
        let block = usize::from(blocks[(ch >> 8) as usize]);
        data::LETTER_BITS[block][((ch & 255) >> 6) as usize] & (1u64 << (ch & 63)) != 0
    }

    /// Return the target Unicode version's decimal value for a code point.
    #[inline]
    pub fn decimal(self, ch: u32) -> Option<i64> {
        if ch < 128 {
            return digit(ch).then_some(i64::from(ch.wrapping_sub(48)));
        }
        let starts = match self {
            Self::V15_1 => data::DECIMAL_STARTS_13,
            Self::V16_0 => data::DECIMAL_STARTS_14,
            Self::V17_0 => data::DECIMAL_STARTS_15,
        };
        let index = starts.partition_point(|&start| start <= ch);
        if index == 0 {
            return None;
        }
        let value = ch - starts[index - 1];
        (value < 10).then_some(i64::from(value))
    }

    /// Match CPython's letter classification, including isolated surrogates.
    #[inline]
    pub fn alpha(self, ch: u32) -> bool {
        ascii_letter(ch) || (ch > 127 && self.non_ascii_alpha(ch))
    }
}

#[derive(Default, Clone, Copy)]
struct TokenMeta {
    start: u16,
    end: u16,
    kind: u8,
}

struct SmallTokens {
    points: [u32; 64],
    meta: [TokenMeta; 32],
}

impl Default for SmallTokens {
    fn default() -> Self {
        Self {
            points: [0; 64],
            meta: [TokenMeta::default(); 32],
        }
    }
}

/// Inline lexical storage with reusable wide spill buffers for the entire row.
#[derive(Default)]
pub struct Tokens {
    small: SmallTokens,
    count: usize,
    wide: bool,
    arena: Vec<u32>,
    ranges: Vec<(std::ops::Range<usize>, u8)>,
    pub(super) region_candidate: bool,
}

impl Tokens {
    pub(super) fn fits_inline(&self, len: usize) -> bool {
        len <= self.small.points.len()
    }

    /// Report whether tokenization produced no tokens.
    pub fn is_empty(&self) -> bool {
        self.count == 0
    }

    /// Number of scanned tokens.
    #[inline]
    pub fn len(&self) -> usize {
        self.count
    }

    /// Borrow the token at this index without copying code points.
    #[inline]
    pub fn get(&self, index: usize) -> Option<&[u32]> {
        if index >= self.count {
            return None;
        }
        if self.wide {
            return Some(&self.arena[self.ranges[index].0.clone()]);
        }
        let meta = self.small.meta[index];
        Some(&self.small.points[usize::from(meta.start)..usize::from(meta.end)])
    }

    pub(super) fn kind(&self, index: usize) -> i32 {
        i32::from(if self.wide {
            self.ranges[index].1
        } else {
            self.small.meta[index].kind
        })
    }
}

// The source width bounds all offsets, including those produced by splitting
// punctuation. Only the first 32 records can live in the inline metadata.
struct Recorder<'a> {
    small: &'a mut [TokenMeta; 32],
    ranges: &'a mut Vec<(std::ops::Range<usize>, u8)>,
    wide: bool,
    count: usize,
}

impl Recorder<'_> {
    #[inline]
    fn record(&mut self, start: usize, end: usize, kind: u8) {
        if !self.wide && self.count == self.small.len() {
            self.ranges.extend(
                self.small
                    .iter()
                    .map(|m| (usize::from(m.start)..usize::from(m.end), m.kind)),
            );
            self.wide = true;
        }
        if self.wide {
            self.ranges.push((start..end, kind));
        } else {
            // Both offsets are bounded by the inline pool's 64 points.
            self.small[self.count] = TokenMeta {
                start: start as u16,
                end: end as u16,
                kind,
            };
        }
        self.count += 1;
    }
}

static ASCII_STATE: [u8; 128] = {
    let mut states = [0; 128];
    let mut i = 0;
    while i < 128 {
        let b = i as u8;
        states[i] = if b.is_ascii_digit() {
            1
        } else if b.is_ascii_alphabetic() {
            3
        } else {
            0
        };
        i += 1;
    }
    states
};

/// Frozen timelex state transitions, with native normalized token storage.
/// Scan tokens from a code point position into a new arena.
pub fn tokenize(input: &impl CharacterRead, pos: usize) -> Tokens {
    let mut tokens = Tokens::default();
    tokenize_into(input, pos, &mut tokens);
    tokens
}

/// Reuse only native storage for this call; no source reference survives a fill.
pub fn tokenize_into(input: &impl CharacterRead, mut pos: usize, tokens: &mut Tokens) {
    tokens.arena.clear();
    tokens.ranges.clear();
    tokens.region_candidate = false;
    while pos < input.len() && space(input.get(pos)) {
        pos += 1;
    }
    // Write each source point once. Whitespace compression and delimiter
    // normalization only change boundaries or replace a point in place.
    let len = input.len().saturating_sub(pos);
    if len == 0 {
        tokens.count = 0;
        tokens.wide = false;
        return;
    }
    let wide = !tokens.fits_inline(len);
    let points = if wide {
        tokens
            .arena
            .extend((pos..input.len()).map(|i| input.get(i)));
        &mut tokens.arena[..]
    } else {
        let dest = &mut tokens.small.points[..len];
        if let Some(bytes) = input.byte_slice() {
            for (target, &byte) in dest.iter_mut().zip(&bytes[pos..pos + len]) {
                *target = u32::from(byte);
            }
        } else {
            for (i, target) in dest.iter_mut().enumerate() {
                *target = input.get(pos + i);
            }
        }
        dest
    };
    let mut records = Recorder {
        small: &mut tokens.small.meta,
        ranges: &mut tokens.ranges,
        wide,
        count: 0,
    };
    let unicode = input.unicode();
    let mut pos = 0;
    let class = |ch: u32| {
        if ch < 0x80 {
            ASCII_STATE[ch as usize]
        } else if unicode.alpha(ch) {
            3
        } else {
            0
        }
    };
    while pos < len {
        let start = pos;
        let first = points[pos];
        if space(first) {
            while pos < len && space(points[pos]) {
                pos += 1;
            }
            points[start] = 32;
            records.record(start, start + 1, 0);
            continue;
        }
        let mut state = class(first);
        if state == 0 {
            if first == 93 || (first == 47 && pos + 1 < len && ascii_letter(points[pos + 1])) {
                tokens.region_candidate = true;
            }
            records.record(start, start + 1, 0);
            pos += 1;
            continue;
        }
        pos += 1;
        let (mut dots, mut commas, mut dot_end, mut comma_end) = (0, 0, false, false);
        while pos < len {
            let ch = points[pos];
            let accepted = match state {
                1 => {
                    if digit(ch) {
                        true
                    } else if ch == 46 || (ch == 44 && dots == 0 && commas == 0) {
                        state = 2;
                        true
                    } else {
                        false
                    }
                }
                2 => {
                    if digit(ch) {
                        true
                    } else if dot_end && class(ch) == 3 {
                        state = 4;
                        true
                    } else {
                        ch == 46
                    }
                }
                3 => {
                    if class(ch) == 3 {
                        true
                    } else if ch == 46 {
                        state = 4;
                        true
                    } else {
                        false
                    }
                }
                _ => {
                    if class(ch) == 3 {
                        true
                    } else if dot_end && digit(ch) {
                        state = 2;
                        true
                    } else {
                        ch == 46
                    }
                }
            };
            if !accepted {
                break;
            }
            if ch == 46 {
                dots += 1;
            } else if ch == 44 {
                commas += 1;
            }
            dot_end = ch == 46;
            comma_end = ch == 44;
            pos += 1;
        }
        let end = pos;
        if state == 4 || dot_end || comma_end || dots > 1 || commas > 1 {
            let mut sub_start = start;
            for index in start..end {
                let ch = points[index];
                if ch == 46 || ch == 44 {
                    if sub_start < index {
                        records.record(
                            sub_start,
                            index,
                            super::scan::kind(&points[sub_start..index]) as u8,
                        );
                    }
                    records.record(index, index + 1, 0);
                    sub_start = index + 1;
                }
            }
            if sub_start < end {
                records.record(
                    sub_start,
                    end,
                    super::scan::kind(&points[sub_start..end]) as u8,
                );
            }
        } else {
            if state == 2 && commas == 1 && dots == 0 {
                for ch in &mut points[start..end] {
                    if *ch == 44 {
                        *ch = 46;
                    }
                }
            }
            let kind = match state {
                1 => 1,
                2 if digit(first) && dots + commas == 1 => 2,
                2 => super::scan::kind(&points[start..end]) as u8,
                _ => 0,
            };
            records.record(start, end, kind);
        }
    }
    tokens.count = records.count;
    tokens.wide = records.wide;
    if records.wide && !wide {
        tokens.arena.extend_from_slice(&tokens.small.points[..len]);
    }
}

#[cfg(test)]
mod storage_tests {
    use super::*;

    #[test]
    fn latin1_views_agree_for_every_host_version() {
        fn check(view: &impl CharacterRead, expected: &impl CharacterRead) {
            assert_eq!(view.len(), expected.len());
            for i in 0..view.len() {
                let point = view.get(i);
                assert_eq!(point, expected.get(i));
                assert_eq!(view.unicode().alpha(point), expected.unicode().alpha(point));
                assert_eq!(
                    view.unicode().decimal(point),
                    expected.unicode().decimal(point)
                );
                assert_eq!(
                    view.fractional_digits(i, 4),
                    expected.fractional_digits(i, 4)
                );
                assert_eq!(view.number(i, 4, 0, 9999), expected.number(i, 4, 0, 9999));
            }
            let actual = tokenize(view, 0);
            let reference = tokenize(expected, 0);
            assert_eq!(actual.len(), reference.len());
            for i in 0..actual.len() {
                assert_eq!(actual.get(i), reference.get(i));
                assert_eq!(actual.kind(i), reference.kind(i));
            }
        }
        let bytes: Vec<_> = (0u8..=255).collect();
        let points: Vec<_> = bytes.iter().copied().map(u32::from).collect();
        let text: String = bytes.iter().copied().map(char::from).collect();
        for version in [
            UnicodeVersion::V15_1,
            UnicodeVersion::V16_0,
            UnicodeVersion::V17_0,
        ] {
            let mut scratch = Vec::new();
            let utf8 = Utf8View::new(&text, &mut scratch, version);
            let mut latin = ByteView(&bytes, version);
            let mut wide = CodepointSlice(&points, version);
            check(&latin, &utf8);
            check(&wide, &utf8);
            assert!(!space(latin.get(0x85)) && !space(latin.get(0xa0)));
            for i in [0xb2, 0xb3, 0xb9] {
                assert!(!digit(latin.get(i)));
            }
            latin.truncate(128);
            wide.truncate(128);
            assert_eq!(latin.byte_slice(), Some(&bytes[..128]));
            assert_eq!(latin.get(128), 0);
            assert_eq!(wide.get(usize::MAX), 0);
            check(&latin, &wide);
        }
    }

    #[test]
    fn normalized_kinds_match_the_full_reader_after_splits() {
        let mut points = Vec::new();
        let mut tokens = Tokens::default();
        for input in [
            "1,2 1.2 a.2 2.a 3,4.5",
            "7..8 a.1.b 10. 3, 1.a.7",
            "1  2\t3",
        ] {
            let view = Utf8View::new(input, &mut points, UnicodeVersion::default());
            tokenize_into(&view, 0, &mut tokens);
            for index in 0..tokens.len() {
                let token = tokens.get(index).unwrap();
                assert_eq!(tokens.kind(index), super::super::scan::kind(token));
            }
        }
    }

    #[test]
    fn inline_boundaries_wide_offsets_and_reuse() {
        eprintln!(
            "TokenMeta={} SmallTokens={} Tokens={}",
            size_of::<TokenMeta>(),
            size_of::<SmallTokens>(),
            size_of::<Tokens>()
        );
        let mut points = Vec::new();
        let mut tokens = Tokens::default();
        for (input, count, wide) in [
            ("!".repeat(32), 32, false),
            ("!".repeat(33), 33, true),
            ("é".repeat(64), 1, false),
            ("é".repeat(65), 1, true),
            ("a.".repeat(17), 34, true),
            (format!("1.{} UTC", "2".repeat(65536)), 3, true),
            ("7 May".to_string(), 3, false),
        ] {
            let view = Utf8View::new(&input, &mut points, UnicodeVersion::default());
            tokenize_into(&view, 0, &mut tokens);
            assert_eq!(tokens.len(), count);
            assert_eq!(tokens.wide, wide);
            let mut rebuilt = Vec::new();
            for index in 0..count {
                let token = tokens.get(index).unwrap();
                assert_eq!(tokens.kind(index), super::super::scan::kind(token));
                rebuilt.extend_from_slice(token);
            }
            assert_eq!(rebuilt, input.chars().map(u32::from).collect::<Vec<_>>());
            assert!(tokens.get(count).is_none());
        }
    }
}
