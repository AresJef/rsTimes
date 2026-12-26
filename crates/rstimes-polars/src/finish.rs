//! Shared final column assembly: local fields and known instants stay distinct.
use super::zones::Policies;
use crate::epoch::Unit;
use crate::precision::TickError;
use crate::temporal_zone::{Zone, ZoneError};
use polars::prelude::*;
use polars_core::utils::arrow::array::Array;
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
    /// Bounded, already quoted input for a failing row.
    pub preview: Option<String>,
    tick: Option<TickError>,
}
impl Failure {
    /// Create the prepared value from its native inputs.
    pub fn new(kind: Kind, message: impl Into<String>) -> Self {
        Self {
            kind,
            message: Cow::Owned(message.into()),
            row: None,
            preview: None,
            tick: None,
        }
    }
    /// Attach the zero-based row index to this failure.
    pub fn at(mut self, row: usize) -> Self {
        self.row = Some(row);
        self
    }
    /// Attach a bounded native text preview without duplicating the row.
    pub fn with_preview(mut self, preview: String) -> Self {
        self.preview = Some(preview);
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
        let location = self.row.map_or_else(String::new, |row| match self.preview {
            Some(preview) => format!("batch item {row} (input {preview}): "),
            None => format!("batch item {row}: "),
        });
        if let Some(parameter) = parameter {
            super::wire::plan_error(
                entry,
                format_args!("{location}{parameter}: {}", self.message),
            )
        } else {
            super::wire::plan_error(entry, format_args!("{location}{}", self.message))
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
        preview: None,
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

// Most text batches have just one offset. Keep the bounded search on
// contiguous integers, independent of the size and layout of regional rules.
enum OffsetIndex {
    Inline {
        offsets: [i64; 8],
        keys: [usize; 8],
        len: usize,
    },
    Many(HashMap<i64, usize>),
}

impl OffsetIndex {
    fn new() -> Self {
        Self::Inline {
            // Offset validation excludes this value before lookup.
            offsets: [i64::MAX; 8],
            keys: [0; 8],
            len: 0,
        }
    }

    fn intern(&mut self, value: i64, next: usize) -> usize {
        match self {
            Self::Many(index) => *index.entry(value).or_insert(next),
            Self::Inline { offsets, keys, len } => {
                if let Some(slot) = offsets.iter().position(|&offset| offset == value) {
                    return keys[slot];
                }
                if *len < offsets.len() {
                    offsets[*len] = value;
                    keys[*len] = next;
                    *len += 1;
                } else {
                    let mut index = HashMap::with_capacity(*len + 1);
                    index.extend(offsets.iter().copied().zip(keys.iter().copied()));
                    index.insert(value, next);
                    *self = Self::Many(index);
                }
                next
            }
        }
    }
}

/// Compact row coordinates, one distinct zone value and an independent validity.
pub struct Rows {
    broadcast: Option<usize>,
    values: Vec<Option<i128>>,
    sources: Vec<Source>,
    zones: Vec<SourceZone>,
    names: HashMap<String, usize>,
    offsets: OffsetIndex,
    unit: Unit,
    common: Option<usize>,
    conflict: Option<usize>,
}
pub(crate) fn reserved<T>(len: usize) -> Result<Vec<T>, Failure> {
    let mut values = Vec::new();
    values
        .try_reserve_exact(len)
        .map_err(|_| Failure::new(Kind::Memory, "cannot allocate column buffer"))?;
    Ok(values)
}

pub(crate) fn pending_rows(
    len: usize,
) -> Result<Vec<Option<crate::local_infer::Pending>>, Failure> {
    let mut pending = reserved(len)?;
    pending.resize(len, None);
    Ok(pending)
}

pub(crate) fn null_dates(
    name: PlSmallStr,
    len: usize,
    unit: Unit,
    zone: Option<&str>,
) -> Result<Series, Failure> {
    let zone = TimeZone::opt_try_new(zone)
        .map_err(|error| Failure::new(Kind::Value, error.to_string()))?;
    Rows::check_repeat_size(len)?;
    Ok(Series::full_null(
        name,
        len,
        &DataType::Datetime(super::input::resolution(unit), zone),
    ))
}

impl Rows {
    pub(crate) fn numeric(
        values: Vec<Option<i128>>,
        unit: Unit,
        instant: bool,
    ) -> Result<Self, Failure> {
        let mut rows = Self::new(unit);
        rows.sources = reserved(values.len())?;
        rows.sources
            .resize(values.len(), Source { zone: 0, instant });
        rows.values = values;
        Ok(rows)
    }
    /// Create the prepared value from its native inputs.
    pub fn new(unit: Unit) -> Self {
        Self {
            broadcast: None,
            values: Vec::new(),
            sources: Vec::new(),
            zones: vec![SourceZone::Naive],
            names: HashMap::new(),
            offsets: OffsetIndex::new(),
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
            .try_reserve_exact(additional)
            .map_err(|_| Failure::new(Kind::Memory, "cannot allocate the date column"))?;
        self.sources
            .try_reserve_exact(additional)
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
    /// Defer scalar expansion until finish can distinguish independent ticks
    /// from rows requiring positional policies or regional localization.
    pub fn repeat(&mut self, size: usize) -> Result<(), Failure> {
        if self.values.len() != 1 {
            return Err(Failure::new(
                Kind::Runtime,
                "a scalar factory requires exactly one prepared row",
            ));
        }
        Self::check_repeat_size(size)?;
        if size > 1 {
            self.broadcast = Some(size);
            return Ok(());
        }
        self.expand(size)
    }

    fn expand(&mut self, size: usize) -> Result<(), Failure> {
        self.values
            .try_reserve_exact(size.saturating_sub(1))
            .map_err(|_| Failure::new(Kind::Memory, "cannot reserve the requested date column"))?;
        self.sources
            .try_reserve_exact(size.saturating_sub(1))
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
    /// Intern a fixed source offset and return its row key.
    pub fn offset(&mut self, offset_us: i64) -> Result<usize, Failure> {
        valid_offset_us(offset_us)?;
        let next = self.zones.len();
        let index = self.offsets.intern(offset_us, next);
        if index == next {
            self.zones.push(SourceZone::Offset(offset_us));
        }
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
        policy.check_len(self.broadcast.unwrap_or(self.values.len()))?;
        let mut count = None;
        if let Some(size) = self.broadcast {
            if policy.is_scalar() {
                count = Some(size);
            } else {
                self.expand(size)?;
            }
        }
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
                pending_rows(self.values.len())?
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
        drop(self.sources);
        let output = if let Some(size) = count {
            let tick = self.values[0]
                .map(|value| {
                    rstimes_core::precision::unit_tick(value, unit, truncated)
                        .map_err(|error| tick_error(error, 0))
                })
                .transpose()?;
            if let Some(tick) = tick {
                let mut values = Vec::new();
                values.try_reserve_exact(size).map_err(|_| {
                    Failure::new(Kind::Memory, "cannot reserve the requested date column")
                })?;
                values.resize(size, tick);
                Int64Chunked::from_vec(name, values)
            } else {
                Int64Chunked::full_null(name, size)
            }
        } else {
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
            output.finish()
        };
        Ok(output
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

// Only callers that prove a valid input always yields a valid result may
// select Dense. Keep a nullable builder for missing inputs.
pub(super) enum NumericOutput<T: PolarsNumericType> {
    Dense(PlSmallStr, Vec<T::Native>),
    Nullable(PrimitiveChunkedBuilder<T>),
}

impl<T: PolarsNumericType> NumericOutput<T> {
    pub(super) fn new(name: PlSmallStr, len: usize, dense: bool) -> Self {
        if dense {
            Self::Dense(name, Vec::with_capacity(len))
        } else {
            Self::Nullable(PrimitiveChunkedBuilder::new(name, len))
        }
    }

    #[inline]
    pub(super) fn append_value(&mut self, value: T::Native) {
        match self {
            Self::Dense(_, values) => values.push(value),
            Self::Nullable(builder) => builder.append_value(value),
        }
    }

    pub(super) fn append_null(&mut self) {
        match self {
            Self::Nullable(builder) => builder.append_null(),
            Self::Dense(name, values) => {
                // Fail safe if a future operation introduces missing results.
                let mut builder = PrimitiveChunkedBuilder::new(name.clone(), values.capacity());
                for &value in values.iter() {
                    builder.append_value(value);
                }
                builder.append_null();
                *self = Self::Nullable(builder);
            }
        }
    }

    pub(super) fn append_option(&mut self, value: Option<T::Native>) {
        match value {
            Some(value) => self.append_value(value),
            None => self.append_null(),
        }
    }

    pub(super) fn finish(self) -> ChunkedArray<T> {
        match self {
            Self::Dense(name, values) => ChunkedArray::from_vec(name, values),
            Self::Nullable(builder) => builder.finish(),
        }
    }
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
            assert_eq!(matches!(rows.offsets, OffsetIndex::Inline { .. }), i < 8);
        }
        for i in (0..2048).rev() {
            assert_eq!(rows.offset(i).ok(), Some(i as usize + 1));
        }
        assert_eq!(rows.zones.len(), 2049);
    }

    #[test]
    fn promotion_keeps_interleaved_region_keys() {
        let mut rows = Rows::new(Unit::Second);
        let first = rows.offset(0).ok().unwrap();
        let region = rows.region("America/New_York").ok().unwrap();
        for i in 1..8 {
            assert_eq!(rows.offset(i).ok(), Some(i as usize + 2));
        }
        assert!(matches!(rows.offsets, OffsetIndex::Inline { .. }));
        assert_eq!(rows.offset(8).ok(), Some(10));
        assert!(matches!(rows.offsets, OffsetIndex::Many(_)));
        assert_eq!(rows.offset(0).ok(), Some(first));
        assert_eq!(rows.region("America/New_York").ok(), Some(region));
        assert_eq!(rows.offset(7).ok(), Some(9));
        assert!(rows.offset(i64::MAX).is_err());
    }

    #[test]
    fn naive_ticks_retain_minimum_and_validity() {
        for unit in [Unit::Nanosecond, Unit::Microsecond] {
            let mut rows = Rows::new(unit);
            rows.push(i128::from(i64::MIN) * unit.nanos(), 0, false, unit);
            rows.missing();
            rows.push(0, 0, false, unit);
            let result = rows
                .finish("x".into(), Some(unit), None, &Policies::strict(), false)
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
    fn fixed_target_only_localizes_naive_walls() {
        let zone = Zone::named("Etc/GMT-2").unwrap();
        let unit = Unit::Nanosecond;
        let mut rows = Rows::new(unit);
        let source = rows.offset(-1_000_000).ok().unwrap();
        rows.push(0, 0, false, unit);
        rows.push(0, source, false, unit);
        let result = rows
            .finish(
                "x".into(),
                Some(unit),
                Some(&zone),
                &Policies::strict(),
                false,
            )
            .ok()
            .unwrap();
        let values = result.datetime().unwrap().physical();
        assert_eq!(
            values.iter().collect::<Vec<_>>(),
            [Some(-7_200_000_000_000), Some(1_000_000_000)]
        );
    }
}
