//! Native numeric formatting and a prepared, explicit eager system adapter.
use super::finish::PythonFailure;
use crate::strftime_output::Context;
use crate::strftime_plan::Plan;
use crate::temporal_zone::Zone;
use polars::prelude::*;
use pyo3::prelude::*;

use pyo3_polars::PySeries;
use rstimes_polars::format::*;
fn format_series<'py>(
    source: PySeries,
    context: PyRef<'_, Context>,
    zone: &Bound<'py, PyAny>,
    target: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = target.py();
    let plan = &context.plan;
    let result = if plan.native() {
        py.detach(|| execute(&source.0, plan))
            .map_err(|e| e.python(py, "Pldt.strftime"))?
    } else {
        host(py, &source.0, plan, zone)?
    };
    super::export(py, &result, target)
}
fn host(py: Python<'_>, source: &Series, plan: &Plan, zone: &Bound<'_, PyAny>) -> PyResult<Series> {
    meta(&Field::new(source.name().clone(), source.dtype().clone()))
        .map_err(|e| e.python(py, "Pldt.strftime"))?;
    let (quantum, digits, key) = match source.dtype() {
        DataType::Datetime(unit, key) => (
            super::input::epoch_unit(*unit).nanos(),
            if *unit == TimeUnit::Nanoseconds { 9 } else { 6 },
            key.as_ref(),
        ),
        _ => (86_400_000_000_000, 6, None),
    };
    let native = key
        .map(|key| Zone::named(key.as_str()))
        .transpose()
        .map_err(crate::error_context::value_error)?;
    let fixed = native.as_ref().map_or(Some(0), Zone::fixed_seconds);
    let mut out = StringChunkedBuilder::new(source.name().clone(), source.len());
    if source.dtype() == &DataType::Date {
        host_values(
            py,
            source
                .date()
                .map_err(super::eager_error)?
                .physical()
                .iter()
                .map(|v| v.map(|v| i128::from(v) * quantum)),
            plan,
            zone,
            fixed,
            digits,
            &mut out,
        )?;
    } else {
        host_values(
            py,
            source
                .datetime()
                .map_err(super::eager_error)?
                .physical()
                .iter()
                .map(|v| v.map(|v| i128::from(v) * quantum)),
            plan,
            zone,
            fixed,
            digits,
            &mut out,
        )?;
    }
    Ok(out.finish().into_series())
}
fn host_values<'py>(
    py: Python<'py>,
    values: impl Iterator<Item = Option<i128>>,
    plan: &Plan,
    zone: &Bound<'py, PyAny>,
    fixed: Option<i32>,
    digits: u8,
    out: &mut StringChunkedBuilder,
) -> PyResult<()> {
    for (row, value) in values.enumerate() {
        let result = (|| -> PyResult<()> {
            let Some(instant) = value else {
                out.append_null();
                return Ok(());
            };
            let carrier = if let Some(offset) = fixed {
                let wall = instant + i128::from(offset) * 1_000_000_000;
                crate::strftime_output::fixed_carrier(py, wall, zone)?
            } else {
                crate::host_zone::utc_local(instant, zone)?.0
            };
            let [y, m, d, ..] = crate::interop::datetime_parts(&carrier);
            let format = crate::strftime_output::system_format(
                py,
                plan,
                instant.rem_euclid(1_000_000_000) as u32,
                digits,
                [y, m, d],
            )?;
            let value = crate::strftime_output::standard(py)?
                .bind(py)
                .call1((&carrier, format))
                .map_err(crate::error_context::external)?;
            out.append_value(value.extract::<String>()?);
            Ok(())
        })();
        result.map_err(|e| {
            crate::error_context::location(py, e, "Pldt.strftime", &format!("data[{row}]"))
        })?;
    }
    Ok(())
}

#[pyfunction]
fn _pldt_strftime_eager<'py>(
    source: &Bound<'py, PyAny>,
    context: PyRef<'_, Context>,
    resolver: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = source.py();
    let snapshot = super::carrier::Snapshot::capture(source)?;
    let mut zone = py.None().into_bound(py);
    if !context.plan.native() {
        static DATETIME: pyo3::sync::PyOnceLock<Py<PyAny>> = pyo3::sync::PyOnceLock::new();
        let datetime = crate::python_cache::get_or_prepare(&DATETIME, py, || {
            py.import("polars.datatypes.classes")?
                .getattr("Datetime")
                .map(Bound::unbind)
        })?;
        let dtype = snapshot.dtype()?;
        if dtype.call_method0("base_type")?.is(datetime.bind(py)) {
            let key = dtype.getattr("time_zone")?;
            if !key.is_none() {
                zone = resolver.call1((key,))?;
            }
        }
    }
    format_series(
        snapshot.read()?,
        context,
        &zone,
        super::export::series_type(py)?,
    )
}

pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(_pldt_strftime_eager, module)?)
}
