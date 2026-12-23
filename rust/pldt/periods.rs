//! Calendar boundaries and grid/Snap/fraction operations on native columns.
use super::finish::PythonFailure;
use crate::opcodes as op;
use crate::period::Period;
use pyo3::prelude::*;
use pyo3_polars::PySeries;
use rstimes_polars::periods::*;
#[pyclass(frozen, skip_from_py_object, name = "_PldtPeriodContext")]
struct Context {
    spec: Spec,
}
#[pymethods]
impl Context {
    fn plugin_data<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, pyo3::types::PyDict>> {
        crate::py_serde::to_dict(py, &self.spec)
    }
}
#[pyfunction]
#[pyo3(signature=(kind,token,value,mode,query,entry))]
fn _pldt_period_prepare(
    kind: &str,
    token: Option<&Bound<'_, pyo3::types::PyString>>,
    value: i128,
    mode: u8,
    query: bool,
    entry: &str,
) -> PyResult<Context> {
    let token = token
        .map(|text| crate::error_context::argument_text(text, "unit"))
        .transpose()?;
    let operation = match kind {
        "boundary" if mode <= op::BOUNDARY_END => Operation::Boundary {
            period: Period::parse(token.unwrap_or(""), mode >= op::BOUNDARY_START)
                .map_err(crate::error_context::period_error)?,
            mode,
            query,
        },
        "snap" => Operation::Snap(
            Period::parse(token.unwrap_or(""), true).map_err(crate::error_context::period_error)?,
        ),
        "round" if value > 0 && mode <= op::ROUNDING_FLOOR => {
            Operation::Round { step: value, mode }
        }
        "fsp" if value >= 0 => Operation::Fsp(value.min(9) as i64),
        _ => {
            return Err(crate::error_context::value_error(
                "invalid period/grid or negative fractional precision",
            ));
        }
    };
    Ok(Context {
        spec: Spec {
            version: rstimes_polars::wire::VERSION,
            operation,
            entry: entry.into(),
        },
    })
}
#[pyfunction]
fn _pldt_period<'py>(
    source: PySeries,
    context: PyRef<'_, Context>,
    target: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = target.py();
    let spec = &context.spec;
    let result = py
        .detach(|| execute(&source.0, spec))
        .map_err(|e| e.python(py, &spec.entry))?;
    super::export(py, &result, target)
}

#[pyfunction]
#[pyo3(signature=(source,kind,token,value,mode,query,entry))]
fn _pldt_period_eager<'py>(
    source: &Bound<'py, PyAny>,
    kind: &str,
    token: Option<&Bound<'_, pyo3::types::PyString>>,
    value: i128,
    mode: u8,
    query: bool,
    entry: &str,
) -> PyResult<Bound<'py, PyAny>> {
    let py = source.py();
    let context = _pldt_period_prepare(kind, token, value, mode, query, entry)?;
    let input = super::carrier::Snapshot::capture(source)?.read()?;
    let result = py
        .detach(|| execute(&input.0, &context.spec))
        .map_err(|e| e.python(py, entry))?;
    if query {
        super::export(py, &result, super::export::series_type(py)?)
    } else {
        super::carrier::date_result(source, &result)
    }
}

pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(_pldt_period_eager, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_period_prepare, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_period, module)?)
}
