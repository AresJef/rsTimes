//! One native timezone operation over a complete logical column or group.
use super::finish::PythonFailure;
use super::zones::{Context, PolicyContext};
use pyo3::prelude::*;
use pyo3_polars::PySeries;
use rstimes_polars::timezone::*;

#[pyfunction]
#[pyo3(signature=(source,target_type,operation,target,base,policy,naive))]
fn _pldt_timezone<'py>(
    source: PySeries,
    target_type: &Bound<'py, PyAny>,
    operation: &str,
    target: Option<PyRef<'_, Context>>,
    base: Option<PyRef<'_, Context>>,
    policy: PyRef<'_, PolicyContext>,
    naive: bool,
) -> PyResult<Bound<'py, PyAny>> {
    let py = target_type.py();
    let operation = match operation {
        "localize" => Operation::Localize,
        "convert" => Operation::Convert,
        "switch" => Operation::Switch,
        "astimezone" => Operation::Astimezone,
        _ => {
            return Err(crate::error_context::value_error(
                "unknown timezone operation",
            ));
        }
    };
    let options = Options {
        version: rstimes_polars::wire::VERSION,
        operation,
        target: target.map(|c| c.value.snapshot()),
        base: base.map(|c| c.value.snapshot()),
        policy: policy.value.clone(),
        naive,
        mask_scalar: false,
    };
    let result = py
        .detach(|| execute(&[source.0], options))
        .map_err(|failure| failure.python(py, operation.entry()))?;
    super::export(py, &result, target_type)
}

pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(_pldt_timezone, module)?)
}
