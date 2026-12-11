//! Host adapter for localization over Pddt's exact positional storage.
use crate::epoch::Unit;
use crate::host_zone::{HostRegion, decode_policies, zone_error};
use pyo3::prelude::*;
use pyo3::types::PyBytes;
use rstimes_core::zone::policies::{Ambiguous, Policies as CorePolicies};
use rstimes_core::zone::regional::RegionalZone;

pub(super) use crate::local_infer::Pending;
pub(super) use rstimes_core::zone::regional::Candidates;

#[pyclass(frozen, module = "rstimes._native", name = "_PddtPolicies")]
pub(super) struct Policies(CorePolicies);

impl Policies {
    pub fn endpoint(&self, end: bool) -> Self {
        Self(self.0.endpoint(end))
    }
    pub fn infers(&self) -> bool {
        self.0.infer()
    }
    pub fn is_scalar(&self) -> bool {
        self.0.is_scalar()
    }
    #[inline]
    pub fn localize(
        &self,
        wall: i128,
        zone: &HostRegion<'_, '_>,
        unit: Unit,
        index: usize,
        zone_id: usize,
        pending: &mut [Option<Pending>],
    ) -> PyResult<Option<i128>> {
        self.0.localize(wall, zone, unit, index, zone_id, pending)
    }
    pub fn check_len(&self, length: usize) -> PyResult<()> {
        if matches!(self.0.ambiguous, Ambiguous::Mask) && self.0.mask.len() != length {
            return Err(crate::error_context::value_error(format!(
                "ambiguous mask length {} does not match data length {length}",
                self.0.mask.len()
            )));
        }
        Ok(())
    }
}

#[pyfunction]
fn _pddt_policies(
    ambiguous: &Bound<'_, PyAny>,
    nonexistent: &Bound<'_, PyAny>,
) -> PyResult<Policies> {
    decode_policies(ambiguous, nonexistent, false, "Pddt").map(Policies)
}

#[pyfunction]
fn _pddt_check_policies(policy: PyRef<'_, Policies>, length: usize) -> PyResult<()> {
    policy.check_len(length)
}

pub(super) fn candidates(wall: i128, zone: &Bound<'_, PyAny>) -> PyResult<Candidates> {
    HostRegion::column(zone).candidates(wall)
}

#[inline]
pub(super) fn localize(
    wall: i128,
    zone: &Bound<'_, PyAny>,
    policy: &Policies,
    unit: Unit,
    index: usize,
    zone_id: usize,
    pending: &mut [Option<Pending>],
) -> PyResult<Option<i128>> {
    policy.localize(
        wall,
        &HostRegion::column(zone),
        unit,
        index,
        zone_id,
        pending,
    )
}

pub(super) fn infer(values: &mut [Option<i128>], pending: &[Option<Pending>]) -> PyResult<()> {
    rstimes_core::zone::policies::complete_inference(values, pending).map_err(zone_error)
}

/// Convert one known instant to wall coordinates without creating a Pddt.
pub(super) fn utc_wall(ns: i128, zone: &Bound<'_, PyAny>, offset: Option<i64>) -> PyResult<i128> {
    if let Some(offset) = offset {
        return Ok(ns + i128::from(offset) * 1000);
    }
    utc_local(ns, zone).map(|(_, _, wall)| wall)
}

pub(super) use crate::host_zone::utc_local;

/// Decode actual UTC instants to local fields; pure fixed offsets avoid carriers.
#[pyfunction]
fn _pddt_wall<'py>(
    py: Python<'py>,
    data: super::buffer::InputBytes<'py>,
    unit: &str,
    zone: &Bound<'py, PyAny>,
    entry: &str,
) -> PyResult<Bound<'py, PyBytes>> {
    let data = data.as_slice()?;
    let unit = crate::epoch::parse_unit(unit)?;
    if !data.len().is_multiple_of(8) {
        return Err(crate::error_context::value_error("invalid date buffer"));
    }
    let object = crate::epoch::Zone::Object(zone.clone().unbind());
    let mut prepared = None;
    let mut values = Vec::with_capacity(data.len() / 8);
    for (index, bytes) in data.as_chunks::<8>().0.iter().enumerate() {
        let mut raw = [0; 8];
        raw.copy_from_slice(bytes);
        let tick = i64::from_ne_bytes(raw);
        if tick == i64::MIN {
            values.push(None);
            continue;
        }
        let result = (|| -> PyResult<i128> {
            let ns = i128::from(tick) * unit.nanos();
            let offset = if let Some(offset) = prepared {
                offset
            } else {
                let offset = super::common::fixed_offset(py, &object)?;
                prepared = Some(offset);
                offset
            };
            utc_wall(ns, zone, offset)
        })()
        .map_err(|e| crate::error_context::location(py, e, entry, &format!("data[{index}]")))?;
        values.push(Some(result));
    }
    super::common::pack(py, &values, unit, true, entry)
}

pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(_pddt_wall, module)?)?;
    module.add_class::<Policies>()?;
    module.add_function(wrap_pyfunction!(_pddt_policies, module)?)?;
    module.add_function(wrap_pyfunction!(_pddt_check_policies, module)?)
}
