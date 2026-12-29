//! Native Polars column adapters and official expression-plugin registration.
//!
//! Owned native rules execute without Python; real host protocols stay at the
//! explicit calling boundary. Query/date/format kernels live in small modules.
mod arithmetic;
mod calendar;
mod carrier;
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
#[allow(
    missing_docs,
    unsafe_op_in_unsafe_fn,
    reason = "pyo3-polars generates undocumented C ABI exports with unsafe operations in their bodies"
)]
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
