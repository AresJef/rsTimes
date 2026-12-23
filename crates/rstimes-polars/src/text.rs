//! Native String parsing and format adapters share grammar and final assembly.
use super::finish::{Failure, Kind, Rows, fields_nanos, read_strings};
use super::zones::Policies;
use crate::epoch::Unit;
use crate::parser::config::{NativeRegion, NativeRules};
use crate::parser::fields::{Lenient, Nano, Policy, Strict};
use crate::parser::native;
use crate::parser::text::UnicodeVersion;
use crate::temporal_zone::{Zone, ZoneData};
use crate::wire::TextData;
use polars::prelude::*;
use rstimes_core::parser::formatted::{Format, FormatError, FormatReader, FormattedZone};
use serde::Deserialize;

#[derive(Clone, Copy, Deserialize)]
#[serde(rename_all = "lowercase")]
enum Resolution {
    Ms,
    Us,
    Ns,
}
impl Resolution {
    fn epoch(self) -> Unit {
        match self {
            Self::Ms => Unit::Millisecond,
            Self::Us => Unit::Microsecond,
            Self::Ns => Unit::Nanosecond,
        }
    }
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
/// Plugin options deserialized from the SDK kwargs.
pub struct Options {
    version: u8,
    unit: Option<Resolution>,
    prepared: TextData,
    #[serde(default)]
    target: Option<ZoneData>,
    #[serde(default = "Policies::strict")]
    policy: Policies,
    #[serde(default)]
    mask_scalar: bool,
    #[serde(default)]
    format: Option<FormatBytes>,
}

struct FormatBytes(Vec<u8>);

impl<'de> Deserialize<'de> for FormatBytes {
    fn deserialize<D: serde::Deserializer<'de>>(decoder: D) -> Result<Self, D::Error> {
        struct Bytes;
        impl serde::de::Visitor<'_> for Bytes {
            type Value = FormatBytes;

            fn expecting(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
                f.write_str("a strptime bytes object")
            }

            fn visit_bytes<E: serde::de::Error>(self, value: &[u8]) -> Result<Self::Value, E> {
                Ok(FormatBytes(value.to_vec()))
            }

            fn visit_byte_buf<E: serde::de::Error>(self, value: Vec<u8>) -> Result<Self::Value, E> {
                Ok(FormatBytes(value))
            }
        }
        decoder.deserialize_byte_buf(Bytes)
    }
}

impl Options {
    fn entry(&self) -> &'static str {
        if self.format.is_some() {
            "Pldt.strptime"
        } else {
            "Pldt.parse"
        }
    }

    fn decode_format(&self, unicode: UnicodeVersion) -> PolarsResult<Option<Format>> {
        self.format.as_ref().map(|bytes| Format::decode(&bytes.0, unicode)).transpose().map_err(
            |error| polars_err!(ComputeError:"{}: invalid prepared format: {}", self.entry(), error),
        )
    }
}

/// Infer the output field from input fields and validated plugin arguments.
pub fn output_field(
    fields: &[Field],
    options: Options,
    unicode: UnicodeVersion,
) -> PolarsResult<Field> {
    let entry = options.entry();
    polars_ensure!(options.version==crate::wire::VERSION,InvalidOperation:"{}: unsupported rstimes text preparation version",entry);
    polars_ensure!(!fields.is_empty()&&fields.len()<=2,InvalidOperation:"{}: requires one String source and at most one ambiguous mask",entry);
    if let Some(mask) = fields.get(1) {
        polars_ensure!(mask.dtype()==&DataType::Boolean,InvalidOperation:"{}: ambiguous Expr must return booleans",entry);
    }
    let formatted = options.decode_format(unicode)?.is_some();
    let (unit, source_zone) = match fields[0].dtype() {
        DataType::String => {
            let unit=options.unit.map(Resolution::epoch).ok_or_else(||polars_err!(InvalidOperation:"{}: String Expr requires an explicit unit (ms/us/ns)",entry))?;
            (unit, None)
        }
        DataType::Null => (
            options.unit.map(Resolution::epoch).unwrap_or(if formatted {
                Unit::Microsecond
            } else {
                Unit::Millisecond
            }),
            None,
        ),
        DataType::Datetime(unit, zone) if !formatted => (
            options
                .unit
                .map(Resolution::epoch)
                .unwrap_or(super::input::epoch_unit(*unit)),
            zone.clone(),
        ),
        DataType::Date if !formatted => (
            options
                .unit
                .map(Resolution::epoch)
                .unwrap_or(Unit::Millisecond),
            None,
        ),
        dtype
            if !formatted
                && (dtype.is_integer()
                    || matches!(dtype, DataType::Float32 | DataType::Float64)) =>
        {
            (
                options
                    .unit
                    .map(Resolution::epoch)
                    .unwrap_or(Unit::Nanosecond),
                None,
            )
        }
        _ => {
            polars_bail!(InvalidOperation:"{}: unsupported source dtype; formatted parsing requires String input",entry)
        }
    };
    let zone = if let Some(target) = options.target {
        TimeZone::opt_try_new(Some(target.key))?
    } else {
        source_zone
    };
    Ok(Field::new(
        fields[0].name().clone(),
        DataType::Datetime(super::input::resolution(unit), zone),
    ))
}

pub use rstimes_core::format::temporal_output::missing_text as missing;

fn region(rows: &mut Rows, value: &NativeRegion) -> Result<usize, Failure> {
    if !value.available {
        return Err(Failure::new(
            Kind::Value,
            "the registered region is unavailable; restore timezone data and prepare the expression again",
        ));
    }
    if let Some(offset) = value.fixed_offset_us {
        rows.offset(offset)
    } else {
        rows.region(&value.key)
    }
}

/// Borrowed parser snapshot and typed options for a single batch.
pub struct Run<'a> {
    /// Character database for the host interpreter.
    pub unicode: UnicodeVersion,
    /// Prepared recognition options.
    pub prepared: crate::parser::native::Options,
    /// Immutable recognition vocabulary.
    pub rules: &'a NativeRules,
    /// Whether to apply strict parse rules.
    pub strict: bool,
    /// Compiled formatted parser, when requested.
    pub format: Option<&'a Format>,
    /// Requested output resolution.
    pub requested: Option<Unit>,
    /// Prepared output timezone, when requested.
    pub target: Option<&'a Zone>,
    /// Owned DST ambiguity and gap handling policy.
    pub policy: &'a Policies,
    /// Whether expression-specific dtype and unit constraints apply.
    pub expression: bool,
    /// Leading missing rows already inspected by the eager default probe.
    pub prefix: usize,
}

fn parse_error(error: crate::parser::fields::ParseError) -> Failure {
    use crate::parser::fields::ParseError;
    let kind = match &error {
        ParseError::Overflow(_) => Kind::Capacity,
        ParseError::Assertion(_) => Kind::Runtime,
        _ => Kind::Parse,
    };
    Failure::new(kind, error.to_string())
}
/// Map a native formatted-parse error to a batch failure.
pub fn format_error(error: FormatError) -> Failure {
    match error {
        FormatError::Mismatch => Failure::new(
            Kind::Parse,
            "text does not match the supplied strptime format",
        ),
        FormatError::Value(message) => Failure::new(Kind::Value, message),
        FormatError::Overflow(message) => Failure::new(Kind::Capacity, message),
        FormatError::Runtime(message) => Failure::new(Kind::Runtime, message),
    }
}
fn parse_rows<P: Policy>(source: &Series, mut run: Run<'_>) -> Result<Series, Failure> {
    let values = source
        .str()
        .map_err(|_| Failure::new(Kind::Type, "parse requires a native String source"))?;
    let mut rows = Rows::new(if run.format.is_some() {
        Unit::Microsecond
    } else {
        Unit::Second
    });
    rows.reserve(values.len())?;
    parse_into::<P>(values, &mut run, &mut rows)?;
    rows.finish(
        source.name().clone(),
        run.requested,
        run.target,
        run.policy,
        run.format.is_some(),
    )
}

fn parse_into<P: Policy>(
    values: &StringChunked,
    run: &mut Run<'_>,
    rows: &mut Rows,
) -> Result<(), Failure> {
    let format = run
        .format
        .map(|format| FormatReader::new(format, run.unicode));
    let mut scratch = native::Scratch::new(run.unicode);
    let suffix;
    let values = if run.prefix == 0 {
        values
    } else {
        for _ in 0..run.prefix {
            rows.missing();
        }
        suffix = values.slice(run.prefix as i64, values.len() - run.prefix);
        &suffix
    };
    read_strings(values, |index, value| {
        let row = index + run.prefix;
        let Some(value) = value.filter(|value| !missing(value)) else {
            rows.missing();
            return Ok(());
        };
        let mut read = || -> Result<(i128, usize, Unit), Failure> {
            if let Some(format) = &format {
                let parsed = format
                    .read(&run.rules, value, scratch.codepoints())
                    .map_err(format_error)?;
                let zone = match parsed.zone {
                    FormattedZone::Naive => 0,
                    FormattedZone::Offset(offset) => rows.offset(offset)?,
                    FormattedZone::Region(value) => region(rows, &value)?,
                };
                Ok((
                    fields_nanos(parsed.fields, parsed.tail)?,
                    zone,
                    if parsed.tail == 0 {
                        Unit::Microsecond
                    } else {
                        Unit::Nanosecond
                    },
                ))
            } else {
                let parsed = native::parse_inner::<P, &NativeRules>(
                    value,
                    &mut scratch,
                    &mut run.rules,
                    run.prepared,
                )
                .map_err(parse_error)?;
                let zone = if let Some(value) = parsed.region {
                    region(rows, &value)?
                } else if parsed.fields.is_tzoffset_set() {
                    rows.offset(parsed.fields.timezone_microseconds())?
                } else {
                    0
                };
                let (nanos, unit) =
                    rstimes_core::civil::text_coordinates(parsed.completed, &parsed.fields)
                        .map_err(|message| Failure::new(Kind::Capacity, message))?;
                Ok((nanos, zone, unit))
            }
        };
        let (nanos, zone, unit) = read().map_err(|mut failure| {
            let preview = rstimes_core::error::native_text_preview(value, '"');
            failure.message = format!("row {row}, input {preview}: {}", failure.message).into();
            failure.at(row)
        })?;
        if run.expression && run.target.is_none() && zone != 0 {
            return Err(Failure::new(Kind::Value,"timezone-aware text requires an explicit output tz; pass tz='UTC' or another supported common target").at(row));
        }
        rows.push(nanos, zone, false, unit);
        Ok(())
    })
}
/// Run the prepared operation on native Series without Python objects.
pub fn execute(source: &Series, run: Run<'_>) -> Result<Series, Failure> {
    run.policy.check_len(source.len())?;
    if run.format.is_none() && source.dtype() != &DataType::String {
        return super::input::column(
            source,
            super::input::NativeOptions {
                requested: run.requested,
                target: run.target,
                policy: run.policy,
                copy: false,
                round_ok: false,
            },
        );
    }
    if run.expression && run.requested.is_none() {
        return Err(Failure::new(
            Kind::Value,
            "String Expr requires an explicit unit (ms/us/ns)",
        ));
    }
    if source.dtype() == &DataType::Null {
        let unit = run.requested.unwrap_or(Unit::Microsecond);
        let zone = TimeZone::opt_try_new(run.target.map(Zone::key))
            .map_err(|error| Failure::new(Kind::Value, error.to_string()))?;
        return Ok(Series::full_null(
            source.name().clone(),
            source.len(),
            &DataType::Datetime(super::input::resolution(unit), zone),
        ));
    }
    if run.strict {
        parse_rows::<Nano<Strict>>(source, run)
    } else {
        parse_rows::<Nano<Lenient>>(source, run)
    }
}

/// Evaluate the parse expression on native Series.
pub fn pldt_parse(
    inputs: &[Series],
    mut kwargs: Options,
    unicode: UnicodeVersion,
) -> PolarsResult<Series> {
    let entry = kwargs.entry();
    polars_ensure!(kwargs.version==crate::wire::VERSION && !inputs.is_empty()&&inputs.len()<=2,InvalidOperation:"{}: invalid prepared inputs/version",entry);
    if let Some([_, month, _]) = kwargs.prepared.options.default {
        polars_ensure!((1..=12).contains(&month), ComputeError:
            "{}: options.default month must be in 1..=12, got {}", entry, month);
    }
    let format = kwargs.decode_format(unicode)?;
    let rules = match kwargs.prepared.rules.take() {
        Some(data) => NativeRules::from_data(data)
            .map_err(|error| polars_err!(ComputeError:"{}: {}",entry,error))?,
        None => NativeRules::library(),
    };
    let target = kwargs
        .target
        .map(Zone::from_data)
        .transpose()
        .map_err(|message| polars_err!(ComputeError:"{}: {}",entry,message))?;
    let policy = match inputs.get(1) {
        Some(mask) => kwargs
            .policy
            .with_expression_mask(mask, kwargs.mask_scalar)
            .map_err(|error| polars_err!(ComputeError:"{}: {}",entry,error))?,
        None => kwargs.policy,
    };
    execute(
        &inputs[0],
        Run {
            unicode,
            prepared: kwargs.prepared.options,
            rules: &rules,
            strict: kwargs.prepared.strict,
            format: format.as_ref(),
            requested: kwargs.unit.map(Resolution::epoch),
            target: target.as_ref(),
            policy: &policy,
            expression: true,
            prefix: 0,
        },
    )
    .map_err(|error| error.polars(entry))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn options(bytes: &[u8]) -> Options {
        let mut options: Options = serde_json::from_value(json!({
            "version": 1,
            "unit": "us",
            "prepared": {
                "options": {"default": null, "yearfirst": null, "dayfirst": null, "isoformat": false},
                "strict": false, "rules": null
            }
        })).unwrap();
        options.format = Some(FormatBytes(bytes.to_vec()));
        options
    }

    #[test]
    fn plugin_rejects_invalid_default_month_before_reading_rows() {
        let source = Series::new("stamp".into(), ["12:34"]);
        for month in [0, 13] {
            let mut kwargs = options(&[]);
            kwargs.format = None;
            kwargs.prepared.options.default = Some([2024, month, 1]);
            let error = pldt_parse(std::slice::from_ref(&source), kwargs, UnicodeVersion::V17_0)
                .unwrap_err();
            assert!(error.to_string().contains("options.default month"));
        }
    }

    fn program(label: &str) -> Vec<u8> {
        Format::compile(
            label.chars().map(u32::from).collect(),
            None,
            UnicodeVersion::V17_0,
        )
        .unwrap()
        .encode()
        .unwrap()
    }

    fn check_stages(source: &Series, bytes: &[u8], version: u8, expected: Option<&str>) {
        let unicode = UnicodeVersion::V17_0;
        let make = || Options {
            version,
            ..options(bytes)
        };
        let schema = output_field(&[source.field().into_owned()], make(), unicode);
        let result = pldt_parse(std::slice::from_ref(source), make(), unicode);
        if let Some(expected) = expected {
            for message in [
                schema.unwrap_err().to_string(),
                result.unwrap_err().to_string(),
            ] {
                assert!(message.contains(expected), "{message}");
                assert!(!message.contains('\0'));
            }
        } else {
            let output = result.unwrap();
            assert_eq!(schema.unwrap().dtype(), output.dtype());
            assert_eq!(output.len(), source.len());
            assert_eq!(output.null_count(), source.null_count());
        }
    }

    #[test]
    fn locale_word_width_is_checked_before_rows_in_both_stages() {
        use std::collections::HashMap;

        let templates = HashMap::from([("x".to_owned(), "%b %Y".to_owned())]);
        let mut plan = Format::compile(
            "%x".chars().map(u32::from).collect(),
            Some(&templates),
            UnicodeVersion::V17_0,
        )
        .unwrap();
        plan.set_system_words(HashMap::from([(
            'b',
            vec![
                ("İ".to_owned(), 3),
                ("i\u{307}".to_owned(), 4),
                ("Feb".to_owned(), 2),
                ("Jan".to_owned(), 1),
            ],
        )]));
        let valid = plan.encode().unwrap();
        // The last word ends with its original width and month number.
        let offset = valid.len() - 8;
        assert_eq!(&valid[offset..offset + 4], &3_u32.to_le_bytes());
        for values in [
            &[][..],
            &[None, None],
            &[Some("Jan 2024")],
            &[Some("Feb 2024")],
            &[Some("İ 2024"), Some("i\u{307} 2024")],
        ] {
            let source = Series::new("text".into(), values);
            for width in [0_u32, 1, 2, 4] {
                let mut bad = valid.clone();
                bad[offset..offset + 4].copy_from_slice(&width.to_le_bytes());
                check_stages(&source, &bad, 1, Some("invalid prepared format"));
            }
            check_stages(&source, &valid, 1, None);
        }
    }

    #[test]
    fn locale_word_domains_are_checked_before_rows_in_both_stages() {
        use std::collections::HashMap;

        let templates = HashMap::from([("r".to_owned(), "%I %p".to_owned())]);
        let mut plan = Format::compile(
            "%r".chars().map(u32::from).collect(),
            Some(&templates),
            UnicodeVersion::V17_0,
        )
        .unwrap();
        plan.set_system_words(HashMap::from([('p', vec![("PM".into(), 1)])]));
        let valid = plan.encode().unwrap();
        // One group with one two-codepoint word ends in width and value.
        let key = valid.len() - 28;
        let value = valid.len() - 4;
        assert_eq!(&valid[key..key + 4], &u32::from('p').to_le_bytes());
        for values in [&[][..], &[None, None], &[Some("11 PM")]] {
            let source = Series::new("text".into(), values);
            for (code, number) in [
                ('p', 2_i32),
                ('p', -1),
                ('b', 0),
                ('B', 13),
                ('a', -1),
                ('A', 7),
                ('x', 1),
                ('Z', 1),
            ] {
                let mut bad = valid.clone();
                bad[key..key + 4].copy_from_slice(&u32::from(code).to_le_bytes());
                bad[value..].copy_from_slice(&number.to_le_bytes());
                check_stages(&source, &bad, 1, Some("invalid prepared format"));
            }
            check_stages(&source, &valid, 1, None);
        }
    }

    #[test]
    fn malformed_format_is_rejected_at_schema_and_execution_for_empty_and_matching_columns() {
        let valid = program("%Y-%m-%d");
        // Final seven-byte field precedes the empty vocabulary count.
        let field = valid.len() - 11;
        for values in [&[][..], &["2024-01-02"][..]] {
            let source = Series::new("text".into(), values);
            let reject =
                |bytes: &[u8]| check_stages(&source, bytes, 1, Some("invalid prepared format"));
            for end in 0..valid.len() {
                reject(&valid[..end]);
            }
            reject(br#"{"steps":[]}"#);
            reject(&[valid.as_slice(), &[0]].concat());
            for (offset, value) in [
                (0, 0),
                (4, 2),
                (5, 2),
                (field, 255),
                (field + 1, b'?'),
                (field + 1, b'h'),
                (field + 1, b'Y'),
                (field + 2, 2),
                (field + 3, 1),
            ] {
                let mut bad = valid.clone();
                bad[offset] = value;
                reject(&bad);
            }
            let mut nul = valid.clone();
            nul[field + 1] = 0;
            check_stages(
                &source,
                &nul,
                1,
                Some(r"invalid prepared format: unsupported strptime directive %\0"),
            );
            check_stages(&source, &valid, 2, Some("version"));
            check_stages(&source, &valid, 1, None);
        }
    }
}
