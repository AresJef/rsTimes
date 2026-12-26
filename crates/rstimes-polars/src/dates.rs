//! Dedicated date sources preserve local fields independently of final capacity.
use super::finish::{Failure, Kind, Rows};
use super::input::optional_factory_unit as unit;
use super::zones::Policies;
use crate::epoch::Unit;
use crate::temporal_zone::{Zone, ZoneData};
use polars::prelude::*;
use serde::Deserialize;
const NS_DAY: i128 = 86_400_000_000_000;
#[derive(Clone, Copy, Deserialize)]
#[serde(rename_all = "lowercase")]
/// Operation selector for the prepared batch.
pub enum Operation {
    /// Select date processing.
    Date,
    /// Select datetime processing.
    Datetime,
}
impl Operation {
    /// Report the public operation name for failure context.
    pub fn entry(self) -> &'static str {
        match self {
            Self::Date => "Pldt.fromdate",
            Self::Datetime => "Pldt.fromdatetime",
        }
    }
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
/// Plugin options deserialized from the SDK kwargs.
pub struct Options {
    version: u8,
    operation: Operation,
    unit: Option<String>,
    target: Option<ZoneData>,
    policy: Policies,
    mask_scalar: bool,
}
fn meta(
    source: &DataType,
    operation: Operation,
    requested: Option<Unit>,
    target: Option<&str>,
) -> Result<(Unit, Option<TimeZone>), Failure> {
    let (source_unit, zone) = match source {
        DataType::Datetime(value, zone) => (super::input::epoch_unit(*value), zone.clone()),
        DataType::Date if matches!(operation, Operation::Date) => (Unit::Millisecond, None),
        DataType::Null => (Unit::Millisecond, None),
        _ => {
            return Err(Failure::new(
                Kind::Type,
                match operation {
                    Operation::Date => "fromdate requires Date/Datetime input",
                    Operation::Datetime => {
                        "fromdatetime requires Datetime input, not Date/text/numbers"
                    }
                },
            ));
        }
    };
    let output = if let Some(target) = target {
        TimeZone::opt_try_new(Some(target))
            .map_err(|error| Failure::new(Kind::Value, error.to_string()))?
    } else if matches!(operation, Operation::Date) {
        None
    } else {
        zone
    };
    Ok((requested.unwrap_or(source_unit), output))
}
/// Infer the output field from input fields and validated plugin arguments.
pub fn output_field(fields: &[Field], kwargs: Options) -> PolarsResult<Field> {
    crate::wire::plan_ensure!(
        kwargs.operation.entry(),
        kwargs.version == crate::wire::VERSION && !fields.is_empty() && fields.len() <= 2,
        "invalid named date preparation"
    );
    if let Some(mask) = fields.get(1) {
        crate::wire::plan_ensure!(
            kwargs.operation.entry(),
            mask.dtype() == &DataType::Boolean,
            "ambiguous Expr requires Boolean"
        )
    }
    let requested =
        unit(kwargs.unit.as_deref()).map_err(|error| error.polars(kwargs.operation.entry()))?;
    let (unit, zone) = meta(
        fields[0].dtype(),
        kwargs.operation,
        requested,
        kwargs.target.as_ref().map(|zone| zone.key.as_str()),
    )
    .map_err(|error| error.polars(kwargs.operation.entry()))?;
    Ok(Field::new(
        fields[0].name().clone(),
        DataType::Datetime(super::input::resolution(unit), zone),
    ))
}
/// Produce the typed date result from a native source column.
pub fn column(
    source: &Series,
    operation: Operation,
    requested: Option<Unit>,
    target: Option<&Zone>,
    policy: &Policies,
) -> Result<Series, Failure> {
    let (chosen, output_zone) = meta(source.dtype(), operation, requested, target.map(Zone::key))?;
    policy.check_len(source.len())?;
    if matches!(operation, Operation::Datetime) && target.is_none() {
        return super::input::column(
            source,
            super::input::NativeOptions {
                requested: Some(chosen),
                target: None,
                policy,
                copy: false,
                round_ok: false,
            },
        );
    }
    if source.dtype() == &DataType::Null {
        return Ok(Series::full_null(
            source.name().clone(),
            source.len(),
            &DataType::Datetime(super::input::resolution(chosen), output_zone),
        ));
    }
    let original = match source.dtype() {
        DataType::Datetime(value, _) => super::input::epoch_unit(*value),
        _ => Unit::Millisecond,
    };
    let source_zone = if source.null_count() == source.len() {
        None
    } else {
        match source.dtype() {
            DataType::Datetime(_, Some(zone)) => Some(
                Zone::named(zone.as_str()).map_err(|message| Failure::new(Kind::Value, message))?,
            ),
            _ => None,
        }
    };
    let mut rows = Rows::new(original);
    rows.reserve(source.len())?;
    let mut push = |row, value: Option<i128>| -> Result<(), Failure> {
        if let Some(mut wall) = value {
            if let Some(zone) = &source_zone {
                wall = zone
                    .wall(wall)
                    .map_err(|error| Failure::from(error).at(row))?
            }
            if matches!(operation, Operation::Date) {
                wall = date_floor(wall).map_err(|error| error.at(row))?
            }
            rows.push(wall, 0, false, original);
        } else {
            rows.missing()
        }
        Ok(())
    };
    match source.dtype() {
        DataType::Date => {
            for (row, value) in source
                .date()
                .map_err(|error| Failure::new(Kind::Type, error.to_string()))?
                .physical()
                .iter()
                .enumerate()
            {
                push(row, value.map(|value| i128::from(value) * NS_DAY))?
            }
        }
        DataType::Datetime(_, _) => {
            for (row, value) in source
                .datetime()
                .map_err(|error| Failure::new(Kind::Type, error.to_string()))?
                .physical()
                .iter()
                .enumerate()
            {
                push(row, value.map(|value| i128::from(value) * original.nanos()))?
            }
        }
        _ => return Err(Failure::new(Kind::Runtime, "validated date dtype was lost")),
    }
    rows.finish(source.name().clone(), Some(chosen), target, policy, false)
}
/// Evaluate the dates expression on native Series.
pub fn pldt_dates(inputs: &[Series], kwargs: Options) -> PolarsResult<Series> {
    crate::wire::plan_ensure!(
        kwargs.operation.entry(),
        kwargs.version == crate::wire::VERSION && !inputs.is_empty() && inputs.len() <= 2,
        "invalid named date inputs"
    );
    let entry = kwargs.operation.entry();
    let requested = unit(kwargs.unit.as_deref()).map_err(|error| error.polars(entry))?;
    let target = kwargs
        .target
        .map(Zone::from_data)
        .transpose()
        .map_err(|message| crate::wire::plan_error(entry, message))?;
    let policy = kwargs
        .policy
        .with_optional_expression_mask(inputs.get(1), kwargs.mask_scalar)
        .map_err(|error| crate::wire::plan_error(entry, error))?;
    column(
        &inputs[0],
        kwargs.operation,
        requested,
        target.as_ref(),
        &policy,
    )
    .map_err(|error| error.polars(entry))
}

fn date_floor(wall: i128) -> Result<i128, Failure> {
    wall.div_euclid(NS_DAY)
        .checked_mul(NS_DAY)
        .ok_or_else(|| Failure::new(Kind::Capacity, "date floor exceeds native capacity"))
}

#[test]
fn date_floor_reports_capacity_at_signed_minimum() {
    assert!(matches!(
        date_floor(i128::MIN),
        Err(Failure {
            kind: Kind::Capacity,
            ..
        })
    ));
}
