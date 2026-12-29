//! One native timezone operation over a complete logical column or group.
use super::finish::Failure;
use super::zones::Policies;
use crate::temporal_zone::{Zone, ZoneData, ZoneError};
use polars::prelude::*;
use serde::Deserialize;

#[derive(Clone, Copy, Deserialize)]
#[serde(rename_all = "snake_case")]
/// Operation selector for the prepared batch.
pub enum Operation {
    /// Select localize processing.
    Localize,
    /// Select convert processing.
    Convert,
    /// Select switch processing.
    Switch,
    /// Select astimezone processing.
    Astimezone,
}
impl Operation {
    /// Report the public operation name for failure context.
    pub fn entry(self) -> &'static str {
        match self {
            Self::Localize => "Pldt.tz_localize",
            Self::Convert => "Pldt.tz_convert",
            Self::Switch => "Pldt.tz_switch",
            Self::Astimezone => "Pldt.astimezone",
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
/// Plugin options deserialized from the SDK kwargs.
pub struct Options<Z = ZoneData, P = Policies> {
    /// Accepted version of this plugin payload.
    pub version: u8,
    /// Prepared operation selector.
    pub operation: Operation,
    /// Prepared output timezone, when requested.
    pub target: Option<Z>,
    /// Prepared source timezone for localization.
    pub base: Option<Z>,
    /// Owned DST ambiguity and gap handling policy.
    pub policy: P,
    /// Whether to emit naive wall coordinates.
    pub naive: bool,
    /// Prepared mask scalar for this operation.
    pub mask_scalar: bool,
}

trait Rules {
    fn key(&self) -> &str;
    fn resolve(self) -> Result<Zone, ZoneError>;
}
impl Rules for ZoneData {
    fn key(&self) -> &str {
        &self.key
    }
    fn resolve(self) -> Result<Zone, ZoneError> {
        Zone::from_data(self).map_err(|_| ZoneError::Value("invalid timezone data"))
    }
}
impl Rules for &Zone {
    fn key(&self) -> &str {
        Zone::key(self)
    }
    fn resolve(self) -> Result<Zone, ZoneError> {
        Ok(self.clone())
    }
}
fn meta<Z: Rules, P>(
    source: &DataType,
    options: &Options<Z, P>,
) -> Result<(TimeUnit, Option<TimeZone>), ZoneError> {
    if options.version != crate::wire::VERSION {
        return Err(ZoneError::Value(
            "unsupported rstimes timezone kwargs version",
        ));
    }
    let (unit, source_zone) = match source {
        DataType::Datetime(unit, zone) => (*unit, zone.as_ref()),
        DataType::Date => (TimeUnit::Milliseconds, None),
        _ => return Err(ZoneError::Type("source must be a Date/Datetime column")),
    };
    let key = match options.operation {
        Operation::Localize => {
            if source_zone.is_some() && options.target.is_some() {
                return Err(ZoneError::Value(
                    "source already has a timezone; use tz_convert to preserve its instants",
                ));
            }
            options.target.as_ref().map(Rules::key)
        }
        Operation::Convert => {
            if source_zone.is_none() {
                return Err(ZoneError::Value(
                    "source is naive; attach its timezone using tz_localize first",
                ));
            }
            options.target.as_ref().map(Rules::key)
        }
        Operation::Switch => {
            if options.target.is_some() && source_zone.is_none() && options.base.is_none() {
                return Err(ZoneError::Value(
                    "naive dates need base_tz; use tz_switch('UTC', base_tz='Asia/Shanghai')",
                ));
            }
            if options.naive {
                None
            } else {
                options.target.as_ref().map(Rules::key)
            }
        }
        Operation::Astimezone => {
            if options.target.is_none() || (source_zone.is_none() && options.base.is_none()) {
                return Err(ZoneError::Value("local timezone preparation is missing"));
            }
            options.target.as_ref().map(Rules::key)
        }
    };
    let zone = TimeZone::opt_try_new(key)
        .map_err(|_| ZoneError::Value("target timezone cannot be encoded in Polars"))?;
    Ok((unit, zone))
}

/// Infer the output field from input fields and validated plugin arguments.
pub fn output_field(fields: &[Field], options: Options) -> PolarsResult<Field> {
    crate::wire::plan_ensure!(
        options.operation.entry(),
        (1..=2).contains(&fields.len()),
        "timezone operation requires a source and at most one mask"
    );
    if let Some(mask) = fields.get(1) {
        crate::wire::plan_ensure!(
            options.operation.entry(),
            mask.dtype() == &DataType::Boolean,
            "ambiguous Expr requires Boolean"
        );
    }
    let source = &fields[0];
    let (unit, zone) = meta(source.dtype(), &options)
        .map_err(|error| Failure::from(error).polars(options.operation.entry()))?;
    Ok(Field::new(
        source.name().clone(),
        DataType::Datetime(unit, zone),
    ))
}

/// Run the prepared operation on native Series without Python objects.
pub fn execute(inputs: &[Series], mut options: Options) -> Result<Series, Failure> {
    if inputs.len() > 2 {
        return Err(ZoneError::Value("timezone operation accepts at most one mask").into());
    }
    let source = inputs
        .first()
        .ok_or(ZoneError::Value("timezone operation requires one source"))?;
    let (time_unit, output_zone) = meta(source.dtype(), &options)?;

    if let Some(mask) = inputs.get(1) {
        options.policy = options
            .policy
            .with_expression_mask(mask, options.mask_scalar)?;
    }
    calculate(source, options, time_unit, output_zone)
}

/// Eager execution borrows the prepared rules and mask throughout.
pub fn prepared(source: &Series, options: Options<&Zone, &Policies>) -> Result<Series, Failure> {
    let (unit, zone) = meta(source.dtype(), &options)?;
    calculate(source, options, unit, zone)
}

fn calculate<Z: Rules, P: std::borrow::Borrow<Policies>>(
    source: &Series,
    options: Options<Z, P>,
    time_unit: TimeUnit,
    output_zone: Option<TimeZone>,
) -> Result<Series, Failure> {
    let unit = super::input::epoch_unit(time_unit);
    let policy = options.policy.borrow();
    policy.check_len(source.len())?;
    let promoted;
    let source = if source.dtype() == &DataType::Date {
        promoted = source
            .cast(&DataType::Datetime(time_unit, None))
            .map_err(|_| ZoneError::Value("cannot promote native Date midnight"))?;
        &promoted
    } else {
        source
    };
    let values = source
        .datetime()
        .map_err(|_| ZoneError::Type("source must contain native dates"))?;
    let source_key = values.time_zone().as_ref().map(|zone| zone.as_str());
    // Aware conversions are metadata-only; the actual source is already an instant.
    let convert_only = matches!(
        options.operation,
        Operation::Convert | Operation::Astimezone
    ) && source_key.is_some()
        || matches!(options.operation, Operation::Switch)
            && options.target.is_some()
            && source_key.is_some()
            && !options.naive;
    let target = options
        .target
        .map(Rules::resolve)
        .transpose()
        .map_err(|_| ZoneError::Value("target timezone data is invalid or unavailable"))?;
    let base = options
        .base
        .map(Rules::resolve)
        .transpose()
        .map_err(|_| ZoneError::Value("base timezone data is invalid or unavailable"))?;
    if convert_only {
        return Ok(values
            .physical()
            .clone()
            .into_datetime(time_unit, output_zone)
            .into_series());
    }
    let strip = target.is_none();
    let source_zone = if strip {
        source_key.map(Zone::named).transpose().map_err(|_| {
            ZoneError::Value("source timezone is unavailable in the native database")
        })?
    } else {
        None
    };
    let interpretation = match options.operation {
        Operation::Localize => target.clone(),
        Operation::Astimezone | Operation::Switch if source_key.is_none() && !strip => base,
        _ => None,
    };
    // Simple zones are just one checked integer shift. A zero shift only
    // changes metadata; it neither scans rows nor allocates inference state.
    let initial_delta = if strip {
        source_zone.as_ref().map_or(Some(0), |zone| {
            zone.fixed_seconds()
                .map(|value| i128::from(value) * 1_000_000_000)
        })
    } else {
        interpretation.as_ref().map_or(Some(0), |zone| {
            zone.fixed_seconds()
                .map(|value| -i128::from(value) * 1_000_000_000)
        })
    };
    let fixed_delta = if matches!(options.operation, Operation::Switch) && options.naive && !strip {
        initial_delta.and_then(|value| {
            target
                .as_ref()
                .and_then(|zone| zone.fixed_seconds())
                .map(|offset| value + i128::from(offset) * 1_000_000_000)
        })
    } else {
        initial_delta
    };
    if let Some(delta) = fixed_delta {
        let delta = delta / unit.nanos();
        if delta == 0 {
            return Ok(values
                .physical()
                .clone()
                .into_datetime(time_unit, output_zone)
                .into_series());
        }
        let mut output = super::finish::NumericOutput::<Int64Type>::new(
            source.name().clone(),
            source.len(),
            source.null_count() == 0,
        );
        for (row, value) in values.physical().iter().enumerate() {
            output.append_option(
                value
                    .map(|value| {
                        i64::try_from(i128::from(value) + delta).map_err(|_| {
                            Failure::from(ZoneError::Capacity(
                                "timezone result exceeds the current unit; use as_unit explicitly",
                            ))
                            .at(row)
                        })
                    })
                    .transpose()?,
            );
        }
        return Ok(output
            .finish()
            .into_datetime(time_unit, output_zone)
            .into_series());
    }
    let infer = policy.infer()
        && interpretation
            .as_ref()
            .is_some_and(|zone| zone.fixed_seconds().is_none());
    use rstimes_core::zone::policies::{Ambiguous, Nonexistent};
    let len = if infer { source.len() } else { 0 };
    let mut pending = super::finish::pending_rows(len)?;
    let mut result = super::finish::reserved(len)?;
    let make_output = || {
        super::finish::NumericOutput::<Int64Type>::new(
            source.name().clone(),
            source.len(),
            source.null_count() == 0
                && !matches!(policy.ambiguous, Ambiguous::Missing)
                && !matches!(policy.nonexistent, Nonexistent::Missing),
        )
    };
    let mut direct = (!infer).then(make_output);
    let project = |value: Option<i128>| {
        let Some(mut instant) = value else {
            return Ok(None);
        };
        if matches!(options.operation, Operation::Switch) && options.naive && !strip {
            instant = target
                .as_ref()
                .ok_or(ZoneError::Value("target timezone is missing"))?
                .wall(instant)?;
        }
        crate::precision::unit_tick(instant, unit, false)
            .map(Some)
            .map_err(|error| match error {
                crate::precision::TickError::Precision => ZoneError::Value(
                    "timezone result cannot preserve precision at the current unit; use as_unit explicitly",
                ),
                crate::precision::TickError::Capacity => ZoneError::Capacity(
                    "timezone result exceeds the current unit; use as_unit explicitly",
                ),
            })
    };
    let mut first_output_error = None;
    for (row, value) in values.physical().iter().enumerate() {
        let converted = (|| -> Result<Option<i128>, ZoneError> {
            let Some(value) = value else {
                return Ok(None);
            };
            let value = i128::from(value) * unit.nanos();
            if strip {
                return source_zone
                    .as_ref()
                    .map_or(Ok(Some(value)), |zone| zone.wall(value).map(Some));
            }
            match interpretation.as_ref() {
                Some(zone) => policy.localize(value, zone, unit, row, 0, &mut pending),
                None => Ok(Some(value)),
            }
        })()
        .map_err(|kind| Failure::from(kind).at(row))?;
        if let Some(output) = &mut direct {
            if first_output_error.is_some() {
                continue;
            }
            // Localization of every row takes precedence over target projection.
            match project(converted) {
                Ok(tick) => output.append_option(tick),
                Err(error) => first_output_error = Some((row, error)),
            }
        } else {
            result.push(converted);
        }
    }
    if let Some((row, error)) = first_output_error {
        return Err(Failure::from(error).at(row));
    }
    let output = if let Some(output) = direct {
        output
    } else {
        policy.complete(&mut result, &pending)?;
        drop(pending);
        let mut output = make_output();
        for (row, value) in result.into_iter().enumerate() {
            output.append_option(project(value).map_err(|error| Failure::from(error).at(row))?);
        }
        output
    };
    Ok(output
        .finish()
        .into_datetime(time_unit, output_zone)
        .into_series())
}

/// Evaluate the timezone expression on native Series.
pub fn pldt_timezone(inputs: &[Series], kwargs: Options) -> PolarsResult<Series> {
    let entry = kwargs.operation.entry();
    execute(inputs, kwargs).map_err(|failure| failure.polars(entry))
}
