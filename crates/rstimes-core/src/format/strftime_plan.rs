//! A small shared output plan: exact fraction nodes and preserved system syntax.
use crate::opcodes as op;
use serde::{Deserialize, Serialize};
use std::fmt::Write;

/// The plan decoder and both streaming passes recognize the same numeric fields.
#[inline]
fn native_field(code: u8) -> bool {
    matches!(
        code,
        b'Y' | b'y'
            | b'm'
            | b'd'
            | b'H'
            | b'I'
            | b'M'
            | b'S'
            | b'j'
            | b'w'
            | b'u'
            | b'U'
            | b'W'
            | b'G'
            | b'V'
            | b'z'
            | b'Z'
            | b'%'
    )
}

fn precision(chars: &mut impl Iterator<Item = u32>) -> Result<u8, &'static str> {
    match (
        chars
            .next()
            .and_then(char::from_u32)
            .and_then(|c| c.to_digit(10)),
        chars.next(),
    ) {
        (Some(d), Some(102)) => Ok(d as u8),
        _ => Err("fraction precision must use exactly %.0f through %.9f"),
    }
}

/// Columns already have a wall tick. A decomposed row need not convert its
/// fields to a tick and immediately recover the same fields from that tick.
#[derive(Clone, Copy)]
enum LocalTime<'a> {
    Wall(i128),
    Parts(&'a [i64; 7]),
}

impl LocalTime<'_> {
    #[inline]
    fn fact<const Q: u8>(
        self,
        cache: &mut Option<crate::calendar_query::DayFactCache>,
    ) -> Result<i64, crate::calendar_query::Error> {
        use crate::calendar_query::{Error, date_fact, fact};
        let fields = match self {
            Self::Wall(wall) => return fact::<Q>(wall, None, cache),
            Self::Parts(fields) => fields,
        };
        match Q {
            op::QUERY_YEAR => Ok(fields[0]),
            op::QUERY_MONTH => Ok(fields[1]),
            op::QUERY_DAY => Ok(fields[2]),
            op::QUERY_HOUR => Ok(fields[3]),
            op::QUERY_MINUTE => Ok(fields[4]),
            op::QUERY_SECOND => Ok(fields[5]),
            _ => {
                let ordinal = crate::calendar::checked_ordinal(fields[0], fields[1], fields[2])
                    .map_err(Error::Capacity)?;
                date_fact::<Q>(ordinal, None, cache)
            }
        }
    }
}

/// Directive requirements for a single row, without allocating a node plan.
pub struct Directives {
    /// All fields can be rendered without a system formatter.
    pub native: bool,
    /// The system formatter needs a rewritten format.
    pub rewrite: bool,
    /// A bare ISO year must be expanded using the local date.
    pub iso_year: bool,
}

impl Directives {
    /// Classify escaped percents and precision syntax before rendering any fields.
    pub fn scan(mut chars: impl Iterator<Item = u32>) -> Result<Self, &'static str> {
        let mut result = Self {
            native: true,
            rewrite: false,
            iso_year: false,
        };
        while let Some(point) = chars.next() {
            if point != 37 {
                if char::from_u32(point).is_none() {
                    result.native = false;
                }
                continue;
            }
            match chars.next().and_then(|c| u8::try_from(c).ok()) {
                Some(b'G') => {
                    result.iso_year = true;
                    result.rewrite = true;
                }
                Some(b'Y' | b'f') => result.rewrite = true,
                Some(b'.') => {
                    precision(&mut chars)?;
                    result.rewrite = true;
                }
                Some(code) if native_field(code) => {}
                _ => result.native = false,
            }
        }
        Ok(result)
    }
}

#[derive(Clone, Serialize, Deserialize)]
enum Node {
    Literal(String),
    Codepoints(Vec<u32>),
    Field(u8),
    Fraction { digits: u8, dot: bool },
    System(String),
}

/// Common formats keep their UTF8 buffer; Python-only literals upgrade once.
pub enum SystemFormat {
    /// A valid UTF-8 format string.
    Utf8(String),
    /// Python Unicode code points that may include surrogates.
    Codepoints(Vec<u32>),
}
impl SystemFormat {
    #[inline]
    fn push(&mut self, value: char) {
        match self {
            Self::Utf8(out) => out.push(value),
            Self::Codepoints(out) => out.push(u32::from(value)),
        }
    }
    #[inline]
    fn push_str(&mut self, value: &str) {
        match self {
            Self::Utf8(out) => out.push_str(value),
            Self::Codepoints(out) => out.extend(value.chars().map(u32::from)),
        }
    }
    fn push_point(&mut self, point: u32) {
        if let Some(c) = char::from_u32(point) {
            self.push(c);
        } else {
            self.push_points(&[point]);
        }
    }
    fn push_points(&mut self, value: &[u32]) {
        match self {
            Self::Utf8(out) => {
                let mut points: Vec<_> = out.chars().map(u32::from).collect();
                points.extend_from_slice(value);
                *self = Self::Codepoints(points);
            }
            Self::Codepoints(out) => out.extend_from_slice(value),
        }
    }
}
impl std::fmt::Write for SystemFormat {
    fn write_str(&mut self, value: &str) -> std::fmt::Result {
        self.push_str(value);
        Ok(())
    }
    fn write_char(&mut self, value: char) -> std::fmt::Result {
        self.push(value);
        Ok(())
    }
}
#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
/// Compiled strftime instructions and cached directive requirements.
pub struct Plan {
    version: u8,
    nodes: Vec<Node>,
    modified: bool,
}
impl Plan {
    /// Compile a sequence of Unicode code points into a strftime plan.
    pub fn parse_points(format: impl Iterator<Item = u32>) -> Result<Self, String> {
        let mut nodes = Vec::new();
        let mut modified = false;
        let mut chars = format;
        let mut text = String::new();
        while let Some(c) = chars.next() {
            if c != 37 {
                if let Some(c) = char::from_u32(c) {
                    text.push(c);
                } else {
                    if !text.is_empty() {
                        nodes.push(Node::Literal(std::mem::take(&mut text)));
                    }
                    nodes.push(Node::Codepoints(vec![c]));
                }
                continue;
            }
            if !text.is_empty() {
                nodes.push(Node::Literal(std::mem::take(&mut text)));
            }
            let Some(c) = chars.next() else {
                nodes.push(Node::System("%".into()));
                break;
            };
            if c == 102 {
                modified = true;
                nodes.push(Node::Fraction {
                    digits: 0,
                    dot: false,
                });
            } else if c == 46 {
                modified = true;
                let digit = precision(&mut chars)?;
                if digit != 0 {
                    nodes.push(Node::Fraction {
                        digits: digit,
                        dot: true,
                    });
                }
            } else if c <= 127 && native_field(c as u8) {
                nodes.push(Node::Field(c as u8));
            } else if let Some(c) = char::from_u32(c) {
                nodes.push(Node::System(format!("%{c}")));
            } else {
                nodes.push(Node::Codepoints(vec![37, c]));
            }
        }
        if !text.is_empty() {
            nodes.push(Node::Literal(text));
        }
        Ok(Self {
            version: 1,
            nodes,
            modified,
        })
    }
    #[cfg(test)]
    fn parse(format: &str) -> Result<Self, String> {
        Self::parse_points(format.chars().map(u32::from))
    }
    /// Validate the prepared directive roles before formatting untrusted values.
    pub fn validate(&self) -> Result<(), String> {
        if self.version != 1 {
            return Err("unsupported strftime preparation version".into());
        }
        for node in &self.nodes {
            match node {
                Node::Codepoints(points) if points.iter().any(|&point| point > 0x10ffff) => {
                    return Err("invalid prepared Unicode code point".into());
                }
                Node::Fraction { digits, dot } if *digits > 9 || (*digits == 0 && *dot) => {
                    return Err("invalid fraction preparation".into());
                }
                Node::Field(code) if !native_field(*code) => {
                    return Err("invalid prepared numeric format".into());
                }
                _ => {}
            }
        }
        Ok(())
    }
    /// Report whether all directives can be written by the native formatter.
    pub fn native(&self) -> bool {
        !self
            .nodes
            .iter()
            .any(|v| matches!(v, Node::System(_) | Node::Codepoints(_)))
    }
    /// Report whether the plan substitutes one or more directives.
    #[inline]
    pub fn modified(&self) -> bool {
        self.modified
    }
    /// Report whether any directive requires fractional seconds.
    #[inline]
    pub fn has_fraction(&self) -> bool {
        self.nodes
            .iter()
            .any(|v| matches!(v, Node::Fraction { .. }))
    }
    /// Report whether any directive requires a local wall coordinate.
    pub fn needs_wall(&self) -> bool {
        self.nodes
            .iter()
            .any(|v| matches!(v,Node::Field(c)if !b"zZ%".contains(c)))
    }
    /// With a constant zone label and offset, can the output change within a day?
    pub fn needs_clock(&self) -> bool {
        self.nodes.iter().any(|node| {
            matches!(
                node,
                Node::Fraction { .. } | Node::Field(b'H' | b'I' | b'M' | b'S') | Node::System(_)
            )
        })
    }
    /// Report whether any directive needs the UTC offset.
    pub fn needs_offset(&self) -> bool {
        self.nodes.iter().any(|v| matches!(v, Node::Field(b'z')))
    }
    /// Report whether any directive needs a timezone name.
    pub fn needs_name(&self) -> bool {
        self.nodes.iter().any(|v| matches!(v, Node::Field(b'Z')))
    }
    #[inline]
    fn fraction(out: &mut impl Write, nanos: u32, digits: u8, dot: bool, default: u8) {
        let digits = if digits == 0 { default } else { digits };
        if dot {
            let _ = out.write_char('.');
        }
        let _ = write!(
            out,
            "{:0width$}",
            nanos / 10_u32.pow(9 - u32::from(digits)),
            width = usize::from(digits)
        );
    }
    /// Expand a single system format without materializing a vector of nodes.
    pub fn system_format_points(
        mut chars: impl Iterator<Item = u32>,
        nanos: u32,
        default: u8,
        year: i64,
        iso_year: i64,
    ) -> Result<SystemFormat, &'static str> {
        let mut out = SystemFormat::Utf8(String::with_capacity(chars.size_hint().0 + 8));
        while let Some(point) = chars.next() {
            if point != 37 {
                out.push_point(point);
                continue;
            }
            let Some(code) = chars.next() else {
                out.push('%');
                break;
            };
            match u8::try_from(code) {
                Ok(b'Y') => crate::format::temporal_output::write_signed_year(&mut out, year),
                Ok(b'G') => crate::format::temporal_output::write_signed_year(&mut out, iso_year),
                Ok(b'f') => Self::fraction(&mut out, nanos, 0, false, default),
                Ok(b'.') => {
                    let digits = precision(&mut chars)?;
                    if digits != 0 {
                        Self::fraction(&mut out, nanos, digits, true, default);
                    }
                }
                _ => {
                    out.push('%');
                    out.push_point(code);
                }
            }
        }
        Ok(out)
    }

    /// Whether a bare calendar year requires expansion.
    pub fn calendar_year(&self) -> bool {
        self.nodes
            .iter()
            .any(|node| matches!(node, Node::Field(b'Y')))
    }

    /// Whether a bare ISO year requires expansion.
    pub fn iso_year(&self) -> bool {
        self.nodes
            .iter()
            .any(|node| matches!(node, Node::Field(b'G')))
    }

    /// Expand fractions and available years, preserving unresolved directives.
    #[inline]
    pub fn system_format(
        &self,
        nanos: u32,
        default: u8,
        year: Option<i64>,
        iso_year: Option<i64>,
    ) -> SystemFormat {
        let mut out = SystemFormat::Utf8(String::new());
        for node in &self.nodes {
            match node {
                Node::Literal(text) => {
                    for c in text.chars() {
                        out.push(c);
                        if c == '%' {
                            out.push('%');
                        }
                    }
                }
                Node::Field(code) => {
                    let replacement = match code {
                        b'Y' => year,
                        b'G' => iso_year,
                        _ => None,
                    };
                    if let Some(value) = replacement {
                        crate::format::temporal_output::write_signed_year(&mut out, value);
                    } else {
                        out.push('%');
                        out.push(char::from(*code));
                    }
                }
                Node::Fraction { digits, dot } => {
                    Self::fraction(&mut out, nanos, *digits, *dot, default)
                }
                Node::System(text) => out.push_str(text),
                Node::Codepoints(points) => out.push_points(points),
            }
        }
        out
    }
    /// Render a signed microsecond offset for %z.
    pub fn write_offset(out: &mut String, offset: i64) {
        out.push(if offset < 0 { '-' } else { '+' });
        let seconds = offset.unsigned_abs() / 1_000_000;
        let us = offset.unsigned_abs() % 1_000_000;
        let _ = write!(out, "{:02}", seconds / 3600);
        let _ = write!(out, "{:02}", seconds / 60 % 60);
        if !seconds.is_multiple_of(60) || us != 0 {
            let _ = write!(out, "{:02}", seconds % 60);
            if us != 0 {
                out.push('.');
                let _ = write!(out, "{us:06}");
            }
        }
    }
    #[inline]
    fn field(
        code: u8,
        local: LocalTime<'_>,
        offset: Option<i64>,
        name: Option<&str>,
        out: &mut String,
        cache: &mut Option<crate::calendar_query::DayFactCache>,
    ) -> Result<(), crate::calendar_query::Error> {
        use crate::calendar_query::Error;
        macro_rules! number {
            ($value:expr,$width:expr) => {{
                crate::format::temporal_output::push_padded_digits::<$width>(out, ($value) as u64);
            }};
        }
        match code {
            b'Y' | b'G' => {
                let value = if code == b'Y' {
                    local.fact::<{ op::QUERY_YEAR }>(cache)?
                } else {
                    local.fact::<{ op::QUERY_ISO_YEAR }>(cache)?
                };
                crate::format::temporal_output::write_signed_year(out, value);
            }
            b'y' => number!(local.fact::<{ op::QUERY_YEAR }>(cache)?.rem_euclid(100), 2),
            b'm' => number!(local.fact::<{ op::QUERY_MONTH }>(cache)?, 2),
            b'd' => number!(local.fact::<{ op::QUERY_DAY }>(cache)?, 2),
            b'H' => number!(local.fact::<{ op::QUERY_HOUR }>(cache)?, 2),
            b'I' => {
                let hour = local.fact::<{ op::QUERY_HOUR }>(cache)? % 12;
                number!(if hour == 0 { 12 } else { hour }, 2);
            }
            b'M' => number!(local.fact::<{ op::QUERY_MINUTE }>(cache)?, 2),
            b'S' => number!(local.fact::<{ op::QUERY_SECOND }>(cache)?, 2),
            b'j' => number!(local.fact::<{ op::QUERY_DAY_OF_YEAR }>(cache)?, 3),
            b'w' => number!((local.fact::<{ op::QUERY_WEEKDAY }>(cache)? + 1) % 7, 1),
            b'u' => number!(local.fact::<{ op::QUERY_WEEKDAY }>(cache)? + 1, 1),
            b'V' => number!(local.fact::<{ op::QUERY_ISO_WEEK }>(cache)?, 2),
            b'U' | b'W' => {
                let yday = local.fact::<{ op::QUERY_DAY_OF_YEAR }>(cache)?;
                let wd = local.fact::<{ op::QUERY_WEEKDAY }>(cache)?;
                let wd = if code == b'U' { (wd + 1) % 7 } else { wd };
                number!((yday + 6 - wd) / 7, 2);
            }
            b'z' => {
                if let Some(offset) = offset {
                    Self::write_offset(out, offset);
                }
            }
            b'Z' => {
                if let Some(name) = name {
                    out.push_str(name);
                }
            }
            b'%' => out.push('%'),
            _ => return Err(Error::Internal("invalid numeric format directive")),
        }
        Ok(())
    }
    /// Stream validated local year, month, day, hour, minute, second and microsecond.
    /// A missing result requests the system adapter.
    /// Zone text is requested only when the corresponding directive occurs.
    pub fn render_native_streaming<E>(
        mut chars: impl Iterator<Item = u32>,
        fields: [i64; 7],
        default: u8,
        mut zone: impl FnMut(u8, &mut String) -> Result<bool, E>,
        invalid: impl Fn(&'static str) -> E,
    ) -> Result<Option<String>, E> {
        let mut out = String::with_capacity(chars.size_hint().0);
        let mut cache = None;
        let nanos = (fields[6] * 1000) as u32;
        while let Some(point) = chars.next() {
            if point != 37 {
                let Some(c) = char::from_u32(point) else {
                    return Ok(None);
                };
                out.push(c);
                continue;
            }
            let Some(code) = chars.next().and_then(|v| u8::try_from(v).ok()) else {
                return Ok(None);
            };
            match code {
                b'f' => Self::fraction(&mut out, nanos, 0, false, default),
                b'.' => {
                    let digits = precision(&mut chars).map_err(&invalid)?;
                    if digits != 0 {
                        Self::fraction(&mut out, nanos, digits, true, default);
                    }
                }
                b'z' | b'Z' => {
                    if !zone(code, &mut out)? {
                        return Ok(None);
                    }
                }
                c if native_field(c) => Self::field(
                    c,
                    LocalTime::Parts(&fields),
                    None,
                    None,
                    &mut out,
                    &mut cache,
                )
                .map_err(|e| match e {
                    crate::calendar_query::Error::Capacity(m)
                    | crate::calendar_query::Error::Internal(m) => invalid(m),
                })?,
                _ => return Ok(None),
            }
        }
        Ok(Some(out))
    }
    /// Write supported directives to a reusable output buffer.
    pub fn render_into(
        &self,
        wall: i128,
        default: u8,
        offset: Option<i64>,
        name: Option<&str>,
        out: &mut String,
    ) -> Result<(), crate::calendar_query::Error> {
        out.clear();
        self.render_append(wall, default, offset, name, out)
    }

    /// Append one row to a contiguous UTF-8 output buffer.
    pub fn render_append(
        &self,
        wall: i128,
        default: u8,
        offset: Option<i64>,
        name: Option<&str>,
        out: &mut String,
    ) -> Result<(), crate::calendar_query::Error> {
        Self::render_nodes(&self.nodes, wall, default, offset, name, out)
    }

    /// Insert a non-UTF-8 zone label verbatim, keeping numeric fields on the native path.
    pub fn render_with_name_points(
        &self,
        wall: i128,
        default: u8,
        offset: Option<i64>,
        name: &[u32],
    ) -> Result<Vec<u32>, crate::calendar_query::Error> {
        let mut points = Vec::new();
        let mut text = String::new();
        let segments = self.nodes.split(|node| matches!(node, Node::Field(b'Z')));
        for (index, segment) in segments.enumerate() {
            if index != 0 {
                points.extend_from_slice(name);
            }
            text.clear();
            Self::render_nodes(segment, wall, default, offset, None, &mut text)?;
            points.extend(text.chars().map(u32::from));
        }
        Ok(points)
    }

    fn render_nodes(
        nodes: &[Node],
        wall: i128,
        default: u8,
        offset: Option<i64>,
        name: Option<&str>,
        out: &mut String,
    ) -> Result<(), crate::calendar_query::Error> {
        use crate::calendar_query::Error;
        let mut cache = None;
        for node in nodes {
            match node {
                Node::Literal(text) => out.push_str(text),
                Node::Fraction { digits, dot } => Self::fraction(
                    out,
                    wall.rem_euclid(1_000_000_000) as u32,
                    *digits,
                    *dot,
                    default,
                ),
                Node::System(_) | Node::Codepoints(_) => {
                    return Err(Error::Internal("system formats require the eager adapter"));
                }
                Node::Field(code) => {
                    Self::field(*code, LocalTime::Wall(wall), offset, name, out, &mut cache)?
                }
            }
        }
        Ok(())
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn optional_years_preserve_system_fields() {
        for text in ["%%Y %%G", "%.0f", "%f", "%Y", "%G", "%Y %G %.3f"] {
            let plan = Plan::parse(text).unwrap();
            let scan = Directives::scan(text.chars().map(u32::from)).unwrap();
            assert_eq!(plan.iso_year(), scan.iso_year);
            assert_eq!(
                plan.modified() || plan.calendar_year() || plan.iso_year(),
                scan.rewrite
            );
        }
        let plan = Plan::parse("%Y %G %.3f").unwrap();
        for (year, iso, expected) in [
            (None, None, "%Y %G .123"),
            (Some(1), None, "0001 %G .123"),
            (None, Some(2), "%Y 0002 .123"),
        ] {
            assert!(
                matches!(plan.system_format(123_456_789, 6, year, iso), SystemFormat::Utf8(s) if s == expected)
            );
        }
    }

    #[test]
    fn python_only_literal_keeps_codepoints_and_fraction_in_host_plan() {
        let input = "%Y|"
            .chars()
            .map(u32::from)
            .chain([0xd800])
            .chain("|%.3f|%%f".chars().map(u32::from));
        let plan = Plan::parse_points(input).unwrap();
        assert!(!plan.native());
        assert!(plan.validate().is_ok());
        let SystemFormat::Codepoints(actual) = plan.system_format(123_456_789, 9, Some(1), Some(1))
        else {
            panic!("Python literal must retain its code point");
        };
        let expected: Vec<_> = "0001|"
            .chars()
            .map(u32::from)
            .chain([0xd800])
            .chain("|.123|%%f".chars().map(u32::from))
            .collect();
        assert_eq!(actual, expected);
        let mut invalid = plan.clone();
        invalid.nodes.push(Node::Codepoints(vec![0x110000]));
        assert!(invalid.validate().is_err());
    }
    #[test]
    fn rendering_into_scratch_overwrites_previous_value_and_keeps_exact_fraction() {
        let plan = Plan::parse("%Y %.9f %Z").unwrap();
        let mut out = "not output".to_owned();
        plan.render_into(-1, 9, Some(0), Some("first"), &mut out)
            .unwrap();
        let previous = out.clone();
        plan.render_into(0, 6, None, Some("second name"), &mut out)
            .unwrap();
        assert_eq!(previous, "1969 .999999999 first");
        assert_eq!(out, "1970 .000000000 second name");
    }
    #[test]
    fn numeric_plan_runs_on_an_unattached_native_thread() {
        std::thread::spawn(|| {
            let plan = Plan::parse("%Y-%m-%d %H:%M:%S%.9f %G %V %u %z %Z").unwrap();
            let mut out = String::new();
            plan.render_into(-1, 9, Some(0), Some("UTC"), &mut out)
                .unwrap();
            assert_eq!(out, "1969-12-31 23:59:59.999999999 1970 01 3 +0000 UTC");
        })
        .join()
        .unwrap();
    }
    #[test]
    fn fractional_plan_is_exact_and_system_escapes_remain_literal() {
        let plan = Plan::parse("%%f %%.3f %f %.0f %.1f %.9f").unwrap();
        let mut out = String::new();
        plan.render_into(123456789, 9, None, None, &mut out)
            .unwrap();
        assert_eq!(out, "%f %.3f 123456789  .1 .123456789");
        assert_eq!(Plan::parse("%.0f").unwrap().nodes.len(), 0);
        assert!(!Plan::parse("%A %.9f").unwrap().native());
        for bad in ["%.10f", "%.-1f", "%.f", "%.3g"] {
            assert!(Plan::parse(bad).is_err());
        }
    }

    #[test]
    fn native_plan_accepts_unicode_and_nul_but_rejects_locale() {
        for format in [
            "%Y-%m-%d %H:%M:%S.%f",
            "%j %w %U %W %I %z %Z%.0f",
            "%%f|%.9f",
            "%G %V %u %.3f",
            "日期%f",
            "a\0%f",
        ] {
            assert!(Plan::parse(format).unwrap().native(), "{format}");
        }
        for format in ["%A %.9f", "%_d %f"] {
            assert!(!Plan::parse(format).unwrap().native(), "{format}");
        }
    }
}
