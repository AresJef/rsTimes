//! Native current-time and numerical factories; one final date column only.
use super::finish::{Failure, Kind, Rows};
use super::input::{optional_factory_unit as output_unit, resolution};
use super::zones::Policies;
use crate::epoch::Unit;
use crate::temporal_zone::{Zone, ZoneData};
use polars::prelude::*;
use serde::Deserialize;

#[derive(Clone, Copy, Deserialize)]
#[serde(rename_all = "snake_case")]
/// Operation selector for the prepared batch.
pub enum Operation {
    /// Select seconds processing.
    Seconds,
    /// Select micros processing.
    Micros,
    /// Select timestamp processing.
    Timestamp,
    /// Select local timestamp processing.
    LocalTimestamp,
    /// Select utc timestamp processing.
    UtcTimestamp,
}
impl Operation {
    /// Report the public operation name for failure context.
    pub fn entry(self) -> &'static str {
        match self {
            Self::Seconds => "Pldt.fromseconds",
            Self::Micros => "Pldt.frommicroseconds",
            Self::Timestamp => "Pldt.fromtimestamp",
            Self::LocalTimestamp => "Pldt.fromtimestamp",
            Self::UtcTimestamp => "Pldt.utcfromtimestamp",
        }
    }
    /// Report whether input coordinates represent known instants.
    pub fn instant(self) -> bool {
        matches!(
            self,
            Self::Timestamp | Self::LocalTimestamp | Self::UtcTimestamp
        )
    }
}
/// Build a clock-based column by reading the prepared clock at most once.
pub fn current<F: FnOnce() -> i128>(
    count: usize,
    unit: Unit,
    name: PlSmallStr,
    zone: Option<&Zone>,
    naive: bool,
    clock: F,
) -> Result<Series, Failure> {
    count
        .checked_mul(8)
        .filter(|size| *size <= isize::MAX as usize)
        .ok_or_else(|| Failure::new(Kind::Capacity, "size exceeds the native date column range"))?;
    let output_zone = if naive {
        None
    } else {
        TimeZone::opt_try_new(zone.map(Zone::key))
            .map_err(|error| Failure::new(Kind::Value, error.to_string()))?
    };
    let mut values = Vec::new();
    values
        .try_reserve_exact(count)
        .map_err(|_| Failure::new(Kind::Memory, "cannot allocate the requested date column"))?;
    if count != 0 {
        let mut ns = clock();
        if naive {
            ns = zone
                .ok_or_else(|| Failure::new(Kind::Runtime, "local clock requires a prepared zone"))?
                .wall(ns)?
        }
        let value = crate::precision::epoch_tick(ns, unit.nanos(), true)
            .map_err(|_| Failure::new(Kind::Capacity, "current clock exceeds the selected unit"))?;
        values.resize(count, value);
    }
    Ok(Int64Chunked::from_vec(name, values)
        .into_datetime(resolution(unit), output_zone)
        .into_series())
}
/// Typed numeric epoch coordinates with an independent validity mask.
pub struct Values {
    /// Logical size for a single static input.
    pub repeat: Option<usize>,
    /// Prepared nanos for this operation.
    pub nanos: Vec<Option<i128>>,
}
/// Read native numeric epoch coordinates in positional order.
pub fn native_values(source: &Series, operation: Operation) -> Result<Values, Failure> {
    let mut output = Vec::with_capacity(source.len());
    match source.dtype() {
        DataType::Null => output.resize(source.len(), None),
        DataType::String => {
            for (row, value) in source
                .str()
                .map_err(|error| Failure::new(Kind::Type, error.to_string()))?
                .iter()
                .enumerate()
            {
                if value.is_some_and(|value| !super::text::missing(value)) {
                    return Err(Failure::new(
                        Kind::Type,
                        "numeric factories do not parse text numbers",
                    )
                    .at(row));
                }
                output.push(None)
            }
        }
        dtype if dtype.is_integer() => {
            let values = source
                .strict_cast(&DataType::Int128)
                .map_err(|_| Failure::new(Kind::Capacity, "numeric quantity exceeds signed128"))?;
            let scale = if matches!(operation, Operation::Micros) {
                1000
            } else {
                1_000_000_000
            };
            for (row, value) in values
                .i128()
                .map_err(|error| Failure::new(Kind::Type, error.to_string()))?
                .iter()
                .enumerate()
            {
                output.push(
                    value
                        .map(|value| {
                            value.checked_mul(scale).ok_or_else(|| {
                                Failure::new(
                                    Kind::Capacity,
                                    "numeric quantity exceeds native nanoseconds",
                                )
                                .at(row)
                            })
                        })
                        .transpose()?,
                );
            }
        }
        dtype if dtype.is_numeric() => {
            let values = source
                .cast(&DataType::Float64)
                .map_err(|error| Failure::new(Kind::Type, error.to_string()))?;
            for (row, value) in values
                .f64()
                .map_err(|error| Failure::new(Kind::Type, error.to_string()))?
                .iter()
                .enumerate()
            {
                output.push(
                    value
                        .map(|value| {
                            if matches!(operation, Operation::Micros) && !value.is_nan() {
                                return Err(Failure::new(
                                    Kind::Type,
                                    "microseconds require integer index values, not floats",
                                )
                                .at(row));
                            }
                            float_seconds(value).map_err(|error| error.at(row))
                        })
                        .transpose()?
                        .flatten(),
                );
            }
        }
        _ => {
            return Err(Failure::new(
                Kind::Type,
                "numeric factories require numeric values, not dates, durations or booleans",
            ));
        }
    }
    Ok(Values {
        nanos: output,
        repeat: None,
    })
}
/// Assemble the final typed Series from prepared values.
pub fn finish(
    values: Values,
    name: PlSmallStr,
    operation: Operation,
    requested: Option<Unit>,
    target: Option<&Zone>,
    local: Option<&Zone>,
    policy: &Policies,
) -> Result<Series, Failure> {
    policy.check_len(values.repeat.unwrap_or(values.nanos.len()))?;
    let mut rows = Rows::new(Unit::Microsecond);
    for (row, value) in values.nanos.into_iter().enumerate() {
        let Some(mut ns) = value else {
            rows.missing();
            continue;
        };
        if matches!(operation, Operation::LocalTimestamp) {
            ns = local
                .ok_or_else(|| {
                    Failure::new(
                        Kind::Runtime,
                        "local timestamp requires prepared local rules",
                    )
                })?
                .wall(ns)
                .map_err(|error| Failure::from(error).at(row))?
        }
        let unit = if ns.rem_euclid(1000) == 0 {
            Unit::Microsecond
        } else {
            Unit::Nanosecond
        };
        rows.push(ns, 0, operation.instant(), unit);
    }
    if let Some(size) = values.repeat {
        rows.repeat(size)?;
    }
    rows.finish(name, requested, target, policy, false)
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
/// Plugin options deserialized from the SDK kwargs.
pub struct Options {
    version: u8,
    operation: Operation,
    unit: Option<String>,
    target: Option<ZoneData>,
    local: Option<ZoneData>,
    policy: Policies,
    mask_scalar: bool,
}
/// Infer the output field from input fields and validated plugin arguments.
pub fn output_field(fields: &[Field], options: Options) -> PolarsResult<Field> {
    polars_ensure!(options.version==crate::wire::VERSION&&!fields.is_empty()&&fields.len()<=2,InvalidOperation:"invalid numeric factory preparation");
    let dtype = fields[0].dtype();
    polars_ensure!(dtype.is_numeric()||matches!(dtype,DataType::Null|DataType::String),InvalidOperation:"numeric factories require numbers, not dates/durations/booleans");
    if let Some(mask) = fields.get(1) {
        polars_ensure!(mask.dtype()==&DataType::Boolean,InvalidOperation:"ambiguous Expr requires Boolean")
    }
    let unit = output_unit(options.unit.as_deref())
        .map_err(|error| error.polars(options.operation.entry()))?;
    let default_allowed = matches!(options.operation, Operation::Micros)
        || dtype.is_integer()
        || matches!(dtype, DataType::Null | DataType::String);
    polars_ensure!(unit.is_some()||default_allowed,InvalidOperation:"floating seconds Expr requires explicit unit (ms/us/ns)");
    let zone = TimeZone::opt_try_new(options.target.map(|zone| zone.key))?;
    Ok(Field::new(
        fields[0].name().clone(),
        DataType::Datetime(resolution(unit.unwrap_or(Unit::Microsecond)), zone),
    ))
}
/// Evaluate the numbers expression on native Series.
pub fn pldt_numbers(inputs: &[Series], kwargs: Options) -> PolarsResult<Series> {
    polars_ensure!(kwargs.version==crate::wire::VERSION&&!inputs.is_empty()&&inputs.len()<=2,InvalidOperation:"invalid numeric factory inputs");
    let entry = kwargs.operation.entry();
    let unit = output_unit(kwargs.unit.as_deref())
        .map_err(|error| error.polars(entry))?
        .or(Some(Unit::Microsecond));
    let target = kwargs
        .target
        .map(Zone::from_data)
        .transpose()
        .map_err(|message| polars_err!(ComputeError:"{}: {}",entry,message))?;
    let local = kwargs
        .local
        .map(Zone::from_data)
        .transpose()
        .map_err(|message| polars_err!(ComputeError:"{}: {}",entry,message))?;
    let policy = kwargs
        .policy
        .with_optional_expression_mask(inputs.get(1), kwargs.mask_scalar)
        .map_err(|error| polars_err!(ComputeError:"{}: {}",entry,error))?;
    let values =
        native_values(&inputs[0], kwargs.operation).map_err(|error| error.polars(entry))?;
    finish(
        values,
        inputs[0].name().clone(),
        kwargs.operation,
        unit,
        target.as_ref(),
        local.as_ref(),
        &policy,
    )
    .map_err(|error| error.polars(entry))
}

/// Convert a floating seconds value into exact native epoch coordinates.
pub(crate) fn float_seconds(value: f64) -> Result<Option<i128>, Failure> {
    if value.is_nan() {
        return Ok(None);
    }
    crate::precision::float_epoch_nanos(value, 1_000_000_000)
        .map(Some)
        .map_err(|_| Failure::new(Kind::Capacity, "numeric epoch is too large"))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn current_clock_once_or_never_and_native_tail() {
        let calls = std::cell::Cell::new(0);
        let zone = Zone::named("UTC").unwrap();
        let value = current(
            3,
            Unit::Nanosecond,
            "stamp".into(),
            Some(&zone),
            false,
            || {
                calls.set(calls.get() + 1);
                1_123_456_789
            },
        )
        .unwrap_or_else(|_| panic!("valid clock"));
        assert_eq!(calls.get(), 1);
        assert_eq!(
            value.datetime().unwrap().physical().get(2),
            Some(1_123_456_789)
        );
        let value = current(0, Unit::Nanosecond, "stamp".into(), None, true, || {
            panic!("must not read empty clock")
        })
        .unwrap_or_else(|_| panic!("empty clock"));
        assert_eq!(value.len(), 0);
        let local = Zone::named("Etc/GMT-8").unwrap();
        let value = current(
            2,
            Unit::Millisecond,
            "stamp".into(),
            Some(&local),
            true,
            || 1_123_456_789,
        )
        .unwrap_or_else(|_| panic!("local clock"));
        assert_eq!(
            value.datetime().unwrap().physical().get(0),
            Some(28_801_123)
        );
        assert_eq!(
            value.dtype(),
            &DataType::Datetime(TimeUnit::Milliseconds, None)
        );
    }
}
