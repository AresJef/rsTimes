//! Exact Delta, elapsed-duration and date arithmetic with host-only callbacks.
use super::finish::{Failure, Kind};
use crate::opcodes as op;

use crate::epoch::Unit;
use rstimes_core::delta::{CanonicalRecord, RecordError, value::DeltaValue};

use crate::TemporalOperand as Value;
use crate::temporal_zone::Zone;
use polars::prelude::*;
use serde::Deserialize;
const DAY: i128 = 86_400_000_000_000;
/// Prepared temporal operand and scalar or positional shape metadata.
pub struct Data {
    /// Version of this native preparation.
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
    pub values: Vec<Value>,
    /// Owned physical snapshot for ordinary temporal Series.
    pub physical: Option<Physical>,
}

/// Keep the operand compact across the eager preparation boundary.
pub enum Physical {
    /// Logical length of a storage-free missing column.
    Null(usize),
    /// Day coordinates.
    Days(Int32Chunked),
    /// Datetime or duration ticks with their native resolution.
    Ticks(Int64Chunked, Unit),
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
/// Borrow the physical ticks with their independent Duration validity.
pub fn duration_ticks(source: &Series) -> Result<&Int64Chunked, Failure> {
    source
        .duration()
        .map(|duration| duration.physical())
        .map_err(|error| Failure::new(Kind::Type, error.to_string()))
}

/// Read native temporal operands and their metadata.
pub fn column_values(source: &Series) -> Result<Data, Failure> {
    let (unit, kind, domain) = match source.dtype() {
        DataType::Datetime(unit, zone) => (
            super::input::epoch_unit(*unit),
            op::OPERAND_DATE,
            Some(zone.is_some()),
        ),
        DataType::Date => (Unit::Millisecond, op::OPERAND_DATE, Some(false)),
        DataType::Duration(unit) => (super::input::epoch_unit(*unit), op::OPERAND_SPAN, None),
        _ => {
            return Err(Failure::new(
                Kind::Type,
                "arithmetic columns require Date/Datetime/Duration or actual Object Delta values",
            ));
        }
    };
    // Freeze externally backed values before Python can re-enter. Preserve
    // independent validity without expanding each tick to a TemporalOperand.
    fn snapshot<T: PolarsNumericType>(values: &ChunkedArray<T>) -> ChunkedArray<T> {
        if values.null_count() == 0 {
            values.apply_values(std::convert::identity)
        } else {
            ChunkedArray::from_iter_options(values.name().clone(), values.iter())
        }
    }
    let physical = match source.dtype() {
        DataType::Date => Physical::Days(snapshot(
            source
                .date()
                .map_err(|e| Failure::new(Kind::Type, e.to_string()))?
                .physical(),
        )),
        DataType::Datetime(..) => Physical::Ticks(
            snapshot(
                source
                    .datetime()
                    .map_err(|e| Failure::new(Kind::Type, e.to_string()))?
                    .physical(),
            ),
            unit,
        ),
        _ => Physical::Ticks(snapshot(duration_ticks(source)?), unit),
    };
    Ok(Data {
        version: crate::wire::VERSION,
        kind,
        unit: unit.name().into(),
        scalar: false,
        domain,
        physical: Some(physical),
        values: Vec::new(),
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
        || !matches!(data.kind, op::OPERAND_DELTA..=op::OPERAND_DATE)
        || (data.scalar && data.values.len() != 1)
    {
        return Err(Failure::new(
            Kind::Runtime,
            "invalid temporal operand preparation",
        ));
    }
    let (unit, zone) = date_meta(source)?;
    if data.kind == op::OPERAND_DATE {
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
            let changed = crate::civil::apply_wall_delta(value, wall, sign)
                .map_err(|m| Failure::new(Kind::Capacity, m))?;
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
    crate::precision::unit_tick(value, unit, false).map_err(|error| match error {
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
    if let Some(physical) = &data.physical {
        // Both iterators advance by logical row, regardless of chunk boundaries.
        let pair = |dense: bool, other: &mut dyn Iterator<Item = Option<i128>>| {
            arithmetic_zone(source)?;
            calculate_rows(source, unit, dtype.clone(), dense, |_, left| {
                let right = other
                    .next()
                    .ok_or_else(|| Failure::new(Kind::Runtime, "missing arithmetic row"))?;
                if return_only {
                    return Ok(right);
                }
                Ok(left
                    .zip(right)
                    .map(|(left, right)| if subtract { left - right } else { left + right }))
            })
        };
        return match physical {
            Physical::Null(len) => {
                delta_shape(source, *len)?;
                arithmetic_zone(source)?;
                Ok(Series::full_null(source.name().clone(), *len, &dtype))
            }
            Physical::Days(days) => {
                delta_shape(source, days.len())?;
                pair(
                    days.null_count() == 0,
                    &mut days.iter().map(|v| v.map(|day| i128::from(day) * DAY)),
                )
            }
            Physical::Ticks(ticks, resolution) => {
                delta_shape(source, ticks.len())?;
                pair(
                    ticks.null_count() == 0,
                    &mut ticks
                        .iter()
                        .map(|v| v.map(|tick| i128::from(tick) * resolution.nanos())),
                )
            }
        };
    }
    if !data.scalar && data.values.len() != source.len() {
        return Err(operand_length_error());
    }
    if data.scalar && !return_only {
        return scalar_rows(source, unit, dtype, &data.values[0], subtract);
    }
    let values = data.values.as_slice();
    let zone = arithmetic_zone(source)?;
    if return_only {
        // The callback already computed absolute dates, including its own nulls.
        // `one` ignores the source coordinate for dates in this projection mode.
        let mut output = Vec::with_capacity(source.len());
        for (row, value) in values.iter().enumerate() {
            output.push(
                one(0, value, zone.as_ref(), false, true)
                    .map_err(|error| error_at_row(error, row))?
                    .map(|value| project(value, unit, row))
                    .transpose()?,
            );
        }
        return finish(source, output, dtype);
    }
    calculate_rows(source, unit, dtype, false, |row, tick| {
        arithmetic_at(tick, &values[row], zone.as_ref(), subtract)
    })
}

fn scalar_rows(
    source: &Series,
    unit: Unit,
    dtype: DataType,
    value: &Value,
    subtract: bool,
) -> Result<Series, Failure> {
    let zone = arithmetic_zone(source)?;
    let sign = if subtract { -1 } else { 1 };
    let offset = zone.as_ref().map_or(Some(0), Zone::fixed_seconds);
    if let (Value::Delta(fields), Some(seconds)) = (value, offset)
        && let Some(hours) = rstimes_core::calendar::PreparedDelta::new(*fields, sign)
            .map_err(|message| Failure::new(Kind::Runtime, message))?
            .whole_hours()
    {
        return tick_rows(source, dtype, |tick, row| {
            crate::civil::apply_fixed_hours_tick(
                tick,
                unit,
                i64::from(seconds) * 1_000_000,
                fields,
                hours,
                sign,
            )
            // Preserve the wide kernel's cancellation and exact error on exceptional rows.
            .or_else(|_| {
                let ns = i128::from(tick) * unit.nanos();
                let changed = one(ns, value, zone.as_ref(), subtract, false)?
                    .ok_or_else(|| Failure::new(Kind::Runtime, "missing scalar Delta"))?;
                project(changed, unit, row)
            })
        });
    }
    if let Value::Span(span) = value
        && let Some(delta) = crate::civil::fixed_span_tick_delta(*span, unit, i128::from(sign))
    {
        return tick_rows(source, dtype, |tick, row| {
            tick.checked_add(delta).ok_or_else(|| {
                Failure::new(
                    Kind::Capacity,
                    "result exceeds int64 capacity at the chosen unit; use as_unit explicitly",
                )
                .at(row)
            })
        });
    }
    calculate_rows(
        source,
        unit,
        dtype,
        !matches!(value, Value::Missing(_)),
        |_, tick| arithmetic_at(tick, value, zone.as_ref(), subtract),
    )
}

fn tick_rows(
    source: &Series,
    dtype: DataType,
    mut apply: impl FnMut(i64, usize) -> Result<i64, Failure>,
) -> Result<Series, Failure> {
    let mut output = super::finish::NumericOutput::<Int64Type>::new(
        source.name().clone(),
        source.len(),
        source.null_count() == 0,
    );
    super::input::visit_ticks(source, |row, tick| {
        output.append_option(
            tick.map(|v| apply(v, row))
                .transpose()
                .map_err(|error| error_at_row(error, row))?,
        );
        Ok(())
    })?;
    typed_result(output.finish(), dtype)
}

fn arithmetic_zone(source: &Series) -> Result<Option<Zone>, Failure> {
    date_meta(source.dtype())?
        .1
        .map(|key| Zone::named(key.as_str()))
        .transpose()
        .map_err(|m| Failure::new(Kind::Value, m))
}

fn arithmetic_at(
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
        ));
    }
    Ok(tick
        .map(|source| one(source, other, zone, subtract, false))
        .transpose()?
        .flatten())
}

fn error_at_row(error: Failure, row: usize) -> Failure {
    if error.row.is_none() {
        error.at(row)
    } else {
        error
    }
}

fn calculate_rows(
    source: &Series,
    unit: Unit,
    dtype: DataType,
    right_dense: bool,
    mut calculate: impl FnMut(usize, Option<i128>) -> Result<Option<i128>, Failure>,
) -> Result<Series, Failure> {
    let mut output = super::finish::NumericOutput::<Int64Type>::new(
        source.name().clone(),
        source.len(),
        right_dense && source.null_count() == 0,
    );
    super::input::visit_nanos(source, |row, value| {
        let tick = calculate(row, value)
            .and_then(|nanos| nanos.map(|v| project(v, unit, row)).transpose())
            .map_err(|error| error_at_row(error, row))?;
        output.append_option(tick);
        Ok(())
    })?;
    typed_result(output.finish(), dtype)
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
/// Plugin options deserialized from the SDK kwargs.
pub struct Options {
    version: u8,
    prepared: Option<ScalarRecord>,
    subtract: bool,
    entry: String,
    scalar: bool,
}
/// The SDK receives a Python bytes object for the one scalar record.
struct ScalarRecord(CanonicalRecord);

impl<'de> Deserialize<'de> for ScalarRecord {
    fn deserialize<D: serde::Deserializer<'de>>(decoder: D) -> Result<Self, D::Error> {
        struct RecordVisitor;
        impl serde::de::Visitor<'_> for RecordVisitor {
            type Value = ScalarRecord;

            fn expecting(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
                f.write_str("136 bytes of canonical Delta fields")
            }

            fn visit_bytes<E: serde::de::Error>(self, bytes: &[u8]) -> Result<Self::Value, E> {
                CanonicalRecord::unpack(bytes)
                    .map(ScalarRecord)
                    .map_err(|error| E::custom(record_failure(error).message))
            }
        }
        decoder.deserialize_bytes(RecordVisitor)
    }
}

fn record_failure(error: RecordError) -> Failure {
    match error {
        RecordError::Length => Failure::new(Kind::Value, "invalid canonical Delta record length"),
        RecordError::Field { index, .. } => Failure::new(
            Kind::Value,
            format!(
                "invalid prepared Delta canonical fields: {}",
                rstimes_core::delta::value::FIELD_NAMES[index]
            ),
        ),
    }
}

impl Options {
    fn scalar_value(&self) -> Result<Option<DeltaValue>, Failure> {
        check_version(self.version)?;
        match (&self.prepared, self.scalar) {
            (Some(record), true) => Ok(Some(record.0.value())),
            (None, false) => Ok(None),
            _ => Err(Failure::new(
                Kind::Value,
                "invalid Delta plugin scalar preparation",
            )),
        }
    }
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

fn delta_column(source: &Series, target: &Series, subtract: bool) -> Result<Series, Failure> {
    let bytes = target
        .binary()
        .map_err(|_| Failure::new(Kind::Type, "prepared Delta companion requires Binary dtype"))?;
    let (unit, dtype) = delta_meta(source.dtype())?;
    delta_shape(source, bytes.len())?;
    let zone = arithmetic_zone(source)?;
    let mut values = bytes.iter();
    calculate_rows(source, unit, dtype, true, |_, tick| {
        let bytes = values.next().ok_or_else(|| {
            Failure::new(Kind::Runtime, "validated Delta companion length was lost")
        })?;
        let bytes =
            bytes.ok_or_else(|| Failure::new(Kind::Type, "Delta increments cannot be missing"))?;
        let record = CanonicalRecord::unpack(bytes).map_err(record_failure)?;
        arithmetic_at(tick, &Value::Delta(record.value()), zone.as_ref(), subtract)
    })
}

/// Infer the output field from input fields and validated plugin arguments.
pub fn output_field(fields: &[Field], kwargs: Options) -> PolarsResult<Field> {
    crate::wire::plan_ensure!(
        &kwargs.entry,
        fields.len() == if kwargs.scalar { 1 } else { 2 },
        "invalid Delta plugin input count"
    );
    if !kwargs.scalar {
        crate::wire::plan_ensure!(
            &kwargs.entry,
            fields[1].dtype() == &DataType::Binary,
            "Delta companion requires native Binary dtype"
        )
    }
    let dtype = (|| {
        kwargs.scalar_value()?;
        delta_meta(fields[0].dtype()).map(|(_, dtype)| dtype)
    })()
    .map_err(|e| e.polars(&kwargs.entry))?;
    Ok(Field::new(fields[0].name().clone(), dtype))
}

/// Evaluate the delta expression on native Series.
pub fn pldt_delta(inputs: &[Series], kwargs: Options) -> PolarsResult<Series> {
    crate::wire::plan_ensure!(
        &kwargs.entry,
        inputs.len() == if kwargs.scalar { 1 } else { 2 },
        "invalid Delta plugin input count"
    );
    (|| {
        if let Some(delta) = kwargs.scalar_value()? {
            let source = &inputs[0];
            let (unit, dtype) = delta_meta(source.dtype())?;
            scalar_rows(source, unit, dtype, &Value::Delta(delta), kwargs.subtract)
        } else {
            delta_column(&inputs[0], &inputs[1], kwargs.subtract)
        }
    })()
    .map_err(|e| e.polars(&kwargs.entry))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn first_malformed_delta_record_wins_even_for_a_null_source() {
        let source = Int64Chunked::from_slice_options("time".into(), &[Some(0), None, Some(0)])
            .into_datetime(TimeUnit::Nanoseconds, None)
            .into_series();
        let mut target = BinaryChunkedBuilder::new("delta".into(), 3);
        target.append_value(CanonicalRecord::from(DeltaValue::ZERO).pack());
        let mut invalid = DeltaValue::ZERO.core17();
        invalid[1] = 12;
        target.append_value(CanonicalRecord::pack_fields(invalid));
        target.append_value([0]);
        let error = delta_column(&source, &target.finish().into_series(), false)
            .err()
            .unwrap();
        assert_eq!(error.row, Some(1));
        assert_eq!(
            &*error.message,
            "invalid prepared Delta canonical fields: months"
        );
    }

    #[test]
    fn delta_companion_rejects_unknown_version_and_inconsistent_scalar_shape() {
        let fields = [Field::new(
            "date".into(),
            DataType::Datetime(TimeUnit::Nanoseconds, None),
        )];
        for (version, prepared) in [(2, Some(ScalarRecord(DeltaValue::ZERO.into()))), (1, None)] {
            let options = Options {
                version,
                prepared,
                subtract: false,
                entry: "Pldt.add_delta".into(),
                scalar: true,
            };
            assert!(output_field(&fields, options).is_err());
        }
    }

    #[test]
    fn exact_delta_snapshot_executes_on_an_unattached_native_thread() {
        std::thread::spawn(|| {
            let delta =
                DeltaValue::from_totals(0, 1, rstimes_core::delta::value::AbsoluteFields::EMPTY)
                    .unwrap();
            let record = CanonicalRecord::unpack(&CanonicalRecord::from(delta).pack())
                .ok()
                .unwrap();
            let source = Series::new("time".into(), [Some(123456789i64), Some(i64::MIN), None])
                .cast(&DataType::Datetime(TimeUnit::Nanoseconds, None))
                .unwrap();
            let result = pldt_delta(
                &[source],
                Options {
                    version: 1,
                    prepared: Some(ScalarRecord(record)),
                    subtract: false,
                    entry: "Pldt.add_delta".into(),
                    scalar: true,
                },
            )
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
