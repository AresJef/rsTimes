//! Calendar boundaries and grid/Snap/fraction operations on native columns.
use super::finish::PythonFailure;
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
    token: Option<&str>,
    value: i128,
    mode: u8,
    query: bool,
    entry: &str,
) -> PyResult<Context> {
    let operation = match kind {
        "boundary" if mode <= 3 => Operation::Boundary {
            period: Period::parse(token.unwrap_or(""), mode >= 2)
                .map_err(crate::error_context::period_error)?,
            mode,
            query,
        },
        "snap" => Operation::Snap(
            Period::parse(token.unwrap_or(""), true).map_err(crate::error_context::period_error)?,
        ),
        "round" if value > 0 && mode <= 2 => Operation::Round { step: value, mode },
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
    let run = || execute(&source.0, spec);
    let result = if source.0.len() >= super::queries::DETACH_ROWS {
        py.detach(run)
    } else {
        run()
    }
    .map_err(|e| e.python(py, &spec.entry))?;
    super::export(py, &result, target)
}
pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(_pldt_period_prepare, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_period, module)?)
}
