//! Exact Delta, elapsed-duration and date arithmetic with host-only callbacks.
use super::finish::{Failure, Kind};

use crate::epoch::Unit;
use rstimes_core::delta::value::DeltaValue;

use crate::temporal_zone::Zone;
use polars::prelude::*;
use serde::{Deserialize, Serialize};
/// Exact temporal operand after host protocol extraction.
#[derive(Clone, Copy)]
pub enum Value {
    /// Canonical calendar delta.
    Delta(DeltaValue),
    /// Fixed duration in nanoseconds.
    Span(i128),
    /// Epoch nanoseconds and awareness.
    Date(i128, bool),
    /// Missing value with its operand role.
    Missing(u8),
}

const DAY: i128 = 86_400_000_000_000;
#[derive(Serialize, Deserialize)]
/// Serializable temporal operand with exact integer coordinates.
pub enum Wire {
    /// Select delta processing.
    Delta([i64; 17]),
    /// Exact fixed duration in nanoseconds.
    Span(#[serde(with = "crate::serde_values::signed_128")] i128),
    /// Select date processing.
    Date(
        #[serde(with = "crate::serde_values::signed_128")] i128,
        bool,
    ),
    /// Represent this case as a missing value.
    Missing(u8),
}
impl Wire {
    /// Decode the prepared record into its native value.
    pub fn native(&self) -> Result<Value, Failure> {
        Ok(match self {
            Self::Delta(value) => Value::Delta(canonical_delta(*value)?),
            Self::Span(value) => Value::Span(*value),
            Self::Date(value, aware) => Value::Date(*value, *aware),
            Self::Missing(kind) => Value::Missing(*kind),
        })
    }
    /// Prepare the exact wire representation of a native operand.
    pub fn from_native(value: Value) -> Self {
        match value {
            Value::Delta(value) => Self::Delta(value.core17()),
            Value::Span(value) => Self::Span(value),
            Value::Date(value, aware) => Self::Date(value, aware),
            Value::Missing(kind) => Self::Missing(kind),
        }
    }
}
fn canonical_delta(fields: [i64; 17]) -> Result<DeltaValue, Failure> {
    DeltaValue::from_core17(fields)
        .map_err(|_| Failure::new(Kind::Value, "invalid prepared Delta canonical fields"))
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
/// Prepared temporal operand and scalar or positional shape metadata.
pub struct Data {
    /// Accepted version of this plugin payload.
    pub version: u8,
    /// Native error or operand discriminator.
    pub kind: u8,
    /// Requested or inferred date resolution.
    pub unit: String,
    /// Whether the companion represents a logical scalar.
    pub scalar: bool,
    /// Shared awareness domain if known.
    pub domain: Option<bool>,
    /// Prepared coordinates or operands in positional order.
    pub values: Vec<Wire>,
}
/// Identify the native temporal operand role.
pub fn kind(value: &Value) -> u8 {
    match value {
        Value::Delta(_) => 1,
        Value::Span(_) => 2,
        Value::Date(_, _) => 3,
        Value::Missing(kind) => *kind,
    }
}
fn selected(unit: &str) -> Result<Unit, Failure> {
    match unit {
        "s" => Ok(Unit::Second),
        "ms" => Ok(Unit::Millisecond),
        "us" => Ok(Unit::Microsecond),
        "ns" => Ok(Unit::Nanosecond),
        _ => Err(Failure::new(
            Kind::Value,
            "invalid prepared temporal resolution",
        )),
    }
}
/// Read native temporal operands and their metadata.
pub fn column_values(source: &Series) -> Result<Data, Failure> {
    let (unit, kind, domain) = match source.dtype() {
        DataType::Datetime(unit, zone) => {
            (super::input::epoch_unit(*unit), 3, Some(zone.is_some()))
        }
        DataType::Date => (Unit::Millisecond, 3, Some(false)),
        DataType::Duration(unit) => (super::input::epoch_unit(*unit), 2, None),
        _ => {
            return Err(Failure::new(
                Kind::Type,
                "arithmetic columns require Date/Datetime/Duration or actual Object Delta values",
            ));
        }
    };
    let mut values = Vec::with_capacity(source.len());
    match source.dtype() {
        DataType::Date => {
            for value in source
                .date()
                .map_err(|e| Failure::new(Kind::Type, e.to_string()))?
                .physical()
                .iter()
            {
                values.push(
                    value.map_or(Wire::Missing(3), |v| Wire::Date(i128::from(v) * DAY, false)),
                )
            }
        }
        DataType::Datetime(_, _) => {
            for value in source
                .datetime()
                .map_err(|e| Failure::new(Kind::Type, e.to_string()))?
                .physical()
                .iter()
            {
                values.push(value.map_or(Wire::Missing(3), |v| {
                    Wire::Date(i128::from(v) * unit.nanos(), domain == Some(true))
                }))
            }
        }
        DataType::Duration(_) => {
            for value in source
                .duration()
                .map_err(|e| Failure::new(Kind::Type, e.to_string()))?
                .physical()
                .iter()
            {
                values.push(value.map_or(Wire::Missing(2), |v| {
                    Wire::Span(i128::from(v) * unit.nanos())
                }))
            }
        }
        _ => {
            return Err(Failure::new(
                Kind::Runtime,
                "validated temporal column dtype was lost",
            ));
        }
    }
    Ok(Data {
        version: 1,
        kind,
        unit: unit.name().into(),
        scalar: false,
        domain,
        values,
    })
}
/// Read resolution and timezone metadata from a temporal dtype.
pub fn date_meta(source: &DataType) -> Result<(Unit, Option<&TimeZone>), Failure> {
    match source {
        DataType::Datetime(unit, zone) => Ok((super::input::epoch_unit(*unit), zone.as_ref())),
        DataType::Date => Ok((Unit::Millisecond, None)),
        _ => Err(Failure::new(Kind::Type, "requires a Date/Datetime source")),
    }
}
/// Resolve output unit and dtype for the prepared operands.
pub fn result_meta(
    source: &DataType,
    data: &Data,
    subtract: bool,
    return_only: bool,
) -> Result<(Unit, DataType), Failure> {
    if data.version != crate::wire::VERSION
        || !matches!(data.kind, 1..=3)
        || (data.scalar && data.values.len() != 1)
    {
        return Err(Failure::new(
            Kind::Runtime,
            "invalid temporal operand preparation",
        ));
    }
    let (unit, zone) = date_meta(source)?;
    if data.kind == 3 {
        if !subtract && !return_only {
            return Err(Failure::new(
                Kind::Type,
                "adding two dates has no date meaning",
            ));
        }
        if data.domain.is_some_and(|aware| aware != zone.is_some()) {
            return Err(Failure::new(
                Kind::Type,
                "date domains must have matching timezone awareness",
            ));
        }
        let chosen = if return_only {
            unit
        } else {
            unit.max(selected(&data.unit)?)
        };
        Ok((
            chosen,
            if return_only {
                DataType::Datetime(super::input::resolution(unit), zone.cloned())
            } else {
                DataType::Duration(super::input::resolution(chosen))
            },
        ))
    } else {
        Ok((
            unit,
            DataType::Datetime(super::input::resolution(unit), zone.cloned()),
        ))
    }
}
/// Apply a canonical calendar delta to a local coordinate.
pub fn civil_apply(value: &DeltaValue, wall: i128, sign: i64) -> Result<i128, Failure> {
    let (year, month, day) = crate::civil::from_ordinal(wall.div_euclid(DAY) + 719_163)
        .map_err(|m| Failure::new(Kind::Capacity, m))?;
    let result = crate::civil::apply(
        value,
        crate::civil::CivilNs {
            year,
            month,
            day,
            clock_ns: wall.rem_euclid(DAY) as u64,
        },
        sign,
    )
    .map_err(|m| Failure::new(Kind::Capacity, m))?;
    let ordinal = crate::civil::ordinal(result.year, result.month, result.day)
        .map_err(|m| Failure::new(Kind::Capacity, m))?;
    ordinal
        .checked_sub(719_163)
        .and_then(|value| value.checked_mul(DAY))
        .and_then(|value| value.checked_add(i128::from(result.clock_ns)))
        .ok_or_else(|| Failure::new(Kind::Capacity, "Delta result exceeds native calendar range"))
}
/// Evaluate one pair of prepared temporal operands.
pub fn one(
    source: i128,
    value: &Value,
    zone: Option<&Zone>,
    subtract: bool,
    return_only: bool,
) -> Result<Option<i128>, Failure> {
    let sign = if subtract { -1 } else { 1 };
    Ok(match value {
        Value::Missing(_) => None,
        Value::Date(value, aware) => {
            if *aware != zone.is_some() {
                return Err(Failure::new(
                    Kind::Type,
                    "date result and source must have matching timezone awareness",
                ));
            }
            Some(if return_only {
                *value
            } else {
                source.checked_sub(*value).ok_or_else(|| {
                    Failure::new(Kind::Capacity, "date difference exceeds native range")
                })?
            })
        }
        Value::Span(value) => Some(
            value
                .checked_mul(i128::from(sign))
                .and_then(|amount| source.checked_add(amount))
                .ok_or_else(|| {
                    Failure::new(
                        Kind::Capacity,
                        "elapsed duration arithmetic exceeds native range",
                    )
                })?,
        ),
        Value::Delta(value) => {
            let wall = zone.map_or(Ok(source), |zone| zone.wall(source))?;
            let changed = civil_apply(value, wall, sign)?;
            Some(if changed == wall {
                source
            } else {
                match zone {
                    None => changed,
                    Some(zone) => {
                        if let Some(offset) = zone.fixed_seconds() {
                            changed - i128::from(offset) * 1_000_000_000
                        } else {
                            super::operations::automatic(changed, source, wall, zone)?
                        }
                    }
                }
            })
        }
    })
}
/// Project an exact coordinate into a supported physical tick.
pub fn project(value: i128, unit: Unit, row: usize) -> Result<i64, Failure> {
    crate::precision::epoch_tick(value, unit.nanos(), false).map_err(|error| match error {
        crate::precision::TickError::Precision => Failure::new(
            Kind::Value,
            "result precision does not fit the current unit; use as_unit explicitly",
        )
        .at(row),
        crate::precision::TickError::Capacity => Failure::new(
            Kind::Capacity,
            "result exceeds int64 capacity at the chosen unit; use as_unit explicitly",
        )
        .at(row),
    })
}
/// Assemble the final typed Series from prepared values.
pub fn finish(
    source: &Series,
    values: Vec<Option<i64>>,
    dtype: DataType,
) -> Result<Series, Failure> {
    let physical = Int64Chunked::from_iter_options(source.name().clone(), values.into_iter());
    typed_result(physical, dtype)
}

fn typed_result(physical: Int64Chunked, dtype: DataType) -> Result<Series, Failure> {
    match dtype {
        DataType::Datetime(unit, zone) => Ok(physical.into_datetime(unit, zone).into_series()),
        DataType::Duration(unit) => Ok(physical.into_duration(unit).into_series()),
        _ => Err(Failure::new(
            Kind::Runtime,
            "invalid native arithmetic result dtype",
        )),
    }
}

/// Evaluate the operation on native inputs and assemble its typed result.
pub fn calculate(
    source: &Series,
    data: &Data,
    subtract: bool,
    return_only: bool,
) -> Result<Series, Failure> {
    let (unit, dtype) = result_meta(source.dtype(), data, subtract, return_only)?;
    if !data.scalar && data.values.len() != source.len() {
        return Err(operand_length_error());
    }
    if data.scalar && !return_only {
        let value = data.values[0].native()?;
        let zone = arithmetic_zone(source)?;
        return calculate_rows(source, unit, dtype, |row, tick| {
            arithmetic_at(row, tick, &value, zone.as_ref(), subtract)
        });
    }
    let values = data
        .values
        .iter()
        .map(Wire::native)
        .collect::<Result<Vec<_>, _>>()?;
    let zone = arithmetic_zone(source)?;
    if return_only {
        // The callback already computed absolute dates, including its own nulls.
        // `one` ignores the source coordinate for dates in this projection mode.
        let mut output = Vec::with_capacity(source.len());
        for (row, value) in values.iter().enumerate() {
            output.push(
                one(0, value, zone.as_ref(), false, true)
                    .map_err(|error| error.at(row))?
                    .map(|value| project(value, unit, row))
                    .transpose()?,
            );
        }
        return finish(source, output, dtype);
    }
    calculate_rows(source, unit, dtype, |row, tick| {
        arithmetic_at(row, tick, &values[row], zone.as_ref(), subtract)
    })
}

fn arithmetic_zone(source: &Series) -> Result<Option<Zone>, Failure> {
    date_meta(source.dtype())?
        .1
        .map(|key| Zone::named(key.as_str()))
        .transpose()
        .map_err(|m| Failure::new(Kind::Value, m))
}

fn arithmetic_at(
    row: usize,
    tick: Option<i128>,
    other: &Value,
    zone: Option<&Zone>,
    subtract: bool,
) -> Result<Option<i128>, Failure> {
    if let Value::Date(_, aware) = other
        && *aware != zone.is_some()
    {
        return Err(Failure::new(
            Kind::Type,
            "date domains must have matching timezone awareness",
        )
        .at(row));
    }
    Ok(tick
        .map(|source| one(source, other, zone, subtract, false))
        .transpose()?
        .flatten())
}

fn calculate_rows(
    source: &Series,
    unit: Unit,
    dtype: DataType,
    mut calculate: impl FnMut(usize, Option<i128>) -> Result<Option<i128>, Failure>,
) -> Result<Series, Failure> {
    let mut output = PrimitiveChunkedBuilder::<Int64Type>::new(source.name().clone(), source.len());
    super::input::visit_nanos(source, |row, value| {
        output.append_option(
            calculate(row, value)?
                .map(|v| project(v, unit, row))
                .transpose()?,
        );
        Ok(())
    })?;
    typed_result(output.finish(), dtype)
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
/// Plugin options deserialized from the SDK kwargs.
pub struct Options {
    version: u8,
    prepared: crate::wire::Payload<Data>,
    subtract: bool,
    entry: String,
    scalar: bool,
}
fn check_version(version: u8) -> Result<(), Failure> {
    if version != crate::wire::VERSION {
        return Err(Failure::new(
            Kind::Value,
            "unsupported Delta plugin preparation version",
        ));
    }
    Ok(())
}

fn prepared_scalar(prepared: crate::wire::Payload<Data>) -> Result<Data, Failure> {
    let data: Data = prepared
        .into_value()
        .map_err(|e| Failure::new(Kind::Value, e.to_string()))?;
    if data.version != crate::wire::VERSION
        || data.kind != 1
        || !data.scalar
        || data.values.len() != 1
    {
        return Err(Failure::new(
            Kind::Value,
            "requires one ordinary Delta snapshot",
        ));
    }
    Ok(data)
}

fn delta_meta(source: &DataType) -> Result<(Unit, DataType), Failure> {
    let (unit, zone) = date_meta(source)?;
    Ok((
        unit,
        DataType::Datetime(super::input::resolution(unit), zone.cloned()),
    ))
}

fn operand_length_error() -> Failure {
    Failure::new(
        Kind::Value,
        "arithmetic operand collection must equal the complete source length; length-one collections are not scalar",
    )
}

fn delta_shape(source: &Series, len: usize) -> Result<(), Failure> {
    if source.len() != len {
        return Err(operand_length_error());
    }
    Ok(())
}

fn delta_fields(bytes: Option<&[u8]>, row: usize) -> Result<[i64; 17], Failure> {
    let bytes = bytes
        .ok_or_else(|| Failure::new(Kind::Type, "Delta increments cannot be missing").at(row))?;
    crate::wire::unpack_delta(bytes).map_err(|e| e.at(row))
}

fn delta_column(source: &Series, target: &Series, subtract: bool) -> Result<Series, Failure> {
    let bytes = target
        .binary()
        .map_err(|_| Failure::new(Kind::Type, "prepared Delta companion requires Binary dtype"))?;
    let result = (|| {
        let (unit, dtype) = delta_meta(source.dtype())?;
        delta_shape(source, bytes.len())?;
        let zone = arithmetic_zone(source)?;
        let mut values = bytes.iter();
        calculate_rows(source, unit, dtype, |row, tick| {
            let bytes = values.next().ok_or_else(|| {
                Failure::new(Kind::Runtime, "validated Delta companion length was lost")
            })?;
            let delta = Value::Delta(canonical_delta(delta_fields(bytes, row)?)?);
            arithmetic_at(row, tick, &delta, zone.as_ref(), subtract)
        })
    })();
    result.or_else(|error| delta_column_error(source, bytes, error))
}

#[cold]
fn delta_column_error(
    source: &Series,
    bytes: &BinaryChunked,
    error: Failure,
) -> Result<Series, Failure> {
    // The original batch validated all record layouts before shape, then all
    // canonical values before timezone or arithmetic. Replay validation only
    // on failure to preserve which error wins without storing decoded records.
    for (row, value) in bytes.iter().enumerate() {
        delta_fields(value, row)?;
    }
    delta_meta(source.dtype())?;
    delta_shape(source, bytes.len())?;
    for (row, value) in bytes.iter().enumerate() {
        canonical_delta(delta_fields(value, row)?)?;
    }
    Err(error)
}

/// Infer the output field from input fields and validated plugin arguments.
pub fn output_field(fields: &[Field], kwargs: Options) -> PolarsResult<Field> {
    polars_ensure!(fields.len()==if kwargs.scalar{1}else{2},InvalidOperation:"invalid Delta plugin input count");
    if !kwargs.scalar {
        polars_ensure!(fields[1].dtype()==&DataType::Binary,InvalidOperation:"Delta companion requires native Binary dtype")
    }
    let dtype = (|| {
        check_version(kwargs.version)?;
        let (_, dtype) = if kwargs.scalar {
            let data = prepared_scalar(kwargs.prepared)?;
            result_meta(fields[0].dtype(), &data, kwargs.subtract, false)?
        } else {
            delta_meta(fields[0].dtype())?
        };
        Ok::<_, Failure>(dtype)
    })()
    .map_err(|e| e.polars(&kwargs.entry))?;
    Ok(Field::new(fields[0].name().clone(), dtype))
}

/// Evaluate the delta expression on native Series.
pub fn pldt_delta(inputs: &[Series], kwargs: Options) -> PolarsResult<Series> {
    polars_ensure!(inputs.len()==if kwargs.scalar{1}else{2},InvalidOperation:"invalid Delta plugin input count");
    (|| {
        check_version(kwargs.version)?;
        if kwargs.scalar {
            let data = prepared_scalar(kwargs.prepared)?;
            calculate(&inputs[0], &data, kwargs.subtract, false)
        } else {
            delta_column(&inputs[0], &inputs[1], kwargs.subtract)
        }
    })()
    .map_err(|e| e.polars(&kwargs.entry))
}

#[cfg(test)]
mod tests {
    #[test]
    fn malformed_delta_record_precedes_an_earlier_result_overflow() {
        use super::*;
        let source = Int64Chunked::from_slice_options("time".into(), &[Some(i64::MAX), None])
            .into_datetime(TimeUnit::Nanoseconds, None)
            .into_series();
        let delta =
            DeltaValue::from_totals(0, 1, rstimes_core::delta::value::AbsoluteFields::EMPTY)
                .unwrap();
        let mut target = BinaryChunkedBuilder::new("delta".into(), 2);
        target.append_value(crate::wire::pack_delta(&delta.core17()));
        target.append_value([0]);
        let error = delta_column(&source, &target.finish().into_series(), false)
            .err()
            .unwrap();
        assert_eq!(error.row, Some(1));
        assert_eq!(&*error.message, "invalid canonical Delta record length");
    }

    #[test]
    fn delta_companion_rejects_unknown_outer_and_snapshot_versions() {
        use super::*;
        for (version, nested) in [(2, 1), (1, 2)] {
            let data = Data {
                version: nested,
                kind: 1,
                unit: "s".into(),
                scalar: true,
                domain: None,
                values: vec![Wire::Delta([0; 17])],
            };
            let options = Options {
                version,
                prepared: crate::wire::Payload::Typed(data),
                subtract: false,
                entry: "Pldt.add_delta".into(),
                scalar: true,
            };
            let fields = [Field::new(
                "date".into(),
                DataType::Datetime(TimeUnit::Nanoseconds, None),
            )];
            assert!(output_field(&fields, options).is_err());
        }
    }

    #[test]
    fn exact_delta_snapshot_executes_on_an_unattached_native_thread() {
        std::thread::spawn(|| {
            use polars::prelude::*;
            let delta = rstimes_core::delta::value::DeltaValue::from_totals(
                0,
                1,
                rstimes_core::delta::value::AbsoluteFields::EMPTY,
            )
            .unwrap();
            let data = super::Data {
                version: 1,
                kind: 1,
                unit: "s".into(),
                scalar: true,
                domain: None,
                values: vec![super::Wire::Delta(delta.core17())],
            };
            let encoded = crate::wire::encode(&data).unwrap();
            let decoded: super::Data = crate::wire::decode(&encoded).unwrap();
            let source = Series::new("time".into(), [Some(123456789i64), Some(i64::MIN), None])
                .cast(&DataType::Datetime(TimeUnit::Nanoseconds, None))
                .unwrap();
            let result = super::calculate(&source, &decoded, false, false)
                .map_err(|error| error.message)
                .unwrap();
            assert_eq!(
                result
                    .datetime()
                    .unwrap()
                    .physical()
                    .iter()
                    .collect::<Vec<_>>(),
                [Some(123456790), Some(i64::MIN + 1), None]
            );
        })
        .join()
        .unwrap();
    }
}
