//! Internal, host-independent rsTimes temporal algorithms.
#![forbid(unsafe_code)]
#![deny(missing_docs)]

macro_rules! options {
    ($kind:ident, $error:ty, $failure:expr, $($name:literal => $value:expr),+ $(,)?) => {
        impl $kind {
            /// Public spellings, also exported for creation-time checks.
            pub const SPELLINGS: &'static [&'static str] = &[$($name),+];

            /// Decode an option independently at each input boundary.
            pub fn parse(value: &str) -> Result<Self, $error> {
                match value {
                    $($name => Ok($value),)+
                    _ => Err($failure),
                }
            }
        }
    };
}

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

#[test]
fn public_closed_vocabularies_match_their_decoders() {
    use boundary_count::{Bucket, Inclusive};
    use epoch::Unit;
    use format::temporal_output::{TIMESPEC_SPELLINGS, iso_precision};
    use period::Period;
    use zone::policies::{Ambiguous, Nonexistent};
    assert_eq!(Unit::SPELLINGS, ["s", "ms", "us", "ns"]);
    assert_eq!(Unit::POLARS_SPELLINGS, ["ms", "us", "ns"]);
    for name in Unit::SPELLINGS {
        assert_eq!(Unit::parse(name).unwrap().name(), *name);
    }
    assert_eq!(
        Bucket::PYDT_SPELLINGS,
        ["Y", "Q", "M", "W", "D", "h", "m", "min", "s", "ms", "us"]
    );
    assert_eq!(
        Bucket::SPELLINGS,
        [
            "Y", "Q", "M", "W", "D", "h", "m", "min", "s", "ms", "us", "ns"
        ]
    );
    assert_eq!(Inclusive::SPELLINGS, ["one", "both", "neither"]);
    assert_eq!(
        range_generate::Inclusive::SPELLINGS,
        ["both", "left", "right", "neither"]
    );
    assert_eq!(
        TIMESPEC_SPELLINGS,
        [
            "auto",
            "hours",
            "h",
            "minutes",
            "m",
            "min",
            "seconds",
            "s",
            "milliseconds",
            "ms",
            "microseconds",
            "us",
            "nanoseconds",
            "ns"
        ]
    );
    for (name, precision) in TIMESPEC_SPELLINGS
        .iter()
        .zip([0, 1, 1, 2, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6])
    {
        assert_eq!(iso_precision(name), Some(precision));
    }
    assert_eq!(
        Period::PYDT_ROUND_SPELLINGS,
        ["D", "h", "m", "min", "s", "ms", "us", "ns"]
    );
    for name in Period::PYDT_ROUND_SPELLINGS {
        assert!(matches!(
            Period::parse(name, true),
            Ok(Period::Day | Period::Tick(_))
        ));
    }
    assert_eq!(Ambiguous::SPELLINGS, ["raise", "NaT", "infer"]);
    assert_eq!(
        Nonexistent::SPELLINGS,
        ["raise", "NaT", "shift_forward", "shift_backward"]
    );
}
