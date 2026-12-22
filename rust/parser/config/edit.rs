//! Token validation, namespace edits and detached display containers.

use super::{Configs, read, write};
use crate::parser::text::UNICODE;
use crate::parser::text::{TextView, ascii_letter, digit, space, tokenize};
use pyo3::ffi;
use pyo3::prelude::*;
#[cfg(Py_GIL_DISABLED)]
use pyo3::sync::MutexExt;
use pyo3::types::{PyDict, PySet, PyString};
use rstimes_core::parser::rules::{Namespace, Owner, Token, defaults};
use rstimes_core::parser::text_utf8::{CodepointSlice, Tokens, tokenize_into};
use std::collections::HashMap;

pub(super) fn encode(s: &Bound<'_, PyAny>) -> PyResult<Token> {
    let s = s.cast::<PyString>()?;
    let view = TextView::new(s);
    Ok(view.range(0, view.len()))
}
pub(super) fn validate_token_type(token: &Bound<'_, PyAny>) -> PyResult<()> {
    if !token.is_instance_of::<PyString>() {
        return Err(crate::error_context::type_error(format!(
            "Argument 'token' has incorrect type (expected str, got {})",
            crate::error_context::preview(token)?
        )));
    }
    Ok(())
}
fn variants(py: Python<'_>, key: &Token) -> PyResult<[Token; 3]> {
    if key.iter().all(|c| *c < 128) {
        let lower = key.clone();
        let upper = key
            .iter()
            .map(|c| if (97..=122).contains(c) { *c - 32 } else { *c })
            .collect();
        let mut cased = false;
        let title = key
            .iter()
            .map(|c| {
                let letter = (65..=90).contains(c) || (97..=122).contains(c);
                let out = if letter && !cased {
                    if (97..=122).contains(c) { *c - 32 } else { *c }
                } else if letter {
                    if (65..=90).contains(c) { *c + 32 } else { *c }
                } else {
                    *c
                };
                cased = letter;
                out
            })
            .collect();
        return Ok([lower, upper, title]);
    }
    let low = decode(py, key)?;
    Ok([
        key.clone(),
        encode(
            &low.call_method0("upper")
                .map_err(crate::error_context::external)?,
        )?,
        encode(
            &low.call_method0("title")
                .map_err(crate::error_context::external)?,
        )?,
    ])
}

/// Reject aliases that the existing lexer cannot consume as this rule.
/// This runs only when editing or restoring configuration, never while parsing.
fn validate_recognized_form(
    py: Python<'_>,
    namespace: usize,
    variant: &[u32],
    scratch: &mut Option<Tokens>,
    value: i32,
) -> PyResult<()> {
    if namespace == 0 && variant.len() == 1 && space(variant[0]) {
        return Ok(());
    }
    let view = CodepointSlice(variant, UNICODE);
    let tokens = match scratch {
        Some(tokens) => {
            tokenize_into(&view, 0, tokens);
            tokens
        }
        None => scratch.insert(tokenize(&view, 0)),
    };
    let one_token = tokens.len() == 1 && tokens.get(0) == Some(variant);
    let usable = one_token
        && variant.first().is_some_and(|&ch| !digit(ch) && !space(ch))
        && (namespace != 3 || variant.iter().all(|&ch| ascii_letter(ch)));
    if usable && variant == [58] && ((namespace == 6 && value != 0) || namespace == 7) {
        return Err(crate::error_context::domain(
            py,
            "ConfigError",
            format!(
                "Token ':' is an hour separator and cannot be a {} alias with value {}; choose another word",
                NAMES[namespace], value,
            ),
        ));
    }
    if usable {
        return Ok(());
    }
    Err(crate::error_context::domain(
        py,
        "ConfigError",
        format!(
            "Token {} for {} cannot be read as one {} alias; use a single word{}",
            crate::error_context::preview(decode(py, variant)?.as_any())?,
            NAMES[namespace],
            NAMES[namespace],
            if namespace == 3 {
                " containing ASCII letters"
            } else {
                " without numeric or split punctuation parts"
            },
        ),
    ))
}
fn copy_display<'py>(
    py: Python<'py>,
    value: &Bound<'py, PyAny>,
    i: usize,
) -> PyResult<Bound<'py, PyAny>> {
    if i < 3 {
        // SAFETY: value is a live set; PySet_New returns an owned independent copy.
        unsafe { Bound::from_owned_ptr_or_err(py, ffi::PySet_New(value.as_ptr())) }
    } else {
        Ok(value.cast::<PyDict>()?.copy()?.into_any())
    }
}

fn decode<'py>(py: Python<'py>, s: &[u32]) -> PyResult<Bound<'py, PyString>> {
    crate::parser::text::unicode(py, s)
}
pub(super) const NAMES: [&str; 8] = [
    "jump", "pertain", "utc", "tzoffset", "month", "weekday", "hms", "ampm",
];
/// Label a configuration edit while preserving its useful domain category.
pub(super) fn edit_error(receiver: &Bound<'_, Configs>, entry: &str, error: PyErr) -> PyErr {
    crate::error_context::argument(receiver.py(), error, entry, "arguments", receiver.as_any())
}
fn ensure_token(i: usize, token: &Bound<'_, PyAny>) -> PyResult<()> {
    if !token.is_instance_of::<PyString>() {
        return Err(crate::error_context::type_error(format!(
            "token for {} must be a str; got {}",
            NAMES[i],
            crate::error_context::preview(token)?
        )));
    }
    Ok(())
}
fn normalize(py: Python<'_>, i: usize, token: &Bound<'_, PyAny>) -> PyResult<Token> {
    let ns = NAMES[i];
    if !token.is_instance_of::<PyString>() {
        return Err(crate::error_context::type_error(format!(
            "Argument 'token' has incorrect type (expected str, got {})",
            crate::error_context::preview(token)?
        )));
    }
    let view = TextView::new(token.cast::<PyString>()?);
    if view.len() == 0 {
        return Err(crate::error_context::domain(
            py,
            "ConfigError",
            format!("Token for 'Configs.{ns}' cannot be an empty string."),
        ));
    }
    if let Some(ascii) = view.as_ascii_str() {
        return Ok(ascii
            .bytes()
            .map(|b| u32::from(b.to_ascii_lowercase()))
            .collect());
    }
    let lower = if token.is_exact_instance_of::<PyString>() {
        token.call_method0("lower")
    } else {
        // The builtin descriptor reads the same immutable Unicode storage;
        // unlike a virtual lower/str call, it also preserves surrogate text.
        token
            .py()
            .get_type::<PyString>()
            .getattr("lower")?
            .call1((token,))
    }
    .map_err(crate::error_context::external)?;
    encode(&lower)
}

pub(super) fn checked_code(value: &Bound<'_, PyAny>) -> PyResult<i32> {
    // Configuration codes reject numeric text even if its subclass offers an index.
    if value.is_instance_of::<PyString>() {
        return Err(crate::error_context::type_error("an integer is required"));
    }
    i32::try_from(crate::numeric::index_i64(value)?)
        .map_err(|_| crate::error_context::overflow("value too large to convert to int"))
}

// Three signed-32-bit components fit safely in a signed-64-bit total.
// Let the configuration range check distinguish invalid values from overflow.
pub(super) fn tz_seconds(hours: i32, minutes: i32, seconds: i32) -> i64 {
    i64::from(hours) * 3600 + i64::from(minutes) * 60 + i64::from(seconds)
}

/// Validate one base entry without rebuilding a partially filled word table.
fn base_entry(
    py: Python<'_>,
    i: usize,
    token: &Bound<'_, PyAny>,
    value: i64,
) -> PyResult<(Token, i32)> {
    let key = normalize(py, i, token)?;
    let (min, max) = match i {
        3 => (-86399, 86399),
        4 => (1, 12),
        5 => (0, 6),
        6 => (0, 2),
        7 => (0, 1),
        _ => (0, 1),
    };
    if value < min || value > max {
        return Err(crate::error_context::domain(
            py,
            "ConfigError",
            format!(
                "{} must be an integer from {min} through {max}, inclusive; got {value}",
                NAMES[i]
            ),
        ));
    }
    Ok((key, value as i32))
}

/// Edit one base word and rebuild its recognized forms once.
pub(super) fn add(
    receiver: &Bound<'_, Configs>,
    i: usize,
    token: &Bound<'_, PyAny>,
    value: i64,
) -> PyResult<bool> {
    let (key, value) = base_entry(receiver.py(), i, token, value)?;
    let mut owner = copy_base(&read(receiver)?.owners[i]);
    owner.put_base(key, value);
    let owner = rebuild_namespace(receiver.py(), i, owner, true)?;
    commit_namespace(receiver, i, owner)?;
    Ok(true)
}

/// Check only the populated prefix during import, or all peers for live edits.
/// Jump may overlap any table. Return native data so no borrow spans Python errors.
fn validate_namespace(
    owners: &[Namespace; 8],
    end: usize,
    i: usize,
    owner: &Owner,
) -> Option<(Token, usize)> {
    if i == 0 {
        return None;
    }
    for key in owner.ext.keys() {
        for (j, other) in owners[..end].iter().enumerate().skip(1) {
            if j != i && other.ext.contains_key(key) {
                return Some((key.clone(), j));
            }
        }
    }
    None
}

fn conflict_error(py: Python<'_>, i: usize, key: Token, j: usize) -> PyResult<()> {
    Err(crate::error_context::domain(
        py,
        "ConfigError",
        format!(
            "recognized token {} for {} conflicts with {}",
            crate::error_context::preview(decode(py, &key)?.as_any())?,
            NAMES[i],
            NAMES[j]
        ),
    ))
}

fn commit_namespace(receiver: &Bound<'_, Configs>, i: usize, owner: Owner) -> PyResult<()> {
    // Conversion callbacks may have edited another namespace on this receiver.
    let conflict = validate_namespace(&read(receiver)?.owners, NAMES.len(), i, &owner);
    if let Some((key, j)) = conflict {
        return conflict_error(receiver.py(), i, key, j);
    }
    set_namespace(receiver, i, owner)
}

fn copy_base(source: &Owner) -> Owner {
    let mut owner = Namespace::default();
    for (key, value) in source.base_entries() {
        owner.put_base(key.clone(), value);
    }
    owner
}

/// Removing a base cannot introduce an invalid spelling.
fn rebuild_namespace(
    py: Python<'_>,
    i: usize,
    mut owner: Owner,
    validate: bool,
) -> PyResult<Owner> {
    let mut ext = HashMap::with_capacity(owner.base.len() * 3);
    let mut scratch = None;
    for (key, value) in owner.base_entries() {
        for variant in variants(py, key)? {
            if validate {
                validate_recognized_form(py, i, &variant, &mut scratch, value)?;
            }
            if ext.get(&variant).is_some_and(|previous| *previous != value) {
                return Err(crate::error_context::domain(
                    py,
                    "ConfigError",
                    format!(
                        "recognized token {} has conflicting values in {}",
                        crate::error_context::preview(decode(py, &variant)?.as_any())?,
                        NAMES[i]
                    ),
                ));
            }
            ext.insert(variant, value);
        }
    }
    owner.ext = ext;
    Ok(owner)
}

pub(super) fn remove(
    receiver: &Bound<'_, Configs>,
    i: usize,
    token: &Bound<'_, PyAny>,
) -> PyResult<bool> {
    let key = normalize(receiver.py(), i, token)?;
    let mut owner = {
        let cfg = read(receiver)?;
        if !cfg.owners[i].base.contains_key(&key) {
            return Ok(false);
        }
        copy_base(&cfg.owners[i])
    };
    owner.remove_base(&key);
    let owner = rebuild_namespace(receiver.py(), i, owner, false)?;
    set_namespace(receiver, i, owner)?;
    Ok(true)
}
pub(super) fn build_display<'py>(
    py: Python<'py>,
    owner: &Owner,
    i: usize,
) -> PyResult<Bound<'py, PyAny>> {
    if i < 3 {
        let out = PySet::empty(py)?;
        for (key, _) in owner.base_entries() {
            out.add(decode(py, key)?)?;
        }
        Ok(out.into_any())
    } else {
        let out = PyDict::new(py);
        for (key, value) in owner.base_entries() {
            out.set_item(decode(py, key)?, value)?;
        }
        Ok(out.into_any())
    }
}

pub(super) fn display<'py>(
    receiver: &Bound<'py, Configs>,
    i: usize,
) -> PyResult<Bound<'py, PyAny>> {
    let py = receiver.py();
    #[cfg(Py_GIL_DISABLED)]
    let (owner, cache) = {
        let cfg = read(receiver)?;
        (cfg.owners[i].clone(), cfg.cache.clone())
    };
    let cached = {
        #[cfg(not(Py_GIL_DISABLED))]
        let cfg = read(receiver)?;
        #[cfg(not(Py_GIL_DISABLED))]
        let owner = &cfg.owners[i];
        #[cfg(Py_GIL_DISABLED)]
        let owner = &owner;
        #[cfg(not(Py_GIL_DISABLED))]
        let slots = &cfg.cache;
        #[cfg(Py_GIL_DISABLED)]
        let slots = cache
            .lock_py_attached(py)
            .unwrap_or_else(|error| error.into_inner());
        slots[i]
            .as_ref()
            .filter(|(o, _)| o.shares_rules(owner))
            .map(|(_, v)| v.clone_ref(py))
    };
    if let Some(cached) = cached {
        return copy_display(py, cached.bind(py), i);
    }
    #[cfg(not(Py_GIL_DISABLED))]
    let owner = read(receiver)?.owners[i].clone();
    let out = build_display(py, &owner, i)?;
    let candidate = Some((owner, out.clone().unbind()));
    #[cfg(not(Py_GIL_DISABLED))]
    let retired = std::mem::replace(
        &mut std::sync::LazyLock::force_mut(&mut write(receiver)?.cache)[i],
        candidate,
    );
    #[cfg(Py_GIL_DISABLED)]
    let retired = {
        let mut slots = cache
            .lock_py_attached(py)
            .unwrap_or_else(|error| error.into_inner());
        std::mem::replace(&mut slots[i], candidate)
    };
    drop(retired);
    copy_display(py, &out, i)
}
// Drop cached Python containers only after releasing the mutable borrow.
fn set_namespace(receiver: &Bound<'_, Configs>, i: usize, owner: Owner) -> PyResult<()> {
    let retired = {
        let mut cfg = write(receiver)?;
        cfg.owners.replace(i, owner);
        #[cfg(not(Py_GIL_DISABLED))]
        let cached = std::sync::LazyLock::get_mut(&mut cfg.cache).and_then(|slots| slots[i].take());
        #[cfg(Py_GIL_DISABLED)]
        let cached = std::sync::LazyLock::get(&cfg.cache).and_then(|cache| {
            cache
                .lock_py_attached(receiver.py())
                .unwrap_or_else(|error| error.into_inner())[i]
                .take()
        });
        cached
    };
    drop(retired);
    Ok(())
}
pub(super) type NamespaceEntries = Vec<(Py<PyAny>, Option<Py<PyAny>>)>;

// Only native reference capture holds this object's critical section. All
// conversion/normalization and business callbacks happen after it returns.
pub(super) fn dict_entries(mapping: &Bound<'_, PyDict>) -> NamespaceEntries {
    pyo3::sync::critical_section::with_critical_section(mapping.as_any(), || {
        mapping
            .iter()
            .map(|(key, value)| (key.unbind(), Some(value.unbind())))
            .collect()
    })
}

pub(super) fn set_entries(input: &Bound<'_, PyAny>) -> PyResult<NamespaceEntries> {
    input
        .try_iter()
        .map_err(crate::error_context::external)?
        .map(|key| {
            key.map_err(crate::error_context::external)
                .map(|key| (key.unbind(), None))
        })
        .collect()
}

pub(super) fn replace(
    receiver: &Bound<'_, Configs>,
    i: usize,
    input: Option<&Bound<'_, PyAny>>,
) -> PyResult<bool> {
    let Some(input) = input.filter(|v| !v.is_none()) else {
        let owner = defaults()[i].clone();
        commit_namespace(receiver, i, owner)?;
        return Ok(true);
    };
    if !(if i < 3 {
        input.is_instance_of::<PySet>()
    } else {
        input.is_instance_of::<PyDict>()
    }) {
        return Err(crate::error_context::type_error(format!(
            "Argument '{}' has incorrect type (expected {}, got {})",
            if i < 3 { "tokens" } else { "mapping" },
            if i < 3 { "set" } else { "dict" },
            crate::error_context::preview(input)?
        )));
    }
    // Retain all inputs before conversions can call Python or mutate the source.
    let entries = if i < 3 {
        set_entries(input)?
    } else {
        dict_entries(input.cast::<PyDict>()?)
    };
    let owner = build_namespace(receiver.py(), i, entries)?;
    commit_namespace(receiver, i, owner)?;
    Ok(true)
}

/// Import in order so an earlier conflict still precedes later Python callbacks.
/// Each new table is checked only against the prefix already built.
pub(super) fn import_namespace(
    py: Python<'_>,
    owners: &mut super::RuleOwners,
    i: usize,
    entries: NamespaceEntries,
) -> PyResult<()> {
    let owner = build_namespace(py, i, entries)?;
    if let Some((key, j)) = validate_namespace(owners, i, i, &owner) {
        return conflict_error(py, i, key, j);
    }
    owners.replace(i, owner);
    Ok(())
}

fn build_namespace(py: Python<'_>, i: usize, entries: NamespaceEntries) -> PyResult<Owner> {
    let mut owner = Namespace::default();
    for (token, value) in entries {
        let token = token.bind(py);
        ensure_token(i, token)?;
        let number = match value {
            Some(value) => i64::from(checked_code(value.bind(py))?),
            None => 1,
        };
        let (key, number) = base_entry(py, i, token, number)?;
        owner.put_base(key, number);
    }
    rebuild_namespace(py, i, owner, true)
}
