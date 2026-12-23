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
    // Convert validates awareness in the shared kernel and only reads the
    // target key. Keep the prepared zone borrowed instead of copying TZif.
    let convert = matches!(operation, Operation::Convert);
    let options = Options {
        version: rstimes_polars::wire::VERSION,
        operation,
        target: target.as_ref().map(|c| &c.value),
        base: base.as_ref().map(|c| &c.value),
        policy: &policy.value,
        naive,
        mask_scalar: false,
    };
    let calculate = || prepared(&source.0, options);
    let result = if convert {
        calculate()
    } else {
        py.detach(calculate)
    }
    .map_err(|failure| failure.python(py, operation.entry()))?;
    super::export(py, &result, target_type)
}

#[pyfunction]
fn _pldt_timezone_eager<'py>(
    source: &Bound<'py, PyAny>,
    operation: &str,
    tz: &Bound<'py, PyAny>,
    base_tz: &Bound<'py, PyAny>,
    policy: PyRef<'_, PolicyContext>,
    naive: bool,
    prepare: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = source.py();
    let snapshot = super::carrier::Snapshot::capture(source)?;
    let targets = prepare.call1((source, snapshot.dtype()?, operation, tz, base_tz))?;
    let (target, base): (Option<Bound<'_, Context>>, Option<Bound<'_, Context>>) =
        targets.extract()?;
    _pldt_timezone(
        snapshot.read()?,
        super::export::public_type(py)?,
        operation,
        target.as_ref().map(Bound::borrow),
        base.as_ref().map(Bound::borrow),
        policy,
        naive,
    )
}

pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(_pldt_timezone_eager, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_timezone, module)?)
}
