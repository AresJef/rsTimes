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
}

/// Peel only complete trailing registered region names, preserving the shared
/// numeric-offset and strict conflict rules. No Python error is allocated here.
fn suffix<T: CharacterRead, R: Recognition>(
    input: &mut T,
    rules: &R,
    ignore: bool,
    strict: bool,
) -> ParseResult<Option<R::Region>> {
    let mut end = input.len();
    let mut selected = None;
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
        if !region_form && !rules.has_regions() {
            break;
        }
        let owned;
        let name = if key_end - first <= buffer.len() {
            let name = &mut buffer[..key_end - first];
            for (offset, slot) in name.iter_mut().enumerate() {
                *slot = input.get(first + offset);
            }
            &*name
        } else {
            owned = input.range(first, key_end);
            &owned
        };
        // The entire key, including slashes and underscores, is one candidate.
        let registered = if rules.may_match_region(name) {
            rules.region(name)
        } else {
            None
        };
        if registered.is_none() && !region_form {
            break;
        }
        if !ignore {
            let zone = registered.ok_or_else(|| ParseError::UnknownRegion(name.to_vec()))?;
            if let Some(previous) = &selected {
                if strict && R::region_key(previous) != R::region_key(&zone) {
                    return Err(ParseError::ConflictingRegions(
                        R::region_key(&zone).into(),
                        R::region_key(previous).into(),
                    ));
                }
            } else {
                selected = Some(zone);
            }
        }
        end = first - usize::from(bracket);
    }
    input.truncate(end);
    Ok(selected)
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
        return Ok(Some(Parsed { fields, region }));
    }
    if start != input.len() {
        region = scan_tail(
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
    Ok(resolved.then_some(Parsed { fields, region }))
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
) -> ParseResult<Option<R::Region>> {
    let mut region = None;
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
    let configured = rules.has_regions();
    if !configured {
        text::tokenize_into(input, start, tokens);
    }
    if configured || tokens.region_candidate {
        let original_end = input.len();
        region = suffix(input, rules, ignoretz, fields.strict())?;
        if configured || input.len() != original_end {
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

    Ok(region)
}
