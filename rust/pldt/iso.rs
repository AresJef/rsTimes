//! Strict ISO text shares the scalar grammar and native final assembly.
use super::finish::PythonFailure;
use super::finish::Rows;
use super::zones::{Context, PolicyContext};
use crate::epoch::Unit;
use crate::parser::text::TextView;
use pyo3::prelude::*;
use pyo3::types::PyString;
use pyo3_polars::PySeries;
use rstimes_polars::iso::*;
#[pyfunction]
#[pyo3(signature=(source,target,unit,tz,policy,series_receiver=false))]
fn _pldt_iso_column<'py>(
    source: PySeries,
    target: &Bound<'py, PyAny>,
    unit: Option<&str>,
    tz: Option<PyRef<'_, Context>>,
    policy: PyRef<'_, PolicyContext>,
    series_receiver: bool,
) -> PyResult<Bound<'py, PyAny>> {
    let py = target.py();
    let requested = super::input::selected(unit)?;
    let zone = tz.as_ref().map(|zone| &zone.value);
    let policy = &policy.value;
    let result = py
        .detach(|| {
            column(
                &source.0,
                requested,
                zone,
                policy,
                false,
                crate::parser::text::UNICODE,
            )
        })
        .map_err(|error| {
            error.python_parameter(
                py,
                "Pldt.fromisoformat",
                (!series_receiver).then_some("dtstr"),
            )
        })?;
    super::export(py, &result, target)
}
#[pyfunction]
#[expect(
    clippy::too_many_arguments,
    reason = "Once-read ISO scalar/column role and final output schema"
)]
#[pyo3(signature=(data,target,unit,tz,policy,size,name,column))]
fn _pldt_iso_objects<'py>(
    data: &Bound<'py, PyAny>,
    target: &Bound<'py, PyAny>,
    unit: Option<&str>,
    tz: Option<PyRef<'_, Context>>,
    policy: PyRef<'_, PolicyContext>,
    size: Option<usize>,
    name: &Bound<'py, PyAny>,
    column: bool,
) -> PyResult<Bound<'py, PyAny>> {
    let py = data.py();
    let entry = "Pldt.fromisoformat";
    let mut rows = Rows::new(Unit::Second);
    let zone = tz.as_ref().map(|zone| &zone.value);
    let scalar = !column && crate::numeric_epoch::scalar(data)?;
    if !scalar {
        if size.is_some() {
            return Err(crate::error_context::value_error(
                "omit size for a collection",
            ));
        }
        if let Some(len) = super::input::builtin_len(data) {
            rows.reserve(len).map_err(|error| error.python(py, entry))?;
        }
    }
    let mut read_object = |value: &Bound<'py, PyAny>| -> PyResult<()> {
        rows.ensure_one().map_err(|error| error.python(py, entry))?;
        if !value.is_instance_of::<PyString>() && crate::date_input::date_missing(value)? {
            rows.missing();
            return Ok(());
        }
        let text = value.cast::<PyString>().map_err(|_| {
            crate::error_context::type_error(
                "fromisoformat requires ISO text values, not dates or numbers",
            )
        })?;
        let view = TextView::new(text);
        if view.len() <= 3 && crate::date_input::missing_text(text) {
            rows.missing();
            return Ok(());
        }
        read(&mut rows, &view, false, zone).map_err(|error| error.python(py, entry))
    };
    if scalar {
        let count = size
            .ok_or_else(|| crate::error_context::value_error("a scalar ISO input requires size"))?;
        read_object(data)
            .map_err(|error| crate::error_context::argument(py, error, entry, "dtstr", data))?;
        rows.repeat(count)
            .map_err(|error| error.python(py, entry))?;
    } else {
        for (row, value) in data
            .try_iter()
            .map_err(crate::error_context::external)?
            .enumerate()
        {
            let value = value
                .map_err(crate::error_context::external)
                .map_err(|error| {
                    crate::error_context::item(py, error, entry, "dtstr", row, None, true)
                })?;
            read_object(&value).map_err(|error| {
                crate::error_context::item(py, error, entry, "dtstr", row, Some(&value), false)
            })?;
        }
    }
    let mut result = rows
        .finish(
            Default::default(),
            super::input::selected(unit)?,
            zone,
            &policy.value,
            false,
        )
        .map_err(|error| error.python(py, entry))?;
    super::input::rename(&mut result, name)?;
    super::export(py, &result, target)
}
pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(_pldt_iso_column, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_iso_objects, module)?)
}
