//! Native calendar bounds, shared by boundary transforms and direct predicates.
use super::common::{pack, pack_error, pack_tick};
use crate::epoch::{Unit, Zone};
use crate::error_context::period_error;
use crate::host_zone::HostRegion;
use crate::opcodes as op;
use crate::period::{BoundaryGrid, Driver, Operation};
use crate::precision::TickError;
use pyo3::prelude::*;
use pyo3::types::PyBytes;

pub(super) use crate::period::Period;
use crate::period::{RoundGrid, Snap};
type Output<'py> = (Bound<'py, PyBytes>, bool);

fn naive_floor_ticks<'py>(
    py: Python<'py>,
    data: &[u8],
    step: i64,
    entry: &str,
) -> PyResult<Output<'py>> {
    let ticks = data.as_chunks::<8>().0;
    let find = || {
        ticks.iter().position(|raw| {
            let value = i64::from_ne_bytes(*raw);
            value != i64::MIN && value.rem_euclid(step) != 0
        })
    };
    let Some(first) = super::buffer::run_native(py, data.len(), find) else {
        return Ok((PyBytes::new(py, &[]), false));
    };
    let changed = PyBytes::new_with(py, data.len(), |output| {
        let fill = || {
            output[..first * 8].copy_from_slice(&data[..first * 8]);
            for (offset, (raw, slot)) in ticks[first..]
                .iter()
                .zip(&mut output.as_chunks_mut::<8>().0[first..])
                .enumerate()
            {
                let index = first + offset;
                let value = i64::from_ne_bytes(*raw);
                let lower = if value == i64::MIN {
                    i64::MIN
                } else {
                    value
                        .checked_sub(value.rem_euclid(step))
                        .filter(|tick| *tick != i64::MIN)
                        .ok_or(index)?
                };
                *slot = lower.to_ne_bytes();
            }
            Ok(())
        };
        super::buffer::run_native(py, data.len(), fill)
            .map_err(|index| pack_error(py, crate::precision::TickError::Capacity, entry, index))
    })?;
    Ok((changed, true))
}

#[pyfunction]
#[expect(
    clippy::too_many_arguments,
    reason = "One period dispatch outside a native row loop"
)]
fn _pddt_period<'py>(
    py: Python<'py>,
    data: super::buffer::InputBytes<'py>,
    unit: &str,
    zone: Option<&Bound<'py, PyAny>>,
    token: &Bound<'_, pyo3::types::PyString>,
    mode: u8,
    query: bool,
    entry: &str,
) -> PyResult<Output<'py>> {
    let data = data.as_slice()?;
    if !data.len().is_multiple_of(8) {
        return Err(crate::error_context::runtime("invalid date source buffer"));
    }
    let token = crate::error_context::argument_text(token, "unit")?;
    let period = Period::parse(token, mode >= op::BOUNDARY_START).map_err(period_error)?;
    let unit = crate::epoch::parse_unit(unit)?;
    let zone = zone.filter(|v| !v.is_none());
    apply(
        py,
        data,
        unit,
        zone,
        Operation::Boundary {
            period,
            mode,
            query,
        },
        entry,
    )
}

fn apply<'py>(
    py: Python<'py>,
    data: &[u8],
    unit: Unit,
    zone: Option<&Bound<'py, PyAny>>,
    operation: Operation,
    entry: &str,
) -> PyResult<Output<'py>> {
    let unchanged = operation.is_whole_second_no_op(unit);
    let invariant = (unchanged || operation.is_whole_second_invariant())
        && match zone {
            None => true,
            Some(zone) => crate::date_input::whole_second_zone(py, zone)?,
        };
    if invariant {
        if let Operation::Boundary {
            period,
            mode,
            query: true,
        } = operation
        {
            // A finer grid contains every stored tick. Coarser clock periods
            // have exact edges because both widths are powers of ten.
            let grid = BoundaryGrid::new(
                Operation::Boundary {
                    period,
                    mode,
                    query: false,
                },
                0,
                unit.nanos(),
            );
            let flags = PyBytes::new_with(py, data.len() / 8, |out| {
                super::buffer::run_native(py, data.len(), || {
                    for (raw, flag) in data.as_chunks::<8>().0.iter().zip(out) {
                        let tick = i64::from_ne_bytes(*raw);
                        *flag = u8::from(
                            tick != i64::MIN
                                && (unchanged
                                    || grid
                                        .is_some_and(|grid| grid.apply(tick) == i128::from(tick))),
                        );
                    }
                });
                Ok(())
            })?;
            return Ok((flags, false));
        }
        if unchanged {
            return Ok((PyBytes::new(py, b""), false));
        }
        if let Operation::Fsp(precision) = operation {
            let factor = 10_i128.pow((9 - precision) as u32);
            return naive_floor_ticks(py, data, (factor / unit.nanos()) as i64, entry);
        }
        if let Operation::Round { step, .. } = operation
            && step % unit.nanos() != 0
        {
            // A grid such as 2500us stays in the second but can select
            // a fractional millisecond. Check each selected point losslessly.
            return fixed_grid(
                py,
                data,
                |tick| {
                    let source = i128::from(tick) * unit.nanos();
                    pack_tick(source - source.rem_euclid(step), unit, true)
                },
                |error, row| pack_error(py, error, entry, row),
            );
        }
    }
    let fixed = if invariant {
        Some(0)
    } else {
        super::common::fixed_offset(
            py,
            &zone.map_or(Zone::Naive, |z| Zone::Object(z.clone().unbind())),
        )?
    };
    let fixed_ns = fixed.map(|offset| i128::from(offset) * 1000);
    if let Some(offset) = fixed_ns
        && let Some(grid) = BoundaryGrid::new(operation, offset, unit.nanos())
    {
        if let Some(step) = grid.floor_step() {
            return naive_floor_ticks(py, data, step, entry);
        }
        return fixed_grid(
            py,
            data,
            |tick| checked_tick(grid.apply(tick)),
            |error, row| pack_error(py, error, entry, row),
        );
    }
    if let Operation::Round { step, mode } = operation
        && let Some(offset) = fixed_ns
        && let Some(grid) = RoundGrid::new(step, mode, offset, unit.nanos())
    {
        return round_grid(py, data, grid, entry);
    }
    if let Operation::Snap(period) = operation
        && let Some(offset) = fixed_ns
        && let Some(grid) = Snap::new(period)
            .grid(offset, unit.nanos())
            .map_err(period_error)?
    {
        return fixed_grid(
            py,
            data,
            |tick| checked_tick(grid.nearest(tick)),
            |_, row| {
                crate::error_context::item(
                    py,
                    crate::error_context::overflow(
                        "date is outside the requested unit; explicitly choose a coarser unit",
                    ),
                    entry,
                    "result",
                    row,
                    None,
                    false,
                )
            },
        );
    }
    let query = matches!(operation, Operation::Boundary { query: true, .. });
    if let Some(offset) = fixed_ns
        && let Some(cache) = crate::period::FixedBoundaryCache::new(operation, offset, unit.nanos())
    {
        return cached_boundary(py, data, unit, cache, query, entry);
    }
    let region = zone.filter(|_| fixed.is_none()).map(HostRegion::column);
    let reusable = region.as_ref().is_some_and(HostRegion::is_exact_zoneinfo);
    let mut driver = Driver::new(operation, unit.nanos(), fixed_ns, region, reusable)?;
    let mut transform = |tick: i64, row: usize| {
        let instant = i128::from(tick) * unit.nanos();
        driver
            .point(instant)
            .and_then(|target| {
                if !query && target.is_none() {
                    return Err(crate::error_context::value_error(
                        "the requested period has no existing representable local time",
                    ));
                }
                Ok(target)
            })
            .map_err(|error| {
                crate::error_context::item(py, error, entry, "result", row, None, false)
            })
    };
    if fixed.is_some() && !query {
        // Keep the host driver attached. As in pack(), a later transform
        // failure takes precedence over an earlier output capacity error.
        let mut changed = false;
        let mut failure = None;
        let output = PyBytes::new_with(py, data.len(), |output| {
            for (row, (raw, slot)) in data
                .as_chunks::<8>()
                .0
                .iter()
                .zip(output.as_chunks_mut::<8>().0)
                .enumerate()
            {
                let tick = i64::from_ne_bytes(*raw);
                if tick == i64::MIN {
                    *slot = *raw;
                } else if let Some(value) = transform(tick, row)? {
                    match pack_tick(value, unit, true) {
                        Ok(result) => {
                            changed |= result != tick;
                            *slot = result.to_ne_bytes();
                        }
                        Err(error) => {
                            failure.get_or_insert((error, row));
                        }
                    }
                }
            }
            if let Some((error, row)) = failure {
                return Err(pack_error(py, error, entry, row));
            }
            Ok(())
        })?;
        return Ok((output, changed));
    }
    let mut values = Vec::new();
    let mut flags = Vec::new();
    if query {
        flags.reserve(data.len() / 8);
    } else {
        values.reserve(data.len() / 8);
    }
    let mut changed = false;
    for (i, bytes) in data.as_chunks::<8>().0.iter().enumerate() {
        let raw: [u8; 8] = *bytes;
        let tick = i64::from_ne_bytes(raw);
        if tick == i64::MIN {
            if query {
                flags.push(0)
            } else {
                values.push(None)
            };
            continue;
        }
        let target = transform(tick, i)?;
        let instant = i128::from(tick) * unit.nanos();
        if query {
            flags.push(u8::from(target == Some(instant)));
        } else {
            changed |= target != Some(instant);
            values.push(target);
        }
    }
    if query {
        Ok((PyBytes::new(py, &flags), false))
    } else {
        Ok((pack(py, &values, unit, true, entry)?, changed))
    }
}

#[pyfunction]
fn _pddt_fsp<'py>(
    py: Python<'py>,
    data: super::buffer::InputBytes<'py>,
    unit: &str,
    zone: Option<&Bound<'py, PyAny>>,
    precision: i64,
    entry: &str,
) -> PyResult<Output<'py>> {
    let data = data.as_slice()?;
    if precision < 0 {
        return Err(crate::error_context::value_error(
            "precision must be nonnegative",
        ));
    }
    if !data.len().is_multiple_of(8) {
        return Err(crate::error_context::runtime("invalid date source buffer"));
    }
    if precision >= 9 {
        return Ok((PyBytes::new(py, b""), false));
    }
    let unit = crate::epoch::parse_unit(unit)?;
    let zone = zone.filter(|v| !v.is_none());
    apply(py, data, unit, zone, Operation::Fsp(precision), entry)
}

fn round_grid<'py>(
    py: Python<'py>,
    data: &[u8],
    grid: RoundGrid,
    entry: &str,
) -> PyResult<Output<'py>> {
    if let Some(step) = grid.floor_step() {
        return naive_floor_ticks(py, data, step, entry);
    }
    let ticks = data.as_chunks::<8>().0;
    let find = || {
        ticks.iter().position(|raw| {
            let tick = i64::from_ne_bytes(*raw);
            tick != i64::MIN && !grid.is_aligned(tick)
        })
    };
    let Some(first) = super::buffer::run_native(py, data.len(), find) else {
        return Ok((PyBytes::new(py, &[]), false));
    };
    let output = PyBytes::new_with(py, data.len(), |output| {
        let fill = || {
            output[..first * 8].copy_from_slice(&data[..first * 8]);
            for (index, (raw, slot)) in ticks
                .iter()
                .zip(output.as_chunks_mut::<8>().0.iter_mut())
                .enumerate()
                .skip(first)
            {
                let tick = i64::from_ne_bytes(*raw);
                if tick == i64::MIN {
                    *slot = *raw;
                    continue;
                }
                let packed = checked_tick(grid.apply(tick)).map_err(|_| index)?;
                *slot = packed.to_ne_bytes();
            }
            Ok(())
        };
        super::buffer::run_native(py, data.len(), fill)
            .map_err(|index| pack_error(py, crate::precision::TickError::Capacity, entry, index))
    })?;
    Ok((output, true))
}

#[pyfunction]
fn _pddt_round<'py>(
    py: Python<'py>,
    data: super::buffer::InputBytes<'py>,
    unit: &str,
    zone: Option<&Bound<'py, PyAny>>,
    step: i128,
    mode: u8,
    entry: &str,
) -> PyResult<Output<'py>> {
    let data = data.as_slice()?;
    if !data.len().is_multiple_of(8) || step <= 0 || mode > op::ROUNDING_FLOOR {
        return Err(crate::error_context::value_error(
            "invalid rounding grid or mode",
        ));
    }
    let unit = crate::epoch::parse_unit(unit)?;
    let zone = zone.filter(|v| !v.is_none());
    apply(py, data, unit, zone, Operation::Round { step, mode }, entry)
}

#[pyfunction]
fn _pddt_snap<'py>(
    py: Python<'py>,
    data: super::buffer::InputBytes<'py>,
    unit: &str,
    zone: Option<&Bound<'py, PyAny>>,
    token: &Bound<'_, pyo3::types::PyString>,
    entry: &str,
) -> PyResult<Output<'py>> {
    let data = data.as_slice()?;
    if !data.len().is_multiple_of(8) {
        return Err(crate::error_context::runtime("invalid date source buffer"));
    }
    // Validate even empty/all-missing data; the actual alignment uses each row.
    let token = crate::error_context::argument_text(token, "unit")?;
    let period = Period::parse(token, true).map_err(period_error)?;
    let unit = crate::epoch::parse_unit(unit)?;
    if matches!(period, Period::Tick(1))
        || matches!(period, Period::Tick(1000)) && unit != Unit::Nanosecond
    {
        return Ok((PyBytes::new(py, b""), false));
    }
    let zone = zone.filter(|v| !v.is_none());
    apply(py, data, unit, zone, Operation::Snap(period), entry)
}

fn checked_tick(value: i128) -> Result<i64, TickError> {
    i64::try_from(value)
        .ok()
        .filter(|tick| *tick != i64::MIN)
        .ok_or(TickError::Capacity)
}

fn fixed_grid<'py>(
    py: Python<'py>,
    data: &[u8],
    transform: impl Fn(i64) -> Result<i64, TickError> + Sync,
    failure: impl Fn(TickError, usize) -> PyErr,
) -> PyResult<Output<'py>> {
    let mut changed = false;
    let output = PyBytes::new_with(py, data.len(), |output| {
        let fill = || {
            for (row, (input, output)) in data
                .as_chunks::<8>()
                .0
                .iter()
                .zip(output.as_chunks_mut::<8>().0)
                .enumerate()
            {
                let tick = i64::from_ne_bytes(*input);
                let value = if tick == i64::MIN {
                    tick
                } else {
                    transform(tick).map_err(|error| (error, row))?
                };
                changed |= value != tick;
                *output = value.to_ne_bytes();
            }
            Ok(())
        };
        super::buffer::run_native(py, data.len(), fill).map_err(|(error, row)| failure(error, row))
    })?;
    Ok((output, changed))
}

fn cached_boundary<'py>(
    py: Python<'py>,
    data: &[u8],
    unit: Unit,
    mut cache: crate::period::FixedBoundaryCache<Option<i128>>,
    query: bool,
    entry: &str,
) -> PyResult<Output<'py>> {
    enum Failure {
        Period(crate::period::Error),
        Missing,
        Pack(TickError),
    }
    let mut changed = false;
    let width = if query { 1 } else { 8 };
    let output = PyBytes::new_with(py, data.len() / 8 * width, |out| {
        super::buffer::run_native(py, data.len(), || {
            // A later calendar error wins over an earlier packing failure.
            let mut failure = None;
            for (row, (raw, cell)) in data
                .as_chunks::<8>()
                .0
                .iter()
                .zip(out.chunks_exact_mut(width))
                .enumerate()
            {
                let tick = i64::from_ne_bytes(*raw);
                if tick == i64::MIN {
                    if !query {
                        cell.copy_from_slice(raw);
                    }
                    continue;
                }
                let instant = i128::from(tick) * unit.nanos();
                let point = cache
                    .resolve(instant, |point| point)
                    .map_err(|error| (row, Failure::Period(error)))?;
                if query {
                    cell[0] = u8::from(point == Some(instant));
                    continue;
                }
                let value = point.ok_or((row, Failure::Missing))?;
                match pack_tick(value, unit, true) {
                    Ok(result) => {
                        cell.copy_from_slice(&result.to_ne_bytes());
                        changed |= result != tick;
                    }
                    Err(error) => {
                        failure.get_or_insert((row, Failure::Pack(error)));
                    }
                }
            }
            failure.map_or(Ok(()), Err)
        })
        .map_err(|(row, error)| {
            let error = match error {
                Failure::Pack(error) => return pack_error(py, error, entry, row),
                Failure::Period(error) => period_error(error),
                Failure::Missing => crate::error_context::value_error(
                    "the requested period has no existing representable local time",
                ),
            };
            crate::error_context::item(py, error, entry, "result", row, None, false)
        })
    })?;
    Ok((output, changed))
}

#[pyfunction]
fn _pddt_period_index<'py>(
    index: &Bound<'py, PyAny>,
    token: &Bound<'py, pyo3::types::PyString>,
    mode: u8,
    query: bool,
    entry: &str,
) -> PyResult<Output<'py>> {
    let source = super::common::Snapshot::read(index)?;
    _pddt_period(
        index.py(),
        source.data,
        source.unit.to_str()?,
        Some(&source.zone),
        token,
        mode,
        query,
        entry,
    )
}

#[pyfunction]
fn _pddt_round_index<'py>(
    index: &Bound<'py, PyAny>,
    step: i128,
    mode: u8,
    entry: &str,
) -> PyResult<Output<'py>> {
    let source = super::common::Snapshot::read(index)?;
    _pddt_round(
        index.py(),
        source.data,
        source.unit.to_str()?,
        Some(&source.zone),
        step,
        mode,
        entry,
    )
}

pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(_pddt_period_index, module)?)?;
    module.add_function(wrap_pyfunction!(_pddt_round_index, module)?)?;
    module.add_function(wrap_pyfunction!(_pddt_period, module)?)?;
    module.add_function(wrap_pyfunction!(_pddt_snap, module)?)?;
    module.add_function(wrap_pyfunction!(_pddt_round, module)?)?;
    module.add_function(wrap_pyfunction!(_pddt_fsp, module)?)
}
