//! Calendar boundaries and grid/Snap/fraction operations on native columns.
use super::finish::{Failure, Kind};
use crate::epoch::Unit;
use crate::opcodes as op;
use crate::period::{BoundaryGrid, Driver, Operation as CoreOperation, Period, Snap};
use crate::temporal_zone::Zone;
use polars::prelude::*;
use serde::{Deserialize, Serialize};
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

// Keep the signed-128 plugin wire format in the Polars adapter.
impl From<Operation> for CoreOperation {
    fn from(operation: Operation) -> Self {
        match operation {
            Operation::Boundary {
                period,
                mode,
                query,
            } => Self::Boundary {
                period,
                mode,
                query,
            },
            Operation::Round { step, mode } => Self::Round { step, mode },
            Operation::Snap(period) => Self::Snap(period),
            Operation::Fsp(precision) => Self::Fsp(precision),
        }
    }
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
        Operation::Boundary { period, mode, .. } => {
            mode <= op::BOUNDARY_END && valid_period(period, mode >= op::BOUNDARY_START)
        }
        Operation::Snap(period) => valid_period(period, true),
        Operation::Round { step, mode } => step > 0 && mode <= op::ROUNDING_FLOOR,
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
fn no_op(operation: Operation, unit: Unit) -> bool {
    let fine = |step| step <= unit.nanos() && unit.nanos() % step == 0 && 1_000_000_000 % step == 0;
    match operation {
        Operation::Boundary {
            period: Period::Tick(step),
            mode,
            ..
        } if mode >= op::BOUNDARY_START => fine(step),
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

fn tick_grid(
    source: &Series,
    transform: impl Fn(i64) -> i128,
    capacity: &'static str,
    field: Field,
) -> Result<Series, Failure> {
    let mut dates = PrimitiveChunkedBuilder::<Int64Type>::new(source.name().clone(), source.len());
    let push = |row, tick: Option<i64>| -> Result<(), Failure> {
        let target = tick
            .map(|tick| {
                i64::try_from(transform(tick))
                    .map_err(|_| Failure::new(Kind::Capacity, capacity).at(row))
            })
            .transpose()?;
        dates.append_option(target);
        Ok(())
    };
    super::input::visit_ticks(source, push)?;
    finish_dates(dates.finish(), field)
}
fn output_tick(target: Option<i128>, unit: Unit, row: usize) -> Result<i64, Failure> {
    let target = target.ok_or_else(|| {
        Failure::new(
            Kind::Value,
            "the requested period has no existing representable local time",
        )
        .at(row)
    })?;
    crate::precision::unit_tick(target, unit, false).map_err(|e| match e {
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
    })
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
    let fixed_ns = zone
        .as_ref()
        .map_or(Some(0), Zone::fixed_seconds)
        .map(|s| i128::from(s) * 1_000_000_000);
    if !unchanged
        && let Some(offset) = fixed_ns
        && let Operation::Boundary {
            period: period @ (Period::Year | Period::Quarter | Period::Month | Period::Week),
            mode: mode @ (op::BOUNDARY_START | op::BOUNDARY_END),
            query,
        } = spec.operation
    {
        let resolve = |wall, row| {
            crate::period::fixed_boundary(
                period,
                mode == op::BOUNDARY_END,
                offset,
                unit.nanos(),
                wall,
            )
            .map_err(|error| Failure::from(error).at(row))
        };
        if query {
            let mut flags = BooleanChunkedBuilder::new(source.name().clone(), source.len());
            let mut cached = None;
            super::input::visit_nanos(source, |row, value| {
                let Some(instant) = value else {
                    flags.append_value(false);
                    return Ok(());
                };
                let wall = instant + offset;
                let point = match cached {
                    Some(((lower, upper), point)) if (lower..upper).contains(&wall) => point,
                    _ => {
                        let boundary = resolve(wall, row)?;
                        cached = Some(boundary);
                        boundary.1
                    }
                };
                flags.append_value(point == Some(instant));
                Ok(())
            })?;
            return Ok(flags.finish().into_series());
        }
        let mut dates =
            PrimitiveChunkedBuilder::<Int64Type>::new(source.name().clone(), source.len());
        let mut cached = None;
        super::input::visit_nanos(source, |row, value| {
            let Some(instant) = value else {
                dates.append_null();
                return Ok(());
            };
            let wall = instant + offset;
            let tick = match cached {
                Some(((lower, upper), tick)) if (lower..upper).contains(&wall) => tick,
                _ => {
                    let (bounds, point) = resolve(wall, row)?;
                    let tick = output_tick(point, unit, row)?;
                    cached = Some((bounds, tick));
                    tick
                }
            };
            dates.append_value(tick);
            Ok(())
        })?;
        return finish_dates(dates.finish(), field);
    }
    if let Some(offset) = fixed_ns
        && let Some(grid) = BoundaryGrid::new(spec.operation.into(), offset, unit.nanos())
    {
        return tick_grid(
            source,
            |tick| grid.apply(tick),
            "period result exceeds the current unit capacity; use as_unit explicitly",
            field,
        );
    }
    if let Operation::Round { step, mode } = spec.operation
        && matches!(source.dtype(), DataType::Datetime(_, _))
        && let Some(offset) = fixed_ns
        && let Some(grid) = crate::period::RoundGrid::new(step, mode, offset, unit.nanos())
    {
        return tick_grid(
            source,
            |tick| grid.apply(tick),
            "period result exceeds the current unit capacity; use as_unit explicitly",
            field,
        );
    }
    if let Operation::Snap(period) = spec.operation
        && let Some(offset) = fixed_ns
        && let Some(grid) = Snap::new(period).grid(offset, unit.nanos())?
    {
        return tick_grid(
            source,
            |tick| grid.nearest(tick),
            "Snap result exceeds the current unit capacity; use as_unit explicitly",
            field,
        );
    }
    let mut dates = PrimitiveChunkedBuilder::<Int64Type>::new(
        source.name().clone(),
        if query { 0 } else { source.len() },
    );
    let mut flags =
        BooleanChunkedBuilder::new(source.name().clone(), if query { source.len() } else { 0 });
    let mut driver = Driver::new(spec.operation.into(), unit.nanos(), fixed_ns, zone, true)?;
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
                    crate::precision::unit_tick(source, unit, false)
                        .map_err(|_| Failure::new(Kind::Capacity, "date capacity exceeded"))?,
                )
            }
            return Ok(());
        }
        let target = driver
            .point(source)
            .map_err(|error| Failure::from(error).at(row))?;
        if query {
            flags.append_value(target == Some(source));
        } else {
            let value = output_tick(target, unit, row)?;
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

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn invalid_boundary_ticks_preserve_failure_kind_and_row() {
        for (target, kind, message) in [
            (None, Kind::Value, "no existing"),
            (Some(1), Kind::Value, "precision"),
            (
                Some((i128::from(i64::MAX) + 1) * 1000),
                Kind::Capacity,
                "capacity",
            ),
        ] {
            let failure = output_tick(target, Unit::Microsecond, 3).unwrap_err();
            assert_eq!(failure.row, Some(3));
            assert_eq!(
                std::mem::discriminant(&failure.kind),
                std::mem::discriminant(&kind)
            );
            assert!(failure.message.contains(message));
        }
    }
}
