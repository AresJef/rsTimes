//! Scalar/positional integer calendar factories with a single native exit.
use super::finish::PythonFailure;
use super::input::factory_unit as selected;
use super::zones::{Context, PolicyContext};
use crate::batch_shape::Column;
use polars::prelude::*;
use pyo3::prelude::*;
use pyo3_polars::PySeries;
use rstimes_polars::calendar::*;
#[pyfunction]
#[expect(
    clippy::too_many_arguments,
    reason = "Prepared integer components and final date schema"
)]
#[pyo3(signature=(sources,scalars,target,kind,unit,tz,policy,size=None))]
fn _pldt_calendar<'py>(
    sources: Vec<PySeries>,
    scalars: Vec<bool>,
    target: &Bound<'py, PyAny>,
    kind: &str,
    unit: &str,
    tz: Option<PyRef<'_, Context>>,
    policy: PyRef<'_, PolicyContext>,
    size: Option<usize>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = target.py();
    let operation = match kind {
        "ordinal" => Operation::Ordinal,
        "doy" => Operation::Doy,
        "iso" => Operation::Iso,
        _ => return Err(crate::error_context::runtime("unknown calendar operation")),
    };
    let inputs = sources
        .into_iter()
        .map(|source| source.0)
        .collect::<Vec<_>>();
    let unit = selected(unit).map_err(|error| error.python(py, operation.entry()))?;
    let zone = tz.as_ref().map(|zone| &zone.value);
    let policy = &policy.value;
    let result = py
        .detach(|| calculate(&inputs, &scalars, size, operation, unit, zone, policy))
        .map_err(|(error, parameter)| error.python_parameter(py, operation.entry(), parameter))?;
    super::export(py, &result, target)
}
#[pyfunction]
#[pyo3(signature=(data,column,entry,parameter))]
fn _pldt_integer_objects(
    data: &Bound<'_, PyAny>,
    column: bool,
    entry: &str,
    parameter: &str,
) -> PyResult<(PySeries, bool)> {
    let py = data.py();
    let integer = |value: &Bound<'_, PyAny>| -> PyResult<Option<i64>> {
        if crate::date_input::date_missing(value)? {
            Ok(None)
        } else {
            crate::numeric::index_i64(value).map(Some)
        }
    };
    let scalar = !column && crate::numeric_epoch::scalar(data)?;
    let mut values = Vec::new();
    if scalar {
        values.push(
            integer(data).map_err(|error| {
                crate::error_context::argument(py, error, entry, parameter, data)
            })?,
        );
    } else {
        for (row, item) in data
            .try_iter()
            .map_err(crate::error_context::external)?
            .enumerate()
        {
            let item = item
                .map_err(crate::error_context::external)
                .map_err(|error| {
                    crate::error_context::item(py, error, entry, parameter, row, None, true)
                })?;
            values.push(integer(&item).map_err(|error| {
                crate::error_context::item(py, error, entry, parameter, row, Some(&item), false)
            })?);
        }
    }
    Ok((
        PySeries(
            Int64Chunked::from_iter_options(parameter.into(), values.into_iter()).into_series(),
        ),
        scalar,
    ))
}
#[pyfunction]
fn _pldt_integer_column(
    py: Python<'_>,
    source: PySeries,
    entry: &str,
    parameter: &str,
) -> PyResult<PySeries> {
    if source.0.dtype() == &DataType::Int64 {
        let integers = source.0.i64().map_err(super::eager_error)?;
        // Copy directly into owned Arrow data. A cloned Series alone can
        // still share a writable external buffer with a later argument.
        let snapshot = Int64Chunked::from_iter_options(integers.name().clone(), integers.iter());
        return Ok(PySeries(snapshot.into_series()));
    }
    let values = values(&source.0, false)
        .map_err(|error| error.python_parameter(py, entry, Some(parameter)))?;
    let Column::Values(values) = values else {
        return Err(crate::error_context::runtime("expected integer column"));
    };
    Ok(PySeries(
        Int64Chunked::from_iter_options(source.0.name().clone(), values.into_iter()).into_series(),
    ))
}
pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(_pldt_calendar, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_integer_column, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_integer_objects, module)?)
}
