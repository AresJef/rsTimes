//! One native timezone operation over a complete logical column or group.
use super::finish::PythonFailure;
use super::zones::{Context, PolicyContext};
use crate::temporal_zone::{Zone, ZoneData};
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
    // Convert validates awareness in the shared kernel and only reads the
    // target key. Keep the prepared zone borrowed instead of copying TZif.
    let convert = matches!(operation, Operation::Convert);
    let snapshot = |zone: &Zone| {
        if convert {
            ZoneData {
                key: zone.key().to_owned(),
                data: Vec::new(),
                fixed_seconds: zone.fixed_seconds(),
            }
        } else {
            zone.snapshot()
        }
    };
    let options = Options {
        version: rstimes_polars::wire::VERSION,
        operation,
        target: target.map(|c| snapshot(&c.value)),
        base: base.map(|c| snapshot(&c.value)),
        policy: policy.value.clone(),
        naive,
        mask_scalar: false,
    };
    let calculate = || execute(&[source.0], options);
    let result = if convert {
        calculate()
    } else {
        py.detach(calculate)
    }
    .map_err(|failure| failure.python(py, operation.entry()))?;
    super::export(py, &result, target_type)
}

pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(_pldt_timezone, module)?)
}
