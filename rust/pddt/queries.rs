//! Direct native calendar queries with independent date validity.
use super::arguments::{Column, Integers};
use super::buffer::{InputBytes, run_native};
use super::common::{NS_DAY, integer_table};
use crate::epoch::{Unit, Zone};
use crate::error_context::calendar_query_error;
use crate::opcodes as op;
use pyo3::prelude::*;
use pyo3::types::{PyByteArray, PyBytes};

use crate::calendar_query::{Error, LocalDay, fact, iso_at};

type Output<'py> = (Bound<'py, PyAny>, Option<Bound<'py, PyAny>>);

fn query_column<'py>(
    py: Python<'py>,
    count: usize,
    boolean: bool,
    writable: bool,
    fill: impl FnOnce(&mut [u8], &mut [u8]) -> PyResult<()>,
) -> PyResult<Output<'py>> {
    if boolean {
        let data = PyBytes::new_with(py, count, |out| fill(out, &mut []))?;
        return Ok((data.into_any(), None));
    }
    if writable {
        let (data, mask) = super::buffer::integer_column(py, count, 8, fill)?;
        return Ok((data.into_any(), Some(mask.into_any())));
    }
    let mut mask = super::common::vector(count)?;
    mask.resize(count, 0);
    let data = PyBytes::new_with(py, count * 8, |out| fill(out, &mut mask))?;
    Ok((
        data.into_any(),
        mask.contains(&1)
            .then(|| PyBytes::new(py, &mask).into_any()),
    ))
}

fn loop_query<'py, const Q: u8>(
    py: Python<'py>,
    data: &[u8],
    unit: Unit,
    zone: Option<&Bound<'py, PyAny>>,
    target: Option<&Integers>,
    entry: &str,
    writable: bool,
) -> PyResult<Output<'py>> {
    let boolean = (op::QUERY_IS_YEAR..op::QUERY_INDEX_YEAR).contains(&Q);
    let count = data.len() / 8;
    if Q == op::QUERY_IS_PAST || Q == op::QUERY_IS_FUTURE {
        let bytes = PyBytes::new_with(py, count, |out| {
            let ticks = data.as_chunks::<8>().0;
            let Some(first) = run_native(py, data.len(), || {
                ticks
                    .iter()
                    .position(|raw| i64::from_ne_bytes(*raw) != i64::MIN)
            }) else {
                return Ok(());
            };
            let utc = crate::clock::system_nanos(std::time::SystemTime::now());
            let now = if zone.is_some() {
                utc
            } else {
                (|| {
                    let local = super::common::local_zone(py)?;
                    let fixed =
                        super::common::fixed_offset(py, &Zone::Object(local.clone().unbind()))?;
                    super::zones::utc_wall(utc, &local, fixed)
                })()
                .map_err(|error| {
                    crate::error_context::item(py, error, entry, "result", first, None, false)
                })?
            };
            run_native(py, data.len(), || {
                for (raw, cell) in ticks[first..].iter().zip(&mut out[first..]) {
                    let tick = i64::from_ne_bytes(*raw);
                    let source = i128::from(tick) * unit.nanos();
                    *cell = u8::from(
                        tick != i64::MIN
                            && if Q == op::QUERY_IS_PAST {
                                source < now
                            } else {
                                source > now
                            },
                    );
                }
            });
            Ok(())
        })?;
        return Ok((bytes.into_any(), None));
    }
    let fixed = if crate::calendar_query::is_whole_second_invariant(Q)
        && let Some(zone) = zone
        && crate::date_input::whole_second_zone(py, zone)?
    {
        Some(0)
    } else {
        super::common::fixed_offset(
            py,
            &zone.map_or(Zone::Naive, |z| Zone::Object(z.clone().unbind())),
        )?
    };
    let width = if boolean { 1 } else { 8 };
    if let Some(offset) = fixed
        && !matches!(
            Q,
            op::QUERY_UTC_OFFSET | op::QUERY_IS_DST..=op::QUERY_IS_FUTURE
        )
    {
        let local = LocalDay::new(unit, offset);
        let target = target.map(|target| &target.0);
        return query_column(py, count, boolean, writable, |out, mask| {
            let fill = || {
                let mut cached = None;
                for (row, (raw, cell)) in data
                    .as_chunks::<8>()
                    .0
                    .iter()
                    .zip(out.chunks_exact_mut(width))
                    .enumerate()
                {
                    let selected = query_target(target, row)?;
                    let tick = i64::from_ne_bytes(*raw);
                    if tick == i64::MIN {
                        if !boolean {
                            mask[row] = 1;
                        }
                        continue;
                    }
                    let value = local
                        .fact::<Q>(tick, selected, &mut cached)
                        .map_err(|error| QueryError::Calendar(row, error))?;
                    write_query_cell(cell, value, boolean);
                }
                Ok(())
            };
            run_native(py, data.len(), fill).map_err(|error: QueryError| error.attached(py, entry))
        });
    }
    let mut fixed_dst = None;
    let mut cached = None;
    query_column(py, count, boolean, writable, |out, mask| {
        for (i, (bytes, cell)) in data
            .as_chunks::<8>()
            .0
            .iter()
            .zip(out.chunks_exact_mut(width))
            .enumerate()
        {
            let raw: [u8; 8] = *bytes;
            let ticks = i64::from_ne_bytes(raw);
            (|| -> PyResult<()> {
                let selected = query_target(target.map(|target| &target.0), i)
                    .map_err(QueryError::exception)?;
                if ticks == i64::MIN {
                    if boolean {
                        cell[0] = 0;
                    } else {
                        cell.copy_from_slice(&0_i64.to_ne_bytes());
                        mask[i] = 1;
                    }
                    return Ok(());
                }
                let source = i128::from(ticks) * unit.nanos();
                if Q == op::QUERY_UTC_OFFSET || Q == op::QUERY_IS_DST {
                    let value = if let Some(zone) = zone {
                        if let Some(offset) = fixed {
                            if Q == op::QUERY_UTC_OFFSET {
                                Some(offset)
                            } else {
                                if fixed_dst.is_none() {
                                    fixed_dst = Some(crate::host_zone::daylight_marker(
                                        &zone
                                            .call_method1("dst", (py.None(),))
                                            .map_err(crate::error_context::external)?,
                                    )?);
                                }
                                fixed_dst
                            }
                        } else {
                            let (local, offset, _) = super::zones::utc_local(source, zone)?;
                            if Q == op::QUERY_UTC_OFFSET {
                                Some(offset)
                            } else {
                                Some(crate::host_zone::daylight_marker(
                                    &zone
                                        .call_method1("dst", (&local,))
                                        .map_err(crate::error_context::external)?,
                                )?)
                            }
                        }
                    } else {
                        None
                    };
                    if Q == op::QUERY_IS_DST {
                        cell[0] = u8::from(value.is_some_and(|v| v > 0));
                    } else {
                        cell.copy_from_slice(
                            &value.map_or(0, |v| v.div_euclid(1_000_000)).to_ne_bytes(),
                        );
                        if value.is_none() {
                            mask[i] = 1;
                        }
                    }
                    return Ok(());
                }
                let wall = if let Some(offset) = fixed {
                    source + i128::from(offset) * 1000
                } else {
                    super::zones::utc_wall(
                        source,
                        zone.ok_or_else(|| crate::error_context::runtime("missing query region"))?,
                        None,
                    )?
                };
                let value = fact::<Q>(wall, selected, &mut cached).map_err(calendar_query_error)?;
                write_query_cell(cell, value, boolean);
                Ok(())
            })()
            .map_err(|error| {
                crate::error_context::item(py, error, entry, "result", i, None, false)
            })?;
        }
        Ok(())
    })
}

enum QueryError {
    MissingTarget(usize),
    Calendar(usize, Error),
}

impl QueryError {
    fn row(&self) -> usize {
        match self {
            Self::MissingTarget(row) | Self::Calendar(row, _) => *row,
        }
    }

    fn exception(self) -> PyErr {
        match self {
            Self::MissingTarget(_) => {
                crate::error_context::type_error("query targets cannot be missing")
            }
            Self::Calendar(_, error) => calendar_query_error(error),
        }
    }

    fn attached(self, py: Python<'_>, entry: &str) -> PyErr {
        let row = self.row();
        crate::error_context::item(py, self.exception(), entry, "result", row, None, false)
    }
}

fn query_target(
    target: Option<&Column<Option<i64>>>,
    row: usize,
) -> Result<Option<i64>, QueryError> {
    target
        .map(|values| values.get(row).ok_or(QueryError::MissingTarget(row)))
        .transpose()
}

fn write_query_cell(cell: &mut [u8], value: i64, boolean: bool) {
    if boolean {
        cell[0] = u8::from(value != 0);
    } else {
        cell.copy_from_slice(&value.to_ne_bytes());
    }
}

fn iso_fields(day: i64, cached: &mut Option<(i64, [i64; 3])>) -> Result<[i64; 3], Error> {
    if let Some((previous, fields)) = cached
        && *previous == day
    {
        return Ok(*fields);
    }
    let [year, _, _] = crate::calendar::from_ordinal(day).map_err(Error::Capacity)?;
    let fields = iso_at(year, day)?;
    *cached = Some((day, fields));
    Ok(fields)
}

/// Write the final column dtypes in contiguous sections of the output.
fn fill_iso<E>(
    data: &[u8],
    [years, weeks, days]: [&mut [u8]; 3],
    mask: &mut [u8],
    mut ordinal: impl FnMut(i64, usize) -> Result<i64, E>,
    error: impl Fn(QueryError) -> E,
) -> Result<(), E> {
    let years = years.as_chunks_mut::<8>().0;
    let weeks = weeks.as_chunks_mut::<4>().0;
    let days = days.as_chunks_mut::<4>().0;
    let mut cached = None;
    for (row, raw) in data.as_chunks::<8>().0.iter().enumerate() {
        let tick = i64::from_ne_bytes(*raw);
        if tick == i64::MIN {
            mask[row] = 1;
            continue;
        }
        let local = ordinal(tick, row)?;
        let [year, week, day] = iso_fields(local, &mut cached)
            .map_err(|cause| error(QueryError::Calendar(row, cause)))?;
        years[row] = year.to_ne_bytes();
        weeks[row] = (week as u32).to_ne_bytes();
        days[row] = (day as u32).to_ne_bytes();
    }
    Ok(())
}

fn iso_table<'py>(
    py: Python<'py>,
    data: &[u8],
    unit: Unit,
    zone: Option<&Bound<'py, PyAny>>,
    entry: &str,
    writable: bool,
) -> PyResult<Output<'py>> {
    let count = data.len() / 8;
    let size = count
        .checked_mul(16)
        .ok_or_else(|| crate::error_context::overflow("ISO table is too large"))?;
    let fixed = super::common::fixed_offset(
        py,
        &zone.map_or(Zone::Naive, |z| Zone::Object(z.clone().unbind())),
    )?;
    let fill = |out: [&mut [u8]; 3], mask: &mut [u8]| {
        if let Some(offset) = fixed {
            let local = LocalDay::new(unit, offset);
            run_native(py, data.len(), || {
                fill_iso(
                    data,
                    out,
                    mask,
                    |tick, _| Ok(local.ordinal(tick)),
                    |error| error,
                )
            })
            .map_err(|error| error.attached(py, entry))
        } else {
            fill_iso(
                data,
                out,
                mask,
                |tick, row| {
                    let nanos = i128::from(tick) * unit.nanos();
                    let result = zone
                        .ok_or_else(|| crate::error_context::runtime("missing ISO region"))
                        .and_then(|zone| super::zones::utc_wall(nanos, zone, None));
                    let wall = result.map_err(|error| {
                        crate::error_context::item(py, error, entry, "result", row, None, false)
                    })?;
                    i64::try_from(wall.div_euclid(NS_DAY) + 719_163).map_err(|_| {
                        QueryError::Calendar(row, Error::Capacity("calendar day overflow"))
                            .attached(py, entry)
                    })
                },
                |error| error.attached(py, entry),
            )
        }
    };
    if writable {
        let columns = integer_table!(py, count, [year: 8, week: 4, day: 4], {
            fill([year.0, week.0, day.0], year.1)?;
            week.1.copy_from_slice(year.1);
            day.1.copy_from_slice(year.1);
            Ok(())
        });
        return Ok((columns.into_pyobject(py)?.into_any(), None));
    }
    let mut mask = super::common::vector(count)?;
    mask.resize(count, 0);
    let packed = PyBytes::new_with(py, size, |out| {
        let (years, rest) = out.split_at_mut(count * 8);
        let (weeks, days) = rest.split_at_mut(count * 4);
        fill([years, weeks, days], &mut mask)
    })?;
    Ok((
        packed.into_any(),
        mask.contains(&1)
            .then(|| PyBytes::new(py, &mask).into_any()),
    ))
}

fn index_years<'py>(
    py: Python<'py>,
    ticks: &[[u8; 8]],
    unit: Unit,
    entry: &str,
) -> PyResult<Bound<'py, PyAny>> {
    let mut cached = None;
    let local = LocalDay::new(unit, 0);
    let mut floating = None;
    let years = PyByteArray::new_with(py, ticks.len() * 4, |out| {
        let fill = || {
            for (i, (tick, out)) in ticks.iter().zip(out.as_chunks_mut::<4>().0).enumerate() {
                let tick = i64::from_ne_bytes(*tick);
                if tick == i64::MIN {
                    return Ok(Some(i));
                }
                let year = local
                    .fact::<{ op::QUERY_INDEX_YEAR }>(tick, None, &mut cached)
                    .map_err(|error| QueryError::Calendar(i, error))?;
                // At most i64 milliseconds from the epoch. An i32 year fits.
                *out = (year as i32).to_ne_bytes();
            }
            Ok(None)
        };
        let Some(first) = run_native(py, std::mem::size_of_val(ticks), fill)
            .map_err(|error: QueryError| error.attached(py, entry))?
        else {
            return Ok(());
        };
        // The private int32 allocation is still borrowed by this initializer.
        // Widen its completed prefix once and resume at the first missing row.
        floating = Some(PyByteArray::new_with(py, ticks.len() * 8, |result| {
            run_native(py, std::mem::size_of_val(ticks), || {
                let (prefix, suffix) = result.as_chunks_mut::<8>().0.split_at_mut(first);
                for (slot, raw) in prefix.iter_mut().zip(out.as_chunks::<4>().0) {
                    *slot = f64::from(i32::from_ne_bytes(*raw)).to_ne_bytes();
                }
                for (i, (slot, raw)) in suffix.iter_mut().zip(&ticks[first..]).enumerate() {
                    let tick = i64::from_ne_bytes(*raw);
                    let year = if tick == i64::MIN {
                        f64::NAN
                    } else {
                        local
                            .fact::<{ op::QUERY_INDEX_YEAR }>(tick, None, &mut cached)
                            .map_err(|error| QueryError::Calendar(first + i, error))?
                            as f64
                    };
                    *slot = year.to_ne_bytes();
                }
                Ok(())
            })
            .map_err(|error: QueryError| error.attached(py, entry))
        })?);
        Ok(())
    })?;
    match floating {
        Some(values) => Ok((values, "float64").into_pyobject(py)?.into_any()),
        None => Ok(years.into_any()),
    }
}

#[pyfunction]
#[pyo3(signature=(data,unit,zone,query,entry,target=None))]
fn _pddt_query<'py>(
    py: Python<'py>,
    data: InputBytes<'py>,
    unit: &str,
    zone: Option<&Bound<'py, PyAny>>,
    query: u8,
    entry: &str,
    target: Option<PyRef<'_, Integers>>,
) -> PyResult<Output<'py>> {
    query_impl(py, data, unit, zone, query, entry, target.as_deref(), false)
}

#[pyfunction]
fn _pddt_query_index<'py>(
    index: &Bound<'py, PyAny>,
    query: u8,
    entry: &str,
    adapt: &Bound<'py, PyAny>,
    target: &Bound<'py, PyAny>,
    parameter: Option<&str>,
) -> PyResult<Output<'py>> {
    let prepared = if let Some(parameter) = parameter {
        Some(super::arguments::Component::read(
            target,
            index.len()?,
            entry,
            &format!("is_{parameter}"),
            0,
            adapt,
        )?)
    } else {
        None
    };
    let source = super::common::Snapshot::read(index)?;
    query_impl(
        index.py(),
        source.data,
        source.unit.to_str()?,
        Some(&source.zone),
        query,
        entry,
        prepared.as_ref().map(super::arguments::Component::values),
        query != op::QUERY_INDEX_YEAR,
    )
}

#[expect(
    clippy::too_many_arguments,
    reason = "Both query boundaries share dispatch and validation"
)]
fn query_impl<'py>(
    py: Python<'py>,
    data: InputBytes<'py>,
    unit: &str,
    zone: Option<&Bound<'py, PyAny>>,
    query: u8,
    entry: &str,
    target: Option<&Integers>,
    writable: bool,
) -> PyResult<Output<'py>> {
    let data = data.as_slice()?;
    if !data.len().is_multiple_of(8) {
        return Err(crate::error_context::runtime("invalid query source buffer"));
    }
    let unit = crate::epoch::parse_unit(unit)?;
    let zone = zone.filter(|v| !v.is_none());
    if query == op::QUERY_ISO_CALENDAR {
        return iso_table(py, data, unit, zone, entry, writable);
    }
    if let Some(target) = &target
        && target.0.len().is_some_and(|n| n != data.len() / 8)
    {
        return Err(crate::error_context::value_error(
            "query target length must equal source length",
        ));
    }
    let ticks = data.as_chunks::<8>().0;
    if query == op::QUERY_INDEX_YEAR
        && target.is_none()
        && !matches!(unit, Unit::Second)
        && super::common::fixed_offset(
            py,
            &zone.map_or(Zone::Naive, |z| Zone::Object(z.clone().unbind())),
        )? == Some(0)
    {
        return Ok((index_years(py, ticks, unit, entry)?, None));
    }
    macro_rules! dispatch {
        ($($id:path),*) => {
            match query {
                $($id => loop_query::<{ $id }>(py, data, unit, zone, target, entry, writable),)*
                _ => Err(crate::error_context::runtime("unknown native query")),
            }
        };
    }
    dispatch!(
        op::QUERY_ISO_YEAR,
        op::QUERY_ISO_WEEK,
        op::QUERY_ISO_WEEKDAY,
        op::QUERY_DAYS_IN_YEAR,
        op::QUERY_DAYS_BEFORE_YEAR,
        op::QUERY_DAYS_IN_QUARTER,
        op::QUERY_DAYS_BEFORE_QUARTER,
        op::QUERY_DAY_OF_QUARTER,
        op::QUERY_DAYS_BEFORE_MONTH,
        op::QUERY_DAY_OF_MONTH,
        op::QUERY_MILLISECOND,
        op::QUERY_LEAP_BETWEEN,
        op::QUERY_UTC_OFFSET,
        op::QUERY_IS_YEAR,
        op::QUERY_IS_QUARTER,
        op::QUERY_IS_MONTH,
        op::QUERY_IS_WEEKDAY,
        op::QUERY_IS_DAY,
        op::QUERY_IS_LONG_YEAR,
        op::QUERY_IS_DST,
        op::QUERY_IS_PAST,
        op::QUERY_IS_FUTURE,
        op::QUERY_INDEX_YEAR
    )
}

pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(_pddt_query_index, module)?)?;
    module.add_function(wrap_pyfunction!(_pddt_query, module)?)
}
