//! Native parser rules with independent Python configuration snapshots.
mod api;
mod edit;
mod slot;
mod state;

use super::fields::{ParseResult, Rule, RuleLookup};
use super::zones::{self, RegisteredZone, ZoneRegistry};
#[cfg(Py_GIL_DISABLED)]
use edit::edit_error;

#[cfg(Py_GIL_DISABLED)]
use pyo3::ffi;
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::PyString;
use rstimes_core::parser::rules::{
    Classification, FormattedRules, Namespace, Owner, RuleOwners, default_classify, default_lookup,
    longest_word, namespace_value, rule_namespace,
};
pub(crate) use rstimes_core::parser::rules::{NativeRegion, NativeRules, default_calendar_name};
use std::sync::{Arc, LazyLock, OnceLock};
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
    owners: &'a RuleOwners,
    zones: Option<&'a ZoneRegistry>,
    flags: (bool, bool),
}

impl super::core::Recognition for NativeView<'_> {
    type Region = Arc<RegisteredZone>;
    fn flags(&self) -> (bool, bool) {
        self.flags
    }
    fn has_regions(&self) -> bool {
        self.zones.is_some()
    }
    fn may_match_region(&self, token: &[u32]) -> bool {
        NativeView::may_match_region(self, token)
    }
    fn region(&self, token: &[u32]) -> Option<Self::Region> {
        self.zones?.get(token).cloned()
    }
    fn region_key(region: &Self::Region) -> &str {
        &region.key
    }
}

/// One formatted call's immutable rules. Defaults borrow process-owned tables;
/// explicit Configs retain their own snapshot so later edits detach normally.
pub(crate) struct FormatRules {
    owners: RuleOwners,
    zones: Option<Arc<ZoneRegistry>>,
    flags: (bool, bool),
}

impl FormatRules {
    fn capture(cfg: &Configs) -> Self {
        Self {
            owners: cfg.owners.clone(),
            zones: cfg.zones.clone(),
            flags: cfg.flags(),
        }
    }

    /// Reuse the original native-view contract without cloning default owners.
    pub(crate) fn native_view(&self) -> NativeView<'_> {
        NativeView {
            owners: &self.owners,
            zones: self.zones.as_deref(),
            flags: self.flags,
        }
    }

    /// Validate Configs as before; only the immutable default path is borrowed.
    pub(crate) fn prepare(value: Option<&Bound<'_, PyAny>>) -> PyResult<Self> {
        if let Some(value) = value.filter(|v| !v.is_none()) {
            let cfg = read(value.cast::<Configs>().map_err(|_| {
                crate::error_context::type_error("cfg must be a Configs instance or None")
            })?)?;
            Ok(Self::capture(&cfg))
        } else {
            Ok(Self {
                owners: RuleOwners::default(),
                zones: None,
                flags: (true, false),
            })
        }
    }
}
impl FormattedRules for FormatRules {
    type Region = Arc<RegisteredZone>;
    fn word(&self, rule: Rule, input: &[u32]) -> Option<(i32, usize)> {
        longest_word(&self.owners, rule, input)
    }
    fn region(&self, input: &[u32]) -> Option<(Self::Region, usize)> {
        self.zones.as_ref()?.longest(input)
    }
    fn available(region: &Self::Region) -> bool {
        region.object.is_some()
    }
}

impl NativeView<'_> {
    pub(crate) fn classify(&self, token: &[u32]) -> Option<Classification> {
        self.owners.classify(token)
    }
    pub(crate) fn may_match_region(&self, token: &[u32]) -> bool {
        self.zones
            .is_some_and(|zones| zones.may_match_region(token))
    }
    /// Query immutable native rules without a lock or Python container.
    pub(crate) fn get(&self, rule: Rule, token: &[u32]) -> i32 {
        namespace_value(&self.owners[rule_namespace(rule)], rule, token)
    }
}

/// Immutable library vocabulary, requiring no Python Configs instance.
/// User-provided configurations borrow their immutable native rule data.
pub(super) struct DefaultView;
impl RuleLookup for DefaultView {
    fn classify(&self, token: &[u32]) -> Option<Classification> {
        default_classify(token)
    }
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
    fn may_match_region(&self, _token: &[u32]) -> bool {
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
    fn classify(&self, token: &[u32]) -> Option<Classification> {
        NativeView::classify(self, token)
    }
    fn query(&mut self, rule: Rule, token: &[u32]) -> ParseResult<i32> {
        Ok(self.get(rule, token))
    }
}
/// Editable token vocabulary and date-order defaults for rsTimes parsers.
///
/// Starts with multilingual month, weekday, clock-unit, AM/PM, and timezone
/// rules. Customize token tables with the add_*, del_*, and set_* methods,
/// then pass the Configs instance to parse_str, parse, parse_to_epoch, or
/// container parse methods.
///
/// Parameters
/// ----------
/// yearfirst : bool, default True
///     Prefer a leading year in ambiguous numeric dates (for example,
///     24/05/06). Booleans only.
/// dayfirst : bool, default False
///     Prefer day before month in ambiguous numeric dates (with
///     yearfirst=True, selects Y/D/M). Booleans only.
///
/// Returns
/// -------
/// Configs
///     A new independently editable parser configuration with default
///     multilingual rules.
///
/// Raises
/// ------
/// TypeError
///     yearfirst or dayfirst is not a bool.
///
/// Notes
/// -----
/// Configs is final and cannot be subclassed. Ordering flags (yearfirst and
/// dayfirst) are fixed at creation and read-only; create a new Configs for
/// different defaults or override them per parse call. Calling __init__
/// again leaves an existing configuration unchanged.
///
/// Property accessors (such as cfg.month or cfg.tzone) return independent
/// copies; mutating them does not edit cfg. Word tokens are stored in
/// lowercase and matched in lowercase, uppercase, and titlecase. Jump words
/// may overlap other tables; conflicts between non-jump tables raise
/// ConfigError. Regional timezone names registered with add_tzone are exact,
/// case-sensitive ZoneInfo keys.
///
/// copy.copy, copy.deepcopy, and pickle round trips produce independent
/// configurations. Concurrent read-only parsing is supported across threads;
/// finish edits before sharing an instance across threads, or overlapping
/// edits and reads may raise RuntimeError.
///
/// Examples
/// --------
/// >>> from rstimes import Configs, parse_str
/// >>> cfg = Configs()
/// >>> cfg.add_month("harvest", 10)
/// True
/// >>> parse_str("7 harvest 2024", cfg=cfg).isoformat()
/// '2024-10-07T00:00:00'
#[pyclass(module = "rstimes.parser", immutable_type)]
pub(crate) struct Configs {
    owners: RuleOwners,
    cache: ConfigCache,
    #[cfg(Py_GIL_DISABLED)]
    editor: OnceLock<Arc<AtomicPtr<ffi::PyThreadState>>>,
    yearfirst: bool,
    dayfirst: bool,
    zones: Option<Arc<ZoneRegistry>>,
}
type DisplayEntry = Option<(Owner, Py<PyAny>)>;
#[cfg(not(Py_GIL_DISABLED))]
type DisplayCache = Box<[DisplayEntry; 8]>;
#[cfg(Py_GIL_DISABLED)]
type DisplayCache = Arc<Mutex<[DisplayEntry; 8]>>;

/// Display containers are needed only when a property is accessed or edited.
/// Construction and reset leave them unallocated on both interpreter builds.
type ConfigCache = LazyLock<DisplayCache>;

fn new_display_cache() -> ConfigCache {
    LazyLock::new(new_display_slots)
}

fn new_display_slots() -> DisplayCache {
    #[cfg(not(Py_GIL_DISABLED))]
    {
        Box::new(std::array::from_fn(|_| None))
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
fn read<'py>(receiver: &Bound<'py, Configs>) -> PyResult<PyRef<'py, Configs>> {
    let cfg = receiver.try_borrow().map_err(|_| editing_conflict())?;
    #[cfg(Py_GIL_DISABLED)]
    {
        let editor = cfg
            .editor
            .get()
            .map_or(std::ptr::null_mut(), |e| e.load(Ordering::Acquire));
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
            .get_or_init(|| Arc::new(AtomicPtr::new(std::ptr::null_mut())))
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
fn empty_owners() -> RuleOwners {
    // Empty tables have the same copy-on-write semantics as library defaults.
    static EMPTY: OnceLock<RuleOwners> = OnceLock::new();
    EMPTY
        .get_or_init(|| RuleOwners::from(std::array::from_fn(|_| Namespace::default())))
        .clone()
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
            editor: OnceLock::new(),
            yearfirst: false,
            dayfirst: false,
            zones: None,
        }
    }
    /// Share immutable rules; subsequent edits detach only the changed namespace.
    fn independent(&self) -> Self {
        Self {
            owners: self.owners.clone(),
            cache: new_display_cache(),
            #[cfg(Py_GIL_DISABLED)]
            editor: OnceLock::new(),
            yearfirst: self.yearfirst,
            dayfirst: self.dayfirst,
            zones: self.zones.clone(),
        }
    }
    /// Return ordering flags independently of overridden Python attributes.
    fn flags(&self) -> (bool, bool) {
        (self.yearfirst, self.dayfirst)
    }
    /// Obtain ordinary native recognition storage.
    pub(super) fn native_view(&self) -> NativeView<'_> {
        NativeView {
            owners: &self.owners,
            zones: self.zones.as_deref(),
            flags: self.flags(),
        }
    }
    /// Freeze only native recognition data; never retain a ZoneInfo in workers.
    pub(super) fn native_snapshot(&self) -> NativeRules {
        let regions = self
            .zones
            .iter()
            .flat_map(|zones| zones.iter())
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
        NativeRules::from_owners(self.owners.clone(), regions, self.flags())
    }
}
/// Register Configs and the lifecycle boundary methods.
pub(crate) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_class::<Configs>()?;
    slot::verify(module.py())?;
    module.add_function(wrap_pyfunction!(state::_restore_configs, module)?)?;
    Ok(())
}

/// Borrow the live rules for a scalar native scan.
#[inline]
pub(super) fn with_scalar_rules<T>(
    receiver: &Bound<'_, Configs>,
    scan: impl FnOnce(&mut NativeView<'_>) -> T,
) -> PyResult<T> {
    // The host scan can materialize a Python error. Release the borrow first.
    let snapshot = {
        let cfg = read(receiver)?;
        FormatRules::capture(&cfg)
    };
    Ok(scan(&mut snapshot.native_view()))
}

/// Freeze a separate Configs for resolving an Expr's default against its snapshot.
pub(super) fn freeze_expression_config(receiver: &Bound<'_, Configs>) -> PyResult<Configs> {
    Ok(read(receiver)?.independent())
}

/// Freeze native recognition data after checking for concurrent editing.
pub(crate) fn read_rules(receiver: &Bound<'_, Configs>) -> PyResult<NativeRules> {
    Ok(read(receiver)?.native_snapshot())
}
