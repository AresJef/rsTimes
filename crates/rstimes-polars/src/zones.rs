//! Polars adapter for the shared owned DST policies.
use crate::temporal_zone::ZoneError;
use rstimes_core::zone::policies::Policies as CorePolicies;
use serde::{Deserialize, Serialize};

/// Prepared native policy values, serialized with the shared core format.
#[derive(Clone, Deserialize, Serialize)]
#[serde(transparent)]
pub struct Policies(
    /// The common prepared policy data.
    pub CorePolicies,
);

impl std::ops::Deref for Policies {
    type Target = CorePolicies;

    fn deref(&self) -> &Self::Target {
        &self.0
    }
}

impl Policies {
    /// Use strict rejection for DST gaps and repeated times.
    pub fn strict() -> Self {
        Self(CorePolicies::strict())
    }

    /// Prepare the first or last range endpoint policy.
    pub fn endpoint(&self, end: bool) -> Self {
        Self(self.0.endpoint(end))
    }

    /// Localize one row with the prepared native zone.
    pub fn localize(
        &self,
        wall: i128,
        zone: &crate::temporal_zone::Zone,
        unit: crate::epoch::Unit,
        index: usize,
        zone_id: usize,
        pending: &mut [Option<crate::local_infer::Pending>],
    ) -> Result<Option<i128>, ZoneError> {
        use rstimes_core::zone::regional::NativeError;
        self.0
            .localize(wall, zone, unit, index, zone_id, pending)
            .map_err(|error| match error {
                NativeError::Zone(error) => error,
                NativeError::Period(crate::period::Error::Capacity(message)) => {
                    ZoneError::Capacity(message)
                }
                NativeError::Period(_) => ZoneError::Internal("invalid localization grid"),
            })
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
            Ok(Self(self.0.with_choice(values.get(0).ok_or(
                ZoneError::Type("ambiguous scalar cannot be null"),
            )?)))
        } else {
            Ok(Self(
                self.0.with_mask(
                    values
                        .iter()
                        .map(|value| u8::from(value == Some(true)))
                        .collect(),
                ),
            ))
        }
    }
}
