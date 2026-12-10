//! Native field/relative transforms over one immutable date-buffer snapshot.
use super::arguments::Integers;
use super::buffer::run_native;
use super::common::{NS_DAY, Rows, finish, pack, pack_error, pack_tick};
use super::zones::{Candidates, Policies};
use crate::date_transform::{self, Increment};
use crate::epoch::{Parsed, Unit, Zone};
use pyo3::prelude::*;
use pyo3::types::PyBytes;

fn transform_error(error: crate::date_transform::Error) -> PyErr {
    match error {
        crate::date_transform::Error::Value(message) => crate::error_context::value_error(message),
        crate::date_transform::Error::Capacity(message) => crate::error_context::overflow(message),
    }
}
pub(super) fn fields(ns: i128) -> PyResult<[i64; 8]> {
    crate::date_transform::fields(ns).map_err(transform_error)
}

/// Prefer the actual source offset, constrained to a valid target calendar day.
/// Regional candidate probing is deliberately absent from naive/fixed loops.
pub(super) fn automatic(
    wall: i128,
    source: i128,
    source_wall: i128,
    zone: &Bound<'_, PyAny>,
) -> PyResult<i128> {
    let select = |c: Candidates| match c {
        Candidates::One(v) => Some(v),
        Candidates::Repeated(a, b) => Some(crate::calendar::calendar_repeat(
            wall,
            source_wall - source,
            a,
            b,
        )),
        Candidates::Gap { .. } => None,
    };
    let candidate = super::zones::candidates(wall, zone)?;
    let Candidates::Gap { before, after } = candidate else {
        return select(candidate)
            .ok_or_else(|| crate::error_context::runtime("missing automatic candidate"));
    };
    let gap = i128::from(after - before) * 1000;
    let forward = crate::calendar::calendar_gap_forward(
        wall,
        source_wall,
        source_wall - source,
        i128::from(before) * 1000,
        i128::from(after) * 1000,
    );
    for shifted in crate::calendar::calendar_gap_targets(wall, gap, forward)
        .into_iter()
        .flatten()
    {
        let candidate = super::zones::candidates(shifted, zone)?;
        let value = match candidate {
            Candidates::One(v) => Some(v),
            Candidates::Repeated(a, b) => Some(crate::calendar::calendar_repeat(
                shifted,
                source_wall - source,
                a,
                b,
            )),
            Candidates::Gap { .. } => None,
        };
        if let Some(value) = value {
            return Ok(value);
        }
    }
    Err(crate::error_context::value_error(
        "the selected calendar day has no valid local result; choose another date",
    ))
}

fn transformed(
    wall: i128,
    kind: &str,
    args: &[PyRef<'_, Integers>],
    row: usize,
    increment: Option<&Increment>,
) -> PyResult<i128> {
    date_transform::transform(wall, kind, increment, |index| args[index].0.get(row))
        .map_err(transform_error)
}

#[derive(Debug)]
enum FillError {
    Transform(usize, crate::date_transform::Error),
    Pack(usize, crate::precision::TickError),
}

/// Fill an unpublished output from immutable, already prepared native values.
fn fill_fixed(
    data: &[u8],
    output: &mut [u8],
    unit: Unit,
    offsets: (i64, i64),
    same: bool,
    mut transform: impl FnMut(i128, usize) -> Result<i128, date_transform::Error>,
) -> Result<bool, FillError> {
    let mut changed_any = false;
    let mut first_output_error = None;
    for (row, (input, cell)) in data
        .as_chunks::<8>()
        .0
        .iter()
        .zip(output.as_chunks_mut::<8>().0.iter_mut())
        .enumerate()
    {
        let tick = i64::from_ne_bytes(*input);
        if tick == i64::MIN {
            cell.copy_from_slice(&tick.to_ne_bytes());
            continue;
        }
        let instant = i128::from(tick) * unit.nanos();
        let wall = instant + i128::from(offsets.0) * 1000;
        let changed = transform(wall, row).map_err(|error| FillError::Transform(row, error))?;
        let value = if changed == wall && same {
            instant
        } else {
            changed - i128::from(offsets.1) * 1000
        };
        changed_any |= value != instant;
        match pack_tick(value, unit, true) {
            Ok(tick) => cell.copy_from_slice(&tick.to_ne_bytes()),
            Err(error) if first_output_error.is_none() => first_output_error = Some((row, error)),
            Err(_) => {}
        }
    }
    // Transform every row before reporting the first output error, as before.
    if let Some((row, error)) = first_output_error {
        return Err(FillError::Pack(row, error));
    }
    Ok(changed_any)
}

type Output<'py> = (Bound<'py, PyBytes>, &'static str, Py<PyAny>, bool);

#[pyfunction]
#[expect(
    clippy::too_many_arguments,
    reason = "One native array transform with prepared columns and explicit replacement zone"
)]
#[pyo3(signature=(data,unit,zone,kind,components,entry,policy=None,target=None,replace_zone=false))]
fn _pddt_transform<'py>(
    py: Python<'py>,
    data: super::buffer::InputBytes<'py>,
    unit: &str,
    zone: Option<&Bound<'py, PyAny>>,
    kind: &str,
    components: Vec<Py<Integers>>,
    entry: &str,
    policy: Option<PyRef<'_, Policies>>,
    target: Option<&Bound<'py, PyAny>>,
    replace_zone: bool,
) -> PyResult<Output<'py>> {
    let data = data.as_slice()?;
    if !data.len().is_multiple_of(8) {
        return Err(crate::error_context::runtime("invalid date buffer"));
    }
    let unit = crate::epoch::parse_unit(unit)?;
    let source = zone.filter(|v| !v.is_none());
    let output = if replace_zone {
        target.filter(|v| !v.is_none())
    } else {
        source
    };
    let count = data.len() / 8;
    let expected = match kind {
        "replace" | "adjust" => 8,
        "add" | "sub" => 11,
        "year" | "quarter" => 3,
        "month" | "weekday" => 2,
        "day" => 1,
        _ => 0,
    };
    if expected == 0 || components.len() != expected {
        return Err(crate::error_context::runtime(
            "invalid prepared transform components",
        ));
    }
    let args: Vec<_> = components.iter().map(|v| v.borrow(py)).collect();
    if args.iter().any(|a| a.0.len().is_some_and(|n| n != count)) {
        return Err(crate::error_context::value_error(
            "every target column must match source length",
        ));
    }
    let increment = date_transform::scalar_increment(kind, |i| args[i].0.scalar().flatten());
    if source.is_none()
        && output.is_none()
        && policy.is_none()
        && increment.as_ref().is_some_and(Increment::is_zero)
    {
        // The caller ignores packed data when the original object is unchanged.
        return Ok((PyBytes::new(py, b""), unit.name(), py.None(), false));
    }
    let shift =
        date_transform::short_wall_shift(kind, increment.as_ref(), || args[0].0.scalar().flatten());
    let source_zone = source.map_or(Zone::Naive, |v| Zone::Object(v.clone().unbind()));
    let output_zone = output.map_or(Zone::Naive, |v| Zone::Object(v.clone().unbind()));
    let source_fixed = super::common::fixed_offset(py, &source_zone)?;
    let output_fixed = super::common::fixed_offset(py, &output_zone)?;
    let same = super::common::same_zone(py, &source_zone, &output_zone)?;
    let mut changed_any = !same;
    if policy.is_none()
        && let (Some(source_offset), Some(output_offset)) = (source_fixed, output_fixed)
    {
        let packed = PyBytes::new_with(py, data.len(), |output| {
            // Both routes read the same prepared native columns. Their PyRef
            // guards and owners remain attached for the duration of the fill.
            let mut columns = [&args[0].0; 11];
            for (column, arg) in columns.iter_mut().zip(&args) {
                *column = &arg.0;
            }
            let columns = &columns[..args.len()];
            let offsets = (source_offset, output_offset);
            // An already adjacent pair provides a bounded check for the
            // same-day runs this cache serves. Other inputs keep their loop.
            let cache_month_days = source.is_none()
                && increment
                    .as_ref()
                    .is_some_and(Increment::shifts_months_and_days)
                && if let [first, second, ..] = data.as_chunks::<8>().0 {
                    let first = i64::from_ne_bytes(*first);
                    let second = i64::from_ne_bytes(*second);
                    let ticks_per_day = (NS_DAY / unit.nanos()) as i64;
                    first != i64::MIN
                        && second != i64::MIN
                        && first.div_euclid(ticks_per_day) == second.div_euclid(ticks_per_day)
                        && [0, 1, 3]
                            .into_iter()
                            .all(|index| columns[index].scalar().flatten() == Some(0))
                } else {
                    false
                };
            let fill = |output: &mut [u8]| match shift {
                Some(delta) => fill_fixed(data, output, unit, offsets, same, |wall, _| {
                    date_transform::shift_wall(wall, delta)
                }),
                None if cache_month_days
                    || matches!(kind, "year" | "quarter" | "month" | "weekday")
                        && columns.iter().all(|column| column.scalar().is_some()) =>
                {
                    let mut previous_day = None;
                    fill_fixed(data, output, unit, offsets, same, |wall, _| {
                        if let Some((day_begin, day_end, shift)) = previous_day
                            && day_begin <= wall
                            && wall < day_end
                        {
                            return Ok(wall + shift);
                        }
                        // The normal move has already split the original
                        // clock from its day. Keep that same split on a miss.
                        let (target, clock) =
                            date_transform::moved_wall(wall, kind, increment.as_ref(), |i| {
                                columns[i].scalar().flatten()
                            })?;
                        let day_begin = wall - clock;
                        previous_day = Some((day_begin, day_begin + NS_DAY, target - wall));
                        Ok(target)
                    })
                }
                None => fill_fixed(data, output, unit, offsets, same, |wall, row| {
                    date_transform::transform(wall, kind, increment.as_ref(), |i| {
                        columns[i].get(row)
                    })
                }),
            };
            let changed = run_native(py, data.len(), || fill(output));
            changed_any |= changed.map_err(|error| match error {
                FillError::Transform(row, error) => crate::error_context::location(
                    py,
                    transform_error(error),
                    entry,
                    &format!("result[{row}]"),
                ),
                FillError::Pack(row, error) => pack_error(py, error, entry, row),
            })?;
            Ok(())
        })?;
        return Ok((
            packed,
            unit.name(),
            output.map_or_else(|| py.None(), |value| value.clone().unbind()),
            changed_any,
        ));
    }
    let mut rows = Rows::new(unit);
    if policy.is_some() {
        rows.reserve(count)?;
    }
    let mut values = Vec::new();
    if policy.is_none() {
        values.try_reserve_exact(count).map_err(|_| {
            pyo3::exceptions::PyMemoryError::new_err("cannot allocate date results")
        })?;
    }
    for (i, bytes) in data.as_chunks::<8>().0.iter().enumerate() {
        let raw: [u8; 8] = *bytes;
        let tick = i64::from_ne_bytes(raw);
        if tick == i64::MIN {
            if policy.is_some() {
                rows.missing();
            } else {
                values.push(None);
            }
            continue;
        }
        let instant = i128::from(tick) * unit.nanos();
        let wall = if let Some(offset) = source_fixed {
            instant + i128::from(offset) * 1000
        } else {
            super::zones::utc_wall(
                instant,
                source.ok_or_else(|| crate::error_context::runtime("missing source region"))?,
                None,
            )?
        };
        let changed = shift
            .map_or_else(
                || transformed(wall, kind, &args, i, increment.as_ref()),
                |delta| date_transform::shift_wall(wall, delta).map_err(transform_error),
            )
            .map_err(|e| crate::error_context::location(py, e, entry, &format!("result[{i}]")))?;
        if policy.is_some() {
            let unchanged = changed == wall && same;
            changed_any |= !unchanged;
            rows.push(
                py,
                Parsed {
                    nanos: if unchanged { instant } else { changed },
                    unit,
                    zone: Zone::Naive,
                },
                unchanged,
            )?;
        } else {
            let value = if changed == wall && same {
                instant
            } else if let Some(offset) = output_fixed {
                changed - i128::from(offset) * 1000
            } else {
                automatic(
                    changed,
                    instant,
                    wall,
                    output.ok_or_else(|| crate::error_context::runtime("missing result region"))?,
                )
                .map_err(|e| {
                    crate::error_context::location(py, e, entry, &format!("result[{i}]"))
                })?
            };
            changed_any |= value != instant;
            values.push(Some(value));
        }
    }
    let (packed, zone) = if let Some(policy) = &policy {
        let (packed, _, zone) = finish(py, rows, Some(unit), output, entry, policy)?;
        (packed, zone)
    } else {
        (
            pack(py, &values, unit, true, entry)?,
            output.map_or_else(|| py.None(), |v| v.clone().unbind()),
        )
    };
    Ok((packed, unit.name(), zone, changed_any))
}

pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(_pddt_transform, module)?)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fixed_fill_runs_on_an_unattached_native_thread_with_missing_values() {
        let result = std::thread::spawn(|| {
            let input: Vec<_> = [1_706_659_200_i64, i64::MIN, 1_709_251_200]
                .into_iter()
                .flat_map(i64::to_ne_bytes)
                .collect();
            let mut output = vec![0; input.len()];
            let changed = fill_fixed(
                &input,
                &mut output,
                Unit::Second,
                (0, 0),
                true,
                |wall, _| date_transform::transform(wall, "add", None, |i| Some(i64::from(i == 2))),
            )
            .unwrap();
            let ticks: Vec<_> = output
                .as_chunks::<8>()
                .0
                .iter()
                .map(|bytes| i64::from_ne_bytes(*bytes))
                .collect();
            (changed, ticks)
        })
        .join()
        .unwrap();
        assert_eq!(result, (true, vec![1_709_164_800, i64::MIN, 1_711_929_600]));
    }

    #[test]
    fn later_native_transform_failure_precedes_an_earlier_pack_failure() {
        let mut output = [0; 16];
        let result = fill_fixed(
            &[0; 16],
            &mut output,
            Unit::Microsecond,
            (0, 0),
            true,
            |wall, row| {
                date_transform::transform(wall, "add", None, |index| {
                    Some(match (index, row) {
                        (0, 1) => i64::MAX,
                        (10, 0) => 1,
                        _ => 0,
                    })
                })
            },
        );
        assert!(matches!(result, Err(FillError::Transform(1, _))));
    }

    #[test]
    fn first_native_pack_failure_keeps_its_row_after_all_transforms() {
        let mut output = [0; 24];
        let result = fill_fixed(
            &[0; 24],
            &mut output,
            Unit::Microsecond,
            (0, 0),
            true,
            |wall, row| {
                date_transform::transform(wall, "add", None, |index| {
                    Some(i64::from(index == 10 && row != 0))
                })
            },
        );
        assert!(matches!(
            result,
            Err(FillError::Pack(1, crate::precision::TickError::Precision))
        ));
    }
}
