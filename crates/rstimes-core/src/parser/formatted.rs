//! Native strptime directives, compiled formats and execution.
use super::{
    fields::Rule,
    rules::FormattedRules,
    text::{CharacterRead, UnicodeVersion, Utf8View},
};
use crate::error::CoreError;
use std::collections::HashMap;

#[derive(Clone)]
enum Step {
    Literal(Vec<u32>),
    Space,
    Field {
        code: char,
        system: bool,
        tail: usize,
    },
    Composite(char),
}

/// Cached pure format structure, independent of live Configs and locale state.
#[derive(Clone)]
pub struct Format {
    steps: Vec<Step>,
    label: Vec<u32>,
    locale: bool,
    system_words: HashMap<char, Vec<(Vec<u32>, usize, i32)>>,
}

// Private format program, independent of the outer plugin version. All counts,
// code points, widths and word values are little-endian 32-bit integers.
const MAGIC: &[u8; 4] = b"RSTF";
const VERSION: u8 = 1;
const SPACE: u8 = 0;
const LITERAL: u8 = 1;
const FIELD: u8 = 2;
const COMPOSITE: u8 = 3;

fn put_count(out: &mut Vec<u8>, count: usize) -> Result<(), CoreError> {
    let count = u32::try_from(count).map_err(|_| CoreError::value("strptime program too large"))?;
    out.extend(count.to_le_bytes());
    Ok(())
}

fn put_points(out: &mut Vec<u8>, points: &[u32]) -> Result<(), CoreError> {
    put_count(out, points.len())?;
    for point in points {
        out.extend(point.to_le_bytes());
    }
    Ok(())
}

fn malformed() -> CoreError {
    CoreError::value("invalid strptime program encoding")
}

fn possible_word_width(points: &[u32], width: usize) -> bool {
    if width == 0 || width > points.len() {
        return false;
    }
    if width == points.len() {
        return true;
    }
    // Only U+0130 expands under char::to_lowercase. Its two distinct
    // output points cannot overlap another occurrence. Each pair may
    // also be two original characters, so any subset can account for the gap.
    let pairs = points
        .windows(2)
        .filter(|pair| *pair == [0x69, 0x307])
        .count();
    points.len() - width <= pairs
}

struct Decoder<'a>(&'a [u8]);

impl Decoder<'_> {
    fn take<const N: usize>(&mut self) -> Result<[u8; N], CoreError> {
        let (head, rest) = self.0.split_first_chunk().ok_or_else(malformed)?;
        self.0 = rest;
        Ok(*head)
    }

    fn byte(&mut self) -> Result<u8, CoreError> {
        Ok(self.take::<1>()?[0])
    }

    fn flag(&mut self) -> Result<bool, CoreError> {
        match self.byte()? {
            0 => Ok(false),
            1 => Ok(true),
            _ => Err(malformed()),
        }
    }

    fn number(&mut self) -> Result<usize, CoreError> {
        Ok(u32::from_le_bytes(self.take()?) as usize)
    }

    // Bound every sequence by the minimum size of its remaining records
    // before reserving storage or entering a count-controlled loop.
    fn count(&mut self, minimum: usize) -> Result<usize, CoreError> {
        let count = self.number()?;
        if count > self.0.len() / minimum {
            return Err(malformed());
        }
        Ok(count)
    }

    fn points(&mut self) -> Result<Vec<u32>, CoreError> {
        let count = self.count(4)?;
        let mut points = Vec::with_capacity(count);
        for _ in 0..count {
            points.push(u32::from_le_bytes(self.take()?));
        }
        Ok(points)
    }
}

impl Format {
    /// Encode the compiled program and its locale snapshot for a native plugin.
    ///
    /// The label and literal steps retain Python code points including isolated
    /// surrogates. Only namespace keys are sorted, preserving word tie order.
    /// Returns an error if a count or numeric width exceeds the wire range.
    pub fn encode(&self) -> Result<Vec<u8>, CoreError> {
        let mut out = Vec::new();
        out.extend(MAGIC);
        out.extend([VERSION, u8::from(self.locale)]);
        put_points(&mut out, &self.label)?;
        put_count(&mut out, self.steps.len())?;
        for step in &self.steps {
            match step {
                Step::Space => out.push(SPACE),
                Step::Literal(points) => {
                    out.push(LITERAL);
                    put_points(&mut out, points)?;
                }
                Step::Field { code, system, tail } => {
                    out.extend([FIELD, *code as u8, u8::from(*system)]);
                    put_count(&mut out, *tail)?;
                }
                Step::Composite(code) => out.extend([COMPOSITE, *code as u8]),
            }
        }
        put_count(&mut out, self.system_words.len())?;
        let mut groups: Vec<_> = self.system_words.iter().collect();
        groups.sort_unstable_by_key(|(code, _)| **code);
        for (code, words) in groups {
            out.extend(u32::from(*code).to_le_bytes());
            put_count(&mut out, words.len())?;
            for (points, width, value) in words {
                put_points(&mut out, points)?;
                put_count(&mut out, *width)?;
                out.extend(value.to_le_bytes());
            }
        }
        Ok(out)
    }

    /// Decode exactly one untrusted program and validate its directives,
    /// metadata and numeric widths against the worker's Unicode database.
    /// Rejects malformed or trailing bytes before the first row is read.
    pub fn decode(bytes: &[u8], unicode: UnicodeVersion) -> Result<Self, CoreError> {
        let mut input = Decoder(bytes);
        if &input.take()? != MAGIC || input.byte()? != VERSION {
            return Err(malformed());
        }
        let locale = input.flag()?;
        let label = input.points()?;
        let count = input.count(1)?;
        let mut steps = Vec::with_capacity(count.min(64));
        for _ in 0..count {
            steps.push(match input.byte()? {
                SPACE => Step::Space,
                LITERAL => Step::Literal(input.points()?),
                FIELD => Step::Field {
                    code: char::from(input.byte()?),
                    system: input.flag()?,
                    tail: input.number()?,
                },
                COMPOSITE => Step::Composite(char::from(input.byte()?)),
                _ => return Err(malformed()),
            });
        }
        let mut system_words = HashMap::new();
        let mut previous = None;
        for _ in 0..input.count(8)? {
            let code = char::from_u32(u32::from_le_bytes(input.take()?)).ok_or_else(malformed)?;
            if previous.is_some_and(|key| key >= code) {
                return Err(malformed());
            }
            previous = Some(code);
            let domain = match code {
                'a' | 'A' => 0..=6,
                'b' | 'B' => 1..=12,
                'p' => 0..=1,
                _ => return Err(malformed()),
            };
            let mut words = Vec::new();
            for _ in 0..input.count(16)? {
                let points = input.points()?;
                let width = input.number()?;
                if !possible_word_width(&points, width)
                    || points.iter().any(|&p| char::from_u32(p).is_none())
                {
                    return Err(malformed());
                }
                let value = i32::from_le_bytes(input.take()?);
                if !domain.contains(&value) {
                    return Err(malformed());
                }
                words.push((points, width, value));
            }
            system_words.insert(code, words);
        }
        if !input.0.is_empty() {
            return Err(malformed());
        }
        let format = Self {
            steps,
            label,
            locale,
            system_words,
        };
        format.validate()?;
        format.validate_widths(unicode)?;
        Ok(format)
    }
}

impl Format {
    /// Inspect already expanded structure, not the source label or locale text.
    pub fn has_fraction(&self) -> bool {
        self.steps
            .iter()
            .any(|step| matches!(step, Step::Field { code: 'f', .. }))
    }
    /// Report whether this program reads a numeric or named timezone.
    pub fn has_timezone(&self) -> bool {
        self.steps.iter().any(|step| {
            matches!(
                step,
                Step::Field {
                    code: 'z' | 'Z',
                    ..
                }
            )
        })
    }
}

// Keep printable directives verbatim and expose control codes as escapes.
fn directive(code: char) -> String {
    if code.is_control() {
        code.escape_debug().to_string()
    } else {
        code.to_string()
    }
}

fn known_field(code: char) -> bool {
    matches!(
        code,
        'Y' | 'y'
            | 'm'
            | 'd'
            | 'e'
            | 'H'
            | 'I'
            | 'k'
            | 'l'
            | 'M'
            | 'S'
            | 'f'
            | 'b'
            | 'B'
            | 'a'
            | 'A'
            | 'p'
            | 'j'
            | 'G'
            | 'V'
            | 'u'
            | 'w'
            | 'U'
            | 'W'
            | 'z'
            | 'Z'
    )
}

impl UnicodeVersion {
    /// CPython str.isspace() includes the four information separators.
    /// All supported databases share this set, unlike the scanner's ASCII delimiters.
    fn is_whitespace(self, ch: u32) -> bool {
        match self {
            Self::V15_0 | Self::V15_1 | Self::V16_0 | Self::V17_0 => matches!(
                ch, 9..=13 | 28..=32 | 0x85 | 0xa0 | 0x1680 | 0x2000..=0x200a |
                0x2028 | 0x2029 | 0x202f | 0x205f | 0x3000
            ),
        }
    }
}

fn compile(
    unicode: UnicodeVersion,
    text: impl Iterator<Item = u32>,
    steps: &mut Vec<Step>,
    seen: &mut std::collections::HashSet<char>,
    templates: Option<&HashMap<String, String>>,
    system: bool,
    depth: usize,
) -> Result<(), CoreError> {
    if depth > 8 {
        return Err(CoreError::value(
            "LC_TIME templates contain a recursive format",
        ));
    }
    let mut chars = text;
    while let Some(c) = chars.next() {
        if unicode.is_whitespace(c) {
            if !matches!(steps.last(), Some(Step::Space)) {
                steps.push(Step::Space);
            }
        } else if c != 37 {
            if let Some(Step::Literal(value)) = steps.last_mut() {
                value.push(c);
            } else {
                steps.push(Step::Literal(vec![c]));
            }
        } else {
            let mut code = chars
                .next()
                .ok_or_else(|| CoreError::value("format ends with an incomplete '%' directive"))
                .and_then(|point| {
                    char::from_u32(point)
                        .ok_or_else(|| CoreError::value("unsupported strptime directive"))
                })?;
            if code == ':' {
                code = chars
                    .next()
                    .ok_or_else(|| CoreError::value("incomplete timezone directive"))
                    .and_then(|point| {
                        char::from_u32(point)
                            .ok_or_else(|| CoreError::value("unsupported strptime directive"))
                    })?;
                if code != 'z' {
                    return Err(CoreError::value("':' is supported only with %z"));
                }
            }
            let expansion = match code {
                'D' => Some("%m/%d/%y"),
                'F' => Some("%Y-%m-%d"),
                'R' => Some("%H:%M"),
                'T' => Some("%H:%M:%S"),
                'h' => Some("%b"),
                _ => None,
            };
            if let Some(value) = expansion {
                compile(
                    unicode,
                    value.chars().map(u32::from),
                    steps,
                    seen,
                    templates,
                    system,
                    depth + 1,
                )?;
                continue;
            }
            if matches!(code, 'c' | 'x' | 'X' | 'r') {
                if let Some(templates) = templates {
                    let template = templates.get(&code.to_string()).ok_or_else(|| {
                        CoreError::value(format!(
                            "LC_TIME does not provide a %{} template",
                            directive(code)
                        ))
                    })?;
                    if template.is_empty() {
                        return Err(CoreError::value(format!(
                            "LC_TIME provides an empty %{} template",
                            directive(code)
                        )));
                    }
                    compile(
                        unicode,
                        template.chars().map(u32::from),
                        steps,
                        seen,
                        Some(templates),
                        true,
                        depth + 1,
                    )?;
                } else {
                    steps.push(Step::Composite(code));
                }
                continue;
            }
            if code == '%' {
                steps.push(Step::Literal(vec![37]));
                continue;
            }
            if matches!(code, 'n' | 't') {
                steps.push(Step::Space);
                continue;
            }
            if !known_field(code) {
                return Err(CoreError::value(format!(
                    "unsupported strptime directive %{}",
                    directive(code)
                )));
            }
            if !seen.insert(code) {
                return Err(CoreError::value(format!(
                    "format repeats %{}; each directive must identify one field",
                    directive(code)
                )));
            }
            steps.push(Step::Field {
                code,
                system,
                tail: 0,
            });
        }
    }
    Ok(())
}

impl Format {
    /// Compile the directive program and cache numeric widths for the selected Unicode version.
    pub fn compile(
        label: Vec<u32>,
        templates: Option<&HashMap<String, String>>,
        unicode: UnicodeVersion,
    ) -> Result<Self, CoreError> {
        let mut steps = Vec::new();
        compile(
            unicode,
            label.iter().copied(),
            &mut steps,
            &mut Default::default(),
            templates,
            false,
            0,
        )?;
        for i in 0..steps.len() {
            let tail = minimum_numeric_tail(&steps[i + 1..], unicode);
            if let Step::Field { tail: stored, .. } = &mut steps[i] {
                *stored = tail;
            }
        }
        let locale = steps.iter().any(|step| matches!(step, Step::Composite(_)));
        Ok(Self {
            steps,
            label,
            locale,
            system_words: HashMap::new(),
        })
    }

    /// Capture remaining locale vocabulary after directive compilation succeeds.
    pub fn set_system_words(&mut self, words: HashMap<char, Vec<(String, i32)>>) {
        self.system_words = words
            .into_iter()
            .map(|(code, values)| {
                let words = values
                    .into_iter()
                    .filter(|(word, _)| !word.is_empty())
                    .map(|(word, value)| {
                        let width = word.chars().count();
                        let lowered = word
                            .chars()
                            .flat_map(char::to_lowercase)
                            .map(|c| if c == 'ς' { 'σ' as u32 } else { c as u32 })
                            .collect();
                        (lowered, width, value)
                    })
                    .collect();
                (code, words)
            })
            .collect();
    }

    /// Return whether locale templates still need to be expanded.
    pub fn needs_locale(&self) -> bool {
        self.locale
    }

    /// Borrow the original directive label for a host diagnostic.
    pub fn label(&self) -> &[u32] {
        &self.label
    }

    /// Check cached numeric widths for the host's Unicode classification.
    pub fn validate_widths(&self, unicode: UnicodeVersion) -> Result<(), CoreError> {
        for (index, step) in self.steps.iter().enumerate() {
            if let Step::Field { tail, .. } = step
                && *tail != minimum_numeric_tail(&self.steps[index + 1..], unicode)
            {
                return Err(CoreError::value("invalid strptime numeric width"));
            }
        }
        Ok(())
    }

    /// Validate an untrusted serialized plan before executing it on any row.
    pub fn validate(&self) -> Result<(), CoreError> {
        let mut seen = 0_u128;
        let mut locale = false;
        for step in &self.steps {
            match step {
                Step::Field { code, .. } => {
                    if !known_field(*code) {
                        return Err(CoreError::value(format!(
                            "unsupported strptime directive %{}",
                            directive(*code)
                        )));
                    }
                    let bit = 1_u128 << u32::from(*code);
                    if seen & bit != 0 {
                        return Err(CoreError::value(format!(
                            "format repeats %{}; each directive must identify one field",
                            directive(*code)
                        )));
                    }
                    seen |= bit;
                }
                Step::Composite('c' | 'x' | 'X' | 'r') => locale = true,
                Step::Composite(code) => {
                    return Err(CoreError::value(format!(
                        "unsupported strptime directive %{}",
                        directive(*code)
                    )));
                }
                Step::Literal(points)
                    if points.is_empty() || points.iter().any(|&point| point > 0x10ffff) =>
                {
                    return Err(CoreError::value("invalid strptime literal"));
                }
                _ => {}
            }
        }
        if locale != self.locale || self.label.iter().any(|&point| point > 0x10ffff) {
            return Err(CoreError::value("invalid strptime format metadata"));
        }
        Ok(())
    }
}

/// Prepared access to one compiled format for a batch of UTF-8 text.
pub struct FormatReader<'a> {
    format: &'a Format,
    unicode: UnicodeVersion,
    ascii: bool,
}

impl<'a> FormatReader<'a> {
    /// Determine once whether this format can read ASCII without a code-point buffer.
    pub fn new(format: &'a Format, unicode: UnicodeVersion) -> Self {
        let ascii = format.steps.iter().all(|step| match step {
            Step::Literal(points) => points.iter().all(|&point| point < 128),
            Step::Space => true,
            Step::Field { code, .. } => numeric(*code),
            Step::Composite(_) => false,
        });
        Self {
            format,
            unicode,
            ascii,
        }
    }

    /// Read one value, reusing scratch for Unicode and formats with words or zones.
    pub fn read<R: FormattedRules>(
        &self,
        rules: &R,
        input: &str,
        scratch: &mut Vec<u32>,
    ) -> Result<NativeOutput<R::Region>, FormatError> {
        if self.ascii {
            let view = Utf8View::new(input, scratch, self.unicode);
            if let Some(bytes) = view.byte_slice() {
                return read(self.format, bytes, self.unicode, |_, _, _| {
                    // The format was checked once before reading this batch.
                    Err(FormatError::Mismatch)
                });
            }
        } else {
            scratch.clear();
            scratch.extend(input.chars().map(u32::from));
        }
        read_native(self.format, rules, scratch, self.unicode)
    }
}

fn system_word(format: &Format, code: char, input: &[u32]) -> Option<(i32, usize)> {
    let words = format.system_words.get(&code)?;
    if words.is_empty() && code == 'p' {
        return Some((0, 0));
    }
    words
        .iter()
        .filter(|(word, width, _)| {
            let Some(prefix) = input.get(..*width) else {
                return false;
            };
            let mut expected = word.iter().copied();
            for &point in prefix {
                let Some(ch) = char::from_u32(point) else {
                    return false;
                };
                for lower in ch.to_lowercase() {
                    let folded = if lower == 'ς' { 'σ' } else { lower };
                    if expected.next() != Some(u32::from(folded)) {
                        return false;
                    }
                }
            }
            expected.next().is_none()
        })
        .max_by_key(|(_, width, _)| *width)
        .map(|(_, width, value)| (*value, *width))
}

/// Parsing errors carry only native data until their Python or Polars exit.
#[derive(Debug)]
pub enum FormatError {
    /// Input does not match the compiled directive program.
    Mismatch,
    /// A matched field has an invalid value.
    Value(String),
    /// A calendar field exceeds the signed integer range.
    Overflow(String),
    /// The compiled program cannot be executed.
    Runtime(String),
}
fn value_error(value: impl Into<String>) -> FormatError {
    FormatError::Value(value.into())
}
fn overflow(value: impl Into<String>) -> FormatError {
    FormatError::Overflow(value.into())
}
fn runtime(value: impl Into<String>) -> FormatError {
    FormatError::Runtime(value.into())
}

/// A region carries a native identifier in workers and an already prepared
/// registered owner in Python callers; directive semantics do not diverge.
pub enum FormattedZone<R> {
    /// No timezone directive supplied a value.
    Naive,
    /// Signed UTC offset in microseconds.
    Offset(i64),
    /// Region metadata provided by the active vocabulary.
    Region(R),
}

/// Completed local calendar fields and zone metadata.
pub struct NativeOutput<R> {
    /// Calendar and clock fields through microsecond precision.
    pub fields: [i64; 7],
    /// Remaining nanoseconds below one microsecond.
    pub tail: i64,
    /// Resolved timezone role for the input.
    pub zone: FormattedZone<R>,
}

fn numeric(code: char) -> bool {
    matches!(
        code,
        'Y' | 'y'
            | 'm'
            | 'd'
            | 'e'
            | 'H'
            | 'I'
            | 'k'
            | 'l'
            | 'M'
            | 'S'
            | 'f'
            | 'j'
            | 'G'
            | 'V'
            | 'u'
            | 'w'
            | 'U'
            | 'W'
    )
}

fn minimum(code: char) -> usize {
    match code {
        'Y' | 'G' => 4,
        'y' => 2,
        _ => 1,
    }
}

// Reserve the rest of a contiguous digit run, including literal digits. A
// nondigit literal is the explicit boundary that permits a wider year.
fn minimum_numeric_tail(steps: &[Step], unicode: UnicodeVersion) -> usize {
    let mut tail = 0_usize;
    for step in steps {
        match step {
            Step::Field { code, .. } if numeric(*code) => {
                tail = tail.saturating_add(minimum(*code));
            }
            Step::Literal(value) => {
                let digits = value
                    .iter()
                    .take_while(|v| unicode.decimal(**v).is_some())
                    .count();
                tail = tail.saturating_add(digits);
                if digits < value.len() {
                    break;
                }
            }
            _ => break,
        }
    }
    tail
}

fn read_number(
    input: &[impl Copy + Into<u32>],
    pos: &mut usize,
    code: char,
    tail: usize,
    unicode: UnicodeVersion,
) -> Result<i64, FormatError> {
    if matches!(code, 'e' | 'k' | 'l') && input.get(*pos).copied().map(Into::into) == Some(32) {
        *pos += 1;
    }
    let negative =
        matches!(code, 'Y' | 'G') && input.get(*pos).copied().map(Into::into) == Some(45);
    if negative {
        *pos += 1;
    }
    let begin = *pos;
    let run = input[begin..]
        .iter()
        .take_while(|v| unicode.decimal((**v).into()).is_some())
        .count();
    let available = run.saturating_sub(tail);
    let max = match code {
        'Y' | 'G' if tail == 0 => available,
        'Y' | 'G' => 4,
        'j' => 3,
        'u' | 'w' => 1,
        _ => 2,
    }
    .min(available);
    let min = minimum(code);
    if max < min {
        return Err(value_error(
            "numeric field does not match its strptime directive",
        ));
    }
    let bounds = match code {
        'm' => (1, 12),
        'd' | 'e' => (1, 31),
        'H' | 'k' => (0, 23),
        'I' | 'l' => (1, 12),
        'M' => (0, 59),
        'S' => (0, 61),
        'j' => (1, 366),
        'V' => (1, 53),
        'u' => (1, 7),
        'w' => (0, 6),
        'U' | 'W' => (0, 53),
        'y' => (0, 99),
        _ => (i64::MIN, i64::MAX),
    };
    for length in (min..=max).rev() {
        let mut value = 0_i64;
        for &c in &input[begin..begin + length] {
            value = value
                .checked_mul(10)
                .and_then(|v| v.checked_add(unicode.decimal(c.into())?))
                .ok_or_else(|| overflow("formatted calendar field exceeds signed64"))?;
        }
        if negative {
            value = value
                .checked_neg()
                .ok_or_else(|| overflow("formatted year exceeds signed64"))?;
        }
        if (bounds.0..=bounds.1).contains(&value) {
            *pos = begin + length;
            return Ok(value);
        }
    }
    Err(value_error(
        "numeric field is outside the range of its strptime directive",
    ))
}

struct State<R> {
    year: Option<i64>,
    month: Option<i64>,
    day: Option<i64>,
    hour: i64,
    minute: i64,
    second: i64,
    nanos: i64,
    hour12: bool,
    ampm: Option<i32>,
    doy: Option<i64>,
    weekday: Option<i64>,
    week: Option<(i64, bool)>,
    iso_year: Option<i64>,
    iso_week: Option<i64>,
    zone: Option<FormattedZone<R>>,
    numeric_offset: Option<i64>,
}

impl<R> Default for State<R> {
    fn default() -> Self {
        Self {
            year: None,
            month: None,
            day: None,
            hour: 0,
            minute: 0,
            second: 0,
            nanos: 0,
            hour12: false,
            ampm: None,
            doy: None,
            weekday: None,
            week: None,
            iso_year: None,
            iso_week: None,
            zone: None,
            numeric_offset: None,
        }
    }
}

fn finished<R>(mut state: State<R>) -> Result<NativeOutput<R>, FormatError> {
    let year = state.year.unwrap_or(1900);
    let mut ymd = [year, state.month.unwrap_or(1), state.day.unwrap_or(1)];
    let ordinal = if let Some(iso) = state.iso_year {
        if state.doy.is_some() {
            return Err(value_error(
                "%G is incompatible with %j; use an ISO week and weekday",
            ));
        }
        let week = state
            .iso_week
            .ok_or_else(|| value_error("%G requires %V and a weekday directive"))?;
        let weekday = state
            .weekday
            .ok_or_else(|| value_error("%G requires %V and a weekday directive"))?;
        let (jan1, last) = crate::calendar::iso_year_start(iso).map_err(overflow)?;
        if week > last {
            return Err(value_error("invalid ISO week for this year"));
        }
        Some(
            crate::calendar::iso_ordinal_from_year_start(jan1, week, weekday + 1)
                .map_err(overflow)?,
        )
    } else if state.iso_week.is_some() {
        return Err(value_error("%V requires %G and a weekday directive"));
    } else if let Some(day) = state.doy {
        Some(
            crate::calendar::checked_ordinal(year, 1, 1)
                .map_err(overflow)?
                .checked_add(day - 1)
                .ok_or_else(|| overflow("formatted day-of-year exceeds calendar capacity"))?,
        )
    } else if let (Some((week, monday)), Some(weekday)) = (state.week, state.weekday) {
        let first = crate::calendar::checked_ordinal(year, 1, 1).map_err(overflow)?;
        let mut first_weekday = (first - 1).rem_euclid(7);
        let mut weekday = weekday;
        if !monday {
            first_weekday = (first_weekday + 1) % 7;
            weekday = (weekday + 1) % 7;
        }
        let before = (7 - first_weekday) % 7;
        let day = if week == 0 {
            weekday - first_weekday
        } else {
            before + (week - 1) * 7 + weekday
        };
        Some(
            first
                .checked_add(day)
                .ok_or_else(|| overflow("formatted week exceeds calendar capacity"))?,
        )
    } else {
        None
    };
    if let Some(ordinal) = ordinal {
        ymd = crate::calendar::from_ordinal(ordinal).map_err(overflow)?;
    }
    if !(1..=12).contains(&ymd[1])
        || !(1..=crate::calendar::days_in_month(ymd[0], ymd[1])).contains(&ymd[2])
    {
        return Err(value_error("day is out of range for month"));
    }
    if state.hour12 {
        state.hour = state.hour % 12 + if state.ampm == Some(1) { 12 } else { 0 };
    }
    if state.second > 59 {
        return Err(value_error("second must be in 0..59"));
    }
    Ok(NativeOutput {
        fields: [
            ymd[0],
            ymd[1],
            ymd[2],
            state.hour,
            state.minute,
            state.second,
            state.nanos / 1000,
        ],
        tail: state.nanos % 1000,
        zone: match state.zone {
            Some(region @ FormattedZone::Region(_)) => region,
            other => state
                .numeric_offset
                .map(FormattedZone::Offset)
                .or(other)
                .unwrap_or(FormattedZone::Naive),
        },
    })
}

/// Read one exact format; no ordinary parser guessing, fallback or Python date.
pub fn read_native<R: FormattedRules>(
    format: &Format,
    rules: &R,
    input: &[u32],
    unicode: UnicodeVersion,
) -> Result<NativeOutput<R::Region>, FormatError> {
    read(format, input, unicode, |step, pos, state| {
        read_special(format, rules, input, unicode, step, pos, state)
    })
}

fn read<T: Copy + Into<u32>, R>(
    format: &Format,
    input: &[T],
    unicode: UnicodeVersion,
    mut special: impl FnMut(&Step, &mut usize, &mut State<R>) -> Result<(), FormatError>,
) -> Result<NativeOutput<R>, FormatError> {
    let mut state = State::default();
    let mut pos = 0;
    for step in &format.steps {
        match step {
            Step::Literal(value) => {
                if !input[pos..].get(..value.len()).is_some_and(|prefix| {
                    prefix
                        .iter()
                        .copied()
                        .map(Into::into)
                        .eq(value.iter().copied())
                }) {
                    return Err(FormatError::Mismatch);
                }
                pos += value.len();
            }
            Step::Space => {
                let begin = pos;
                while input
                    .get(pos)
                    .is_some_and(|c| unicode.is_whitespace((*c).into()))
                {
                    pos += 1;
                }
                if begin == pos {
                    return Err(FormatError::Mismatch);
                }
            }
            Step::Field { code, tail, .. } if numeric(*code) => {
                let tail = *tail;
                if *code != 'f' {
                    let value =
                        read_number(input, &mut pos, *code, tail, unicode).map_err(|e| {
                            if matches!(e, FormatError::Overflow(_)) {
                                e
                            } else {
                                FormatError::Mismatch
                            }
                        })?;
                    match code {
                        'Y' => state.year = Some(value),
                        'y' => state.year = Some(value + if value <= 68 { 2000 } else { 1900 }),
                        'm' => state.month = Some(value),
                        'd' | 'e' => state.day = Some(value),
                        'H' | 'k' => {
                            state.hour = value;
                            state.hour12 = false;
                        }
                        'I' | 'l' => {
                            state.hour = value;
                            state.hour12 = true;
                        }
                        'M' => state.minute = value,
                        'S' => state.second = value,
                        'j' => state.doy = Some(value),
                        'G' => state.iso_year = Some(value),
                        'V' => state.iso_week = Some(value),
                        'u' => state.weekday = Some(value - 1),
                        'w' => state.weekday = Some((value + 6) % 7),
                        'U' | 'W' => state.week = Some((value, *code == 'W')),
                        _ => {}
                    }
                } else {
                    let begin = pos;
                    let run = input[pos..]
                        .iter()
                        .take_while(|v| unicode.decimal((**v).into()).is_some())
                        .count();
                    let count = run.saturating_sub(tail);
                    if count == 0 {
                        return Err(FormatError::Mismatch);
                    }
                    let mut ns = 0;
                    for &c in &input[pos..pos + count.min(9)] {
                        ns = ns * 10 + unicode.decimal(c.into()).unwrap_or(0);
                    }
                    ns *= 10_i64.pow((9 - count.min(9)) as u32);
                    state.nanos = ns;
                    pos = begin + count;
                }
            }
            step => special(step, &mut pos, &mut state)?,
        }
    }
    if pos != input.len() {
        let rest: String = input[pos..]
            .iter()
            .take(120)
            .map(|v| char::from_u32((*v).into()).unwrap_or('\u{fffd}'))
            .collect();
        return Err(value_error(format!("unconverted data remains: {rest}")));
    }
    finished(state)
}
// The ASCII specialization has no reference to this code-point-only reader.
#[cold]
#[inline(never)]
fn read_special<R: FormattedRules>(
    format: &Format,
    rules: &R,
    input: &[u32],
    unicode: UnicodeVersion,
    step: &Step,
    pos: &mut usize,
    state: &mut State<R::Region>,
) -> Result<(), FormatError> {
    let (code, system) = match step {
        Step::Field { code, system, .. } => (*code, *system),
        Step::Composite(code) => {
            return Err(runtime(format!(
                "unexpanded locale directive %{}",
                directive(*code)
            )));
        }
        _ => return Err(FormatError::Mismatch),
    };
    let rule = match code {
        'b' | 'B' => Some(Rule::Month),
        'a' | 'A' => Some(Rule::Weekday),
        'p' => Some(Rule::Ampm),
        _ => None,
    };
    if let Some(rule) = rule {
        let text = &input[*pos..];
        let (value, count) = if system {
            system_word(format, code, text)
        } else {
            rules.word(rule, text)
        }
        .ok_or(FormatError::Mismatch)?;
        *pos += count;
        match rule {
            Rule::Month => state.month = Some(i64::from(value)),
            Rule::Weekday => state.weekday = Some(i64::from(value)),
            Rule::Ampm => state.ampm = Some(value),
            _ => {}
        }
    } else if code == 'Z' {
        let text = &input[*pos..];
        if let Some((registered, count)) = rules.region(text) {
            if !R::available(&registered) {
                return Err(value_error(
                    "registered %Z region is unavailable; restore its timezone data",
                ));
            }
            state.zone = Some(FormattedZone::Region(registered));
            *pos += count;
        } else if let Some((_, count)) = rules.word(Rule::Utc, text) {
            state.zone = Some(FormattedZone::Offset(0));
            *pos += count;
        } else if let Some((seconds, count)) = rules.word(Rule::Tz, text) {
            state.zone = Some(FormattedZone::Offset(i64::from(seconds) * 1_000_000));
            *pos += count;
        } else {
            return Err(value_error(
                "%Z name is unknown; register it with Configs.add_tzone/add_tzoffset, or use %z for a numeric offset",
            ));
        }
    } else if code == 'z' {
        state.numeric_offset =
            Some(offset(input, pos, unicode).map_err(|_| FormatError::Mismatch)?);
    }
    Ok(())
}

fn offset(input: &[u32], pos: &mut usize, unicode: UnicodeVersion) -> Result<i64, FormatError> {
    if input.get(*pos) == Some(&90) {
        *pos += 1;
        return Ok(0);
    }
    let negative = match input.get(*pos) {
        Some(45) => true,
        Some(43) => false,
        _ => return Err(value_error("invalid %z sign")),
    };
    *pos += 1;
    let pair = |position: &mut usize| -> Result<i64, FormatError> {
        let a = input
            .get(*position)
            .and_then(|v| unicode.decimal(*v))
            .ok_or_else(|| value_error("incomplete %z offset"))?;
        let b = input
            .get(*position + 1)
            .and_then(|v| unicode.decimal(*v))
            .ok_or_else(|| value_error("incomplete %z offset"))?;
        *position += 2;
        Ok(a * 10 + b)
    };
    let h = pair(pos)?;
    let colon = input.get(*pos) == Some(&58);
    if colon {
        *pos += 1;
    }
    let m = pair(pos)?;
    let mut s = 0;
    if colon && input.get(*pos) == Some(&58) {
        *pos += 1;
        s = pair(pos)?;
    } else if !colon
        && input
            .get(*pos)
            .is_some_and(|v| unicode.decimal(*v).is_some())
    {
        s = pair(pos)?;
    }
    let mut us = 0;
    if input.get(*pos) == Some(&46) {
        *pos += 1;
        let start = *pos;
        while input
            .get(*pos)
            .is_some_and(|v| unicode.decimal(*v).is_some())
            && *pos - start < 6
        {
            us = us * 10 + unicode.decimal(input[*pos]).unwrap_or(0);
            *pos += 1;
        }
        if *pos == start {
            return Err(value_error("empty %z fraction"));
        }
        us *= 10_i64.pow((6 - (*pos - start)) as u32);
    }
    if h > 23 || m > 59 || s > 59 {
        return Err(value_error("%z offset outside one day"));
    }
    let value = ((h * 60 + m) * 60 + s) * 1_000_000 + us;
    Ok(if negative { -value } else { value })
}

#[cfg(test)]
mod native_tests {
    use super::*;
    use crate::parser::rules::NativeRules;

    const UNICODE: UnicodeVersion = UnicodeVersion::V17_0;

    fn format(text: &str) -> Format {
        Format::compile(text.chars().map(u32::from).collect(), None, UNICODE).unwrap()
    }

    #[test]
    fn lowercase_expansions_match_word_width_assumption() {
        let expansions: Vec<_> = (0..=0x10ffff)
            .filter_map(char::from_u32)
            .filter(|ch| ch.to_lowercase().len() > 1)
            .map(|ch| (ch, ch.to_lowercase().collect::<String>()))
            .collect();
        assert_eq!(expansions, [('İ', "i\u{307}".to_owned())]);
    }

    #[test]
    fn original_width_can_use_any_subset_of_lowercase_expansions() {
        let points = [0x69, 0x307, 0x69, 0x307, 0x61];
        for width in 0..=6 {
            assert_eq!(
                possible_word_width(&points, width),
                (3..=5).contains(&width)
            );
        }
        assert!(!possible_word_width(&[0x69, 0x61, 0x307], 2));
        assert!(!possible_word_width(&[0x307, 0x69], 1));
    }

    #[test]
    fn program_preserves_surrogates_and_original_locale_widths() {
        let label = vec![37, 89, 0xdcff, 37, 109, 37, 100];
        let mut plan = Format::compile(label.clone(), None, UNICODE).unwrap();
        plan.set_system_words(HashMap::from([
            ('p', vec![]),
            ('b', vec![("İ".into(), 1), ("İ".into(), 2)]),
        ]));
        let bytes = plan.encode().unwrap();
        let copy = Format::decode(&bytes, UNICODE).unwrap();
        assert_eq!(copy.label(), label);
        assert!(matches!(&copy.steps[1], Step::Literal(points) if points == &[0xdcff]));
        assert_eq!(copy.system_words, plan.system_words);
        assert_eq!(system_word(&copy, 'b', &[0x130]), Some((2, 1)));
        assert_eq!(copy.encode().unwrap(), bytes);
        for end in 0..bytes.len() {
            assert!(Format::decode(&bytes[..end], UNICODE).is_err());
        }
        for offset in [6, 10 + label.len() * 4, bytes.len() - 8] {
            let mut bad = bytes.clone();
            bad[offset..offset + 4].fill(255);
            assert!(Format::decode(&bad, UNICODE).is_err());
        }
    }

    #[test]
    fn decoded_locale_meridiem_preserves_am_and_pm() {
        let templates = HashMap::from([("r".to_owned(), "%I %p".to_owned())]);
        let mut plan = Format::compile(
            "%r".chars().map(u32::from).collect(),
            Some(&templates),
            UNICODE,
        )
        .unwrap();
        plan.set_system_words(HashMap::from([(
            'p',
            vec![("AM".into(), 0), ("PM".into(), 1), ("PM".into(), 1)],
        )]));
        let copy = Format::decode(&plan.encode().unwrap(), UNICODE).unwrap();
        assert_eq!(copy.system_words, plan.system_words);
        for (text, hour) in [("11 AM", 11), ("11 PM", 23)] {
            let points = text.chars().map(u32::from).collect::<Vec<_>>();
            let parsed = read_native(&copy, &NativeRules::library(), &points, UNICODE).unwrap();
            assert_eq!(parsed.fields[3], hour);
        }
    }

    #[test]
    fn decoded_locale_words_require_known_keys_and_inclusive_domains() {
        let mut plan = format("%Y");
        for (code, low, high) in [
            ('p', 0_i32, 1_i32),
            ('a', 0, 6),
            ('A', 0, 6),
            ('b', 1, 12),
            ('B', 1, 12),
        ] {
            plan.set_system_words(HashMap::from([(
                code,
                vec![("first".into(), low), ("last".into(), high)],
            )]));
            let bytes = plan.encode().unwrap();
            let copy = Format::decode(&bytes, UNICODE).unwrap();
            assert_eq!(copy.system_words, plan.system_words);
            for value in [low - 1, high + 1] {
                let mut bad = bytes.clone();
                bad[bytes.len() - 4..].copy_from_slice(&value.to_le_bytes());
                assert!(Format::decode(&bad, UNICODE).is_err(), "{code}={value}");
            }
        }
        // Even an empty group must have a localized directive as its key.
        plan.set_system_words(HashMap::from([('p', vec![])]));
        let mut bytes = plan.encode().unwrap();
        assert!(Format::decode(&bytes, UNICODE).is_ok());
        let key = bytes.len() - 8;
        for code in ['x', 'Z'] {
            bytes[key..key + 4].copy_from_slice(&u32::from(code).to_le_bytes());
            assert!(Format::decode(&bytes, UNICODE).is_err());
        }
    }

    #[test]
    fn system_word_rejects_surrogates_even_after_lowercase_expansion() {
        let mut plan = format("%b");
        plan.set_system_words(HashMap::from([('b', vec![("i\u{307}".into(), 1)])]));
        assert_eq!(system_word(&plan, 'b', &[105, 0x307]), Some((1, 2)));
        // U+0130 expands to the entire expected word before the invalid point.
        assert_eq!(system_word(&plan, 'b', &[0x130, 0xd800]), None);
    }

    #[test]
    fn rejects_unknown_illegal_and_repeated_fields_in_serialized_plans() {
        for codes in [['Y', '?'], ['Y', 'h'], ['m', 'm']] {
            let mut format = format("%Y-%m-%d");
            format.steps = codes
                .into_iter()
                .map(|code| Step::Field {
                    code,
                    system: false,
                    tail: 0,
                })
                .collect();
            assert!(matches!(format.validate(), Err(CoreError::Value(_))));
        }
        assert!(format("%F %R %z").validate().is_ok());
    }

    #[test]
    fn formatted_directive_diagnostics_escape_control_codes_and_keep_printable_codes() {
        for (code, expected) in [('\0', r"%\0"), ('\n', r"%\n"), ('K', "%K")] {
            let source = format!("%Y-%m-%d%{code}");
            let error = Format::compile(source.chars().map(u32::from).collect(), None, UNICODE)
                .err()
                .expect("unsupported directive");
            let expected = format!("unsupported strptime directive {expected}");
            assert_eq!(error.to_string(), expected);

            let mut invalid = format("%Y-%m-%d");
            invalid.steps.push(Step::Field {
                code,
                system: false,
                tail: 0,
            });
            assert_eq!(invalid.validate().unwrap_err().to_string(), expected);
        }
    }

    #[test]
    fn formatted_workers_share_calendar_unicode_and_precision_without_python() {
        fn send_sync<T: Send + Sync>() {}
        send_sync::<Format>();
        send_sync::<NativeRules>();
        let rules = NativeRules::library();
        for (fmt, text, fields, tail) in [
            (
                "%Y-%m-%d %H:%M:%S.%f",
                "2024-01-02 12:34:56.123456789987",
                [2024, 1, 2, 12, 34, 56, 123456],
                789,
            ),
            ("%Y1-%m-%d", "20241-01-02", [2024, 1, 2, 0, 0, 0, 0], 0),
            ("%Y-%m-%d", "٢٠٢٤-٠١-٠٢", [2024, 1, 2, 0, 0, 0, 0], 0),
            ("%d %B %Y", "14 février 2024", [2024, 2, 14, 0, 0, 0, 0], 0),
            ("%G-W%V-%u", "2020-W53-7", [2021, 1, 3, 0, 0, 0, 0], 0),
            ("%Y-%m-%d", "0000-02-29", [0, 2, 29, 0, 0, 0, 0], 0),
            ("%Y-%m-%d", "-0001-01-02", [-1, 1, 2, 0, 0, 0, 0], 0),
        ] {
            let result = read_native(
                &format(fmt),
                &rules,
                &text.chars().map(u32::from).collect::<Vec<_>>(),
                UNICODE,
            )
            .unwrap();
            assert_eq!(result.fields, fields, "{text}");
            assert_eq!(result.tail, tail, "{text}");
        }
        let fmt = format("%Y-%m-%d %z");
        let value = read_native(
            &fmt,
            &rules,
            &"2024-01-02 +08:00"
                .chars()
                .map(u32::from)
                .collect::<Vec<_>>(),
            UNICODE,
        )
        .unwrap();
        assert!(matches!(value.zone, FormattedZone::Offset(28_800_000_000)));
    }

    #[test]
    fn formatted_ascii_leaves_scratch_untouched_and_unicode_reuses_it() {
        let format = format("%Y%m%dT%H:%M:%S.%f");
        let reader = FormatReader::new(&format, UNICODE);
        let rules = NativeRules::library();
        let mut scratch = vec![0x10ffff];
        let ascii = "20240102T12:34:56.123456789";
        let unicode = "٢٠٢٤٠١٠٢T١٢:٣٤:٥٦.١٢٣٤٥٦٧٨٩";
        let ascii_result = reader.read(&rules, ascii, &mut scratch).unwrap();
        assert_eq!(scratch, [0x10ffff]);
        let unicode_result = reader.read(&rules, unicode, &mut scratch).unwrap();
        assert_eq!(scratch, unicode.chars().map(u32::from).collect::<Vec<_>>());
        assert_eq!(ascii_result.fields, [2024, 1, 2, 12, 34, 56, 123456]);
        assert_eq!(ascii_result.fields, unicode_result.fields);
        assert_eq!(ascii_result.tail, 789);
        assert_eq!(ascii_result.tail, unicode_result.tail);
    }

    #[test]
    fn formatted_native_errors_and_snapshot_are_not_python_fallbacks() {
        let mut data = NativeRules::library().data();
        data.tables[4] = Some(vec![("Jan".chars().map(u32::from).collect(), 2)]);
        data.regions.push((
            "Unavailable/Place".chars().map(u32::from).collect(),
            crate::parser::rules::NativeRegion {
                key: "Unavailable/Place".into(),
                available: false,
                fixed_offset_us: None,
            },
        ));
        let rules = NativeRules::from_data(data).unwrap();
        let parsed = read_native(
            &format("%d %b %Y"),
            &rules,
            &"14 Jan 2024".chars().map(u32::from).collect::<Vec<_>>(),
            UNICODE,
        )
        .unwrap();
        assert_eq!(parsed.fields[1], 2);
        for (fmt, text) in [
            ("%Y-%m-%d", "2024-02-30"),
            ("%Y-%m-%d", "2024-13-01"),
            ("%Y-%m-%d %Z", "2024-01-01 Unknown"),
            ("%Y-%m-%d %Z", "2024-01-01 Unavailable/Place"),
        ] {
            assert!(
                read_native(
                    &format(fmt),
                    &rules,
                    &text.chars().map(u32::from).collect::<Vec<_>>(),
                    UNICODE,
                )
                .is_err(),
                "{text}"
            );
        }
        let mut invalid = rules.data();
        invalid.tables[4].as_mut().unwrap().push((vec![65], 99));
        assert!(NativeRules::from_data(invalid).is_err());
    }
}
