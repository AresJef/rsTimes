//! Shared final column assembly: local fields and known instants stay distinct.
use super::zones::Policies;
use crate::epoch::Unit;
use crate::precision::TickError;
use crate::temporal_zone::{Zone, ZoneError};
use polars::prelude::*;
use pyo3::prelude::*;
use std::borrow::Cow;
use std::collections::HashMap;

#[derive(Clone, Copy)]
pub(super) enum Kind {
    Type,
    Value,
    Capacity,
    Runtime,
    Parse,
    Memory,
}

pub(super) struct Failure {
    pub(super) kind: Kind,
    pub(super) message: Cow<'static, str>,
    pub(super) row: Option<usize>,
    tick: Option<TickError>,
}
impl Failure {
    pub(super) fn new(kind: Kind, message: impl Into<String>) -> Self {
        Self {
            kind,
            message: Cow::Owned(message.into()),
            row: None,
            tick: None,
        }
    }
    pub(super) fn at(mut self, row: usize) -> Self {
        self.row = Some(row);
        self
    }
    pub(super) fn python(self, py: Python<'_>, entry: &str) -> PyErr {
        self.python_parameter(py, entry, None)
    }
    #[cold]
    pub(super) fn python_as_unit(mut self, py: Python<'_>, entry: &str, unit: Unit) -> PyErr {
        let Some(tick) = self.tick else {
            return self.python(py, "Pldt");
        };
        let unit = unit.name();
        self.message = Cow::Owned(match tick {
            TickError::Precision => format!(
                "precision cannot be preserved in '{unit}'; keep the source unit or pass round_ok=True to round toward the earlier tick"
            ),
            TickError::Capacity => format!(
                "date exceeds the capacity of '{unit}'; keep the source unit or choose a coarser supported unit"
            ),
        });
        self.python(py, entry)
    }
    pub(super) fn python_parameter(
        self,
        py: Python<'_>,
        entry: &str,
        parameter: Option<&str>,
    ) -> PyErr {
        let message = self.message.into_owned();
        let error = match self.kind {
            Kind::Type => crate::error_context::type_error(message),
            Kind::Value => crate::error_context::value_error(message),
            Kind::Capacity => crate::error_context::overflow(message),
            Kind::Runtime => crate::error_context::runtime(message),
            Kind::Parse => crate::error_context::domain(py, "ParseError", message),
            Kind::Memory => pyo3::exceptions::PyMemoryError::new_err(message),
        };
        if let Some(row) = self.row {
            let location = format!("{}[{row}]", parameter.unwrap_or("data"));
            crate::error_context::location(py, error, entry, &location)
        } else {
            crate::error_context::location(py, error, entry, parameter.unwrap_or("arguments"))
        }
    }
    pub(super) fn polars(self, entry: &str) -> PolarsError {
        self.polars_parameter(entry, None)
    }
    pub(super) fn polars_parameter(self, entry: &str, parameter: Option<&str>) -> PolarsError {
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
        };
        Self::new(kind, value.to_string())
    }
}

/// Construct the original selected-unit failure after earlier phases succeed.
pub(super) fn tick_error(error: TickError, row: usize) -> Failure {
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
pub(super) struct Rows {
    values: Vec<Option<i128>>,
    sources: Vec<Source>,
    zones: Vec<SourceZone>,
    names: HashMap<String, usize>,
    unit: Unit,
    common: Option<usize>,
    conflict: Option<usize>,
}
impl Rows {
    pub(super) fn new(unit: Unit) -> Self {
        Self {
            values: Vec::new(),
            sources: Vec::new(),
            zones: vec![SourceZone::Naive],
            names: HashMap::new(),
            unit,
            common: None,
            conflict: None,
        }
    }
    pub(super) fn include_unit(&mut self, unit: Unit) {
        self.unit = self.unit.max(unit);
    }
    /// Typed source metadata survives empty/all-missing input without a scan.
    pub(super) fn inherit_zone(&mut self, zone: usize) {
        self.common = Some(zone);
    }
    pub(super) fn reserve(&mut self, additional: usize) -> Result<(), Failure> {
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
    pub(super) fn ensure_one(&mut self) -> Result<(), Failure> {
        if self.values.len() == self.values.capacity()
            || self.sources.len() == self.sources.capacity()
        {
            self.reserve(self.values.capacity().max(16))?;
        }
        Ok(())
    }
    pub(super) fn repeat(&mut self, size: usize) -> Result<(), Failure> {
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
    pub(super) fn finish_calendar_repeat(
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
            let tick = crate::precision::epoch_tick(instant, unit.nanos(), false)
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
    pub(super) fn offset(&mut self, offset_us: i64) -> Result<usize, Failure> {
        if !crate::precision::valid_offset_us(offset_us) {
            return Err(Failure::new(
                Kind::Value,
                "source timezone offset must be strictly between -24 and +24 hours",
            ));
        }
        if let Some(index) = self
            .zones
            .iter()
            .position(|zone| matches!(zone,SourceZone::Offset(value) if *value==offset_us))
        {
            return Ok(index);
        }
        let index = self.zones.len();
        self.zones.push(SourceZone::Offset(offset_us));
        Ok(index)
    }
    pub(super) fn region(&mut self, key: &str) -> Result<usize, Failure> {
        if let Some(&index) = self.names.get(key) {
            return Ok(index);
        }
        let zone = Zone::named(key).map_err(|message| Failure::new(Kind::Value, message))?;
        self.zone(zone)
    }
    pub(super) fn zone(&mut self, zone: Zone) -> Result<usize, Failure> {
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
    pub(super) fn missing(&mut self) {
        self.values.push(None);
        self.sources.push(Source {
            zone: 0,
            instant: false,
        });
    }
    pub(super) fn push(&mut self, value: i128, zone: usize, instant: bool, unit: Unit) {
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
    pub(super) fn finish(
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
                Some(SourceZone::Offset(offset)) => {
                    if *offset == 0 {
                        Some("UTC".into())
                    } else {
                        if offset % 3_600_000_000 != 0 {
                            return Err(Failure::new(
                                Kind::Value,
                                "this source fixed offset cannot be represented by a Polars timezone; pass tz='UTC' or another supported target",
                            ));
                        }
                        let key = format!(
                            "Etc/GMT{}{}",
                            if *offset > 0 { "-" } else { "+" },
                            offset.unsigned_abs() / 3_600_000_000
                        );
                        Zone::named(&key).map_err(|message| Failure::new(Kind::Value, message))?;
                        Some(key)
                    }
                }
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
                    crate::precision::epoch_tick(value, unit.nanos(), truncated)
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
pub(super) fn fields_nanos(fields: [i64; 7], tail: i64) -> Result<i128, Failure> {
    crate::civil::fields_nanos(fields, tail)
        .map_err(|message| Failure::new(Kind::Capacity, message))
}
