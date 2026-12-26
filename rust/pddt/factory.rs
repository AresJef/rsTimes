//! Named factories share native calendar fields and a single final byte buffer.
use super::common::{Rows, broadcast_tick, finish};
use crate::clock::system_nanos;
use crate::epoch::{Unit, Zone};
use pyo3::prelude::*;
use pyo3::types::PyBytes;
use std::time::SystemTime;
#[cfg(test)]
use std::time::UNIX_EPOCH;

/// Read one integer clock value after all parameters and empty-size are known.
#[pyfunction]
fn _pddt_now<'py>(
    py: Python<'py>,
    count: usize,
    unit: &str,
    zone: Option<&Bound<'py, PyAny>>,
    naive: bool,
) -> PyResult<Bound<'py, PyBytes>> {
    let unit = crate::epoch::parse_unit(unit)?;
    let size = count
        .checked_mul(8)
        .filter(|size| *size <= isize::MAX as usize)
        .ok_or_else(|| crate::error_context::overflow("size is too large"))?;
    if count == 0 {
        return Ok(PyBytes::new(py, &[]));
    }
    let mut ns = system_nanos(SystemTime::now());
    if naive {
        let zone = zone.filter(|z| !z.is_none()).ok_or_else(|| {
            crate::error_context::runtime("local clock needs a prepared timezone")
        })?;
        let object = Zone::Object(zone.clone().unbind());
        ns = super::zones::utc_wall(ns, zone, super::common::fixed_offset(py, &object)?)?;
    }
    let tick = i64::try_from(ns.div_euclid(unit.nanos()))
        .ok()
        .filter(|v| *v != i64::MIN)
        .ok_or_else(|| crate::error_context::overflow("clock exceeds the requested unit"))?
        .to_ne_bytes();
    PyBytes::new_with(py, size, |out| {
        for row in out.as_chunks_mut::<8>().0.iter_mut() {
            row.copy_from_slice(&tick);
        }
        Ok(())
    })
}

pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(_pddt_now, module)?)?;
    module.add_function(wrap_pyfunction!(_pddt_numbers, module)?)?;
    module.add_function(wrap_pyfunction!(_pddt_number_buffer, module)?)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn system_clock_integer_sign_and_subsecond_precision() {
        let delta = std::time::Duration::new(1, 123456789);
        assert_eq!(system_nanos(UNIX_EPOCH + delta), 1123456789);
        assert_eq!(system_nanos(UNIX_EPOCH - delta), -1123456789);
    }
}

/// Numeric factories keep their fixed input unit, independently of output unit.
#[derive(Clone, Copy)]
enum Numeric {
    Seconds,
    Micros,
    Timestamp,
    LocalTimestamp,
}
impl Numeric {
    fn parse(value: &str) -> PyResult<Self> {
        match value {
            "seconds" => Ok(Self::Seconds),
            "us" => Ok(Self::Micros),
            "timestamp" => Ok(Self::Timestamp),
            "local_timestamp" => Ok(Self::LocalTimestamp),
            _ => Err(crate::error_context::runtime("unknown numeric factory")),
        }
    }
    fn instant(self) -> bool {
        matches!(self, Self::Timestamp)
    }
}

fn read_number(value: &Bound<'_, PyAny>, kind: Numeric) -> PyResult<Option<i128>> {
    crate::numeric_epoch::read(
        value,
        if matches!(kind, Numeric::Micros) {
            crate::numeric_epoch::Quantity::Microseconds
        } else {
            crate::numeric_epoch::Quantity::Seconds
        },
    )
}
fn float_number(value: f64, kind: Numeric) -> PyResult<Option<i128>> {
    crate::numeric_epoch::float_number(
        value,
        if matches!(kind, Numeric::Micros) {
            crate::numeric_epoch::Quantity::Microseconds
        } else {
            crate::numeric_epoch::Quantity::Seconds
        },
    )
    .map_err(crate::numeric_epoch::error)
}

/// A local timestamp discovers its system zone only upon the first valid value.
struct NumericRows<'a, 'py> {
    rows: super::common::Rows,
    kind: Numeric,
    local: Option<&'a Bound<'py, PyAny>>,
    prepared: Option<(Py<PyAny>, Option<i64>)>,
}
impl<'a, 'py> NumericRows<'a, 'py> {
    fn new(kind: Numeric, local: Option<&'a Bound<'py, PyAny>>) -> Self {
        Self {
            rows: super::common::Rows::new(Unit::Microsecond),
            kind,
            local,
            prepared: None,
        }
    }
    fn push(&mut self, py: Python<'py>, value: Option<i128>) -> PyResult<()> {
        let Some(mut nanos) = value else {
            self.rows.missing()?;
            return Ok(());
        };
        if matches!(self.kind, Numeric::LocalTimestamp) {
            if self.prepared.is_none() {
                let loader = self.local.ok_or_else(|| {
                    crate::error_context::runtime("local timestamp has no zone loader")
                })?;
                let zone = loader.call0()?;
                let object = Zone::Object(zone.clone().unbind());
                let offset = super::common::fixed_offset(py, &object)?;
                self.prepared = Some((zone.unbind(), offset));
            }
            let (zone, offset) = self
                .prepared
                .as_ref()
                .ok_or_else(|| crate::error_context::runtime("local zone is unavailable"))?;
            nanos = super::zones::utc_wall(nanos, zone.bind(py), *offset)?;
        }
        let unit = if matches!(self.kind, Numeric::Micros) || nanos.rem_euclid(1000) == 0 {
            Unit::Microsecond
        } else {
            Unit::Nanosecond
        };
        self.rows.push(
            py,
            crate::epoch::Parsed {
                nanos,
                unit,
                zone: Zone::Naive,
            },
            self.kind.instant(),
        )
    }
}

fn numeric_scalar(value: &Bound<'_, PyAny>) -> PyResult<bool> {
    crate::numeric_epoch::scalar(value)
}

#[pyfunction]
#[expect(
    clippy::too_many_arguments,
    reason = "Prepared numeric factory boundary"
)]
#[pyo3(signature=(data,policy,kind,size=None,column=false,unit=None,target=None,local=None,entry="Pddt",parameter="data",float_column=false))]
fn _pddt_numbers<'py>(
    py: Python<'py>,
    data: &Bound<'py, PyAny>,
    policy: PyRef<'_, super::zones::Policies>,
    kind: &str,
    size: Option<usize>,
    column: bool,
    unit: Option<&str>,
    target: Option<&Bound<'py, PyAny>>,
    local: Option<&Bound<'py, PyAny>>,
    entry: &str,
    parameter: &str,
    float_column: bool,
) -> PyResult<(Bound<'py, PyBytes>, &'static str, Py<PyAny>)> {
    let kind = Numeric::parse(kind)?;
    let requested = unit.map(crate::epoch::parse_unit).transpose()?;
    let mut output = NumericRows::new(kind, local);
    if !column
        && numeric_scalar(data)
            .map_err(|error| crate::error_context::argument(py, error, entry, parameter, data))?
    {
        let count = size.ok_or_else(|| {
            crate::error_context::value_error(
                "a scalar factory input requires size; use [value] for one date",
            )
        })?;
        let value = read_number(data, kind)
            .map_err(|e| crate::error_context::argument(py, e, entry, parameter, data))?;
        let repeat =
            count > 1 && policy.is_scalar() && target.is_none_or(super::common::standard_zone);
        if repeat {
            Rows::check_capacity(count)?;
            output.rows.reserve(1)?;
            output.push(py, value)?;
            let (packed, unit, zone) = finish(py, output.rows, requested, target, entry, &policy)?;
            return Ok((broadcast_tick(py, &packed, count)?, unit, zone));
        }
        // Normalize a scalar once, including its possible local-zone protocol.
        Rows::check_capacity(count)?;
        if count != 0 {
            let mask = policy.check_len(count);
            output.rows.reserve(if mask.is_ok() { count } else { 1 })?;
            output.push(py, value)?;
            mask?;
            let first = output.rows.values[0];
            let source = output.rows.sources[0];
            output.rows.values.resize(count, first);
            output.rows.sources.resize(count, source);
        }
    } else {
        // An unsupported scalar (for example an extended NumPy float) is
        // not a collection just because it lacks an accepted numeric slot.
        if !column && !crate::temporal_operand::has_row_protocol(data) {
            return Err(crate::error_context::argument(
                py,
                crate::error_context::type_error(
                    "expected a supported numeric scalar or collection",
                ),
                entry,
                parameter,
                data,
            ));
        }
        if size.is_some() {
            return Err(crate::error_context::value_error(
                "size must be omitted for a collection input",
            ));
        }
        if data.is_exact_instance_of::<pyo3::types::PyList>()
            || data.is_exact_instance_of::<pyo3::types::PyTuple>()
        {
            output.rows.reserve(data.len()?)?;
        }
        let iter = data.try_iter().map_err(crate::error_context::external)?;
        for (i, value) in iter.enumerate() {
            let value = value
                .map_err(crate::error_context::external)
                .map_err(|e| crate::error_context::item(py, e, entry, parameter, i, None, true))?;
            let number = if float_column && matches!(kind, Numeric::Micros) {
                crate::date_input::floating_missing(&value)
            } else {
                read_number(&value, kind)
            };
            number
                .and_then(|number| output.push(py, number))
                .map_err(|e| {
                    crate::error_context::item(py, e, entry, parameter, i, Some(&value), false)
                })?;
        }
    }
    super::common::finish(py, output.rows, requested, target, entry, &policy)
}

#[pyfunction]
#[expect(
    clippy::too_many_arguments,
    reason = "Homogeneous numeric buffer and ownership metadata"
)]
#[pyo3(signature=(data,storage,mask,policy,kind,unit=None,target=None,local=None,entry="Pddt",parameter="data"))]
fn _pddt_number_buffer<'py>(
    py: Python<'py>,
    data: super::InputBytes<'py>,
    storage: &str,
    mask: Option<&[u8]>,
    policy: PyRef<'_, super::zones::Policies>,
    kind: &str,
    unit: Option<&str>,
    target: Option<&Bound<'py, PyAny>>,
    local: Option<&Bound<'py, PyAny>>,
    entry: &str,
    parameter: &str,
) -> PyResult<(Bound<'py, PyBytes>, &'static str, Py<PyAny>)> {
    let data = data.as_slice()?;
    if !data.len().is_multiple_of(8) || mask.is_some_and(|m| m.len() != data.len() / 8) {
        return Err(crate::error_context::value_error(
            "invalid numeric buffer or missing mask",
        ));
    }
    let kind = Numeric::parse(kind)?;
    let requested = unit.map(crate::epoch::parse_unit).transpose()?;
    let ticks = data.as_chunks::<8>().0;
    let scale = if matches!(kind, Numeric::Micros) {
        1000
    } else {
        1_000_000_000
    };
    // Signed and unsigned integers are exact at microsecond resolution.
    // With no local clock conversion, only output packing can fail.
    if matches!(storage, "i" | "u")
        && !matches!(kind, Numeric::LocalTimestamp)
        && (target.is_none() || kind.instant())
    {
        let unit = requested.unwrap_or(Unit::Microsecond);
        policy.check_len(ticks.len())?;
        let packed = PyBytes::new_with(py, data.len(), |out| {
            super::buffer::run_native(py, data.len(), || {
                for (index, (raw, slot)) in ticks.iter().zip(out.as_chunks_mut::<8>().0).enumerate()
                {
                    let tick = if mask.is_some_and(|m| m[index] != 0) {
                        i64::MIN
                    } else {
                        let value = if storage == "i" {
                            i128::from(i64::from_ne_bytes(*raw))
                        } else {
                            i128::from(u64::from_ne_bytes(*raw))
                        };
                        super::common::pack_tick(value * scale, unit, true)
                            .map_err(|error| (index, error))?
                    };
                    *slot = tick.to_ne_bytes();
                }
                Ok(())
            })
            .map_err(|(index, error)| super::common::pack_error(py, error, entry, index))
        })?;
        let zone = target.map_or_else(|| py.None(), |zone| zone.clone().unbind());
        return Ok((packed, unit.name(), zone));
    }
    let mut output = NumericRows::new(kind, local);
    output.rows.reserve(ticks.len())?;
    // Select the homogeneous decoder once. A widened i64/u64 times at most
    // 1e9 fits i128. Masked rows never invoke the decoder.
    enum Storage {
        Signed,
        Unsigned,
        Float,
    }
    let storage = match storage {
        "i" => Storage::Signed,
        "u" => Storage::Unsigned,
        "f" => Storage::Float,
        _ => return Err(crate::error_context::runtime("unknown numeric buffer type")),
    };
    for (index, bytes) in ticks.iter().enumerate() {
        let locate = |e| crate::error_context::item(py, e, entry, parameter, index, None, false);
        let nanos = if mask.is_some_and(|m| m[index] != 0) {
            None
        } else {
            match storage {
                Storage::Signed => Some(i128::from(i64::from_ne_bytes(*bytes)) * scale),
                Storage::Unsigned => Some(i128::from(u64::from_ne_bytes(*bytes)) * scale),
                Storage::Float => float_number(f64::from_ne_bytes(*bytes), kind).map_err(locate)?,
            }
        };
        output.push(py, nanos).map_err(locate)?;
    }
    super::common::finish(py, output.rows, requested, target, entry, &policy)
}
