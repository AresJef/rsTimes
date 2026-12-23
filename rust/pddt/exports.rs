//! Direct calendar tables and final scalar/string exports over native date ticks.
use super::common::{NS_DAY, integer_table};
use crate::calendar_query::{self, CalendarDay, LocalDay};
use crate::epoch::{Unit, Zone};
use crate::opcodes as op;
use pyo3::prelude::*;
use pyo3::types::{
    PyBytes, PyDate, PyDateTime, PyDict, PyList, PyString, PyTime, PyTimeAccess, PyTzInfo,
};

struct View<'a, 'py> {
    zone: Option<&'a Bound<'py, PyAny>>,
    fixed: Option<i64>,
}
struct Local<'py> {
    nanos: i128,
    offset: Option<i64>,
    fold: bool,
    carrier: Option<Bound<'py, PyDateTime>>,
}
impl<'a, 'py> View<'a, 'py> {
    fn new(py: Python<'py>, zone: Option<&'a Bound<'py, PyAny>>) -> PyResult<Self> {
        let zone = zone.filter(|z| !z.is_none());
        let fixed = super::common::fixed_offset(
            py,
            &zone.map_or(Zone::Naive, |z| Zone::Object(z.clone().unbind())),
        )?;
        Ok(Self { zone, fixed })
    }
    fn local(&self, nanos: i128) -> PyResult<Local<'py>> {
        if let Some(offset) = self.fixed {
            Ok(Local {
                nanos: nanos + i128::from(offset) * 1000,
                offset: self.zone.map(|_| offset),
                fold: false,
                carrier: None,
            })
        } else {
            let zone = self
                .zone
                .ok_or_else(|| crate::error_context::runtime("missing export region"))?;
            let (carrier, offset, nanos) = super::zones::utc_local(nanos, zone)?;
            Ok(Local {
                nanos,
                offset: Some(offset),
                fold: carrier.get_fold(),
                carrier: Some(carrier),
            })
        }
    }
    fn dst(&self, py: Python<'py>, local: &Local<'py>, fixed: &mut Option<i64>) -> PyResult<i64> {
        let Some(zone) = self.zone else {
            return Ok(-1);
        };
        if let Some(carrier) = &local.carrier {
            return crate::host_zone::daylight_marker(
                &zone
                    .call_method1("dst", (carrier,))
                    .map_err(crate::error_context::external)?,
            );
        }
        if let Some(value) = fixed {
            return Ok(*value);
        }
        let value = crate::host_zone::daylight_marker(
            &zone
                .call_method1("dst", (py.None(),))
                .map_err(crate::error_context::external)?,
        )?;
        *fixed = Some(value);
        Ok(value)
    }
}

use crate::temporal_output::{iso_text, seconds_float};

fn write_zero_offset_seconds(data: &[u8], out: &mut [u8], unit: Unit) {
    let denominator = unit.ticks_per_second();
    write_seconds(data, out, |tick| {
        seconds_float(i128::from(tick), denominator)
    });
}

fn write_seconds(data: &[u8], out: &mut [u8], convert: impl Fn(i64) -> f64) {
    for (raw, slot) in data
        .as_chunks::<8>()
        .0
        .iter()
        .zip(out.as_chunks_mut::<8>().0)
    {
        let tick = i64::from_ne_bytes(*raw);
        let value = if tick == i64::MIN {
            f64::NAN
        } else {
            convert(tick)
        };
        *slot = value.to_ne_bytes();
    }
}

const NUMERIC_SECONDS: u8 = 0;
const NUMERIC_MICROSECONDS: u8 = 1;
const NUMERIC_ORDINAL: u8 = 2;
const NUMERIC_TIMESTAMP: u8 = 3;
const NUMERIC_TIMEDF: u8 = 4;
const NUMERIC_UTC_TIMEDF: u8 = 5;
const OBJECT_DATETIME: u8 = 0;
const OBJECT_DATE: u8 = 1;
const OBJECT_TIME: u8 = 2;
const OBJECT_TIMETZ: u8 = 3;
const OBJECT_TZNAME: u8 = 4;
const OBJECT_ISOFORMAT: u8 = 5;
const OBJECT_CTIME: u8 = 6;
const OBJECT_MONTH_NAME: u8 = 7;
const OBJECT_WEEKDAY_NAME: u8 = 8;
fn write_numeric(out: &mut [u8], nanos: i128, kind: u8, unit: Unit) -> Result<(), &'static str> {
    match kind {
        NUMERIC_MICROSECONDS => {
            let value = i64::try_from(nanos.div_euclid(1000))
                .map_err(|_| "microseconds exceed int64 capacity")?;
            out.copy_from_slice(&value.to_ne_bytes());
        }
        NUMERIC_ORDINAL => {
            let value = i64::try_from(nanos.div_euclid(NS_DAY) + 719_163)
                .map_err(|_| "ordinal exceeds int64 capacity")?;
            out.copy_from_slice(&value.to_ne_bytes());
        }
        _ => out.copy_from_slice(&crate::temporal_output::wall_seconds(nanos, unit).to_ne_bytes()),
    }
    Ok(())
}

struct Table<'a> {
    columns: [&'a mut [u8]; 9],
    mask: &'a mut [u8],
}

impl Table<'_> {
    fn write(
        &mut self,
        row: usize,
        wall: i128,
        cached: &mut Option<CalendarDay>,
    ) -> Result<(), calendar_query::Error> {
        // Signed 64-bit seconds plus a timezone offset fit in i64 days.
        let ordinal = (wall.div_euclid(NS_DAY) + 719_163) as i64;
        let date = CalendarDay::resolve(ordinal, cached)?;
        let clock = (wall.rem_euclid(NS_DAY) / 1_000_000_000) as u32;
        let [
            years,
            months,
            days,
            hours,
            minutes,
            seconds,
            weekdays,
            yeardays,
            _,
        ] = &mut self.columns;
        years.as_chunks_mut::<8>().0[row] = date.fields[0].to_ne_bytes();
        months[row] = date.fields[1] as u8;
        days[row] = date.fields[2] as u8;
        hours[row] = (clock / 3600) as u8;
        minutes[row] = (clock / 60 % 60) as u8;
        seconds[row] = (clock % 60) as u8;
        weekdays[row] = date.weekday;
        yeardays.as_chunks_mut::<2>().0[row] = date.yearday.to_ne_bytes();
        Ok(())
    }
}

fn fill_table(
    py: Python<'_>,
    data: &[u8],
    unit: Unit,
    view: &View<'_, '_>,
    utc: bool,
    entry: &str,
    mut table: Table<'_>,
) -> PyResult<()> {
    let ticks = data.as_chunks::<8>().0;
    let mut cached = None;
    let locate =
        |row, error| crate::error_context::item(py, error, entry, "result", row, None, false);
    if let Some(offset) = view.fixed {
        let dst = if utc || view.zone.is_none() {
            if utc { 0 } else { -1 }
        } else if let Some(row) = super::buffer::run_native(py, data.len(), || {
            ticks
                .iter()
                .position(|raw| i64::from_ne_bytes(*raw) != i64::MIN)
        }) {
            let instant = i128::from(i64::from_ne_bytes(ticks[row])) * unit.nanos();
            let local = view.local(instant).map_err(|e| locate(row, e))?;
            view.dst(py, &local, &mut None)
                .map_err(|e| locate(row, e))?
        } else {
            table.mask.fill(1);
            return Ok(());
        };
        return super::buffer::run_native(py, data.len(), || {
            for (row, raw) in ticks.iter().enumerate() {
                let tick = i64::from_ne_bytes(*raw);
                if tick == i64::MIN {
                    table.mask[row] = 1;
                    continue;
                }
                let wall = i128::from(tick) * unit.nanos() + i128::from(offset) * 1000;
                table.write(row, wall, &mut cached).map_err(|e| (row, e))?;
                table.columns[8][row] = dst as u8;
            }
            Ok(())
        })
        .map_err(|(row, error)| locate(row, crate::error_context::calendar_query_error(error)));
    }
    for (row, raw) in ticks.iter().enumerate() {
        let tick = i64::from_ne_bytes(*raw);
        if tick == i64::MIN {
            table.mask[row] = 1;
            continue;
        }
        let local = view
            .local(i128::from(tick) * unit.nanos())
            .map_err(|e| locate(row, e))?;
        table
            .write(row, local.nanos, &mut cached)
            .map_err(|e| locate(row, crate::error_context::calendar_query_error(e)))?;
        table.columns[8][row] = view
            .dst(py, &local, &mut None)
            .map_err(|e| locate(row, e))? as u8;
    }
    Ok(())
}

#[pyfunction]
fn _pddt_export_index<'py>(
    index: &Bound<'py, PyAny>,
    kind: u8,
    entry: &str,
    utc: bool,
) -> PyResult<(Bound<'py, PyAny>, Option<Bound<'py, PyBytes>>)> {
    let py = index.py();
    let source = super::common::Snapshot::read(index)?;
    let unit = source.unit.to_str()?;
    if !matches!(kind, NUMERIC_TIMEDF | NUMERIC_UTC_TIMEDF) {
        let (data, mask) =
            _pddt_export(py, source.data, unit, Some(&source.zone), kind, entry, utc)?;
        return Ok((data.into_any(), mask));
    }
    let data = source.data.as_slice()?;
    if !data.len().is_multiple_of(8) {
        return Err(crate::error_context::runtime("invalid export metadata"));
    }
    let unit = crate::epoch::parse_unit(unit)?;
    let utc = kind == NUMERIC_UTC_TIMEDF;
    let view = View::new(py, (!utc).then_some(&source.zone))?;
    let columns: Vec<super::common::IntegerColumn<'py>> = integer_table!(py, data.len() / 8,
    [year: 8, month: 1, day: 1, hour: 1, minute: 1, second: 1, weekday: 1, yearday: 2, dst: 1], {
        fill_table(py, data, unit, &view, utc, entry, Table {
            columns: [year.0, month.0, day.0, hour.0, minute.0, second.0, weekday.0, yearday.0, dst.0],
            mask: year.1,
        })?;
        for mask in [month.1, day.1, hour.1, minute.1, second.1, weekday.1, yearday.1, dst.1] {
            mask.copy_from_slice(year.1);
        }
        Ok(())
    });
    Ok((columns.into_pyobject(py)?.into_any(), None))
}

#[pyfunction]
fn _pddt_objects_index<'py>(
    index: &Bound<'py, PyAny>,
    kind: u8,
    entry: &str,
    class: Option<&Bound<'py, PyAny>>,
    option: Option<&Bound<'py, PyAny>>,
    timespec: Option<&Bound<'py, PyAny>>,
) -> PyResult<Bound<'py, PyList>> {
    let source = super::common::Snapshot::read(index)?;
    _pddt_objects(
        index.py(),
        source.data,
        source.unit.to_str()?,
        Some(&source.zone),
        kind,
        entry,
        class,
        option,
        timespec,
    )
}

type Output<'py> = (Bound<'py, PyBytes>, Option<Bound<'py, PyBytes>>);
#[pyfunction]
#[pyo3(signature=(data,unit,zone,kind,entry,utc=false))]
fn _pddt_export<'py>(
    py: Python<'py>,
    data: super::buffer::InputBytes<'py>,
    unit: &str,
    zone: Option<&Bound<'py, PyAny>>,
    kind: u8,
    entry: &str,
    utc: bool,
) -> PyResult<Output<'py>> {
    let data = data.as_slice()?;
    if !data.len().is_multiple_of(8) || kind > NUMERIC_UTC_TIMEDF {
        return Err(crate::error_context::runtime("invalid export metadata"));
    }
    let unit = crate::epoch::parse_unit(unit)?;
    let count = data.len() / 8;
    let aware = zone.is_some_and(|z| !z.is_none());
    let utc_only = kind == NUMERIC_UTC_TIMEDF
        || (kind == NUMERIC_SECONDS || kind == NUMERIC_MICROSECONDS) && utc
        || kind == NUMERIC_TIMESTAMP && aware;
    let view = View::new(py, if utc_only { None } else { zone })?;
    let size = count
        .checked_mul(if kind >= NUMERIC_TIMEDF { 17 } else { 8 })
        .ok_or_else(|| crate::error_context::overflow("export array is too large"))?;
    let mut mask = None;
    let packed = PyBytes::new_with(py, size, |out| {
        if kind >= NUMERIC_TIMEDF {
            // Column order and native widths match _TM_DTYPES. The total size
            // was checked before allocation, so each column offset fits.
            let (years, tail) = out.split_at_mut(count * 8);
            let (months, tail) = tail.split_at_mut(count);
            let (days, tail) = tail.split_at_mut(count);
            let (hours, tail) = tail.split_at_mut(count);
            let (minutes, tail) = tail.split_at_mut(count);
            let (seconds, tail) = tail.split_at_mut(count);
            let (weekdays, tail) = tail.split_at_mut(count);
            let (yeardays, daylight) = tail.split_at_mut(count * 2);
            let mut missing = super::common::vector(count)?;
            missing.resize(count, 0);
            fill_table(
                py,
                data,
                unit,
                &view,
                utc_only,
                entry,
                Table {
                    columns: [
                        years, months, days, hours, minutes, seconds, weekdays, yeardays, daylight,
                    ],
                    mask: &mut missing,
                },
            )?;
            if missing.contains(&1) {
                mask = Some(missing);
            }
            return Ok(());
        }
        if kind == NUMERIC_SECONDS && view.fixed == Some(0) {
            super::buffer::run_native(py, data.len(), || {
                write_zero_offset_seconds(data, out, unit)
            });
            return Ok(());
        }
        if kind <= NUMERIC_ORDINAL
            && let Some(offset) = view.fixed
        {
            let fill = || {
                for (row, (raw, cell)) in data
                    .as_chunks::<8>()
                    .0
                    .iter()
                    .zip(out.as_chunks_mut::<8>().0)
                    .enumerate()
                {
                    let tick = i64::from_ne_bytes(*raw);
                    if tick == i64::MIN {
                        if kind == NUMERIC_SECONDS {
                            *cell = f64::NAN.to_ne_bytes();
                        } else {
                            super::common::try_missing_mask(&mut mask, count, row)
                                .map_err(|_| None)?;
                        }
                        continue;
                    }
                    let nanos = i128::from(tick) * unit.nanos() + i128::from(offset) * 1000;
                    write_numeric(cell, nanos, kind, unit).map_err(|error| Some((row, error)))?;
                }
                Ok(())
            };
            return super::buffer::run_native(py, data.len(), fill).map_err(|error| match error {
                Some((row, message)) => crate::error_context::item(
                    py,
                    crate::error_context::overflow(message),
                    entry,
                    "result",
                    row,
                    None,
                    false,
                ),
                None => {
                    pyo3::exceptions::PyMemoryError::new_err("cannot allocate date-query output")
                }
            });
        }
        let local_zone = if kind == NUMERIC_TIMESTAMP {
            if aware {
                // The source already stores actual UTC instants.
                super::buffer::run_native(py, data.len(), || {
                    write_zero_offset_seconds(data, out, unit)
                });
                return Ok(());
            }
            let Some(first) = data
                .as_chunks::<8>()
                .0
                .iter()
                .position(|raw| i64::from_ne_bytes(*raw) != i64::MIN)
            else {
                out.as_chunks_mut::<8>().0.fill(f64::NAN.to_ne_bytes());
                return Ok(());
            };
            // Resolve the local zone only if an actual date needs it. Keep
            // allocation and the first valid row's error location unchanged.
            let (zone, fixed) = (|| {
                let zone = super::common::local_zone(py)?;
                let fixed = super::common::fixed_offset(py, &Zone::Object(zone.clone().unbind()))?;
                Ok((zone, fixed))
            })()
            .map_err(|error| {
                crate::error_context::item(py, error, entry, "result", first, None, false)
            })?;
            if fixed == Some(0) {
                let (missing, remaining) = out.split_at_mut(first * 8);
                missing.as_chunks_mut::<8>().0.fill(f64::NAN.to_ne_bytes());
                super::buffer::run_native(py, data.len(), || {
                    write_zero_offset_seconds(&data[first * 8..], remaining, unit)
                });
                return Ok(());
            }
            Some((zone, fixed))
        } else {
            None
        };
        for (i, (raw, out)) in data
            .as_chunks::<8>()
            .0
            .iter()
            .zip(out.as_chunks_mut::<8>().0)
            .enumerate()
        {
            let tick = i64::from_ne_bytes(*raw);
            if tick == i64::MIN {
                if kind == NUMERIC_SECONDS || kind == NUMERIC_TIMESTAMP {
                    out.copy_from_slice(&f64::NAN.to_ne_bytes());
                } else {
                    out.fill(0);
                    super::common::missing_mask(&mut mask, count, i)?;
                }
                continue;
            }
            let ns = i128::from(tick) * unit.nanos();
            let result = (|| -> PyResult<()> {
                let local = if utc_only {
                    Local {
                        nanos: ns,
                        offset: None,
                        fold: false,
                        carrier: None,
                    }
                } else {
                    view.local(ns)?
                };
                let ns = if let Some((zone, fixed)) = &local_zone {
                    if let Some(offset) = fixed {
                        local.nanos - i128::from(*offset) * 1000
                    } else {
                        match super::zones::candidates(local.nanos, zone)? {
                            super::zones::Candidates::One(v) => v,
                            super::zones::Candidates::Repeated(..) => {
                                return Err(crate::error_context::value_error(
                                    "local time occurs twice; call tz_localize with an explicit ambiguous policy before timestamp()",
                                ));
                            }
                            super::zones::Candidates::Gap { .. } => {
                                return Err(crate::error_context::value_error(
                                    "local time does not exist; call tz_localize with an explicit nonexistent policy before timestamp()",
                                ));
                            }
                        }
                    }
                } else {
                    local.nanos
                };
                write_numeric(out, ns, kind, unit).map_err(crate::error_context::overflow)?;
                Ok(())
            })();
            result
                .map_err(|e| crate::error_context::item(py, e, entry, "result", i, None, false))?;
        }
        Ok(())
    })?;
    Ok((packed, mask.map(|m| PyBytes::new(py, &m))))
}

struct ObjectOptions<'a, 'py> {
    class: Option<&'a Bound<'py, PyAny>>,
    sep: &'a str,
    precision: u8,
    group: usize,
}
fn objects<'py, const K: u8>(
    py: Python<'py>,
    data: &[u8],
    unit: Unit,
    view: View<'_, 'py>,
    options: &ObjectOptions<'_, 'py>,
    entry: &str,
) -> PyResult<Bound<'py, PyList>> {
    let out = PyList::empty(py);
    let mut fixed_name = None;
    let mut cached = None;
    let fixed_day = view.fixed.map(|offset| LocalDay::new(unit, offset));
    let mut iso_buffer = String::new();
    for (i, raw) in data.as_chunks::<8>().0.iter().enumerate() {
        let tick = i64::from_ne_bytes(*raw);
        if tick == i64::MIN {
            out.append(if K <= OBJECT_TIMETZ {
                super::prepare::nat(py)?
            } else {
                py.None().into_bound(py)
            })?;
            continue;
        }
        let result = (|| -> PyResult<Bound<'py, PyAny>> {
            if K == OBJECT_TZNAME && view.zone.is_none() {
                return Ok(py.None().into_bound(py));
            }
            if K == OBJECT_MONTH_NAME || K == OBJECT_WEEKDAY_NAME {
                let ordinal = match fixed_day {
                    Some(day) => day.ordinal(tick),
                    None => {
                        let local = view.local(i128::from(tick) * unit.nanos())?;
                        (local.nanos.div_euclid(NS_DAY) + 719_163) as i64
                    }
                };
                let position = if K == OBJECT_MONTH_NAME {
                    calendar_query::date_fact::<{ op::QUERY_MONTH }>(ordinal, None, &mut cached)
                        .map_err(crate::error_context::calendar_query_error)?
                        - 1
                } else {
                    12 + (ordinal - 1).rem_euclid(7)
                };
                return crate::localization::calendar_name(py, options.group, position as usize)
                    .map(Bound::into_any);
            }
            let local = view.local(i128::from(tick) * unit.nanos())?;
            if K == OBJECT_TZNAME {
                let zone = view
                    .zone
                    .ok_or_else(|| crate::error_context::runtime("missing tzname zone"))?;
                let name = if let Some(carrier) = &local.carrier {
                    zone.call_method1("tzname", (carrier,))
                        .map_err(crate::error_context::external)?
                } else if let Some(name) = &fixed_name {
                    Bound::clone(name)
                } else {
                    let name = zone
                        .call_method1("tzname", (py.None(),))
                        .map_err(crate::error_context::external)?;
                    fixed_name = Some(name.clone());
                    name
                };
                if !name.is_none() && !name.is_instance_of::<PyString>() {
                    return Err(crate::error_context::type_error(
                        "tzname() must return a string or None",
                    ));
                }
                return Ok(name);
            }
            let f = super::operations::fields(local.nanos)?;
            if K == OBJECT_DATETIME {
                let class = options
                    .class
                    .ok_or_else(|| crate::error_context::runtime("missing Pydt output class"))?;
                let fields = [f[0], f[1], f[2], f[3], f[4], f[5], f[6]];
                let none = py.None().into_bound(py);
                let zone = view.zone.unwrap_or(&none);
                if let Some(value) =
                    crate::pydt::try_from_fields(class, fields, zone, i32::from(local.fold))?
                {
                    return Ok(value);
                }
                let kwargs = PyDict::new(py);
                kwargs.set_item("tzinfo", zone)?;
                kwargs.set_item("fold", local.fold)?;
                return class
                    .call((f[0], f[1], f[2], f[3], f[4], f[5], f[6]), Some(&kwargs))
                    .map_err(crate::error_context::external);
            }
            if K == OBJECT_DATE {
                if !(1..=9999).contains(&f[0]) {
                    return Err(crate::error_context::value_error(
                        "year must be in 1 through 9999 for a Python date",
                    ));
                }
                return PyDate::new(py, f[0] as i32, f[1] as u8, f[2] as u8).map(Bound::into_any);
            }
            if K == OBJECT_TIME || K == OBJECT_TIMETZ {
                let zone = if K == OBJECT_TIMETZ {
                    view.zone.map(|z| z.cast::<PyTzInfo>()).transpose()?
                } else {
                    None
                };
                return PyTime::new_with_fold(
                    py,
                    f[3] as u8,
                    f[4] as u8,
                    f[5] as u8,
                    f[6] as u32,
                    zone,
                    local.fold,
                )
                .map(Bound::into_any);
            }
            if K == OBJECT_ISOFORMAT {
                iso_text(
                    &mut iso_buffer,
                    f,
                    options.sep,
                    options.precision,
                    local.offset,
                );
                return Ok(PyString::new(py, &iso_buffer).into_any());
            }
            let ordinal = crate::calendar::checked_ordinal(f[0], f[1], f[2])
                .map_err(crate::error_context::overflow)?;
            let weekday = (ordinal - 1).rem_euclid(7) as usize;
            crate::temporal_output::ctime_text(&mut iso_buffer, &f, weekday);
            Ok(PyString::new(py, &iso_buffer).into_any())
        })();
        out.append(
            result
                .map_err(|e| crate::error_context::item(py, e, entry, "result", i, None, false))?,
        )?;
    }
    Ok(out)
}

#[pyfunction]
#[expect(
    clippy::too_many_arguments,
    reason = "One final object export boundary with once-prepared output options"
)]
#[pyo3(signature=(data,unit,zone,kind,entry,class=None,option=None,timespec=None))]
fn _pddt_objects<'py>(
    py: Python<'py>,
    data: super::buffer::InputBytes<'py>,
    unit: &str,
    zone: Option<&Bound<'py, PyAny>>,
    kind: u8,
    entry: &str,
    class: Option<&Bound<'py, PyAny>>,
    option: Option<&Bound<'py, PyAny>>,
    timespec: Option<&Bound<'py, PyAny>>,
) -> PyResult<Bound<'py, PyList>> {
    let data = data.as_slice()?;
    if !data.len().is_multiple_of(8) {
        return Err(crate::error_context::runtime(
            "invalid object export buffer",
        ));
    }
    let unit = crate::epoch::parse_unit(unit)?;
    let view = View::new(py, zone)?;
    let mut options = ObjectOptions {
        class,
        sep: "T",
        precision: 0,
        group: 0,
    };
    if kind == OBJECT_ISOFORMAT {
        (options.sep, options.precision) = crate::date_input::iso_output_options(
            option,
            timespec,
            "unknown ISO timespec; use auto, hours, minutes, seconds, milliseconds, microseconds or nanoseconds",
        )?;
    } else if kind == OBJECT_MONTH_NAME || kind == OBJECT_WEEKDAY_NAME {
        options.group = crate::localization::name_group(py, option)?;
    }
    macro_rules! dispatch {
        ($($id:path),*) => {
            match kind {
                $($id => objects::<{ $id }>(py, data, unit, view, &options, entry),)*
                _ => Err(crate::error_context::runtime("unknown object output kind")),
            }
        };
    }
    dispatch!(
        OBJECT_DATETIME,
        OBJECT_DATE,
        OBJECT_TIME,
        OBJECT_TIMETZ,
        OBJECT_TZNAME,
        OBJECT_ISOFORMAT,
        OBJECT_CTIME,
        OBJECT_MONTH_NAME,
        OBJECT_WEEKDAY_NAME
    )
}

pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    super::strftime::configure(module)?;
    module.add_function(wrap_pyfunction!(_pddt_export_index, module)?)?;
    module.add_function(wrap_pyfunction!(_pddt_objects_index, module)?)?;
    module.add_function(wrap_pyfunction!(_pddt_export, module)?)?;
    module.add_function(wrap_pyfunction!(_pddt_objects, module)?)
}
