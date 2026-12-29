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

const _: () = assert!(core::mem::size_of::<TemporalOperand>() == 48);

impl TemporalOperand {
    /// Shared operand opcode, preserving the original role of a missing value.
    pub const fn kind(&self) -> u8 {
        use crate::opcodes as op;
        match self {
            Self::Delta(_) => op::OPERAND_DELTA,
            Self::Span(_) => op::OPERAND_SPAN,
            Self::Date(_, _) => op::OPERAND_DATE,
            Self::Missing(kind) => *kind,
        }
    }
}
