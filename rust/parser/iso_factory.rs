//! Python adapter for the native ISO factory.
use super::text::CharacterRead;
use crate::epoch::{Parsed, Zone};
use pyo3::prelude::*;
pub(crate) use rstimes_core::parser::iso_factory::{Error, read_native};

/// Existing scalar adapter preserves its original error and timezone contracts.
pub(crate) fn read(input: &impl CharacterRead) -> PyResult<Parsed> {
    let parsed = read_native(input).map_err(|error| match error {
        Error::Invalid => crate::error_context::value_error(error.to_string()),
        Error::Overflow(message) => crate::error_context::overflow(message),
    })?;
    Ok(Parsed {
        nanos: parsed.nanos,
        unit: parsed.unit,
        zone: parsed.offset.map_or(Zone::Naive, Zone::Offset),
    })
}
