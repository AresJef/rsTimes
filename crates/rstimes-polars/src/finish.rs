//! Shared final column assembly: local fields and known instants stay distinct.
use super::zones::Policies;
use crate::epoch::Unit;
use crate::precision::TickError;
use crate::temporal_zone::{Zone, ZoneError};
use polars::prelude::*;
use polars_core::utils::arrow::{array::Array, bitmap::MutableBitmap};
use std::borrow::Cow;
use std::collections::HashMap;

#[derive(Clone, Copy)]
/// Stable categories for mapping batch errors at the public boundary.
pub enum Kind {
    /// Input type does not meet the operation contract.
    Type,
    /// A value violates the operation contract.
    Value,
    /// The result exceeds a supported numeric or storage range.
    Capacity,
    /// The operation could not complete with the prepared context.
    Runtime,
    /// The input does not match the prepared date grammar.
    Parse,
    /// The native output allocation failed.
    Memory,
}

/// Owned native batch error with an optional failing row.
pub struct Failure {
    /// Native error or operand discriminator.
    pub kind: Kind,
    /// Diagnostic text without Python object references.
    pub message: Cow<'static, str>,
    /// Zero-based failing row, when available.
    pub row: Option<usize>,
    tick: Option<TickError>,
}
impl Failure {
    /// Create the prepared value from its native inputs.
    pub fn new(kind: Kind, message: impl Into<String>) -> Self {
        Self {
            kind,
            message: Cow::Owned(message.into()),
            row: None,
            tick: None,
        }
    }
    /// Attach the zero-based row index to this failure.
    pub fn at(mut self, row: usize) -> Self {
        self.row = Some(row);
        self
    }
    /// The tick projection failure, if this error carries one.
    pub fn tick(&self) -> Option<TickError> {
        self.tick
    }
    /// Map the native failure to the Polars error protocol.
    pub fn polars(self, entry: &str) -> PolarsError {
        self.polars_parameter(entry, None)
    }
    /// Map the native failure with the public parameter name.
    pub fn polars_parameter(self, entry: &str, parameter: Option<&str>) -> PolarsError {
        let location = self
            .row
            .map_or_else(String::new, |row| format!("batch item {row}: "));
        if let Some(parameter) = parameter {
            polars_err!(ComputeError:"{}: {}{}: {}",entry,location,parameter,self.message)
        } else {
            polars_err!(ComputeError:"{}: {}{}",entry,location,self.message)
        }
    }
}
impl From<ZoneError> for Failure {
    fn from(value: ZoneError) -> Self {
        let kind = match value {
            ZoneError::Type(_) => Kind::Type,
            ZoneError::Value(_) => Kind::Value,
            ZoneError::Capacity(_) => Kind::Capacity,
            ZoneError::Internal(_) => Kind::Runtime,
        };
        Self::new(kind, value.to_string())
    }
}

impl From<rstimes_core::zone::regional::NativeError> for Failure {
    fn from(error: rstimes_core::zone::regional::NativeError) -> Self {
        use rstimes_core::zone::regional::NativeError;
        match error {
            NativeError::Zone(error) => error.into(),
            NativeError::Period(error) => error.into(),
        }
    }
}

/// Construct the original selected-unit failure after earlier phases succeed.
pub fn tick_error(error: TickError, row: usize) -> Failure {
    let (kind, message) = match error {
        TickError::Precision => (
            Kind::Value,
            "source precision cannot fit the selected unit without loss; choose a finer unit or explicitly use as_unit",
        ),
        TickError::Capacity => (
            Kind::Capacity,
            "date exceeds the selected unit capacity; explicitly select a coarser supported unit",
        ),
    };
    Failure {
        kind,
        message: Cow::Borrowed(message),
        row: Some(row),
        tick: Some(error),
    }
}

enum SourceZone {
    Naive,
    Offset(i64),
    Region(Zone),
}
#[derive(Clone, Copy)]
struct Source {
    zone: usize,
    instant: bool,
}

/// Compact row coordinates, one distinct zone value and an independent validity.
pub struct Rows {
    values: Vec<Option<i128>>,
    sources: Vec<Source>,
    zones: Vec<SourceZone>,
    names: HashMap<String, usize>,
    offsets: HashMap<i64, usize>,
    unit: Unit,
    common: Option<usize>,
    conflict: Option<usize>,
}
impl Rows {
    /// Create the prepared value from its native inputs.
    pub fn new(unit: Unit) -> Self {
        Self {
            values: Vec::new(),
            sources: Vec::new(),
            zones: vec![SourceZone::Naive],
            names: HashMap::new(),
            offsets: HashMap::new(),
            unit,
            common: None,
            conflict: None,
        }
    }
    /// Track the finest source unit seen in the batch.
    pub fn include_unit(&mut self, unit: Unit) {
        self.unit = self.unit.max(unit);
    }
    /// Typed source metadata survives empty/all-missing input without a scan.
    pub fn inherit_zone(&mut self, zone: usize) {
        self.common = Some(zone);
    }
    /// Reserve space without modifying the logical row count.
    pub fn reserve(&mut self, additional: usize) -> Result<(), Failure> {
        let length = self
            .values
            .len()
            .checked_add(additional)
            .ok_or_else(|| Failure::new(Kind::Capacity, "date column length overflow"))?;
        if length > isize::MAX as usize / std::mem::size_of::<Option<i128>>()
            || length > isize::MAX as usize / std::mem::size_of::<Source>()
        {
            return Err(Failure::new(
                Kind::Capacity,
                "date column exceeds the native allocation range",
            ));
        }
        self.values
            .try_reserve(additional)
            .map_err(|_| Failure::new(Kind::Memory, "cannot allocate the date column"))?;
        self.sources
            .try_reserve(additional)
            .map_err(|_| Failure::new(Kind::Memory, "cannot allocate date source metadata"))?;
        Ok(())
    }
    /// Reserve enough capacity to append one prepared row.
    pub fn ensure_one(&mut self) -> Result<(), Failure> {
        if self.values.len() == self.values.capacity()
            || self.sources.len() == self.sources.capacity()
        {
            self.reserve(self.values.capacity().max(16))?;
        }
        Ok(())
    }
    /// Broadcast the single prepared row to the requested length.
    pub fn repeat(&mut self, size: usize) -> Result<(), Failure> {
        if self.values.len() != 1 {
            return Err(Failure::new(
                Kind::Runtime,
                "a scalar factory requires exactly one prepared row",
            ));
        }
        Self::check_repeat_size(size)?;
        self.values
            .try_reserve(size.saturating_sub(1))
            .map_err(|_| Failure::new(Kind::Memory, "cannot reserve the requested date column"))?;
        self.sources
            .try_reserve(size.saturating_sub(1))
            .map_err(|_| {
                Failure::new(
                    Kind::Memory,
                    "cannot reserve the requested date source metadata",
                )
            })?;
        self.values.resize(size, self.values[0]);
        self.sources.resize(size, self.sources[0]);
        Ok(())
    }
    fn check_repeat_size(size: usize) -> Result<(), Failure> {
        if size
            .checked_mul(std::mem::size_of::<Option<i128>>())
            .is_none_or(|bytes| bytes > isize::MAX as usize)
        {
            return Err(Failure::new(
                Kind::Capacity,
                "requested size exceeds the native column allocation range",
            ));
        }
        Ok(())
    }
    /// Broadcast a calendar factory's one prepared, naive row at final resolution.
    pub fn finish_calendar_repeat(
        mut self,
        size: usize,
        name: PlSmallStr,
        unit: Unit,
        target: Option<&Zone>,
        policy: &Policies,
    ) -> Result<Series, Failure> {
        if size > 1
            && policy.is_scalar()
            && let [Some(wall)] = self.values.as_slice()
            && let [
                Source {
                    zone: 0,
                    instant: false,
                },
            ] = self.sources.as_slice()
            && let Some(offset) = target.map_or(Some(0), Zone::fixed_seconds)
        {
            Self::check_repeat_size(size)?;
            let mut values = Vec::new();
            values.try_reserve_exact(size).map_err(|_| {
                Failure::new(Kind::Memory, "cannot reserve the requested date column")
            })?;
            let instant = *wall - i128::from(offset) * 1_000_000_000;
            let tick = rstimes_core::precision::unit_tick(instant, unit, false)
                .map_err(|error| tick_error(error, 0))?;
            values.resize(size, tick);
            let zone = TimeZone::opt_try_new(target.map(Zone::key))
                .map_err(|error| Failure::new(Kind::Value, error.to_string()))?;
            return Ok(Int64Chunked::from_vec(name, values)
                .into_datetime(super::input::resolution(unit), zone)
                .into_series());
        }
        self.repeat(size)?;
        self.finish(name, Some(unit), target, policy, false)
    }
    /// Intern a fixed source offset and return its row key.
    pub fn offset(&mut self, offset_us: i64) -> Result<usize, Failure> {
        valid_offset_us(offset_us)?;
        if self.offsets.is_empty() {
            if let Some(index) = self
                .zones
                .iter()
                .position(|zone| matches!(zone, SourceZone::Offset(value) if *value == offset_us))
            {
                return Ok(index);
            }
            // Count all zone slots to bound scans even for mixed regional input.
            if self.zones.len() > 8 {
                for (index, zone) in self.zones.iter().enumerate() {
                    if let SourceZone::Offset(value) = zone {
                        self.offsets.insert(*value, index);
                    }
                }
            }
        } else if let Some(&index) = self.offsets.get(&offset_us) {
            return Ok(index);
        }
        let index = self.zones.len();
        if index > 8 {
            self.offsets.insert(offset_us, index);
        }
        self.zones.push(SourceZone::Offset(offset_us));
        Ok(index)
    }
    /// Intern a named source zone and return its row key.
    pub fn region(&mut self, key: &str) -> Result<usize, Failure> {
        if let Some(&index) = self.names.get(key) {
            return Ok(index);
        }
        let zone = Zone::named(key).map_err(|message| Failure::new(Kind::Value, message))?;
        self.zone(zone)
    }
    /// Intern a prepared source zone and return its row key.
    pub fn zone(&mut self, zone: Zone) -> Result<usize, Failure> {
        if let Some(offset) = zone.fixed_seconds() {
            return self.offset(i64::from(offset) * 1_000_000);
        }
        if let Some(&index) = self.names.get(zone.key()) {
            return Ok(index);
        }
        let index = self.zones.len();
        self.names.insert(zone.key().to_owned(), index);
        self.zones.push(SourceZone::Region(zone));
        Ok(index)
    }
    /// Append a missing native date with independent validity.
    pub fn missing(&mut self) {
        self.values.push(None);
        self.sources.push(Source {
            zone: 0,
            instant: false,
        });
    }
    /// Append one valid prepared coordinate and its source metadata.
    pub fn push(&mut self, value: i128, zone: usize, instant: bool, unit: Unit) {
        let row = self.values.len();
        if let Some(common) = self.common {
            if common != zone && self.conflict.is_none() {
                self.conflict = Some(row)
            }
        } else {
            self.common = Some(zone)
        }
        self.unit = self.unit.max(unit);
        self.values.push(Some(value));
        self.sources.push(Source { zone, instant });
    }
    /// Assemble the final typed Series from prepared values.
    pub fn finish(
        mut self,
        name: PlSmallStr,
        requested: Option<Unit>,
        target: Option<&Zone>,
        policy: &Policies,
        truncated: bool,
    ) -> Result<Series, Failure> {
        let unit = requested.unwrap_or(self.unit.max(Unit::Millisecond));
        policy.check_len(self.values.len())?;
        let output_zone = if let Some(target) = target {
            Some(target.key().to_owned())
        } else {
            if let Some(row) = self.conflict {
                return Err(Failure::new(
                    Kind::Value,
                    "valid source timezones differ; pass an explicit common tz target",
                )
                .at(row));
            }
            match self.common.map(|index| &self.zones[index]) {
                None | Some(SourceZone::Naive) => None,
                Some(SourceZone::Region(zone)) => Some(zone.key().to_owned()),
                Some(SourceZone::Offset(offset)) => Some(
                    rstimes_core::zone::etc_gmt::fixed_offset_to_iana(*offset).ok_or_else(|| {
                        Failure::new(
                            Kind::Value,
                            "this source fixed offset cannot be represented by a Polars timezone; pass tz='UTC' or another supported target",
                        )
                    })?,
                ),
            }
        };
        // With no output zone, a target is absent and every present source
        // uses naive coordinates. The original wall tick is already final.
        if output_zone.is_some() {
            let needs_infer = policy.infer()
                && self
                    .values
                    .iter()
                    .zip(&self.sources)
                    .any(|(value, source)| {
                        value.is_some()
                            && !source.instant
                            && match &self.zones[source.zone] {
                                SourceZone::Region(_) => true,
                                SourceZone::Naive => {
                                    target.is_some_and(|zone| zone.fixed_seconds().is_none())
                                }
                                SourceZone::Offset(_) => false,
                            }
                    });
            let mut pending = if needs_infer {
                vec![None; self.values.len()]
            } else {
                Vec::new()
            };
            for (row, (value, source)) in self.values.iter_mut().zip(&self.sources).enumerate() {
                let Some(wall) = *value else { continue };
                if source.instant {
                    continue;
                }
                *value = match &self.zones[source.zone] {
                    SourceZone::Naive => match target {
                        None => Some(wall),
                        Some(zone) => policy
                            .localize(wall, zone, unit, row, self.zones.len(), &mut pending)
                            .map_err(|error| Failure::from(error).at(row))?,
                    },
                    SourceZone::Offset(offset) => Some(wall - i128::from(*offset) * 1000),
                    SourceZone::Region(zone) => policy
                        .localize(wall, zone, unit, row, source.zone, &mut pending)
                        .map_err(|error| Failure::from(error).at(row))?,
                };
            }
            policy.complete(&mut self.values, &pending)?;
        }
        let mut output = PrimitiveChunkedBuilder::<Int64Type>::new(name, self.values.len());
        for (row, value) in self.values.into_iter().enumerate() {
            let tick = value
                .map(|value| {
                    rstimes_core::precision::unit_tick(value, unit, truncated)
                        .map_err(|error| tick_error(error, row))
                })
                .transpose()?;
            output.append_option(tick);
        }
        Ok(output
            .finish()
            .into_datetime(
                super::input::resolution(unit),
                TimeZone::opt_try_new(output_zone)
                    .map_err(|error| Failure::new(Kind::Value, error.to_string()))?,
            )
            .into_series())
    }
}

/// Already completed and validated civil fields; no temporary Python date.
pub fn fields_nanos(fields: [i64; 7], tail: i64) -> Result<i128, Failure> {
    crate::civil::fields_nanos(fields, tail)
        .map_err(|message| Failure::new(Kind::Capacity, message))
}

use rstimes_core::range_generate;
impl From<range_generate::Error> for Failure {
    fn from(error: range_generate::Error) -> Self {
        match error {
            range_generate::Error::Value(message) => Self::new(Kind::Value, message),
            range_generate::Error::Capacity(message) => Self::new(Kind::Capacity, message),
        }
    }
}

fn valid_offset_us(value: i64) -> Result<(), Failure> {
    if crate::precision::valid_offset_us(value) {
        Ok(())
    } else {
        Err(Failure::new(
            Kind::Value,
            "source timezone offset must be strictly between -24 and +24 hours",
        ))
    }
}

// The sink is chosen once, before reading any input. A source key is either
// an interned zone index or a signed offset, never a sentinel for missing data.
pub(crate) trait TextSink {
    type Key;
    fn offset(&mut self, value: i64) -> Result<Self::Key, Failure>;
    fn region(&mut self, key: &str) -> Result<Self::Key, Failure>;
    fn missing(&mut self);
    fn append(&mut self, nanos: i128, source: Option<Self::Key>, unit: Unit);
}

impl TextSink for Rows {
    type Key = usize;
    fn offset(&mut self, value: i64) -> Result<usize, Failure> {
        self.offset(value)
    }
    fn region(&mut self, key: &str) -> Result<usize, Failure> {
        self.region(key)
    }
    fn missing(&mut self) {
        self.missing()
    }
    fn append(&mut self, nanos: i128, source: Option<usize>, unit: Unit) {
        self.push(nanos, source.unwrap_or(0), false, unit);
    }
}

pub(crate) struct DirectTicks {
    values: Vec<i64>,
    validity: Option<MutableBitmap>,
    unit: Unit,
    target_us: i64,
    truncated: bool,
    first_pack_error: Option<Failure>,
}

impl DirectTicks {
    pub(crate) fn prepare(
        len: usize,
        requested: Option<Unit>,
        target: Option<&Zone>,
        naive_only: bool,
        no_regions: bool,
        truncated: bool,
    ) -> Result<Option<Self>, Failure> {
        let Some(unit) = requested else {
            return Ok(None);
        };
        let target_us = match target {
            None if naive_only => 0,
            Some(zone) if no_regions => {
                let Some(seconds) = zone.fixed_seconds() else {
                    return Ok(None);
                };
                i64::from(seconds) * 1_000_000
            }
            _ => return Ok(None),
        };
        let mut values = Vec::new();
        values
            .try_reserve_exact(len)
            .map_err(|_| Failure::new(Kind::Memory, "cannot allocate the date column"))?;
        Ok(Some(Self {
            values,
            validity: None,
            unit,
            target_us,
            truncated,
            first_pack_error: None,
        }))
    }

    pub(crate) fn finish(
        self,
        name: PlSmallStr,
        target: Option<&Zone>,
        policy: &Policies,
    ) -> Result<Series, Failure> {
        policy.check_len(self.values.len())?;
        if let Some(error) = self.first_pack_error {
            return Err(error);
        }
        let validity = self.validity.map(Into::into);
        let zone = TimeZone::opt_try_new(target.map(Zone::key))
            .map_err(|error| Failure::new(Kind::Value, error.to_string()))?;
        Ok(Int64Chunked::from_vec_validity(name, self.values, validity)
            .into_datetime(super::input::resolution(self.unit), zone)
            .into_series())
    }
}

impl TextSink for DirectTicks {
    type Key = i64;
    fn offset(&mut self, value: i64) -> Result<i64, Failure> {
        valid_offset_us(value)?;
        Ok(value)
    }
    fn region(&mut self, key: &str) -> Result<i64, Failure> {
        // Only mode A expressions can reach this point. Validate the name
        // before the caller rejects all aware input, just as Rows::region does.
        Zone::named(key).map_err(|message| Failure::new(Kind::Value, message))?;
        Ok(0)
    }
    fn missing(&mut self) {
        let validity = self.validity.get_or_insert_with(|| {
            let mut builder = MutableBitmap::with_capacity(self.values.capacity());
            builder.extend_constant(self.values.len(), true);
            builder
        });
        validity.push(false);
        self.values.push(0);
    }
    fn append(&mut self, nanos: i128, source: Option<i64>, _: Unit) {
        // Aware rows describe instants relative to their own offset. Only
        // naive walls are localized with the fixed target.
        let instant = nanos - i128::from(source.unwrap_or(self.target_us)) * 1000;
        let tick = rstimes_core::precision::unit_tick(instant, self.unit, self.truncated)
            .unwrap_or_else(|error| {
                self.first_pack_error
                    .get_or_insert_with(|| tick_error(error, self.values.len()));
                0
            });
        self.values.push(tick);
        if let Some(validity) = &mut self.validity {
            validity.push(true);
        }
    }
}

pub(crate) fn read_strings(
    values: &StringChunked,
    mut read: impl FnMut(usize, Option<&str>) -> Result<(), Failure>,
) -> Result<(), Failure> {
    let mut start = 0;
    for chunk in values.downcast_iter() {
        if chunk.null_count() == 0 {
            for (i, value) in chunk.values_iter().enumerate() {
                read(start + i, Some(value))?;
            }
        } else {
            for (i, value) in chunk.iter().enumerate() {
                read(start + i, value)?;
            }
        }
        start += chunk.len();
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn offset_limits_and_index_promotion() {
        let mut rows = Rows::new(Unit::Second);
        for sign in [-1, 1] {
            assert!(valid_offset_us(sign * 86_399_999_999).is_ok());
            let error = rows.offset(sign * 86_400_000_000).err().unwrap();
            assert!(matches!(error.kind, Kind::Value));
        }
        for i in 0..2048 {
            assert_eq!(rows.offset(i).ok(), Some(i as usize + 1));
            assert_eq!(rows.offset(i).ok(), Some(i as usize + 1));
            assert_eq!(rows.offsets.is_empty(), i < 8);
        }
        for i in (0..2048).rev() {
            assert_eq!(rows.offset(i).ok(), Some(i as usize + 1));
        }
        assert_eq!(rows.zones.len(), 2049);
    }

    #[test]
    fn naive_ticks_retain_minimum_and_validity() {
        for unit in [Unit::Nanosecond, Unit::Microsecond] {
            let mut ticks = DirectTicks::prepare(3, Some(unit), None, true, false, false)
                .ok()
                .flatten()
                .unwrap();
            ticks.append(i128::from(i64::MIN) * unit.nanos(), None, unit);
            assert!(ticks.validity.is_none());
            ticks.missing();
            ticks.append(0, None, unit);
            let result = ticks
                .finish("x".into(), None, &Policies::strict())
                .ok()
                .unwrap();
            let values = result.datetime().unwrap().physical();
            assert_eq!(
                values.iter().collect::<Vec<_>>(),
                [Some(i64::MIN), None, Some(0)]
            );
        }
    }

    #[test]
    fn fixed_target_only_localizes_naive_walls_and_defers_pack_errors() {
        let zone = Zone::named("Etc/GMT-2").unwrap();
        let unit = Unit::Nanosecond;
        let prepare = |unit, target, naive, no_regions| {
            DirectTicks::prepare(4, unit, target, naive, no_regions, false)
                .ok()
                .unwrap()
        };
        assert!(prepare(None, None, true, true).is_none());
        assert!(prepare(Some(unit), None, false, true).is_none());
        assert!(prepare(Some(unit), Some(&zone), false, false).is_none());
        let mut ticks = prepare(Some(unit), Some(&zone), false, true).unwrap();
        ticks.append(0, None, unit);
        ticks.append(0, Some(-1_000_000), unit);
        assert_eq!(ticks.values, [-7_200_000_000_000, 1_000_000_000]);
        ticks.append(i128::from(i64::MAX) + 1, Some(0), unit);
        ticks.append(i128::from(i64::MAX) + 2, Some(0), unit);
        assert!(ticks.offset(-86_400_000_000).is_err());
        assert_eq!(
            ticks
                .finish("x".into(), Some(&zone), &Policies::strict())
                .err()
                .unwrap()
                .row,
            Some(2)
        );
    }
}
