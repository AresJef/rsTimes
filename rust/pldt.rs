//! Native Polars column adapters and official expression-plugin registration.
//!
//! Owned native rules execute without Python; real host protocols stay at the
//! explicit calling boundary. Query/date/format kernels live in small modules.
mod arithmetic;
mod calendar;
mod combine;
mod dates;
mod difference;
mod factory;
mod finish;
mod format;
mod input;
mod iso;
mod operations;
mod output;
mod periods;
#[allow(missing_docs, unsafe_op_in_unsafe_fn)] // Official plugin macro emits the C ABI.
mod plugins;
mod queries;
mod range;
mod state;
mod text;
mod timezone;
mod zones;
use polars::prelude::*;
use pyo3::prelude::*;
mod export;
pub(super) use export::export;

/// Decode native NumPy coordinates before mapping errors at the eager boundary.
fn decode_numpy_ticks(
    ticks: i64,
    code: i32,
    multiplier: i32,
) -> PyResult<rstimes_core::epoch::DecodedEpoch> {
    rstimes_core::epoch::decode_numpy_ticks(ticks, code, multiplier)
        .map_err(crate::error_context::core_error)
}

/// Adapt known native failure categories only at the eager Python boundary.
/// Plugin execution retains the engine's native error protocol instead.
pub(super) fn eager_error(error: PolarsError) -> PyErr {
    match error {
        PolarsError::SchemaMismatch(message) => {
            crate::error_context::type_error(message.to_string())
        }
        PolarsError::OutOfBounds(message) => crate::error_context::overflow(message.to_string()),
        PolarsError::ShapeMismatch(message)
        | PolarsError::InvalidOperation(message)
        | PolarsError::ComputeError(message) => {
            crate::error_context::value_error(message.to_string())
        }
        PolarsError::Python { error } => crate::error_context::external(error.0),
        PolarsError::Context { .. } | PolarsError::ExprContext { .. } => {
            eager_error(error.context_trace())
        }
        other => pyo3_polars::error::PyPolarsErr::from(other).into(),
    }
}

/// Register the eager adapter without importing or requiring Python Polars.
pub(crate) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    input::configure(module)?;
    text::configure(module)?;
    factory::configure(module)?;
    dates::configure(module)?;
    iso::configure(module)?;
    operations::configure(module)?;
    output::configure(module)?;
    format::configure(module)?;
    state::configure(module)?;
    periods::configure(module)?;
    queries::configure(module)?;
    difference::configure(module)?;
    range::configure(module)?;
    calendar::configure(module)?;
    arithmetic::configure(module)?;
    combine::configure(module)?;
    zones::configure(module)?;
    timezone::configure(module)
}

fn wire_kwargs<'py>(py: Python<'py>, value: &impl serde::Serialize) -> PyResult<Bound<'py, PyAny>> {
    let value = rstimes_polars::wire::typed(value)
        .map_err(|error| crate::error_context::runtime(error.to_string()))?;
    wire_value(py, value)
}

/// Materialize a typed SDK kwargs tree at the Python boundary.
fn wire_value(py: Python<'_>, value: serde_json::Value) -> PyResult<Bound<'_, PyAny>> {
    use pyo3::types::{PyDict, PyList};
    use serde_json::Value;
    Ok(match value {
        Value::Null => py.None().into_bound(py),
        Value::Bool(value) => value.into_pyobject(py)?.to_owned().into_any(),
        Value::Number(value) => {
            if let Some(value) = value.as_i64() {
                value.into_pyobject(py)?.into_any()
            } else if let Some(value) = value.as_u64() {
                value.into_pyobject(py)?.into_any()
            } else {
                return Err(crate::error_context::runtime(
                    "non-integer plugin wire value",
                ));
            }
        }
        Value::String(value) => value.into_pyobject(py)?.into_any(),
        Value::Array(values) => {
            let list = PyList::empty(py);
            for value in values {
                list.append(wire_value(py, value)?)?;
            }
            list.into_any()
        }
        Value::Object(values) => {
            let dict = PyDict::new(py);
            for (key, value) in values {
                dict.set_item(key, wire_value(py, value)?)?;
            }
            dict.into_any()
        }
    })
}
