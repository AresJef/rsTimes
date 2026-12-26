//! Boundary difference reads exact target coordinates and emits one Int64 column.
use super::finish::{Failure, Kind};
use crate::boundary_count::{self, BoundaryIndex, Bucket, CalendarIndex, FixedIndex, TickBucket};
use crate::epoch::Unit;
use crate::opcodes as op;
use crate::parser::config::NativeRules;
use crate::parser::fields::{Lenient, Nano, Precision};
use crate::parser::text::UnicodeVersion;
use polars::prelude::*;
use rstimes_core::epoch::{decode_numpy_ticks, numpy_date_unit, scaled_ticks};
use rstimes_core::error::CoreError;
use serde::Deserialize;
/// Public entry for failures in the boundary-difference operation.
pub const ENTRY: &str = "Series.pldt.diff";
impl From<boundary_count::Error> for Failure {
    fn from(error: boundary_count::Error) -> Self {
        match error {
            boundary_count::Error::Value(message) => Self::new(Kind::Value, message),
            boundary_count::Error::Capacity(message) => Self::new(Kind::Capacity, message),
        }
    }
}
/// The two payload shapes have disjoint fields and input counts.
#[derive(Deserialize)]
#[serde(untagged)]
pub enum Options {
    /// Non-missing date record on a single source column.
    Static(StaticOptions),
    /// A second input supplies the target values.
    Columns(ColumnOptions),
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
/// Static date options, with no companion column metadata.
pub struct StaticOptions {
    version: u8,
    unit: String,
    absolute: bool,
    inclusive: String,
    #[serde(deserialize_with = "date_record")]
    prepared: [u8; 17],
}

fn date_record<'de, D: serde::Deserializer<'de>>(decoder: D) -> Result<[u8; 17], D::Error> {
    struct Record;
    impl serde::de::Visitor<'_> for Record {
        type Value = [u8; 17];

        fn expecting(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
            f.write_str("17 bytes of prepared date target")
        }

        fn visit_bytes<E: serde::de::Error>(self, bytes: &[u8]) -> Result<Self::Value, E> {
            bytes
                .try_into()
                .map_err(|_| E::invalid_length(bytes.len(), &self))
        }
    }
    decoder.deserialize_bytes(Record)
}

impl StaticOptions {
    fn validate(&self) -> Result<(Plan, (i128, bool)), Failure> {
        if self.version != crate::wire::VERSION {
            return Err(Failure::new(
                Kind::Value,
                "invalid boundary-diff preparation",
            ));
        }
        Ok((
            plan(&self.unit, self.absolute, &self.inclusive)?,
            crate::wire::unpack_date(&self.prepared)?,
        ))
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
/// Plugin options deserialized from the SDK kwargs.
pub struct ColumnOptions {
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
    #[serde(deserialize_with = "Deserialize::deserialize")]
    pub numpy: Option<(i32, i32)>,
    /// Whether the prepared date coordinates represent known instants.
    pub aware: bool,
}
fn roles(options: &ColumnOptions) -> Result<Plan, Failure> {
    if options.version != crate::wire::VERSION
        || options.storage > op::STORAGE_BINARY
        || (options.storage == op::STORAGE_NUMPY) != options.numpy.is_some()
        || (options.storage != op::STORAGE_NUMPY && options.aware)
    {
        return Err(Failure::new(
            Kind::Value,
            "invalid boundary-diff preparation",
        ));
    }
    plan(&options.unit, options.absolute, &options.inclusive)
}

fn plan(unit: &str, absolute: bool, inclusive: &str) -> Result<Plan, Failure> {
    Ok(Plan {
        bucket: Bucket::parse(unit)?,
        absolute,
        adjustment: boundary_count::Inclusive::parse(inclusive)?.adjustment(),
    })
}
fn source_meta(source: &DataType) -> Result<(Unit, bool), Failure> {
    match source {
        DataType::Datetime(unit, zone) => Ok((super::input::epoch_unit(*unit), zone.is_some())),
        DataType::Date => Ok((Unit::Millisecond, false)),
        _ => Err(Failure::new(
            Kind::Type,
            "boundary diff requires a Date or Datetime source",
        )),
    }
}
fn target_schema(
    dtype: &DataType,
    source_aware: bool,
    options: &ColumnOptions,
) -> Result<Option<Unit>, Failure> {
    match (options.storage, dtype) {
        (op::STORAGE_BINARY, DataType::Binary) => Ok(()),
        (op::STORAGE_NUMPY, DataType::Int64) if options.numpy.is_some() => {
            check_column_domain(source_aware, options.aware)
        }
        (op::STORAGE_NATIVE, DataType::Datetime(_, zone)) => {
            if zone.is_some() == source_aware {
                Ok(())
            } else {
                Err(Failure::new(
                    Kind::Type,
                    "cannot mix naive and aware date columns",
                ))
            }
        }
        (op::STORAGE_NATIVE, DataType::Date) => {
            if source_aware {
                Err(Failure::new(
                    Kind::Type,
                    "cannot mix naive and aware date columns",
                ))
            } else {
                Ok(())
            }
        }
        (op::STORAGE_NATIVE, DataType::String | DataType::Null) => Ok(()),
        (op::STORAGE_NATIVE, dtype) if super::input::is_supported_numeric(dtype) => Ok(()),
        _ => Err(Failure::new(
            Kind::Type,
            "targets require dates, text or numeric seconds; Boolean/duration/binary values are not dates",
        )),
    }?;
    options.numpy.map(numpy_unit).transpose()
}

fn numpy_unit((code, multiplier): (i32, i32)) -> Result<Unit, Failure> {
    // The generic code is valid metadata for an entirely NaT NumPy array.
    scaled_ticks(0, multiplier).map_err(numpy_failure)?;
    numpy_date_unit(code).map_err(numpy_failure)
}

#[cold]
fn numpy_failure(error: CoreError) -> Failure {
    let kind = match error {
        CoreError::Overflow(_) | CoreError::Capacity(_) => Kind::Capacity,
        _ => Kind::Value,
    };
    Failure::new(kind, error.to_string())
}
fn check_awareness(
    value: Option<(i128, bool)>,
    aware: bool,
    row: Option<usize>,
) -> Result<Option<i128>, Failure> {
    if value.is_some_and(|(_, target_aware)| target_aware != aware) {
        let error = Failure::new(
            Kind::Type,
            "cannot mix naive and aware date targets; prepare the target timezone explicitly",
        );
        return Err(match row {
            Some(row) => error.at(row),
            None => error,
        });
    }
    Ok(value.map(|(nanos, _)| nanos))
}

fn check_column_domain(source_aware: bool, target_aware: bool) -> Result<(), Failure> {
    if target_aware != source_aware {
        return Err(Failure::new(
            Kind::Type,
            "cannot mix naive and aware date columns",
        ));
    }
    Ok(())
}

fn visit_parsed_targets(
    source: &Series,
    unicode: UnicodeVersion,
    mut push: impl FnMut(usize, Option<(i128, bool)>) -> Result<(), Failure>,
) -> Result<(), Failure> {
    match source.dtype() {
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
                        .map_err(super::text::parse_error)?;
                        let mut nanos = super::finish::fields_nanos(
                            parsed.completed.map(i64::from),
                            i64::from(parsed.fields.fraction.tail()),
                        )?;
                        // Library rules have no named regions, only numeric offsets.
                        let aware = parsed.fields.is_tzoffset_set();
                        if aware {
                            nanos -= i128::from(parsed.fields.timezone_microseconds()) * 1000;
                        }
                        Ok((nanos, aware))
                    })
                    .transpose()
                    .map_err(|e: Failure| e.at(row))?;
                push(row, value)?;
            }
        }
        dtype if super::input::is_supported_float(dtype) => {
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
                        crate::precision::float_epoch_nanos(v, 1_000_000_000).map(|ns| (ns, false))
                    })
                    .transpose()
                    .map_err(|_| {
                        Failure::new(Kind::Capacity, "numeric seconds exceed native range").at(row)
                    })?;
                push(row, value)?;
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
                                Failure::new(Kind::Capacity, "numeric seconds exceed native range")
                            })
                            .map(|ns| (ns, false))
                    })
                    .transpose()
                    .map_err(|e| e.at(row))?;
                push(row, value)?;
            }
        }
    }
    Ok(())
}

#[derive(Clone, Copy)]
struct Plan {
    bucket: Bucket,
    absolute: bool,
    adjustment: i128,
}

enum Target {
    Nanos(i128),
    Indexed(i128),
}

impl Plan {
    fn evaluate(
        self,
        source: &Series,
        unit: Unit,
        targets: impl Iterator<Item = Result<Option<Target>, Failure>>,
    ) -> Result<Series, Failure> {
        match self.bucket {
            Bucket::Calendar(kind) => {
                self.calculate(source, CalendarIndex::new(kind, unit), targets)
            }
            bucket => self.calculate(
                source,
                FixedIndex {
                    source: TickBucket::new(bucket, unit),
                    target: bucket,
                },
                targets,
            ),
        }
    }

    fn calculate(
        self,
        source: &Series,
        mut index: impl BoundaryIndex,
        mut targets: impl Iterator<Item = Result<Option<Target>, Failure>>,
    ) -> Result<Series, Failure> {
        let mut output =
            PrimitiveChunkedBuilder::<Int64Type>::new(source.name().clone(), source.len());
        let mut calculation = None;
        super::input::visit_ticks(source, |row, tick| {
            let target = targets.next().ok_or_else(|| {
                Failure::new(
                    Kind::Runtime,
                    "validated boundary-diff target length was lost",
                )
            })??;
            // A malformed target must still win over an earlier calculation
            // error, even when its corresponding source is null.
            if calculation.is_none() {
                calculation = (|| {
                    if let (Some(tick), Some(target)) = (tick, target) {
                        let value = (|| {
                            let left = index.source(tick)?;
                            let right = match target {
                                Target::Nanos(nanos) => index.target(nanos)?,
                                Target::Indexed(index) => index,
                            };
                            boundary_count::finish(left, right, self.absolute, self.adjustment)
                        })()
                        .map_err(|e| Failure::from(e).at(row))?;
                        output.append_value(value);
                    } else {
                        output.append_null();
                    }
                    Ok(())
                })()
                .err();
            }
            Ok(())
        })?;
        if let Some(error) = calculation {
            return Err(error);
        }
        Ok(output.finish().into_series())
    }

    // Only a validated, non-missing object scalar proves that every
    // successful row is valid. Dynamic targets still require full validation.
    fn object_scalar(
        self,
        source: &Series,
        unit: Unit,
        value: Option<i128>,
    ) -> Result<Series, Failure> {
        if let Some(nanos) = value
            && source.null_count() == 0
        {
            let right = self.bucket.index(nanos)?;
            return match self.bucket {
                Bucket::Calendar(kind) => self.dense(source, CalendarIndex::new(kind, unit), right),
                bucket => self.dense(
                    source,
                    FixedIndex {
                        source: TickBucket::new(bucket, unit),
                        target: bucket,
                    },
                    right,
                ),
            };
        }
        self.epochs(source, unit, std::iter::once(Ok(value)), true)
    }

    fn dense(
        self,
        source: &Series,
        mut index: impl BoundaryIndex,
        right: i128,
    ) -> Result<Series, Failure> {
        let mut output = Vec::with_capacity(source.len());
        super::input::visit_ticks(source, |row, tick| {
            let tick = tick.ok_or_else(|| {
                Failure::new(Kind::Runtime, "unexpected null in validated source")
            })?;
            let value = index
                .source(tick)
                .and_then(|left| {
                    boundary_count::finish(left, right, self.absolute, self.adjustment)
                })
                .map_err(|error| Failure::from(error).at(row))?;
            output.push(value);
            Ok(())
        })?;
        Ok(Int64Chunked::from_vec(source.name().clone(), output).into_series())
    }

    fn epochs(
        self,
        source: &Series,
        unit: Unit,
        targets: impl Iterator<Item = Result<Option<i128>, Failure>>,
        scalar: bool,
    ) -> Result<Series, Failure> {
        if scalar {
            let mut len = 0;
            let mut value = None;
            // Validate the complete target even for an invalid scalar shape.
            for target in targets {
                value = target?;
                len += 1;
            }
            if len != 1 {
                return Err(Failure::new(
                    Kind::Value,
                    "scalar target must contain one value",
                ));
            }
            let target = value.map(|nanos| self.bucket.index(nanos)).transpose()?;
            self.evaluate(
                source,
                unit,
                std::iter::repeat_with(|| Ok(target.map(Target::Indexed))),
            )
        } else {
            self.evaluate(
                source,
                unit,
                targets.map(|value| value.map(|value| value.map(Target::Nanos))),
            )
        }
    }

    fn physical(
        self,
        source: &Series,
        unit: Unit,
        values: impl Iterator<Item = Option<i64>>,
        target_unit: Unit,
        scalar: bool,
    ) -> Result<Series, Failure> {
        if scalar || matches!(self.bucket, Bucket::Calendar(_)) {
            let epochs = values.map(|value| Ok(value.map(|v| i128::from(v) * target_unit.nanos())));
            return self.epochs(source, unit, epochs, scalar);
        }
        let bucket = TickBucket::new(self.bucket, target_unit);
        self.evaluate(
            source,
            unit,
            values.enumerate().map(|(row, value)| {
                value
                    .map(|tick| bucket.index(tick).map(Target::Indexed))
                    .transpose()
                    .map_err(|e| Failure::from(e).at(row))
            }),
        )
    }
}

fn check_length(source: &Series, len: usize, scalar: bool) -> Result<(), Failure> {
    if !scalar && len != source.len() {
        return Err(Failure::new(
            Kind::Value,
            "target length must equal source length; a one-element collection is not a scalar",
        ));
    }
    Ok(())
}

/// Already prepared epoch inputs for native callers. The Boolean records timezone
/// awareness and independent validity preserves every signed epoch coordinate.
pub enum EpochTargets<'a> {
    /// Broadcast one prepared value, including a missing target.
    Scalar(Option<(i128, bool)>),
    /// Borrow one prepared value per source row.
    Slice(&'a [Option<(i128, bool)>]),
}

/// Count boundaries against prepared coordinates without constructing a target Series.
pub fn execute_epochs(
    source: &Series,
    targets: EpochTargets<'_>,
    unit: &str,
    absolute: bool,
    inclusive: &str,
) -> Result<Series, Failure> {
    let plan = plan(unit, absolute, inclusive)?;
    let (unit, aware) = source_meta(source.dtype())?;
    match targets {
        EpochTargets::Scalar(value) => {
            plan.object_scalar(source, unit, check_awareness(value, aware, None)?)
        }
        EpochTargets::Slice(values) => {
            check_length(source, values.len(), false)?;
            plan.epochs(
                source,
                unit,
                values
                    .iter()
                    .enumerate()
                    .map(|(row, &value)| check_awareness(value, aware, Some(row))),
                false,
            )
        }
    }
}

fn numpy_epochs(
    values: impl Iterator<Item = Option<i64>>,
    code: i32,
    multiplier: i32,
) -> impl Iterator<Item = Result<Option<i128>, Failure>> {
    values.enumerate().map(move |(row, value)| {
        value
            .filter(|v| *v != i64::MIN)
            .map(|v| decode_numpy_ticks(v, code, multiplier).map(|parsed| parsed.nanos))
            .transpose()
            .map_err(|error| numpy_failure(error).at(row))
    })
}

/// Count boundaries against one NumPy datetime tick per source row, treating
/// the reserved minimum tick as missing. The iterator owns or borrows prepared
/// ticks and requires no target Series or collection of decoded epochs.
pub fn execute_numpy_ticks(
    source: &Series,
    ticks: impl ExactSizeIterator<Item = i64>,
    unit: &str,
    absolute: bool,
    inclusive: &str,
    numpy: (i32, i32),
    target_aware: bool,
) -> Result<Series, Failure> {
    let plan = plan(unit, absolute, inclusive)?;
    let (source_unit, source_aware) = source_meta(source.dtype())?;
    check_length(source, ticks.len(), false)?;
    check_column_domain(source_aware, target_aware)?;
    let target_unit = numpy_unit(numpy)?;
    let (code, multiplier) = numpy;
    if (rstimes_core::epoch::NumpyUnit::Second as i32
        ..=rstimes_core::epoch::NumpyUnit::Nanosecond as i32)
        .contains(&code)
        && multiplier == 1
    {
        let values = ticks.map(|value| (value != i64::MIN).then_some(value));
        plan.physical(source, source_unit, values, target_unit, false)
    } else {
        let values = numpy_epochs(ticks.map(Some), code, multiplier);
        plan.epochs(source, source_unit, values, false)
    }
}

/// Run the prepared operation on native Series without Python objects.
pub fn execute(
    inputs: &[Series],
    options: &Options,
    unicode: UnicodeVersion,
) -> Result<Series, Failure> {
    let (source, target, options) = match (inputs, options) {
        ([source], Options::Static(options)) => {
            let (plan, value) = options.validate()?;
            let (unit, aware) = source_meta(source.dtype())?;
            return plan.object_scalar(source, unit, check_awareness(Some(value), aware, None)?);
        }
        ([source, target], Options::Columns(options)) => (source, target, options),
        _ => {
            return Err(Failure::new(
                Kind::Value,
                "boundary diff input count does not match target preparation",
            ));
        }
    };
    let plan = roles(options)?;
    let (unit, aware) = source_meta(source.dtype())?;
    let scalar = options.scalar;
    check_length(source, target.len(), scalar)?;
    let numpy_unit = target_schema(target.dtype(), aware, options)?;
    let type_error = |e: PolarsError| Failure::new(Kind::Type, e.to_string());
    match (options.storage, target.dtype()) {
        (op::STORAGE_BINARY, DataType::Binary) => {
            let values =
                target
                    .binary()
                    .map_err(type_error)?
                    .iter()
                    .enumerate()
                    .map(|(row, value)| {
                        let value = value
                            .map(crate::wire::unpack_date)
                            .transpose()
                            .map_err(|e| e.at(row))?;
                        check_awareness(value, aware, (!scalar).then_some(row))
                    });
            plan.epochs(source, unit, values, scalar)
        }
        (op::STORAGE_NUMPY, DataType::Int64) => {
            let (code, multiplier) = options
                .numpy
                .ok_or_else(|| Failure::new(Kind::Value, "missing NumPy target unit"))?;
            let target_unit =
                numpy_unit.ok_or_else(|| Failure::new(Kind::Value, "missing NumPy target unit"))?;
            let values = target.i64().map_err(type_error)?;
            if (rstimes_core::epoch::NumpyUnit::Second as i32
                ..=rstimes_core::epoch::NumpyUnit::Nanosecond as i32)
                .contains(&code)
                && multiplier == 1
            {
                physical_i64(plan, source, unit, values, target_unit, options)
            } else {
                let values = numpy_epochs(values.iter(), code, multiplier);
                plan.epochs(source, unit, values, scalar)
            }
        }
        (op::STORAGE_NATIVE, DataType::Datetime(target_unit, _)) => {
            let values = target.datetime().map_err(type_error)?.physical();
            physical_i64(
                plan,
                source,
                unit,
                values,
                super::input::epoch_unit(*target_unit),
                options,
            )
        }
        (op::STORAGE_NATIVE, DataType::Date) => {
            // Every signed32 day fits exactly in signed64 seconds.
            let values = target
                .date()
                .map_err(type_error)?
                .physical()
                .iter()
                .map(|value| value.map(|days| i64::from(days) * 86_400));
            plan.physical(source, unit, values, Unit::Second, scalar)
        }
        (op::STORAGE_NATIVE, DataType::Int64) if !aware => physical_i64(
            plan,
            source,
            unit,
            target.i64().map_err(type_error)?,
            Unit::Second,
            options,
        ),
        (op::STORAGE_NATIVE, DataType::Int64) => {
            let values =
                target
                    .i64()
                    .map_err(type_error)?
                    .iter()
                    .enumerate()
                    .map(|(row, value)| {
                        check_awareness(
                            value.map(|v| (i128::from(v) * Unit::Second.nanos(), false)),
                            aware,
                            (!scalar).then_some(row),
                        )
                    });
            plan.epochs(source, unit, values, scalar)
        }
        (op::STORAGE_NATIVE, DataType::Null) => plan.epochs(
            source,
            unit,
            std::iter::repeat_with(|| Ok(None)).take(target.len()),
            scalar,
        ),
        _ if scalar => {
            let mut value = None;
            visit_parsed_targets(target, unicode, |_, target| {
                value = check_awareness(target, aware, None)?;
                Ok(())
            })?;
            plan.epochs(source, unit, (0..target.len()).map(|_| Ok(value)), true)
        }
        _ => {
            let mut values = Vec::with_capacity(target.len());
            visit_parsed_targets(target, unicode, |row, target| {
                values.push(check_awareness(target, aware, Some(row))?);
                Ok(())
            })?;
            plan.epochs(source, unit, values.into_iter().map(Ok), false)
        }
    }
}

fn physical_i64(
    plan: Plan,
    source: &Series,
    unit: Unit,
    values: &Int64Chunked,
    target_unit: Unit,
    options: &ColumnOptions,
) -> Result<Series, Failure> {
    // Only NumPy datetime ticks use MIN as an in-band missing sentinel.
    let valid = |value| options.storage != op::STORAGE_NUMPY || value != i64::MIN;
    if values.null_count() == 0 {
        let values = values
            .into_no_null_iter()
            .map(|value| Some(value).filter(|&v| valid(v)));
        plan.physical(source, unit, values, target_unit, options.scalar)
    } else {
        let values = values.iter().map(|value| value.filter(|&v| valid(v)));
        plan.physical(source, unit, values, target_unit, options.scalar)
    }
}
/// Infer the output field from input fields and validated plugin arguments.
pub fn output_field(fields: &[Field], kwargs: Options) -> PolarsResult<Field> {
    match (fields, kwargs) {
        ([source], Options::Static(options)) => {
            options.validate().map_err(|e| e.polars(ENTRY))?;
            // Awareness is a value constraint, including on empty columns.
            source_meta(source.dtype()).map_err(|e| e.polars(ENTRY))?;
        }
        ([source, target], Options::Columns(options)) => {
            roles(&options).map_err(|e| e.polars(ENTRY))?;
            let (_, aware) = source_meta(source.dtype()).map_err(|e| e.polars(ENTRY))?;
            target_schema(target.dtype(), aware, &options).map_err(|e| e.polars(ENTRY))?;
        }
        _ => {
            return Err(crate::wire::plan_error(
                ENTRY,
                "boundary diff input count does not match target preparation",
            ));
        }
    }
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
    fn static_record_and_arity_are_checked_even_without_schema_inference() {
        let source = Int64Chunked::from_slice("time".into(), &[])
            .into_datetime(TimeUnit::Nanoseconds, None)
            .into_series();
        let options = |version, flag| {
            let mut prepared = crate::wire::pack_date(-1, false);
            prepared[16] = flag;
            Options::Static(StaticOptions {
                version,
                unit: "ns".into(),
                absolute: false,
                inclusive: "one".into(),
                prepared,
            })
        };
        for (arity, version, flag) in [(0, 1, 0), (2, 1, 0), (1, 2, 0), (1, 1, 2)] {
            let inputs = vec![source.clone(); arity];
            let fields = vec![Field::new(source.name().clone(), source.dtype().clone()); arity];
            assert!(output_field(&fields, options(version, flag)).is_err());
            assert!(execute(&inputs, &options(version, flag), UnicodeVersion::V17_0).is_err());
        }
        let inputs = [source];
        let error = execute(&inputs, &options(1, 1), UnicodeVersion::V17_0)
            .err()
            .unwrap();
        assert!(matches!(error.kind, Kind::Type));
        assert!(execute(&inputs, &options(1, 0), UnicodeVersion::V17_0).is_ok());
    }

    #[test]
    fn numpy_epoch_rejects_nonpositive_multiplier_as_value_error() {
        for multiplier in [0, -1] {
            let error = numpy_epochs([Some(0)].into_iter(), 10, multiplier)
                .next()
                .unwrap()
                .unwrap_err();
            assert!(matches!(error.kind, Kind::Value));
            assert_eq!(error.row, Some(0));
            assert!(error.message.contains("invalid NumPy unit multiplier"));
        }
    }

    #[test]
    fn numpy_schema_rejects_invalid_metadata_before_execution() {
        let fields = [
            Field::new("source".into(), DataType::Date),
            Field::new("target".into(), DataType::Int64),
        ];
        for (numpy, message) in [
            ((10, 0), "invalid NumPy unit multiplier"),
            ((10, -1), "invalid NumPy unit multiplier"),
            ((3, 1), "unsupported NumPy date unit"),
        ] {
            let options = ColumnOptions {
                version: 1,
                unit: "ns".into(),
                absolute: false,
                inclusive: "one".into(),
                scalar: false,
                storage: 1,
                numpy: Some(numpy),
                aware: false,
            };
            let failure = target_schema(fields[1].dtype(), false, &options).unwrap_err();
            assert!(matches!(failure.kind, Kind::Value));
            assert_eq!(failure.row, None);
            let error = output_field(&fields, Options::Columns(options)).unwrap_err();
            assert!(error.to_string().contains(message));
        }
    }

    #[test]
    fn physical_targets_align_across_unequal_chunk_boundaries() {
        let mut source = Int64Chunked::from_slice_options("source".into(), &[Some(i64::MIN), None]);
        source
            .append(&Int64Chunked::from_slice("source".into(), &[0]))
            .unwrap();
        let mut target = Int64Chunked::from_slice("target".into(), &[i64::MIN]);
        target
            .append(&Int64Chunked::from_slice("target".into(), &[2, -1]))
            .unwrap();
        let source = source
            .into_datetime(TimeUnit::Nanoseconds, None)
            .into_series();
        let target = target
            .into_datetime(TimeUnit::Nanoseconds, None)
            .into_series();
        let options = ColumnOptions {
            version: 1,
            unit: "ns".into(),
            absolute: false,
            inclusive: "one".into(),
            scalar: false,
            storage: 0,
            numpy: None,
            aware: false,
        };
        let result = pldt_diff(
            &[source, target],
            Options::Columns(options),
            UnicodeVersion::V17_0,
        )
        .unwrap();
        assert_eq!(
            result.i64().unwrap().iter().collect::<Vec<_>>(),
            [Some(0), None, Some(1)]
        );
    }

    #[test]
    fn later_target_awareness_precedes_an_earlier_result_overflow() {
        let source = Int64Chunked::from_slice_options("source".into(), &[Some(i64::MAX), None])
            .into_datetime(TimeUnit::Nanoseconds, None)
            .into_series();
        let targets = [Some((-1, false)), Some((0, true))];
        let error = execute_epochs(&source, EpochTargets::Slice(&targets), "ns", false, "one")
            .err()
            .unwrap();
        assert_eq!(error.row, Some(1));
        assert!(matches!(error.kind, Kind::Type));
    }

    #[test]
    fn wide_numpy_epoch_overflow_stays_in_the_polars_error_channel() {
        let source = Int64Chunked::from_slice("source".into(), &[0])
            .into_datetime(TimeUnit::Nanoseconds, None)
            .into_series();
        let target = Series::new("target".into(), [i64::MAX]);
        let options = ColumnOptions {
            version: 1,
            unit: "ns".into(),
            absolute: false,
            inclusive: "one".into(),
            scalar: false,
            storage: 1,
            numpy: Some((0, 1_000_000)),
            aware: false,
        };
        let error = pldt_diff(
            &[source, target],
            Options::Columns(options),
            UnicodeVersion::V17_0,
        )
        .unwrap_err();
        let message = error.to_string();
        assert!(message.contains("batch item 0"));
        assert!(message.starts_with("Expr.pldt.diff: "));
        assert!(message.contains("NumPy datetime epoch overflow"));
        assert!(!message.contains("OverflowError:"));
    }
}
