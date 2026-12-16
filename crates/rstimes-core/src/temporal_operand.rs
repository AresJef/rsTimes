//! Native operands shared by temporal column adapters.
use crate::delta::value::DeltaValue;

/// Exact temporal operand after host protocol extraction.
#[derive(Clone, Copy)]
pub enum TemporalOperand {
    /// Canonical calendar delta.
    Delta(DeltaValue),
    /// Fixed duration in nanoseconds.
    Span(i128),
    /// Epoch nanoseconds and awareness.
    Date(i128, bool),
    /// Missing value with its operand role.
    Missing(u8),
}
