//! Direct calendar/condition results and typed tables, without date objects.
use super::finish::{Failure, Kind};
use crate::temporal_zone::Zone;
use polars::prelude::*;
use serde::Deserialize;
const DAY: i128 = 86_400_000_000_000;

impl From<crate::calendar_query::Error> for Failure {
    fn from(error: crate::calendar_query::Error) -> Self {
        match error {
            crate::calendar_query::Error::Capacity(message) => Self::new(Kind::Capacity, message),
            crate::calendar_query::Error::Internal(message) => Self::new(Kind::Runtime, message),
        }
    }
}
#[derive(Clone, Deserialize)]
#[serde(deny_unknown_fields)]
/// Plugin options deserialized from the SDK kwargs.
pub struct Options {
    /// Accepted version of this plugin payload.
    pub version: u8,
    /// Prepared operation code.
    pub code: u8,
    /// Whether the companion represents a logical scalar.
    pub scalar: bool,
    /// Reference clock in two signed limbs.
    pub reference: Option<(i64, i64)>,
    /// Public entry used in diagnostics.
    pub entry: String,
}
fn target_names(code: u8) -> u8 {
    match code {
        102 => 1,
        103 => 2,
        _ => 0,
    }
}
fn targeted(code: u8) -> bool {
    code == 11 || (100..=104).contains(&code)
}
fn temporal(source: &Field) -> Result<Option<&TimeZone>, Failure> {
    match source.dtype() {
        DataType::Date => Ok(None),
        DataType::Datetime(_, zone) => Ok(zone.as_ref()),
        _ => Err(Failure::new(
            Kind::Type,
            "requires a Date or Datetime source",
        )),
    }
}
const TIME_NAMES: [&str; 9] = [
    "tm_year", "tm_mon", "tm_mday", "tm_hour", "tm_min", "tm_sec", "tm_wday", "tm_yday", "tm_isdst",
];
const ISO_FIELDS: [(&str, DataType); 3] = [
    ("year", DataType::Int64),
    ("week", DataType::UInt32),
    ("day", DataType::UInt32),
];

fn meta(source: &Field, options: &Options) -> Result<Field, Failure> {
    temporal(source)?;
    let dtype = match options.code {
        0..=12 | 20..=31 => DataType::Int64,
        100..=109 => DataType::Boolean,
        201 => DataType::Struct(
            ISO_FIELDS
                .into_iter()
                .map(|(name, dtype)| Field::new(name.into(), dtype))
                .collect(),
        ),
        202 | 203 => DataType::Struct(
            TIME_NAMES
                .into_iter()
                .enumerate()
                .map(|(i, name)| {
                    Field::new(
                        name.into(),
                        match i {
                            0 => DataType::Int64,
                            7 => DataType::Int16,
                            _ => DataType::Int8,
                        },
                    )
                })
                .collect(),
        ),
        _ => return Err(Failure::new(Kind::Value, "unknown calendar query")),
    };
    if options.version != crate::wire::VERSION {
        return Err(Failure::new(
            Kind::Value,
            "unsupported query preparation version",
        ));
    }
    Ok(Field::new(source.name().clone(), dtype))
}
use super::input::visit_nanos as visit;
fn single<const Q: u8>(
    inputs: &[Series],
    options: &Options,
    local_rules: impl FnOnce() -> Result<Zone, Failure>,
) -> Result<Series, Failure> {
    let source = &inputs[0];
    let boolean = (100..200).contains(&Q);
    let targets = if targeted(Q) {
        let values = super::operations::query_values(&inputs[1], options.scalar, target_names(Q))?;
        if values.len().is_some_and(|len| len != source.len()) {
            return Err(Failure::new(
                Kind::Value,
                "query target length must equal source length; a one-element collection is not a scalar",
            ));
        }
        Some(values)
    } else {
        None
    };
    let zone_name = temporal(&Field::new(source.name().clone(), source.dtype().clone()))?.cloned();
    let clock = Q == 107 || Q == 108;
    let reference = if clock && source.null_count() != source.len() {
        let (high, low) = options
            .reference
            .ok_or_else(|| Failure::new(Kind::Runtime, "missing prepared query reference"))?;
        let utc = (i128::from(high) << 64) | i128::from(low as u64);
        Some(if zone_name.is_some() {
            utc
        } else {
            local_rules()?.wall(utc)?
        })
    } else {
        None
    };
    // Every supported native zone offset is an integral number of seconds.
    // Fraction fields therefore need no regional calendar/offset lookup.
    let zone = if clock || matches!(Q, 10 | 26 | 27) {
        None
    } else {
        zone_name
            .as_ref()
            .map(|key| Zone::named(key.as_str()))
            .transpose()
            .map_err(|e| Failure::new(Kind::Value, e))?
    };
    let mut integers = PrimitiveChunkedBuilder::<Int64Type>::new(
        source.name().clone(),
        if boolean { 0 } else { source.len() },
    );
    let mut flags = BooleanChunkedBuilder::new(
        source.name().clone(),
        if boolean { source.len() } else { 0 },
    );
    let mut cached = None;
    visit(source, |row, value| {
        let selected = targets.as_ref().and_then(|target| target.get(row));
        let Some(instant) = value else {
            if boolean {
                flags.append_value(false)
            } else {
                integers.append_null()
            };
            return Ok(());
        };
        let value = (|| {
            Ok::<Option<i64>, Failure>(if clock {
                let reference = reference
                    .ok_or_else(|| Failure::new(Kind::Runtime, "missing query reference"))?;
                Some(i64::from(if Q == 107 {
                    instant < reference
                } else {
                    instant > reference
                }))
            } else if Q == 12 {
                zone.as_ref()
                    .map(|zone| zone.offset_seconds(instant).map(i64::from))
                    .transpose()?
            } else if Q == 106 {
                Some(i64::from(
                    zone.as_ref()
                        .map(|zone| zone.is_dst(instant))
                        .transpose()?
                        .unwrap_or(false),
                ))
            } else {
                let wall = zone
                    .as_ref()
                    .map_or(Ok(instant), |zone| zone.wall(instant))?;
                Some(
                    crate::calendar_query::fact::<Q>(wall, selected, &mut cached)
                        .map_err(Failure::from)?,
                )
            })
        })()
        .map_err(|e| e.at(row))?;
        if boolean {
            flags.append_value(value.is_some_and(|v| v != 0));
        } else if let Some(value) = value {
            integers.append_value(value)
        } else {
            integers.append_null()
        };
        Ok(())
    })?;
    Ok(if boolean {
        flags.finish().into_series()
    } else {
        integers.finish().into_series()
    })
}
fn table(source: &Series, options: &Options) -> Result<Series, Failure> {
    let iso = options.code == 201;
    let utc = options.code == 203;
    let name = temporal(&Field::new(source.name().clone(), source.dtype().clone()))?.cloned();
    let zone = if utc {
        None
    } else {
        name.as_ref()
            .map(|key| Zone::named(key.as_str()))
            .transpose()
            .map_err(|e| Failure::new(Kind::Value, e))?
    };
    let names: Vec<&str> = if iso {
        ISO_FIELDS.into_iter().map(|(name, _)| name).collect()
    } else {
        TIME_NAMES.to_vec()
    };
    let mut builders: Vec<_> = names
        .iter()
        .map(|name| PrimitiveChunkedBuilder::<Int64Type>::new((*name).into(), source.len()))
        .collect();
    // Consecutive instants often share a local day. Cache only its requested
    // calendar facts; clock fields and DST remain specific to each instant.
    let mut cached_day: Option<(i64, [i64; 3], i64)> = None;
    visit(source, |row, value| {
        let Some(instant) = value else {
            for builder in &mut builders {
                builder.append_null();
            }
            return Ok(());
        };
        let result = (|| {
            let (wall, daylight) = match &zone {
                Some(zone) if iso => (zone.wall(instant)?, -1),
                Some(zone) => zone.wall_daylight(instant)?,
                None => (instant, if utc { 0 } else { -1 }),
            };
            let ordinal = i64::try_from(wall.div_euclid(DAY) + 719_163)
                .map_err(|_| Failure::new(Kind::Capacity, "calendar day overflow"))?;
            let (day_fields, first) = match cached_day {
                Some((day, fields, first)) if day == ordinal => (fields, first),
                _ => {
                    let date = rstimes_core::calendar::from_ordinal(ordinal)
                        .map_err(|e| Failure::new(Kind::Capacity, e))?;
                    let (fields, first) = if iso {
                        (crate::calendar_query::iso_at(date[0], ordinal)?, 0)
                    } else {
                        let first = rstimes_core::calendar::checked_ordinal(date[0], 1, 1)
                            .map_err(|e| Failure::new(Kind::Capacity, e))?;
                        (date, first)
                    };
                    cached_day = Some((ordinal, fields, first));
                    (fields, first)
                }
            };
            if iso {
                for (builder, value) in builders.iter_mut().zip(day_fields) {
                    builder.append_value(value);
                }
            } else {
                let clock = wall.rem_euclid(DAY);
                let values = [
                    day_fields[0],
                    day_fields[1],
                    day_fields[2],
                    (clock / 3_600_000_000_000) as i64,
                    (clock / 60_000_000_000 % 60) as i64,
                    (clock / 1_000_000_000 % 60) as i64,
                    (ordinal - 1).rem_euclid(7),
                    ordinal - first + 1,
                    daylight,
                ];
                for (builder, value) in builders.iter_mut().zip(values) {
                    builder.append_value(value);
                }
            }
            Ok(())
        })();
        result.map_err(|e: Failure| e.at(row))
    })?;
    let mut columns = Vec::with_capacity(names.len());
    for (index, builder) in builders.into_iter().enumerate() {
        let column = builder.finish().into_series();
        let dtype = if iso {
            ISO_FIELDS[index].1.clone()
        } else {
            match index {
                0 => DataType::Int64,
                7 => DataType::Int16,
                _ => DataType::Int8,
            }
        };
        columns.push(
            column
                .strict_cast(&dtype)
                .map_err(|e| Failure::new(Kind::Capacity, e.to_string()))?,
        );
    }
    let validity = columns[0].chunks()[0].validity().cloned();
    Ok(
        StructChunked::from_series(source.name().clone(), source.len(), columns.iter())
            .map_err(|e| Failure::new(Kind::Runtime, e.to_string()))?
            .with_outer_validity(validity)
            .into_series(),
    )
}
/// Run the prepared operation on native Series without Python objects.
pub fn execute(
    inputs: &[Series],
    options: &Options,
    local_rules: impl FnOnce() -> Result<Zone, Failure>,
) -> Result<Series, Failure> {
    if inputs.len() != 1 + usize::from(targeted(options.code)) {
        return Err(Failure::new(Kind::Value, "invalid query input count"));
    }
    meta(
        &Field::new(inputs[0].name().clone(), inputs[0].dtype().clone()),
        options,
    )?;
    if options.code >= 201 {
        return table(&inputs[0], options);
    }
    macro_rules! dispatch{($($id:literal),*)=>{match options.code{$($id=>single::<$id>(inputs,options,local_rules),)*_=>Err(Failure::new(Kind::Value,"unknown query code"))}};}
    dispatch!(
        0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31,
        100, 101, 102, 103, 104, 105, 106, 107, 108, 109
    )
}
/// Infer the output field from input fields and validated plugin arguments.
pub fn output_field(fields: &[Field], options: Options) -> PolarsResult<Field> {
    polars_ensure!(fields.len()==1+usize::from(targeted(options.code)),InvalidOperation:"invalid query input count");
    if targeted(options.code) {
        polars_ensure!(fields[1].dtype().is_integer()||(target_names(options.code)!=0&&fields[1].dtype()==&DataType::String),InvalidOperation:"query targets require integers or supported names without missing values");
    }
    meta(&fields[0], &options).map_err(|e| e.polars(&options.entry))
}
/// Evaluate the query expression on native Series.
pub fn pldt_query(
    inputs: &[Series],
    kwargs: Options,
    local_rules: impl FnOnce() -> Result<Zone, Failure>,
) -> PolarsResult<Series> {
    execute(inputs, &kwargs, local_rules).map_err(|e| e.polars(&kwargs.entry))
}
