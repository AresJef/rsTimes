//! Native calendar bounds, shared by boundary transforms and direct predicates.
use super::common::{NS_DAY, pack, pack_error};
use crate::epoch::{Unit, Zone};
use crate::error_context::period_error;
use crate::host_zone::HostRegion;
use crate::period::{Driver, Operation};
use pyo3::prelude::*;
use pyo3::types::PyBytes;

pub(super) use crate::period::Period;
use crate::period::Snap;
type Output<'py> = (Bound<'py, PyBytes>, bool);

fn naive_day_start<'py>(
    py: Python<'py>,
    data: &[u8],
    unit: Unit,
    entry: &str,
) -> PyResult<Output<'py>> {
    // Every supported storage unit divides a day exactly. Rounding down on
    // this lattice also floors times before the epoch to their own midnight.
    let day = (NS_DAY / unit.nanos()) as i64;
    naive_floor_ticks(py, data, day, entry)
}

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
            for (index, (raw, slot)) in ticks
                .iter()
                .zip(output.as_chunks_mut::<8>().0)
                .enumerate()
                .skip(first)
            {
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
    token: &str,
    mode: u8,
    query: bool,
    entry: &str,
) -> PyResult<Output<'py>> {
    let data = data.as_slice()?;
    if !data.len().is_multiple_of(8) {
        return Err(crate::error_context::runtime("invalid date source buffer"));
    }
    let period = Period::parse(token, mode >= 2).map_err(period_error)?;
    let unit = crate::epoch::parse_unit(unit)?;
    let zone = zone.filter(|v| !v.is_none());
    if mode == 2 && !query && zone.is_none() && matches!(period, Period::Day) {
        return naive_day_start(py, data, unit, entry);
    }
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
    let fixed = super::common::fixed_offset(
        py,
        &zone.map_or(Zone::Naive, |z| Zone::Object(z.clone().unbind())),
    )?;
    let fixed_ns = fixed.map(|offset| i128::from(offset) * 1000);
    if let Operation::Snap(period) = operation
        && let Some(offset) = fixed_ns
        && let Some(grid) = Snap::new(period)
            .grid(offset, unit.nanos())
            .map_err(period_error)?
    {
        return snap_grid(py, data, grid, entry);
    }
    let region = zone.filter(|_| fixed.is_none()).map(HostRegion::column);
    let reusable = region.as_ref().is_some_and(HostRegion::is_exact_zoneinfo);
    let mut driver = Driver::new(operation, unit.nanos(), fixed_ns, region, reusable)?;
    let query = matches!(operation, Operation::Boundary { query: true, .. });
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
        (|| -> PyResult<()> {
            let instant = i128::from(tick) * unit.nanos();
            let target = driver.point(instant)?;
            if query {
                flags.push(u8::from(target == Some(instant)));
            } else {
                let value = target.ok_or_else(|| {
                    crate::error_context::value_error(
                        "the requested period has no existing representable local time",
                    )
                })?;
                changed |= value != instant;
                values.push(Some(value));
            }
            Ok(())
        })()
        .map_err(|error| crate::error_context::item(py, error, entry, "result", i, None, false))?;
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
        return Ok((PyBytes::new(py, data), false));
    }
    let unit = crate::epoch::parse_unit(unit)?;
    let factor = 10_i128.pow((9 - precision) as u32);
    let zone = zone.filter(|v| !v.is_none());
    if zone.is_none() {
        // Both scales are powers of ten, so the fraction either leaves the
        // storage ticks unchanged or selects an exact grid on those ticks.
        if factor <= unit.nanos() {
            return Ok((PyBytes::new(py, &[]), false));
        }
        return naive_floor_ticks(py, data, (factor / unit.nanos()) as i64, entry);
    }
    apply(py, data, unit, zone, Operation::Fsp(precision), entry)
}

fn naive_round_ticks<'py>(
    py: Python<'py>,
    data: &[u8],
    step: i64,
    mode: u8,
    entry: &str,
) -> PyResult<Output<'py>> {
    if mode == 2 {
        return naive_floor_ticks(py, data, step, entry);
    }
    let ticks = data.as_chunks::<8>().0;
    let find = || {
        ticks.iter().position(|raw| {
            let tick = i64::from_ne_bytes(*raw);
            tick != i64::MIN && tick % step != 0
        })
    };
    let Some(first) = super::buffer::run_native(py, data.len(), find) else {
        return Ok((PyBytes::new(py, &[]), false));
    };
    enum RoundError {
        Period(crate::period::Error),
        Capacity(usize),
    }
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
                // Both the coordinate and the grid are bounded i64 values. The
                // shared calculation fits i128, so only final projection can fail.
                let rounded = crate::period::rounded(i128::from(tick), i128::from(step), mode)
                    .map_err(RoundError::Period)?;
                let packed = i64::try_from(rounded)
                    .ok()
                    .filter(|tick| *tick != i64::MIN)
                    .ok_or(RoundError::Capacity(index))?;
                *slot = packed.to_ne_bytes();
            }
            Ok(())
        };
        super::buffer::run_native(py, data.len(), fill).map_err(|error| match error {
            RoundError::Period(error) => period_error(error),
            RoundError::Capacity(index) => {
                pack_error(py, crate::precision::TickError::Capacity, entry, index)
            }
        })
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
    if !data.len().is_multiple_of(8) || step <= 0 || mode > 2 {
        return Err(crate::error_context::value_error(
            "invalid rounding grid or mode",
        ));
    }
    let unit = crate::epoch::parse_unit(unit)?;
    let zone = zone.filter(|v| !v.is_none());
    if zone.is_none()
        && step % unit.nanos() == 0
        && let Ok(step_ticks) = i64::try_from(step / unit.nanos())
    {
        return naive_round_ticks(py, data, step_ticks, mode, entry);
    }
    apply(py, data, unit, zone, Operation::Round { step, mode }, entry)
}

#[pyfunction]
fn _pddt_snap<'py>(
    py: Python<'py>,
    data: super::buffer::InputBytes<'py>,
    unit: &str,
    zone: Option<&Bound<'py, PyAny>>,
    token: &str,
    entry: &str,
) -> PyResult<Output<'py>> {
    let data = data.as_slice()?;
    if !data.len().is_multiple_of(8) {
        return Err(crate::error_context::runtime("invalid date source buffer"));
    }
    // Validate even empty/all-missing data; the actual alignment uses each row.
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

fn snap_grid<'py>(
    py: Python<'py>,
    data: &[u8],
    grid: crate::period::SnapGrid,
    entry: &str,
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
                    i64::try_from(grid.nearest(tick))
                        .ok()
                        .filter(|value| *value != i64::MIN)
                        .ok_or(row)?
                };
                changed |= value != tick;
                *output = value.to_ne_bytes();
            }
            Ok(())
        };
        super::buffer::run_native(py, data.len(), fill).map_err(|row| {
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
        })
    })?;
    Ok((output, changed))
}

pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(_pddt_period, module)?)?;
    module.add_function(wrap_pyfunction!(_pddt_snap, module)?)?;
    module.add_function(wrap_pyfunction!(_pddt_round, module)?)?;
    module.add_function(wrap_pyfunction!(_pddt_fsp, module)?)
}
