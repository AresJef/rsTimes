//! Owned batch fields and checked final date-buffer materialization.
use crate::epoch::{Parsed, Unit, Zone};
use crate::host_zone::HostRegion;
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::PyBytes;
use std::collections::HashMap;

pub(super) const NS_DAY: i128 = 86_400_000_000_000;
static RESOLVE_ZONE: PyOnceLock<Py<PyAny>> = PyOnceLock::new();

/// Reserve a source-sized output without turning allocation failure into abort.
pub(super) fn vector<T>(count: usize) -> PyResult<Vec<T>> {
    let mut values = Vec::new();
    values.try_reserve_exact(count).map_err(|_| {
        pyo3::exceptions::PyMemoryError::new_err("cannot allocate date-query output")
    })?;
    Ok(values)
}

/// Only built-in lists and tuples have a trustworthy, callback-free length.
/// The live iterator may still grow after a row callback.
pub(super) fn input_vector<T>(data: &Bound<'_, PyAny>, limit: usize) -> PyResult<Vec<T>> {
    if data.is_exact_instance_of::<pyo3::types::PyList>()
        || data.is_exact_instance_of::<pyo3::types::PyTuple>()
    {
        vector(data.len()?.min(limit))
    } else {
        vector(limit.min(16))
    }
}

pub(super) fn reserve_next<T>(values: &mut Vec<T>) -> PyResult<()> {
    values
        .try_reserve(1)
        .map_err(|_| pyo3::exceptions::PyMemoryError::new_err("cannot grow date column"))
}

pub(super) fn standard_zone(zone: &Bound<'_, PyAny>) -> bool {
    zone.is_none()
        || crate::date_input::standard_fixed(zone)
        || crate::host_zone::is_exact_zoneinfo(zone)
}

pub(super) fn standard_source(py: Python<'_>, zone: &Zone) -> bool {
    match zone {
        Zone::Naive | Zone::Offset(_) => true,
        Zone::Object(value) => standard_zone(value.bind(py)),
    }
}

pub(super) fn missing_mask(mask: &mut Option<Vec<u8>>, count: usize, index: usize) -> PyResult<()> {
    try_missing_mask(mask, count, index)
        .map_err(|_| pyo3::exceptions::PyMemoryError::new_err("cannot allocate date-query output"))
}

pub(super) fn try_missing_mask(
    mask: &mut Option<Vec<u8>>,
    count: usize,
    index: usize,
) -> Result<(), std::collections::TryReserveError> {
    if mask.is_none() {
        let mut values = Vec::new();
        values.try_reserve_exact(count)?;
        values.resize(count, 0);
        *mask = Some(values);
    }
    if let Some(mask) = mask {
        mask[index] = 1;
    }
    Ok(())
}

pub(super) fn register_zone_resolver(py: Python<'_>, resolver: Py<PyAny>) {
    let _ = RESOLVE_ZONE.set(py, resolver);
}

// The registered rstimes resolver owns its callback boundaries. Preserve
// its error provenance for both local discovery and pytz normalization.
fn resolve_zone<'py>(py: Python<'py>, zone: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    RESOLVE_ZONE
        .get(py)
        .ok_or_else(|| crate::error_context::runtime("Pddt timezone resolver is not registered"))?
        .bind(py)
        .call1((zone,))
}

pub(super) fn local_zone(py: Python<'_>) -> PyResult<Bound<'_, PyAny>> {
    resolve_zone(py, &pyo3::types::PyString::new(py, "local"))
}

/// Each row holds only native metadata; live Python zones are shared by identity.
#[derive(Clone, Copy)]
pub(super) struct Source {
    pub zone: usize,
    pub instant: bool,
}

#[derive(Hash, PartialEq, Eq)]
enum ZoneKey {
    Named(String),
    Fixed(i64),
}

// Only immutable rules can be indexed across calls into the input iterator.
fn zone_key(py: Python<'_>, zone: &Zone) -> PyResult<Option<ZoneKey>> {
    if let Zone::Object(value) = zone {
        let object = value.bind(py);
        if crate::host_zone::is_exact_zoneinfo(object) {
            return Ok(crate::host_zone::reliable_named_key(object)?
                .flatten()
                .map(ZoneKey::Named));
        }
        if !crate::date_input::standard_fixed(object) {
            return Ok(None);
        }
    }
    Ok(fixed_offset(py, zone)?.map(ZoneKey::Fixed))
}

struct ValidatedPytz {
    // Pin the source for the lifetime of its pointer key.
    _source: Py<PyAny>,
    resolved: Py<PyAny>,
}

pub(super) struct Rows {
    pub values: Vec<Option<i128>>,
    pub sources: Vec<Source>,
    pub zones: Vec<Zone>,
    pub unit: Unit,
    /// Prepared scalar metadata survives broadcasting to zero output rows.
    pub empty_zone: usize,
    pub has_target: bool,
    keys: HashMap<ZoneKey, usize>,
    // Only representatives owned by zones have an identity shortcut.
    identities: HashMap<usize, usize>,
    has_dynamic_zone: bool,
    validated_pytz: HashMap<usize, ValidatedPytz>,
}
impl Rows {
    pub fn new(unit: Unit) -> Self {
        Self {
            values: Vec::new(),
            sources: Vec::new(),
            zones: vec![Zone::Naive],
            unit,
            empty_zone: 0,
            has_target: false,
            keys: HashMap::new(),
            identities: HashMap::new(),
            has_dynamic_zone: false,
            validated_pytz: HashMap::new(),
        }
    }
    pub fn check_capacity(count: usize) -> PyResult<()> {
        if count
            .checked_mul(std::mem::size_of::<Option<i128>>())
            .is_none_or(|n| n > isize::MAX as usize)
        {
            return Err(crate::error_context::overflow(
                "requested date array is too large",
            ));
        }
        Ok(())
    }
    pub fn reserve(&mut self, count: usize) -> PyResult<()> {
        Self::check_capacity(count)?;
        self.values
            .try_reserve_exact(count)
            .map_err(|_| pyo3::exceptions::PyMemoryError::new_err("cannot allocate date values"))?;
        self.sources.try_reserve_exact(count).map_err(|_| {
            pyo3::exceptions::PyMemoryError::new_err("cannot allocate date source metadata")
        })?;
        Ok(())
    }
    #[inline]
    pub fn reserve_next(&mut self) -> PyResult<()> {
        if self.values.len() < self.values.capacity()
            && self.sources.len() < self.sources.capacity()
        {
            return Ok(());
        }
        self.grow_columns()
    }

    #[cold]
    #[inline(never)]
    fn grow_columns(&mut self) -> PyResult<()> {
        reserve_next(&mut self.values)?;
        reserve_next(&mut self.sources)
    }
    pub fn missing(&mut self) -> PyResult<()> {
        self.reserve_next()?;
        self.values.push(None);
        self.sources.push(Source {
            zone: 0,
            instant: false,
        });
        Ok(())
    }
    pub fn push(&mut self, py: Python<'_>, parsed: Parsed, instant: bool) -> PyResult<()> {
        self.unit = self.unit.max(parsed.unit);
        let zone = self.source_zone(py, parsed.zone, self.has_target && instant)?;
        self.reserve_next()?;
        self.values.push(Some(parsed.nanos));
        self.sources.push(Source { zone, instant });
        Ok(())
    }

    fn source_zone(&mut self, py: Python<'_>, mut zone: Zone, discard: bool) -> PyResult<usize> {
        if let Zone::Object(value) = &zone {
            let object = value.bind(py);
            let pointer = value.as_ptr() as usize;
            if let Some(&id) = self.identities.get(&pointer) {
                return Ok(if discard { 0 } else { id });
            }
            // Even already-projected instants must reject unsupported pytz zones.
            if let Some(cached) = self.validated_pytz.get(&pointer) {
                if discard {
                    return Ok(0);
                }
                zone = Zone::Object(cached.resolved.clone_ref(py));
            } else if !crate::date_input::standard_fixed(object)
                && !crate::host_zone::is_zoneinfo_instance(object)
                && crate::localization::loaded_pytz(object)?
            {
                let resolved = resolve_zone(py, object)?;
                // An instant may discard its slot now and need the resolved zone later.
                self.validated_pytz.insert(
                    pointer,
                    ValidatedPytz {
                        _source: value.clone_ref(py),
                        resolved: resolved.clone().unbind(),
                    },
                );
                zone = Zone::Object(resolved.unbind());
            }
        }
        if discard || matches!(zone, Zone::Naive) {
            return Ok(0);
        }
        let key = zone_key(py, &zone)?;
        // A subclass can gain or lose overrides between rows. Preserve the first
        // matching representative even if a later immutable key also matches.
        if key.is_none() || self.has_dynamic_zone {
            for (id, previous) in self.zones.iter().enumerate() {
                if same_zone(py, previous, &zone)? {
                    return Ok(id);
                }
            }
        } else if let Some(id) = key.as_ref().and_then(|key| self.keys.get(key)) {
            return Ok(*id);
        }
        let id = self.zones.len();
        if let Some(key) = key {
            self.keys.insert(key, id);
        } else {
            self.has_dynamic_zone = true;
        }
        if let Zone::Object(value) = &zone {
            self.identities.insert(value.as_ptr() as usize, id);
        }
        reserve_next(&mut self.zones)?;
        self.zones.push(zone);
        Ok(id)
    }
}

/// Fixed zones are prepared once per zone, never once per date.
pub(super) fn fixed_offset(py: Python<'_>, zone: &Zone) -> PyResult<Option<i64>> {
    crate::date_input::fixed_offset(py, zone)
}

pub(super) fn same_zone(py: Python<'_>, a: &Zone, b: &Zone) -> PyResult<bool> {
    match (a, b) {
        (Zone::Naive, Zone::Naive) => Ok(true),
        (Zone::Offset(a), Zone::Offset(b)) => Ok(a == b),
        (Zone::Object(a), Zone::Object(b)) if a.bind(py).is(b.bind(py)) => Ok(true),
        (Zone::Naive, _) | (_, Zone::Naive) => Ok(false),
        _ => {
            let a_key = match a {
                Zone::Object(value) => crate::host_zone::reliable_named_key(value.bind(py))?,
                _ => None,
            };
            let b_key = match b {
                Zone::Object(value) => crate::host_zone::reliable_named_key(value.bind(py))?,
                _ => None,
            };
            match (a_key, b_key) {
                (Some(Some(a)), Some(Some(b))) => return Ok(a == b),
                (Some(_), _) | (_, Some(_)) => return Ok(false),
                (None, None) => {}
            }
            let (a, b) = (fixed_offset(py, a)?, fixed_offset(py, b)?);
            Ok(a.is_some() && a == b)
        }
    }
}

pub(super) use crate::epoch::zone_object;

/// Encode one real date without allowing the reserved pandas missing tick.
pub(super) fn pack_tick(
    nanos: i128,
    unit: Unit,
    lossless: bool,
) -> Result<i64, crate::precision::TickError> {
    let tick = rstimes_core::precision::unit_tick(nanos, unit, !lossless)?;
    if tick == i64::MIN {
        Err(crate::precision::TickError::Capacity)
    } else {
        Ok(tick)
    }
}

/// Build the original output error only after the transform phase succeeds.
pub(super) fn pack_error(
    py: Python<'_>,
    error: crate::precision::TickError,
    entry: &str,
    row: usize,
) -> PyErr {
    let error = match error {
        crate::precision::TickError::Precision => crate::error_context::value_error(
            "cannot preserve this date at the requested unit; choose a finer unit",
        ),
        crate::precision::TickError::Capacity => crate::error_context::overflow(
            "date is outside the requested unit; explicitly choose a coarser unit",
        ),
    };
    crate::error_context::location(py, error, entry, &format!("result[{row}]"))
}

/// Pack only after every row succeeds; reserved NaT cannot swallow a valid value.
pub(super) fn pack<'py>(
    py: Python<'py>,
    values: &[Option<i128>],
    unit: Unit,
    lossless: bool,
    entry: &str,
) -> PyResult<Bound<'py, PyBytes>> {
    let size = values
        .len()
        .checked_mul(8)
        .ok_or_else(|| crate::error_context::overflow("date array is too large"))?;
    PyBytes::new_with(py, size, |bytes| {
        for (i, (value, out)) in values
            .iter()
            .zip(bytes.as_chunks_mut::<8>().0.iter_mut())
            .enumerate()
        {
            let tick = if let Some(ns) = value {
                pack_tick(*ns, unit, lossless).map_err(|error| pack_error(py, error, entry, i))?
            } else {
                i64::MIN
            };
            out.copy_from_slice(&tick.to_ne_bytes());
        }
        Ok(())
    })
}

/// Finish known instants and naive/fixed local fields before final pandas wrapping.
pub(super) fn finish<'py>(
    py: Python<'py>,
    rows: Rows,
    requested: Option<Unit>,
    target: Option<&Bound<'py, PyAny>>,
    entry: &str,
    policy: &super::zones::Policies,
) -> PyResult<(Bound<'py, PyBytes>, &'static str, Py<PyAny>)> {
    finalize::<true>(py, rows, requested, target, entry, Some(policy))
}

/// Expand one already validated tick directly into an independently owned buffer.
pub(super) fn broadcast_tick<'py>(
    py: Python<'py>,
    tick: &Bound<'py, PyBytes>,
    length: usize,
) -> PyResult<Bound<'py, PyBytes>> {
    let tick: &[u8; 8] = tick.as_bytes().try_into().map_err(|_| {
        crate::error_context::runtime("calendar broadcast requires one prepared tick")
    })?;
    let size = length
        .checked_mul(8)
        .ok_or_else(|| crate::error_context::overflow("date array is too large"))?;
    PyBytes::new_with(py, size, |bytes| {
        for row in bytes.as_chunks_mut::<8>().0 {
            row.copy_from_slice(tick);
        }
        Ok(())
    })
}

/// Formatted fractional precision is intentionally reduced only at final output.
pub(super) fn finish_truncated<'py>(
    py: Python<'py>,
    rows: Rows,
    requested: Option<Unit>,
    target: Option<&Bound<'py, PyAny>>,
    entry: &str,
    policy: &super::zones::Policies,
) -> PyResult<(Bound<'py, PyBytes>, &'static str, Py<PyAny>)> {
    finalize::<false>(py, rows, requested, target, entry, Some(policy))
}

/// None selects the strict scalar raise/raise policy without a Python wrapper.
pub(super) fn finalize<'py, const LOSSLESS: bool>(
    py: Python<'py>,
    mut rows: Rows,
    requested: Option<Unit>,
    target: Option<&Bound<'py, PyAny>>,
    entry: &str,
    policy: Option<&super::zones::Policies>,
) -> PyResult<(Bound<'py, PyBytes>, &'static str, Py<PyAny>)> {
    let selected = if let Some(target) = target.filter(|t| !t.is_none()) {
        reserve_next(&mut rows.zones)?;
        rows.zones.push(Zone::Object(target.clone().unbind()));
        rows.zones.len() - 1
    } else {
        let mut selected = None;
        for (value, source) in rows.values.iter().zip(&rows.sources) {
            if value.is_none() {
                continue;
            }
            if let Some(previous) = selected {
                if previous != source.zone {
                    return Err(crate::error_context::value_error(
                        "cannot combine naive dates or different timezones; pass an explicit target tz",
                    ));
                }
            } else {
                selected = Some(source.zone);
            }
        }
        selected.unwrap_or(rows.empty_zone)
    };
    let unit = requested.unwrap_or(rows.unit);
    if let Some(policy) = policy {
        policy.check_len(rows.values.len())?;
    }
    if target.is_none() && selected == 0 && matches!(rows.zones[0], Zone::Naive) {
        return Ok((
            pack(py, &rows.values, unit, LOSSLESS, entry)?,
            unit.name(),
            py.None(),
        ));
    }
    let length = rows.values.len();
    let mut prepared = vector(rows.zones.len())?;
    prepared.extend(rows.zones.iter().map(|zone| {
        let region = match zone {
            Zone::Object(object) => Some(HostRegion::column(object.bind(py))),
            _ => None,
        };
        (None, region)
    }));
    let mut pending = Vec::new();
    // Only non-instant rows reach localization. They must all share one target.
    // Rows with parsed source zones may already have been grouped by named rules.
    let reusable = policy.is_none_or(super::zones::Policies::is_scalar)
        && rows.zones.len() == 2
        && target.is_some_and(|target| !target.is_none())
        && prepared
            .get(selected)
            .and_then(|(_, region)| region.as_ref())
            .is_some_and(HostRegion::is_exact_zoneinfo);
    let strict = rstimes_core::zone::policies::Policies::strict();
    let mut previous_localized = None;
    for (i, (value, source)) in rows.values.iter_mut().zip(&rows.sources).enumerate() {
        let Some(ns) = value else {
            continue;
        };
        if source.instant {
            continue;
        }
        let zone = if source.zone == 0 {
            selected
        } else {
            source.zone
        };
        let (offset, region) = prepared
            .get_mut(zone)
            .ok_or_else(|| crate::error_context::runtime("missing prepared timezone slot"))?;
        let offset = match *offset {
            Some(value) => value,
            None => *offset.insert(fixed_offset(py, &rows.zones[zone])?),
        };
        if let Some(offset) = offset {
            *ns = ns
                .checked_sub(i128::from(offset) * 1000)
                .ok_or_else(|| crate::error_context::overflow("date offset overflow"))?;
        } else {
            if policy.is_some_and(super::zones::Policies::infers) && pending.is_empty() {
                pending = vector(length)?;
                pending.resize(length, None);
            }
            let wall = *ns;
            if let Some((previous_wall, localized)) = previous_localized
                && previous_wall == wall
            {
                *value = localized;
                continue;
            }
            let region = region
                .as_ref()
                .ok_or_else(|| crate::error_context::runtime("missing regional timezone object"))?;
            let localized = match policy {
                Some(policy) => policy.localize(wall, region, unit, i, zone, &mut pending),
                None => strict.localize(wall, region, unit, i, zone, &mut pending),
            }
            .map_err(|error| {
                crate::error_context::location(py, error, entry, &format!("result[{i}]"))
            })?;
            if reusable {
                previous_localized = Some((wall, localized));
            }
            *value = localized;
        }
    }
    if !pending.is_empty() {
        super::zones::infer(&mut rows.values, &pending)?;
    }
    Ok((
        pack(py, &rows.values, unit, LOSSLESS, entry)?,
        unit.name(),
        zone_object(py, &rows.zones[selected])?,
    ))
}

/// Read the virtual attributes in public evaluation order. In particular a
/// reentrant unit getter cannot alter the already captured bytes or geometry.
pub(super) struct Snapshot<'py> {
    pub data: super::InputBytes<'py>,
    pub unit: Bound<'py, pyo3::types::PyString>,
    pub zone: Bound<'py, PyAny>,
}

impl<'py> Snapshot<'py> {
    pub fn read(index: &Bound<'py, PyAny>) -> PyResult<Self> {
        let py = index.py();
        let data = super::buffer::snapshot_ticks(&index.getattr(pyo3::intern!(py, "asi8"))?)?;
        let unit = index.getattr(pyo3::intern!(py, "unit"))?;
        let zone = index.getattr(pyo3::intern!(py, "tz"))?;
        Ok(Self {
            data,
            unit: unit.cast_into()?,
            zone,
        })
    }
}

pub(super) type IntegerColumn<'py> = (
    Bound<'py, pyo3::types::PyByteArray>,
    Bound<'py, pyo3::types::PyByteArray>,
);

/// Nest the private allocation callbacks so all column slices coexist only
/// while unpublished. Owners unwind in reverse order after a successful fill.
macro_rules! integer_table {
    ($py:expr, $rows:expr, [$($name:ident: $width:literal),+], $body:block) => {{
        let mut owners = Vec::new();
        integer_table!(@fill owners, $py, $rows, [$($name: $width),+], $body)?;
        owners.reverse();
        owners
    }};
    (@fill $owners:ident, $py:expr, $rows:expr, [$name:ident: $width:literal $(, $next:ident: $size:literal)*], $body:block) => {{
        let owner = super::buffer::integer_column($py, $rows, $width, |data, mask| {
            let $name = (data, mask);
            integer_table!(@fill $owners, $py, $rows, [$($next: $size),*], $body)
        })?;
        $owners.push(owner);
        Ok::<(), pyo3::PyErr>(())
    }};
    (@fill $owners:ident, $py:expr, $rows:expr, [], $body:block) => { $body };
}
pub(super) use integer_table;
