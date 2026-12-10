//! Native numeric formatting and a prepared, explicit eager system adapter.
use super::finish::{Failure, Kind};
use crate::strftime_plan::Plan;
use crate::temporal_zone::{Zone, ZoneError};
use polars::prelude::*;
use serde::Deserialize;
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
/// Owned plugin arguments accepted by the SDK decoder.
pub struct Kwargs {
    prepared: crate::wire::Payload<Plan>,
}
fn prepared(payload: crate::wire::Payload<Plan>) -> Result<Plan, Failure> {
    let plan: Plan = payload
        .into_value()
        .map_err(|e| Failure::new(Kind::Value, e.to_string()))?;
    plan.validate().map_err(|e| Failure::new(Kind::Value, e))?;
    if !plan.native() {
        return Err(Failure::new(
            Kind::Value,
            "system-locale/platform formats require eager data; use the eager strftime method or native .dt.strftime",
        ));
    }
    Ok(plan)
}
/// Validate the temporal input and select the String output field.
pub fn meta(source: &Field) -> Result<Field, Failure> {
    if !matches!(source.dtype(), DataType::Date | DataType::Datetime(..)) {
        return Err(Failure::new(
            Kind::Type,
            "strftime requires a Date or Datetime source",
        ));
    }
    Ok(Field::new(source.name().clone(), DataType::String))
}
/// Run the prepared operation on native Series without Python objects.
pub fn execute(source: &Series, plan: &Plan) -> Result<Series, Failure> {
    meta(&Field::new(source.name().clone(), source.dtype().clone()))?;
    let (digits, key) = match source.dtype() {
        DataType::Datetime(unit, key) => (
            if *unit == TimeUnit::Nanoseconds { 9 } else { 6 },
            key.as_ref(),
        ),
        _ => (6, None),
    };
    let needs_wall = plan.needs_wall();
    let needs_offset = plan.needs_offset();
    let needs_name = plan.needs_name();
    let needs_zone = needs_wall || needs_offset || needs_name;
    let zone = if needs_zone {
        key.map(|key| Zone::named(key.as_str()))
            .transpose()
            .map_err(|e| Failure::new(Kind::Value, e))?
    } else {
        None
    };
    if let Some(zone) = &zone
        && needs_name
        && (needs_wall || needs_offset)
    {
        return render_native(source, plan, digits, |instant| {
            let (wall, offset, name) = zone.wall_offset_name(instant)?;
            Ok((
                if needs_wall { wall } else { instant },
                needs_offset.then_some(offset),
                Some(name),
            ))
        });
    }
    render_native(source, plan, digits, |instant| {
        let (wall, offset) = match &zone {
            Some(zone) if needs_wall && needs_offset => {
                let (wall, offset) = zone.wall_and_offset(instant)?;
                (wall, Some(offset))
            }
            Some(zone) if needs_wall => (zone.wall(instant)?, None),
            Some(zone) if needs_offset => (instant, Some(zone.offset_seconds(instant)?)),
            _ => (instant, None),
        };
        let name = if needs_name {
            zone.as_ref()
                .map(|zone| zone.abbreviation(instant))
                .transpose()?
        } else {
            None
        };
        Ok((wall, offset, name))
    })
}

/// Render the compiled format over exact native coordinates.
pub fn render_native(
    source: &Series,
    plan: &Plan,
    digits: u8,
    fields: impl Fn(i128) -> Result<(i128, Option<i32>, Option<String>), ZoneError>,
) -> Result<Series, Failure> {
    let mut output = StringChunkedBuilder::new(source.name().clone(), source.len());
    let mut text = String::new();
    super::input::visit_nanos(source, |row, value| {
        let result = (|| {
            let Some(instant) = value else {
                output.append_null();
                return Ok(());
            };
            let (wall, offset, name) = fields(instant)?;
            plan.render_into(wall, digits, offset, name.as_deref(), &mut text)?;
            // The builder copies the bytes before the call-local scratch is reused.
            output.append_value(text.as_str());
            Ok(())
        })();
        result.map_err(|e: Failure| e.at(row))
    })?;
    Ok(output.finish().into_series())
}
/// Infer the output field from input fields and validated plugin arguments.
pub fn output_field(fields: &[Field], kwargs: Kwargs) -> PolarsResult<Field> {
    polars_ensure!(fields.len()==1,InvalidOperation:"strftime requires one temporal source");
    prepared(kwargs.prepared).map_err(|e| e.polars("Pldt.strftime"))?;
    meta(&fields[0]).map_err(|e| e.polars("Pldt.strftime"))
}
/// Evaluate the strftime expression on native Series.
pub fn pldt_strftime(inputs: &[Series], kwargs: Kwargs) -> PolarsResult<Series> {
    polars_ensure!(inputs.len()==1,InvalidOperation:"strftime requires one temporal source");
    let plan = prepared(kwargs.prepared).map_err(|e| e.polars("Pldt.strftime"))?;
    execute(&inputs[0], &plan).map_err(|e| e.polars("Pldt.strftime"))
}
