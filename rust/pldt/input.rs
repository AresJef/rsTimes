//! One-time host input preparation and pure, fixed-resolution conversion.
use super::finish::{Failure, Kind, Rows, tick_error};
use super::zones::{Context, PolicyContext, prepare_host_zone};
use crate::epoch::{Options as ParseOptions, Unit, Zone};
use crate::parser::Truth;
use crate::precision::TickError as ScaleError;
use polars::prelude::*;
use pyo3::prelude::*;
use pyo3_polars::PySeries;
use pyo3_polars::derive::polars_expr;
use pyo3_polars::export::polars_arrow::{
    array::PrimitiveArray, bitmap::Bitmap, datatypes::ArrowDataType,
};
use serde::Deserialize;

pub(super) fn resolution(unit: Unit) -> TimeUnit {
    match unit {
        Unit::Second | Unit::Millisecond => TimeUnit::Milliseconds,
        Unit::Microsecond => TimeUnit::Microseconds,
        Unit::Nanosecond => TimeUnit::Nanoseconds,
    }
}

pub(super) fn epoch_unit(unit: TimeUnit) -> Unit {
    match unit {
        TimeUnit::Milliseconds => Unit::Millisecond,
        TimeUnit::Microseconds => Unit::Microsecond,
        TimeUnit::Nanoseconds => Unit::Nanosecond,
    }
}

fn storage_unit(value: &str) -> Option<Unit> {
    match value {
        "ms" => Some(Unit::Millisecond),
        "us" => Some(Unit::Microsecond),
        "ns" => Some(Unit::Nanosecond),
        _ => None,
    }
}

pub(super) fn factory_unit(value: &str) -> Result<Unit, Failure> {
    storage_unit(value).ok_or_else(|| Failure::new(Kind::Value, "unit must be ms/us/ns"))
}

pub(super) fn optional_factory_unit(value: Option<&str>) -> Result<Option<Unit>, Failure> {
    value.map(factory_unit).transpose()
}

pub(super) fn selected(unit: Option<&str>) -> PyResult<Option<Unit>> {
    unit.map(|value| {
        let unit = crate::epoch::parse_unit(value)?;
        if unit == Unit::Second {
            return Err(crate::error_context::value_error(
                "Pldt: unit must be 'ms', 'us' or 'ns'; seconds are an input/output quantity, not a Polars Datetime storage unit",
            ));
        }
        Ok(unit)
    }).transpose()
}

/// The complete signed64 domain is valid here; null is represented separately.
fn scale(ns: i128, unit: Unit, round_ok: bool) -> Result<i64, ScaleError> {
    crate::precision::epoch_tick(ns, unit.nanos(), round_ok)
}

fn scale_error(error: ScaleError, row: usize) -> PyErr {
    let error = match error {
        ScaleError::Precision => crate::error_context::value_error(
            "source precision cannot fit the selected unit without loss; use a finer unit or explicitly request as_unit(round_ok=True)",
        ),
        ScaleError::Capacity => crate::error_context::overflow(
            "date exceeds the selected unit capacity; choose a coarser supported unit; seconds-only sources may require keeping their NumPy or Pddt representation",
        ),
    };
    Python::attach(|py| crate::error_context::location(py, error, "Pldt", &format!("data[{row}]")))
}

fn native_error(error: PolarsError) -> PyErr {
    super::eager_error(error)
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
    let convert = |value, row| {
        crate::precision::epoch_tick(i128::from(value) * source_nanos, output_nanos, round_ok)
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
fn copy_numpy_ticks(values: &Int64Chunked) -> Int64Chunked {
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
        let mut ticks = Vec::with_capacity(chunk.len());
        if let Some(validity) = &validity {
            for (row, (&value, present)) in chunk.values_iter().zip(validity.iter()).enumerate() {
                let tick = if present {
                    narrow(value, first_row + row)?
                } else {
                    0
                };
                ticks.push(tick);
            }
        } else {
            for (row, &value) in chunk.values_iter().enumerate() {
                ticks.push(narrow(value, first_row + row)?);
            }
        }
        first_row += chunk.len();
        PrimitiveArray::try_new(ArrowDataType::Int64, ticks.into(), validity)
            .map_err(|error| Failure::new(Kind::Runtime, error.to_string()))
    });
    Int64Chunked::try_from_chunk_iter(values.name().clone(), chunks)
}

/// Pure typed Polars preparation, shared by eager construction and Expr.
pub(super) struct NativeOptions<'a> {
    pub(super) requested: Option<Unit>,
    pub(super) target: Option<&'a crate::temporal_zone::Zone>,
    pub(super) policy: &'a super::zones::Policies,
    pub(super) copy: bool,
    pub(super) round_ok: bool,
}
pub(super) fn column(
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
                    if options.copy {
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

/// Read known native dtype and metadata once, without Python scalar dates.
#[pyfunction]
#[expect(
    clippy::too_many_arguments,
    reason = "One native dtype/unit/timezone preparation boundary"
)]
#[pyo3(signature=(source,target,unit=None,copy=Truth(false),round_ok=Truth(false),numpy_date=None,numpy_zone=None,tz=None,policy=None,*,as_unit_entry=None))]
fn _pldt_native<'py>(
    source: PySeries,
    target: &Bound<'py, PyAny>,
    unit: Option<&str>,
    copy: Truth,
    round_ok: Truth,
    numpy_date: Option<(i32, i32)>,
    numpy_zone: Option<&str>,
    tz: Option<PyRef<'_, Context>>,
    policy: Option<PyRef<'_, PolicyContext>>,
    as_unit_entry: Option<&str>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = target.py();
    let source = source.0;
    let requested = selected(unit)?;
    let strict;
    let policy = if let Some(value) = policy.as_ref() {
        &value.value
    } else {
        strict = super::zones::Policies::strict();
        &strict
    };
    policy
        .check_len(source.len())
        .map_err(super::zones::error)?;
    // Localize before narrowing the output unit: a valid final offset result
    // must not be rejected by an unnecessarily narrow naive intermediate.
    if let (Some(target_zone), Some((code, multiplier))) = (tz.as_ref(), numpy_date)
        && numpy_zone.is_none()
    {
        let chosen =
            requested.unwrap_or(crate::date_input::scalar_unit(code)?.max(Unit::Millisecond));
        if multiplier < 1 {
            return Err(crate::error_context::value_error(
                "invalid NumPy date multiplier",
            ));
        }
        let mut rows = Rows::new(chosen);
        for value in source.i64().map_err(native_error)?.iter() {
            if let Some(value) = value.filter(|value| *value != i64::MIN) {
                let parsed = crate::epoch::native_datetime_ticks(value, code, multiplier)?;
                rows.push(parsed.nanos, 0, false, parsed.unit)
            } else {
                rows.missing()
            }
        }
        let result = rows
            .finish(
                source.name().clone(),
                Some(chosen),
                Some(&target_zone.value),
                policy,
                round_ok.0,
            )
            .map_err(|error| error.python(py, "Pldt"))?;
        return super::export(py, &result, target);
    }
    let result = if let Some((code, multiplier)) = numpy_date {
        let original = crate::date_input::scalar_unit(code)?;
        let chosen = requested.unwrap_or(original.max(Unit::Millisecond));
        if multiplier < 1 {
            return Err(crate::error_context::value_error(
                "invalid NumPy date multiplier",
            ));
        }
        let values = source.i64().map_err(native_error)?;
        let output = if multiplier == 1 && (8..=10).contains(&code) && chosen == original {
            copy_numpy_ticks(values)
        } else {
            let mut output =
                PrimitiveChunkedBuilder::<Int64Type>::new(source.name().clone(), source.len());
            for (row, value) in values.iter().enumerate() {
                let result = match value.filter(|value| *value != i64::MIN) {
                    None => None,
                    Some(value) => Some(
                        scale(
                            crate::epoch::native_datetime_ticks(value, code, multiplier)?.nanos,
                            chosen,
                            false,
                        )
                        .map_err(|error| scale_error(error, row))?,
                    ),
                };
                output.append_option(result);
            }
            output.finish()
        };
        output
            .into_datetime(
                resolution(chosen),
                TimeZone::opt_try_new(numpy_zone).map_err(native_error)?,
            )
            .into_series()
    } else {
        return super::export(
            py,
            &column(
                &source,
                NativeOptions {
                    requested,
                    target: tz.as_ref().map(|zone| &zone.value),
                    policy,
                    copy: copy.0,
                    round_ok: round_ok.0,
                },
            )
            .map_err(|error| match as_unit_entry.zip(requested) {
                Some((entry, unit)) => error.python_as_unit(py, entry, unit),
                None => error.python(py, "Pldt"),
            })?,
            target,
        );
    };
    let result = if let Some(zone) = tz {
        let dates = result.datetime().map_err(native_error)?;
        dates
            .physical()
            .clone()
            .into_datetime(
                dates.time_unit(),
                TimeZone::opt_try_new(Some(zone.value.key())).map_err(native_error)?,
            )
            .into_series()
    } else {
        result
    };
    super::export(py, &result, target)
}

/// Once-prepared object protocol path. Native String columns use W13's worker.
#[pyfunction]
#[expect(
    clippy::too_many_arguments,
    reason = "One host input preparation boundary"
)]
#[pyo3(signature=(data,target,unit=None,base_unit=None,name="",default=None,yearfirst=None,dayfirst=None,isoformat=Truth(true),strict=Truth(false),cfg=None,tz=None,policy=None))]
fn _pldt_objects<'py>(
    py: Python<'py>,
    data: &Bound<'py, PyAny>,
    target: &Bound<'py, PyAny>,
    unit: Option<&str>,
    base_unit: Option<&str>,
    name: &str,
    default: Option<&Bound<'py, PyAny>>,
    yearfirst: Option<Truth>,
    dayfirst: Option<Truth>,
    isoformat: Truth,
    strict: Truth,
    cfg: Option<&Bound<'py, PyAny>>,
    tz: Option<PyRef<'_, Context>>,
    policy: Option<PyRef<'_, PolicyContext>>,
) -> PyResult<Bound<'py, PyAny>> {
    let requested = selected(unit)?;
    let cfg = cfg.filter(|value| !value.is_none());
    if let Some(value) = cfg {
        value
            .cast::<crate::parser::config::Configs>()
            .map_err(|_| {
                crate::error_context::expected_type(
                    value,
                    "Pldt",
                    "cfg",
                    "a Configs instance or None",
                )
            })?;
    }
    let options = ParseOptions {
        default,
        yearfirst: yearfirst.map(|v| v.0),
        dayfirst: dayfirst.map(|v| v.0),
        ignoretz: false,
        isoformat: isoformat.0,
        strict: strict.0,
        iso_only: false,
        cfg,
        input_unit: requested.unwrap_or(Unit::Nanosecond),
    };
    let mut reader = crate::date_input::Reader::<false>::new(
        options,
        base_unit
            .map(crate::epoch::parse_unit)
            .transpose()?
            .unwrap_or(Unit::Second),
    );
    let mut rows = Rows::new(Unit::Second);
    for (row, item) in data
        .try_iter()
        .map_err(crate::error_context::external)?
        .enumerate()
    {
        let item = item.map_err(crate::error_context::external)?;
        // None cannot change reader precision or invoke date/default protocols.
        // Keep iteration and final validation while avoiding general dispatch.
        if item.is_none() {
            rows.missing();
            continue;
        }
        let parsed = reader.read(&item, "Pldt").map_err(|e| {
            crate::error_context::item(py, e, "Pldt", "data", row, Some(&item), false)
        })?;
        match parsed {
            None => rows.missing(),
            Some((parsed, instant)) => {
                let source = (|| -> PyResult<usize> {
                    Ok(if instant && tz.is_some() {
                        0
                    } else {
                        match parsed.zone {
                            Zone::Naive => 0,
                            Zone::Offset(offset) => rows
                                .offset(offset)
                                .map_err(|error| error.at(row).python(py, "Pldt"))?,
                            Zone::Object(value) => rows
                                .zone(prepare_host_zone(value.bind(py))?)
                                .map_err(|error| error.at(row).python(py, "Pldt"))?,
                        }
                    })
                })()
                .map_err(|error| {
                    crate::error_context::item(py, error, "Pldt", "data", row, Some(&item), false)
                })?;
                rows.push(parsed.nanos, source, instant, parsed.unit);
            }
        }
    }
    rows.include_unit(reader.unit);
    let fallback;
    let policy = if let Some(value) = policy.as_ref() {
        &value.value
    } else {
        fallback = super::zones::Policies::strict();
        &fallback
    };
    let result = rows
        .finish(
            name.into(),
            requested,
            tz.as_ref().map(|value| &value.value),
            policy,
            false,
        )
        .map_err(|error| error.python(py, "Pldt"))?;
    super::export(py, &result, target)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ConvertOptions {
    version: u8,
    unit: String,
    round_ok: bool,
}

fn convert_field(fields: &[Field], options: ConvertOptions) -> PolarsResult<Field> {
    polars_ensure!(options.version==1,InvalidOperation:"unsupported rstimes kwargs version");
    let unit = storage_unit(&options.unit)
        .map(resolution)
        .ok_or_else(|| polars_err!(InvalidOperation:"Pldt.as_unit: unit must be ms/us/ns"))?;
    let source = fields
        .first()
        .ok_or_else(|| polars_err!(InvalidOperation:"Pldt.as_unit requires one source"))?;
    let zone = match source.dtype() {
        DataType::Datetime(_, zone) => zone.clone(),
        DataType::Date => None,
        _ => polars_bail!(InvalidOperation:"Pldt.as_unit requires Date/Datetime"),
    };
    Ok(Field::new(
        source.name().clone(),
        DataType::Datetime(unit, zone),
    ))
}

fn as_unit_batch_error(error: ScaleError, row: usize) -> PolarsError {
    match error {
        ScaleError::Precision => polars_err!(
            ComputeError: "Pldt.as_unit: batch item {} cannot preserve precision; choose round_ok=True explicitly",
            row
        ),
        ScaleError::Capacity => polars_err!(
            ComputeError: "Pldt.as_unit: batch item {} exceeds target capacity",
            row
        ),
    }
}

#[polars_expr(output_type_func_with_kwargs=convert_field)]
fn pldt_as_unit(inputs: &[Series], kwargs: ConvertOptions) -> PolarsResult<Series> {
    polars_ensure!(inputs.len()==1,InvalidOperation:"Pldt.as_unit requires one source");
    let field = convert_field(
        &[Field::new(
            inputs[0].name().clone(),
            inputs[0].dtype().clone(),
        )],
        ConvertOptions {
            version: kwargs.version,
            unit: kwargs.unit.clone(),
            round_ok: kwargs.round_ok,
        },
    )?;
    let DataType::Datetime(target, zone) = field.dtype() else {
        polars_bail!(InvalidOperation:"invalid date output")
    };
    let target = epoch_unit(*target);
    let source = &inputs[0];
    if matches!(source.dtype(),DataType::Datetime(unit,_) if *unit==resolution(target)) {
        return Ok(source.clone());
    }
    let output = match source.dtype() {
        DataType::Datetime(unit, _) => rescale_datetime(
            source.datetime()?.physical(),
            epoch_unit(*unit),
            target,
            kwargs.round_ok,
        )
        .map_err(|(error, row)| as_unit_batch_error(error, row))?,
        DataType::Date => {
            let mut output =
                PrimitiveChunkedBuilder::<Int64Type>::new(source.name().clone(), source.len());
            for (row, value) in source.date()?.physical().iter().enumerate() {
                let tick = value
                    .map(|value| {
                        scale(
                            i128::from(value) * 86_400_000_000_000,
                            target,
                            kwargs.round_ok,
                        )
                    })
                    .transpose()
                    .map_err(|error| as_unit_batch_error(error, row))?;
                output.append_option(tick);
            }
            output.finish()
        }
        _ => polars_bail!(InvalidOperation:"Pldt.as_unit requires Date/Datetime"),
    };
    Ok(output
        .into_datetime(resolution(target), zone.clone())
        .into_series())
}

#[pyfunction]
fn _pldt_register_missing(py: Python<'_>, na: Py<PyAny>, nat: Py<PyAny>) {
    crate::date_input::register_missing(py, na, nat);
}

pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(_pldt_native, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_objects, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_register_missing, module)?)
}

/// Visit physical ticks without intermediate date objects. Datetime retains
/// its native unit; Date days are represented as millisecond ticks, matching
/// the existing boundary/counting adapters. Native null metadata is read once.
#[inline]
pub(super) fn visit_ticks(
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
        if values.null_count() == 0 {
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
pub(super) fn visit_nanos(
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
pub(super) fn numpy_epoch_error(error: rstimes_core::error::CoreError) -> String {
    use rstimes_core::error::CoreError;
    let class = match error {
        CoreError::Overflow(_) => "OverflowError",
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
