//! Internal, host-independent rsTimes temporal algorithms.
#![forbid(unsafe_code)]
#![deny(missing_docs)]

pub mod batch_shape;
pub mod boundary_count;
pub mod calendar;
pub mod calendar_query;
pub mod civil;
pub mod date_transform;
pub mod delta;
pub mod epoch;
pub mod error;
pub mod format;
pub mod parser;
pub mod period;
pub mod precision;
pub mod range_calendar;
pub mod range_generate;
pub mod serde_values;
pub mod zone;
