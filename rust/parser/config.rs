//! Native parser rules with independent Python configuration snapshots.
mod api;
mod edit;
mod state;

use super::fields::{ParseResult, Rule, RuleLookup};
use super::zones::{self, RegisteredZone, ZoneMap};
#[cfg(Py_GIL_DISABLED)]
use edit::edit_error;

#[cfg(Py_GIL_DISABLED)]
use pyo3::ffi;
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::PyString;
use rstimes_core::parser::rules::{
    Classification, FormattedRules, Namespace, Owner, PrefixIndex, VocabCache, default_classify,
    default_lookup, defaults, longest_word, namespace_value, rule_namespace,
};
pub(crate) use rstimes_core::parser::rules::{NativeRegion, NativeRules, default_calendar_name};
use std::sync::{Arc, LazyLock, OnceLock, Weak};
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
    vocab: &'a VocabCache,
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
    vocab: VocabCache,
    prefix: Option<Arc<OnceLock<PrefixIndex>>>,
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
            vocab: &self.vocab,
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
                vocab: VocabCache::default(),
                prefix: cfg.region_prefix(),
                zones: Some(cfg.zones.clone()),
                flags: cfg.flags(),
            })
        } else {
            Ok(Self {
                owners: None,
                vocab: VocabCache::default(),
                prefix: None,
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
        let zones = self.zones.as_ref()?;
        self.prefix
            .as_ref()?
            .get_or_init(|| PrefixIndex::new(zones))
            .region(zones, input)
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
    fn classify(&mut self, token: &[u32]) -> Option<Classification> {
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
    fn region(&self, _token: &[u32]) -> Option<Self::Region> {
        None
    }
    fn region_key(region: &Self::Region) -> &str {
        &region.key
    }
}

impl RuleLookup for NativeView<'_> {
    fn classify(&mut self, token: &[u32]) -> Option<Classification> {
        self.vocab.classify(self.owners, token)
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
    owners: [Owner; 8],
    cache: ConfigCache,
    #[cfg(Py_GIL_DISABLED)]
    editor: Arc<AtomicPtr<ffi::PyThreadState>>,
    yearfirst: bool,
    dayfirst: bool,
    zones: Arc<ZoneMap>,
}
type DisplayEntry = Option<(Owner, Py<PyAny>)>;
#[cfg(not(Py_GIL_DISABLED))]
type DisplayCache = Box<[DisplayEntry; 8]>;
#[cfg(Py_GIL_DISABLED)]
type DisplayCache = Arc<Mutex<[DisplayEntry; 8]>>;

/// Display containers are needed only when a property is accessed or edited.
/// Construction and reset leave them unallocated on both interpreter builds.
struct ConfigCache {
    display: LazyLock<DisplayCache>,
    vocab: VocabCache,
    prefix: OnceLock<RegionBinding>,
}

impl std::ops::Deref for ConfigCache {
    type Target = DisplayCache;
    fn deref(&self) -> &DisplayCache {
        &self.display
    }
}

impl std::ops::DerefMut for ConfigCache {
    fn deref_mut(&mut self) -> &mut DisplayCache {
        LazyLock::force_mut(&mut self.display)
    }
}

fn new_display_cache() -> ConfigCache {
    ConfigCache {
        display: LazyLock::new(new_display_slots),
        vocab: VocabCache::default(),
        prefix: OnceLock::new(),
    }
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
        let editor = cfg.editor.load(Ordering::Acquire);
        // SAFETY: the current caller is attached to this interpreter. The live
        // thread-state identity cannot be reused while its edit frame is active.
        if !editor.is_null() && editor != unsafe { ffi::PyThreadState_Get() } {
            return Err(editing_conflict());
        }
    }
    Ok(cfg)
}

// A weak identity forces Arc::make_mut to detach without retaining Python
// zone objects. No retired Python value is dropped by the index cache.
struct RegionBinding {
    zones: Weak<ZoneMap>,
    prefix: Arc<OnceLock<PrefixIndex>>,
}

impl Configs {
    fn region_prefix(&self) -> Option<Arc<OnceLock<PrefixIndex>>> {
        if self.zones.is_empty() {
            return None;
        }
        let binding = self.cache.prefix.get_or_init(|| RegionBinding {
            zones: Arc::downgrade(&self.zones),
            prefix: Arc::default(),
        });
        Some(binding.prefix.clone())
    }
}

struct EditGuard<'py>(PyRefMut<'py, Configs>);
impl std::ops::Deref for EditGuard<'_> {
    type Target = Configs;
    fn deref(&self) -> &Configs {
        &self.0
    }
}
impl std::ops::DerefMut for EditGuard<'_> {
    fn deref_mut(&mut self) -> &mut Configs {
        &mut self.0
    }
}
impl Drop for EditGuard<'_> {
    fn drop(&mut self) {
        let cfg: &mut Configs = &mut self.0;
        cfg.cache.vocab.retain_matching(&cfg.owners);
        if let Some(binding) = cfg.cache.prefix.get()
            && !binding
                .zones
                .upgrade()
                .is_some_and(|old| Arc::ptr_eq(&old, &cfg.zones))
        {
            cfg.cache.prefix.take();
        }
    }
}

/// Commit only a short native change; no callback or retired Python Drop inside.
fn write<'py>(receiver: &Bound<'py, Configs>) -> PyResult<EditGuard<'py>> {
    receiver
        .try_borrow_mut()
        .map(EditGuard)
        .map_err(|_| editing_conflict())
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
    // Empty tables have the same copy-on-write semantics as library defaults.
    static EMPTY: OnceLock<[Owner; 8]> = OnceLock::new();
    EMPTY
        .get_or_init(|| std::array::from_fn(|_| Namespace::default()))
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
            editor: Arc::new(AtomicPtr::new(std::ptr::null_mut())),
            yearfirst: false,
            dayfirst: false,
            zones: Arc::new(ZoneMap::new()),
        }
    }
    /// Share immutable rules; subsequent edits detach only the changed namespace.
    fn independent(&self) -> Self {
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
    fn flags(&self) -> (bool, bool) {
        (self.yearfirst, self.dayfirst)
    }
    /// Obtain ordinary native recognition storage.
    pub(super) fn native_view(&self) -> NativeView<'_> {
        NativeView {
            owners: &self.owners,
            vocab: &self.cache.vocab,
            zones: &self.zones,
            flags: self.flags(),
        }
    }
    /// Freeze only native recognition data; never retain a ZoneInfo in workers.
    pub(super) fn native_snapshot(&self) -> NativeRules {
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
/// Register Configs and the lifecycle boundary methods.
pub(crate) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_class::<Configs>()?;
    module.add_function(wrap_pyfunction!(state::_restore_configs, module)?)?;
    Ok(())
}

/// Borrow the live rules for a scalar native scan.
#[inline]
pub(super) fn with_scalar_rules<T>(
    receiver: &Bound<'_, Configs>,
    scan: impl FnOnce(&mut NativeView<'_>) -> T,
) -> PyResult<T> {
    let cfg = read(receiver)?;
    Ok(scan(&mut cfg.native_view()))
}

/// Freeze a separate Configs for resolving an Expr's default against its snapshot.
pub(super) fn freeze_expression_config(receiver: &Bound<'_, Configs>) -> PyResult<Configs> {
    Ok(read(receiver)?.independent())
}

/// Freeze native recognition data after checking for concurrent editing.
pub(crate) fn read_rules(receiver: &Bound<'_, Configs>) -> PyResult<NativeRules> {
    Ok(read(receiver)?.native_snapshot())
}
