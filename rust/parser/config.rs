//! Native parser rules with independent Python configuration snapshots.
use super::fields::{ParseResult, Rule, RuleLookup};
use super::text::{TextView, ascii_letter, digit, space, tokenize};
use super::zones::{self, RegisteredZone, ZoneMap};

use pyo3::ffi;
use pyo3::prelude::*;
#[cfg(Py_GIL_DISABLED)]
use pyo3::sync::MutexExt;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyBool, PyDict, PyInt, PySet, PyString, PyTuple};
use rstimes_core::parser::rules::{
    FormattedRules, Namespace, Owner, Token, default_lookup, defaults, longest_region,
    longest_word, namespace_value, rule_namespace,
};
pub(crate) use rstimes_core::parser::rules::{NativeRegion, NativeRules, default_calendar_name};
use std::sync::Arc;
#[cfg(Py_GIL_DISABLED)]
use std::sync::{
    Mutex,
    atomic::{AtomicPtr, Ordering},
};
const ORDER_HINTS: [&str; 4] = ["M/D/Y", "D/M/Y", "Y/M/D", "Y/D/M"];
static ORDER_HINT_STRINGS: [PyOnceLock<Py<PyString>>; 4] = [const { PyOnceLock::new() }; 4];
/// Rust-only shared view of all recognition namespaces.
#[derive(Clone)]
pub(crate) struct NativeView<'a> {
    owners: &'a [Owner; 8],
    zones: &'a ZoneMap,
    flags: (bool, bool),
}

impl super::core::Recognition for NativeView<'_> {
    type Region = Arc<RegisteredZone>;
    fn flags(&self) -> (bool, bool) {
        self.flags
    }
    fn has_regions(&self) -> bool {
        !self.zones.is_empty()
    }
    fn region(&self, token: &[u32]) -> Option<Self::Region> {
        self.zones.get(token).cloned()
    }
    fn region_key(region: &Self::Region) -> &str {
        &region.key
    }
}

/// One formatted call's immutable rules. Defaults borrow process-owned tables;
/// explicit Configs retain their own snapshot so later edits detach normally.
pub(crate) struct FormatRules {
    owners: Option<[Owner; 8]>,
    zones: Option<Arc<ZoneMap>>,
    flags: (bool, bool),
}

fn empty_formatted_zones() -> &'static Arc<ZoneMap> {
    static EMPTY: std::sync::OnceLock<Arc<ZoneMap>> = std::sync::OnceLock::new();
    EMPTY.get_or_init(|| Arc::new(ZoneMap::new()))
}

impl FormatRules {
    #[inline]
    fn owners(&self) -> &[Owner; 8] {
        self.owners.as_ref().unwrap_or_else(|| defaults())
    }

    #[inline]
    fn zones(&self) -> &Arc<ZoneMap> {
        self.zones
            .as_ref()
            .unwrap_or_else(|| empty_formatted_zones())
    }

    /// Reuse the original native-view contract without cloning default owners.
    pub(crate) fn native_view(&self) -> NativeView<'_> {
        NativeView {
            owners: self.owners(),
            zones: self.zones(),
            flags: self.flags,
        }
    }

    /// Validate Configs as before; only the immutable default path is borrowed.
    pub(crate) fn prepare(value: Option<&Bound<'_, PyAny>>) -> PyResult<Self> {
        if let Some(value) = value.filter(|v| !v.is_none()) {
            let cfg = read(value.cast::<Configs>().map_err(|_| {
                crate::error_context::type_error("cfg must be a Configs instance or None")
            })?)?;
            Ok(Self {
                owners: Some(cfg.owners.clone()),
                zones: Some(cfg.zones.clone()),
                flags: cfg.flags(),
            })
        } else {
            Ok(Self {
                owners: None,
                zones: None,
                flags: (true, false),
            })
        }
    }
}
impl FormattedRules for FormatRules {
    type Region = Arc<RegisteredZone>;
    fn word(&self, rule: Rule, input: &[u32]) -> Option<(i32, usize)> {
        longest_word(self.owners(), rule, input)
    }
    fn region(&self, input: &[u32]) -> Option<(Self::Region, usize)> {
        longest_region(self.zones.as_ref()?.as_ref(), input)
    }
    fn available(region: &Self::Region) -> bool {
        region.object.is_some()
    }
}

impl NativeView<'_> {
    /// Query immutable native rules without a lock or Python container.
    pub(crate) fn get(&self, rule: Rule, token: &[u32]) -> i32 {
        namespace_value(&self.owners[rule_namespace(rule)], rule, token)
    }
}

/// Immutable library vocabulary, requiring no Python Configs instance.
/// User-provided configurations borrow their immutable native rule data.
pub(super) struct DefaultView;
impl RuleLookup for DefaultView {
    fn query(&mut self, rule: Rule, token: &[u32]) -> ParseResult<i32> {
        Ok(default_lookup(rule, token))
    }
}

impl super::core::Recognition for DefaultView {
    type Region = Arc<RegisteredZone>;
    fn flags(&self) -> (bool, bool) {
        (true, false)
    }
    fn has_regions(&self) -> bool {
        false
    }
    fn region(&self, _token: &[u32]) -> Option<Self::Region> {
        None
    }
    fn region_key(region: &Self::Region) -> &str {
        &region.key
    }
}

impl RuleLookup for NativeView<'_> {
    fn query(&mut self, rule: Rule, token: &[u32]) -> ParseResult<i32> {
        Ok(self.get(rule, token))
    }
}
/// Edit the vocabulary and date-order defaults used by the parsing functions.
///
/// Examples
/// --------
/// >>> from rstimes import Configs, parse_str
/// >>> cfg = Configs()
/// >>> cfg.add_month("harvest", 10)
/// True
/// >>> parse_str("7 harvest 2024", cfg=cfg).isoformat()
/// '2024-10-07T00:00:00'
///
/// Notes
/// -----
/// Configs is a final class. Edit its vocabulary through the add, delete and set methods.
/// Configs(yearfirst=True, dayfirst=False) starts with multilingual default rules.
/// Word tokens are stored in lowercase and recognized in lowercase, uppercase,
/// and titlecase. Jump tokens may overlap other word tables. Other word-table
/// conflicts are rejected. Property containers are independent copies.
/// Register exact regional names with add_tzone; fixed offsets use tzoffset.
///
/// copy.copy, copy.deepcopy and pickle round trips produce independent rules.
/// Editing either configuration does not change the other.
/// __new__ returns complete rules; repeated __init__ leaves this value unchanged.
/// Ordering properties cannot be assigned directly. Create a new Configs for
/// different flags, or override them on a parsing call. Token rules remain
/// editable through add/del/set; reset_settings preserves the ordering flags.
#[pyclass(module = "rstimes.parser")]
pub(crate) struct Configs {
    owners: [Owner; 8],
    cache: DisplayCache,
    #[cfg(Py_GIL_DISABLED)]
    editor: Arc<AtomicPtr<ffi::PyThreadState>>,
    yearfirst: bool,
    dayfirst: bool,
    zones: Arc<ZoneMap>,
}
type DisplayEntry = Option<(Owner, Py<PyAny>)>;
#[cfg(not(Py_GIL_DISABLED))]
type DisplayCache = [DisplayEntry; 8];
#[cfg(Py_GIL_DISABLED)]
type DisplayCache = Arc<Mutex<[DisplayEntry; 8]>>;

/// Keep the conventional layout; t readers publish independently of PyRefMut.
fn new_display_cache() -> DisplayCache {
    #[cfg(not(Py_GIL_DISABLED))]
    {
        std::array::from_fn(|_| None)
    }
    #[cfg(Py_GIL_DISABLED)]
    {
        Arc::new(Mutex::new(std::array::from_fn(|_| None)))
    }
}

/// A clear business conflict, rather than a Rust borrow panic or a lost edit.
fn editing_conflict() -> PyErr {
    crate::error_context::runtime(
        "Configs: concurrent business editing/reading overlaps; finish configuring before sharing or synchronize access",
    )
}

/// Read native rules without retaining a borrow across a Python callback.
pub(crate) fn read<'py>(receiver: &Bound<'py, Configs>) -> PyResult<PyRef<'py, Configs>> {
    let cfg = receiver.try_borrow().map_err(|_| editing_conflict())?;
    #[cfg(Py_GIL_DISABLED)]
    {
        let editor = cfg.editor.load(Ordering::Acquire);
        // SAFETY: the current caller is attached to this interpreter. The live
        // thread-state identity cannot be reused while its edit frame is active.
        if !editor.is_null() && editor != unsafe { ffi::PyThreadState_Get() } {
            return Err(editing_conflict());
        }
    }
    Ok(cfg)
}

/// Commit only a short native change; no callback or retired Python Drop inside.
fn write<'py>(receiver: &Bound<'py, Configs>) -> PyResult<PyRefMut<'py, Configs>> {
    receiver.try_borrow_mut().map_err(|_| editing_conflict())
}

/// Admission is per instance, nonblocking and reentrant on the same Python thread.
/// It is not a lock around a callback or around an entire parse operation.
struct BusinessEdit {
    #[cfg(Py_GIL_DISABLED)]
    editor: Arc<AtomicPtr<ffi::PyThreadState>>,
    #[cfg(Py_GIL_DISABLED)]
    thread: *mut ffi::PyThreadState,
    #[cfg(Py_GIL_DISABLED)]
    owner: bool,
}

/// Reject another thread's overlapping edit before converting user arguments.
#[inline]
fn edit(receiver: &Bound<'_, Configs>, entry: &str) -> PyResult<BusinessEdit> {
    #[cfg(Py_GIL_DISABLED)]
    {
        let editor = read(receiver)
            .map_err(|error| edit_error(receiver, entry, error))?
            .editor
            .clone();
        let thread = unsafe { ffi::PyThreadState_Get() };
        let owner = match editor.compare_exchange(
            std::ptr::null_mut(),
            thread,
            Ordering::AcqRel,
            Ordering::Acquire,
        ) {
            Ok(_) => true,
            Err(current) if current == thread => false,
            Err(_) => return Err(edit_error(receiver, entry, editing_conflict())),
        };
        Ok(BusinessEdit {
            editor,
            thread,
            owner,
        })
    }
    #[cfg(not(Py_GIL_DISABLED))]
    {
        let _ = (receiver, entry);
        Ok(BusinessEdit {})
    }
}

#[cfg(Py_GIL_DISABLED)]
impl Drop for BusinessEdit {
    fn drop(&mut self) {
        if self.owner {
            // Nested same-thread callbacks have completed before this frame.
            let _ = self.editor.compare_exchange(
                self.thread,
                std::ptr::null_mut(),
                Ordering::Release,
                Ordering::Relaxed,
            );
        }
    }
}
fn empty_owners() -> [Owner; 8] {
    std::array::from_fn(|_| Namespace::default())
}
fn encode(s: &Bound<'_, PyAny>) -> PyResult<Token> {
    let s = s.cast::<PyString>()?;
    let view = TextView::new(s);
    Ok(view.range(0, view.len()))
}
fn validate_token_type(token: &Bound<'_, PyAny>) -> PyResult<()> {
    if !token.is_instance_of::<PyString>() {
        return Err(crate::error_context::type_error(format!(
            "Argument 'token' has incorrect type (expected str, got {})",
            crate::error_context::preview(token)?
        )));
    }
    Ok(())
}
fn variants(low: &Bound<'_, PyString>, key: &Token) -> PyResult<[Token; 3]> {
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
    receiver: &Bound<'_, Configs>,
    namespace: usize,
    variant: &[u32],
    value: i32,
) -> PyResult<()> {
    if namespace == 0 && variant.len() == 1 && space(variant[0]) {
        return Ok(());
    }
    let text = decode(receiver.py(), variant)?;
    let view = TextView::new(&text);
    let tokens = tokenize(&view, 0);
    let one_token = tokens.len() == 1 && tokens.get(0) == Some(variant);
    let usable = one_token
        && variant.first().is_some_and(|&ch| !digit(ch) && !space(ch))
        && (namespace != 3 || variant.iter().all(|&ch| ascii_letter(ch)));
    if usable && variant == [58] && ((namespace == 6 && value != 0) || namespace == 7) {
        return Err(config_error(
            receiver,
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
    Err(config_error(
        receiver,
        "ConfigError",
        format!(
            "Token {} for {} cannot be read as one {} alias; use a single word{}",
            crate::error_context::preview(&text)?,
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
    super::text::unicode(py, s)
}
const NAMES: [&str; 8] = [
    "jump", "pertain", "utc", "tzoffset", "month", "weekday", "hms", "ampm",
];
fn config_error(receiver: &Bound<'_, Configs>, kind: &str, msg: String) -> PyErr {
    crate::error_context::domain(receiver.py(), kind, msg)
}
/// Label a configuration edit while preserving its useful domain category.
fn edit_error(receiver: &Bound<'_, Configs>, entry: &str, error: PyErr) -> PyErr {
    crate::error_context::argument(receiver.py(), error, entry, "arguments", receiver.as_any())
}
fn ensure_token(
    _receiver: &Bound<'_, Configs>,
    i: usize,
    token: &Bound<'_, PyAny>,
) -> PyResult<()> {
    if !token.is_instance_of::<PyString>() {
        return Err(crate::error_context::type_error(format!(
            "token for {} must be a str; got {}",
            NAMES[i],
            crate::error_context::preview(token)?
        )));
    }
    Ok(())
}
fn normalize<'py>(
    receiver: &Bound<'_, Configs>,
    i: usize,
    token: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let ns = NAMES[i];
    if !token.is_instance_of::<PyString>() {
        return Err(crate::error_context::type_error(format!(
            "Argument 'token' has incorrect type (expected str, got {})",
            crate::error_context::preview(token)?
        )));
    }
    if TextView::new(token.cast::<PyString>()?).len() == 0 {
        return Err(config_error(
            receiver,
            "ConfigError",
            format!("Token for 'Configs.{ns}' cannot be an empty string."),
        ));
    }
    if token.is_exact_instance_of::<PyString>() {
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
    .map_err(crate::error_context::external)
}

pub(super) fn c_int(value: &Bound<'_, PyAny>) -> PyResult<i32> {
    if crate::numeric::is_bool(value) {
        return Err(crate::error_context::type_error(
            "integer codes and offsets do not accept boolean values",
        ));
    }
    if value.is_instance_of::<PyString>() || value.is_none() {
        return Err(crate::error_context::type_error("an integer is required"));
    }
    // SAFETY: attached interpreter; PyNumber_Index accepts integer values without truncating floats.
    let converted = if value.is_exact_instance_of::<PyInt>() {
        value.clone()
    } else {
        unsafe { Bound::from_owned_ptr_or_err(value.py(), ffi::PyNumber_Index(value.as_ptr())) }
            .map_err(crate::error_context::external)?
    };
    let integer = converted
        .extract::<i64>()
        .map_err(crate::error_context::own)?;
    i32::try_from(integer)
        .map_err(|_| crate::error_context::overflow("value too large to convert to int"))
}
// Three signed-32-bit components fit safely in a signed-64-bit total.
// Let the configuration range check distinguish invalid values from overflow.
fn tz_seconds(hours: i32, minutes: i32, seconds: i32) -> i64 {
    i64::from(hours) * 3600 + i64::from(minutes) * 60 + i64::from(seconds)
}

/// Validate one base entry without rebuilding a partially filled word table.
fn base_entry(
    receiver: &Bound<'_, Configs>,
    i: usize,
    token: &Bound<'_, PyAny>,
    value: i64,
) -> PyResult<(Token, i32)> {
    let low = normalize(receiver, i, token)?;
    let key = encode(&low)?;
    let (min, max) = match i {
        3 => (-86399, 86399),
        4 => (1, 12),
        5 => (0, 6),
        6 => (0, 2),
        7 => (0, 1),
        _ => (0, 1),
    };
    if value < min || value > max {
        return Err(config_error(
            receiver,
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
fn add(
    receiver: &Bound<'_, Configs>,
    i: usize,
    token: &Bound<'_, PyAny>,
    value: i64,
) -> PyResult<bool> {
    let (key, value) = base_entry(receiver, i, token, value)?;
    let mut owner = read(receiver)?.owners[i].clone();
    owner.put_base(key, value);
    let owner = rebuild_namespace(receiver, i, owner)?;
    set_namespace(receiver, i, owner)?;
    Ok(true)
}

/// Check actual recognized forms, including Unicode case expansions.
/// No live configuration borrow is retained while formatting Python errors.
fn validate_namespace(receiver: &Bound<'_, Configs>, i: usize, owner: &Owner) -> PyResult<()> {
    if i == 0 {
        return Ok(());
    }
    let owners = read(receiver)?.owners.clone();
    for key in owner.ext.keys() {
        for (j, other) in owners.iter().enumerate().skip(1) {
            if j != i && other.ext.contains_key(key) {
                return Err(config_error(
                    receiver,
                    "ConfigError",
                    format!(
                        "recognized token {} for {} conflicts with {}",
                        crate::error_context::preview(decode(receiver.py(), key)?.as_any())?,
                        NAMES[i],
                        NAMES[j]
                    ),
                ));
            }
        }
    }
    Ok(())
}

/// Rebuild only an edited namespace; parsing continues to borrow native maps.
fn rebuild_namespace(receiver: &Bound<'_, Configs>, i: usize, mut owner: Owner) -> PyResult<Owner> {
    let entries: Vec<_> = owner
        .base_entries()
        .map(|(key, value)| (key.clone(), value))
        .collect();
    owner.clear_recognition();
    for (key, value) in entries {
        let low = decode(receiver.py(), &key)?;
        for variant in variants(&low, &key)? {
            validate_recognized_form(receiver, i, &variant, value)?;
            if owner
                .ext
                .get(&variant)
                .is_some_and(|previous| *previous != value)
            {
                return Err(config_error(
                    receiver,
                    "ConfigError",
                    format!(
                        "recognized token {} has conflicting values in {}",
                        crate::error_context::preview(decode(receiver.py(), &variant)?.as_any())?,
                        NAMES[i]
                    ),
                ));
            }
            owner.put_ext(variant, value);
        }
    }
    validate_namespace(receiver, i, &owner)?;
    Ok(owner)
}

fn remove(receiver: &Bound<'_, Configs>, i: usize, token: &Bound<'_, PyAny>) -> PyResult<bool> {
    let low = normalize(receiver, i, token)?;
    let key = encode(&low)?;
    let mut owner = read(receiver)?.owners[i].clone();
    if !owner.remove_base(&key) {
        return Ok(false);
    }
    let owner = rebuild_namespace(receiver, i, owner)?;
    set_namespace(receiver, i, owner)?;
    Ok(true)
}
fn build_display<'py>(py: Python<'py>, owner: &Owner, i: usize) -> PyResult<Bound<'py, PyAny>> {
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

fn display<'py>(receiver: &Bound<'py, Configs>, i: usize) -> PyResult<Bound<'py, PyAny>> {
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
    let retired = std::mem::replace(&mut write(receiver)?.cache[i], candidate);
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
        let previous = std::mem::replace(&mut cfg.owners[i], owner);
        #[cfg(not(Py_GIL_DISABLED))]
        let cached = cfg.cache[i].take();
        #[cfg(Py_GIL_DISABLED)]
        let cached = cfg
            .cache
            .lock_py_attached(receiver.py())
            .unwrap_or_else(|error| error.into_inner())[i]
            .take();
        (previous, cached)
    };
    drop(retired);
    Ok(())
}
type NamespaceEntries = Vec<(Py<PyAny>, Option<Py<PyAny>>)>;

// Only native reference capture holds this object's critical section. All
// conversion/normalization and business callbacks happen after it returns.
fn dict_entries(mapping: &Bound<'_, PyDict>) -> NamespaceEntries {
    pyo3::sync::critical_section::with_critical_section(mapping.as_any(), || {
        mapping
            .iter()
            .map(|(key, value)| (key.unbind(), Some(value.unbind())))
            .collect()
    })
}

fn set_entries(input: &Bound<'_, PyAny>) -> PyResult<NamespaceEntries> {
    input
        .try_iter()
        .map_err(crate::error_context::external)?
        .map(|key| {
            key.map_err(crate::error_context::external)
                .map(|key| (key.unbind(), None))
        })
        .collect()
}

fn replace(
    receiver: &Bound<'_, Configs>,
    i: usize,
    input: Option<&Bound<'_, PyAny>>,
) -> PyResult<bool> {
    let Some(input) = input.filter(|v| !v.is_none()) else {
        let owner = defaults()[i].clone();
        validate_namespace(receiver, i, &owner)?;
        set_namespace(receiver, i, owner)?;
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
    replace_entries(receiver, i, entries)
}

/// Consume one captured batch; callers retain their own codec admission rules.
fn replace_entries(
    receiver: &Bound<'_, Configs>,
    i: usize,
    entries: NamespaceEntries,
) -> PyResult<bool> {
    let temporary = Py::new(receiver.py(), read(receiver)?.independent())?;
    let temporary = temporary.bind(receiver.py());
    let mut owner = Namespace::default();
    for (token, value) in entries {
        let token = token.bind(receiver.py());
        ensure_token(temporary, i, token)?;
        let number = match value {
            Some(value) => i64::from(c_int(value.bind(receiver.py()))?),
            None => 1,
        };
        let (key, number) = base_entry(temporary, i, token, number)?;
        owner.put_base(key, number);
    }
    let owner = rebuild_namespace(temporary, i, owner)?;
    // A numeric callback may have changed another live namespace. Recheck at
    // commit, without replacing any unrelated changes made by that callback.
    validate_namespace(receiver, i, &owner)?;
    set_namespace(receiver, i, owner)?;
    Ok(true)
}

const STATE_TAG: &str = "rstimes.Configs";
fn snapshot_state(slf: &Bound<'_, Configs>) -> PyResult<Py<PyAny>> {
    let py = slf.py();
    let (flags, all, zones) = {
        let cfg = read(slf)?;
        (cfg.flags(), cfg.owners.clone(), cfg.zones.clone())
    };
    let mut containers = Vec::with_capacity(8);
    for (i, owner) in all.into_iter().enumerate() {
        containers.push(build_display(py, &owner, i)?);
    }
    let namespaces = PyTuple::new(py, containers)?;
    let regions = zones::names(py, &zones)?;
    Ok((STATE_TAG, 2, flags.0, flags.1, namespaces, regions)
        .into_pyobject(py)?
        .into_any()
        .unbind())
}
fn reduction(slf: &Bound<'_, Configs>) -> PyResult<Py<PyAny>> {
    let restore = slf
        .py()
        .import("rstimes.parser")?
        .getattr("_restore_configs")
        .map_err(crate::error_context::external)?;
    Ok((restore, (), snapshot_state(slf)?)
        .into_pyobject(slf.py())?
        .into_any()
        .unbind())
}

/// Allocate the fixed configuration type for the versioned pickle protocol.
#[pyfunction]
#[pyo3(signature=(*args))]
fn _restore_configs(args: &Bound<'_, PyTuple>) -> PyResult<Configs> {
    if !args.is_empty() {
        return Err(crate::error_context::value_error(
            "Unsupported legacy Configs pickle format",
        ));
    }
    Ok(Configs::empty())
}

impl Configs {
    fn order_hint_index(&self) -> usize {
        usize::from(self.yearfirst) * 2 + usize::from(self.dayfirst)
    }

    fn empty() -> Self {
        Self {
            owners: empty_owners(),
            cache: new_display_cache(),
            #[cfg(Py_GIL_DISABLED)]
            editor: Arc::new(AtomicPtr::new(std::ptr::null_mut())),
            yearfirst: false,
            dayfirst: false,
            zones: Arc::new(ZoneMap::new()),
        }
    }
    /// Share immutable rules; subsequent edits detach only the changed namespace.
    pub(crate) fn independent(&self) -> Self {
        Self {
            owners: self.owners.clone(),
            cache: new_display_cache(),
            #[cfg(Py_GIL_DISABLED)]
            editor: Arc::new(AtomicPtr::new(std::ptr::null_mut())),
            yearfirst: self.yearfirst,
            dayfirst: self.dayfirst,
            zones: self.zones.clone(),
        }
    }
    /// Return ordering flags independently of overridden Python attributes.
    pub(crate) fn flags(&self) -> (bool, bool) {
        (self.yearfirst, self.dayfirst)
    }
    /// Obtain ordinary native recognition storage.
    pub(crate) fn native_view(&self) -> NativeView<'_> {
        NativeView {
            owners: &self.owners,
            zones: &self.zones,
            flags: self.flags(),
        }
    }
    /// Freeze only native recognition data; never retain a ZoneInfo in workers.
    pub(crate) fn native_snapshot(&self) -> NativeRules {
        let regions = self
            .zones
            .iter()
            .map(|(token, zone)| {
                (
                    token.clone(),
                    Arc::new(NativeRegion {
                        key: zone.key.clone(),
                        available: zone.object.is_some(),
                        fixed_offset_us: zone.fixed_offset_us,
                    }),
                )
            })
            .collect();
        NativeRules::snapshot(self.owners.clone(), regions, self.flags())
    }
}
#[pymethods]
impl Configs {
    /// Create a complete configuration with default rules and ordering flags.
    ///
    /// Parameters
    /// ----------
    /// yearfirst : bool or numpy.bool_, default True
    ///     Prefer a year in the first position of ambiguous numeric dates.
    /// dayfirst : bool or numpy.bool_, default False
    ///     Prefer day before month; together with yearfirst, select Y/D/M.
    ///
    /// Returns
    /// -------
    /// Configs
    ///     A fully initialized, independently editable configuration. Direct
    ///     __new__ calls have the same validation and default rules as Configs().
    ///
    /// Raises
    /// ------
    /// TypeError
    ///     A flag is not a Python/NumPy boolean, or arguments cannot be bound.
    #[new]
    #[pyo3(signature=(*args,**kwargs), text_signature="(yearfirst=True, dayfirst=False)")]
    fn new(args: &Bound<'_, PyTuple>, kwargs: Option<&Bound<'_, PyDict>>) -> PyResult<Self> {
        const NAMES: [&str; 2] = ["yearfirst", "dayfirst"];
        if args.len() > 2 {
            return Err(crate::error_context::type_error(format!(
                "Configs() takes at most 2 positional arguments ({} given)",
                args.len()
            )));
        }
        let mut values: [Option<Bound<'_, PyAny>>; 2] = [None, None];
        for (i, value) in args.iter().enumerate() {
            values[i] = Some(value);
        }
        if let Some(kwargs) = kwargs {
            for (key, value) in kwargs {
                let text = key.cast::<PyString>()?;
                let name = text.to_str().map_err(|error| {
                    if error.is_instance_of::<pyo3::exceptions::PyUnicodeEncodeError>(args.py()) {
                        crate::error_context::type_error(
                            "Configs() received an unknown keyword; use yearfirst or dayfirst",
                        )
                    } else {
                        error
                    }
                })?;
                let i = match name {
                    "yearfirst" => 0,
                    "dayfirst" => 1,
                    _ => {
                        return Err(crate::error_context::type_error(
                            "Configs() received an unknown keyword; use yearfirst or dayfirst",
                        ));
                    }
                };
                if values[i].is_some() {
                    return Err(crate::error_context::type_error(format!(
                        "Configs() got multiple values for argument '{}'",
                        NAMES[i]
                    )));
                }
                values[i] = Some(value);
            }
        }
        let flag = |i: usize, default| {
            values[i].as_ref().map_or(Ok(default), |value| {
                crate::numeric::boolean(value).map_err(|error| {
                    crate::error_context::argument(args.py(), error, "Configs", NAMES[i], value)
                })
            })
        };
        let yearfirst = flag(0, true)?;
        let dayfirst = flag(1, false)?;
        Ok(Self {
            owners: defaults().clone(),
            cache: new_display_cache(),
            #[cfg(Py_GIL_DISABLED)]
            editor: Arc::new(AtomicPtr::new(std::ptr::null_mut())),
            yearfirst,
            dayfirst,
            zones: Arc::new(ZoneMap::new()),
        })
    }
    /// Leave the already-constructed configuration unchanged.
    ///
    /// Returns
    /// -------
    /// None
    ///     No fields or token rules are changed. Create another Configs to use
    ///     different ordering flags; use add/del/set/reset methods to edit rules.
    #[pyo3(signature=(*args,**kwargs))]
    fn __init__(
        _slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) {
        let _ = (args, kwargs);
    }
    /// Return a configuration whose later edits do not affect the source.
    fn __copy__(&self) -> Self {
        self.independent()
    }
    /// Return independent token namespaces and record the copy in memo.
    fn __deepcopy__(slf: &Bound<'_, Self>, memo: &Bound<'_, PyDict>) -> PyResult<Py<Self>> {
        let out = read(slf)?.independent();
        let out = Py::new(slf.py(), out)?;
        memo.set_item(slf.as_ptr() as usize, &out)?;
        Ok(out)
    }
    /// Return reconstruction information with an independent versioned snapshot.
    fn __reduce__(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        reduction(slf)
    }
    /// Return reconstruction information for the requested pickle protocol.
    fn __reduce_ex__(slf: &Bound<'_, Self>, protocol: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
        let _ = protocol;
        reduction(slf)
    }
    /// Restore a versioned snapshot after validating every namespace.
    ///
    /// Invalid states leave this configuration unchanged. Legacy state layouts
    /// are rejected. Restored rules do not share the input containers.
    fn __setstate__(slf: &Bound<'_, Self>, state: &Bound<'_, PyAny>) -> PyResult<()> {
        let _edit = edit(slf, "Configs.__setstate__")?;
        (|| {
            let state = state.cast_exact::<PyTuple>().map_err(|_| {
                crate::error_context::expected_type(state, "", "state", "an exact tuple")
            })?;
            if !matches!(state.len(), 5 | 6) {
                return Err(crate::error_context::value_error(
                    "Configs restore: unsupported state format",
                ));
            }
            let tag = state.get_item(0)?;
            let version = state.get_item(1)?;
            if !tag.is_exact_instance_of::<PyString>() {
                return Err(crate::error_context::expected_type(
                    &tag,
                    "",
                    "state.tag",
                    "an exact str",
                ));
            }
            if !version.is_exact_instance_of::<PyInt>() {
                return Err(crate::error_context::expected_type(
                    &version,
                    "",
                    "state.version",
                    "an exact int",
                ));
            }
            if tag.extract::<String>()? != STATE_TAG {
                return Err(crate::error_context::argument(
                    slf.py(),
                    crate::error_context::value_error("unsupported configuration state tag"),
                    "",
                    "state.tag",
                    &tag,
                ));
            }
            if !((state.len() == 5 && version.eq(1)?) || (state.len() == 6 && version.eq(2)?)) {
                return Err(crate::error_context::argument(slf.py(), crate::error_context::value_error(
                    "unsupported version for this state layout; use a snapshot produced by this package"), "", "state.version", &version));
            }
            let year = state.get_item(2)?;
            let year = year
                .cast_exact::<PyBool>()
                .map_err(|_| {
                    crate::error_context::expected_type(
                        &year,
                        "",
                        "state.yearfirst",
                        "an exact bool",
                    )
                })?
                .is_true();
            let day = state.get_item(3)?;
            let day = day
                .cast_exact::<PyBool>()
                .map_err(|_| {
                    crate::error_context::expected_type(&day, "", "state.dayfirst", "an exact bool")
                })?
                .is_true();
            let values = state.get_item(4)?;
            let values = values.cast_exact::<PyTuple>().map_err(|_| {
                crate::error_context::expected_type(
                    &values,
                    "",
                    "state.namespaces",
                    "an exact tuple",
                )
            })?;
            if values.len() != 8 {
                return Err(crate::error_context::value_error(
                    "Configs state requires eight namespaces",
                ));
            }
            let temporary = Py::new(slf.py(), Self::empty())?;
            let temporary = temporary.bind(slf.py());
            for (i, namespace) in NAMES.iter().enumerate() {
                let value = values.get_item(i)?;
                // Capture owned entries before canonical validation; source edits
                // cannot substitute a different value before preparation/application.
                let entries: NamespaceEntries = if i < 3 {
                    let tokens = value.cast_exact::<PySet>().map_err(|_| {
                        crate::error_context::expected_type(
                            &value, "", &format!("state.{namespace}"), "an exact set",
                        )
                    })?;
                    set_entries(tokens.as_any())?
                } else {
                    let mapping = value.cast_exact::<PyDict>().map_err(|_| {
                        crate::error_context::expected_type(
                            &value, "", &format!("state.{namespace}"), "an exact dict",
                        )
                    })?;
                    dict_entries(mapping)
                };
                for (token, number) in &entries {
                    let token = token.bind(slf.py());
                    if !token.is_exact_instance_of::<PyString>() {
                        return Err(crate::error_context::expected_type(
                            token, "", &format!("state.{namespace} {}", if i < 3 { "token" } else { "key" }), "an exact str",
                        ));
                    }
                    if let Some(number) = number {
                        let number = number.bind(slf.py());
                        if !number.is_exact_instance_of::<PyInt>() {
                            return Err(crate::error_context::expected_type(
                                number, "", &format!("state.{namespace} value"), "an exact int",
                            ));
                        }
                    }
                }
                replace_entries(temporary, i, entries)?;
            }
            let regions = if state.len() == 6 {
                let keys = state.get_item(5)?;
                // Snapshot containers must have the advertised shape even when
                // the local machine cannot load any named timezone.
                keys.cast_exact::<PySet>().map_err(|_| {
                    crate::error_context::expected_type(&keys, "", "state.tzone", "an exact set")
                })?;
                zones::from_set(Some(&keys), true)?
            } else {
                ZoneMap::new()
            };
            let mut unavailable: Vec<_> = regions
                .values()
                .filter(|zone| zone.object.is_none())
                .map(|zone| zone.key.as_str())
                .collect();
            if !unavailable.is_empty() {
                unavailable.sort_unstable();
                let shown = unavailable.iter().map(|key| {
                    crate::error_context::text_preview(slf.py(), key)
                }).collect::<PyResult<Vec<_>>>()?;
                let message = format!(
                    "Configs was restored, but these time zones are unavailable: {}. \
                     Parsing with these zones and ignoretz=False will fail. \
                     Restore the configuration again after making the time zone data available.",
                    shown.join(", ")
                );
                // Emit before committing: warnings configured as errors must not
                // leave an existing configuration partly restored.
                slf.py()
                    .import("warnings")?
                    .getattr("warn")
                    .map_err(crate::error_context::external)?
                    .call1((
                        message,
                        slf.py().get_type::<pyo3::exceptions::PyRuntimeWarning>(),
                    ))
                    .map_err(crate::error_context::external)?;
            }
            let incoming = read(temporary)?.owners.clone();
            let retired = {
                let mut cfg = write(slf)?;
                cfg.yearfirst = year;
                cfg.dayfirst = day;
                (
                    std::mem::replace(&mut cfg.owners, incoming),
                    std::mem::replace(&mut cfg.cache, new_display_cache()),
                    std::mem::replace(&mut cfg.zones, Arc::new(regions)),
                )
            };
            drop(retired);
            Ok(())
        })()
        .map_err(|error| {
            crate::error_context::argument(slf.py(), error, "Configs.__setstate__", "state", state)
        })
    }
    /// Clear all token namespaces and return True.
    ///
    /// The yearfirst and dayfirst flags are preserved. Each cleared namespace becomes
    /// independent of all existing copies.
    fn clear_settings(slf: &Bound<'_, Self>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.clear_settings")?;
        let incoming = empty_owners();
        let cache = new_display_cache();
        let zones = Arc::new(ZoneMap::new());
        let retired = {
            let mut cfg = write(slf)?;
            (
                std::mem::replace(&mut cfg.owners, incoming),
                std::mem::replace(&mut cfg.cache, cache),
                std::mem::replace(&mut cfg.zones, zones),
            )
        };
        drop(retired);
        Ok(true)
    }
    /// Restore all default token rules and return True.
    ///
    /// The yearfirst and dayfirst flags are preserved. Resetting detaches the token
    /// namespaces from existing shallow copies.
    fn reset_settings(slf: &Bound<'_, Self>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.reset_settings")?;
        let incoming = std::array::from_fn(|i| defaults()[i].clone());
        let cache = new_display_cache();
        let zones = Arc::new(ZoneMap::new());
        let retired = {
            let mut cfg = write(slf)?;
            (
                std::mem::replace(&mut cfg.owners, incoming),
                std::mem::replace(&mut cfg.cache, cache),
                std::mem::replace(&mut cfg.zones, zones),
            )
        };
        drop(retired);
        Ok(true)
    }

    /// Return the registered time zone names as an independent set.
    ///
    /// Names use exact ZoneInfo keys, such as "Asia/Shanghai". Editing this
    /// returned set does not change the configuration. A restored name may be
    /// unavailable on this machine; restoring warns about those names.
    #[getter]
    fn tzone<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PySet>> {
        let zones = read(slf)?.zones.clone();
        zones::names(slf.py(), &zones)
    }

    /// Register a time zone and return True.
    ///
    /// The name is loaded with ZoneInfo now and reused by parse. Names are case
    /// sensitive. Missing time zone support or data raises an error and leaves
    /// the configuration unchanged.
    fn add_tzone(slf: &Bound<'_, Self>, key: &Bound<'_, PyAny>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.add_tzone")?;
        let result: PyResult<bool> = (|| {
            let zone = zones::load(key, false)?;
            let token = zone.key.chars().map(u32::from).collect();
            let retired = {
                let mut cfg = write(slf)?;
                Arc::make_mut(&mut cfg.zones).insert(token, zone)
            };
            drop(retired);
            Ok(true)
        })();
        result.map_err(|error| edit_error(slf, "Configs.add_tzone", error))
    }

    /// Delete one registered time zone and return whether it existed.
    fn del_tzone(slf: &Bound<'_, Self>, key: &Bound<'_, PyAny>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.del_tzone")?;
        let result: PyResult<bool> = (|| {
            let token = zones::token(key)?;
            let retired = Arc::make_mut(&mut write(slf)?.zones).remove(&token);
            let existed = retired.is_some();
            drop(retired);
            Ok(existed)
        })();
        result.map_err(|error| edit_error(slf, "Configs.del_tzone", error))
    }

    /// Replace all registered time zones and return True.
    ///
    /// Pass a set of exact ZoneInfo names. None or an empty set removes all
    /// registrations. Names are fixed and validated before loading begins.
    /// The complete replacement is committed only after every load succeeds;
    /// an invalid or unavailable name leaves the old configuration unchanged.
    #[pyo3(signature=(keys=None))]
    fn set_tzone(slf: &Bound<'_, Self>, keys: Option<&Bound<'_, PyAny>>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.set_tzone")?;
        let result: PyResult<bool> = (|| {
            let incoming = Arc::new(zones::from_set(keys, false)?);
            let retired = std::mem::replace(&mut write(slf)?.zones, incoming);
            drop(retired);
            Ok(true)
        })();
        result.map_err(|error| edit_error(slf, "Configs.set_tzone", error))
    }

    /// Replace the jump namespace and return True on success.
    ///
    /// :param tokens: A set[str], or None to restore its default rules.
    ///     An empty set removes all rules in this namespace.
    /// Tokens must be strings.
    /// Tokens are normalized to lowercase and recognized in lowercase, uppercase, and titlecase.
    /// Cross-namespace conflicts are rejected, except that jump tokens may overlap any namespace.
    /// If validation fails, this namespace retains its previous rules.
    /// Copied configurations remain unchanged by a successful replacement.
    #[pyo3(signature=(tokens=None))]
    fn set_jump(slf: &Bound<'_, Self>, tokens: Option<&Bound<'_, PyAny>>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.set_jump")?;
        let result: PyResult<bool> = replace(slf, 0, tokens);
        result.map_err(|error| edit_error(slf, "Configs.set_jump", error))
    }
    /// Replace the pertain namespace and return True on success.
    ///
    /// :param tokens: A set[str], or None to restore its default rules.
    ///     An empty set removes all rules in this namespace.
    /// Tokens must be strings.
    /// Tokens are normalized to lowercase and recognized in lowercase, uppercase, and titlecase.
    /// Cross-namespace conflicts are rejected, except that jump tokens may overlap any namespace.
    /// If validation fails, this namespace retains its previous rules.
    /// Copied configurations remain unchanged by a successful replacement.
    #[pyo3(signature=(tokens=None))]
    fn set_pertain(slf: &Bound<'_, Self>, tokens: Option<&Bound<'_, PyAny>>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.set_pertain")?;
        let result: PyResult<bool> = replace(slf, 1, tokens);
        result.map_err(|error| edit_error(slf, "Configs.set_pertain", error))
    }
    /// Replace the utc namespace and return True on success.
    ///
    /// :param tokens: A set[str], or None to restore its default rules.
    ///     An empty set removes all rules in this namespace.
    /// Tokens must be strings.
    /// Tokens are normalized to lowercase and recognized in lowercase, uppercase, and titlecase.
    /// Cross-namespace conflicts are rejected, except that jump tokens may overlap any namespace.
    /// If validation fails, this namespace retains its previous rules.
    /// Copied configurations remain unchanged by a successful replacement.
    #[pyo3(signature=(tokens=None))]
    fn set_utc(slf: &Bound<'_, Self>, tokens: Option<&Bound<'_, PyAny>>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.set_utc")?;
        let result: PyResult<bool> = replace(slf, 2, tokens);
        result.map_err(|error| edit_error(slf, "Configs.set_utc", error))
    }
    /// Replace the tzoffset namespace and return True on success.
    ///
    /// :param mapping: A dict with string keys and integer-index values, or None to restore defaults.
    ///     An empty dict removes all rules in this namespace.
    /// Values may be Python/NumPy integers or valid __index__ objects within the namespace range.
    /// Python and NumPy booleans, floats, numeric text and __int__-only objects are rejected.
    /// Tokens are normalized to lowercase and recognized in lowercase, uppercase, and titlecase.
    /// Cross-namespace conflicts are rejected, except that jump tokens may overlap any namespace.
    /// If validation fails, this namespace retains its previous rules.
    /// Copied configurations remain unchanged by a successful replacement.
    #[pyo3(signature=(mapping=None))]
    fn set_tzoffset(slf: &Bound<'_, Self>, mapping: Option<&Bound<'_, PyAny>>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.set_tzoffset")?;
        let result: PyResult<bool> = replace(slf, 3, mapping);
        result.map_err(|error| edit_error(slf, "Configs.set_tzoffset", error))
    }
    /// Replace the month namespace and return True on success.
    ///
    /// :param mapping: A dict with string keys and integer-index values, or None to restore defaults.
    ///     An empty dict removes all rules in this namespace.
    /// Values may be Python/NumPy integers or valid __index__ objects within the namespace range.
    /// Python and NumPy booleans, floats, numeric text and __int__-only objects are rejected.
    /// Tokens are normalized to lowercase and recognized in lowercase, uppercase, and titlecase.
    /// Cross-namespace conflicts are rejected, except that jump tokens may overlap any namespace.
    /// If validation fails, this namespace retains its previous rules.
    /// Copied configurations remain unchanged by a successful replacement.
    #[pyo3(signature=(mapping=None))]
    fn set_month(slf: &Bound<'_, Self>, mapping: Option<&Bound<'_, PyAny>>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.set_month")?;
        let result: PyResult<bool> = replace(slf, 4, mapping);
        result.map_err(|error| edit_error(slf, "Configs.set_month", error))
    }
    /// Replace the weekday namespace and return True on success.
    ///
    /// :param mapping: A dict with string keys and integer-index values, or None to restore defaults.
    ///     An empty dict removes all rules in this namespace.
    /// Values may be Python/NumPy integers or valid __index__ objects within the namespace range.
    /// Python and NumPy booleans, floats, numeric text and __int__-only objects are rejected.
    /// Tokens are normalized to lowercase and recognized in lowercase, uppercase, and titlecase.
    /// Cross-namespace conflicts are rejected, except that jump tokens may overlap any namespace.
    /// If validation fails, this namespace retains its previous rules.
    /// Copied configurations remain unchanged by a successful replacement.
    #[pyo3(signature=(mapping=None))]
    fn set_weekday(slf: &Bound<'_, Self>, mapping: Option<&Bound<'_, PyAny>>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.set_weekday")?;
        let result: PyResult<bool> = replace(slf, 5, mapping);
        result.map_err(|error| edit_error(slf, "Configs.set_weekday", error))
    }
    /// Replace the hms namespace and return True on success.
    ///
    /// :param mapping: A dict with string keys and integer-index values, or None to restore defaults.
    ///     An empty dict removes all rules in this namespace.
    /// Values may be Python/NumPy integers or valid __index__ objects within the namespace range.
    /// Python and NumPy booleans, floats, numeric text and __int__-only objects are rejected.
    /// Tokens are normalized to lowercase and recognized in lowercase, uppercase, and titlecase.
    /// Cross-namespace conflicts are rejected, except that jump tokens may overlap any namespace.
    /// If validation fails, this namespace retains its previous rules.
    /// Copied configurations remain unchanged by a successful replacement.
    #[pyo3(signature=(mapping=None))]
    fn set_hms(slf: &Bound<'_, Self>, mapping: Option<&Bound<'_, PyAny>>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.set_hms")?;
        let result: PyResult<bool> = replace(slf, 6, mapping);
        result.map_err(|error| edit_error(slf, "Configs.set_hms", error))
    }
    /// Replace the ampm namespace and return True on success.
    ///
    /// :param mapping: A dict with string keys and integer-index values, or None to restore defaults.
    ///     An empty dict removes all rules in this namespace.
    /// Values may be Python/NumPy integers or valid __index__ objects within the namespace range.
    /// Python and NumPy booleans, floats, numeric text and __int__-only objects are rejected.
    /// Tokens are normalized to lowercase and recognized in lowercase, uppercase, and titlecase.
    /// Cross-namespace conflicts are rejected, except that jump tokens may overlap any namespace.
    /// If validation fails, this namespace retains its previous rules.
    /// Copied configurations remain unchanged by a successful replacement.
    #[pyo3(signature=(mapping=None))]
    fn set_ampm(slf: &Bound<'_, Self>, mapping: Option<&Bound<'_, PyAny>>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.set_ampm")?;
        let result: PyResult<bool> = replace(slf, 7, mapping);
        result.map_err(|error| edit_error(slf, "Configs.set_ampm", error))
    }
    /// Whether the first value of an ambiguous calendar triple is interpreted as year.
    ///
    /// This read-only flag defaults to True and takes precedence over dayfirst.
    #[getter]
    fn yearfirst(&self) -> bool {
        self.yearfirst
    }
    /// Whether the first non-year value of an ambiguous calendar triple is interpreted as day.
    ///
    /// This read-only flag defaults to False. When yearfirst is True, it selects Y/D/M.
    #[getter]
    fn dayfirst(&self) -> bool {
        self.dayfirst
    }

    /// Return the configuration class, calendar-order flags, and namespace sizes.
    fn __repr__(&self) -> String {
        let [jump, pertain, utc, tzoffset, month, weekday, hms, ampm] =
            self.owners.each_ref().map(|owner| owner.base.len());
        format!(
            "<'Configs' ({}: yearfirst={} dayfirst={} | sizes: jump={} pertain={} utc={} tzoffset={} month={} weekday={} hms={} ampm={})>",
            ORDER_HINTS[self.order_hint_index()],
            if self.yearfirst { "True" } else { "False" },
            if self.dayfirst { "True" } else { "False" },
            jump,
            pertain,
            utc,
            tzoffset,
            month,
            weekday,
            hms,
            ampm,
        )
    }

    /// Return the order used to interpret an ambiguous calendar triple.
    ///
    /// The result is "Y/D/M", "Y/M/D", "D/M/Y", or "M/D/Y", according to the
    /// current yearfirst and dayfirst flags.
    fn order_hint<'py>(&self, py: Python<'py>) -> PyResult<&'py Bound<'py, PyString>> {
        let index = self.order_hint_index();
        let hint = crate::python_cache::get_or_prepare(&ORDER_HINT_STRINGS[index], py, || {
            Ok(PyString::new(py, ORDER_HINTS[index]).unbind())
        })?;
        Ok(hint.bind(py))
    }

    /// Return an independent set of tokens the parser may skip.
    ///
    /// Keys are stored in lowercase. Mutating the returned container does not change this Configs.
    /// Use add_jump, del_jump, or set_jump to edit its rules.
    #[getter]
    fn jump<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        display(slf, 0)
    }
    /// Add or update a jump token and return True.
    ///
    /// :param token: A nonempty str, normalized to lowercase; real str subclasses use their stored text.
    ///
    /// The token is recognized in lowercase, uppercase, and titlecase.
    /// Jump tokens may overlap any other namespace.
    ///
    /// Changes affect this configuration only; copied configurations remain independent.
    fn add_jump(slf: &Bound<'_, Self>, token: &Bound<'_, PyAny>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.add_jump")?;
        let result: PyResult<bool> = add(slf, 0, token, 1);
        result.map_err(|error| edit_error(slf, "Configs.add_jump", error))
    }
    /// Remove a jump token and return whether it existed.
    ///
    /// :param token: A nonempty str; removal is case-insensitive. Real str subclasses use their stored text.
    /// :returns: True if the token was removed, or False if it was absent.
    /// The removal affects this configuration only.
    fn del_jump(slf: &Bound<'_, Self>, token: &Bound<'_, PyAny>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.del_jump")?;
        let result: PyResult<bool> = remove(slf, 0, token);
        result.map_err(|error| edit_error(slf, "Configs.del_jump", error))
    }

    /// Return an independent set of relationship tokens such as "of".
    ///
    /// Keys are stored in lowercase. Mutating the returned container does not change this Configs.
    /// Use add_pertain, del_pertain, or set_pertain to edit its rules.
    #[getter]
    fn pertain<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        display(slf, 1)
    }
    /// Add or update a pertain token and return True.
    ///
    /// :param token: A nonempty str, normalized to lowercase; real str subclasses use their stored text.
    ///
    /// The token is recognized in lowercase, uppercase, and titlecase.
    /// Conflicts between recognized case forms are rejected; overlap with jump is allowed.
    ///
    /// Changes affect this configuration only; copied configurations remain independent.
    fn add_pertain(slf: &Bound<'_, Self>, token: &Bound<'_, PyAny>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.add_pertain")?;
        let result: PyResult<bool> = add(slf, 1, token, 1);
        result.map_err(|error| edit_error(slf, "Configs.add_pertain", error))
    }
    /// Remove a pertain token and return whether it existed.
    ///
    /// :param token: A nonempty str; removal is case-insensitive. Real str subclasses use their stored text.
    /// :returns: True if the token was removed, or False if it was absent.
    /// The removal affects this configuration only.
    fn del_pertain(slf: &Bound<'_, Self>, token: &Bound<'_, PyAny>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.del_pertain")?;
        let result: PyResult<bool> = remove(slf, 1, token);
        result.map_err(|error| edit_error(slf, "Configs.del_pertain", error))
    }

    /// Return an independent set of tokens denoting UTC.
    ///
    /// Keys are stored in lowercase. Mutating the returned container does not change this Configs.
    /// Use add_utc, del_utc, or set_utc to edit its rules.
    #[getter]
    fn utc<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        display(slf, 2)
    }
    /// Add or update a utc token and return True.
    ///
    /// :param token: A nonempty str, normalized to lowercase; real str subclasses use their stored text.
    ///
    /// The token is recognized in lowercase, uppercase, and titlecase.
    /// Conflicts between recognized case forms are rejected; overlap with jump is allowed.
    ///
    /// Changes affect this configuration only; copied configurations remain independent.
    fn add_utc(slf: &Bound<'_, Self>, token: &Bound<'_, PyAny>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.add_utc")?;
        let result: PyResult<bool> = add(slf, 2, token, 1);
        result.map_err(|error| edit_error(slf, "Configs.add_utc", error))
    }
    /// Remove a utc token and return whether it existed.
    ///
    /// :param token: A nonempty str; removal is case-insensitive. Real str subclasses use their stored text.
    /// :returns: True if the token was removed, or False if it was absent.
    /// The removal affects this configuration only.
    fn del_utc(slf: &Bound<'_, Self>, token: &Bound<'_, PyAny>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.del_utc")?;
        let result: PyResult<bool> = remove(slf, 2, token);
        result.map_err(|error| edit_error(slf, "Configs.del_utc", error))
    }

    /// Return an independent map from lowercase timezone aliases to seconds.
    /// Changes to this copy do not alter the configuration.
    #[getter]
    fn tzoffset<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        display(slf, 3)
    }
    /// Add or update a timezone alias and return True.
    ///
    /// :param token: A nonempty str, normalized to lowercase; real str subclasses use their stored text.
    /// :param hours: Signed hour component of the UTC offset; defaults to 0.
    /// :param minutes: Signed minute component; defaults to 0.
    /// :param seconds: Signed second component; defaults to 0.
    /// Numeric components must be integers; floats and explicit None are not accepted. Use minutes=30 for a half hour.
    /// The total offset is hours * 3600 + minutes * 60 + seconds and must be within
    /// -86399 through 86399 seconds. Offsets outside this range raise
    /// ConfigError. Integers too large to convert raise OverflowError.
    /// The alias is recognized in lowercase, uppercase, and titlecase.
    /// Conflicts between recognized case forms are rejected; overlap with jump is allowed.
    /// Changes affect this configuration only; copied configurations remain independent.
    #[pyo3(signature=(token,*args,**kwargs),text_signature="(self, token, hours=0, minutes=0, seconds=0)")]
    fn add_tzoffset(
        slf: &Bound<'_, Self>,
        token: &Bound<'_, PyAny>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.add_tzoffset")?;
        let result: PyResult<bool> = (|| {
            validate_token_type(token)?;
            if args.len() > 3 {
                return Err(crate::error_context::type_error(format!(
                    "add_tzoffset() takes at most 4 positional arguments ({} given)",
                    args.len() + 1
                )));
            }
            let mut values = [0_i32; 3];
            let names = ["hours", "minutes", "seconds"];
            // Retain every keyword reference before any numeric callback,
            // including callbacks in earlier positional arguments.
            let keywords: Vec<_> = kwargs.map(|kw| kw.iter().collect()).unwrap_or_default();
            for (i, value) in args.iter().enumerate() {
                values[i] = c_int(&value).map_err(|error| {
                    crate::error_context::argument(
                        slf.py(),
                        error,
                        "Configs.add_tzoffset",
                        names[i],
                        &value,
                    )
                })?;
            }
            {
                for (key, value) in keywords {
                    let name = key.extract::<String>()?;
                    let Some(i) = names.iter().position(|n| *n == name) else {
                        return Err(crate::error_context::type_error(format!(
                            "add_tzoffset() got an unexpected keyword argument '{name}'"
                        )));
                    };
                    if i < args.len() {
                        return Err(crate::error_context::type_error(format!(
                            "add_tzoffset() got multiple values for argument '{name}'"
                        )));
                    }
                    values[i] = c_int(&value).map_err(|error| {
                        crate::error_context::argument(
                            slf.py(),
                            error,
                            "Configs.add_tzoffset",
                            names[i],
                            &value,
                        )
                    })?;
                }
            }
            add(slf, 3, token, tz_seconds(values[0], values[1], values[2]))
        })();
        result.map_err(|error| edit_error(slf, "Configs.add_tzoffset", error))
    }

    /// Remove a tzoffset token and return whether it existed.
    ///
    /// :param token: A nonempty str; removal is case-insensitive. Real str subclasses use their stored text.
    /// :returns: True if the token was removed, or False if it was absent.
    /// The removal affects this configuration only.
    fn del_tzoffset(slf: &Bound<'_, Self>, token: &Bound<'_, PyAny>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.del_tzoffset")?;
        let result: PyResult<bool> = remove(slf, 3, token);
        result.map_err(|error| edit_error(slf, "Configs.del_tzoffset", error))
    }

    /// Return an independent dict of month aliases and numbers from 1 through 12.
    ///
    /// Keys are stored in lowercase. Mutating the returned container does not change this Configs.
    /// Use add_month, del_month, or set_month to edit its rules.
    #[getter(month)]
    fn month_property<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        display(slf, 4)
    }
    /// Add or update a month token and return True.
    ///
    /// :param token: A nonempty str, normalized to lowercase; real str subclasses use their stored text.
    /// :param month: Month number from 1 (January) through 12 (December).
    /// The token is recognized in lowercase, uppercase, and titlecase.
    /// Conflicts between recognized case forms are rejected; overlap with jump is allowed.
    /// Numeric arguments must be integers; floats and out-of-range values are rejected.
    /// Changes affect this configuration only; copied configurations remain independent.
    fn add_month(
        slf: &Bound<'_, Self>,
        token: &Bound<'_, PyAny>,
        month: &Bound<'_, PyAny>,
    ) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.add_month")?;
        let result: PyResult<bool> = (|| {
            validate_token_type(token)?;
            let month = c_int(month).map_err(|error| {
                crate::error_context::argument(slf.py(), error, "Configs.add_month", "month", month)
            })?;
            add(slf, 4, token, i64::from(month))
        })();
        result.map_err(|error| edit_error(slf, "Configs.add_month", error))
    }
    /// Remove a month token and return whether it existed.
    ///
    /// :param token: A nonempty str; removal is case-insensitive. Real str subclasses use their stored text.
    /// :returns: True if the token was removed, or False if it was absent.
    /// The removal affects this configuration only.
    fn del_month(slf: &Bound<'_, Self>, token: &Bound<'_, PyAny>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.del_month")?;
        let result: PyResult<bool> = remove(slf, 4, token);
        result.map_err(|error| edit_error(slf, "Configs.del_month", error))
    }

    /// Return an independent dict of weekday aliases and numbers from 0 (Monday) through 6 (Sunday).
    ///
    /// Keys are stored in lowercase. Mutating the returned container does not change this Configs.
    /// Use add_weekday, del_weekday, or set_weekday to edit its rules.
    #[getter(weekday)]
    fn weekday_property<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        display(slf, 5)
    }
    /// Add or update a weekday token and return True.
    ///
    /// :param token: A nonempty str, normalized to lowercase; real str subclasses use their stored text.
    /// :param weekday: Weekday number from 0 (Monday) through 6 (Sunday).
    /// The token is recognized in lowercase, uppercase, and titlecase.
    /// Conflicts between recognized case forms are rejected; overlap with jump is allowed.
    /// Numeric arguments must be integers; floats and out-of-range values are rejected.
    /// Changes affect this configuration only; copied configurations remain independent.
    fn add_weekday(
        slf: &Bound<'_, Self>,
        token: &Bound<'_, PyAny>,
        weekday: &Bound<'_, PyAny>,
    ) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.add_weekday")?;
        let result: PyResult<bool> = (|| {
            validate_token_type(token)?;
            let weekday = c_int(weekday).map_err(|error| {
                crate::error_context::argument(
                    slf.py(),
                    error,
                    "Configs.add_weekday",
                    "weekday",
                    weekday,
                )
            })?;
            add(slf, 5, token, i64::from(weekday))
        })();
        result.map_err(|error| edit_error(slf, "Configs.add_weekday", error))
    }
    /// Remove a weekday token and return whether it existed.
    ///
    /// :param token: A nonempty str; removal is case-insensitive. Real str subclasses use their stored text.
    /// :returns: True if the token was removed, or False if it was absent.
    /// The removal affects this configuration only.
    fn del_weekday(slf: &Bound<'_, Self>, token: &Bound<'_, PyAny>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.del_weekday")?;
        let result: PyResult<bool> = remove(slf, 5, token);
        result.map_err(|error| edit_error(slf, "Configs.del_weekday", error))
    }

    /// Return a copy of the vocabulary for clock units.
    ///
    /// Values are 0 for hours, 1 for minutes and 2 for seconds.
    ///
    /// Keys are stored in lowercase. Mutating the returned container does not change this Configs.
    /// Use add_hms, del_hms, or set_hms to edit its rules.
    #[getter(hms)]
    fn hms_property<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        display(slf, 6)
    }
    /// Add or update a hms token and return True.
    ///
    /// :param token: A nonempty str, normalized to lowercase; real str subclasses use their stored text.
    /// :param flag: 0 for hours, 1 for minutes, or 2 for seconds.
    /// The token is recognized in lowercase, uppercase, and titlecase.
    /// Conflicts between recognized case forms are rejected; overlap with jump is allowed.
    /// Numeric arguments must be integers; floats and out-of-range values are rejected.
    /// Changes affect this configuration only; copied configurations remain independent.
    fn add_hms(
        slf: &Bound<'_, Self>,
        token: &Bound<'_, PyAny>,
        flag: &Bound<'_, PyAny>,
    ) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.add_hms")?;
        let result: PyResult<bool> = (|| {
            validate_token_type(token)?;
            let flag = c_int(flag)?;
            add(slf, 6, token, i64::from(flag))
        })();
        result.map_err(|error| edit_error(slf, "Configs.add_hms", error))
    }
    /// Remove a hms token and return whether it existed.
    ///
    /// :param token: A nonempty str; removal is case-insensitive. Real str subclasses use their stored text.
    /// :returns: True if the token was removed, or False if it was absent.
    /// The removal affects this configuration only.
    fn del_hms(slf: &Bound<'_, Self>, token: &Bound<'_, PyAny>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.del_hms")?;
        let result: PyResult<bool> = remove(slf, 6, token);
        result.map_err(|error| edit_error(slf, "Configs.del_hms", error))
    }

    /// Return a copy of the vocabulary for AM and PM.
    ///
    /// Values are 0 for AM and 1 for PM.
    ///
    /// Keys are stored in lowercase. Mutating the returned container does not change this Configs.
    /// Use add_ampm, del_ampm, or set_ampm to edit its rules.
    #[getter(ampm)]
    fn ampm_property<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        display(slf, 7)
    }
    /// Add or update a ampm token and return True.
    ///
    /// :param token: A nonempty str, normalized to lowercase; real str subclasses use their stored text.
    /// :param flag: 0 for AM or 1 for PM.
    /// The token is recognized in lowercase, uppercase, and titlecase.
    /// Conflicts between recognized case forms are rejected; overlap with jump is allowed.
    /// Numeric arguments must be integers; floats and out-of-range values are rejected.
    /// Changes affect this configuration only; copied configurations remain independent.
    fn add_ampm(
        slf: &Bound<'_, Self>,
        token: &Bound<'_, PyAny>,
        flag: &Bound<'_, PyAny>,
    ) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.add_ampm")?;
        let result: PyResult<bool> = (|| {
            validate_token_type(token)?;
            let flag = c_int(flag)?;
            add(slf, 7, token, i64::from(flag))
        })();
        result.map_err(|error| edit_error(slf, "Configs.add_ampm", error))
    }
    /// Remove a ampm token and return whether it existed.
    ///
    /// :param token: A nonempty str; removal is case-insensitive. Real str subclasses use their stored text.
    /// :returns: True if the token was removed, or False if it was absent.
    /// The removal affects this configuration only.
    fn del_ampm(slf: &Bound<'_, Self>, token: &Bound<'_, PyAny>) -> PyResult<bool> {
        let _edit = edit(slf, "Configs.del_ampm")?;
        let result: PyResult<bool> = remove(slf, 7, token);
        result.map_err(|error| edit_error(slf, "Configs.del_ampm", error))
    }
}
/// Register Configs and the lifecycle boundary methods.
pub(crate) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_class::<Configs>()?;
    let globals = PyDict::new(module.py());
    globals.set_item("Configs", module.py().get_type::<Configs>())?;
    globals.set_item("_bool_option", module.getattr("_bool_option")?)?;
    globals.set_item("parserinfo", crate::interop::parserinfo_type(module.py())?)?;
    globals.set_item("__name__", "rstimes.parser")?;
    let code = std::ffi::CString::new(BOUNDARY)
        .map_err(|e| crate::error_context::runtime(e.to_string()))?;
    module.py().run(&code, Some(&globals), None)?;
    module.add_function(wrap_pyfunction!(_restore_configs, module)?)?;
    Ok(())
}
const BOUNDARY: &str = r####"from rstimes import errors
class _Boundary:
    @classmethod
    def from_parserinfo(cls, info):
        'Copy vocabulary and calendar-order flags from dateutil parserinfo.\n\nRequires optional python-dateutil; install rsTimes[dateutil] and restart Python.\n\nParameters\n----------\ninfo : dateutil.parser.parserinfo\n    An instance or real subclass supplying the vocabulary and ordering flags.\n    Custom parsing methods and internal parserinfo caches are not copied.\n\nReturns\n-------\nConfigs\n    An independent configuration using the imported rules.\n\nRaises\n------\nImportError\n    python-dateutil is not installed; install rsTimes[dateutil] and restart Python.\nTypeError\n    The source is not a parserinfo instance or a non-None vocabulary table\n    has an unsupported outer container, or an ordering flag is not a Python\n    bool or NumPy boolean scalar. Integers such as 0 and 1, text and other\n    truth-value objects are not accepted. The message identifies the field.\nConfigError\n    A token, mapped value or cross-table combination is invalid.\nOverflowError\n    A numeric configuration value exceeds the supported integer range.\n\nNotes\n-----\nJUMP, PERTAIN and UTCZONE accept list, tuple or set; TZOFFSET accepts dict.\nMONTHS, WEEKDAYS, HMS and AMPM accept list or tuple. Real subclasses of these\ncontainers are accepted. None leaves that table empty; it does not restore\nits default vocabulary. Other outer types, including generators and empty\ncontainers of the wrong type, raise TypeError before iteration.\n\nEach source table is read once in its established order. A string row is one\ncomplete alias. Existing alias collections, value ranges, case variants and\nconflict checks apply. The imported configuration does not depend on later\nchanges to the source. TZOFFSET values are UTC offsets in seconds.\n\nExamples\n--------\n>>> from dateutil.parser import parserinfo\n>>> from rstimes import Configs\n>>> cfg = Configs.from_parserinfo(parserinfo(dayfirst=True))\n>>> cfg.dayfirst\nTrue\n'
        try:
            if parserinfo is None:
                error = ImportError(
                    "dateutil integration requires python-dateutil; install rstimes[dateutil]"
                )
                # The normal failure boundary completes args with public context.
                error.msg = None
                raise errors._own_error(error, "info", info)
            if not issubclass(type(info), parserinfo):
                raise errors._own_error(TypeError("must be a dateutil.parser.parserinfo instance"), "info", info)
            def source(name, flag=False):
                try:
                    value = getattr(info, name)
                except Exception as error:
                    raise errors._location_error(errors._external_error(error), "", "reading info." + name)
                if not flag:
                    return value
                return _bool_option(value, "Configs.from_parserinfo", "info." + name)
            cfg = cls(yearfirst=source('yearfirst', True), dayfirst=source('dayfirst', True))
            cfg.clear_settings()
            def table(name, accepted, description, destination, conversion):
                value = source(name)
                if value is None:
                    return
                if not issubclass(type(value), accepted):
                    raise errors._own_error(TypeError("must be " + description + "; got " + errors._preview(value)), "info." + name, value)
                try:
                    incoming = conversion(value)
                except Exception as error:
                    raise errors._location_error(errors._external_error(error), "", "reading info." + name)
                try:
                    getattr(cfg, destination)(incoming)
                except Exception as error:
                    errors._raise_argument_context(error, "", "info." + name, value)
            def word(value):
                return str.__str__(value) if type(value) is not str and issubclass(type(value), str) else value
            def words(value):
                return {token if type(token) is str else word(token) for token in value}
            def offsets(value):
                # Retain the actual source dictionary-copy protocol once;
                # only then prepare keys for this library's destination table.
                incoming = dict(value)
                return {(token if type(token) is str else word(token)): number
                        for token, number in incoming.items()}
            def rows(value, offset):
                return {(token if type(token) is str else word(token)): i + offset for i, row in enumerate(value)
                        for token in ((row,) if issubclass(type(row), str) else row)}
            table('JUMP', (list, tuple, set), 'a list, tuple, set or None', 'set_jump', words)
            table('PERTAIN', (list, tuple, set), 'a list, tuple, set or None', 'set_pertain', words)
            table('UTCZONE', (list, tuple, set), 'a list, tuple, set or None', 'set_utc', words)
            table('TZOFFSET', (dict,), 'a dict or None', 'set_tzoffset', offsets)
            table('MONTHS', (list, tuple), 'a list, tuple or None', 'set_month', lambda v: rows(v, 1))
            table('WEEKDAYS', (list, tuple), 'a list, tuple or None', 'set_weekday', lambda v: rows(v, 0))
            table('HMS', (list, tuple), 'a list, tuple or None', 'set_hms', lambda v: rows(v, 0))
            table('AMPM', (list, tuple), 'a list, tuple or None', 'set_ampm', lambda v: rows(v, 0))
            return cfg
        except Exception as error:
            errors._raise_argument_context(error, "Configs.from_parserinfo", "arguments", None)
setattr(Configs, "from_parserinfo", vars(_Boundary)["from_parserinfo"])
"####;
