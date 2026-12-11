//! Once-prepared host policies and their Python-free native execution values.
use crate::epoch::Unit;
use crate::local_infer::Pending;
use crate::temporal_zone::{Candidates, Zone, ZoneError};
use serde::{Deserialize, Serialize};

/// Explicit policy choices, never inferred from arbitrary truth values.
#[derive(Clone, Copy, Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Ambiguous {
    /// Reject the ambiguous or nonexistent local time.
    Raise,
    /// Represent this case as a missing value.
    Missing,
    /// Infer repeated times from the complete sequence.
    Infer,
    /// Select the first candidate instant.
    First,
    /// Select the second candidate instant.
    Second,
    /// Select repeated times with positional decisions.
    Mask,
}

#[derive(Clone, Copy, Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
/// Resolution strategy for a nonexistent local time.
pub enum Nonexistent {
    /// Reject the ambiguous or nonexistent local time.
    Raise,
    /// Represent this case as a missing value.
    Missing,
    /// Move to the first valid time after a gap.
    Forward,
    /// Move to the last valid time before a gap.
    Backward,
    /// Apply the explicitly prepared duration.
    Shift,
}

/// Owned rule data may be sent to a worker without its Python wrapper.
#[derive(Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Policies {
    /// Choice for a repeated local time.
    pub ambiguous: Ambiguous,
    /// Choice for a nonexistent local time.
    pub nonexistent: Nonexistent,
    #[serde(
        serialize_with = "serialize_mask",
        deserialize_with = "crate::serde_values::byte_vector"
    )]
    /// Prepared positional ambiguity decisions.
    pub mask: Vec<u8>,
    #[serde(with = "crate::serde_values::signed_128")]
    /// Signed nanoseconds for the explicit DST gap shift.
    pub shift_ns: i128,
}

fn serialize_mask<S: serde::Serializer>(mask: &[u8], serializer: S) -> Result<S::Ok, S::Error> {
    serializer.serialize_bytes(mask)
}

impl Policies {
    /// Use strict rejection for DST gaps and repeated times.
    pub fn strict() -> Self {
        Self {
            ambiguous: Ambiguous::Raise,
            nonexistent: Nonexistent::Raise,
            mask: Vec::new(),
            shift_ns: 0,
        }
    }
    /// A factory worker separately validates arity and supplies its mask slot.
    pub(super) fn with_optional_expression_mask(
        self,
        mask: Option<&polars::prelude::Series>,
        scalar: bool,
    ) -> Result<Self, ZoneError> {
        match mask {
            Some(mask) => self.with_expression_mask(mask, scalar),
            None => Ok(self),
        }
    }
    /// Respect the expression's logical scalar/vector role, never its length.
    pub(super) fn with_expression_mask(
        &self,
        mask: &polars::prelude::Series,
        scalar: bool,
    ) -> Result<Self, ZoneError> {
        use polars::prelude::*;
        if mask.dtype() != &DataType::Boolean || mask.null_count() != 0 {
            return Err(ZoneError::Type(
                "ambiguous requires actual booleans without null",
            ));
        }
        let values = mask
            .bool()
            .map_err(|_| ZoneError::Type("ambiguous requires a Boolean column"))?;
        if scalar {
            if mask.len() != 1 {
                return Err(ZoneError::Value(
                    "logical scalar ambiguous expression must return one boolean",
                ));
            }
            Ok(self.with_choice(
                values
                    .get(0)
                    .ok_or(ZoneError::Type("ambiguous scalar cannot be null"))?,
            ))
        } else {
            Ok(self.with_mask(
                values
                    .iter()
                    .map(|value| u8::from(value == Some(true)))
                    .collect(),
            ))
        }
    }
    /// Range endpoints use the first/last complete-sequence mask choice.
    pub fn endpoint(&self, end: bool) -> Self {
        if matches!(self.ambiguous, Ambiguous::Mask) {
            let choice = if end {
                self.mask.last()
            } else {
                self.mask.first()
            };
            if let Some(choice) = choice {
                return self.with_choice(*choice != 0);
            }
            return Self {
                ambiguous: Ambiguous::Raise,
                nonexistent: self.nonexistent,
                mask: Vec::new(),
                shift_ns: self.shift_ns,
            };
        }
        self.clone()
    }
    /// Report whether repeated local times require infer-mode processing.
    pub fn infer(&self) -> bool {
        matches!(self.ambiguous, Ambiguous::Infer)
    }
    pub(super) fn is_scalar(&self) -> bool {
        !matches!(self.ambiguous, Ambiguous::Infer | Ambiguous::Mask)
    }
    /// Validate that a positional ambiguity mask matches the batch.
    pub fn check_len(&self, len: usize) -> Result<(), ZoneError> {
        if matches!(self.ambiguous, Ambiguous::Mask) && self.mask.len() != len {
            return Err(ZoneError::Value(
                "ambiguous boolean collection must match the complete date source length",
            ));
        }
        Ok(())
    }
    /// Prepare a positional ambiguity decision for each row.
    pub fn with_mask(&self, mask: Vec<u8>) -> Self {
        Self {
            ambiguous: Ambiguous::Mask,
            nonexistent: self.nonexistent,
            shift_ns: self.shift_ns,
            mask,
        }
    }
    /// Prepare a single repeated-time choice for all rows.
    pub fn with_choice(&self, value: bool) -> Self {
        Self {
            ambiguous: if value {
                Ambiguous::First
            } else {
                Ambiguous::Second
            },
            nonexistent: self.nonexistent,
            mask: Vec::new(),
            shift_ns: self.shift_ns,
        }
    }
    fn choose(
        &self,
        candidates: Candidates,
        index: usize,
        zone: usize,
        pending: &mut [Option<Pending>],
    ) -> Result<Option<i128>, ZoneError> {
        match candidates {
            Candidates::One(value) => Ok(Some(value)),
            Candidates::Repeated(first, second) => match self.ambiguous {
                Ambiguous::Raise => Err(ZoneError::Value(
                    "local time occurs twice; set ambiguous to True, False, 'infer', 'NaT' or an equal-length boolean collection",
                )),
                Ambiguous::Missing => Ok(None),
                Ambiguous::First => Ok(Some(first)),
                Ambiguous::Second => Ok(Some(second)),
                Ambiguous::Mask => self
                    .mask
                    .get(index)
                    .map(|value| Some(if *value != 0 { first } else { second }))
                    .ok_or(ZoneError::Value(
                        "ambiguous boolean collection has an invalid length",
                    )),
                Ambiguous::Infer => {
                    let item = pending
                        .get_mut(index)
                        .ok_or(ZoneError::Value("invalid inference buffer length"))?;
                    *item = Some(Pending {
                        first,
                        second,
                        zone,
                    });
                    Ok(None)
                }
            },
            Candidates::Gap { .. } => Err(ZoneError::Value(
                "the requested nonexistent adjustment still lands in a missing local time",
            )),
        }
    }
    /// Localize one wall coordinate or retain it for inference.
    pub fn localize(
        &self,
        wall: i128,
        zone: &Zone,
        unit: Unit,
        index: usize,
        zone_id: usize,
        pending: &mut [Option<Pending>],
    ) -> Result<Option<i128>, ZoneError> {
        let candidates = zone.candidates(wall)?;
        let Candidates::Gap { before, after } = candidates else {
            return self.choose(candidates, index, zone_id, pending);
        };
        let shifted = match self.nonexistent {
            Nonexistent::Raise => {
                return Err(ZoneError::Value(
                    "local time does not exist; select an existing time or set nonexistent to a supported policy",
                ));
            }
            Nonexistent::Missing => return Ok(None),
            Nonexistent::Shift => wall
                .checked_add(self.shift_ns)
                .ok_or(ZoneError::Capacity("nonexistent adjustment overflow"))?,
            Nonexistent::Forward | Nonexistent::Backward => {
                let (begin, end) = zone.gap_edges(wall, before, after)?;
                if matches!(self.nonexistent, Nonexistent::Forward) {
                    -(-end).div_euclid(unit.nanos()) * unit.nanos()
                } else {
                    (begin - 1).div_euclid(unit.nanos()) * unit.nanos()
                }
            }
        };
        self.choose(zone.candidates(shifted)?, index, zone_id, pending)
    }
    /// Apply pending ambiguity inference to the prepared coordinates.
    pub fn complete(
        &self,
        values: &mut [Option<i128>],
        pending: &[Option<Pending>],
    ) -> Result<(), ZoneError> {
        if !self.infer() {
            return Ok(());
        }
        crate::local_infer::infer(values, pending).map_err(|error| match error {
            crate::local_infer::InferError::Data(message)
            | crate::local_infer::InferError::Internal(message) => ZoneError::Value(message),
        })
    }
}
