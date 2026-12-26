//! Strict ISO text shares the scalar grammar and native final assembly.
use super::finish::{Failure, Kind, Rows, read_strings};
use super::input::optional_factory_unit as selected;
use super::zones::Policies;
use crate::epoch::Unit;
use crate::parser::iso_factory;
use crate::parser::text::UnicodeVersion;
use crate::parser::text::{CharacterRead, Utf8View};
use crate::temporal_zone::{Zone, ZoneData};
use polars::prelude::*;
use serde::Deserialize;
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
/// Plugin options deserialized from the SDK kwargs.
pub struct Options {
    version: u8,
    unit: Option<String>,
    target: Option<ZoneData>,
    policy: Policies,
    mask_scalar: bool,
}
/// Append one native ISO value to the prepared row batch.
pub fn read(
    rows: &mut Rows,
    text: &impl CharacterRead,
    expression: bool,
    target: Option<&Zone>,
) -> Result<(), Failure> {
    let parsed = iso_factory::read_native(text).map_err(|error| {
        Failure::new(
            match error {
                iso_factory::Error::Overflow(_) => Kind::Capacity,
                iso_factory::Error::Invalid => Kind::Parse,
            },
            error.to_string(),
        )
    })?;
    let zone = parsed
        .offset
        .map(|offset| rows.offset(offset))
        .transpose()?;
    if expression && target.is_none() && parsed.offset.is_some() {
        return Err(Failure::new(
            Kind::Value,
            "ISO text Expr containing a source timezone requires an explicit tz",
        ));
    }
    rows.push(parsed.nanos, zone.unwrap_or(0), false, parsed.unit);
    Ok(())
}
/// Produce the typed date result from a native source column.
pub fn column(
    source: &Series,
    unit: Option<Unit>,
    target: Option<&Zone>,
    policy: &Policies,
    expression: bool,
    unicode: UnicodeVersion,
) -> Result<Series, Failure> {
    if source.dtype() == &DataType::Null {
        policy.check_len(source.len())?;
        return super::finish::null_dates(
            source.name().clone(),
            source.len(),
            unit.unwrap_or(Unit::Millisecond),
            target.map(Zone::key),
        );
    }
    let mut rows = Rows::new(Unit::Second);
    rows.reserve(source.len())?;
    fill(&mut rows, source, expression, target, unicode)?;
    rows.finish(source.name().clone(), unit, target, policy, false)
}

fn fill(
    rows: &mut Rows,
    source: &Series,
    expression: bool,
    target: Option<&Zone>,
    unicode: UnicodeVersion,
) -> Result<(), Failure> {
    match source.dtype() {
        DataType::String => {
            let mut scratch = Vec::new();
            let values = source
                .str()
                .map_err(|error| Failure::new(Kind::Type, error.to_string()))?;
            read_strings(values, |row, value| {
                if let Some(value) = value.filter(|value| !super::text::missing(value)) {
                    let view = Utf8View::new(value, &mut scratch, unicode);
                    read(rows, &view, expression, target).map_err(|error| error.at(row))?;
                } else {
                    rows.missing();
                }
                Ok(())
            })
        }
        _ => Err(Failure::new(
            Kind::Type,
            "fromisoformat requires ISO String or Null input; it does not convert dates or numbers to text",
        )),
    }
}
fn expression_unit(kwargs: &Options, dtype: &DataType) -> PolarsResult<Unit> {
    selected(kwargs.unit.as_deref())
        .map_err(|error| error.polars("fromisoformat"))?
        .or_else(|| (dtype == &DataType::Null).then_some(Unit::Millisecond))
        .ok_or_else(|| {
            crate::wire::plan_error("fromisoformat", "String Expr requires an explicit unit")
        })
}
/// Infer the output field from input fields and validated plugin arguments.
pub fn output_field(fields: &[Field], kwargs: Options) -> PolarsResult<Field> {
    crate::wire::plan_ensure!(
        "fromisoformat",
        kwargs.version == crate::wire::VERSION && !fields.is_empty() && fields.len() <= 2,
        "invalid prepared input"
    );
    crate::wire::plan_ensure!(
        "fromisoformat",
        matches!(fields[0].dtype(), DataType::String | DataType::Null),
        "requires String or Null dtype"
    );
    if let Some(mask) = fields.get(1) {
        crate::wire::plan_ensure!(
            "fromisoformat",
            mask.dtype() == &DataType::Boolean,
            "ambiguous Expr requires Boolean"
        );
    }
    let unit = expression_unit(&kwargs, fields[0].dtype())?;
    Ok(Field::new(
        fields[0].name().clone(),
        DataType::Datetime(
            super::input::resolution(unit),
            TimeZone::opt_try_new(kwargs.target.map(|zone| zone.key))
                .map_err(|error| crate::wire::plan_error("fromisoformat", error))?,
        ),
    ))
}
/// Evaluate the iso expression on native Series.
pub fn pldt_iso(
    inputs: &[Series],
    kwargs: Options,
    unicode: UnicodeVersion,
) -> PolarsResult<Series> {
    crate::wire::plan_ensure!(
        "fromisoformat",
        kwargs.version == crate::wire::VERSION && !inputs.is_empty() && inputs.len() <= 2,
        "invalid native inputs"
    );
    let unit = Some(expression_unit(&kwargs, inputs[0].dtype())?);
    let target = kwargs
        .target
        .map(Zone::from_data)
        .transpose()
        .map_err(|message| crate::wire::plan_error("fromisoformat", message))?;
    let policy = if let Some(mask) = inputs.get(1) {
        kwargs
            .policy
            .with_expression_mask(mask, kwargs.mask_scalar)
            .map_err(|error| crate::wire::plan_error("fromisoformat", error))?
    } else {
        kwargs.policy
    };
    column(&inputs[0], unit, target.as_ref(), &policy, true, unicode)
        .map_err(|error| error.polars("Pldt.fromisoformat"))
}
