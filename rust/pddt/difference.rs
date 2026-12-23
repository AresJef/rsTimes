//! Exact boundary counts, with once-prepared native scalar or positional targets.
use super::arguments::Column;
use super::buffer::run_native;
use super::common::{try_missing_mask, vector};
use crate::epoch::{Options, Unit};
use crate::error_context::boundary_count_error;
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyString};

use crate::boundary_count::{
    BoundaryIndex, Bucket, CalendarIndex, FixedIndex, Inclusive, TickBucket,
};
use crate::temporal_target::{Date, domain, read};

#[pyfunction]
#[expect(
    clippy::too_many_arguments,
    reason = "One fused diff boundary over explicit source and target metadata"
)]
#[pyo3(signature=(data,source_unit,aware,target,column,unit,absolute,inclusive,buffer=None,storage=None,date_unit=None,multiplier=1,target_zone=None,target_mask=None))]
fn _pddt_diff<'py>(
    py: Python<'py>,
    data: super::buffer::InputBytes<'py>,
    source_unit: &str,
    aware: bool,
    target: &Bound<'py, PyAny>,
    column: bool,
    unit: &str,
    absolute: bool,
    inclusive: &str,
    buffer: Option<super::buffer::InputBytes<'py>>,
    storage: Option<&str>,
    date_unit: Option<&str>,
    multiplier: i32,
    target_zone: Option<&Bound<'py, PyAny>>,
    target_mask: Option<&[u8]>,
) -> PyResult<(Bound<'py, PyBytes>, Option<Bound<'py, PyBytes>>)> {
    let data = data.as_slice()?;
    const ENTRY: &str = "Pddt.diff";
    if !data.len().is_multiple_of(8) {
        return Err(crate::error_context::runtime("invalid source date buffer"));
    }
    let source_unit = crate::epoch::parse_unit(source_unit)?;
    let plan = Bucket::parse(unit).map_err(|e| {
        crate::error_context::argument(
            py,
            boundary_count_error(e),
            ENTRY,
            "unit",
            PyString::new(py, unit).as_any(),
        )
    })?;
    let adjustment = Inclusive::parse(inclusive)
        .map_err(|error| {
            crate::error_context::argument(
                py,
                boundary_count_error(error),
                ENTRY,
                "inclusive",
                PyString::new(py, inclusive).as_any(),
            )
        })?
        .adjustment();
    if target.is_instance_of::<PyBytes>() || target.is_instance_of::<pyo3::types::PyByteArray>() {
        return Err(crate::error_context::type_error(
            "byte strings are not date targets",
        ));
    }
    let count = data.len() / 8;
    let opts = Options {
        default: None,
        yearfirst: None,
        dayfirst: None,
        ignoretz: false,
        isoformat: true,
        strict: false,
        cfg: None,
        input_unit: Unit::Second,
    };
    let targets = if let Some(bytes) = &buffer {
        let bytes = bytes.as_slice()?;
        if bytes.len() % 8 != 0
            || bytes.len() / 8 != count
            || target_mask
                .is_some_and(|m| m.len() != count && !(storage == Some("M") && m.is_empty()))
        {
            return Err(crate::error_context::value_error(
                "target column length must equal source length",
            ));
        }
        let storage = storage.unwrap_or("");
        if !matches!(storage, "M" | "i" | "u" | "f") {
            return Err(crate::error_context::runtime("invalid target storage"));
        }
        let target_aware = target_zone.is_some_and(|z| !z.is_none());
        let code = if storage == "M" {
            if target_aware != aware {
                return Err(crate::error_context::type_error(
                    "cannot mix naive and aware date columns",
                ));
            }
            Some(super::operands::numpy_code(date_unit.unwrap_or(""))?)
        } else {
            None
        };
        let validity = super::validity::TemporalValidity::new(
            if storage == "M" { target_mask } else { None },
            count,
        )?;
        if multiplier == 1
            && target_mask.is_none()
            && code.is_some_and(|unit| {
                (rstimes_core::epoch::NumpyUnit::Second as i32
                    ..=rstimes_core::epoch::NumpyUnit::Nanosecond as i32)
                    .contains(&unit)
            })
        {
            // Both columns are length-checked immutable snapshots. Every
            // valid s/ms/us/ns int64 tick fits in i128 nanoseconds, so there
            // is no right-column preparation error to defer into this loop.
            let scale = crate::epoch::parse_unit(date_unit.unwrap_or(""))?.nanos();
            let raw = bytes.as_chunks::<8>().0;
            let target_at = |i: usize| {
                let tick = i64::from_ne_bytes(raw[i]);
                (tick != i64::MIN).then(|| i128::from(tick) * scale)
            };
            return match plan {
                Bucket::Calendar(kind) => pack_diff(
                    py,
                    data,
                    target_at,
                    CalendarIndex::new(kind, source_unit),
                    None,
                    absolute,
                    adjustment,
                ),
                Bucket::Fixed(_) | Bucket::Week => pack_diff(
                    py,
                    data,
                    target_at,
                    FixedIndex {
                        source: TickBucket::new(plan, source_unit),
                        target: plan,
                    },
                    None,
                    absolute,
                    adjustment,
                ),
            };
        }
        let mut values = vector(count)?;
        for (i, bytes) in bytes.as_chunks::<8>().0.iter().enumerate() {
            if storage != "M" && target_mask.is_some_and(|m| m[i] != 0) {
                values.push(None);
                continue;
            }
            let raw: [u8; 8] = *bytes;
            let value = (|| {
                let nanos = match storage {
                    "M" => {
                        let tick = i64::from_ne_bytes(raw);
                        if validity.missing(i, tick) {
                            return Ok(None);
                        }
                        crate::epoch::native_datetime_ticks(
                            tick,
                            code.ok_or_else(|| {
                                crate::error_context::runtime("missing target unit")
                            })?,
                            multiplier,
                        )?
                        .nanos
                    }
                    "i" => i128::from(i64::from_ne_bytes(raw)) * 1_000_000_000,
                    "u" => i128::from(u64::from_ne_bytes(raw)) * 1_000_000_000,
                    _ => {
                        let f = f64::from_ne_bytes(raw);
                        if f.is_nan() {
                            return Ok(None);
                        }
                        crate::epoch::float_nanos(f, Unit::Second)?
                    }
                };
                domain(
                    Some(Date {
                        nanos,
                        aware: target_aware,
                    }),
                    aware,
                )
            })()
            .map_err(|e| crate::error_context::location(py, e, ENTRY, &format!("dtobj[{i}]")))?;
            values.push(value);
        }
        Column::Values(values)
    } else if crate::date_input::InputRole::DateTarget.scalar(target, column)? {
        Column::Scalar(
            read(target, &opts)
                .and_then(|value| domain(value, aware))
                .map_err(|e| crate::error_context::argument(py, e, ENTRY, "dtobj", target))?,
        )
    } else {
        let iterator = target.try_iter().map_err(crate::error_context::external)?;
        let mut values = vector(count)?;
        for (i, item) in iterator.enumerate() {
            let item = item
                .map_err(crate::error_context::external)
                .map_err(|error| {
                    crate::error_context::item(py, error, ENTRY, "dtobj", i, None, true)
                })?;
            if i == count {
                return Err(crate::error_context::value_error(
                    "target column length must equal source length",
                ));
            }
            values.push(
                read(&item, &opts)
                    .and_then(|value| domain(value, aware))
                    .map_err(|e| {
                        crate::error_context::item(py, e, ENTRY, "dtobj", i, Some(&item), false)
                    })?,
            );
        }
        if values.len() != count {
            return Err(crate::error_context::value_error(
                "target column length must equal source length",
            ));
        }
        Column::Values(values)
    };
    let scalar_bucket = match &targets {
        Column::Scalar(Some(d)) => Some(plan.index(d.nanos).map_err(boundary_count_error)?),
        _ => None,
    };
    let target_at = |i| targets.get(i).map(|date| date.nanos);
    match plan {
        Bucket::Calendar(kind) => pack_diff(
            py,
            data,
            target_at,
            CalendarIndex::new(kind, source_unit),
            scalar_bucket,
            absolute,
            adjustment,
        ),
        _ => pack_diff(
            py,
            data,
            target_at,
            FixedIndex {
                source: TickBucket::new(plan, source_unit),
                target: plan,
            },
            scalar_bucket,
            absolute,
            adjustment,
        ),
    }
}

fn pack_diff<'py, I: BoundaryIndex + Send>(
    py: Python<'py>,
    data: &[u8],
    target_at: impl Fn(usize) -> Option<i128> + Sync,
    mut indexer: I,
    scalar_bucket: Option<i128>,
    absolute: bool,
    adjustment: i128,
) -> PyResult<(Bound<'py, PyBytes>, Option<Bound<'py, PyBytes>>)> {
    const ENTRY: &str = "Pddt.diff";
    let count = data.len() / 8;
    let mut mask = None;
    enum DiffError {
        Index(crate::boundary_count::Error),
        Result(usize, crate::boundary_count::Error),
        Memory,
    }
    let packed = PyBytes::new_with(py, data.len(), |out| {
        let fill = || {
            for (i, (bytes, out)) in data
                .as_chunks::<8>()
                .0
                .iter()
                .zip(out.as_chunks_mut::<8>().0)
                .enumerate()
            {
                let tick = i64::from_ne_bytes(*bytes);
                let result = if tick != i64::MIN
                    && let Some(target) = target_at(i)
                {
                    let left = indexer.source(tick).map_err(DiffError::Index)?;
                    let right = if let Some(value) = scalar_bucket {
                        value
                    } else {
                        indexer.target(target).map_err(DiffError::Index)?
                    };
                    crate::boundary_count::finish(left, right, absolute, adjustment)
                        .map_err(|error| DiffError::Result(i, error))?
                } else {
                    try_missing_mask(&mut mask, count, i).map_err(|_| DiffError::Memory)?;
                    0
                };
                *out = result.to_ne_bytes();
            }
            Ok(())
        };
        run_native(py, data.len(), fill).map_err(|error| match error {
            DiffError::Index(error) => boundary_count_error(error),
            DiffError::Result(i, error) => crate::error_context::location(
                py,
                boundary_count_error(error),
                ENTRY,
                &format!("result[{i}]"),
            ),
            DiffError::Memory => {
                pyo3::exceptions::PyMemoryError::new_err("cannot allocate date-query output")
            }
        })
    })?;
    Ok((packed, mask.map(|m| PyBytes::new(py, &m))))
}

type TargetLayout<'py> = (
    Bound<'py, PyAny>,
    bool,
    Option<Bound<'py, PyAny>>,
    Option<Bound<'py, PyString>>,
    Option<Bound<'py, PyString>>,
    i32,
    Option<Bound<'py, PyAny>>,
    Option<Bound<'py, PyBytes>>,
);

#[pyfunction]
fn _pddt_diff_index<'py>(
    index: &Bound<'py, PyAny>,
    target: &Bound<'py, PyAny>,
    unit: &Bound<'py, PyString>,
    absolute: bool,
    inclusive: &Bound<'py, PyString>,
    adapt: &Bound<'py, PyAny>,
) -> PyResult<(Bound<'py, PyBytes>, Option<Bound<'py, PyBytes>>)> {
    let py = index.py();
    let data = super::buffer::snapshot_ticks(&index.getattr(pyo3::intern!(py, "asi8"))?)?;
    // Adapt the right operand between the left snapshot and virtual metadata reads.
    let prepared = adapt.call1((target,))?;
    let (values, column, buffer, storage, date_unit, multiplier, zone, mask): TargetLayout<'py> =
        prepared.extract()?;
    let storage = storage.as_ref().map(|s| s.to_str()).transpose()?;
    let date_unit = date_unit.as_ref().map(|s| s.to_str()).transpose()?;
    let mask = mask.as_ref().map(|m| m.as_bytes());
    let buffer = match buffer {
        Some(raw) if storage == Some("M") => Some(super::buffer::snapshot_ticks(&raw)?),
        Some(raw) => Some(raw.extract()?),
        None => None,
    };
    let source = super::common::Snapshot::metadata(index, data)?;
    _pddt_diff(
        py,
        source.data,
        source.unit.to_str()?,
        !source.zone.is_none(),
        &values,
        column,
        unit.to_str()?,
        absolute,
        inclusive.to_str()?,
        buffer,
        storage,
        date_unit,
        multiplier,
        zone.as_ref(),
        mask,
    )
}

pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(_pddt_diff_index, module)?)?;
    module.add_function(wrap_pyfunction!(_pddt_diff, module)?)
}
