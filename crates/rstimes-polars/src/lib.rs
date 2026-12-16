//! Python-independent rsTimes Polars schema and typed Series kernels.
#![forbid(unsafe_code)]
#![deny(missing_docs)]

use rstimes_core::format::{localization, strftime_plan, temporal_output};
use rstimes_core::opcodes;
use rstimes_core::temporal_operand::TemporalOperand;
use rstimes_core::zone::{local_infer, temporal_zone};
use rstimes_core::{
    batch_shape, boundary_count, calendar_query, civil, date_transform, epoch, period, precision,
    serde_values,
};
mod parser {
    pub(super) use rstimes_core::parser::{
        fields, iso_factory, native, rules as config, text_utf8 as text,
    };
}

/// Exact Delta, elapsed-duration and date arithmetic over native buffers.
pub mod arithmetic;
/// Scalar/positional integer calendar factories with a single native exit.
pub mod calendar;
/// Native date/clock pieces, exact positional shape, and one final composition.
pub mod combine;
/// Dedicated date sources preserve local fields independently of final capacity.
pub mod dates;
/// Boundary difference reads exact target coordinates and emits one Int64 column.
pub mod difference;
/// Native current-time and numerical factories; one final date column only.
pub mod factory;
/// Shared final column assembly: local fields and known instants stay distinct.
pub mod finish;
/// Native rendering of prepared strftime programs.
pub mod format;
/// Typed input conversion, resolution changes and physical tick access.
pub mod input;
/// Strict ISO text shares the scalar grammar and native final assembly.
pub mod iso;
/// Prepared field roles and native local-calendar column transforms.
pub mod operations;
/// Native numeric/date/time/name/ISO outputs, independent of Python row objects.
pub mod output;
/// Calendar boundaries and grid/Snap/fraction operations on native columns.
pub mod periods;
/// Direct calendar/condition results and typed tables, without date objects.
pub mod queries;
/// Native String parsing and format adapters share grammar and final assembly.
pub mod text;
/// One native timezone operation over a complete logical column or group.
pub mod timezone;
/// Plugin payload and companion-column codecs.
pub mod wire;
/// Once-prepared host policies and their Python-free native execution values.
pub mod zones;
