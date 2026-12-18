//! Internal, host-independent rsTimes temporal algorithms.
#![forbid(unsafe_code)]
#![deny(missing_docs)]

/// Scalar operands and positional length checks for columns.
pub mod batch_shape;
/// Boundary-count plans and exact integer differences.
pub mod boundary_count;
/// Checked Gregorian arithmetic for Delta replacements and increments.
pub mod calendar;
/// Calendar facts and predicates for scalar and column queries.
pub mod calendar_query;
/// Exact civil arithmetic shared by scalar and column adapters.
pub mod civil;
/// Field merging and local calendar transformations.
pub mod date_transform;
/// Calendar-relative and fixed-duration delta arithmetic.
pub mod delta;
/// Nanosecond coordinates and NumPy tick decoding.
pub mod epoch;
/// Errors returned by host-independent algorithms.
pub mod error;
/// Locale lookup, strftime planning and temporal rendering.
pub mod format;
/// Stable selectors for temporal operations.
pub mod opcodes;
/// Parsing grammar, vocabulary and native input readers.
pub mod parser;
/// Calendar periods, grid alignment and Snap calculations.
pub mod period;
/// Integer precision rules for scalar and column outputs.
pub mod precision;
/// Calendar frequency arithmetic for date ranges.
pub mod range_calendar;
/// Date-range generation with container-specific localization and limits supplied by callers.
pub mod range_generate;
/// Compact native values for Polars plugin arguments.
pub mod serde_values;
pub mod temporal_operand;
/// Timezone rules, wall-clock operations and local time inference.
pub mod zone;
