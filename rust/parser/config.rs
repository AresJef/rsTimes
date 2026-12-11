//! Native parser rules with independent Python configuration snapshots.
mod api;
mod boundary;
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
use pyo3::types::{PyDict, PyString};
use rstimes_core::parser::rules::{
    FormattedRules, Namespace, Owner, default_lookup, defaults, longest_region, longest_word,
    namespace_value, rule_namespace,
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
    fn native_view(&self) -> NativeView<'_> {
        NativeView {
            owners: &self.owners,
            zones: &self.zones,
            flags: self.flags(),
        }
    }
    /// Freeze only native recognition data; never retain a ZoneInfo in workers.
    fn native_snapshot(&self) -> NativeRules {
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
    let globals = PyDict::new(module.py());
    globals.set_item("Configs", module.py().get_type::<Configs>())?;
    globals.set_item("_bool_option", module.getattr("_bool_option")?)?;
    globals.set_item("parserinfo", crate::interop::parserinfo_type(module.py())?)?;
    globals.set_item("__name__", "rstimes.parser")?;
    let code = std::ffi::CString::new(boundary::SOURCE)
        .map_err(|e| crate::error_context::runtime(e.to_string()))?;
    module.py().run(&code, Some(&globals), None)?;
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
pub(super) fn freeze_expression_config(receiver: &Bound<'_, Configs>) -> PyResult<Py<Configs>> {
    let cfg = read(receiver)?.independent();
    Py::new(receiver.py(), cfg)
}

/// Freeze native recognition data after checking for concurrent editing.
pub(crate) fn read_rules(receiver: &Bound<'_, Configs>) -> PyResult<NativeRules> {
    Ok(read(receiver)?.native_snapshot())
}
