//! Necessary host timezone protocol shared by explicit Python exits.
use crate::pydt;
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{
    PyDateTime, PyDelta, PyDict, PyString, PyType, PyWeakrefMethods, PyWeakrefReference,
};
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
    let carrier = pydt::wall_carrier(py, fields, zone)?;
    let local = if pydt::is_exact_zoneinfo(zone) {
        static FROMUTC: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
        let descriptor = crate::python_cache::get_or_prepare(&FROMUTC, py, || {
            zone.get_type()
                .getattr("fromutc")
                .map(Bound::unbind)
                .map_err(crate::error_context::external)
        })?;
        descriptor.bind(py).call1((zone, carrier))
    } else {
        zone.call_method1("fromutc", (carrier,))
    }
    .map_err(crate::error_context::external)?;
    let local = local.cast_into::<PyDateTime>()?;
    let f = pydt::parts(&local);
    let offset = crate::epoch::offset_us(&pydt::utc_offset(&local)?)?.ok_or_else(|| {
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
            exact_zoneinfo: pydt::is_exact_zoneinfo(zone),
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
            exact_zoneinfo: pydt::is_exact_zoneinfo(zone),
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
        Ok((
            fields,
            pydt::wall_carrier(self.zone.py(), fields, self.zone)?,
        ))
    }

    fn scalar_offsets(&self, wall: i128) -> PyResult<Option<(i64, i64)>> {
        let (_, carrier) = self.carrier(wall)?;
        let offsets = pydt::regional_offsets(&carrier, self.zone)?;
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
            let back = pydt::roundtrip_offset(carrier, zone, offset)?;
            Ok(&pydt::parts(back.cast::<pyo3::types::PyDateTime>()?) == fields)
        };
        let a = valid(before)?;
        let b = if self.scalar && (before == after || a && pydt::uses_builtin_fromutc(zone)?) {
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
        if CALENDAR && !self.exact_zoneinfo && !pydt::standard_region(zone)? {
            let (offsets, candidates) = Self::custom_calendar_probe(wall, &fields, &carrier, zone)?;
            self.latest.set(Some(ScalarOffsets {
                wall_us: wall.div_euclid(1000),
                offsets,
            }));
            return Ok(candidates);
        }
        let offsets = pydt::regional_offsets(&carrier, zone)?;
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
        if CALENDAR || self.exact_zoneinfo || pydt::standard_region(zone)? {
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
            && !pydt::standard_region(self.zone)?
        {
            let (fields, carrier) = self.carrier(selected.wall)?;
            let offset = i64::try_from((selected.wall - selected.instant) / 1000)
                .map_err(|_| crate::error_context::overflow("regional boundary offset overflow"))?;
            let back = pydt::roundtrip_offset(&carrier, self.zone, offset)?;
            if pydt::parts(back.cast::<PyDateTime>()?) != fields {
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
        let (last, first) = pydt::gap_edges(us, after - before, self.zone)?;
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
            return match text.to_str()? {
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

    policy.nonexistent = (|| {
        if let Ok(text) = nonexistent.cast::<PyString>() {
            return match text.to_str()? {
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
            let entries = self.entries.lock().map_err(|_| {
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
            let mut entries = self.entries.lock().map_err(|_| {
                crate::error_context::runtime("timezone origin cache lock poisoned")
            })?;
            let discarded =
                if let Some(index) = entries.iter().position(|entry| entry.identity == identity) {
                    entries.remove(index)
                } else if entries.len() == 128 {
                    entries.pop_front()
                } else {
                    None
                };
            entries.try_reserve(1).map_err(|_| {
                pyo3::exceptions::PyMemoryError::new_err("timezone origin cache allocation failed")
            })?;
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
    if !pydt::is_zoneinfo_instance(value) {
        return Ok(None);
    }
    let py = value.py();
    let base = pydt::zoneinfo_class(py)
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
    pydt::zoneinfo_key(value)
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
