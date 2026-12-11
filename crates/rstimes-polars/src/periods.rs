//! Calendar boundaries and grid/Snap/fraction operations on native columns.
use super::finish::{Failure, Kind};
use crate::epoch::Unit;
use crate::period::{Period, Snap};
use crate::temporal_zone::Zone;
use polars::prelude::*;
use rstimes_core::zone::regional::{self, SnapCache};
use serde::{Deserialize, Serialize};
const DAY: i128 = 86_400_000_000_000;
impl From<crate::period::Error> for Failure {
    fn from(error: crate::period::Error) -> Self {
        match error {
            crate::period::Error::Value(message) => Self::new(Kind::Value, message),
            crate::period::Error::Capacity(message) => Self::new(Kind::Capacity, message),
            crate::period::Error::Internal(message) => Self::new(Kind::Runtime, message),
        }
    }
}
#[derive(Clone, Copy, Serialize, Deserialize)]
/// Operation selector for the prepared batch.
pub enum Operation {
    /// Select boundary processing.
    Boundary {
        /// Prepared period for this operation.
        period: Period,
        /// Prepared mode for this operation.
        mode: u8,
        /// Prepared query for this operation.
        query: bool,
    },
    /// Select round processing.
    Round {
        #[serde(with = "crate::serde_values::signed_128")]
        /// Prepared step for this operation.
        step: i128,
        /// Prepared mode for this operation.
        mode: u8,
    },
    /// Select snap processing.
    Snap(Period),
    /// Select fsp processing.
    Fsp(i64),
}
#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
/// Versioned prepared period operation and its public error entry.
pub struct Spec {
    /// Accepted version of this plugin payload.
    pub version: u8,
    /// Prepared operation selector.
    pub operation: Operation,
    /// Public entry used in diagnostics.
    pub entry: String,
}
fn meta(source: &Field, spec: &Spec) -> Result<Field, Failure> {
    if spec.version != crate::wire::VERSION {
        return Err(Failure::new(
            Kind::Value,
            "unsupported period preparation version",
        ));
    }
    let valid_period = |period, clock| match period {
        Period::NamedMonth(value) => (1..=12).contains(&value),
        Period::NamedWeekday(value) => clock && (0..=6).contains(&value),
        Period::Tick(value) => {
            clock
                && [
                    1,
                    1000,
                    1_000_000,
                    1_000_000_000,
                    60_000_000_000,
                    3_600_000_000_000,
                ]
                .contains(&value)
        }
        Period::Day => clock,
        _ => true,
    };
    let valid = match spec.operation {
        Operation::Boundary { period, mode, .. } => mode <= 3 && valid_period(period, mode >= 2),
        Operation::Snap(period) => valid_period(period, true),
        Operation::Round { step, mode } => step > 0 && mode <= 2,
        Operation::Fsp(precision) => (0..=9).contains(&precision),
    };
    if !valid {
        return Err(Failure::new(
            Kind::Value,
            "invalid prepared period/grid/fractional role",
        ));
    }
    let query = matches!(spec.operation, Operation::Boundary { query: true, .. });
    let dtype = match source.dtype() {
        DataType::Datetime(_, _) => {
            if query {
                DataType::Boolean
            } else {
                source.dtype().clone()
            }
        }
        DataType::Date if !matches!(spec.operation, Operation::Boundary { .. }) => {
            DataType::Datetime(TimeUnit::Milliseconds, None)
        }
        _ => {
            return Err(Failure::new(
                Kind::Type,
                "requires a Datetime source; use parse/fromdate first",
            ));
        }
    };
    Ok(Field::new(source.name().clone(), dtype))
}
fn aligned(value: i128, unit: Unit, end: bool) -> Result<i128, Failure> {
    crate::period::align(value, unit.nanos(), end).map_err(Failure::from)
}
fn edge(
    bounds: (i128, i128),
    end: bool,
    clock: bool,
    source: (i128, i128),
    zone: Option<&Zone>,
    unit: Unit,
) -> Result<Option<i128>, Failure> {
    let (lower, upper) = bounds;
    let fixed = zone.map_or(Some(0), Zone::fixed_seconds);
    if let Some(offset) = fixed {
        let offset = i128::from(offset) * 1_000_000_000;
        let wall = if end { upper - 1 } else { lower };
        let value = aligned(wall - offset, unit, end)?;
        return Ok((lower..upper).contains(&(value + offset)).then_some(value));
    }
    let zone = zone.ok_or_else(|| Failure::new(Kind::Runtime, "missing period region"))?;
    Ok(regional::boundary(
        bounds,
        end,
        clock,
        || Ok(Some(source.1 - source.0)),
        zone,
        unit.nanos(),
    )?
    .map(|value| value.instant))
}
fn point(
    operation: Operation,
    wall: i128,
    source: i128,
    zone: Option<&Zone>,
    unit: Unit,
    snap: &mut Option<(Snap, SnapCache)>,
) -> Result<Option<i128>, Failure> {
    Ok(match operation {
        Operation::Boundary {
            period,
            mode,
            query,
        } => {
            let (lower, upper) = period.bounds(wall)?;
            let end = mode % 2 == 1;
            if mode < 2 {
                let day = (if end { upper - 1 } else { lower }).div_euclid(DAY);
                let target = day * DAY + wall.rem_euclid(DAY);
                Some(if target == wall {
                    source
                } else {
                    match zone {
                        None => target,
                        Some(zone) => {
                            if let Some(offset) = zone.fixed_seconds() {
                                target - i128::from(offset) * 1_000_000_000
                            } else {
                                regional::automatic(target, source, wall, zone)?
                            }
                        }
                    }
                })
            } else {
                if query {
                    if !(lower..upper).contains(&wall) {
                        return Ok(None);
                    }
                    let edge_day = (if end { upper - 1 } else { lower }).div_euclid(DAY);
                    let source_day = wall.div_euclid(DAY);
                    if source_day != edge_day
                        && (zone.is_none_or(|zone| zone.fixed_seconds().is_some())
                            || (source_day - edge_day).abs() > 2)
                    {
                        return Ok(None);
                    }
                }
                edge(
                    (lower, upper),
                    end,
                    period.clock(),
                    (source, wall),
                    zone,
                    unit,
                )?
            }
        }
        Operation::Round { step, mode } => {
            let target = crate::period::rounded(wall, step, mode)?;
            Some(if target == wall {
                source
            } else {
                match zone {
                    None => target,
                    Some(zone) => {
                        if let Some(offset) = zone.fixed_seconds() {
                            target - i128::from(offset) * 1_000_000_000
                        } else {
                            regional::rounded(target, source, step, mode, zone)?.instant
                        }
                    }
                }
            })
        }
        Operation::Snap(_) => {
            let (spec, cache) = snap
                .as_mut()
                .ok_or_else(|| Failure::new(Kind::Runtime, "Snap preparation was lost"))?;
            Some(match zone.map_or(Some(0), Zone::fixed_seconds) {
                Some(seconds) => regional::fixed_snap(
                    *spec,
                    wall,
                    source,
                    i128::from(seconds) * 1_000_000_000,
                    unit.nanos(),
                )?,
                None => {
                    regional::snap(
                        *spec,
                        wall,
                        source,
                        zone.ok_or_else(|| Failure::new(Kind::Runtime, "missing Snap region"))?,
                        unit.nanos(),
                        cache,
                    )?
                    .instant
                }
            })
        }
        // Every supported IANA/fixed offset is an integer number of seconds.
        // Truncating within this real second needs no civil/DST conversion.
        Operation::Fsp(precision) => {
            let step = 10i128.pow((9 - precision) as u32);
            Some(source.div_euclid(step) * step)
        }
    })
}
fn no_op(operation: Operation, unit: Unit) -> bool {
    let fine = |step| step <= unit.nanos() && unit.nanos() % step == 0 && 1_000_000_000 % step == 0;
    match operation {
        Operation::Boundary {
            period: Period::Tick(step),
            mode,
            ..
        } if mode >= 2 => fine(step),
        Operation::Snap(Period::Tick(step)) => fine(step),
        Operation::Round { step, .. } => fine(step),
        Operation::Fsp(precision) => fine(10i128.pow((9 - precision) as u32)),
        _ => false,
    }
}

fn finish_dates(dates: Int64Chunked, field: Field) -> Result<Series, Failure> {
    let DataType::Datetime(resolution, zone) = field.dtype else {
        return Err(Failure::new(Kind::Runtime, "invalid period output schema"));
    };
    Ok(dates.into_datetime(resolution, zone).into_series())
}

fn snap_grid(
    source: &Series,
    grid: crate::period::SnapGrid,
    field: Field,
) -> Result<Series, Failure> {
    let mut dates = PrimitiveChunkedBuilder::<Int64Type>::new(source.name().clone(), source.len());
    let push = |row, tick: Option<i64>| -> Result<(), Failure> {
        let target = tick
            .map(|tick| {
                i64::try_from(grid.nearest(tick)).map_err(|_| {
                    Failure::new(
                        Kind::Capacity,
                        "Snap result exceeds the current unit capacity; use as_unit explicitly",
                    )
                    .at(row)
                })
            })
            .transpose()?;
        dates.append_option(target);
        Ok(())
    };
    super::input::visit_ticks(source, push)?;
    finish_dates(dates.finish(), field)
}
/// Run the prepared operation on native Series without Python objects.
pub fn execute(source: &Series, spec: &Spec) -> Result<Series, Failure> {
    let field = meta(
        &Field::new(source.name().clone(), source.dtype().clone()),
        spec,
    )?;
    let (unit, name) = match source.dtype() {
        DataType::Datetime(unit, zone) => (super::input::epoch_unit(*unit), zone.as_ref()),
        DataType::Date => (Unit::Millisecond, None),
        _ => return Err(Failure::new(Kind::Runtime, "validated date dtype was lost")),
    };
    let query = matches!(spec.operation, Operation::Boundary { query: true, .. });
    let unchanged = no_op(spec.operation, unit);
    if unchanged && !query && matches!(source.dtype(), DataType::Datetime(_, _)) {
        return Ok(source.clone());
    }
    let zone = if unchanged || matches!(spec.operation, Operation::Fsp(_)) {
        None
    } else {
        name.map(|key| Zone::named(key.as_str()))
            .transpose()
            .map_err(|m| Failure::new(Kind::Value, m))?
    };
    if let Operation::Fsp(precision) = spec.operation
        && matches!(source.dtype(), DataType::Datetime(_, _))
    {
        let step = (10_i128.pow((9 - precision) as u32) / unit.nanos()) as i64;
        // Finer/equal requests already returned through no_op above.
        debug_assert!(step > 0);
        let mut dates =
            PrimitiveChunkedBuilder::<Int64Type>::new(source.name().clone(), source.len());
        super::input::visit_ticks(source, |row, value| {
            let value = value
                .map(|tick| {
                    tick.checked_sub(tick.rem_euclid(step)).ok_or_else(|| {
                        Failure::new(
                    Kind::Capacity,
                    "period result exceeds the current unit capacity; use as_unit explicitly",
                ).at(row)
                    })
                })
                .transpose()?;
            dates.append_option(value);
            Ok(())
        })?;
        return finish_dates(dates.finish(), field);
    }
    if let Operation::Snap(period) = spec.operation
        && let Some(offset) = zone.as_ref().map_or(Some(0), Zone::fixed_seconds)
        && let Some(grid) =
            Snap::new(period).grid(i128::from(offset) * 1_000_000_000, unit.nanos())?
    {
        return snap_grid(source, grid, field);
    }
    let mut dates = PrimitiveChunkedBuilder::<Int64Type>::new(
        source.name().clone(),
        if query { 0 } else { source.len() },
    );
    let mut flags =
        BooleanChunkedBuilder::new(source.name().clone(), if query { source.len() } else { 0 });
    let mut snap = match spec.operation {
        Operation::Snap(period) => Some((Snap::new(period), SnapCache::new(true))),
        _ => None,
    };
    let mut push = |row: usize, source: Option<i128>| -> Result<(), Failure> {
        let Some(source) = source else {
            if query {
                flags.append_value(false)
            } else {
                dates.append_null()
            }
            return Ok(());
        };
        if unchanged {
            if query {
                flags.append_value(true)
            } else {
                dates.append_value(
                    crate::precision::epoch_tick(source, unit.nanos(), false)
                        .map_err(|_| Failure::new(Kind::Capacity, "date capacity exceeded"))?,
                )
            }
            return Ok(());
        }
        let wall = zone
            .as_ref()
            .map_or(Ok(source), |zone| zone.wall(source))
            .map_err(|e| Failure::from(e).at(row))?;
        if let Operation::Boundary {
            period,
            mode,
            query: true,
        } = spec.operation
            && mode < 2
        {
            let (lower, upper) = period.bounds(wall)?;
            let day = (if mode % 2 == 1 { upper - 1 } else { lower }).div_euclid(DAY);
            flags.append_value(day == wall.div_euclid(DAY));
            return Ok(());
        }
        let target = point(spec.operation, wall, source, zone.as_ref(), unit, &mut snap)
            .map_err(|e| e.at(row))?;
        if query {
            flags.append_value(target == Some(source));
        } else {
            let target = target.ok_or_else(|| {
                Failure::new(
                    Kind::Value,
                    "the requested period has no existing representable local time",
                )
                .at(row)
            })?;
            let value =
                crate::precision::epoch_tick(target, unit.nanos(), false).map_err(|e| match e {
                    crate::precision::TickError::Precision => Failure::new(
                        Kind::Value,
                        "result precision does not fit the current unit; use as_unit explicitly",
                    )
                    .at(row),
                    crate::precision::TickError::Capacity => Failure::new(
                        Kind::Capacity,
                        "period result exceeds the current unit capacity; use as_unit explicitly",
                    )
                    .at(row),
                })?;
            dates.append_value(value);
        }
        Ok(())
    };
    super::input::visit_nanos(source, &mut push)?;
    if query {
        Ok(flags.finish().into_series())
    } else {
        finish_dates(dates.finish(), field)
    }
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
/// Plugin options deserialized from the SDK kwargs.
pub struct Options {
    prepared: Spec,
}
/// Infer the output field from input fields and validated plugin arguments.
pub fn output_field(fields: &[Field], kwargs: Options) -> PolarsResult<Field> {
    polars_ensure!(fields.len()==1,InvalidOperation:"period operations require one source");
    let spec = kwargs.prepared;
    meta(&fields[0], &spec).map_err(|e| e.polars(&spec.entry))
}
/// Evaluate the period expression on native Series.
pub fn pldt_period(inputs: &[Series], kwargs: Options) -> PolarsResult<Series> {
    polars_ensure!(inputs.len()==1,InvalidOperation:"period operations require one source");
    let spec = kwargs.prepared;
    execute(&inputs[0], &spec).map_err(|e| e.polars(&spec.entry))
}
