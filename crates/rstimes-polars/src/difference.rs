//! Boundary difference reads exact target coordinates and emits one Int64 column.
use super::finish::{Failure, Kind};
use crate::batch_shape::Column;
use crate::boundary_count::{self, BoundaryIndex, Bucket, CalendarIndex, FixedIndex, TickBucket};
use crate::epoch::Unit;
use crate::parser::config::NativeRules;
use crate::parser::fields::{Lenient, Nano, Precision};
use crate::parser::text::UnicodeVersion;
use polars::prelude::*;
use serde::Deserialize;
/// Public entry for failures in the boundary-difference operation.
pub const ENTRY: &str = "Pldt.pldt.diff";
const DAY: i128 = 86_400_000_000_000;
impl From<boundary_count::Error> for Failure {
    fn from(error: boundary_count::Error) -> Self {
        match error {
            boundary_count::Error::Value(message) => Self::new(Kind::Value, message),
            boundary_count::Error::Capacity(message) => Self::new(Kind::Capacity, message),
        }
    }
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
/// Plugin options deserialized from the SDK kwargs.
pub struct Options {
    /// Accepted version of this plugin payload.
    pub version: u8,
    /// Requested or inferred date resolution.
    pub unit: String,
    /// Whether to discard the sign of a boundary count.
    pub absolute: bool,
    /// Whether to count one, both, or neither endpoint.
    pub inclusive: String,
    /// Whether the companion represents a logical scalar.
    pub scalar: bool,
    /// Physical representation of the companion column.
    pub storage: u8,
    /// NumPy unit code and positive multiplier for physical input ticks.
    pub numpy: Option<(i32, i32)>,
    /// Whether the prepared date coordinates represent known instants.
    pub aware: bool,
}
fn roles(options: &Options) -> Result<(Bucket, i128), Failure> {
    if options.version != crate::wire::VERSION || options.storage > 2 {
        return Err(Failure::new(
            Kind::Value,
            "invalid boundary-diff preparation",
        ));
    }
    Ok((
        Bucket::parse(&options.unit)?,
        match options.inclusive.as_str() {
            "one" => 0,
            "both" => 1,
            "neither" => -1,
            _ => {
                return Err(Failure::new(
                    Kind::Value,
                    "inclusive must be 'one', 'both' or 'neither'",
                ));
            }
        },
    ))
}
fn source_meta(source: &Field) -> Result<(Unit, bool), Failure> {
    match source.dtype() {
        DataType::Datetime(unit, zone) => Ok((super::input::epoch_unit(*unit), zone.is_some())),
        DataType::Date => Ok((Unit::Millisecond, false)),
        _ => Err(Failure::new(
            Kind::Type,
            "boundary diff requires a Date or Datetime source",
        )),
    }
}
fn target_schema(field: &Field, source_aware: bool, options: &Options) -> Result<(), Failure> {
    match (options.storage, field.dtype()) {
        (2, DataType::Binary) => Ok(()),
        (1, DataType::Int64) if options.numpy.is_some() => {
            if options.aware != source_aware {
                return Err(Failure::new(
                    Kind::Type,
                    "cannot mix naive and aware date columns",
                ));
            }
            Ok(())
        }
        (0, DataType::Datetime(_, zone)) => {
            if zone.is_some() == source_aware {
                Ok(())
            } else {
                Err(Failure::new(
                    Kind::Type,
                    "cannot mix naive and aware date columns",
                ))
            }
        }
        (0, DataType::Date) => {
            if source_aware {
                Err(Failure::new(
                    Kind::Type,
                    "cannot mix naive and aware date columns",
                ))
            } else {
                Ok(())
            }
        }
        (0, DataType::String | DataType::Null | DataType::Float32 | DataType::Float64) => Ok(()),
        (0, dtype) if dtype.is_integer() => Ok(()),
        _ => Err(Failure::new(
            Kind::Type,
            "targets require dates, text or numeric seconds; Boolean/duration/binary values are not dates",
        )),
    }
}
fn read_targets(
    source: &Series,
    source_aware: bool,
    options: &Options,
    unicode: UnicodeVersion,
) -> Result<Column<Option<i128>>, Failure> {
    target_schema(
        &Field::new(source.name().clone(), source.dtype().clone()),
        source_aware,
        options,
    )?;
    let mut values = Vec::with_capacity(source.len());
    let mut push = |value: Option<(i128, bool)>| -> Result<(), Failure> {
        if value.is_some_and(|(_, aware)| aware != source_aware) {
            return Err(Failure::new(
                Kind::Type,
                "cannot mix naive and aware date targets; prepare the target timezone explicitly",
            ));
        }
        values.push(value.map(|(nanos, _)| nanos));
        Ok(())
    };
    if options.storage == 2 {
        for (row, value) in source
            .binary()
            .map_err(|e| Failure::new(Kind::Type, e.to_string()))?
            .iter()
            .enumerate()
        {
            let value = value
                .map(crate::wire::unpack_date)
                .transpose()
                .map_err(|e: Failure| e.at(row))?;
            push(value).map_err(|e| e.at(row))?;
        }
    } else if options.storage == 1 {
        let (code, multiplier) = options
            .numpy
            .ok_or_else(|| Failure::new(Kind::Value, "missing NumPy target unit"))?;
        rstimes_core::epoch::numpy_date_unit(code)
            .map_err(|e| Failure::new(Kind::Value, super::input::numpy_epoch_error(e)))?;
        for (row, value) in source
            .i64()
            .map_err(|e| Failure::new(Kind::Type, e.to_string()))?
            .iter()
            .enumerate()
        {
            let value = value
                .filter(|v| *v != i64::MIN)
                .map(|value| {
                    rstimes_core::epoch::decode_numpy_ticks(value, code, multiplier)
                        .map(|parsed| (parsed.nanos, options.aware))
                })
                .transpose()
                .map_err(|e| {
                    Failure::new(Kind::Capacity, super::input::numpy_epoch_error(e)).at(row)
                })?;
            push(value).map_err(|e| e.at(row))?;
        }
    } else {
        match source.dtype() {
            DataType::Datetime(unit, zone) => {
                let quantum = super::input::epoch_unit(*unit).nanos();
                for value in source
                    .datetime()
                    .map_err(|e| Failure::new(Kind::Type, e.to_string()))?
                    .physical()
                    .iter()
                {
                    push(value.map(|v| (i128::from(v) * quantum, zone.is_some())))?;
                }
            }
            DataType::Date => {
                for value in source
                    .date()
                    .map_err(|e| Failure::new(Kind::Type, e.to_string()))?
                    .physical()
                    .iter()
                {
                    push(value.map(|v| (i128::from(v) * DAY, false)))?;
                }
            }
            DataType::Null => {
                for _ in 0..source.len() {
                    push(None)?;
                }
            }
            DataType::String => {
                let mut rules = NativeRules::library();
                let mut scratch = crate::parser::native::Scratch::new(unicode);
                let prepared = crate::parser::native::Options {
                    default: None,
                    yearfirst: None,
                    dayfirst: None,
                    isoformat: true,
                };
                for (row, value) in source
                    .str()
                    .map_err(|e| Failure::new(Kind::Type, e.to_string()))?
                    .iter()
                    .enumerate()
                {
                    let value = value
                        .filter(|v| !super::text::missing(v))
                        .map(|value| {
                            let parsed = crate::parser::native::parse::<Nano<Lenient>>(
                                value,
                                &mut scratch,
                                &mut rules,
                                prepared,
                            )
                            .map_err(|e| Failure::new(Kind::Parse, e.to_string()))?;
                            let mut nanos = super::finish::fields_nanos(
                                parsed.completed.map(i64::from),
                                i64::from(parsed.fields.fraction.tail()),
                            )?;
                            let aware = parsed.region.is_some() || parsed.fields.is_tzoffset_set();
                            if let Some(region) = parsed.region {
                                let zone = crate::temporal_zone::Zone::named(&region.key)
                                    .map_err(|e| Failure::new(Kind::Value, e))?;
                                nanos = match zone.candidates(nanos)? {
                                    crate::temporal_zone::Candidates::One(value) => value,
                                    crate::temporal_zone::Candidates::Repeated(first, _) => first,
                                    _ => {
                                        return Err(Failure::new(
                                            Kind::Value,
                                            "date target is a nonexistent local time",
                                        ));
                                    }
                                };
                            } else if parsed.fields.is_tzoffset_set() {
                                nanos -= i128::from(parsed.fields.timezone_microseconds()) * 1000;
                            }
                            Ok((nanos, aware))
                        })
                        .transpose()
                        .map_err(|e: Failure| e.at(row))?;
                    push(value).map_err(|e| e.at(row))?;
                }
            }
            DataType::Float32 | DataType::Float64 => {
                let source = source
                    .cast(&DataType::Float64)
                    .map_err(|e| Failure::new(Kind::Type, e.to_string()))?;
                for (row, value) in source
                    .f64()
                    .map_err(|e| Failure::new(Kind::Type, e.to_string()))?
                    .iter()
                    .enumerate()
                {
                    let value = value
                        .filter(|v| !v.is_nan())
                        .map(|v| {
                            crate::precision::float_epoch_nanos(v, 1_000_000_000)
                                .map(|ns| (ns, false))
                        })
                        .transpose()
                        .map_err(|_| {
                            Failure::new(Kind::Capacity, "numeric seconds exceed native range")
                                .at(row)
                        })?;
                    push(value).map_err(|e| e.at(row))?;
                }
            }
            _ => {
                let source = source
                    .strict_cast(&DataType::Int128)
                    .map_err(|e| Failure::new(Kind::Capacity, e.to_string()))?;
                for (row, value) in source
                    .i128()
                    .map_err(|e| Failure::new(Kind::Type, e.to_string()))?
                    .iter()
                    .enumerate()
                {
                    let value = value
                        .map(|v| {
                            v.checked_mul(1_000_000_000)
                                .ok_or_else(|| {
                                    Failure::new(
                                        Kind::Capacity,
                                        "numeric seconds exceed native range",
                                    )
                                })
                                .map(|ns| (ns, false))
                        })
                        .transpose()
                        .map_err(|e| e.at(row))?;
                    push(value).map_err(|e| e.at(row))?;
                }
            }
        }
    }
    if options.scalar {
        if values.len() != 1 {
            return Err(Failure::new(
                Kind::Value,
                "scalar target must contain one value",
            ));
        }
        Ok(Column::Scalar(values[0]))
    } else {
        Ok(Column::Values(values))
    }
}
fn calculate<I: BoundaryIndex>(
    source: &Series,
    targets: &Column<Option<i128>>,
    mut index: I,
    bucket: Bucket,
    options: &Options,
    adjustment: i128,
) -> Result<Series, Failure> {
    let scalar = match targets {
        Column::Scalar(Some(nanos)) => Some(bucket.index(*nanos)?),
        _ => None,
    };
    let mut output = PrimitiveChunkedBuilder::<Int64Type>::new(source.name().clone(), source.len());
    let mut push = |row: usize, tick: Option<i64>| -> Result<(), Failure> {
        let target = targets.get(row);
        let value = if let (Some(tick), Some(nanos)) = (tick, target) {
            let left = index
                .source(tick)
                .map_err(Failure::from)
                .map_err(|e| e.at(row))?;
            let right = if let Some(value) = scalar {
                value
            } else {
                index
                    .target(nanos)
                    .map_err(Failure::from)
                    .map_err(|e| e.at(row))?
            };
            Some(
                boundary_count::finish(left, right, options.absolute, adjustment)
                    .map_err(Failure::from)
                    .map_err(|e| e.at(row))?,
            )
        } else {
            None
        };
        output.append_option(value);
        Ok(())
    };
    super::input::visit_ticks(source, &mut push)?;
    Ok(output.finish().into_series())
}
/// Run the prepared operation on native Series without Python objects.
pub fn execute(
    inputs: &[Series],
    options: &Options,
    unicode: UnicodeVersion,
) -> Result<Series, Failure> {
    if inputs.len() != 2 {
        return Err(Failure::new(
            Kind::Value,
            "boundary diff requires source and target",
        ));
    }
    let (bucket, adjustment) = roles(options)?;
    let source = &inputs[0];
    let (unit, aware) = source_meta(&Field::new(source.name().clone(), source.dtype().clone()))?;
    if !options.scalar && inputs[1].len() != source.len() {
        return Err(Failure::new(
            Kind::Value,
            "target length must equal source length; a one-element collection is not a scalar",
        ));
    }
    let targets = read_targets(&inputs[1], aware, options, unicode)?;
    match bucket {
        Bucket::Calendar(kind) => calculate(
            source,
            &targets,
            CalendarIndex::new(kind, unit),
            bucket,
            options,
            adjustment,
        ),
        _ => calculate(
            source,
            &targets,
            FixedIndex {
                source: TickBucket::new(bucket, unit),
                target: bucket,
            },
            bucket,
            options,
            adjustment,
        ),
    }
}
/// Infer the output field from input fields and validated plugin arguments.
pub fn output_field(fields: &[Field], kwargs: Options) -> PolarsResult<Field> {
    polars_ensure!(fields.len()==2,InvalidOperation:"boundary diff needs source and target");
    roles(&kwargs).map_err(|e| e.polars(ENTRY))?;
    let (_, aware) = source_meta(&fields[0]).map_err(|e| e.polars(ENTRY))?;
    target_schema(&fields[1], aware, &kwargs).map_err(|e| e.polars(ENTRY))?;
    Ok(Field::new(fields[0].name().clone(), DataType::Int64))
}
/// Evaluate the diff expression on native Series.
pub fn pldt_diff(
    inputs: &[Series],
    kwargs: Options,
    unicode: UnicodeVersion,
) -> PolarsResult<Series> {
    execute(inputs, &kwargs, unicode).map_err(|e| e.polars(ENTRY))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn wide_numpy_epoch_overflow_stays_in_the_polars_error_channel() {
        let source = Int64Chunked::from_slice("source".into(), &[0])
            .into_datetime(TimeUnit::Nanoseconds, None)
            .into_series();
        let target = Series::new("target".into(), [i64::MAX]);
        let options = Options {
            version: 1,
            unit: "ns".into(),
            absolute: false,
            inclusive: "one".into(),
            scalar: false,
            storage: 1,
            numpy: Some((0, 1_000_000)),
            aware: false,
        };
        let error = pldt_diff(&[source, target], options, UnicodeVersion::V17_0).unwrap_err();
        let message = error.to_string();
        assert!(message.contains("batch item 0"));
        assert!(message.contains("OverflowError: NumPy datetime epoch overflow"));
    }
}
