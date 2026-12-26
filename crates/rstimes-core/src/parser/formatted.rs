//! Native strptime directives, compiled formats and execution.
use super::{
    fields::Rule,
    rules::FormattedRules,
    text::{CharacterRead, UnicodeVersion},
};
use crate::error::CoreError;
use std::{collections::HashMap, ops::Range, sync::Arc};

#[derive(Clone)]
enum Step {
    Literal(Range<usize>),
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
    plan: Arc<FormatPlan>,
}

#[derive(Clone)]
struct FormatPlan {
    literals: Vec<u32>,
    needs_points: bool,
    steps: Vec<Step>,
    label: Vec<u32>,
    locale: bool,
    system_words: HashMap<char, Vec<(Vec<u32>, usize, i32)>>,
}

impl FormatPlan {
    // Only vocabulary directives require contiguous u32 storage. This depends
    // on the program, never on whether locale words have been bound yet.
    fn finish(mut self) -> Format {
        self.needs_points = self.locale
            || self.steps.iter().any(|step| {
                matches!(
                    step,
                    Step::Field {
                        code: 'b' | 'B' | 'a' | 'A' | 'p' | 'Z',
                        ..
                    }
                )
            });
        Format {
            plan: Arc::new(self),
        }
    }

    fn literal(&mut self, points: &[u32]) {
        let start = self.literals.len();
        self.literals.extend_from_slice(points);
        self.steps.push(Step::Literal(start..self.literals.len()));
    }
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
        out.extend([VERSION, u8::from(self.plan.locale)]);
        put_points(&mut out, &self.plan.label)?;
        put_count(&mut out, self.plan.steps.len())?;
        for step in &self.plan.steps {
            match step {
                Step::Space => out.push(SPACE),
                Step::Literal(points) => {
                    out.push(LITERAL);
                    put_points(&mut out, &self.plan.literals[points.clone()])?;
                }
                Step::Field { code, system, tail } => {
                    out.extend([FIELD, *code as u8, u8::from(*system)]);
                    put_count(&mut out, *tail)?;
                }
                Step::Composite(code) => out.extend([COMPOSITE, *code as u8]),
            }
        }
        put_count(&mut out, self.plan.system_words.len())?;
        let mut groups: Vec<_> = self.plan.system_words.iter().collect();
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
        let mut plan = FormatPlan {
            steps: Vec::with_capacity(count.min(64)),
            label,
            locale,
            literals: Vec::new(),
            system_words: HashMap::new(),
            needs_points: false,
        };
        for _ in 0..count {
            let step = match input.byte()? {
                SPACE => Step::Space,
                LITERAL => {
                    plan.literal(&input.points()?);
                    continue;
                }
                FIELD => Step::Field {
                    code: char::from(input.byte()?),
                    system: input.flag()?,
                    tail: input.number()?,
                },
                COMPOSITE => Step::Composite(char::from(input.byte()?)),
                _ => return Err(malformed()),
            };
            plan.steps.push(step);
        }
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
            plan.system_words.insert(code, words);
        }
        if !input.0.is_empty() {
            return Err(malformed());
        }
        let format = plan.finish();
        format.validate()?;
        format.validate_widths(unicode)?;
        Ok(format)
    }
}

impl Format {
    /// Inspect already expanded structure, not the source label or locale text.
    pub fn has_fraction(&self) -> bool {
        self.plan
            .steps
            .iter()
            .any(|step| matches!(step, Step::Field { code: 'f', .. }))
    }
    /// Report whether this program reads a numeric or named timezone.
    pub fn has_timezone(&self) -> bool {
        self.plan.steps.iter().any(|step| {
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
    numeric(code) || matches!(code, 'b' | 'B' | 'a' | 'A' | 'p' | 'z' | 'Z')
}

impl UnicodeVersion {
    /// CPython str.isspace() includes the four information separators.
    /// All supported databases share this set, unlike the scanner's ASCII delimiters.
    fn is_whitespace(self, ch: u32) -> bool {
        match self {
            Self::V15_1 | Self::V16_0 | Self::V17_0 => matches!(
                ch, 9..=13 | 28..=32 | 0x85 | 0xa0 | 0x1680 | 0x2000..=0x200a |
                0x2028 | 0x2029 | 0x202f | 0x205f | 0x3000
            ),
        }
    }
}

fn compile(
    unicode: UnicodeVersion,
    text: impl Iterator<Item = u32>,
    plan: &mut FormatPlan,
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
            if !matches!(plan.steps.last(), Some(Step::Space)) {
                plan.steps.push(Step::Space);
            }
        } else if c != 37 {
            if let Some(Step::Literal(value)) = plan.steps.last_mut() {
                plan.literals.push(c);
                value.end += 1;
            } else {
                plan.literal(&[c]);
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
                    plan,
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
                        plan,
                        seen,
                        Some(templates),
                        true,
                        depth + 1,
                    )?;
                } else {
                    plan.steps.push(Step::Composite(code));
                }
                continue;
            }
            if code == '%' {
                plan.literal(&[37]);
                continue;
            }
            if matches!(code, 'n' | 't') {
                plan.steps.push(Step::Space);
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
            plan.steps.push(Step::Field {
                code,
                system,
                tail: 0,
            });
        }
    }
    Ok(())
}

fn validate_directives(steps: &[Step]) -> Result<(), CoreError> {
    let (mut iso_year, mut iso_week, mut day_of_year, mut weekday) = (false, false, false, false);
    for step in steps {
        if let Step::Field { code, .. } = step {
            match code {
                'G' => iso_year = true,
                'V' => iso_week = true,
                'j' => day_of_year = true,
                'a' | 'A' | 'u' | 'w' => weekday = true,
                _ => {}
            }
        }
    }
    if iso_year && day_of_year {
        return Err(CoreError::value(
            "%G is incompatible with %j; use an ISO week and weekday",
        ));
    }
    if iso_year && (!iso_week || !weekday) {
        return Err(CoreError::value("%G requires %V and a weekday directive"));
    }
    if iso_week && !iso_year {
        return Err(CoreError::value("%V requires %G and a weekday directive"));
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
        let mut plan = FormatPlan {
            steps: Vec::new(),
            literals: Vec::new(),
            label: Vec::new(),
            locale: false,
            needs_points: false,
            system_words: HashMap::new(),
        };
        compile(
            unicode,
            label.iter().copied(),
            &mut plan,
            &mut Default::default(),
            templates,
            false,
            0,
        )?;
        plan.label = label;
        for i in 0..plan.steps.len() {
            let tail = minimum_numeric_tail(&plan.steps[i + 1..], &plan.literals, unicode);
            if let Step::Field { tail: stored, .. } = &mut plan.steps[i] {
                *stored = tail;
            }
        }
        plan.locale = plan
            .steps
            .iter()
            .any(|step| matches!(step, Step::Composite(_)));
        if !plan.locale {
            validate_directives(&plan.steps)?;
        }
        Ok(plan.finish())
    }

    /// Capture remaining locale vocabulary after directive compilation succeeds.
    pub fn set_system_words(&mut self, words: HashMap<char, Vec<(String, i32)>>) {
        Arc::make_mut(&mut self.plan).system_words = words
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
        self.plan.locale
    }

    /// Borrow the original directive label for a host diagnostic.
    pub fn label(&self) -> &[u32] {
        &self.plan.label
    }

    /// Check cached numeric widths for the host's Unicode classification.
    pub fn validate_widths(&self, unicode: UnicodeVersion) -> Result<(), CoreError> {
        for (index, step) in self.plan.steps.iter().enumerate() {
            if let Step::Field { tail, .. } = step
                && *tail
                    != minimum_numeric_tail(
                        &self.plan.steps[index + 1..],
                        &self.plan.literals,
                        unicode,
                    )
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
        for step in &self.plan.steps {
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
                    if points.is_empty()
                        || self.plan.literals[points.clone()]
                            .iter()
                            .any(|&point| point > 0x10ffff) =>
                {
                    return Err(CoreError::value("invalid strptime literal"));
                }
                _ => {}
            }
        }
        if locale != self.plan.locale || self.plan.label.iter().any(|&point| point > 0x10ffff) {
            return Err(CoreError::value("invalid strptime format metadata"));
        }
        if !locale {
            validate_directives(&self.plan.steps)?;
        }
        Ok(())
    }
}

/// Prepared access to one compiled format for a batch of UTF-8 text.
pub struct FormatReader<'a> {
    format: &'a Format,
    unicode: UnicodeVersion,
}

impl<'a> FormatReader<'a> {
    /// Borrow a compiled program for the selected Unicode database.
    pub fn new(format: &'a Format, unicode: UnicodeVersion) -> Self {
        Self { format, unicode }
    }

    /// Read UTF-8, reusing caller storage when word lookup or decoding needs it.
    pub fn read<R: FormattedRules>(
        &self,
        rules: &R,
        input: &str,
        scratch: &mut Vec<u32>,
    ) -> Result<NativeOutput<R::Region>, FormatError> {
        if !self.format.plan.needs_points && input.is_ascii() {
            return self.read_bytes(input.as_bytes());
        }
        scratch.clear();
        scratch.extend(input.chars().map(u32::from));
        read_native(self.format, rules, scratch, self.unicode)
    }

    /// Read native character storage, including Latin-1 bytes and isolated surrogates.
    /// Only vocabulary lookup needs the contiguous slice required by FormattedRules.
    pub fn read_view<R: FormattedRules>(
        &self,
        rules: &R,
        input: &impl CharacterRead,
    ) -> Result<NativeOutput<R::Region>, FormatError> {
        if self.format.plan.needs_points {
            // Vocabulary lookups require contiguous code points. Keep short
            // inputs on the stack and preserve the full slice for longer names.
            let mut local = [0_u32; Self::STACK_POINTS];
            if let Some(points) = local.get_mut(..input.len()) {
                for (index, point) in points.iter_mut().enumerate() {
                    *point = input.get(index);
                }
                return read_native(self.format, rules, points, self.unicode);
            }
            return read_native(
                self.format,
                rules,
                &input.range(0, input.len()),
                self.unicode,
            );
        }
        if let Some(bytes) = input.byte_slice() {
            return self.read_bytes(bytes);
        }
        read(
            self.format,
            input.len(),
            |i| input.get(i),
            self.unicode,
            no_word,
        )
    }

    /// Reuse caller storage only for vocabulary lookups beyond the stack buffer.
    pub fn read_view_with_scratch<R: FormattedRules, T: CharacterRead>(
        &self,
        rules: &R,
        input: &T,
        scratch: &mut Vec<u32>,
    ) -> Result<NativeOutput<R::Region>, FormatError> {
        if !self.format.plan.needs_points || input.len() <= Self::STACK_POINTS {
            return self.read_view(rules, input);
        }
        scratch.clear();
        scratch.extend((0..input.len()).map(|index| input.get(index)));
        read_native(self.format, rules, scratch, self.unicode)
    }

    const STACK_POINTS: usize = 64;

    fn read_bytes<R>(&self, bytes: &[u8]) -> Result<NativeOutput<R>, FormatError> {
        read::<u8, _>(
            self.format,
            bytes.len(),
            |i| bytes[i],
            self.unicode,
            no_word,
        )
    }
}

fn no_word<R>(_: &Step, _: &mut usize, _: &mut State<R>) -> Result<(), FormatError> {
    Err(mismatch())
}

fn system_word(format: &Format, code: char, input: &[u32]) -> Option<(i32, usize)> {
    let words = format.plan.system_words.get(&code)?;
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
    /// Incompatible directives in a format.
    Format(String),
    /// Input does not match the program or contains invalid fields.
    Parse(String),
    /// A calendar field exceeds the signed integer range.
    Overflow(String),
    /// The compiled program cannot be executed.
    Runtime(String),
}
#[cold]
fn mismatch() -> FormatError {
    FormatError::Parse("expected a matching strptime field or literal".into())
}
fn parse_error(value: impl Into<String>) -> FormatError {
    FormatError::Parse(value.into())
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
fn minimum_numeric_tail(steps: &[Step], literals: &[u32], unicode: UnicodeVersion) -> usize {
    let mut tail = 0_usize;
    for step in steps {
        match step {
            Step::Field { code, .. } if numeric(*code) => {
                tail = tail.saturating_add(minimum(*code));
            }
            Step::Literal(value) => {
                let value = &literals[value.clone()];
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

// Read each field once. Compact directives reserve a minimum suffix and
// share its end until the next separator. Separated fields need no lookahead.
fn read_number(
    digit: impl Fn(usize) -> Option<i64>,
    pos: &mut usize,
    code: char,
    tail: usize,
    run_end: &mut usize,
) -> Result<i64, FormatError> {
    let begin = *pos;
    let limit = match code {
        'Y' | 'G' if tail == 0 => usize::MAX,
        'Y' | 'G' => 4,
        'f' => usize::MAX,
        'j' => 3,
        'u' | 'w' => 1,
        _ => 2,
    };
    let mut value = 0_i64;
    let mut length = 0;
    while length < limit {
        let Some(d) = digit(begin + length) else {
            break;
        };
        if code != 'f' || length < 9 {
            value = value
                .checked_mul(10)
                .and_then(|v| v.checked_add(d))
                .ok_or_else(|| overflow("formatted calendar field exceeds signed64"))?;
        }
        length += 1;
    }
    if tail != 0 {
        // Look ahead only beyond the digits already accumulated. A short
        // compact run can lend the last digit(s) back to the next directive.
        if *run_end <= begin {
            *run_end = begin + length;
            while digit(*run_end).is_some() {
                *run_end += 1;
            }
        }
        let available = (*run_end - begin).saturating_sub(tail);
        if length > available {
            let retained = if code == 'f' { length.min(9) } else { length };
            for _ in available..retained {
                value /= 10;
            }
            length = available;
        }
    }
    let min = minimum(code);
    if length < min {
        return Err(mismatch());
    }
    if code == 'f' {
        *pos += length;
        return Ok(value * 10_i64.pow((9 - length.min(9)) as u32));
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
    while length >= min {
        if (bounds.0..=bounds.1).contains(&value) {
            *pos = begin + length;
            return Ok(value);
        }
        value /= 10;
        length -= 1;
    }
    Err(mismatch())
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
        let (Some(week), Some(weekday)) = (state.iso_week, state.weekday) else {
            return Err(FormatError::Format(
                "%G requires %V and a weekday directive".into(),
            ));
        };
        let (jan1, last) = crate::calendar::iso_year_start(iso).map_err(overflow)?;
        if week > last {
            return Err(parse_error("invalid ISO week for this year"));
        }
        Some(
            crate::calendar::iso_ordinal_from_year_start(jan1, week, weekday + 1)
                .map_err(overflow)?,
        )
    } else if state.iso_week.is_some() {
        return Err(FormatError::Format(
            "%V requires %G and a weekday directive".into(),
        ));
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
        return Err(parse_error("day is out of range for month"));
    }
    if state.hour12 {
        state.hour = state.hour % 12 + if state.ampm == Some(1) { 12 } else { 0 };
    }
    if state.second > 59 {
        return Err(parse_error("second must be in 0..59"));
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
    read(
        format,
        input.len(),
        |i| input[i],
        unicode,
        |step, pos, state| read_special(format, rules, input, step, pos, state),
    )
}

fn read<T: Copy + Into<u32>, R>(
    format: &Format,
    len: usize,
    point: impl Fn(usize) -> T,
    unicode: UnicodeVersion,
    mut special: impl FnMut(&Step, &mut usize, &mut State<R>) -> Result<(), FormatError>,
) -> Result<NativeOutput<R>, FormatError> {
    let get = |i: usize| (i < len).then(|| point(i).into());
    let digit = |i| unicode.decimal(get(i)?);
    let mut state = State::default();
    let mut pos = 0;
    let mut run_end = 0;
    for step in &format.plan.steps {
        match step {
            Step::Literal(range) => {
                for &expected in &format.plan.literals[range.clone()] {
                    if get(pos) != Some(expected) {
                        return Err(mismatch());
                    }
                    pos += 1;
                }
            }
            Step::Space => {
                let begin = pos;
                while get(pos).is_some_and(|c| unicode.is_whitespace(c)) {
                    pos += 1;
                }
                if begin == pos {
                    return Err(mismatch());
                }
            }
            Step::Field { code: 'z', .. } => {
                state.numeric_offset = Some(offset(get, &mut pos, unicode)?);
            }
            Step::Field { code, tail, .. } if numeric(*code) => {
                if matches!(code, 'e' | 'k' | 'l') && get(pos) == Some(32) {
                    pos += 1;
                }
                let negative = matches!(code, 'Y' | 'G') && get(pos) == Some(45);
                if negative {
                    pos += 1;
                }
                let value = read_number(digit, &mut pos, *code, *tail, &mut run_end)?;
                let value = if negative { -value } else { value };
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
                    'f' => state.nanos = value,
                    _ => {}
                }
            }
            step => special(step, &mut pos, &mut state)?,
        }
    }
    if pos != len {
        let end = len.min(96);
        let character = |index| char::from_u32(point(index).into()).unwrap_or('\u{fffd}');
        let width = |ch: char| {
            if ch.is_control() {
                ch.escape_default().len()
            } else {
                1
            }
        };
        let suffix = if len > end || (pos..end).map(character).map(width).sum::<usize>() > 120 {
            format!("... (length {})", len - pos)
        } else {
            String::new()
        };
        let mut remaining = 120 - suffix.len();
        let mut rest = String::new();
        for ch in (pos..end).map(character) {
            if width(ch) > remaining {
                break;
            }
            remaining -= width(ch);
            if ch.is_control() {
                rest.extend(ch.escape_default());
            } else {
                rest.push(ch);
            }
        }
        return Err(parse_error(format!(
            "unconverted data remains: {rest}{suffix}"
        )));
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
        _ => return Err(mismatch()),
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
        .ok_or_else(mismatch)?;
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
                return Err(parse_error(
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
            return Err(parse_error(
                "%Z name is unknown; register it with Configs.add_tzone/add_tzoffset, or use %z for a numeric offset",
            ));
        }
    }
    Ok(())
}

fn offset(
    get: impl Fn(usize) -> Option<u32>,
    pos: &mut usize,
    unicode: UnicodeVersion,
) -> Result<i64, FormatError> {
    if get(*pos) == Some(90) {
        *pos += 1;
        return Ok(0);
    }
    let negative = match get(*pos) {
        Some(45) => true,
        Some(43) => false,
        _ => return Err(mismatch()),
    };
    *pos += 1;
    let digit = |i| unicode.decimal(get(i)?);
    let pair = |position: &mut usize| -> Result<i64, FormatError> {
        let a = digit(*position).ok_or_else(mismatch)?;
        let b = digit(*position + 1).ok_or_else(mismatch)?;
        *position += 2;
        Ok(a * 10 + b)
    };
    let h = pair(pos)?;
    let colon = get(*pos) == Some(58);
    if colon {
        *pos += 1;
    }
    let m = pair(pos)?;
    let mut s = 0;
    if colon && get(*pos) == Some(58) {
        *pos += 1;
        s = pair(pos)?;
    } else if !colon && digit(*pos).is_some() {
        s = pair(pos)?;
    }
    let mut us = 0;
    if get(*pos) == Some(46) {
        *pos += 1;
        let start = *pos;
        while *pos - start < 6 {
            let Some(d) = digit(*pos) else { break };
            us = us * 10 + d;
            *pos += 1;
        }
        if *pos == start {
            return Err(parse_error("empty %z fraction"));
        }
        us *= 10_i64.pow((6 - (*pos - start)) as u32);
    }
    if h > 23 || m > 59 || s > 59 {
        return Err(parse_error("%z offset outside one day"));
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
    fn iso_directives_are_checked_after_expansion_and_on_decode() {
        for label in ["%G", "%V %u", "%G %V", "%G %V %j %a"] {
            assert!(matches!(
                Format::compile(label.chars().map(u32::from).collect(), None, UNICODE),
                Err(CoreError::Value(_))
            ));
        }
        let label = "%G %V %c";
        assert!(format(label).needs_locale());
        let templates = HashMap::from([("c".to_owned(), "%a %b %e %H:%M:%S %Y".to_owned())]);
        let expanded = Format::compile(
            label.chars().map(u32::from).collect(),
            Some(&templates),
            UNICODE,
        )
        .unwrap();
        assert!(!expanded.needs_locale());
        expanded.validate().unwrap();

        // Independent RSTF v1 program with a single %G and no locale words.
        let bytes = b"RSTF\x01\x00\x02\0\0\0%\0\0\0G\0\0\0\x01\0\0\0\x02G\0\0\0\0\0\0\0\0\0";
        assert!(
            matches!(Format::decode(bytes, UNICODE), Err(CoreError::Value(message)) if message.contains("%G requires %V"))
        );
    }

    #[test]
    fn formatted_failures_preserve_their_stage() {
        let rules = NativeRules::library();
        let read = |label, text: &str| {
            read_native(
                &format(label),
                &rules,
                &text.chars().map(u32::from).collect::<Vec<_>>(),
                UNICODE,
            )
        };
        assert!(matches!(
            read("%G-W%V-%u", "2021-W53-1"),
            Err(FormatError::Parse(_))
        ));
        assert!(matches!(read("%Y", "wrong"), Err(FormatError::Parse(_))));
        assert!(matches!(
            read("%Y", "999999999999999999999"),
            Err(FormatError::Overflow(_))
        ));
        assert!(matches!(read("%c", ""), Err(FormatError::Runtime(_))));
        let state = State::<()> {
            iso_year: Some(2024),
            ..Default::default()
        };
        assert!(matches!(finished(state), Err(FormatError::Format(_))));
    }

    #[test]
    fn literal_boundaries_survive_sharing_and_untrusted_decode() {
        let compiled = format("A%%B");
        let copy = compiled.clone();
        assert!(Arc::ptr_eq(&compiled.plan, &copy.plan));
        let bytes = compiled.encode().unwrap();
        let decoded = Format::decode(&bytes, UNICODE).unwrap();
        assert!(
            matches!(&decoded.plan.steps[..], [Step::Literal(a), Step::Literal(b)]
            if decoded.plan.literals[a.clone()] == [65] && decoded.plan.literals[b.clone()] == [37, 66])
        );
        assert_eq!(decoded.encode().unwrap(), bytes);
        let mut bad = decoded;
        Arc::make_mut(&mut bad.plan).steps[0] = Step::Literal(0..0);
        assert!(Format::decode(&bad.encode().unwrap(), UNICODE).is_err());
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
        assert!(
            matches!(&copy.plan.steps[1], Step::Literal(points) if copy.plan.literals[points.clone()] == [0xdcff])
        );
        assert_eq!(copy.plan.system_words, plan.plan.system_words);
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
        assert_eq!(copy.plan.system_words, plan.plan.system_words);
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
            assert_eq!(copy.plan.system_words, plan.plan.system_words);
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
            Arc::make_mut(&mut format.plan).steps = codes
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
            Arc::make_mut(&mut invalid.plan).steps.push(Step::Field {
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

    #[test]
    fn scratch_preserves_isolated_surrogate_literals() {
        struct Points(Vec<u32>);
        impl CharacterRead for Points {
            fn len(&self) -> usize {
                self.0.len()
            }
            fn get(&self, index: usize) -> u32 {
                self.0.get(index).copied().unwrap_or_default()
            }
            fn truncate(&mut self, end: usize) {
                self.0.truncate(end);
            }
        }
        let mut label = vec![0xd800; 62];
        label.extend("%b".chars().map(u32::from));
        let program = Format::compile(label, None, UNICODE).unwrap();
        let mut input = Points(vec![0xd800; 62]);
        input.0.extend("Feb".chars().map(u32::from));
        let mut scratch = Vec::new();
        let output = FormatReader::new(&program, UNICODE)
            .read_view_with_scratch(&NativeRules::library(), &input, &mut scratch)
            .unwrap();
        assert_eq!(output.fields[1], 2);
        assert_eq!(scratch, input.0);
    }

    #[test]
    fn scratch_only_for_long_vocabulary_inputs() {
        use crate::parser::text::Utf8View;
        let rules = NativeRules::library();
        for (directive, suffix, length, copies) in [
            ("%Y", "2024", 65, false),
            ("%b", "Feb", 64, false),
            ("%b", "Feb", 65, true),
        ] {
            let prefix = "界".repeat(length - suffix.len());
            let label = format!("{prefix}{directive}");
            let format = format(&label);
            let reader = FormatReader::new(&format, UNICODE);
            let input = format!("{prefix}{suffix}");
            let mut points = Vec::new();
            let view = Utf8View::new(&input, &mut points, UNICODE);
            let mut scratch = vec![42];
            let result = reader
                .read_view_with_scratch(&rules, &view, &mut scratch)
                .unwrap();
            assert_eq!(
                result.fields,
                reader.read_view(&rules, &view).unwrap().fields
            );
            if copies {
                assert_eq!(scratch, points);
            } else {
                assert_eq!(scratch, [42]);
            }
        }
    }

    #[test]
    fn trailing_preview_uses_absolute_positions() {
        let rules = NativeRules::library();
        for fill in ["x", "界", "😀", "\x01", "\0"] {
            for pos in [0, 90, 96, 100] {
                let prefix = fill.repeat(pos);
                let pattern = format(&prefix);
                let reader = FormatReader::new(&pattern, UNICODE);
                let input = format!("{}SECRET", fill.repeat(pos.max(96)));
                let Err(FormatError::Parse(message)) = reader.read(&rules, &input, &mut Vec::new())
                else {
                    panic!("expected trailing text");
                };
                assert!(!message.contains("SECRET"));
                assert!(!message.contains('\0'));
                assert!(
                    message.ends_with(&format!("... (length {})", input.chars().count() - pos))
                );
                assert!(
                    message
                        .trim_start_matches("unconverted data remains: ")
                        .chars()
                        .count()
                        <= 120
                );
            }
        }
    }

    #[test]
    fn trailing_controls_are_escaped_without_partial_sequences() {
        let rules = NativeRules::library();
        let format = format("%Y");
        let reader = FormatReader::new(&format, UNICODE);
        for (tail, expected) in [
            ("\0\n\r\t\u{85}".to_owned(), r"\u{0}\n\r\t\u{85}".to_owned()),
            (
                format!("{}\n", "界".repeat(119)),
                format!("{}... (length 120)", "界".repeat(92)),
            ),
        ] {
            let result = reader.read(&rules, &format!("2024{tail}"), &mut Vec::new());
            assert!(
                matches!(result, Err(FormatError::Parse(message)) if message == format!("unconverted data remains: {expected}"))
            );
        }
    }
}
