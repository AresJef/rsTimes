//! Scalar/positional integer calendar factories with a single native exit.
use super::finish::PythonFailure;
use super::input::factory_unit as selected;
use super::zones::{Context, PolicyContext};
use polars::prelude::*;
use pyo3::prelude::*;
use pyo3_polars::PySeries;
use rstimes_polars::calendar::*;
#[pyclass(frozen, skip_from_py_object, name = "_PldtInteger")]
struct Integer(Component);

#[pyfunction]
#[expect(
    clippy::too_many_arguments,
    reason = "Prepared integer components and final date schema"
)]
#[pyo3(signature=(sources,name,target,kind,unit,tz,policy,size=None))]
fn _pldt_calendar<'py>(
    sources: Vec<Py<Integer>>,
    #[pyo3(from_py_with = super::input::column_name)] name: &str,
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
        .iter()
        .map(|source| &source.get().0)
        .collect::<Vec<_>>();
    let unit = selected(unit).map_err(|error| error.python(py, operation.entry()))?;
    let zone = tz.as_ref().map(|zone| &zone.value);
    let policy = &policy.value;
    let result = py
        .detach(|| prepared(&inputs, name.into(), size, operation, unit, zone, policy))
        .map_err(|(error, parameter)| error.python_parameter(py, operation.entry(), parameter))?;
    super::export(py, &result, target)
}
#[pyfunction]
#[pyo3(signature=(data,column,entry,parameter,eager,float_column=false))]
fn _pldt_integer_objects<'py>(
    data: &Bound<'py, PyAny>,
    column: bool,
    entry: &str,
    parameter: &str,
    eager: bool,
    float_column: bool,
) -> PyResult<(Bound<'py, PyAny>, bool)> {
    let py = data.py();
    let integer = |value: &Bound<'_, PyAny>| -> PyResult<Option<i64>> {
        if float_column {
            return crate::date_input::floating_missing(value);
        }
        if crate::date_input::date_missing(value)? {
            Ok(None)
        } else {
            crate::numeric::index_i64(value).map(Some)
        }
    };
    let scalar = !column && crate::numeric_epoch::scalar(data)?;
    if scalar {
        let value = integer(data)
            .map_err(|error| crate::error_context::argument(py, error, entry, parameter, data))?;
        let output = if eager {
            Bound::new(py, Integer(Component::Scalar(value)))?.into_any()
        } else {
            value.into_pyobject(py)?.into_any()
        };
        return Ok((output, true));
    }
    let mut values = Vec::new();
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
        super::finish::reserve_item(&mut values)?;
        values.push(integer(&item).map_err(|error| {
            crate::error_context::item(py, error, entry, parameter, row, Some(&item), false)
        })?);
    }
    Ok((export_integer(py, Component::Values(values), eager)?, false))
}

fn export_integer(py: Python<'_>, column: Component, eager: bool) -> PyResult<Bound<'_, PyAny>> {
    if eager {
        return Ok(Bound::new(py, Integer(column))?.into_any());
    }
    if let Component::Null(len) = column {
        return PySeries(Series::full_null(PlSmallStr::EMPTY, len, &DataType::Null))
            .into_pyobject(py)
            .map(Bound::into_any);
    }
    let Component::Values(values) = column else {
        return Err(crate::error_context::runtime("expected integer column"));
    };
    PySeries(Series::new(PlSmallStr::EMPTY, values))
        .into_pyobject(py)
        .map(Bound::into_any)
}

#[pyfunction]
fn _pldt_integer_column<'py>(
    py: Python<'py>,
    source: PySeries,
    entry: &str,
    parameter: &str,
    eager: bool,
) -> PyResult<Bound<'py, PyAny>> {
    let column = values(&source.0, false)
        .map_err(|error| error.python_parameter(py, entry, Some(parameter)))?;
    export_integer(py, column, eager)
}
pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_class::<Integer>()?;
    module.add_function(wrap_pyfunction!(_pldt_calendar, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_integer_column, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_integer_objects, module)?)
}
