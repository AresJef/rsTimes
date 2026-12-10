//! Plugin payloads shared between the host and native execution.
use rstimes_core::parser::{native, rules::NativeRulesData};
use serde::Deserialize;

#[derive(Deserialize)]
pub(crate) struct TextData {
    pub(crate) options: native::Options,
    pub(crate) strict: bool,
    pub(crate) rules: Option<NativeRulesData>,
}

use polars::prelude::*;
use rstimes_core::parser::{formatted::Format, text_utf8::UnicodeVersion};

/// Versions of the SDK kwargs shared by the native plugin entry points.
pub const VERSION: u8 = 1;

#[derive(Deserialize)]
#[serde(untagged)]
pub(crate) enum Payload<T> {
    Typed(T),
    Legacy(#[serde(deserialize_with = "rstimes_core::serde_values::byte_vector")] Vec<u8>),
}

impl<T> Default for Payload<T> {
    fn default() -> Self {
        Self::Legacy(Vec::new())
    }
}

impl<T: serde::de::DeserializeOwned> Payload<T> {
    pub(crate) fn into_value(self) -> serde_json::Result<T> {
        match self {
            Self::Typed(value) => Ok(value),
            Self::Legacy(bytes) => decode(&bytes),
        }
    }
}

impl Payload<Format> {
    pub(crate) fn is_empty(&self) -> bool {
        matches!(self, Self::Legacy(bytes) if bytes.is_empty())
    }

    pub(crate) fn checked(self, unicode: UnicodeVersion) -> PolarsResult<Option<Format>> {
        if self.is_empty() {
            return Ok(None);
        }
        let format = self.into_value().map_err(
            |e| polars_err!(ComputeError:"Pldt.strptime: invalid prepared format: {}", e),
        )?;
        format
            .validate()
            .and_then(|()| format.validate_widths(unicode))
            .map_err(
                |e| polars_err!(ComputeError:"Pldt.strptime: invalid prepared format: {}", e),
            )?;
        Ok(Some(format))
    }
}

/// Encode an SDK kwargs value as a typed tree for host-language conversion.
pub fn typed(value: &impl serde::Serialize) -> serde_json::Result<serde_json::Value> {
    serde_json::to_value(value)
}

/// Encode a versioned payload for existing bytes-based plugin callers.
pub fn encode(value: &impl serde::Serialize) -> serde_json::Result<Vec<u8>> {
    serde_json::to_vec(value)
}

/// Decode a legacy JSON payload without involving the Python runtime.
pub fn decode<T: serde::de::DeserializeOwned>(bytes: &[u8]) -> serde_json::Result<T> {
    serde_json::from_slice(bytes)
}

/// Pack the canonical Delta representation as little-endian signed fields.
pub fn pack_delta(fields: &[i64; 17]) -> [u8; 136] {
    let mut bytes = [0; 136];
    for (chunk, value) in bytes.as_chunks_mut::<8>().0.iter_mut().zip(fields) {
        *chunk = value.to_le_bytes();
    }
    bytes
}

/// Read exactly one canonical Delta record.
pub fn unpack_delta(bytes: &[u8]) -> Result<[i64; 17], crate::finish::Failure> {
    let bytes: &[u8; 136] = bytes.try_into().map_err(|_| {
        crate::finish::Failure::new(
            crate::finish::Kind::Value,
            "invalid canonical Delta record length",
        )
    })?;
    let chunks = bytes.as_chunks::<8>().0;
    Ok(std::array::from_fn(|index| {
        i64::from_le_bytes(chunks[index])
    }))
}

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
    let message = if message.contains('\0') {
        message.replace('\0', r"\0")
    } else {
        message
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
    fn binary_records_reject_invalid_lengths_and_flags() {
        let mut fields = [0; 17];
        fields[16] = i64::MIN;
        let bytes = pack_delta(&fields);
        assert_eq!(unpack_delta(&bytes).ok(), Some(fields));
        assert!(unpack_delta(&bytes[..135]).is_err());
        let mut bytes = pack_date(i128::MIN, true);
        assert_eq!(unpack_date(&bytes).ok(), Some((i128::MIN, true)));
        assert!(unpack_date(&bytes[..16]).is_err());
        bytes[16] = 2;
        assert!(unpack_date(&bytes).is_err());
    }
}
