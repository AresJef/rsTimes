//! Once-prepared host policies and their Python-free native execution values.
use super::local_infer::{self, Pending};
use super::regional::{Candidates, RegionalZone};
use super::temporal_zone::ZoneError;
use crate::epoch::Unit;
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

impl Ambiguous {
    /// Public string policies, excluding boolean choices and masks.
    pub const SPELLINGS: &'static [&'static str] = &["raise", "NaT", "infer"];
}

impl Nonexistent {
    /// Public string policies, excluding explicit durations.
    pub const SPELLINGS: &'static [&'static str] =
        &["raise", "NaT", "shift_forward", "shift_backward"];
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
    /// Report whether the strategy needs no per-row decisions.
    pub fn is_scalar(&self) -> bool {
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
    fn choose<Z: RegionalZone>(
        &self,
        candidates: Candidates,
        index: usize,
        zone: usize,
        pending: &mut [Option<Pending>],
    ) -> Result<Option<i128>, Z::Error> {
        match candidates {
            Candidates::One(value) => Ok(Some(value)),
            Candidates::Repeated(first, second) => match self.ambiguous {
                Ambiguous::Raise => Err(Z::zone_error(ZoneError::Value(
                    "local time occurs twice; set ambiguous to True, False, 'infer', 'NaT' or an equal-length boolean collection",
                ))),
                Ambiguous::Missing => Ok(None),
                Ambiguous::First => Ok(Some(first)),
                Ambiguous::Second => Ok(Some(second)),
                Ambiguous::Mask => self
                    .mask
                    .get(index)
                    .map(|value| Some(if *value != 0 { first } else { second }))
                    .ok_or_else(|| {
                        Z::zone_error(ZoneError::Value(
                            "ambiguous boolean collection has an invalid length",
                        ))
                    }),
                Ambiguous::Infer => {
                    let item = pending.get_mut(index).ok_or_else(|| {
                        Z::zone_error(ZoneError::Internal("invalid inference buffer length"))
                    })?;
                    *item = Some(Pending {
                        first,
                        second,
                        zone,
                    });
                    Ok(None)
                }
            },
            Candidates::Gap { .. } => Err(Z::zone_error(ZoneError::Value(
                "the requested nonexistent adjustment still lands in a missing local time",
            ))),
        }
    }
    /// Localize one wall coordinate or retain it for inference.
    pub fn localize<Z: RegionalZone>(
        &self,
        wall: i128,
        zone: &Z,
        unit: Unit,
        index: usize,
        zone_id: usize,
        pending: &mut [Option<Pending>],
    ) -> Result<Option<i128>, Z::Error> {
        let candidates = zone.candidates(wall)?;
        let Candidates::Gap { before, after } = candidates else {
            return self.choose::<Z>(candidates, index, zone_id, pending);
        };
        let shifted = match self.nonexistent {
            Nonexistent::Raise => {
                return Err(Z::zone_error(ZoneError::Value(
                    "local time does not exist; select an existing time or set nonexistent to a supported policy",
                )));
            }
            Nonexistent::Missing => return Ok(None),
            Nonexistent::Shift => wall.checked_add(self.shift_ns).ok_or_else(|| {
                Z::zone_error(ZoneError::Capacity("nonexistent adjustment overflow"))
            })?,
            Nonexistent::Forward | Nonexistent::Backward => {
                let (begin, end) = zone.gap_edges(wall, before, after)?;
                if matches!(self.nonexistent, Nonexistent::Forward) {
                    crate::period::align(end, unit.nanos(), false).map_err(Z::period_error)?
                } else {
                    (begin - 1).div_euclid(unit.nanos()) * unit.nanos()
                }
            }
        };
        self.choose::<Z>(zone.candidates(shifted)?, index, zone_id, pending)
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
        complete_inference(values, pending)
    }
}

/// Apply inference, distinguishing invalid source data from an internal invariant.
pub fn complete_inference(
    values: &mut [Option<i128>],
    pending: &[Option<Pending>],
) -> Result<(), ZoneError> {
    local_infer::infer(values, pending).map_err(|error| match error {
        local_infer::InferError::Data(message) => ZoneError::Value(message),
        local_infer::InferError::Internal(message) => ZoneError::Internal(message),
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::zone::regional::NativeError;
    use crate::zone::temporal_zone::Zone;

    fn ns(clock: &str) -> i128 {
        let clock = if clock.len() == 10 {
            format!("{clock}T00:00:00Z")
        } else {
            format!("{clock}:00Z")
        };
        clock.parse::<jiff::Timestamp>().unwrap().as_nanosecond()
    }

    fn localize(
        clock: &[Option<&str>],
        key: &str,
        policy: Policies,
        unit: Unit,
    ) -> Result<Vec<Option<i128>>, NativeError> {
        let zone = Zone::named(key).unwrap();
        policy.check_len(clock.len()).map_err(NativeError::Zone)?;
        let mut pending = if policy.infer() && zone.fixed_seconds().is_none() {
            vec![None; clock.len()]
        } else {
            Vec::new()
        };
        let mut values = clock
            .iter()
            .enumerate()
            .map(|(row, clock)| {
                clock
                    .map(|clock| policy.localize(ns(clock), &zone, unit, row, 0, &mut pending))
                    .transpose()
                    .map(Option::flatten)
            })
            .collect::<Result<Vec<_>, _>>()?;
        policy
            .complete(&mut values, &pending)
            .map_err(NativeError::Zone)?;
        Ok(values)
    }

    #[test]
    fn ordinary_and_future_region_offsets() {
        for (key, wall, utc) in [
            ("America/New_York", "2024-01-01T12:00", "2024-01-01T17:00"),
            ("America/New_York", "2024-07-01T12:00", "2024-07-01T16:00"),
            ("America/New_York", "2500-07-01T12:00", "2500-07-01T16:00"),
            ("Asia/Shanghai", "2024-01-01T12:00", "2024-01-01T04:00"),
            ("Europe/Dublin", "2024-01-01T12:00", "2024-01-01T12:00"),
            ("Europe/Dublin", "2024-07-01T12:00", "2024-07-01T11:00"),
        ] {
            assert_eq!(
                localize(
                    &[Some(wall), None],
                    key,
                    Policies::strict(),
                    Unit::Microsecond
                )
                .unwrap(),
                [Some(ns(utc)), None]
            );
        }
    }

    #[test]
    fn repeated_candidates_are_ordered_by_actual_utc() {
        let policy = Policies::strict();
        let ny = "America/New_York";
        let clock = [Some("2024-11-03T01:30")];
        for (choose_first, utc) in [(true, "2024-11-03T05:30"), (false, "2024-11-03T06:30")] {
            assert_eq!(
                localize(
                    &clock,
                    ny,
                    policy.with_choice(choose_first),
                    Unit::Microsecond
                )
                .unwrap(),
                [Some(ns(utc))]
            );
        }
        for (key, clock, first, second) in [
            (
                "Europe/Warsaw",
                "1915-08-04T23:50",
                "1915-08-04T22:26",
                "1915-08-04T22:50",
            ),
            (
                "Europe/Kyiv",
                "1990-07-01T01:30",
                "1990-06-30T21:30",
                "1990-06-30T22:30",
            ),
        ] {
            assert_eq!(
                localize(
                    &[Some(clock); 2],
                    key,
                    policy.with_mask(vec![1, 0]),
                    Unit::Microsecond
                )
                .unwrap(),
                [Some(ns(first)), Some(ns(second))]
            );
        }
    }

    #[test]
    fn gap_edges_respect_unit_and_actual_transition_width() {
        for (key, clock, utc, units) in [
            (
                "America/New_York",
                "2024-03-10T02:30",
                "2024-03-10T07:00",
                &[Unit::Millisecond, Unit::Microsecond, Unit::Nanosecond][..],
            ),
            (
                "Australia/Lord_Howe",
                "2024-10-06T02:15",
                "2024-10-05T15:30",
                &[Unit::Microsecond][..],
            ),
            (
                "Pacific/Apia",
                "2011-12-30T12:00",
                "2011-12-30T10:00",
                &[Unit::Microsecond][..],
            ),
        ] {
            for &unit in units {
                for (nonexistent, expected) in [
                    (Nonexistent::Forward, ns(utc)),
                    (Nonexistent::Backward, ns(utc) - unit.nanos()),
                ] {
                    let policy = Policies {
                        nonexistent,
                        ..Policies::strict()
                    };
                    assert_eq!(
                        localize(&[Some(clock)], key, policy, unit).unwrap(),
                        [Some(expected)]
                    );
                }
            }
        }
    }

    #[test]
    fn explicit_shift_and_missing_policies() {
        let key = "America/New_York";
        let gap = [Some("2024-03-10T02:30")];
        let fold = [Some("2024-11-03T01:30")];
        let unit = Unit::Microsecond;
        let shift = |minutes: i128| Policies {
            nonexistent: Nonexistent::Shift,
            shift_ns: minutes * 60_000_000_000,
            ..Policies::strict()
        };
        assert_eq!(
            localize(&gap, key, shift(60), unit).unwrap(),
            [Some(ns("2024-03-10T07:30"))]
        );
        assert_eq!(
            localize(
                &gap,
                key,
                Policies {
                    nonexistent: Nonexistent::Missing,
                    ..Policies::strict()
                },
                unit
            )
            .unwrap(),
            [None]
        );
        assert_eq!(
            localize(
                &fold,
                key,
                Policies {
                    ambiguous: Ambiguous::Missing,
                    ..Policies::strict()
                },
                unit
            )
            .unwrap(),
            [None]
        );
        assert!(
            matches!(localize(&gap, key, shift(5), unit), Err(NativeError::Zone(ZoneError::Value(message))) if message.contains("missing"))
        );
        assert!(
            matches!(localize(&fold, key, Policies::strict(), unit), Err(NativeError::Zone(ZoneError::Value(message))) if message.contains("twice"))
        );
    }

    #[test]
    fn inference_uses_original_order_and_distinguishes_bad_buffers() {
        let key = "America/New_York";
        let first = "2024-11-03T01:00";
        let second = Some("2024-11-03T01:30");
        let wall = [Some(first), second, Some(first), second];
        let policy = Policies {
            ambiguous: Ambiguous::Infer,
            ..Policies::strict()
        };
        let unit = Unit::Microsecond;
        assert_eq!(
            localize(&wall, key, policy.clone(), unit).unwrap(),
            [
                "2024-11-03T05:00",
                "2024-11-03T05:30",
                "2024-11-03T06:00",
                "2024-11-03T06:30"
            ]
            .map(|clock| Some(ns(clock)))
        );
        for source in [&wall[..2], &wall.repeat(2)] {
            assert!(matches!(localize(source, key, policy.clone(), unit),
                Err(NativeError::Zone(ZoneError::Value(message))) if message.contains("infer")));
        }
        assert!(matches!(
            policy.localize(ns(first), &Zone::named(key).unwrap(), unit, 0, 0, &mut []),
            Err(NativeError::Zone(ZoneError::Internal(_)))
        ));
        assert!(matches!(
            policy.complete(&mut [], &[None]),
            Err(ZoneError::Internal(_))
        ));
        assert!(matches!(
            Policies::strict().with_mask(Vec::new()).localize(
                ns(first),
                &Zone::named(key).unwrap(),
                unit,
                0,
                0,
                &mut []
            ),
            Err(NativeError::Zone(ZoneError::Value(_)))
        ));
    }

    #[test]
    fn masks_count_null_rows_even_with_fixed_rules() {
        let rows = [Some("2024-01-01"), None];
        let policy = Policies::strict();
        let unit = Unit::Microsecond;
        assert!(
            matches!(localize(&rows, "UTC", policy.with_mask(vec![1]), unit),
            Err(NativeError::Zone(ZoneError::Value(message))) if message.contains("length"))
        );
        assert_eq!(
            localize(&rows, "UTC", policy.with_mask(vec![1, 0]), unit).unwrap(),
            [Some(ns("2024-01-01")), None]
        );
    }

    #[test]
    fn wide_epoch_capacity_applies_only_to_regional_rules() {
        let wall = 400_000_000_000_000_000_000;
        let policy = Policies::strict();
        let unit = Unit::Millisecond;
        let utc = Zone::named("UTC").unwrap();
        let region = Zone::named("America/New_York").unwrap();
        assert_eq!(
            policy.localize(wall, &utc, unit, 0, 0, &mut []).unwrap(),
            Some(wall)
        );
        assert!(matches!(
            policy.localize(wall, &region, unit, 0, 0, &mut []),
            Err(NativeError::Zone(ZoneError::Capacity(_)))
        ));
    }
}
