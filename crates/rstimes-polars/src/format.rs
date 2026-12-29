//! Native numeric formatting and a prepared, explicit eager system adapter.
use super::finish::{Failure, Kind};
use crate::strftime_plan::Plan;
use crate::temporal_zone::Zone;
use polars::prelude::*;
use serde::Deserialize;
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
/// Owned plugin arguments accepted by the SDK decoder.
pub struct Kwargs {
    prepared: Plan,
}
fn prepared(plan: Plan) -> Result<Plan, Failure> {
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
    let mut output = StringChunkedBuilder::new(source.name().clone(), source.len());
    let mut text = String::new();
    super::input::visit_nanos(source, |row, value| {
        let Some(instant) = value else {
            output.append_null();
            return Ok(());
        };
        let mut render = |wall, offset: Option<i32>, name: Option<&str>| -> Result<(), Failure> {
            plan.render_into(
                wall,
                digits,
                offset.map(|s| i64::from(s) * 1_000_000),
                name,
                &mut text,
            )?;
            output.append_value(text.as_str());
            Ok(())
        };
        let result = (|| match &zone {
            Some(zone) if needs_name => zone.wall_offset_name(instant, |wall, offset, name| {
                render(
                    if needs_wall { wall } else { instant },
                    needs_offset.then_some(offset),
                    Some(name),
                )
            })?,
            Some(zone) => {
                let (wall, offset) = zone.wall_and_offset(instant)?;
                render(
                    if needs_wall { wall } else { instant },
                    needs_offset.then_some(offset),
                    None,
                )
            }
            None => render(instant, None, None),
        })();
        result.map_err(|error| error.at(row))
    })?;
    Ok(output.finish().into_series())
}
/// Infer the output field from input fields and validated plugin arguments.
pub fn output_field(fields: &[Field], kwargs: Kwargs) -> PolarsResult<Field> {
    crate::wire::plan_ensure!(
        "strftime",
        fields.len() == 1,
        "strftime requires one temporal source"
    );
    prepared(kwargs.prepared).map_err(|e| e.polars("Pldt.strftime"))?;
    meta(&fields[0]).map_err(|e| e.polars("Pldt.strftime"))
}
/// Evaluate the strftime expression on native Series.
pub fn pldt_strftime(inputs: &[Series], kwargs: Kwargs) -> PolarsResult<Series> {
    crate::wire::plan_ensure!(
        "strftime",
        inputs.len() == 1,
        "strftime requires one temporal source"
    );
    let plan = prepared(kwargs.prepared).map_err(|e| e.polars("Pldt.strftime"))?;
    execute(&inputs[0], &plan).map_err(|e| e.polars("Pldt.strftime"))
}
