//! Prepared field roles and native local-calendar column transforms.
use super::finish::{Failure, Kind, Rows};
use super::zones::Policies;
use crate::batch_shape::Column;
use crate::date_transform;
use crate::temporal_zone::{Candidates, Zone, ZoneData};
use polars::prelude::*;
use serde::Deserialize;
use std::borrow::Borrow;

#[derive(Clone, Copy, PartialEq, Eq)]
/// Supported values and names for a calendar component.
pub struct Role {
    optional: bool,
    names: u8,
    low: Option<i64>,
    high: Option<i64>,
}
impl Role {
    /// Describe which calendar component values the caller accepts.
    pub const fn new(optional: bool, names: u8, low: Option<i64>, high: Option<i64>) -> Self {
        Self {
            optional,
            names,
            low,
            high,
        }
    }

    /// Validate one numeric value for this component role.
    pub fn value(self, value: Option<i64>) -> Result<Option<i64>, Failure> {
        if value.is_none() && !self.optional {
            return Err(Failure::new(
                Kind::Type,
                "relative increments require integers; use 0 rather than None/null",
            ));
        }
        if value.is_some_and(|v| {
            self.low.is_some_and(|low| v < low) || self.high.is_some_and(|high| v > high)
        }) {
            return Err(Failure::new(
                Kind::Value,
                format!(
                    "field must be in the inclusive range {} through {}",
                    self.low.unwrap_or(i64::MIN),
                    self.high.unwrap_or(i64::MAX)
                ),
            ));
        }
        Ok(value)
    }
    /// Resolve a supported calendar name for this component role.
    pub fn name(self, text: &str) -> Result<i64, Failure> {
        let value = crate::parser::config::default_calendar_name(text, self.names == 2);
        if value < 0 {
            Err(Failure::new(
                Kind::Value,
                format!(
                    "unknown {} name {}",
                    if self.names == 2 { "weekday" } else { "month" },
                    native_text_preview(text, '"'),
                ),
            ))
        } else {
            Ok(i64::from(value))
        }
    }
}
const REQUIRED: Role = Role {
    optional: false,
    names: 0,
    low: None,
    high: None,
};
const OPTIONAL: Role = Role {
    optional: true,
    ..REQUIRED
};
const fn bounded(low: i64, high: i64, names: u8) -> Role {
    Role {
        low: Some(low),
        high: Some(high),
        names,
        ..OPTIONAL
    }
}

/// Resolve component roles for a named transform.
pub fn roles(kind: &str) -> Result<&'static [Role], Failure> {
    Ok(match kind {
        "replace" | "adjust" => {
            const {
                &[
                    OPTIONAL,
                    bounded(1, 12, 0),
                    bounded(1, 31, 0),
                    bounded(0, 23, 0),
                    bounded(0, 59, 0),
                    bounded(0, 59, 0),
                    bounded(0, 999_999, 0),
                    bounded(0, 999, 0),
                ]
            }
        }
        "add" | "sub" => &[REQUIRED; 11],
        "year" => const { &[REQUIRED, bounded(1, 12, 1), bounded(1, 31, 0)] },
        "quarter" => const { &[REQUIRED, bounded(1, 3, 0), bounded(1, 31, 0)] },
        "month" => const { &[REQUIRED, bounded(1, 31, 0)] },
        "weekday" => const { &[REQUIRED, bounded(0, 6, 2)] },
        "day" => &[REQUIRED],
        _ => return Err(Failure::new(Kind::Runtime, "unknown calendar transform")),
    })
}
/// Read typed values in the requested component role.
pub fn values(source: &Series, scalar: bool, role: Role) -> Result<Column<Option<i64>>, Failure> {
    let mut output = Vec::with_capacity(source.len());
    match source.dtype() {
        DataType::Null if role.optional => output.resize(source.len(), None),
        dtype if dtype.is_integer() => {
            let cast = source
                .strict_cast(&DataType::Int64)
                .map_err(|_| Failure::new(Kind::Capacity, "integer field exceeds signed64"))?;
            for (row, value) in cast
                .i64()
                .map_err(|e| Failure::new(Kind::Type, e.to_string()))?
                .iter()
                .enumerate()
            {
                output.push(role.value(value).map_err(|e| e.at(row))?);
            }
        }
        DataType::String if role.names != 0 => {
            for (row, value) in source
                .str()
                .map_err(|e| Failure::new(Kind::Type, e.to_string()))?
                .iter()
                .enumerate()
            {
                let value = value
                    .map(|value| role.name(value))
                    .transpose()
                    .map_err(|e| e.at(row))?;
                output.push(role.value(value).map_err(|e| e.at(row))?);
            }
        }
        _ => {
            return Err(Failure::new(
                Kind::Type,
                "requires integer fields, not Boolean/float/date/duration values; only optional selectors accept saved names",
            ));
        }
    }
    if scalar {
        if output.len() != 1 {
            return Err(Failure::new(
                Kind::Value,
                "a logical scalar field must contain exactly one value",
            ));
        }
        Ok(Column::Scalar(output[0]))
    } else {
        Ok(Column::Values(output))
    }
}

pub(super) fn query_values(
    source: &Series,
    scalar: bool,
    names: u8,
) -> Result<Column<Option<i64>>, Failure> {
    values(
        source,
        scalar,
        Role {
            optional: false,
            names,
            low: None,
            high: None,
        },
    )
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
/// Plugin options deserialized from the SDK kwargs.
pub struct Options {
    /// Wire payload version.
    pub version: u8,
    /// Named transform operation.
    pub kind: String,
    /// Public entry used in diagnostics.
    pub entry: String,
    /// Logical scalar role for each component.
    pub scalars: Vec<bool>,
    /// Prepared target timezone data.
    pub target: Option<ZoneData>,
    /// Whether the transform replaces timezone metadata.
    pub replace_zone: bool,
    /// Prepared ambiguity and gap choices.
    pub policy: Option<Policies>,
    /// Whether the ambiguity companion is a logical scalar.
    pub mask_scalar: bool,
}
fn schema(source: &Field, options: &Options) -> PolarsResult<Field> {
    let (unit, zone) = match source.dtype() {
        DataType::Datetime(unit, zone) => (*unit, zone.clone()),
        DataType::Date if !matches!(options.kind.as_str(), "replace" | "adjust") => {
            (TimeUnit::Milliseconds, None)
        }
        _ => {
            polars_bail!(InvalidOperation:"{} requires Datetime input; use parse/fromdate first for field replacement",options.entry)
        }
    };
    let output = if options.replace_zone {
        TimeZone::opt_try_new(options.target.as_ref().map(|value| value.key.as_str()))?
    } else {
        zone
    };
    Ok(Field::new(
        source.name().clone(),
        DataType::Datetime(unit, output),
    ))
}

/// Infer the output field from input fields and validated plugin arguments.
pub fn output_field(fields: &[Field], kwargs: Options) -> PolarsResult<Field> {
    let roles = roles(&kwargs.kind).map_err(|e| e.polars(&kwargs.entry))?;
    polars_ensure!(kwargs.version==crate::wire::VERSION&&kwargs.scalars.len()==roles.len()&&(fields.len()==roles.len()+1||fields.len()==roles.len()+2),InvalidOperation:"invalid native transform preparation");
    for (field, role) in fields[1..=roles.len()].iter().zip(roles) {
        polars_ensure!(field.dtype().is_integer()||(role.optional&&field.dtype()==&DataType::Null)||(role.names!=0&&field.dtype()==&DataType::String),InvalidOperation:"{}: invalid field dtype for {}",kwargs.entry,field.name());
    }
    if let Some(field) = fields.get(kwargs.scalars.len() + 1) {
        polars_ensure!(field.dtype()==&DataType::Boolean,InvalidOperation:"ambiguous Expr requires Boolean dtype")
    }
    schema(&fields[0], &kwargs)
}
/// Resolve a calendar shift using the original wall and offset.
pub fn automatic(
    wall: i128,
    instant: i128,
    source_wall: i128,
    zone: &Zone,
) -> Result<i128, Failure> {
    let source_offset = source_wall - instant;
    let select = |wall, a, b| rstimes_core::calendar::calendar_repeat(wall, source_offset, a, b);
    let candidate = zone.candidates(wall)?;
    let Candidates::Gap { before, after } = candidate else {
        return Ok(match candidate {
            Candidates::One(value) => value,
            Candidates::Repeated(a, b) => select(wall, a, b),
            Candidates::Gap { .. } => unreachable!(),
        });
    };
    let before = i128::from(before) * 1_000_000_000;
    let after = i128::from(after) * 1_000_000_000;
    let forward = rstimes_core::calendar::calendar_gap_forward(
        wall,
        source_wall,
        source_offset,
        before,
        after,
    );
    for shifted in rstimes_core::calendar::calendar_gap_targets(wall, after - before, forward)
        .into_iter()
        .flatten()
    {
        match zone.candidates(shifted)? {
            Candidates::One(value) => return Ok(value),
            Candidates::Repeated(a, b) => return Ok(select(shifted, a, b)),
            Candidates::Gap { .. } => {}
        }
    }
    Err(Failure::new(
        Kind::Value,
        "the selected calendar day has no valid local result; choose another date",
    ))
}
/// Apply the prepared date transform to typed positional inputs.
pub fn transform<C: Borrow<Column<Option<i64>>>>(
    source: &Series,
    options: &Options,
    target: Option<&Zone>,
    policy: Option<&Policies>,
    prepare: impl FnOnce() -> Result<Vec<C>, Failure>,
) -> Result<Series, Failure> {
    let (unit, source_name) = match source.dtype() {
        DataType::Datetime(resolution, zone) => {
            (super::input::epoch_unit(*resolution), zone.as_ref())
        }
        DataType::Date if !matches!(options.kind.as_str(), "replace" | "adjust") => {
            (crate::epoch::Unit::Millisecond, None)
        }
        _ => {
            return Err(Failure::new(
                Kind::Type,
                "requires a Datetime source; use parse/fromdate first for field replacement",
            ));
        }
    };
    let values = prepare()?;
    if values
        .iter()
        .any(|value| value.borrow().len().is_some_and(|len| len != source.len()))
    {
        return Err(Failure::new(
            Kind::Value,
            "every field collection must equal the source length; length-one collections are not scalar",
        ));
    }
    let increment =
        date_transform::scalar_increment(&options.kind, |i| values[i].borrow().scalar().flatten());
    let shift = date_transform::short_wall_shift(&options.kind, increment.as_ref(), || {
        values[0].borrow().scalar().flatten()
    });
    let source_zone = source_name
        .map(|key| Zone::named(key.as_str()))
        .transpose()
        .map_err(|message| Failure::new(Kind::Value, message))?;
    let output = if options.replace_zone {
        target
    } else {
        source_zone.as_ref()
    };
    if let Some(policy) = policy {
        policy.check_len(source.len())?;
    }
    let same = source_name.map(|v| v.as_str()) == output.map(Zone::key);
    let transform_row = |row: usize,
                         value: Option<i128>|
     -> Result<Option<(i128, bool)>, Failure> {
        let Some(instant) = value else {
            return Ok(None);
        };
        let wall = source_zone
            .as_ref()
            .map_or(Ok(instant), |zone| zone.wall(instant))
            .map_err(|e| Failure::from(e).at(row))?;
        let changed = shift
            .map_or_else(
                || {
                    date_transform::transform(wall, &options.kind, increment.as_ref(), |index| {
                        values[index].borrow().get(row)
                    })
                },
                |delta| date_transform::shift_wall(wall, delta),
            )
            .map_err(|error| match error {
                crate::date_transform::Error::Value(message) => Failure::new(Kind::Value, message),
                crate::date_transform::Error::Capacity(message) => {
                    Failure::new(Kind::Capacity, message)
                }
            })
            .map_err(|e| e.at(row))?;
        let unchanged = changed == wall && same;
        let known = unchanged || policy.is_none();
        let value = if unchanged {
            instant
        } else if policy.is_some() {
            changed
        } else {
            match output {
                None => changed,
                Some(zone) => {
                    if let Some(offset) = zone.fixed_seconds() {
                        changed - i128::from(offset) * 1_000_000_000
                    } else {
                        automatic(changed, instant, wall, zone).map_err(|e| e.at(row))?
                    }
                }
            }
        };
        Ok(Some((value, known)))
    };
    if policy.is_none() {
        let mut output_ticks =
            PrimitiveChunkedBuilder::<Int64Type>::new(source.name().clone(), source.len());
        let mut first_output_error = None;
        super::input::visit_nanos(source, |row, instant| {
            let Some((value, _)) = transform_row(row, instant)? else {
                output_ticks.append_null();
                return Ok(());
            };
            // Constant quanta let the exact checked encoder specialize each
            // native unit. Nanoseconds need only the signed64 capacity check.
            let tick = match unit {
                crate::epoch::Unit::Nanosecond => {
                    i64::try_from(value).map_err(|_| crate::precision::TickError::Capacity)
                }
                crate::epoch::Unit::Microsecond => crate::precision::epoch_tick(value, 1000, false),
                crate::epoch::Unit::Millisecond => {
                    crate::precision::epoch_tick(value, 1_000_000, false)
                }
                crate::epoch::Unit::Second => {
                    crate::precision::epoch_tick(value, 1_000_000_000, false)
                }
            };
            match tick {
                Ok(tick) => output_ticks.append_value(tick),
                Err(error) => {
                    if first_output_error.is_none() {
                        first_output_error = Some((row, error));
                    }
                    output_ticks.append_null();
                }
            }
            Ok(())
        })?;
        // Every source transform still runs before a selected-unit failure.
        // A later calendar/zone error therefore retains its original priority.
        if let Some((row, error)) = first_output_error {
            return Err(super::finish::tick_error(error, row));
        }
        return Ok(output_ticks
            .finish()
            .into_datetime(
                super::input::resolution(unit),
                TimeZone::opt_try_new(output.map(Zone::key))
                    .map_err(|error| Failure::new(Kind::Value, error.to_string()))?,
            )
            .into_series());
    }
    let mut rows = Rows::new(unit);
    rows.reserve(source.len())?;
    super::input::visit_nanos(source, |row, instant| {
        match transform_row(row, instant)? {
            Some((value, known)) => rows.push(value, 0, known, unit),
            None => rows.missing(),
        }
        Ok(())
    })?;
    rows.finish(
        source.name().clone(),
        Some(unit),
        output,
        policy.unwrap_or(&Policies::strict()),
        false,
    )
}
/// Evaluate the transform expression on native Series.
pub fn pldt_transform(inputs: &[Series], kwargs: Options) -> PolarsResult<Series> {
    let arity = kwargs.scalars.len();
    polars_ensure!(kwargs.version==crate::wire::VERSION&&(inputs.len()==arity+1||inputs.len()==arity+2),InvalidOperation:"invalid transform inputs");
    let target = kwargs
        .target
        .clone()
        .map(Zone::from_data)
        .transpose()
        .map_err(|message| polars_err!(ComputeError:"{}: {}",kwargs.entry,message))?;
    let policy = if let Some(mask) = inputs.get(arity + 1) {
        Some(
            kwargs
                .policy
                .as_ref()
                .ok_or_else(|| polars_err!(InvalidOperation:"unexpected ambiguous mask"))?
                .with_expression_mask(mask, kwargs.mask_scalar)
                .map_err(|e| polars_err!(ComputeError:"{}: {}",kwargs.entry,e))?,
        )
    } else {
        kwargs.policy.clone()
    };
    transform(
        &inputs[0],
        &kwargs,
        target.as_ref(),
        policy.as_ref(),
        || {
            let roles = roles(&kwargs.kind)?;
            if arity != roles.len() {
                return Err(Failure::new(Kind::Runtime, "invalid field preparation"));
            }
            inputs[1..=arity]
                .iter()
                .zip(&kwargs.scalars)
                .zip(roles.iter().copied())
                .map(|((source, scalar), role)| values(source, *scalar, role))
                .collect()
        },
    )
    .map_err(|e| e.polars(&kwargs.entry))
}

#[cold]
fn native_text_preview(value: &str, quote: char) -> String {
    const LIMIT: usize = 120;
    let truncated = value
        .chars()
        .flat_map(char::escape_debug)
        .nth(LIMIT - 2)
        .is_some();
    let suffix = if truncated {
        format!("... (length {})", value.chars().count())
    } else {
        String::new()
    };
    let mut remaining = LIMIT - 2 - suffix.len();
    let mut out = String::new();
    out.push(quote);
    for ch in value.chars() {
        let escaped = ch.escape_debug();
        let width = escaped.clone().count();
        if width > remaining {
            break;
        }
        out.extend(escaped);
        remaining -= width;
    }
    out.push(quote);
    out.push_str(&suffix);
    out
}
