//! Dedicated date sources preserve local fields independently of final capacity.
use super::finish::PythonFailure;
use rstimes_polars::dates::*;
const NS_DAY: i128 = 86_400_000_000_000;
use super::finish::{Failure, Rows};
use super::zones::{Context, PolicyContext, prepare_host_zone};
use crate::date_input::{self, DateSource};
use crate::epoch::{Unit, Zone as ParsedZone};
use pyo3::prelude::*;
use pyo3_polars::PySeries;
#[pyfunction]
#[pyo3(signature=(source,target,kind,unit,tz,policy))]
fn _pldt_date_column<'py>(
    source: PySeries,
    target: &Bound<'py, PyAny>,
    kind: &str,
    unit: Option<&str>,
    tz: Option<PyRef<'_, Context>>,
    policy: PyRef<'_, PolicyContext>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = target.py();
    let operation = if kind == "date" {
        Operation::Date
    } else {
        Operation::Datetime
    };
    let requested = super::input::selected(unit)?;
    let zone = tz.as_ref().map(|zone| &zone.value);
    let policy = &policy.value;
    let result = py
        .detach(|| column(&source.0, operation, requested, zone, policy))
        .map_err(|error| error.python(py, operation.entry()))?;
    super::export(py, &result, target)
}
#[pyfunction]
#[expect(
    clippy::too_many_arguments,
    reason = "Real source role/scalar shape and final date target"
)]
#[pyo3(signature=(data,target,kind,unit,tz,policy,size=None,name="",column=false))]
fn _pldt_date_objects<'py>(
    py: Python<'py>,
    data: &Bound<'py, PyAny>,
    target: &Bound<'py, PyAny>,
    kind: &str,
    unit: Option<&str>,
    tz: Option<PyRef<'_, Context>>,
    policy: PyRef<'_, PolicyContext>,
    size: Option<usize>,
    #[pyo3(from_py_with = super::input::column_name)] name: &str,
    column: bool,
) -> PyResult<Bound<'py, PyAny>> {
    let requested = super::input::selected(unit)?;
    let (role, entry) = match kind {
        "date" => (DateSource::Date, "Pldt.fromdate"),
        "datetime" => (DateSource::Datetime, "Pldt.fromdatetime"),
        "numpy" => (DateSource::Numpy, "Pldt.fromdatetime64"),
        _ => return Err(crate::error_context::runtime("unknown date source role")),
    };
    let mut rows = Rows::new(Unit::Second);
    let mut read = |value: &Bound<'py, PyAny>| -> PyResult<()> {
        rows.ensure_one().map_err(|error| error.python(py, entry))?;
        if matches!(role, DateSource::Numpy)
            && let Some((ticks, code, multiplier)) = crate::numpy_scalar::datetime_ticks(value)?
        {
            let unit = date_input::scalar_unit(code)?.max(Unit::Millisecond);
            rows.include_unit(unit);
            if ticks == i64::MIN {
                rows.missing();
                return Ok(());
            }
            let parsed = super::decode_numpy_ticks(ticks, code, multiplier)?;
            rows.push(parsed.nanos, 0, false, unit);
            return Ok(());
        }
        let Some((parsed, instant)) = date_input::named_date(value, role, tz.is_some())? else {
            rows.missing();
            return Ok(());
        };
        let zone = match parsed.zone {
            ParsedZone::Naive => 0,
            ParsedZone::Offset(value) => rows
                .offset(value)
                .map_err(|error| error.python(py, entry))?,
            ParsedZone::Object(value) => rows
                .zone(prepare_host_zone(value.bind(py))?)
                .map_err(|error| error.python(py, entry))?,
        };
        rows.push(parsed.nanos, zone, instant, parsed.unit);
        Ok(())
    };
    if !column && crate::numeric_epoch::scalar(data)? {
        let count = size.ok_or_else(|| {
            crate::error_context::value_error("a scalar date factory input requires size")
        })?;
        read(data)
            .map_err(|error| crate::error_context::argument(py, error, entry, "data", data))?;
        rows.repeat(count)
            .map_err(|error| error.python(py, entry))?;
    } else {
        if size.is_some() {
            return Err(crate::error_context::value_error(
                "omit size for a collection",
            ));
        }
        for (row, value) in data
            .try_iter()
            .map_err(crate::error_context::external)?
            .enumerate()
        {
            let value = value
                .map_err(crate::error_context::external)
                .map_err(|error| {
                    crate::error_context::item(py, error, entry, "data", row, None, true)
                })?;
            read(&value).map_err(|error| {
                crate::error_context::item(py, error, entry, "data", row, Some(&value), false)
            })?;
        }
    }
    let result = rows
        .finish(
            name.into(),
            requested,
            tz.as_ref().map(|zone| &zone.value),
            &policy.value,
            false,
        )
        .map_err(|error| error.python(py, entry))?;
    super::export(py, &result, target)
}
pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(_pldt_date_column, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_date_buffer, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_date_objects, module)?)
}

/// A pandas datetime buffer is an instant/sentinel source, not a Polars dtype.
/// Transform local fields in i128 before choosing the final output capacity.
#[pyfunction]
#[expect(
    clippy::too_many_arguments,
    reason = "Native source unit/zone and one final date role"
)]
#[pyo3(signature=(source,target,kind,code,source_zone,offset_us,unit,tz,policy))]
fn _pldt_date_buffer<'py>(
    source: PySeries,
    target: &Bound<'py, PyAny>,
    kind: &str,
    code: i32,
    source_zone: Option<PyRef<'_, Context>>,
    offset_us: Option<i64>,
    unit: Option<&str>,
    tz: Option<PyRef<'_, Context>>,
    policy: PyRef<'_, PolicyContext>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = target.py();
    let date = kind == "date";
    let entry = if date {
        "Pldt.fromdate"
    } else {
        "Pldt.fromdatetime"
    };
    let original = date_input::scalar_unit(code)?;
    let mut rows = Rows::new(original);
    rows.reserve(source.0.len())
        .map_err(|error| error.python(py, entry))?;
    let retain = !date && tz.is_none();
    let source_index = if retain {
        if let Some(zone) = source_zone.as_ref() {
            rows.zone(zone.value.clone())
                .map_err(|error| error.python(py, entry))?
        } else if let Some(offset) = offset_us {
            rows.offset(offset)
                .map_err(|error| error.python(py, entry))?
        } else {
            0
        }
    } else {
        0
    };
    rows.inherit_zone(source_index);
    for (row, value) in source
        .0
        .i64()
        .map_err(|error| crate::error_context::type_error(error.to_string()))?
        .iter()
        .enumerate()
    {
        let Some(value) = value.filter(|value| *value != i64::MIN) else {
            rows.missing();
            continue;
        };
        let mut ns = i128::from(value) * original.nanos();
        if !retain {
            ns = if let Some(zone) = source_zone.as_ref() {
                zone.value
                    .wall(ns)
                    .map_err(|error| Failure::from(error).at(row).python(py, entry))?
            } else {
                ns + i128::from(offset_us.unwrap_or(0)) * 1000
            };
            if date {
                ns = ns.div_euclid(NS_DAY) * NS_DAY;
            }
        }
        rows.push(
            ns,
            source_index,
            retain && (source_zone.is_some() || offset_us.is_some()),
            original,
        );
    }
    let result = rows
        .finish(
            source.0.name().clone(),
            super::input::selected(unit)?,
            tz.as_ref().map(|zone| &zone.value),
            &policy.value,
            false,
        )
        .map_err(|error| error.python(py, entry))?;
    super::export(py, &result, target)
}
