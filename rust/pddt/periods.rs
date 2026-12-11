//! Native calendar bounds, shared by boundary transforms and direct predicates.
use super::common::{NS_DAY, pack, pack_error};
use crate::epoch::{Unit, Zone};
use crate::error_context::period_error;
use crate::host_zone::HostRegion;
use pyo3::prelude::*;
use pyo3::types::PyBytes;
use rstimes_core::zone::regional::{self, RegionalZone, SnapCache};

pub(super) use crate::period::Period;
use crate::period::Snap;
fn align(value: i128, unit: Unit, end: bool) -> PyResult<i128> {
    crate::period::align(value, unit.nanos(), end).map_err(period_error)
}

fn edge(
    bounds: (i128, i128),
    end: bool,
    clock: bool,
    original: (i128, i128),
    zone: Option<&Bound<'_, PyAny>>,
    fixed: Option<i64>,
    unit: Unit,
) -> PyResult<Option<i128>> {
    let (lower, upper) = bounds;
    let wall = if end { upper - 1 } else { lower };
    if let Some(offset) = fixed {
        let value = align(wall - i128::from(offset) * 1000, unit, end)?;
        return Ok(
            ((lower..upper).contains(&(value + i128::from(offset) * 1000))).then_some(value),
        );
    }
    let zone = zone.ok_or_else(|| crate::error_context::runtime("missing period region"))?;
    regional::boundary(
        bounds,
        end,
        clock,
        || Ok(Some(original.1 - original.0)),
        &HostRegion::column(zone),
        unit.nanos(),
    )
    .map(|value| value.map(|value| value.instant))
}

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
    let fixed = super::common::fixed_offset(
        py,
        &zone.map_or(Zone::Naive, |z| Zone::Object(z.clone().unbind())),
    )?;
    let mut month_bounds =
        (!query && zone.is_none() && matches!(period, Period::Month) && data.len() / 8 > 8)
            .then_some((0, 0));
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
            let wall = if let Some(offset) = fixed {
                instant + i128::from(offset) * 1000
            } else {
                super::zones::utc_wall(
                    instant,
                    zone.ok_or_else(|| crate::error_context::runtime("missing period region"))?,
                    None,
                )?
            };
            let (lower, upper) = if let Some(bounds) = &mut month_bounds {
                if wall < bounds.0 || wall >= bounds.1 {
                    *bounds = period.bounds(wall).map_err(period_error)?;
                }
                *bounds
            } else {
                period.bounds(wall).map_err(period_error)?
            };
            let end = mode % 2 == 1;
            let target = if mode < 2 {
                let day = (if end { upper - 1 } else { lower }).div_euclid(NS_DAY);
                if query {
                    flags.push(u8::from(day == wall.div_euclid(NS_DAY)));
                    return Ok(());
                }
                let result = day * NS_DAY + wall.rem_euclid(NS_DAY);
                Some(if result == wall {
                    instant
                } else if let Some(offset) = fixed {
                    result - i128::from(offset) * 1000
                } else {
                    regional::automatic(
                        result,
                        instant,
                        wall,
                        &HostRegion::column(zone.ok_or_else(|| {
                            crate::error_context::runtime("missing period region")
                        })?),
                    )?
                })
            } else {
                if query {
                    let edge_day = (if end { upper - 1 } else { lower }).div_euclid(NS_DAY);
                    if !(lower..upper).contains(&wall) {
                        flags.push(0);
                        return Ok(());
                    }
                    if wall.div_euclid(NS_DAY) != edge_day
                        && (fixed.is_some() || (wall.div_euclid(NS_DAY) - edge_day).abs() > 2)
                    {
                        flags.push(0);
                        return Ok(());
                    }
                }
                edge(
                    (lower, upper),
                    end,
                    period.clock(),
                    (instant, wall),
                    zone,
                    fixed,
                    unit,
                )?
            };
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
    let fixed = super::common::fixed_offset(
        py,
        &zone.map_or(Zone::Naive, |z| Zone::Object(z.clone().unbind())),
    )?;
    let mut values = Vec::with_capacity(data.len() / 8);
    let mut changed = false;
    for (i, bytes) in data.as_chunks::<8>().0.iter().enumerate() {
        let raw: [u8; 8] = *bytes;
        let tick = i64::from_ne_bytes(raw);
        if tick == i64::MIN {
            values.push(None);
            continue;
        }
        (|| -> PyResult<()> {
            let source = i128::from(tick) * unit.nanos();
            let wall = if let Some(offset) = fixed {
                source + i128::from(offset) * 1000
            } else {
                super::zones::utc_wall(
                    source,
                    zone.ok_or_else(|| crate::error_context::runtime("missing fractional region"))?,
                    None,
                )?
            };
            let selected = wall.div_euclid(factor) * factor;
            let value = if selected == wall {
                source
            } else if let Some(offset) = fixed {
                selected - i128::from(offset) * 1000
            } else {
                regional::automatic(
                    selected,
                    source,
                    wall,
                    &HostRegion::column(zone.ok_or_else(|| {
                        crate::error_context::runtime("missing fractional region")
                    })?),
                )?
            };
            changed |= value != source;
            values.push(Some(value));
            Ok(())
        })()
        .map_err(|error| crate::error_context::item(py, error, entry, "result", i, None, false))?;
    }
    Ok((pack(py, &values, unit, true, entry)?, changed))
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

#[inline]
fn repeated_wall(
    source: i128,
    zone: &HostRegion<'_, '_>,
    reusable: bool,
    previous: &mut Option<(i128, i128)>,
) -> PyResult<i128> {
    if let Some((instant, wall)) = *previous
        && instant == source
    {
        return Ok(wall);
    }
    let wall = zone.wall(source)?;
    if reusable {
        *previous = Some((source, wall));
    }
    Ok(wall)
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
    let fixed = super::common::fixed_offset(
        py,
        &zone.map_or(Zone::Naive, |z| Zone::Object(z.clone().unbind())),
    )?;
    let region = zone.map(HostRegion::column);
    let reusable = fixed.is_none() && region.as_ref().is_some_and(HostRegion::is_exact_zoneinfo);
    let mut previous_wall = None;
    let mut previous_candidates = None;
    let mut values = Vec::with_capacity(data.len() / 8);
    let mut changed = false;
    for (i, bytes) in data.as_chunks::<8>().0.iter().enumerate() {
        let raw: [u8; 8] = *bytes;
        let ticks = i64::from_ne_bytes(raw);
        if ticks == i64::MIN {
            values.push(None);
            continue;
        }
        (|| -> PyResult<()> {
            let source = i128::from(ticks) * unit.nanos();
            let wall = if let Some(offset) = fixed {
                source + i128::from(offset) * 1000
            } else {
                repeated_wall(
                    source,
                    region
                        .as_ref()
                        .ok_or_else(|| crate::error_context::runtime("missing rounding region"))?,
                    reusable,
                    &mut previous_wall,
                )?
            };
            let target = crate::period::rounded(wall, step, mode).map_err(period_error)?;
            if target == wall {
                values.push(Some(source));
                return Ok(());
            }
            let value = if let Some(offset) = fixed {
                target - i128::from(offset) * 1000
            } else {
                let zone = region
                    .as_ref()
                    .ok_or_else(|| crate::error_context::runtime("missing rounding region"))?;
                regional::rounded_with(target, source, step, mode, zone, || {
                    if let Some((wall, candidates)) = previous_candidates
                        && target == wall
                    {
                        return Ok(candidates);
                    }
                    let candidates = zone.candidates(target)?;
                    if reusable {
                        previous_candidates = Some((target, candidates));
                    }
                    Ok(candidates)
                })?
                .instant
            };
            changed |= source != value;
            values.push(Some(value));
            Ok(())
        })()
        .map_err(|error| crate::error_context::item(py, error, entry, "result", i, None, false))?;
    }
    Ok((pack(py, &values, unit, true, entry)?, changed))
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
        return Ok((PyBytes::new(py, data), false));
    }
    let zone = zone.filter(|v| !v.is_none());
    let fixed = super::common::fixed_offset(
        py,
        &zone.map_or(Zone::Naive, |z| Zone::Object(z.clone().unbind())),
    )?;
    let spec = Snap::new(period);
    if let Some(offset) = fixed
        && let Some(grid) = spec
            .grid(i128::from(offset) * 1000, unit.nanos())
            .map_err(period_error)?
    {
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
        return Ok((output, changed));
    }
    let region = zone.map(HostRegion::column);
    let reusable = fixed.is_none() && region.as_ref().is_some_and(HostRegion::is_exact_zoneinfo);
    let mut cache = SnapCache::new(reusable);
    let mut previous_wall = None;
    let mut values = Vec::with_capacity(data.len() / 8);
    let mut changed = false;
    for (i, bytes) in data.as_chunks::<8>().0.iter().enumerate() {
        let raw: [u8; 8] = *bytes;
        let ticks = i64::from_ne_bytes(raw);
        if ticks == i64::MIN {
            values.push(None);
            continue;
        }
        (|| -> PyResult<()> {
            let source = i128::from(ticks) * unit.nanos();
            let wall = if let Some(offset) = fixed {
                source + i128::from(offset) * 1000
            } else {
                repeated_wall(
                    source,
                    region
                        .as_ref()
                        .ok_or_else(|| crate::error_context::runtime("missing Snap region"))?,
                    reusable,
                    &mut previous_wall,
                )?
            };
            let value = if let Some(offset) = fixed {
                regional::fixed_snap(spec, wall, source, i128::from(offset) * 1000, unit.nanos())
                    .map_err(period_error)?
            } else {
                let zone = region
                    .as_ref()
                    .ok_or_else(|| crate::error_context::runtime("missing Snap region"))?;
                regional::snap(spec, wall, source, zone, unit.nanos(), &mut cache)?.instant
            };
            changed |= value != source;
            values.push(Some(value));
            Ok(())
        })()
        .map_err(|error| crate::error_context::item(py, error, entry, "result", i, None, false))?;
    }
    Ok((pack(py, &values, unit, true, entry)?, changed))
}

pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(_pddt_period, module)?)?;
    module.add_function(wrap_pyfunction!(_pddt_snap, module)?)?;
    module.add_function(wrap_pyfunction!(_pddt_round, module)?)?;
    module.add_function(wrap_pyfunction!(_pddt_fsp, module)?)
}
