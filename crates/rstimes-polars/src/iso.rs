//! Strict ISO text shares the scalar grammar and native final assembly.
use super::finish::{DirectTicks, Failure, Kind, Rows, TextSink, read_strings};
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
    read_into(rows, text, expression, target)
}

fn read_into(
    rows: &mut impl TextSink,
    text: &impl CharacterRead,
    expression: bool,
    target: Option<&Zone>,
) -> Result<(), Failure> {
    let parsed = iso_factory::read_native(text).map_err(|error| {
        Failure::new(
            if matches!(error, iso_factory::Error::Overflow(_)) {
                Kind::Capacity
            } else {
                Kind::Value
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
    rows.append(parsed.nanos, zone, parsed.unit);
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
    if let Some(mut ticks) =
        DirectTicks::prepare(source.len(), unit, target, expression, true, false)?
    {
        fill(&mut ticks, source, expression, target, unicode)?;
        return ticks.finish(source.name().clone(), target, policy);
    }
    let mut rows = Rows::new(Unit::Second);
    rows.reserve(source.len())?;
    fill(&mut rows, source, expression, target, unicode)?;
    rows.finish(source.name().clone(), unit, target, policy, false)
}

fn fill(
    rows: &mut impl TextSink,
    source: &Series,
    expression: bool,
    target: Option<&Zone>,
    unicode: UnicodeVersion,
) -> Result<(), Failure> {
    match source.dtype() {
        DataType::Null => {
            for _ in 0..source.len() {
                rows.missing();
            }
            Ok(())
        }
        DataType::String => {
            let mut scratch = Vec::new();
            let values = source
                .str()
                .map_err(|error| Failure::new(Kind::Type, error.to_string()))?;
            read_strings(values, |row, value| {
                if let Some(value) = value.filter(|value| !super::text::missing(value)) {
                    let view = Utf8View::new(value, &mut scratch, unicode);
                    read_into(rows, &view, expression, target).map_err(|error| error.at(row))?;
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
/// Infer the output field from input fields and validated plugin arguments.
pub fn output_field(fields: &[Field], kwargs: Options) -> PolarsResult<Field> {
    polars_ensure!(kwargs.version==crate::wire::VERSION&&!fields.is_empty()&&fields.len()<=2,InvalidOperation:"Pldt.fromisoformat: invalid prepared input");
    polars_ensure!(matches!(fields[0].dtype(),DataType::String|DataType::Null),InvalidOperation:"Pldt.fromisoformat requires String or Null dtype");
    if let Some(mask) = fields.get(1) {
        polars_ensure!(mask.dtype()==&DataType::Boolean,InvalidOperation:"ambiguous Expr requires Boolean");
    }
    let unit=selected(kwargs.unit.as_deref()).map_err(|error|error.polars("Pldt.fromisoformat"))?.or_else(||(fields[0].dtype()==&DataType::Null).then_some(Unit::Millisecond)).ok_or_else(||polars_err!(ComputeError:"Pldt.fromisoformat: String Expr requires an explicit unit"))?;
    Ok(Field::new(
        fields[0].name().clone(),
        DataType::Datetime(
            super::input::resolution(unit),
            TimeZone::opt_try_new(kwargs.target.map(|zone| zone.key))?,
        ),
    ))
}
/// Evaluate the iso expression on native Series.
pub fn pldt_iso(
    inputs: &[Series],
    kwargs: Options,
    unicode: UnicodeVersion,
) -> PolarsResult<Series> {
    polars_ensure!(kwargs.version==crate::wire::VERSION&&!inputs.is_empty()&&inputs.len()<=2,InvalidOperation:"Pldt.fromisoformat: invalid native inputs");
    let target = kwargs
        .target
        .map(Zone::from_data)
        .transpose()
        .map_err(|message| polars_err!(ComputeError:"Pldt.fromisoformat: {}",message))?;
    let policy = if let Some(mask) = inputs.get(1) {
        kwargs
            .policy
            .with_expression_mask(mask, kwargs.mask_scalar)
            .map_err(|error| polars_err!(ComputeError:"Pldt.fromisoformat: {}",error))?
    } else {
        kwargs.policy
    };
    let unit =
        selected(kwargs.unit.as_deref()).map_err(|error| error.polars("Pldt.fromisoformat"))?;
    column(&inputs[0], unit, target.as_ref(), &policy, true, unicode)
        .map_err(|error| error.polars("Pldt.fromisoformat"))
}
