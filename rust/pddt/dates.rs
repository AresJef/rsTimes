//! Actual date roles and scalar/column calendar factories before final wrapping.
use super::arguments::{Column, Integers};
use super::common::{NS_DAY, Rows, broadcast_tick, finish};
use crate::epoch::{self, Parsed, Unit, Zone};
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyList, PyTuple};

struct NumpyDate {
    ticks: i64,
    code: i32,
    multiplier: i32,
    unit: Unit,
}

impl NumpyDate {
    fn read(value: &Bound<'_, PyAny>) -> PyResult<Option<Self>> {
        let Some((ticks, code, multiplier)) = crate::numpy_scalar::datetime_ticks(value)? else {
            return Ok(None);
        };
        let unit = crate::date_input::scalar_unit(code)?;
        Ok(Some(Self {
            ticks,
            code,
            multiplier,
            unit,
        }))
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum DateKind {
    Iso,
    Numpy,
    Date,
    Datetime,
}

fn role(
    value: &Bound<'_, PyAny>,
    kind: DateKind,
    replace: bool,
    rows: &mut Rows,
    numpy: Option<NumpyDate>,
) -> PyResult<Option<(Parsed, bool)>> {
    if kind == DateKind::Iso {
        if !value.is_instance_of::<pyo3::types::PyString>()
            && super::arguments::date_missing(value)?
        {
            return Ok(None);
        }
        let text = value.cast::<pyo3::types::PyString>().map_err(|_| {
            crate::error_context::type_error("fromisoformat requires ISO text values")
        })?;
        let view = crate::parser::text::TextView::new(text);
        if view.len() <= 3 && crate::date_input::missing_text(text) {
            return Ok(None);
        }
        return crate::parser::iso_factory::read(&view).map(|p| Some((p, false)));
    }
    if kind == DateKind::Numpy {
        let source = if let Some(source) = numpy {
            source
        } else {
            match crate::date_input::non_numpy_date_missing(value)? {
                Some(true) => return Ok(None),
                Some(false) => None,
                None => NumpyDate::read(value)?,
            }
            .ok_or_else(|| {
                crate::error_context::type_error(
                    "requires a NumPy datetime64 value; use fromdatetime for Python datetime",
                )
            })?
        };
        if source.ticks == i64::MIN {
            rows.unit = rows.unit.max(source.unit);
            return Ok(None);
        }
        return epoch::native_datetime_ticks(source.ticks, source.code, source.multiplier)
            .map(|value| Some((value, false)));
    }
    crate::date_input::named_date(
        value,
        match kind {
            DateKind::Date => crate::date_input::DateSource::Date,
            _ => crate::date_input::DateSource::Datetime,
        },
        replace,
    )
}

#[pyfunction]
#[expect(
    clippy::too_many_arguments,
    reason = "Once-prepared actual date factory boundary"
)]
#[pyo3(signature=(data,policy,kind,size=None,column=false,unit=None,target=None,entry="Pddt"))]
fn _pddt_date_objects<'py>(
    py: Python<'py>,
    data: &Bound<'py, PyAny>,
    policy: PyRef<'_, super::zones::Policies>,
    kind: &str,
    size: Option<usize>,
    column: bool,
    unit: Option<&str>,
    target: Option<&Bound<'py, PyAny>>,
    entry: &str,
) -> PyResult<(Bound<'py, PyBytes>, &'static str, Py<PyAny>)> {
    let requested = unit.map(crate::epoch::parse_unit).transpose()?;
    let mut rows = Rows::new(Unit::Second);
    let replace = target.is_some_and(|t| !t.is_none());
    let kind = match kind {
        "iso" => DateKind::Iso,
        "numpy" => DateKind::Numpy,
        "date" => DateKind::Date,
        _ => DateKind::Datetime,
    };
    let parameter = match kind {
        DateKind::Iso => "dtstr",
        DateKind::Numpy => "dt64",
        _ => "dt",
    };
    let (numpy, missing) = if column {
        (None, false)
    } else if kind == DateKind::Numpy {
        match crate::date_input::non_numpy_date_missing(data)? {
            Some(missing) => (None, missing),
            None => (NumpyDate::read(data)?, false),
        }
    } else {
        (None, super::arguments::date_missing(data)?)
    };
    let scalar = !column
        && (missing
            || numpy.is_some()
            || crate::date_input::InputRole::DateFactory
                .scalar(data, column)
                .map_err(|error| {
                    crate::error_context::argument(py, error, entry, parameter, data)
                })?);
    if scalar {
        let count = size.ok_or_else(|| {
            crate::error_context::value_error("a scalar factory input requires size")
        })?;
        let parsed = role(data, kind, replace, &mut rows, numpy)
            .map_err(|e| crate::error_context::argument(py, e, entry, parameter, data))?;
        Rows::check_capacity(count)?;
        if let Some((parsed, instant)) = parsed {
            rows.push(py, parsed, instant)?;
        } else {
            rows.missing()?;
        }
        rows.empty_zone = rows.sources[0].zone;
        if count > 1
            && policy.is_scalar()
            && super::common::standard_source(py, &rows.zones[rows.empty_zone])
            && target.is_none_or(super::common::standard_zone)
        {
            let (packed, unit, zone) = finish(py, rows, requested, target, entry, &policy)?;
            return Ok((broadcast_tick(py, &packed, count)?, unit, zone));
        }
        policy.check_len(count)?;
        rows.reserve(count.saturating_sub(1))?;
        rows.values.resize(count, rows.values[0]);
        rows.sources.resize(count, rows.sources[0]);
    } else {
        if size.is_some() {
            return Err(crate::error_context::value_error(
                "omit size for a collection",
            ));
        }
        if data.is_exact_instance_of::<PyList>() || data.is_exact_instance_of::<PyTuple>() {
            rows.reserve(data.len()?)?;
        }
        if kind == DateKind::Iso
            && let Some(source) = super::prepare::string_series(data)?
        {
            let mut scratch = Vec::new();
            super::prepare::read_dtstr(py, &source, &mut rows, entry, |text| {
                let view = rstimes_core::parser::text_utf8::Utf8View::new(
                    text,
                    &mut scratch,
                    crate::parser::text::UNICODE,
                );
                crate::parser::iso_factory::read(&view)
            })?;
            return finish(py, rows, requested, target, entry, &policy);
        }
        for (i, item) in data
            .try_iter()
            .map_err(crate::error_context::external)?
            .enumerate()
        {
            let item = item
                .map_err(crate::error_context::external)
                .map_err(|e| crate::error_context::item(py, e, entry, parameter, i, None, true))?;
            if let Some((parsed, instant)) =
                role(&item, kind, replace, &mut rows, None).map_err(|e| {
                    crate::error_context::item(py, e, entry, parameter, i, Some(&item), false)
                })?
            {
                rows.push(py, parsed, instant)?;
            } else {
                rows.missing()?;
            }
        }
    }
    finish(py, rows, requested, target, entry, &policy)
}

pub(super) fn numpy_code(source: &str) -> PyResult<i32> {
    crate::numpy_scalar::unit_code(source).ok_or_else(|| {
        crate::error_context::value_error(
            "unsupported NumPy datetime unit; use years through nanoseconds",
        )
    })
}

#[pyfunction]
#[expect(clippy::too_many_arguments, reason = "Native temporal column metadata")]
#[pyo3(signature=(data,policy,kind,source,multiplier=1,unit=None,source_zone=None,target=None,entry="Pddt",mask=None))]
fn _pddt_date_buffer<'py>(
    py: Python<'py>,
    data: super::buffer::InputBytes<'py>,
    policy: PyRef<'_, super::zones::Policies>,
    kind: &str,
    source: &str,
    multiplier: i32,
    unit: Option<&str>,
    source_zone: Option<&Bound<'py, PyAny>>,
    target: Option<&Bound<'py, PyAny>>,
    entry: &str,
    mask: Option<&[u8]>,
) -> PyResult<(Bound<'py, PyBytes>, &'static str, Py<PyAny>)> {
    let data = data.as_slice()?;
    if !data.len().is_multiple_of(8) || multiplier < 1 {
        return Err(crate::error_context::runtime(
            "invalid native date metadata",
        ));
    }
    let code = numpy_code(source)?;
    let mut rows = Rows::new(super::prepare::scalar_unit(code)?);
    rows.reserve(data.len() / 8)?;
    let validity = super::validity::TemporalValidity::new(mask, data.len() / 8)?;
    let requested = unit.map(crate::epoch::parse_unit).transpose()?;
    let source_zone = source_zone.filter(|t| !t.is_none());
    let fixed = if let Some(zone) = source_zone {
        super::common::fixed_offset(py, &Zone::Object(zone.clone().unbind()))?
    } else {
        Some(0)
    };
    let replace = target.is_some_and(|t| !t.is_none());
    for (i, bytes) in data.as_chunks::<8>().0.iter().enumerate() {
        let raw: [u8; 8] = *bytes;
        let ticks = i64::from_ne_bytes(raw);
        if validity.missing(i, ticks) {
            rows.missing()?;
            continue;
        }
        let row = (|| -> PyResult<(Parsed, bool)> {
            let mut parsed = epoch::native_datetime_ticks(ticks, code, multiplier)?;
            let mut instant = false;
            if let Some(zone) = source_zone {
                if kind == "date" || replace {
                    parsed.nanos = super::zones::utc_wall(parsed.nanos, zone, fixed)?;
                } else {
                    parsed.zone = Zone::Object(zone.clone().unbind());
                    instant = true;
                }
            }
            if kind == "date" {
                parsed.nanos = parsed.nanos.div_euclid(NS_DAY) * NS_DAY;
                parsed.zone = Zone::Naive;
                instant = false;
            }
            Ok((parsed, instant))
        })()
        .map_err(|e| crate::error_context::location(py, e, entry, &format!("data[{i}]")))?;
        rows.push(py, row.0, row.1)?;
    }
    let output = if kind == "datetime" && !replace {
        source_zone
    } else {
        target
    };
    finish(py, rows, requested, output, entry, &policy)
}

/// An adapter may return an opaque integer column, or the native i64
/// ndarray for immediate capture. Never adapt the next role before this one.
fn calendar_field<'py>(
    data: &Bound<'py, PyAny>,
    adapter: &Bound<'py, PyAny>,
    entry: &str,
    parameter: &str,
) -> PyResult<(Bound<'py, Integers>, Py<PyAny>)> {
    let py = data.py();
    if data.is_exact_instance_of::<pyo3::types::PyInt>() {
        let value = crate::numeric::index_i64(data)
            .map_err(|error| crate::error_context::argument(py, error, entry, parameter, data))?;
        return Ok((
            Bound::new(py, Integers(Column::Scalar(Some(value))))?,
            py.None(),
        ));
    }
    if data.is_exact_instance_of::<PyList>() || data.is_exact_instance_of::<PyTuple>() {
        let mut values = super::common::vector(data.len()?)?;
        // Use the live iterator. An item's index protocol can mutate the list.
        for (row, item) in data
            .try_iter()
            .map_err(crate::error_context::external)?
            .enumerate()
        {
            let item = item.map_err(crate::error_context::external)?;
            let read = || {
                if super::arguments::date_missing(&item)? {
                    Ok(None)
                } else {
                    crate::numeric::index_i64(&item).map(Some)
                }
            };
            super::common::reserve_next(&mut values)?;
            values.push(read().map_err(|error| {
                crate::error_context::item(py, error, entry, parameter, row, Some(&item), false)
            })?);
        }
        return Ok((Bound::new(py, Integers(Column::Values(values)))?, py.None()));
    }
    let (column, name): (Bound<'py, PyAny>, Py<PyAny>) =
        adapter.call1((data, entry, parameter))?.extract()?;
    if let Ok(prepared) = column.cast::<Integers>() {
        return Ok((prepared.clone(), name));
    }
    let snapshot = super::buffer::snapshot_ticks(&column)?;
    let bytes = snapshot.as_slice()?;
    if !bytes.len().is_multiple_of(8) {
        return Err(crate::error_context::value_error(
            "invalid calendar tick buffer",
        ));
    }
    let mut values = super::common::vector(bytes.len() / 8)?;
    values.extend(
        bytes
            .as_chunks::<8>()
            .0
            .iter()
            .map(|tick| Some(i64::from_ne_bytes(*tick))),
    );
    Ok((Bound::new(py, Integers(Column::Values(values)))?, name))
}

type CalendarOutput<'py> = (Bound<'py, PyBytes>, &'static str, Py<PyAny>, Py<PyAny>);

#[pyfunction]
#[expect(
    clippy::too_many_arguments,
    reason = "Calendar roles with lazy outer adapter and prepared output options"
)]
#[pyo3(signature=(components, adapter, policy, kind, size, unit, target, entry))]
fn _pddt_calendar_inputs<'py>(
    components: &Bound<'py, PyTuple>,
    adapter: &Bound<'py, PyAny>,
    policy: PyRef<'_, super::zones::Policies>,
    kind: &str,
    size: Option<usize>,
    unit: Option<&str>,
    target: Option<&Bound<'py, PyAny>>,
    entry: &str,
) -> PyResult<CalendarOutput<'py>> {
    let py = components.py();
    let roles: &[&str] = match kind {
        "ordinal" => &["ordinal"],
        "doy" => &["year", "doy"],
        "iso" => &["year", "week", "weekday"],
        _ => {
            return Err(crate::error_context::value_error(
                "unknown calendar factory",
            ));
        }
    };
    if components.len() != roles.len() {
        return Err(crate::error_context::value_error(
            "invalid calendar component count",
        ));
    }
    let mut columns = super::common::vector(roles.len())?;
    let mut name = py.None();
    for (data, role) in components.iter().zip(roles) {
        let (column, candidate) = calendar_field(&data, adapter, entry, role)?;
        if name.is_none(py) {
            name = candidate;
        }
        columns.push(column);
    }
    let (packed, unit, zone) = _pddt_calendar(
        py,
        columns[0].get(),
        policy,
        kind,
        columns.get(1).map(Bound::get),
        columns.get(2).map(Bound::get),
        size,
        unit,
        target,
        entry,
    )?;
    Ok((packed, unit, zone, name))
}

#[expect(
    clippy::too_many_arguments,
    reason = "Prepared calendar component columns"
)]
fn _pddt_calendar<'py>(
    py: Python<'py>,
    first: &Integers,
    policy: PyRef<'_, super::zones::Policies>,
    kind: &str,
    second: Option<&Integers>,
    third: Option<&Integers>,
    size: Option<usize>,
    unit: Option<&str>,
    target: Option<&Bound<'py, PyAny>>,
    entry: &str,
) -> PyResult<(Bound<'py, PyBytes>, &'static str, Py<PyAny>)> {
    let length = super::arguments::length(
        [
            first.0.len(),
            second.and_then(|c| c.0.len()),
            third.and_then(|c| c.0.len()),
        ],
        size,
    )?;
    let scalar = first.0.len().is_none()
        && second.is_none_or(|c| c.0.len().is_none())
        && third.is_none_or(|c| c.0.len().is_none());
    let repeat = length > 1
        && scalar
        && target.is_none_or(super::common::standard_zone)
        && policy.is_scalar();
    let mut rows = Rows::new(Unit::Microsecond);
    Rows::check_capacity(length)?;
    // Resolve one scalar before reporting a mask mismatch, without
    // allocating the entire requested column on the failure path.
    let mask = if scalar {
        policy.check_len(length)
    } else {
        Ok(())
    };
    let count = if repeat || mask.is_err() {
        length.min(1)
    } else {
        length
    };
    rows.reserve(count)?;
    let requested = unit.map(crate::epoch::parse_unit).transpose()?;
    for (component, label) in [
        (second, if kind == "doy" { "doy" } else { "ISO week" }),
        (third, "ISO weekday"),
    ] {
        if let Some(component) = component {
            let values = match &component.0 {
                Column::Scalar(v) => std::slice::from_ref(v),
                Column::Values(v) => v.as_slice(),
            };
            if values.iter().flatten().any(|v| *v < 1) {
                return Err(crate::error_context::location(
                    py,
                    crate::error_context::value_error(format!("{label} must be at least 1")),
                    entry,
                    label,
                ));
            }
        }
    }
    for i in 0..count {
        let Some(a) = first.0.get(i) else {
            rows.missing()?;
            continue;
        };
        let b = second.map_or(Some(1), |c| c.0.get(i));
        let c = third.map_or(Some(1), |c| c.0.get(i));
        let (Some(b), Some(c)) = (b, c) else {
            rows.missing()?;
            continue;
        };
        let ordinal = match kind {
            "ordinal" => Ok(a),
            "doy" => {
                crate::calendar::year_day_ordinal(a, b).map_err(crate::error_context::overflow)
            }
            "iso" => crate::calendar::iso_ordinal(a, b, c).map_err(crate::error_context::overflow),
            _ => Err(crate::error_context::runtime("unknown calendar factory")),
        }
        .map_err(|e| crate::error_context::location(py, e, entry, &format!("data[{i}]")))?;
        rows.push(
            py,
            Parsed {
                nanos: (i128::from(ordinal) - 719_163) * NS_DAY,
                unit: Unit::Microsecond,
                zone: Zone::Naive,
            },
            false,
        )?;
    }
    mask?;
    let (packed, unit, zone) = finish(py, rows, requested, target, entry, &policy)?;
    let packed = if repeat {
        broadcast_tick(py, &packed, length)?
    } else {
        packed
    };
    Ok((packed, unit, zone))
}

pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(_pddt_date_objects, module)?)?;
    module.add_function(wrap_pyfunction!(_pddt_date_buffer, module)?)?;
    module.add_function(wrap_pyfunction!(_pddt_calendar_inputs, module)?)
}
