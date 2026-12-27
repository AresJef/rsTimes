//! One native grammar orchestration for borrowed Python and worker UTF8 views.
use super::fields::{Fields, ParseError, ParseResult, Policy, RuleLookup};
use super::text::{self, CharacterRead};
use super::{resolve, scan};

/// Recognition owns or borrows native tables. The associated region type lets
/// Python retain its existing object while workers carry only native metadata.
pub trait Recognition: RuleLookup {
    /// Region metadata supplied by the recognizer.
    type Region: Clone;
    /// Return the year-first and day-first preferences.
    fn flags(&self) -> (bool, bool);
    /// Report whether a regional token lookup can succeed.
    fn has_regions(&self) -> bool;
    /// Check the shape of a long candidate before materializing its code points.
    fn may_match_region_shape(&self, _length: usize, _first: u32) -> bool {
        self.has_regions()
    }
    /// Reject only complete keys that cannot be registered.
    fn may_match_region(&self, _token: &[u32]) -> bool {
        true
    }
    /// Look up an exact registered region token.
    fn region(&self, token: &[u32]) -> Option<Self::Region>;
    /// Borrow the canonical key of a registered region.
    fn region_key(region: &Self::Region) -> &str;
}

/// Core recognition result with typed fields and optional region metadata.
pub struct Parsed<P: Policy, R> {
    /// Recognized fields before date completion.
    pub fields: Fields<P>,
    /// Recognized named region, if present.
    pub region: Option<R>,
    /// The selected key lies entirely within the original input preview.
    pub region_visible: bool,
}

/// Peel only complete trailing registered region names, preserving the shared
/// numeric-offset and strict conflict rules. No Python error is allocated here.
fn suffix<T: CharacterRead, R: Recognition>(
    input: &mut T,
    rules: &R,
    ignore: bool,
    strict: bool,
) -> ParseResult<(Option<R::Region>, bool)> {
    let mut end = input.len();
    let mut selected = None;
    let mut region_visible = false;
    let mut buffer = [0u32; 64];
    loop {
        let mut last = end;
        while last > 0 && text::space(input.get(last - 1)) {
            last -= 1;
        }
        if last == 0 {
            break;
        }
        let bracket = input.get(last - 1) == 93;
        let key_end = last - usize::from(bracket);
        let mut first = key_end;
        while first > 0 && !text::space(input.get(first - 1)) && input.get(first - 1) != 91 {
            first -= 1;
        }
        if bracket && (first == 0 || input.get(first - 1) != 91) {
            break;
        }
        if first == key_end {
            break;
        }
        let region_form = bracket
            || (text::ascii_letter(input.get(first))
                && (first..key_end.saturating_sub(1))
                    .any(|i| input.get(i) == 47 && text::ascii_letter(input.get(i + 1))));
        let length = key_end - first;
        let registered = if !rules.has_regions() {
            None
        } else if length <= buffer.len() {
            let name = &mut buffer[..length];
            for (offset, slot) in name.iter_mut().enumerate() {
                *slot = input.get(first + offset);
            }
            if rules.may_match_region(name) {
                rules.region(name)
            } else {
                None
            }
        } else if rules.may_match_region_shape(length, input.get(first)) {
            // Restored keys can exceed the limit for new registrations.
            rules.region(&input.range(first, key_end))
        } else {
            None
        };
        if registered.is_none() && !region_form {
            break;
        }
        if !ignore {
            let zone = registered.ok_or_else(|| ParseError::UnknownRegion {
                prefix: input.range(first, first + length.min(96usize.saturating_sub(first))),
                length,
            })?;
            if let Some(previous) = &selected {
                if strict && R::region_key(previous) != R::region_key(&zone) {
                    // Canonical keys have no source positions. Do not echo either
                    // name if the suffix extends outside the input preview.
                    if input.len() > 96 {
                        return Err(ParseError::Value("conflicting time zones".into()));
                    }
                    return Err(ParseError::ConflictingRegions(
                        R::region_key(&zone).into(),
                        R::region_key(previous).into(),
                    ));
                }
            } else {
                selected = Some(zone);
                region_visible = key_end <= 96;
            }
        }
        end = first - usize::from(bracket);
    }
    input.truncate(end);
    Ok((selected, region_visible))
}

/// Scan, tokenize and resolve once using the caller's static reader and rules.
/// Completion and output capacity are separate, so NoMatch stays distinct from
/// malformed or overflowing fields. Callers control public error construction.
#[inline(always)]
#[expect(
    clippy::too_many_arguments,
    reason = "Shared grammar keeps explicit policy and optional borrowed lexical storage"
)]
pub fn read<P: Policy, T: CharacterRead, R: Recognition>(
    input: &mut T,
    rules: &mut R,
    default: Option<[i32; 3]>,
    yearfirst: Option<bool>,
    dayfirst: Option<bool>,
    ignoretz: bool,
    isoformat: bool,
    scratch: Option<&mut text::Tokens>,
) -> ParseResult<Option<Parsed<P, R::Region>>> {
    let mut fields = Fields::<P>::new();
    let mut region = None;
    let mut region_visible = false;
    // A byte slice has one element per code point. Only specialize the
    // prefix so the tail keeps the original reader and its Unicode tables.
    let start = match input.byte_slice() {
        Some(bytes) => scan::prefix(
            &text::ByteView(bytes, input.unicode()),
            &mut fields,
            ignoretz,
            isoformat,
        )?,
        None => scan::prefix(input, &mut fields, ignoretz, isoformat)?,
    };
    if start == input.len() && fields.resolved {
        // A complete ISO prefix has already resolved the date. Ordering flags
        // and the two-digit-year reference cannot change these fields.
        return Ok(Some(Parsed {
            fields,
            region,
            region_visible,
        }));
    }
    if start != input.len() {
        (region, region_visible) = scan_tail(
            input,
            rules,
            &mut fields,
            ignoretz,
            start,
            scratch,
            default.map(|date| date[0]),
        )?;
    }
    let (configured_year, configured_day) = if yearfirst.is_none() || dayfirst.is_none() {
        rules.flags()
    } else {
        (true, false)
    };
    let reference = if fields.idx >= 0 && !fields.century_specified && !fields.strict() {
        default.map(|date| date[0])
    } else {
        None
    };
    let resolved = fields.resolved
        || resolve::resolve(
            &mut fields,
            yearfirst.unwrap_or(configured_year),
            dayfirst.unwrap_or(configured_day),
            reference,
        )?;
    Ok(resolved.then_some(Parsed {
        fields,
        region,
        region_visible,
    }))
}

// Keep the inline token pool out of the complete ISO path.
#[inline(never)]
fn scan_tail<P: Policy, T: CharacterRead, R: Recognition>(
    input: &mut T,
    rules: &mut R,
    fields: &mut Fields<P>,
    ignoretz: bool,
    start: usize,
    scratch: Option<&mut text::Tokens>,
    reference_year: Option<i32>,
) -> ParseResult<(Option<R::Region>, bool)> {
    let mut region = None;
    let mut region_visible = false;
    // Complete ISO input needs no lexical storage. Batch callers retain
    // their own arena; scalar fallback owns it only for this branch.
    let mut owned;
    let tokens = match scratch {
        Some(tokens) => tokens,
        None => {
            owned = text::Tokens::default();
            &mut owned
        }
    };
    // Peel long suffixes before tokenization would copy the entire key into the arena.
    let suffix_first = rules.has_regions() || !tokens.fits_inline(input.len() - start);
    if !suffix_first {
        text::tokenize_into(input, start, tokens);
    }
    if suffix_first || tokens.region_candidate {
        let original_end = input.len();
        (region, region_visible) = suffix(input, rules, ignoretz, fields.strict())?;
        if suffix_first || input.len() != original_end {
            text::tokenize_into(input, start, tokens);
        }
    }
    scan::process_tokens(
        tokens,
        fields,
        rules,
        ignoretz || region.is_some(),
        reference_year,
    )?;

    Ok((region, region_visible))
}
