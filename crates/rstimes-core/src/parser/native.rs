//! Python-free text parsing entry used by native column and expression adapters.
use super::fields::{Fields, ParseError, ParseResult, Policy};
use super::rules::{NativeRegion, NativeRules};
use super::text::{UnicodeVersion, Utf8View};
use super::{completion, core};
use std::sync::Arc;

/// One native invocation/worker owns its reusable character and token storage.
/// Neither vector retains an input borrow or any Python object between rows.
#[derive(Default)]
pub struct Scratch {
    unicode: UnicodeVersion,
    pub(super) points: Vec<u32>,
    pub(super) tokens: super::text::Tokens,
}
impl Scratch {
    /// Allocate an empty arena with the host's Unicode classification.
    pub fn new(unicode: UnicodeVersion) -> Self {
        Self {
            unicode,
            ..Self::default()
        }
    }

    /// Borrow the reusable token arena for an immediate host call.
    pub fn tokens(&mut self) -> &mut super::text::Tokens {
        &mut self.tokens
    }

    /// Share the character arena with adjacent native format/key recognition.
    pub fn codepoints(&mut self) -> &mut Vec<u32> {
        &mut self.points
    }
}

/// Prepared scalar options. Default has already been independently resolved;
/// no Python source or callable is retained in this native context.
#[derive(Clone, Copy, Debug, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Options {
    /// Independently resolved fallback date.
    #[serde(serialize_with = "serialize_default")]
    pub default: Option<[i32; 3]>,
    /// Per-call year-first override.
    pub yearfirst: Option<bool>,
    /// Per-call day-first override.
    pub dayfirst: Option<bool>,
    /// Whether the ISO fast path is enabled.
    pub isoformat: bool,
}

fn serialize_default<S: serde::Serializer>(
    value: &Option<[i32; 3]>,
    serializer: S,
) -> Result<S::Ok, S::Error> {
    serde::Serialize::serialize(&value.as_ref().map(|date| date.as_slice()), serializer)
}

/// Native parse output with recognized and completed fields.
pub struct Parsed<P: Policy, R = Arc<NativeRegion>> {
    /// Recognized fields with source precision.
    pub fields: Fields<P>,
    /// Optional regional metadata returned by the active recognizer.
    pub region: Option<R>,
    /// The selected key lies entirely within the original input preview.
    pub region_visible: bool,
    /// Completed calendar and clock fields through microsecond precision.
    pub completed: [i32; 7],
}

/// Parse one valid UTF8 row through the exact same scanner and completion as
/// scalar Python strings. Native errors remain native until the caller's exit.
pub fn parse<P: Policy>(
    input: &str,
    scratch: &mut Scratch,
    rules: &mut NativeRules,
    options: Options,
) -> ParseResult<Parsed<P>> {
    parse_inner::<P, _>(input, scratch, rules, options)
}

/// Run UTF-8 recognition with a host-provided region type.
pub fn parse_inner<P: Policy, R: core::Recognition>(
    input: &str,
    scratch: &mut Scratch,
    rules: &mut R,
    options: Options,
) -> ParseResult<Parsed<P, R::Region>> {
    let mut view = Utf8View::new(input, &mut scratch.points, scratch.unicode);
    let parsed = core::read::<P, _, _>(
        &mut view,
        rules,
        options.default,
        options.yearfirst,
        options.dayfirst,
        false,
        options.isoformat,
        Some(&mut scratch.tokens),
    )?
    .ok_or_else(|| {
        ParseError::Value(
            "no date/time fields could be read; provide a recognizable date or time".into(),
        )
    })?;
    let completed = completion::complete(&parsed.fields, options.default)?;
    Ok(Parsed {
        fields: parsed.fields,
        region: parsed.region,
        region_visible: parsed.region_visible,
        completed,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::parser::fields::{Lenient, Nano, Precision, Strict};

    const OPTIONS: Options = Options {
        default: None,
        yearfirst: None,
        dayfirst: None,
        isoformat: true,
    };

    #[test]
    fn plugin_structures_reject_unknown_fields() {
        use crate::parser::rules::{NativeRegion, NativeRulesData};
        use serde::de::{
            DeserializeOwned,
            value::{Error, MapDeserializer},
        };
        fn reject<T: DeserializeOwned>() {
            let input = MapDeserializer::<_, Error>::new([("unexpected", 0_u8)].into_iter());
            let error = T::deserialize(input).err().expect("unknown field accepted");
            assert!(error.to_string().contains("unknown field `unexpected`"));
        }
        reject::<Options>();
        reject::<NativeRegion>();
        reject::<NativeRulesData>();
    }

    #[test]
    fn unknown_region_uses_absolute_positions() {
        let mut rules = NativeRules::library();
        for first in [11, 92, 96, 101] {
            let key = "Foo/SECRET";
            let input = format!("2024-01-01{}{key}", " ".repeat(first - 10));
            let Err(error) = parse::<Lenient>(&input, &mut Scratch::default(), &mut rules, OPTIONS)
            else {
                panic!("expected an unknown region");
            };
            let message = error.to_string();
            assert_eq!(message.contains("SECRET"), first == 11);
            assert_eq!(message.contains("... (length 10)"), first != 11);
            assert!(message.contains("cfg.add_tzone()"));
        }
    }

    #[test]
    fn unknown_region_retains_only_a_bounded_prefix() {
        let input = format!("2024-01-01 Asia/{}", "x".repeat(1 << 20));
        let mut rules = NativeRules::library();
        let mut scratch = Scratch::default();
        let Err(ParseError::UnknownRegion { prefix, length }) =
            parse::<Lenient>(&input, &mut scratch, &mut rules, OPTIONS)
        else {
            panic!("expected an unknown region");
        };
        assert_eq!(length, (1 << 20) + 5);
        assert_eq!(prefix.len(), 96 - 11);
        assert_eq!(prefix[0], u32::from('A'));
        assert!(scratch.tokens.is_empty());

        let mut data = rules.data();
        let key = format!("Asia/{}", "y".repeat(256));
        data.regions.push((
            key.chars().map(u32::from).collect(),
            NativeRegion {
                key: key.clone(),
                available: false,
                fixed_offset_us: None,
            },
        ));
        let mut configured = NativeRules::from_data(data).unwrap();
        assert!(
            matches!(parse::<Lenient>(&input, &mut scratch, &mut configured, OPTIONS),
            Err(ParseError::UnknownRegion { length, .. }) if length == (1 << 20) + 5)
        );
        let registered = format!("2024-01-01 {key}");
        let parsed = parse::<Lenient>(&registered, &mut scratch, &mut configured, OPTIONS).unwrap();
        assert_eq!(parsed.region.unwrap().key, key);
    }

    #[test]
    fn utf8_shared_grammar_preserves_full_ns_and_library_vocabulary_without_python() {
        fn assert_send_sync<T: Send + Sync>() {}
        assert_send_sync::<NativeRules>();
        let mut rules = NativeRules::library();
        let mut scratch = Scratch::default();
        for (input, want, tail) in [
            (
                "2024-01-02 12:34:56.123456789",
                [2024, 1, 2, 12, 34, 56, 123456],
                789,
            ),
            ("14 February 2024", [2024, 2, 14, 0, 0, 0, 0], 0),
            ("14 février 2024", [2024, 2, 14, 0, 0, 0, 0], 0),
            ("14 haziran 2024", [2024, 6, 14, 0, 0, 0, 0], 0),
            ("0000-01-01", [0, 1, 1, 0, 0, 0, 0], 0),
        ] {
            let result = parse::<Nano<Lenient>>(input, &mut scratch, &mut rules, OPTIONS).unwrap();
            assert_eq!(result.completed, want, "{input}");
            assert_eq!(result.fields.fraction.tail(), tail);
            assert!(result.region.is_none());
        }
    }

    #[test]
    fn utf8_shared_grammar_keeps_iso_fallback_strict_and_default_roles() {
        let mut rules = NativeRules::library();
        let mut scratch = Scratch::default();
        let options = Options {
            default: Some([2024, 1, 31]),
            ..OPTIONS
        };
        assert_eq!(
            parse::<Lenient>("February", &mut scratch, &mut rules, options)
                .unwrap()
                .completed,
            [2024, 2, 29, 0, 0, 0, 0]
        );
        assert!(matches!(
            parse::<Strict>("2024-02-30", &mut scratch, &mut rules, OPTIONS),
            Err(ParseError::Value(_))
        ));
        assert!(matches!(
            parse::<Lenient>(
                "2024-01-01 Asia/Shanghai",
                &mut scratch,
                &mut rules,
                OPTIONS
            ),
            Err(ParseError::UnknownRegion { .. })
        ));
        let generic = Options {
            isoformat: false,
            ..OPTIONS
        };
        assert_eq!(
            parse::<Lenient>("0000-01-01", &mut scratch, &mut rules, generic)
                .unwrap()
                .completed[0],
            0
        );
    }
    #[test]
    fn shared_grammar_success_and_failure_run_on_an_unattached_native_thread() {
        std::thread::spawn(|| {
            let mut rules = NativeRules::library();
            let mut scratch = Scratch::default();
            let result = parse::<Nano<Lenient>>(
                "14 février 2024 12:34:56.123456789",
                &mut scratch,
                &mut rules,
                OPTIONS,
            )
            .unwrap();
            assert_eq!(result.completed, [2024, 2, 14, 12, 34, 56, 123456]);
            assert_eq!(result.fields.fraction.tail(), 789);
            assert!(parse::<Strict>("2024-02-30", &mut scratch, &mut rules, OPTIONS).is_err());
        })
        .join()
        .unwrap();
    }

    #[test]
    fn compact_rule_data_preserves_defaults_overrides_empty_tables_and_version_without_python() {
        std::thread::spawn(|| {
            let library = NativeRules::library().data();
            assert_eq!(library.version, 2);
            assert!(library.tables.iter().all(Option::is_none));
            let mut scratch = Scratch::default();
            let mut data = library.clone();
            data.flags = (false, true);
            let mut rules = NativeRules::from_data(data).unwrap();
            assert_eq!(
                parse::<Nano<Lenient>>("01/02/2024", &mut scratch, &mut rules, OPTIONS)
                    .unwrap()
                    .completed,
                [2024, 2, 1, 0, 0, 0, 0]
            );
            assert!(rules.data().tables.iter().all(Option::is_none));

            let mut custom = library.clone();
            custom.tables[4] = Some(vec![("Harvest".chars().map(u32::from).collect(), 10)]);
            let mut rules = NativeRules::from_data(custom).unwrap();
            assert_eq!(
                parse::<Nano<Lenient>>("14 Harvest 2024", &mut scratch, &mut rules, OPTIONS)
                    .unwrap()
                    .completed,
                [2024, 10, 14, 0, 0, 0, 0]
            );
            let mut empty = library.clone();
            empty.tables[4] = Some(Vec::new());
            let mut rules = NativeRules::from_data(empty).unwrap();
            assert!(rules.data().tables[4].as_ref().unwrap().is_empty());
            assert!(
                parse::<Nano<Lenient>>("14 Jan 2024", &mut scratch, &mut rules, OPTIONS).is_err()
            );

            let mut unknown = library;
            unknown.version = 77;
            assert!(matches!(
                NativeRules::from_data(unknown),
                Err(ParseError::Value(_))
            ));
        })
        .join()
        .unwrap();
    }

    #[test]
    fn reused_lexical_storage_drops_previous_tokens_regions_and_failed_row_state() {
        let mut data = NativeRules::library().data();
        data.regions.push((
            "UTC".chars().map(u32::from).collect(),
            NativeRegion {
                key: "UTC".into(),
                available: true,
                fixed_offset_us: Some(0),
            },
        ));
        let mut rules = NativeRules::from_data(data).unwrap();
        let mut scratch = Scratch::default();
        let long = format!("14 février 2024{}UTC", " ".repeat(4096));
        for (text, date, region) in [
            (long.as_str(), [2024, 2, 14], Some("UTC")),
            ("2024-01-02T12:34:56.123456789", [2024, 1, 2], None),
            ("7 May 2024", [2024, 5, 7], None),
            ("14 January 2024 [UTC]", [2024, 1, 14], Some("UTC")),
            ("15 March 2024", [2024, 3, 15], None),
        ] {
            let result = parse::<Nano<Lenient>>(text, &mut scratch, &mut rules, OPTIONS).unwrap();
            assert_eq!(result.completed[..3], date, "{text}");
            assert_eq!(result.region.as_ref().map(|zone| zone.key.as_str()), region);
        }
        assert!(parse::<Nano<Strict>>("2024-02-30", &mut scratch, &mut rules, OPTIONS).is_err());
        assert!(
            parse::<Nano<Lenient>>(
                "2024-01-02 [Missing/Zone]",
                &mut scratch,
                &mut rules,
                OPTIONS
            )
            .is_err()
        );
        let result =
            parse::<Nano<Lenient>>("15 March 2024", &mut scratch, &mut rules, OPTIONS).unwrap();
        assert_eq!(result.completed, [2024, 3, 15, 0, 0, 0, 0]);
        assert!(result.region.is_none());
    }
}
