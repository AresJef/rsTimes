//! Necessary host timezone protocol shared by explicit Python exits.
use crate::epoch::offset_us;
use crate::interop::datetime_parts as parts;
use pyo3::exceptions::PyKeyError;
use pyo3::prelude::*;
use pyo3::sync::{MutexExt, PyOnceLock};
use pyo3::types::{PyDateAccess, PyTimeAccess, PyTzInfo};
use pyo3::types::{
    PyDateTime, PyDelta, PyDict, PyString, PyType, PyWeakrefMethods, PyWeakrefReference,
};
use pyo3::{Borrowed, ffi};
use rstimes_core::zone::policies::{Ambiguous, Nonexistent, Policies};
use rstimes_core::zone::regional::{Candidates, RegionalZone, Resolved};
use rstimes_core::zone::temporal_zone::ZoneError;
use std::cell::Cell;
use std::collections::VecDeque;
use std::sync::Mutex;

const MIN_DATETIME_NS: i128 = -62_135_596_800_000_000_000;
const MAX_DATETIME_NS: i128 = 253_402_300_799_999_999_999;
/// Necessary dynamic protocol carrier, offset and wall value from one conversion.
pub(crate) fn utc_local<'py>(
    ns: i128,
    zone: &Bound<'py, PyAny>,
) -> PyResult<(Bound<'py, PyDateTime>, i64, i128)> {
    let py = zone.py();
    let fields = crate::parser::objects::wide_microsecond_fields(ns.div_euclid(1000))?;
    if !(1..=9999).contains(&fields[0]) {
        return Err(crate::error_context::overflow(
            "this dynamic fromutc protocol requires UTC years 1 through 9999",
        ));
    }
    let carrier = wall_carrier(py, fields, zone)?;
    let local = zone_fromutc(zone, &carrier)?.cast_into::<PyDateTime>()?;
    let f = parts(&local);
    let offset = crate::epoch::offset_us(&utc_offset(&local)?)?.ok_or_else(|| {
        crate::error_context::value_error("fromutc result has no valid UTC offset")
    })?;
    let ordinal = crate::calendar::checked_ordinal(f[0], f[1], f[2])
        .map_err(crate::error_context::overflow)?;
    let wall = (i128::from(ordinal) - 719_163) * 86_400_000_000_000
        + ((i128::from(f[3]) * 60 + i128::from(f[4])) * 60 + i128::from(f[5])) * 1_000_000_000
        + i128::from(f[6]) * 1000;
    if wall - i128::from(offset) * 1000 != ns.div_euclid(1000) * 1000 {
        return Err(crate::error_context::value_error(
            "tzinfo.fromutc() did not preserve the actual instant",
        ));
    }
    Ok((local, offset, wall + ns.rem_euclid(1000)))
}

#[derive(Clone, Copy)]
struct ScalarOffsets {
    wall_us: i128,
    offsets: Option<(i64, i64)>,
}

/// A host-owned timezone. The generic core never receives the Python object itself.
pub(crate) struct HostRegion<'a, 'py, const CALENDAR: bool = false> {
    zone: &'a Bound<'py, PyAny>,
    exact_zoneinfo: bool,
    scalar: bool,
    latest: Cell<Option<ScalarOffsets>>,
}

impl<'a, 'py> HostRegion<'a, 'py> {
    #[inline]
    pub(crate) fn column(zone: &'a Bound<'py, PyAny>) -> Self {
        Self {
            zone,
            exact_zoneinfo: is_exact_zoneinfo(zone),
            scalar: false,
            latest: Cell::new(None),
        }
    }

    pub(crate) fn scalar(zone: &'a Bound<'py, PyAny>) -> Self {
        Self::new_scalar(zone)
    }
}

impl<'a, 'py, const CALENDAR: bool> HostRegion<'a, 'py, CALENDAR> {
    pub(crate) fn new_scalar(zone: &'a Bound<'py, PyAny>) -> Self {
        Self {
            zone,
            exact_zoneinfo: is_exact_zoneinfo(zone),
            scalar: true,
            latest: Cell::new(None),
        }
    }

    #[inline]
    pub(crate) fn is_exact_zoneinfo(&self) -> bool {
        self.exact_zoneinfo
    }

    #[inline(always)]
    fn carrier(&self, wall: i128) -> PyResult<([i64; 7], Bound<'py, PyDateTime>)> {
        let fields = crate::parser::objects::wide_microsecond_fields(wall.div_euclid(1000))?;
        if !(1..=9999).contains(&fields[0]) {
            return Err(crate::error_context::overflow(
                "this regional tzinfo protocol requires years 1 through 9999; naive and fixed-offset dates retain the full unit range",
            ));
        }
        Ok((fields, wall_carrier(self.zone.py(), fields, self.zone)?))
    }

    fn scalar_offsets(&self, wall: i128) -> PyResult<Option<(i64, i64)>> {
        let (_, carrier) = self.carrier(wall)?;
        let offsets = regional_offsets(&carrier, self.zone)?;
        self.latest.set(Some(ScalarOffsets {
            wall_us: wall.div_euclid(1000),
            offsets,
        }));
        Ok(offsets)
    }

    /// Read the fold of a selected scalar occurrence. An offset-free target
    /// leaves the original fold to the caller.
    pub(crate) fn selected_fold(&self, wall: i128, instant: i128) -> PyResult<Option<i32>> {
        let offsets = match self.latest.get() {
            Some(probe) if probe.wall_us == wall.div_euclid(1000) => probe.offsets,
            _ => self.scalar_offsets(wall)?,
        };
        Ok(offsets.map(|(first, second)| {
            i32::from(first != second && wall - instant == i128::from(second) * 1000)
        }))
    }

    // Keep the custom protocol out of the standard column probe.
    #[inline(never)]
    fn custom_candidates(
        &self,
        wall: i128,
        before: i64,
        after: i64,
        fields: &[i64; 7],
        carrier: &Bound<'py, PyDateTime>,
    ) -> PyResult<Candidates> {
        let zone = self.zone;
        // A real custom protocol may not follow ZoneInfo's offset ordering.
        // Validate candidates through the already-consumed offsets, without asking
        // utcoffset a second time for the same probe.
        let valid = |offset| -> PyResult<bool> {
            let back = roundtrip_offset(carrier, zone, offset)?;
            Ok(&parts(back.cast::<pyo3::types::PyDateTime>()?) == fields)
        };
        let a = valid(before)?;
        let b = if self.scalar && (before == after || a && uses_builtin_fromutc(zone)?) {
            false
        } else {
            valid(after)?
        };
        custom_candidates_from_validity(wall, before, after, a, b)
    }
}

pub(crate) fn custom_candidates_from_validity(
    wall: i128,
    before: i64,
    after: i64,
    first_valid: bool,
    second_valid: bool,
) -> PyResult<Candidates> {
    let left = wall - i128::from(before) * 1000;
    let right = wall - i128::from(after) * 1000;
    match (first_valid, second_valid) {
        (true, true) if left != right => Ok(Candidates::Repeated(left.min(right), left.max(right))),
        (true, _) => Ok(Candidates::One(left)),
        (_, true) => Ok(Candidates::One(right)),
        _ if before != after => Ok(Candidates::Gap {
            before: before.min(after),
            after: before.max(after),
        }),
        _ => Err(crate::error_context::value_error(
            "timezone cannot confirm any existing local date",
        )),
    }
}

#[inline]
fn ordered_candidates(wall: i128, before: i64, after: i64) -> Candidates {
    let first = wall - i128::from(before) * 1000;
    if after > before {
        Candidates::Gap { before, after }
    } else if after == before {
        Candidates::One(first)
    } else {
        Candidates::Repeated(first, wall - i128::from(after) * 1000)
    }
}

pub(crate) fn zone_error(error: ZoneError) -> PyErr {
    match error {
        ZoneError::Type(message) => crate::error_context::type_error(message),
        ZoneError::Value(message) => crate::error_context::value_error(message),
        ZoneError::Capacity(message) => crate::error_context::overflow(message),
        ZoneError::Internal(message) => crate::error_context::runtime(message),
    }
}

impl<const CALENDAR: bool> RegionalZone for HostRegion<'_, '_, CALENDAR> {
    type Error = PyErr;

    fn zone_error(error: ZoneError) -> Self::Error {
        zone_error(error)
    }

    fn period_error(error: crate::period::Error) -> Self::Error {
        crate::error_context::period_error(error)
    }

    #[inline]
    fn candidates(&self, wall: i128) -> PyResult<Candidates> {
        let zone = self.zone;
        let (fields, carrier) = self.carrier(wall)?;
        if CALENDAR && !self.exact_zoneinfo && !standard_region(zone)? {
            let (offsets, candidates) = Self::custom_calendar_probe(wall, &fields, &carrier, zone)?;
            self.latest.set(Some(ScalarOffsets {
                wall_us: wall.div_euclid(1000),
                offsets,
            }));
            return Ok(candidates);
        }
        let offsets = regional_offsets(&carrier, zone)?;
        if self.scalar {
            self.latest.set(Some(ScalarOffsets {
                wall_us: wall.div_euclid(1000),
                offsets,
            }));
        }
        let Some((before, after)) = offsets else {
            return if self.scalar {
                Ok(Candidates::One(wall))
            } else {
                Err(crate::error_context::value_error(
                    "timezone cannot provide a valid UTC offset for this local date",
                ))
            };
        };
        if CALENDAR || self.exact_zoneinfo || standard_region(zone)? {
            return Ok(ordered_candidates(wall, before, after));
        }
        self.custom_candidates(wall, before, after, &fields, &carrier)
    }

    fn boundary_candidates(&self, wall: i128) -> PyResult<Candidates> {
        if !self.scalar {
            return self.candidates(wall);
        }
        Ok(match self.scalar_offsets(wall)? {
            Some((before, after)) => ordered_candidates(wall, before, after),
            None => Candidates::One(wall),
        })
    }
    fn validate_boundary(&self, selected: Resolved) -> PyResult<()> {
        if self.scalar
            && self
                .latest
                .get()
                .is_some_and(|probe| probe.offsets.is_some())
            && !self.exact_zoneinfo
            && !standard_region(self.zone)?
        {
            let (fields, carrier) = self.carrier(selected.wall)?;
            let offset = i64::try_from((selected.wall - selected.instant) / 1000)
                .map_err(|_| crate::error_context::overflow("regional boundary offset overflow"))?;
            let back = roundtrip_offset(&carrier, self.zone, offset)?;
            if parts(back.cast::<PyDateTime>()?) != fields {
                return Err(crate::error_context::value_error(
                    "custom timezone cannot confirm the requested period boundary",
                ));
            }
        }
        Ok(())
    }

    fn gap_edges(&self, wall: i128, before: i64, after: i64) -> PyResult<(i128, i128)> {
        let us = i64::try_from(wall.div_euclid(1000))
            .map_err(|_| crate::error_context::overflow("regional local date overflow"))?;
        let (last, first) = gap_edges(us, after - before, self.zone)?;
        Ok(((i128::from(last) + 1) * 1000, i128::from(first) * 1000))
    }

    fn wall(&self, instant: i128) -> PyResult<i128> {
        utc_local(instant, self.zone).map(|(_, _, wall)| wall)
    }

    #[inline]
    fn boundary_wall(&self, aligned: i128, candidate: i128, wall: i128) -> PyResult<i128> {
        if self.scalar && aligned.div_euclid(1000) == candidate.div_euclid(1000) {
            // datetime sees only a microsecond. Scalar operations also retain
            // the wall fields when the equivalent UTC carrier is out of range.
            Ok(wall + (aligned - candidate))
        } else {
            self.wall(aligned)
        }
    }

    fn wall_limits(&self) -> Option<(i128, i128)> {
        self.scalar.then_some((MIN_DATETIME_NS, MAX_DATETIME_NS))
    }
}

/// Decode real host values before handing policies to either column adapter.
pub(crate) fn decode_policies(
    ambiguous: &Bound<'_, PyAny>,
    nonexistent: &Bound<'_, PyAny>,
    expression_mask: bool,
    entry: &str,
) -> PyResult<Policies> {
    let py = ambiguous.py();
    let mut policy = Policies::strict();
    policy.nonexistent = (|| {
        if let Ok(text) = nonexistent.cast::<PyString>() {
            return match crate::error_context::argument_text(text, "nonexistent")? {
                "raise" => Ok(Nonexistent::Raise),
                "NaT" => Ok(Nonexistent::Missing),
                "shift_forward" => Ok(Nonexistent::Forward),
                "shift_backward" => Ok(Nonexistent::Backward),
                _ => Err(crate::error_context::value_error(
                    "nonexistent must be 'raise', 'NaT', 'shift_forward', 'shift_backward' or one timedelta",
                )),
            };
        }
        let delta = nonexistent.cast::<PyDelta>().map_err(|_| {
            crate::error_context::type_error("nonexistent requires a supported policy string or one timedelta")
        })?;
        policy.shift_ns = crate::interop::duration_nanoseconds(nonexistent)?
            .unwrap_or_else(|| crate::numeric_epoch::timedelta_nanoseconds(delta));
        Ok(Nonexistent::Shift)
    })().map_err(|error| crate::error_context::argument(py, error, entry, "nonexistent", nonexistent))?;

    policy.ambiguous = (|| {
        if expression_mask {
            return Ok(Ambiguous::Mask);
        }
        if crate::numeric::is_bool(ambiguous) {
            return Ok(if crate::numeric::boolean(ambiguous)? {
                Ambiguous::First
            } else {
                Ambiguous::Second
            });
        }
        if let Ok(text) = ambiguous.cast::<PyString>() {
            return match crate::error_context::argument_text(text, "ambiguous")? {
                "raise" => Ok(Ambiguous::Raise),
                "NaT" => Ok(Ambiguous::Missing),
                "infer" => Ok(Ambiguous::Infer),
                _ => Err(crate::error_context::value_error(
                    "ambiguous must be 'raise', 'NaT', 'infer', a boolean scalar or an equal-length boolean collection",
                )),
            };
        }
        for (row, item) in ambiguous.try_iter().map_err(crate::error_context::external)?.enumerate() {
            let item = item.map_err(crate::error_context::external)?;
            let choice = crate::numeric::boolean(&item).map_err(|error| {
                crate::error_context::item(py, error, entry, "ambiguous", row, Some(&item), false)
            })?;
            policy.mask.push(u8::from(choice));
        }
        Ok(Ambiguous::Mask)
    })().map_err(|error| crate::error_context::argument(py, error, entry, "ambiguous", ambiguous))?;

    Ok(policy)
}

static ZONE_ORIGIN: PyOnceLock<ZoneOrigins> = PyOnceLock::new();

struct OriginEntry {
    identity: usize,
    owner: Py<PyWeakrefReference>,
    named: bool,
}

struct ZoneOrigins {
    reduce: Py<PyAny>,
    file_error: Py<PyType>,
    entries: Mutex<VecDeque<OriginEntry>>,
}

fn zone_origins(py: Python<'_>, base: &Bound<'_, PyType>) -> PyResult<&'static ZoneOrigins> {
    crate::python_cache::get_or_prepare(&ZONE_ORIGIN, py, || {
        Ok(ZoneOrigins {
            reduce: base.getattr("__reduce__")?.unbind(),
            file_error: py
                .import("pickle")?
                .getattr("PicklingError")?
                .cast_into::<PyType>()?
                .unbind(),
            entries: Mutex::new(VecDeque::new()),
        })
    })
}

impl ZoneOrigins {
    /// Cache only the immutable C origin flag. Live capabilities are checked
    /// before every call. Weak owners prevent lifetime changes and pointer
    /// reuse; identity lookup never executes business hash/equality methods.
    fn named(&self, value: &Bound<'_, PyAny>) -> PyResult<bool> {
        let py = value.py();
        let identity = value.as_ptr() as usize;
        let prior = {
            let entries = self.entries.lock_py_attached(py).map_err(|poisoned| {
                drop(poisoned);
                crate::error_context::runtime("timezone origin cache lock poisoned")
            })?;
            entries
                .iter()
                .rev()
                .find(|entry| entry.identity == identity)
                .map(|entry| (entry.owner.clone_ref(py), entry.named))
        };
        if let Some((owner, named)) = prior
            && owner
                .bind(py)
                .upgrade()
                .is_some_and(|owner| owner.is(value))
        {
            return Ok(named);
        }
        // The original descriptor's file signal precedes _unpickle lookup.
        // No Python call or referent lifetime drop occurs under the cache lock.
        let named = match self.reduce.bind(py).call1((value,)) {
            Ok(_) => true,
            Err(error) if error.is_instance(py, self.file_error.bind(py)) => false,
            Err(error) => return Err(error),
        };
        let owner = PyWeakrefReference::new(value)?.unbind();
        let discarded = {
            let mut entries = self.entries.lock_py_attached(py).map_err(|poisoned| {
                drop(poisoned);
                crate::error_context::runtime("timezone origin cache lock poisoned")
            })?;
            if entries.len() < 128 && entries.try_reserve(1).is_err() {
                drop(entries);
                return Err(pyo3::exceptions::PyMemoryError::new_err(
                    "timezone origin cache allocation failed",
                ));
            }
            let discarded =
                if let Some(index) = entries.iter().position(|entry| entry.identity == identity) {
                    entries.remove(index)
                } else if entries.len() == 128 {
                    entries.pop_front()
                } else {
                    None
                };
            entries.push_back(OriginEntry {
                identity,
                owner,
                named,
            });
            discarded
        };
        drop(discarded);
        Ok(named)
    }
}

/// Only the original exact ZoneInfo type has immutable origin semantics.
#[pyfunction]
pub(crate) fn _zoneinfo_is_named(zone: &Bound<'_, PyAny>) -> PyResult<bool> {
    let py = zone.py();
    let Some(base) = zoneinfo_class(py) else {
        return Ok(false);
    };
    if !crate::py_ffi::exact_type(zone, base) {
        return Ok(false);
    }
    zone_origins(py, base)?.named(zone)
}

/// Prove equivalent named rules for Pddt identity checks.
fn pddt_named_zone_rules(
    value: &Bound<'_, PyAny>,
    base: &Bound<'_, PyType>,
    storage_type: &Bound<'_, PyType>,
) -> PyResult<bool> {
    const NAMES: [&str; 7] = [
        "key",
        "utcoffset",
        "dst",
        "tzname",
        "fromutc",
        "__getattribute__",
        "_unpickle",
    ];
    let py = value.py();
    let class = value.get_type();
    if !class.is(base) {
        let (inherited, storage_descriptor) =
            crate::protocol::inherited_methods(&class, base, &NAMES)?;
        if !inherited {
            return Ok(false);
        }
        if let Some(descriptor) = storage_descriptor {
            if !descriptor.get_type().is(storage_type) {
                return Ok(false);
            }
            let storage = descriptor.call_method1("__get__", (value,))?;
            let storage = storage.cast::<PyDict>()?;
            if !storage.is_empty() {
                for name in NAMES {
                    if storage.contains(name)? {
                        return Ok(false);
                    }
                }
            }
        }
    }
    // The original standard descriptor reports file provenance before doing
    // any _unpickle lookup. The live check above makes that lookup safe too.
    // No object pickle override, private C layout or key-based guess is used.
    zone_origins(py, base)?.named(value)
}

/// A stored key proves rule equality only for reliable live named rules.
/// The outer option preserves the existing region/non-region distinction.
/// File zones and real business overrides remain supported by their host path.
pub(crate) fn reliable_named_key(value: &Bound<'_, PyAny>) -> PyResult<Option<Option<String>>> {
    if !is_zoneinfo_instance(value) {
        return Ok(None);
    }
    let py = value.py();
    let base = zoneinfo_class(py)
        .ok_or_else(|| crate::error_context::runtime("ZoneInfo class is unavailable"))?;
    static STORAGE_TYPE: PyOnceLock<Py<PyType>> = PyOnceLock::new();
    let storage_type = crate::python_cache::get_or_prepare(&STORAGE_TYPE, py, || {
        Ok::<_, PyErr>(
            py.import("types")?
                .getattr("GetSetDescriptorType")?
                .cast_into::<PyType>()?
                .unbind(),
        )
    })?;
    if !pddt_named_zone_rules(value, base, storage_type.bind(py))? {
        return Ok(Some(None));
    }
    zoneinfo_key(value)
}

/// Classify one already-read DST return without projecting away sub-us values.
/// None is unknown (-1); valid zero is 0 and either nonzero sign is 1.
/// The caller retains the return owner, callback timing and error location.
pub(crate) fn daylight_marker(adjustment: &Bound<'_, PyAny>) -> PyResult<i64> {
    if adjustment.is_none() {
        return Ok(-1);
    }
    let duration = adjustment
        .cast::<PyDelta>()
        .map_err(|_| crate::error_context::type_error("dst() must return None or timedelta"))?;
    let nanos = if adjustment.is_exact_instance_of::<PyDelta>() {
        None
    } else {
        crate::interop::duration_nanoseconds(adjustment)?
    };
    let nanos = nanos.unwrap_or_else(|| crate::numeric_epoch::timedelta_nanoseconds(duration));
    if !(-86_400_000_000_000 < nanos && nanos < 86_400_000_000_000) {
        return Err(crate::error_context::value_error(
            "dst() must be strictly between -24 and +24 hours",
        ));
    }
    Ok(i64::from(nanos != 0))
}

pub(crate) static ZONEINFO: PyOnceLock<Py<PyType>> = PyOnceLock::new();
static ZONEINFO_KEY: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
static REGION_OFFSET: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
// Only immutable standard-base descriptors are retained. A mutable child's
// effective bound methods are still read on every qualification.
type RegionMethod = (Py<PyAny>, ffi::PyCFunction);
static REGION_METHODS: PyOnceLock<Option<[RegionMethod; 2]>> = PyOnceLock::new();
static UTC_REGIONS: PyOnceLock<Vec<Py<PyAny>>> = PyOnceLock::new();
static TZINFO_FROMUTC: std::sync::OnceLock<ffi::PyCFunction> = std::sync::OnceLock::new();

pub(crate) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    crate::python_cache::get_or_prepare(&ZONEINFO, module.py(), || -> PyResult<_> {
        Ok(module
            .py()
            .import("zoneinfo")?
            .getattr("ZoneInfo")
            .map_err(crate::error_context::external)?
            .cast_into::<PyType>()?
            .unbind())
    })?;
    crate::python_cache::get_or_prepare(&REGION_OFFSET, module.py(), || -> PyResult<_> {
        let kind = ZONEINFO
            .get(module.py())
            .ok_or_else(|| crate::error_context::runtime("ZoneInfo class is unavailable"))?;
        Ok(kind
            .bind(module.py())
            .getattr("utcoffset")
            .map_err(crate::error_context::external)?
            .unbind())
    })?;
    crate::python_cache::get_or_prepare(&ZONEINFO_KEY, module.py(), || -> PyResult<_> {
        Ok(ZONEINFO
            .get(module.py())
            .ok_or_else(|| crate::error_context::runtime("ZoneInfo class is unavailable"))?
            .bind(module.py())
            .getattr("key")?
            .unbind())
    })?;
    crate::python_cache::get_or_prepare(&UTC_REGIONS, module.py(), || -> PyResult<_> {
        let class = ZONEINFO
            .get(module.py())
            .ok_or_else(|| crate::error_context::runtime("ZoneInfo class is unavailable"))?
            .bind(module.py());
        let mut zones = Vec::with_capacity(4);
        for key in ["UTC", "Etc/UTC", "Etc/GMT", "GMT"] {
            match class.call1((key,)).map_err(crate::error_context::external) {
                Ok(zone) => zones.push(zone.unbind()),
                // Missing tzdata must not prevent naive/fixed-offset use.
                Err(error) if error.is_instance_of::<PyKeyError>(module.py()) => {}
                Err(error) => return Err(error),
            }
        }
        Ok(zones)
    })?;
    let builtin = module
        .py()
        .get_type::<PyTzInfo>()
        .call0()
        .map_err(crate::error_context::external)?
        .getattr("fromutc")
        .map_err(crate::error_context::external)?;
    // SAFETY: builtin is live. Check its actual C function type before
    // reading the function pointer through the CPython API.
    if unsafe { ffi::PyCFunction_Check(builtin.as_ptr()) } == 0 {
        return Err(crate::error_context::runtime(
            "tzinfo.fromutc must be a builtin method",
        ));
    }
    // SAFETY: the checked bound C function is still retained by builtin.
    if let Some(function) = unsafe { ffi::PyCFunction_GetFunction(builtin.as_ptr()) } {
        let _ = TZINFO_FROMUTC.set(function);
    }
    Ok(())
}

#[inline]
pub(crate) fn borrowed_timezone<'a, 'py>(
    value: &'a Bound<'py, PyDateTime>,
) -> Borrowed<'a, 'py, PyAny> {
    // SAFETY: a checked immutable datetime owns its stored zone (or None).
    // The borrow cannot outlive the reference to that datetime.
    unsafe { Borrowed::from_ptr(value.py(), ffi::PyDateTime_DATE_GET_TZINFO(value.as_ptr())) }
}

fn from_us(us: i64) -> PyResult<[i64; 7]> {
    if !(MIN_DATETIME_NS..=MAX_DATETIME_NS).contains(&(i128::from(us) * 1000)) {
        return Err(crate::error_context::overflow(
            "result is outside years 1 through 9999",
        ));
    }
    crate::civil::epoch_microsecond_fields_i64(us).map_err(crate::error_context::overflow)
}

#[inline]
fn vectorcall<'py, const N: usize>(
    method: &Bound<'py, PyAny>,
    args: [&Bound<'py, PyAny>; N],
) -> PyResult<Bound<'py, PyAny>> {
    let pointers = args.map(Bound::as_ptr);
    // SAFETY: caller retains the callable and all N positional arguments through
    // the call. No keyword or scratch slot is advertised. Adopt the new reference
    // exactly once, fetching the Python exception on a null result.
    unsafe {
        Bound::from_owned_ptr_or_err(
            method.py(),
            ffi::PyObject_Vectorcall(method.as_ptr(), pointers.as_ptr(), N, std::ptr::null_mut()),
        )
    }
    .map_err(crate::error_context::external)
}

pub(crate) fn zone_fromutc<'py>(
    zone: &Bound<'py, PyAny>,
    carrier: &Bound<'py, PyDateTime>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = zone.py();
    if is_exact_zoneinfo(zone) {
        static FROMUTC: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
        let descriptor = crate::python_cache::get_or_prepare(&FROMUTC, py, || {
            zone.get_type()
                .getattr("fromutc")
                .map(Bound::unbind)
                .map_err(crate::error_context::external)
        })?;
        vectorcall(descriptor.bind(py), [zone, carrier.as_any()])
    } else {
        zone.call_method1("fromutc", (carrier,))
            .map_err(crate::error_context::external)
    }
}
/// Only exact standard ZoneInfo can prove a date-independent offset with None.
/// CPython's fixed rule is checked once when Configs registers/restores a zone;
/// custom tzinfo and mutable ZoneInfo subtypes must remain dynamic.
pub(crate) fn is_zoneinfo_instance(zone: &Bound<'_, PyAny>) -> bool {
    ZONEINFO.get(zone.py()).is_some_and(|base| {
        // SAFETY: retained actual types belong to the attached interpreter.
        unsafe {
            ffi::PyType_IsSubtype(
                ffi::Py_TYPE(zone.as_ptr()),
                base.bind(zone.py()).as_type_ptr(),
            ) != 0
        }
    })
}

/// Borrow the original retained class for shared native provenance checks.
pub(crate) fn zoneinfo_class(py: Python<'_>) -> Option<&Bound<'_, PyType>> {
    ZONEINFO.get(py).map(|base| base.bind(py))
}

pub(crate) fn is_exact_zoneinfo(zone: &Bound<'_, PyAny>) -> bool {
    ZONEINFO
        .get(zone.py())
        .is_some_and(|base| crate::py_ffi::exact_type(zone, base.bind(zone.py())))
}

pub(crate) fn fixed_zoneinfo_offset(zone: &Bound<'_, PyAny>) -> PyResult<Option<i64>> {
    let py = zone.py();
    let Some(base) = ZONEINFO.get(py) else {
        return Ok(None);
    };
    if !crate::py_ffi::exact_type(zone, base.bind(py)) {
        return Ok(None);
    }
    let offset = if let Some(method) = REGION_OFFSET.get(py) {
        vectorcall(method.bind(py), [zone, py.None().bind(py)])?
    } else {
        zone.call_method1(pyo3::intern!(py, "utcoffset"), (py.None(),))
            .map_err(crate::error_context::external)?
    };
    offset_us(&offset)
}

/// Read a real region's stored key, without a subclass display-property facade.
/// The outer option distinguishes non-regions; a real unkeyed region stays None.
pub(crate) fn zoneinfo_key(zone: &Bound<'_, PyAny>) -> PyResult<Option<Option<String>>> {
    let py = zone.py();
    let Some(base) = ZONEINFO.get(py) else {
        return Ok(None);
    };
    // SAFETY: both retained base and live input type belong to this interpreter.
    if unsafe { ffi::PyType_IsSubtype(ffi::Py_TYPE(zone.as_ptr()), base.bind(py).as_type_ptr()) }
        == 0
    {
        return Ok(None);
    }
    ZONEINFO_KEY
        .get(py)
        .ok_or_else(|| crate::error_context::runtime("ZoneInfo key descriptor is unavailable"))?
        .bind(py)
        .call_method1("__get__", (zone, base.bind(py)))
        .map_err(crate::error_context::external)?
        .extract::<Option<String>>()
        .map(Some)
}

/// Call the stored timezone protocol, bypassing datetime-subclass method overrides.
pub(crate) fn utc_offset<'py>(value: &Bound<'py, PyDateTime>) -> PyResult<Bound<'py, PyAny>> {
    let py = value.py();
    let tz = borrowed_timezone(value);
    if tz.is_none() {
        Ok(py.None().into_bound(py))
    } else if is_exact_zoneinfo(&tz)
        && let Some(method) = REGION_OFFSET.get(py)
    {
        vectorcall(method.bind(py), [&tz, value.as_any()])
    } else {
        tz.call_method1(pyo3::intern!(py, "utcoffset"), (value,))
            .map_err(crate::error_context::external)
    }
}

/// Compare the two regional occurrences using builtin carriers only.
pub(crate) fn regional_offsets(
    value: &Bound<'_, PyDateTime>,
    tz: &Bound<'_, PyAny>,
) -> PyResult<Option<(i64, i64)>> {
    let opposite = PyDateTime::new_with_fold(
        value.py(),
        value.get_year(),
        value.get_month(),
        value.get_day(),
        value.get_hour(),
        value.get_minute(),
        value.get_second(),
        value.get_microsecond(),
        Some(tz.cast::<PyTzInfo>()?),
        !value.get_fold(),
    )?;
    // Exact standard regions have an immutable public method descriptor. Keep
    // subclass attribute lookup on its original protocol path.
    let direct = ZONEINFO
        .get(value.py())
        .filter(|kind| crate::py_ffi::exact_type(tz, kind.bind(value.py())))
        .and_then(|_| REGION_OFFSET.get(value.py()));
    let read_offset = |dt: &Bound<'_, PyDateTime>| -> PyResult<Option<i64>> {
        let result = match direct {
            Some(method) => vectorcall(method.bind(value.py()), [tz, dt.as_any()]),
            None => utc_offset(dt),
        }?;
        offset_us(&result)
    };
    let (first, second) = if value.get_fold() {
        (&opposite, value)
    } else {
        (value, &opposite)
    };
    let Some(before) = read_offset(first)? else {
        return Ok(None);
    };
    Ok(read_offset(second)?.map(|after| (before, after)))
}

/// Whether the resolved live method is datetime's default fromutc.
pub(crate) fn uses_builtin_fromutc(tz: &Bound<'_, PyAny>) -> PyResult<bool> {
    let method = tz
        .getattr(pyo3::intern!(tz.py(), "fromutc"))
        .map_err(crate::error_context::external)?;
    Ok(builtin_fromutc(tz, &method))
}

pub(crate) fn builtin_fromutc(tz: &Bound<'_, PyAny>, method: &Bound<'_, PyAny>) -> bool {
    // SAFETY: only a live, bound C method passes the predicate and receiver test.
    unsafe {
        ffi::PyCFunction_Check(method.as_ptr()) != 0
            && ffi::PyCFunction_GetSelf(method.as_ptr()) == tz.as_ptr()
            && ffi::PyCFunction_GetFunction(method.as_ptr()).is_some_and(|actual| {
                TZINFO_FROMUTC
                    .get()
                    .is_some_and(|base| std::ptr::fn_addr_eq(actual, *base))
            })
    }
}

/// An unmodified ZoneInfo subtype has the same fold rules as its base. Keep
/// custom overrides on the protocol path instead of silently replacing them.
pub(crate) fn standard_region(zone: &Bound<'_, PyAny>) -> PyResult<bool> {
    let Some(base) = ZONEINFO.get(zone.py()) else {
        return Ok(false);
    };
    let base = base.bind(zone.py());
    let actual = zone.get_type();
    if actual.is(base) {
        return Ok(true);
    }
    if !actual.is_subclass(base)? {
        return Ok(false);
    }
    let originals =
        crate::python_cache::get_or_prepare(&REGION_METHODS, zone.py(), || -> PyResult<_> {
            // SAFETY: base is a live type. C methods can be reused only while its
            // public immutable-type flag forbids replacing these definitions.
            if unsafe { ffi::PyType_HasFeature(base.as_type_ptr(), ffi::Py_TPFLAGS_IMMUTABLETYPE) }
                == 0
            {
                return Ok(None);
            }
            let mut methods = Vec::with_capacity(2);
            for name in [
                pyo3::intern!(zone.py(), "fromutc"),
                pyo3::intern!(zone.py(), "utcoffset"),
            ] {
                let Some(descriptor) = crate::protocol::method_definition(base, name.to_str()?)?
                else {
                    return Ok(None);
                };
                // SAFETY: only an exact standard C descriptor can supply reusable
                // code. A custom descriptor remains on the dynamic protocol path.
                if unsafe {
                    ffi::Py_TYPE(descriptor.as_ptr())
                        != std::ptr::addr_of_mut!(ffi::PyMethodDescr_Type)
                } {
                    return Ok(None);
                }
                let bound = descriptor
                    .call_method1("__get__", (zone, &actual))
                    .map_err(crate::error_context::external)?;
                // SAFETY: the public predicate proves the accessor's C-function layout.
                if unsafe { ffi::PyCFunction_Check(bound.as_ptr()) } == 0 {
                    return Ok(None);
                }
                let Some(function) = (unsafe { ffi::PyCFunction_GetFunction(bound.as_ptr()) })
                else {
                    return Ok(None);
                };
                methods.push((descriptor.unbind(), function));
            }
            Ok(methods.try_into().ok())
        })?;
    let Some(originals) = originals else {
        return Ok(false);
    };
    for (name, (_, expected)) in [
        pyo3::intern!(zone.py(), "fromutc"),
        pyo3::intern!(zone.py(), "utcoffset"),
    ]
    .into_iter()
    .zip(originals)
    {
        // Ordinary bound-method lookup is observable: an instance or a dynamic
        // __getattribute__ can override a method inherited unchanged by its class.
        let effective = zone.getattr(name).map_err(crate::error_context::external)?;
        // The builtin C-function family includes CPython's bound C methods;
        // both forms support these public accessors (neither is a Python hook).
        // identity of both function and receiver proves the current binding.
        let original = unsafe {
            ffi::PyCFunction_Check(effective.as_ptr()) != 0
                && ffi::PyCFunction_GetSelf(effective.as_ptr()) == zone.as_ptr()
                && ffi::PyCFunction_GetFunction(effective.as_ptr())
                    .is_some_and(|function| std::ptr::fn_addr_eq(function, *expected))
        };
        if !original {
            return Ok(false);
        }
    }
    Ok(true)
}

/// Reject a regional gap after the caller has already selected its timezone.
pub(crate) fn validate_regional(dt: &Bound<'_, PyDateTime>, tz: &Bound<'_, PyAny>) -> PyResult<()> {
    if regional_offsets(dt, tz)?.is_some_and(|(before, after)| after > before) {
        return Err(crate::error_context::value_error(format!(
            "local time {:04}-{:02}-{:02} {:02}:{:02}:{:02} does not exist in {}; choose an existing local time. fold selects repeated times only",
            dt.get_year(),
            dt.get_month(),
            dt.get_day(),
            dt.get_hour(),
            dt.get_minute(),
            dt.get_second(),
            crate::error_context::preview(tz)?
        )));
    }
    Ok(())
}

/// Strict wall-time validation; None and standard fixed offsets need no work.
pub(crate) fn normalize_local<'py>(value: Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let dt = value.cast::<PyDateTime>()?;
    let tz = borrowed_timezone(dt);
    if ordinary_zone(&tz) {
        return Ok(value);
    }
    if standard_region(&tz)? {
        validate_regional(dt, &tz)?;
    } else if let Some(back) = roundtrip(dt, &tz)?
        && parts(back.cast::<PyDateTime>()?) != parts(dt)
    {
        return Err(crate::error_context::value_error(
            "local time does not exist according to tzinfo.fromutc(); choose an existing local time",
        ));
    }
    Ok(value)
}

/// Native wall-clock microseconds for already validated calendar fields.
pub(crate) fn wall_us(fields: [i64; 7]) -> i64 {
    (crate::calendar::ordinal(fields[0], fields[1], fields[2]) - 719_163) * 86_400_000_000
        + fields[3] * 3_600_000_000
        + fields[4] * 60_000_000
        + fields[5] * 1_000_000
        + fields[6]
}

/// Create a builtin probe; user subclass construction is reserved for the result.
pub(crate) fn wall_carrier<'py>(
    py: Python<'py>,
    fields: [i64; 7],
    tz: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyDateTime>> {
    PyDateTime::new_with_fold(
        py,
        fields[0] as i32,
        fields[1] as u8,
        fields[2] as u8,
        fields[3] as u8,
        fields[4] as u8,
        fields[5] as u8,
        fields[6] as u32,
        Some(tz.cast::<PyTzInfo>()?),
        false,
    )
}

/// Change only a builtin probe's fold; its date fields were already validated.
pub(crate) fn builtin_with_fold<'py>(
    value: &Bound<'py, PyDateTime>,
    fold: bool,
) -> PyResult<Bound<'py, PyDateTime>> {
    let zone = borrowed_timezone(value).cast::<PyTzInfo>()?;
    PyDateTime::new_with_fold(
        value.py(),
        value.get_year(),
        value.get_month(),
        value.get_day(),
        value.get_hour(),
        value.get_minute(),
        value.get_second(),
        value.get_microsecond(),
        Some(&zone),
        fold,
    )
}

/// Standard immutable offsets and None never need local-time existence checks.
#[inline]
pub(crate) fn ordinary_zone(zone: &Bound<'_, PyAny>) -> bool {
    if zone.is_none() || crate::date_input::standard_fixed(zone) {
        return true;
    }
    // Keep canonical UTC objects alive: a from_file() object can advertise an
    // arbitrary key, and key text alone does not prove fixed UTC rules.
    UTC_REGIONS
        .get(zone.py())
        .is_some_and(|zones| zones.iter().any(|known| known.as_ptr() == zone.as_ptr()))
}

/// Check fold sensitivity directly for immutable standard timezone rules.
/// The caller must already have proven that the stored datetime fields are real.
/// Dynamic timezone protocols retain their original replacement path instead.
pub(crate) fn standard_fold_dependent(value: &Bound<'_, PyDateTime>) -> PyResult<Option<bool>> {
    let zone = borrowed_timezone(value);
    if ordinary_zone(&zone) {
        return Ok(Some(false));
    }
    if !standard_region(&zone)? {
        return Ok(None);
    }
    Ok(Some(
        regional_offsets(value, &zone)?.is_some_and(|(before, after)| before != after),
    ))
}

/// Whether native wall fields denote an existing time, using builtin probes.
pub(crate) fn existing_wall(wall: i64, tz: &Bound<'_, PyAny>) -> PyResult<bool> {
    let carrier = wall_carrier(tz.py(), from_us(wall)?, tz)?;
    if standard_region(tz)? {
        return Ok(regional_offsets(&carrier, tz)?.is_none_or(|(before, after)| after <= before));
    }
    Ok(roundtrip(&carrier, tz)?.is_none_or(|back| {
        back.cast::<PyDateTime>()
            .is_ok_and(|dt| parts(dt) == parts(&carrier))
    }))
}

/// Find the exact valid edges of a missing interval; never assume an hour-long gap.
pub(crate) fn gap_edges(wall: i64, gap: i64, tz: &Bound<'_, PyAny>) -> PyResult<(i64, i64)> {
    let mut low = wall
        .checked_sub(gap)
        .ok_or_else(|| crate::error_context::overflow("gap boundary overflow"))?;
    let mut high = wall;
    if !existing_wall(low, tz)? {
        return Err(crate::error_context::value_error(
            "timezone cannot confirm the beginning of a missing interval",
        ));
    }
    while high - low > 1 {
        let middle = low + (high - low) / 2;
        if existing_wall(middle, tz)? {
            low = middle;
        } else {
            high = middle;
        }
    }
    let before = low;
    low = wall;
    high = wall
        .checked_add(gap)
        .ok_or_else(|| crate::error_context::overflow("gap boundary overflow"))?;
    if !existing_wall(high, tz)? {
        return Err(crate::error_context::value_error(
            "timezone cannot confirm the end of a missing interval",
        ));
    }
    while high - low > 1 {
        let middle = low + (high - low) / 2;
        if existing_wall(middle, tz)? {
            high = middle;
        } else {
            low = middle;
        }
    }
    Ok((before, high))
}

/// Perform one standard fromutc round trip without local-time repair recursion.
pub(crate) fn roundtrip<'py>(
    value: &Bound<'py, PyDateTime>,
    tz: &Bound<'py, PyAny>,
) -> PyResult<Option<Bound<'py, PyAny>>> {
    let Some(offset) = offset_us(&utc_offset(value)?)? else {
        return Ok(None);
    };
    roundtrip_offset(value, tz, offset).map(Some)
}

/// Round-trip one candidate using its already consumed, validated offset.
pub(crate) fn roundtrip_offset<'py>(
    value: &Bound<'py, PyDateTime>,
    tz: &Bound<'py, PyAny>,
    offset: i64,
) -> PyResult<Bound<'py, PyAny>> {
    let method = tz
        .getattr(pyo3::intern!(value.py(), "fromutc"))
        .map_err(crate::error_context::external)?;
    roundtrip_method(value, tz, offset, &method)
}

/// Invoke the method retained after offset consumption, without looking it up twice.
pub(crate) fn roundtrip_method<'py>(
    value: &Bound<'py, PyDateTime>,
    tz: &Bound<'py, PyAny>,
    offset: i64,
    method: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let fields = from_us(wall_us(parts(value)) - offset)?;
    // An internal UTC carrier must not invoke a child's public constructor.
    let carrier = PyDateTime::new_with_fold(
        value.py(),
        fields[0] as i32,
        fields[1] as u8,
        fields[2] as u8,
        fields[3] as u8,
        fields[4] as u8,
        fields[5] as u8,
        fields[6] as u32,
        Some(tz.cast::<PyTzInfo>()?),
        false,
    )?;
    let returned = vectorcall(method, [carrier.as_any()])?;
    let dt = returned
        .cast::<PyDateTime>()
        .map_err(|_| crate::error_context::type_error("tzinfo.fromutc() must return a datetime"))?;
    if !borrowed_timezone(dt).is(tz) {
        return Err(crate::error_context::value_error(
            "tzinfo.fromutc() returned a different timezone",
        ));
    }
    Ok(returned)
}

type CalendarProbe = (Option<(i64, i64)>, Candidates);

impl<const CALENDAR: bool> HostRegion<'_, '_, CALENDAR> {
    // Calendar movement observes fold 0 before consulting the opposite fold.
    #[inline(never)]
    pub(crate) fn custom_calendar_probe(
        wall: i128,
        fields: &[i64; 7],
        carrier: &Bound<'_, PyDateTime>,
        zone: &Bound<'_, PyAny>,
    ) -> PyResult<CalendarProbe> {
        let Some(before) = offset_us(&utc_offset(carrier)?)? else {
            return Ok((None, Candidates::One(wall)));
        };
        let method = zone
            .getattr(pyo3::intern!(zone.py(), "fromutc"))
            .map_err(crate::error_context::external)?;
        let back = roundtrip_method(carrier, zone, before, &method)?;
        let back = back.cast::<PyDateTime>()?;
        let same_wall = &parts(back) == fields;
        let first = Candidates::One(wall - i128::from(before) * 1000);
        if same_wall && !back.get_fold() && builtin_fromutc(zone, &method) {
            return Ok((Some((before, before)), first));
        }

        let opposite = builtin_with_fold(carrier, true)?;
        let Some(after) = offset_us(&utc_offset(&opposite)?)? else {
            return Ok((None, Candidates::One(wall)));
        };
        let first_valid = same_wall && offset_us(&utc_offset(back)?)? == Some(before);
        let offsets = Some((before, after));
        if first_valid && before == after {
            return Ok((offsets, first));
        }
        let later = roundtrip_offset(&opposite, zone, after)?;
        let later = later.cast::<PyDateTime>()?;
        let second_valid =
            &parts(later) == fields && offset_us(&utc_offset(later)?)? == Some(after);
        let candidates =
            custom_candidates_from_validity(wall, before, after, first_valid, second_valid)?;
        Ok((offsets, candidates))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn named_origin_is_stable_across_weak_cache_hits() -> PyResult<()> {
        Python::initialize();
        Python::attach(|py| {
            configure(&PyModule::new(py, "_zone_test")?)?;
            let class = py.import("zoneinfo")?.getattr("ZoneInfo")?;
            let utc = class.call1(("UTC",))?;
            let owner = PyWeakrefReference::new(&utc)?;
            assert!(_zoneinfo_is_named(&utc)?);
            assert!(_zoneinfo_is_named(&utc)?);
            assert!(!_zoneinfo_is_named(&py.None().into_bound(py))?);
            let file = py.eval(c"__import__('io').BytesIO(b'TZif' + bytes(35) + b'\\x01\\0\\0\\0\\x04' + bytes(6) + b'UTC\\0')", None, None)?;
            let from_file = class.call_method1("from_file", (file, "UTC"))?;
            assert!(!_zoneinfo_is_named(&from_file)?);
            assert!(!_zoneinfo_is_named(&from_file)?);
            assert!(owner.upgrade().is_some());
            Ok(())
        })
    }
}
