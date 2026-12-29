//! Immutable native TZif rules and integer local/UTC candidate calculations.
//!
//! Named data comes from the pinned native IANA snapshot; host adapters may
//! also provide an owned rule snapshot. No Python object, system lookup,
//! current-time query or implicit interpreter attachment occurs here.
use super::key;
use jiff::{
    Timestamp,
    civil::DateTime,
    tz::{AmbiguousOffset, TimeZone},
};
use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::sync::{Arc, OnceLock, RwLock};

/// Version label of the compiled IANA snapshot.
pub const DATABASE_VERSION: &str = tzdb_data::VERSION;
/// Canonical names and aliases available in the compiled snapshot.
pub const DATABASE_NAMES: &[&str] = tzdb_data::TZ_NAMES;

const NS_SECOND: i128 = 1_000_000_000;
const NS_DAY: i128 = 86_400_000_000_000;

/// Portable rule values, owned by an expression or eager preparation.
#[derive(Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct ZoneData {
    /// IANA key or fixed-offset label.
    pub key: String,
    #[serde(
        serialize_with = "serialize_zone_bytes",
        deserialize_with = "crate::serde_values::byte_vector"
    )]
    /// Immutable TZif payload for a named timezone.
    pub data: Vec<u8>,
    /// Known fixed offset in seconds, when no TZif payload is needed.
    pub fixed_seconds: Option<i32>,
}

fn serialize_zone_bytes<S: serde::Serializer>(
    data: &[u8],
    serializer: S,
) -> Result<S::Ok, S::Error> {
    serializer.serialize_bytes(data)
}

/// Real target-capacity and local-data failures remain distinct at exits.
#[derive(Clone, Copy, Debug)]
pub enum ZoneError {
    /// The prepared timezone or its portable data has the wrong form.
    Type(&'static str),
    /// The instant or wall coordinate exceeds timezone capacity.
    Capacity(&'static str),
    /// The requested zone or transition cannot be resolved.
    Value(&'static str),
    /// Prepared timezone data failed an internal invariant.
    Internal(&'static str),
}
impl std::fmt::Display for ZoneError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Capacity(message)
            | Self::Value(message)
            | Self::Type(message)
            | Self::Internal(message) => f.write_str(message),
        }
    }
}

/// Native candidates, ordered by actual UTC time, never by a DST boolean.
#[derive(Clone, Copy, Debug)]
pub enum Candidates {
    /// One real instant corresponds to the local wall coordinate.
    One(i128),
    /// Two real instants correspond to the repeated wall coordinate.
    Repeated(i128, i128),
    /// No instant corresponds to the local coordinate.
    Gap {
        /// UTC offset immediately before the transition, in seconds.
        before: i32,
        /// UTC offset immediately after the transition, in seconds.
        after: i32,
    },
}

/// The fixed variant never calls the regional backend.
#[derive(Clone)]
enum Rules {
    Fixed(i32),
    Region(TimeZone),
}

/// Cheap immutable rule handle with its explicit portable snapshot.
#[derive(Clone)]
pub struct Zone {
    key: Arc<str>,
    data: Arc<[u8]>,
    rules: Rules,
}

// Only canonical keys from the finite immutable database can enter this cache.
static NAMED: OnceLock<RwLock<HashMap<&'static str, Zone>>> = OnceLock::new();

/// Classify an already validated IANA key without creating regional rules.
pub use super::etc_gmt::iana_to_fixed_offset as fixed_name_seconds;

const TIMESTAMP_RANGE: &str = "regional timestamp exceeds the native timezone backend range; naive, UTC and fixed offsets retain the full selected unit range";

fn timestamp_floor_second(instant: i128) -> Result<Timestamp, ZoneError> {
    let seconds = i64::try_from(instant.div_euclid(NS_SECOND))
        .map_err(|_| ZoneError::Capacity("regional timestamp exceeds signed64 seconds"))?;
    Timestamp::new(seconds, 0).map_err(|_| ZoneError::Capacity(TIMESTAMP_RANGE))
}

fn timestamp(value: i128) -> Result<Timestamp, ZoneError> {
    let seconds = i64::try_from(value.div_euclid(NS_SECOND))
        .map_err(|_| ZoneError::Capacity("regional timestamp exceeds signed64 seconds"))?;
    let nanos = value.rem_euclid(NS_SECOND) as i32;
    // The pinned core's from_nanosecond omits its documented civil range.
    // Use the primary checked constructor rather than catching a later panic.
    Timestamp::new(seconds, nanos).map_err(|_| ZoneError::Capacity(TIMESTAMP_RANGE))
}

fn civil(wall: i128) -> Result<DateTime, ZoneError> {
    let ordinal = wall
        .div_euclid(NS_DAY)
        .checked_add(719_163)
        .and_then(|value| i64::try_from(value).ok())
        .ok_or(ZoneError::Capacity("regional date overflow"))?;
    let [year, month, day] = crate::calendar::from_ordinal(ordinal).map_err(ZoneError::Capacity)?;
    let year=i16::try_from(year).map_err(|_|ZoneError::Capacity("regional timezone backend supports civil years -9999 through 9999; naive, UTC and fixed offsets retain the full unit range"))?;
    let clock = wall.rem_euclid(NS_DAY);
    DateTime::new(
        year,
        month as i8,
        day as i8,
        (clock / 3_600_000_000_000) as i8,
        (clock / 60_000_000_000 % 60) as i8,
        (clock / NS_SECOND % 60) as i8,
        (clock % NS_SECOND) as i32,
    )
    .map_err(|_| {
        ZoneError::Capacity("regional timezone backend supports civil years -9999 through 9999")
    })
}

impl Zone {
    /// Resolve an actual encoded schema name wholly in native code.
    pub fn named(key: &str) -> Result<Self, String> {
        let missing = || {
            format!(
                "timezone {} is not present in native TZDB {}",
                crate::error::native_text_preview(key, '"'),
                tzdb_data::VERSION
            )
        };
        if key.len() > key::MAX_KEY_BYTES {
            return Err(missing());
        }
        let cache = NAMED.get_or_init(|| RwLock::new(HashMap::new()));
        if let Some(value) = cache
            .read()
            .map_err(|_| "native timezone cache is unavailable")?
            .get(key)
        {
            return Ok(value.clone());
        }
        let canonical = tzdb_data::TZ_NAMES
            .iter()
            .copied()
            .find(|value| *value == key);
        let Some(canonical) = canonical else {
            if key != "UTC" && fixed_name_seconds(key) == Some(0) {
                return Self::named("UTC");
            }
            return Err(missing());
        };
        let raw = tzdb_data::find_raw(canonical.as_bytes())
            .ok_or("native timezone data is unavailable")?;
        let fixed = fixed_name_seconds(canonical);
        let rules = match fixed {
            Some(offset) => Rules::Fixed(offset),
            None => Rules::Region(
                TimeZone::tzif(canonical, raw)
                    .map_err(|e| format!("invalid bundled timezone data: {e}"))?,
            ),
        };
        let value = Self {
            key: canonical.into(),
            data: if fixed.is_some() {
                Arc::from([])
            } else {
                raw.into()
            },
            rules,
        };
        let mut write = cache
            .write()
            .map_err(|_| "native timezone cache is unavailable")?;
        Ok(write.entry(canonical).or_insert(value).clone())
    }
    /// Parse an immutable TZif snapshot or validate an explicitly encoded offset.
    pub fn from_data(value: ZoneData) -> Result<Self, String> {
        if !key::is_normalized_relative_key(&value.key) {
            return Err("invalid native timezone key".into());
        }
        if (value.key.starts_with("Etc/GMT+") || value.key.starts_with("Etc/GMT-"))
            && fixed_name_seconds(&value.key).is_none()
        {
            return Err("fixed timezone name is outside the IANA offset range".into());
        }
        if value.fixed_seconds.is_none()
            && (value.data.is_empty()
                || tzdb_data::find_raw(value.key.as_bytes()).is_some_and(|raw| raw == value.data))
        {
            return Self::named(&value.key);
        }
        let rules = if let Some(offset) = value.fixed_seconds {
            let expected = super::etc_gmt::fixed_offset_to_iana(i64::from(offset) * 1_000_000)
                .ok_or("fixed timezone is not representable by a Polars IANA key")?;
            if (value.key != expected
                && !(offset == 0
                    && Self::named(&value.key).is_ok_and(|zone| zone.fixed_seconds() == Some(0))))
                || !value.data.is_empty()
            {
                return Err("fixed timezone key and offset disagree".into());
            }
            Rules::Fixed(offset)
        } else {
            Rules::Region(
                TimeZone::tzif(&value.key, &value.data)
                    .map_err(|e| format!("invalid TZif timezone data: {e}"))?,
            )
        };
        Ok(Self {
            key: value.key.into(),
            data: value.data.into(),
            rules,
        })
    }
    /// The real encoded Polars timezone name.
    pub fn key(&self) -> &str {
        &self.key
    }
    /// Re-export only owned native data; there are no process-global handles.
    pub fn snapshot(&self) -> ZoneData {
        ZoneData {
            key: self.key.to_string(),
            data: self.data.to_vec(),
            fixed_seconds: match self.rules {
                Rules::Fixed(value) => Some(value),
                Rules::Region(_) => None,
            },
        }
    }
    /// Fixed offset classification without a regional probe.
    pub fn fixed_seconds(&self) -> Option<i32> {
        match self.rules {
            Rules::Fixed(value) => Some(value),
            Rules::Region(_) => None,
        }
    }
    /// UTC to local coordinates, retaining integer precision.
    pub fn wall(&self, instant: i128) -> Result<i128, ZoneError> {
        self.wall_and_offset(instant).map(|(wall, _)| wall)
    }
    /// Read the offset once when the same instant needs both projections.
    pub fn wall_and_offset(&self, instant: i128) -> Result<(i128, i32), ZoneError> {
        let offset = self.offset_seconds(instant)?;
        Ok((Self::apply_offset(instant, offset)?, offset))
    }
    fn apply_offset(instant: i128, offset: i32) -> Result<i128, ZoneError> {
        instant
            .checked_add(i128::from(offset) * NS_SECOND)
            .ok_or(ZoneError::Capacity("timezone offset arithmetic overflow"))
    }
    /// Borrow the immutable TZif snapshot while encoding a plugin payload.
    pub fn raw_bytes(&self) -> &[u8] {
        &self.data
    }

    /// Consume the offset and abbreviation together, including stack-backed fixed labels.
    pub fn with_offset_name<T>(
        &self,
        instant: i128,
        consume: impl FnOnce(i32, &str) -> T,
    ) -> Result<T, ZoneError> {
        Ok(match &self.rules {
            Rules::Fixed(0) => consume(0, "UTC"),
            Rules::Fixed(offset) => {
                let hours = (offset.unsigned_abs() / 3600) as u8;
                let label = [
                    if *offset < 0 { b'-' } else { b'+' },
                    b'0' + hours / 10,
                    b'0' + hours % 10,
                ];
                consume(
                    *offset,
                    std::str::from_utf8(&label)
                        .map_err(|_| ZoneError::Internal("invalid fixed offset label"))?,
                )
            }
            Rules::Region(zone) => {
                let info = zone.to_offset_info(timestamp_floor_second(instant)?);
                consume(info.offset().seconds(), info.abbreviation())
            }
        })
    }

    /// Render a wall coordinate and its abbreviation from the same transition lookup.
    pub fn wall_offset_name<T>(
        &self,
        instant: i128,
        consume: impl FnOnce(i128, i32, &str) -> T,
    ) -> Result<T, ZoneError> {
        self.with_offset_name(instant, |offset, name| {
            Self::apply_offset(instant, offset).map(|wall| consume(wall, offset, name))
        })?
    }
    /// The local time table uses its original UTC/offset daylight marker.
    pub fn wall_daylight(&self, instant: i128) -> Result<(i128, i64), ZoneError> {
        let (offset, daylight) = match &self.rules {
            Rules::Fixed(offset) => (*offset, if *offset == 0 { -1 } else { 0 }),
            Rules::Region(zone) => {
                let info = zone.to_offset_info(timestamp_floor_second(instant)?);
                (info.offset().seconds(), i64::from(info.dst().is_dst()))
            }
        };
        Ok((Self::apply_offset(instant, offset)?, daylight))
    }
    /// Return the active UTC offset in seconds at this instant.
    pub fn offset_seconds(&self, instant: i128) -> Result<i32, ZoneError> {
        Ok(match &self.rules {
            Rules::Fixed(value) => *value,
            // TZif transitions have integral-second coordinates. Give the
            // pinned backend the containing real second: its TZif lookup
            // truncates negative fractional timestamps toward zero.
            Rules::Region(zone) => zone.to_offset(timestamp_floor_second(instant)?).seconds(),
        })
    }
    /// Report whether this instant lies in daylight saving time.
    pub fn is_dst(&self, instant: i128) -> Result<bool, ZoneError> {
        Ok(match &self.rules {
            Rules::Fixed(_) => false,
            Rules::Region(zone) => zone
                .to_offset_info(timestamp_floor_second(instant)?)
                .dst()
                .is_dst(),
        })
    }
    /// Return the active timezone abbreviation.
    pub fn abbreviation(&self, instant: i128) -> Result<String, ZoneError> {
        self.with_offset_name(instant, |_, name| name.to_owned())
    }
    /// Resolve only actual local ambiguity; simple offsets never allocate dates.
    pub fn candidates(&self, wall: i128) -> Result<Candidates, ZoneError> {
        let offset = match &self.rules {
            Rules::Fixed(offset) => {
                return wall
                    .checked_sub(i128::from(*offset) * NS_SECOND)
                    .map(Candidates::One)
                    .ok_or(ZoneError::Capacity("timezone offset arithmetic overflow"));
            }
            Rules::Region(zone) => zone.to_ambiguous_timestamp(civil(wall)?).offset(),
        };
        match offset {
            AmbiguousOffset::Unambiguous { offset } => Ok(Candidates::One(
                wall - i128::from(offset.seconds()) * NS_SECOND,
            )),
            AmbiguousOffset::Fold { before, after } => {
                let first = wall - i128::from(before.seconds()) * NS_SECOND;
                let second = wall - i128::from(after.seconds()) * NS_SECOND;
                Ok(Candidates::Repeated(first.min(second), first.max(second)))
            }
            AmbiguousOffset::Gap { before, after } => Ok(Candidates::Gap {
                before: before.seconds(),
                after: after.seconds(),
            }),
        }
    }
    /// Obtain exact local gap boundaries from the mature transition iterator.
    pub fn gap_edges(
        &self,
        wall: i128,
        before: i32,
        after: i32,
    ) -> Result<(i128, i128), ZoneError> {
        let Rules::Region(zone) = &self.rules else {
            return Err(ZoneError::Value("fixed timezone has no gap"));
        };
        let left = wall - i128::from(before) * NS_SECOND;
        let right = wall - i128::from(after) * NS_SECOND;
        // TZif transition search uses whole seconds. A negative fractional
        // timestamp truncates toward zero there, potentially skipping the
        // transition immediately after it. Start at a strict earlier integral
        // second; the independently checked local bounds still decide success.
        let seed = left
            .min(right)
            .div_euclid(NS_SECOND)
            .checked_sub(1)
            .and_then(|second| second.checked_mul(NS_SECOND))
            .ok_or(ZoneError::Capacity("gap boundary overflow"))?;
        let transition = zone
            .following(timestamp(seed)?)
            .next()
            .ok_or(ZoneError::Value(
                "timezone cannot confirm the missing-time transition",
            ))?;
        let at = transition.timestamp().as_nanosecond();
        if at > left.max(right) {
            return Err(ZoneError::Value(
                "timezone transition does not bound this missing local time",
            ));
        }
        let begin = at + i128::from(before) * NS_SECOND;
        let end = at + i128::from(after) * NS_SECOND;
        if !(begin <= wall && wall < end) {
            return Err(ZoneError::Value(
                "timezone transition does not bound this missing local time",
            ));
        }
        Ok((begin, end))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn regional_second_floor_rejects_extreme_instants() {
        let zone = Zone::named("America/New_York").unwrap();
        for instant in i128::MIN..=i128::MIN + 727 {
            assert!(matches!(
                zone.with_offset_name(instant, |_, _| ()),
                Err(ZoneError::Capacity(_))
            ));
            assert!(matches!(
                zone.wall_daylight(instant),
                Err(ZoneError::Capacity(_))
            ));
            assert!(matches!(
                zone.offset_seconds(instant),
                Err(ZoneError::Capacity(_))
            ));
            assert!(matches!(zone.is_dst(instant), Err(ZoneError::Capacity(_))));
        }
    }

    #[test]
    fn unknown_timezone_preview_bounds_both_lookup_paths() {
        for size in [128, 10_000] {
            let key = "x".repeat(size);
            let error = Zone::named(&key).err().unwrap();
            assert!(error.chars().count() < 300);
            assert!(error.contains(&format!("length {size}")));
            assert!(error.contains(tzdb_data::VERSION));
            assert!(!error.contains(&key));
        }
    }

    #[test]
    fn owned_tzif_checks_path_structure_without_filesystem_restrictions() {
        let mut snapshot = Zone::named("Asia/Manila").unwrap().snapshot();
        for key in ["a//b", "a/"] {
            snapshot.key = key.into();
            assert!(Zone::from_data(snapshot.clone()).is_err());
        }
        snapshot.key = format!("CON/{}", "x".repeat(129));
        let restored = Zone::from_data(snapshot.clone()).unwrap();
        assert_eq!(restored.key(), snapshot.key);
        assert_eq!(restored.snapshot().data, snapshot.data);
    }

    #[test]
    fn negative_epoch_gap_edges_retain_the_last_fractional_second() {
        let zone = Zone::named("Asia/Manila").unwrap();
        let begin = (i128::from(crate::calendar::ordinal(1844, 12, 31)) - 719_163) * NS_DAY;
        for wall in [begin, begin + 1, begin + NS_DAY / 2, begin + NS_DAY - 1] {
            let Candidates::Gap { before, after } = zone.candidates(wall).unwrap() else {
                panic!("the whole selected local day is missing")
            };
            assert_eq!(
                zone.gap_edges(wall, before, after).unwrap(),
                (begin, begin + NS_DAY)
            );
        }
    }

    #[test]
    fn negative_epoch_offsets_use_the_real_second_before_transition() {
        let zone = Zone::named("Asia/Manila").unwrap();
        let begin = (i128::from(crate::calendar::ordinal(1844, 12, 31)) - 719_163) * NS_DAY;
        let Candidates::Gap { before, after } = zone.candidates(begin).unwrap() else {
            panic!("the selected local day is missing")
        };
        let at = begin - i128::from(before) * NS_SECOND;
        assert_eq!(zone.wall(at - 1).unwrap(), begin - 1);
        assert_eq!(zone.wall(at).unwrap(), at + i128::from(after) * NS_SECOND);
        assert_eq!(
            zone.wall(at + 1).unwrap(),
            at + 1 + i128::from(after) * NS_SECOND
        );
    }

    #[test]
    fn bundled_names_parse_and_dublin_keeps_vanguard_dst_flags() {
        for name in tzdb_data::TZ_NAMES {
            assert!(Zone::named(name).is_ok(), "{name}");
        }
        let context = Zone::named("Europe/Dublin").unwrap();
        let Rules::Region(zone) = context.rules else {
            panic!("Dublin has real transitions")
        };
        let winter =
            timestamp((i128::from(crate::calendar::ordinal(2024, 1, 15)) - 719_163) * NS_DAY)
                .unwrap();
        let summer =
            timestamp((i128::from(crate::calendar::ordinal(2024, 7, 15)) - 719_163) * NS_DAY)
                .unwrap();
        assert!(zone.to_offset_info(winter).dst().is_dst());
        assert!(!zone.to_offset_info(summer).dst().is_dst());
    }

    #[test]
    fn regions_run_unattached_and_reject_outside_calendar_without_panic() {
        fn send_sync<T: Send + Sync>() {}
        send_sync::<Zone>();
        let zone = Zone::named("America/New_York").unwrap();
        let wide = (i128::from(crate::calendar::ordinal(12000, 1, 1)) - 719_163) * NS_DAY;
        assert!(matches!(zone.wall(wide), Err(ZoneError::Capacity(_))));
        let wall = (i128::from(crate::calendar::ordinal(2500, 7, 1)) - 719_163) * NS_DAY
            + 12 * 3_600_000_000_000;
        let result = std::thread::spawn(move || zone.candidates(wall))
            .join()
            .unwrap()
            .unwrap();
        assert!(matches!(result,Candidates::One(value) if value==wall+4*3_600_000_000_000));
    }
}
