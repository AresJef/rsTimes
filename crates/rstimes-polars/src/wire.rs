//! Plugin payloads shared between the host and native execution.
use rstimes_core::parser::{native, rules::NativeRulesData};
use serde::{Deserialize, Serialize};

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
/// Owned parser preparation shared by the host and the native worker.
pub struct TextData {
    /// Independent default and numeric-date preferences.
    pub options: native::Options,
    /// Whether to reject unrecognized text.
    pub strict: bool,
    /// Custom parser rules, when explicitly supplied.
    pub rules: Option<NativeRulesData>,
}

use polars::prelude::*;
/// Format a schema or execution error with the public expression namespace.
pub fn plan_error(entry: &str, detail: impl std::fmt::Display) -> PolarsError {
    let method = entry.rsplit('.').next().unwrap_or(entry);
    polars_err!(ComputeError:"Expr.pldt.{}: {}", method, detail)
}

macro_rules! plan_ensure {
    ($entry:expr, $condition:expr, $($message:tt)+) => {
        if !$condition {
            return Err(crate::wire::plan_error($entry, format_args!($($message)+)));
        }
    };
}
pub(crate) use plan_ensure;

/// Versions of the SDK kwargs shared by the native plugin entry points.
pub const VERSION: u8 = 1;

/// Pack a signed-wide date coordinate followed by its awareness bit.
pub fn pack_date(nanos: i128, aware: bool) -> [u8; 17] {
    let mut bytes = [0; 17];
    bytes[..16].copy_from_slice(&nanos.to_le_bytes());
    bytes[16] = u8::from(aware);
    bytes
}

/// Read one date record and validate its awareness bit.
pub fn unpack_date(bytes: &[u8]) -> Result<(i128, bool), crate::finish::Failure> {
    let invalid = || {
        crate::finish::Failure::new(
            crate::finish::Kind::Value,
            "invalid prepared date target record",
        )
    };
    let bytes: &[u8; 17] = bytes.try_into().map_err(|_| invalid())?;
    let (ticks, flag) = bytes.split_first_chunk::<16>().ok_or_else(invalid)?;
    match flag {
        [0] => Ok((i128::from_le_bytes(*ticks), false)),
        [1] => Ok((i128::from_le_bytes(*ticks), true)),
        _ => Err(invalid()),
    }
}

/// Prepare an error for the SDK's C-string diagnostics without an interior NUL.
///
/// The SDK transmits only the displayed message. Capture it once, including
/// context, so the value re-rendered by the SDK cannot introduce another NUL.
pub fn sdk_error(error: PolarsError) -> PolarsError {
    let message = error.to_string();
    // The pinned SDK adds this envelope only when kwargs decoding fails.
    let message = message
        .strip_prefix("could not parse kwargs: '")
        .and_then(|text| text.strip_suffix("'\n\nCheck: registration of kwargs in the plugin."))
        .unwrap_or(&message);
    let message = if message.contains('\0') {
        message.replace('\0', r"\0")
    } else {
        message.to_owned()
    };
    PolarsError::ComputeError(message.into())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sdk_error_escapes_nul_even_in_polars_context() {
        let error = PolarsError::InvalidOperation("invalid %K".into());
        assert_eq!(sdk_error(error).to_string(), "invalid %K");
        let error = PolarsError::InvalidOperation("invalid \0".into()).context("entry\0".into());
        assert_eq!(sdk_error(error).to_string(), r"invalid \0: entry\0");
    }

    #[test]
    fn date_records_reject_invalid_lengths_and_flags() {
        let mut bytes = pack_date(i128::MIN, true);
        assert_eq!(unpack_date(&bytes).ok(), Some((i128::MIN, true)));
        assert!(unpack_date(&bytes[..16]).is_err());
        bytes[16] = 2;
        assert!(unpack_date(&bytes).is_err());
    }
}
