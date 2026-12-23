//! One-time host input preparation and pure, fixed-resolution conversion.
use super::finish::{Failure, Kind, Rows, tick_error};

use crate::epoch::Unit;
use crate::precision::TickError as ScaleError;
use polars::prelude::*;
use polars_core::utils::arrow::{array::PrimitiveArray, bitmap::Bitmap, datatypes::ArrowDataType};
use serde::Deserialize;

/// Translate an rsTimes unit to the corresponding Polars resolution.
pub fn resolution(unit: Unit) -> TimeUnit {
    match unit {
        Unit::Second | Unit::Millisecond => TimeUnit::Milliseconds,
        Unit::Microsecond => TimeUnit::Microseconds,
        Unit::Nanosecond => TimeUnit::Nanoseconds,
    }
}

/// Translate a Polars resolution to rsTimes epoch units.
pub fn epoch_unit(unit: TimeUnit) -> Unit {
    match unit {
        TimeUnit::Milliseconds => Unit::Millisecond,
        TimeUnit::Microseconds => Unit::Microsecond,
        TimeUnit::Nanoseconds => Unit::Nanosecond,
    }
}

fn storage_unit(value: &str) -> Option<Unit> {
    Unit::parse(value).ok().filter(|unit| *unit != Unit::Second)
}

/// Validate a supported factory output unit name.
pub fn factory_unit(value: &str) -> Result<Unit, Failure> {
    storage_unit(value).ok_or_else(|| Failure::new(Kind::Value, "unit must be ms/us/ns"))
}

/// Validate a factory output unit if one was requested.
pub fn optional_factory_unit(value: Option<&str>) -> Result<Option<Unit>, Failure> {
    value.map(factory_unit).transpose()
}

/// The complete signed64 domain is valid here; null is represented separately.
pub fn scale(ns: i128, unit: Unit, round_ok: bool) -> Result<i64, ScaleError> {
    rstimes_core::precision::unit_tick(ns, unit, round_ok)
}

/// Rescale physical ticks after the source and output coordinates are known.
fn rescale_datetime(
    values: &Int64Chunked,
    original: Unit,
    chosen: Unit,
    round_ok: bool,
) -> Result<Int64Chunked, (ScaleError, usize)> {
    let source_nanos = original.nanos();
    let output_nanos = chosen.nanos();
    let factor = crate::precision::TickScale::new(source_nanos, output_nanos);
    let convert = |value, row| {
        match factor {
            Some(factor) => factor.convert(value, round_ok),
            None => crate::precision::epoch_tick(
                i128::from(value) * source_nanos,
                output_nanos,
                round_ok,
            ),
        }
        .map_err(|error| (error, row))
    };
    let name = values.name().clone();
    if values.null_count() == 0 {
        let mut output = Vec::with_capacity(values.len());
        for (row, value) in values.into_no_null_iter().enumerate() {
            output.push(convert(value, row)?);
        }
        return Ok(Int64Chunked::from_vec(name, output));
    }
    let mut output = PrimitiveChunkedBuilder::<Int64Type>::new(name, values.len());
    for (row, value) in values.iter().enumerate() {
        output.append_option(value.map(|value| convert(value, row)).transpose()?);
    }
    Ok(output.finish())
}

/// NumPy sentinel detection is separate from a fast owned contiguous copy.
/// Existing validity or chunks retain the complete missing-aware builder.
pub fn copy_numpy_ticks(values: &Int64Chunked) -> Int64Chunked {
    if let Ok(slice) = values.cont_slice()
        && !slice.contains(&i64::MIN)
    {
        return Int64Chunked::from_slice(values.name().clone(), slice);
    }
    Int64Chunked::from_iter_options(
        values.name().clone(),
        values
            .iter()
            .map(|value| value.filter(|tick| *tick != i64::MIN)),
    )
}

/// Own the validity associated with newly allocated tick values.
fn owned_validity(validity: Option<&Bitmap>) -> Option<Bitmap> {
    validity.map(|bitmap| bitmap.clone().make_mut().into())
}

/// Widen signed ticks directly, pairing the new values with an owned bitmap.
fn signed_ticks<T>(values: PolarsResult<&ChunkedArray<T>>) -> Result<Int64Chunked, Failure>
where
    T: PolarsNumericType,
    i64: From<T::Native>,
{
    let values = values.map_err(|error| Failure::new(Kind::Type, error.to_string()))?;
    let chunks = values.downcast_iter().map(|chunk| {
        let validity = owned_validity(chunk.validity());
        // The conversion is infallible even at null slots, so the dense loop
        // has no validity checks and the output needs only one values buffer.
        let ticks: Vec<i64> = chunk.values_iter().copied().map(i64::from).collect();
        PrimitiveArray::new(ArrowDataType::Int64, ticks.into(), validity)
    });
    let mut result = Int64Chunked::from_chunk_iter(values.name().clone(), chunks);
    result.set_sorted_flag(values.is_sorted_flag());
    Ok(result)
}

/// Narrow wide native ticks in source order, keeping null slots independent.
fn wide_ticks<T>(values: PolarsResult<&ChunkedArray<T>>) -> Result<Int64Chunked, Failure>
where
    T: PolarsNumericType,
    i64: TryFrom<T::Native>,
{
    let values = values.map_err(|error| Failure::new(Kind::Type, error.to_string()))?;
    let narrow = |value, row| {
        i64::try_from(value)
            .map_err(|_| Failure::new(Kind::Capacity, "numeric date tick exceeds signed64").at(row))
    };
    let mut first_row = 0;
    let chunks = values.downcast_iter().map(|chunk| {
        // The new ticks must keep the validity used to produce them even if
        // an external owner later writes to the source bitmap.
        let validity = owned_validity(chunk.validity());
        let ticks = if let Some(validity) = &validity {
            let mut ticks = Vec::with_capacity(chunk.len());
            for (row, (&value, present)) in chunk.values_iter().zip(validity.iter()).enumerate() {
                let tick = if present {
                    narrow(value, first_row + row)?
                } else {
                    0
                };
                ticks.push(tick);
            }
            ticks
        } else {
            let mut ticks = vec![0_i64; chunk.len()];
            for (row, (slot, &value)) in ticks.iter_mut().zip(chunk.values_iter()).enumerate() {
                *slot = narrow(value, first_row + row)?;
            }
            ticks
        };
        first_row += chunk.len();
        PrimitiveArray::try_new(ArrowDataType::Int64, ticks.into(), validity)
            .map_err(|error| Failure::new(Kind::Runtime, error.to_string()))
    });
    Int64Chunked::try_from_chunk_iter(values.name().clone(), chunks)
}

/// Pure typed Polars preparation, shared by eager construction and Expr.
pub struct NativeOptions<'a> {
    /// Requested output resolution.
    pub requested: Option<Unit>,
    /// Prepared output timezone, when requested.
    pub target: Option<&'a crate::temporal_zone::Zone>,
    /// Owned DST ambiguity and gap handling policy.
    pub policy: &'a super::zones::Policies,
    /// Whether to materialize new physical value buffers.
    pub copy: bool,
    /// Whether precision loss can round toward the earlier tick.
    pub round_ok: bool,
}
/// Produce the typed date result from a native source column.
pub fn column(
    source: &Series,
    options: NativeOptions<'_>,
) -> Result<Series, super::finish::Failure> {
    options.policy.check_len(source.len())?;
    let (original, source_zone) = match source.dtype() {
        DataType::Datetime(unit, zone) => (epoch_unit(*unit), zone.clone()),
        DataType::Date | DataType::Null => (Unit::Millisecond, None),
        dtype if dtype.is_integer() || matches!(dtype, DataType::Float32 | DataType::Float64) => {
            (Unit::Nanosecond, None)
        }
        _ => {
            return Err(Failure::new(
                Kind::Type,
                "unsupported native date dtype; expected Date/Datetime or supported numeric ticks",
            ));
        }
    };
    let chosen = options.requested.unwrap_or(original);
    let output_zone = match options.target {
        Some(zone) => TimeZone::opt_try_new(Some(zone.key()))
            .map_err(|error| Failure::new(Kind::Value, error.to_string()))?,
        None => source_zone.clone(),
    };
    if source.dtype() == &DataType::Null {
        return Ok(Series::full_null(
            source.name().clone(),
            source.len(),
            &DataType::Datetime(resolution(chosen), output_zone),
        ));
    }
    if let Ok(dates) = source.datetime()
        && options.target.is_none_or(|_| source_zone.is_some())
    {
        let values = if chosen != original {
            // With no new localization, the physical ticks already use the
            // result's coordinates (wall time for naive, instants for aware).
            rescale_datetime(dates.physical(), original, chosen, options.round_ok)
                .map_err(|(error, row)| tick_error(error, row))?
        } else if options.copy {
            Int64Chunked::from_iter_options(source.name().clone(), dates.physical().iter())
        } else {
            dates.physical().clone()
        };
        return Ok(values
            .into_datetime(resolution(chosen), output_zone)
            .into_series());
    }
    let mut rows = Rows::new(chosen);
    match source.dtype() {
        DataType::Datetime(_, _) => {
            for value in source
                .datetime()
                .map_err(|error| Failure::new(Kind::Type, error.to_string()))?
                .physical()
                .iter()
            {
                if let Some(value) = value {
                    rows.push(
                        i128::from(value) * original.nanos(),
                        0,
                        source_zone.is_some(),
                        original,
                    )
                } else {
                    rows.missing()
                }
            }
        }
        DataType::Date => {
            for value in source
                .date()
                .map_err(|error| Failure::new(Kind::Type, error.to_string()))?
                .physical()
                .iter()
            {
                if let Some(value) = value {
                    rows.push(i128::from(value) * 86_400_000_000_000, 0, false, original)
                } else {
                    rows.missing()
                }
            }
        }
        dtype if dtype.is_integer() => {
            // Raw numbers are already ticks in the explicitly chosen/default unit.
            let values = match dtype {
                DataType::Int8 => signed_ticks(source.i8())?,
                DataType::Int16 => signed_ticks(source.i16())?,
                DataType::Int32 => signed_ticks(source.i32())?,
                DataType::UInt64 => wide_ticks(source.u64())?,
                DataType::UInt128 => wide_ticks(source.u128())?,
                DataType::Int128 => wide_ticks(source.i128())?,
                _ => {
                    let cast = source.strict_cast(&DataType::Int64).map_err(|_| {
                        Failure::new(Kind::Capacity, "numeric date tick exceeds signed64")
                    })?;
                    let values = cast
                        .i64()
                        .map_err(|error| Failure::new(Kind::Type, error.to_string()))?;
                    if dtype == &DataType::Int64 && options.copy {
                        Int64Chunked::from_iter_options(source.name().clone(), values.iter())
                    } else {
                        values.clone()
                    }
                }
            };
            return Ok(values
                .into_datetime(resolution(chosen), output_zone)
                .into_series());
        }
        DataType::Float32 | DataType::Float64 => {
            let values = source
                .cast(&DataType::Float64)
                .map_err(|error| Failure::new(Kind::Type, error.to_string()))?;
            for (row, value) in values
                .f64()
                .map_err(|error| Failure::new(Kind::Type, error.to_string()))?
                .iter()
                .enumerate()
            {
                let Some(value) = value.filter(|value| !value.is_nan()) else {
                    rows.missing();
                    continue;
                };
                if !value.is_finite() || value < i64::MIN as f64 || value >= 9223372036854775808.0 {
                    return Err(
                        Failure::new(Kind::Capacity, "numeric date tick exceeds signed64").at(row),
                    );
                }
                if value.fract() != 0.0 {
                    return Err(Failure::new(Kind::Value,"numeric construction requires an integer tick; use fromseconds for fractional seconds").at(row));
                }
                rows.push(i128::from(value as i64) * chosen.nanos(), 0, true, chosen)
            }
        }
        _ => {
            return Err(Failure::new(
                Kind::Runtime,
                "validated native date dtype was lost",
            ));
        }
    }
    rows.finish(
        source.name().clone(),
        Some(chosen),
        options.target,
        options.policy,
        options.round_ok,
    )
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
/// Requested resolution and rounding policy for Expr conversion.
pub struct ConvertOptions {
    version: u8,
    unit: String,
    round_ok: bool,
}

/// Infer the output field from input fields and validated plugin arguments.
pub fn output_field(fields: &[Field], options: ConvertOptions) -> PolarsResult<Field> {
    polars_ensure!(options.version==crate::wire::VERSION,InvalidOperation:"unsupported rstimes kwargs version");
    let unit = storage_unit(&options.unit)
        .map(resolution)
        .ok_or_else(|| polars_err!(InvalidOperation:"Expr.pldt.as_unit: unit must be ms/us/ns"))?;
    let source = fields
        .first()
        .ok_or_else(|| polars_err!(InvalidOperation:"Expr.pldt.as_unit requires one source"))?;
    let zone = match source.dtype() {
        DataType::Datetime(_, zone) => zone.clone(),
        DataType::Date => None,
        _ => polars_bail!(InvalidOperation:"Expr.pldt.as_unit requires Date/Datetime"),
    };
    Ok(Field::new(
        source.name().clone(),
        DataType::Datetime(unit, zone),
    ))
}

/// Convert a Date/Datetime column without a construction policy or timezone change.
pub fn as_unit(source: &Series, target: Unit, round_ok: bool) -> Result<Series, Failure> {
    let (output, zone) = match source.dtype() {
        DataType::Datetime(unit, _) if *unit == resolution(target) => return Ok(source.clone()),
        DataType::Datetime(unit, zone) => {
            let dates = source
                .datetime()
                .map_err(|error| Failure::new(Kind::Type, error.to_string()))?;
            let values = rescale_datetime(dates.physical(), epoch_unit(*unit), target, round_ok)
                .map_err(|(error, row)| tick_error(error, row))?;
            (values, zone.clone())
        }
        DataType::Date => {
            let dates = source
                .date()
                .map_err(|error| Failure::new(Kind::Type, error.to_string()))?;
            let mut output =
                PrimitiveChunkedBuilder::<Int64Type>::new(source.name().clone(), source.len());
            for (row, value) in dates.physical().iter().enumerate() {
                let tick = value
                    .map(|value| scale(i128::from(value) * 86_400_000_000_000, target, round_ok))
                    .transpose()
                    .map_err(|error| tick_error(error, row))?;
                output.append_option(tick);
            }
            (output.finish(), None)
        }
        _ => {
            return Err(Failure::new(
                Kind::Type,
                "as_unit requires a Date/Datetime source",
            ));
        }
    };
    Ok(output.into_datetime(resolution(target), zone).into_series())
}

/// Evaluate the as unit expression on native Series.
pub fn pldt_as_unit(inputs: &[Series], kwargs: ConvertOptions) -> PolarsResult<Series> {
    polars_ensure!(kwargs.version==crate::wire::VERSION,InvalidOperation:"unsupported rstimes kwargs version");
    let [source] = inputs else {
        polars_bail!(InvalidOperation:"Expr.pldt.as_unit requires one source");
    };
    let target = storage_unit(&kwargs.unit)
        .ok_or_else(|| polars_err!(InvalidOperation:"Expr.pldt.as_unit: unit must be ms/us/ns"))?;
    as_unit(source, target, kwargs.round_ok).map_err(|error| match (error.tick(), error.row) {
        (Some(ScaleError::Precision), Some(row)) => polars_err!(
            ComputeError: "Expr.pldt.as_unit: batch item {} cannot preserve precision; choose round_ok=True explicitly",
            row
        ),
        (Some(ScaleError::Capacity), Some(row)) => polars_err!(
            ComputeError: "Expr.pldt.as_unit: batch item {} exceeds target capacity",
            row
        ),
        _ => error.polars("Expr.pldt.as_unit"),
    })
}

/// Visit physical ticks without intermediate date objects. Datetime retains
/// its native unit; Date days are represented as millisecond ticks, matching
/// the existing boundary/counting adapters. Native null metadata is read once.
#[inline]
pub fn visit_ticks(
    source: &Series,
    mut push: impl FnMut(usize, Option<i64>) -> Result<(), Failure>,
) -> Result<(), Failure> {
    if source.dtype() == &DataType::Date {
        let values = source
            .date()
            .map_err(|e| Failure::new(Kind::Type, e.to_string()))?
            .physical();
        if values.null_count() == 0 {
            for (row, value) in values.into_no_null_iter().enumerate() {
                // Every signed32 day times milliseconds/day fits signed64.
                push(row, Some(i64::from(value) * 86_400_000))?;
            }
        } else {
            for (row, value) in values.iter().enumerate() {
                push(row, value.map(|value| i64::from(value) * 86_400_000))?;
            }
        }
    } else {
        let values = source
            .datetime()
            .map_err(|e| Failure::new(Kind::Type, e.to_string()))?
            .physical();
        if values.chunks().len() == 1 && values.null_count() == 0 {
            for (row, &value) in values.data_views().next().into_iter().flatten().enumerate() {
                push(row, Some(value))?;
            }
        } else if values.null_count() == 0 {
            for (row, value) in values.into_no_null_iter().enumerate() {
                push(row, Some(value))?;
            }
        } else {
            for (row, value) in values.iter().enumerate() {
                push(row, value)?;
            }
        }
    }
    Ok(())
}

#[inline]
/// Visit exact nanosecond coordinates and independent validity in row order.
pub fn visit_nanos(
    source: &Series,
    mut push: impl FnMut(usize, Option<i128>) -> Result<(), Failure>,
) -> Result<(), Failure> {
    let quantum = match source.dtype() {
        DataType::Date => 1_000_000,
        DataType::Datetime(unit, _) => epoch_unit(*unit).nanos(),
        _ => return Err(Failure::new(Kind::Type, "requires a temporal source")),
    };
    visit_ticks(source, |row, value| {
        push(row, value.map(|value| i128::from(value) * quantum))
    })
}

/// Preserve the exception text previously surfaced by NumPy epoch adapters.
#[cold]
pub fn numpy_epoch_error(error: rstimes_core::error::CoreError) -> String {
    use rstimes_core::error::CoreError;
    let class = match error {
        CoreError::Overflow(_) | CoreError::Capacity(_) => "OverflowError",
        _ => "ValueError",
    };
    format!("{class}: {error}")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn same_unit_numpy_copy_handles_owned_values_sentinel_nulls_and_chunks() {
        std::thread::spawn(|| {
            let values = Int64Chunked::from_slice("time".into(), &[-1, 0, i64::MAX]);
            let copied = copy_numpy_ticks(&values);
            assert_eq!(
                copied.iter().collect::<Vec<_>>(),
                [Some(-1), Some(0), Some(i64::MAX)]
            );
            assert_ne!(
                values.cont_slice().unwrap().as_ptr(),
                copied.cont_slice().unwrap().as_ptr()
            );

            let mut mixed = Int64Chunked::from_slice_options("time".into(), &[Some(0), None]);
            mixed
                .append(&Int64Chunked::from_slice("time".into(), &[i64::MIN, -1]))
                .unwrap();
            assert_eq!(mixed.chunks().len(), 2);
            let copied = copy_numpy_ticks(&mixed);
            assert_eq!(copied.name(), "time");
            assert_eq!(
                copied.iter().collect::<Vec<_>>(),
                [Some(0), None, None, Some(-1)]
            );
        })
        .join()
        .unwrap();
    }
}
