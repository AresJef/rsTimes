//! Scalar/positional integer calendar factories with a single native exit.
use super::finish::{Failure, Kind, Rows};
use super::input::factory_unit as selected;
use super::zones::Policies;
use crate::batch_shape::{Column, length};
use crate::epoch::Unit;
use crate::temporal_zone::{Zone, ZoneData};
use polars::prelude::*;
use serde::Deserialize;
const NS_DAY: i128 = 86_400_000_000_000;
#[derive(Clone, Copy, Deserialize)]
#[serde(rename_all = "lowercase")]
/// Operation selector for the prepared batch.
pub enum Operation {
    /// Select ordinal processing.
    Ordinal,
    /// Select iso processing.
    Iso,
    /// Select doy processing.
    Doy,
}
impl Operation {
    /// Report the public operation name for failure context.
    pub fn entry(self) -> &'static str {
        match self {
            Self::Ordinal => "Pldt.fromordinal",
            Self::Iso => "Pldt.fromisocalendar",
            Self::Doy => "Pldt.fromdayofyear",
        }
    }
    fn arity(self) -> usize {
        self.parameters().len()
    }
    fn parameters(self) -> &'static [&'static str] {
        match self {
            Self::Ordinal => &["ordinal"],
            Self::Iso => &["year", "week", "weekday"],
            Self::Doy => &["year", "doy"],
        }
    }
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
/// Plugin options deserialized from the SDK kwargs.
pub struct Options {
    version: u8,
    operation: Operation,
    unit: String,
    target: Option<ZoneData>,
    policy: Policies,
    scalars: Vec<bool>,
    mask_scalar: bool,
}
fn integer_dtype(dtype: &DataType) -> bool {
    dtype.is_integer()
        || matches!(
            dtype,
            DataType::Null
                | DataType::Float16
                | DataType::Float32
                | DataType::Float64
                | DataType::String
        )
}
/// Infer the output field from input fields and validated plugin arguments.
pub fn output_field(fields: &[Field], kwargs: Options) -> PolarsResult<Field> {
    let arity = kwargs.operation.arity();
    polars_ensure!(kwargs.version==crate::wire::VERSION&&kwargs.scalars.len()==arity&&(fields.len()==arity||fields.len()==arity+1),InvalidOperation:"invalid calendar factory preparation");
    for (field, parameter) in fields.iter().zip(kwargs.operation.parameters()) {
        polars_ensure!(integer_dtype(field.dtype()),InvalidOperation:"{}: {} requires integer dtype",kwargs.operation.entry(),parameter);
    }
    if let Some(mask) = fields.get(arity) {
        polars_ensure!(mask.dtype()==&DataType::Boolean,InvalidOperation:"ambiguous Expr requires Boolean");
    }
    let unit = selected(&kwargs.unit).map_err(|error| error.polars(kwargs.operation.entry()))?;
    let zone = TimeZone::opt_try_new(kwargs.target.map(|zone| zone.key))?;
    Ok(Field::new(
        fields[0].name().clone(),
        DataType::Datetime(super::input::resolution(unit), zone),
    ))
}
fn checked_wide<T>(values: impl Iterator<Item = Option<T>>) -> Result<Vec<Option<i64>>, Failure>
where
    i64: TryFrom<T>,
{
    values
        .enumerate()
        .map(|(row, value)| {
            value
                .map(|value| {
                    i64::try_from(value).map_err(|_| {
                        Failure::new(Kind::Capacity, "integer component exceeds signed64").at(row)
                    })
                })
                .transpose()
        })
        .collect()
}

/// Read typed values in the requested component role.
pub fn values(source: &Series, scalar: bool) -> Result<Column<Option<i64>>, Failure> {
    let values = match source.dtype() {
        DataType::Null => vec![None; source.len()],
        DataType::Int64 => source
            .i64()
            .map_err(|error| Failure::new(Kind::Type, error.to_string()))?
            .iter()
            .collect(),
        DataType::UInt64 => checked_wide(
            source
                .u64()
                .map_err(|error| Failure::new(Kind::Type, error.to_string()))?
                .iter(),
        )?,
        DataType::UInt128 => checked_wide(
            source
                .u128()
                .map_err(|error| Failure::new(Kind::Type, error.to_string()))?
                .iter(),
        )?,
        DataType::Int128 => checked_wide(
            source
                .i128()
                .map_err(|error| Failure::new(Kind::Type, error.to_string()))?
                .iter(),
        )?,
        dtype if dtype.is_integer() => source
            .strict_cast(&DataType::Int64)
            .map_err(|_| Failure::new(Kind::Capacity, "integer component exceeds signed64"))?
            .i64()
            .map_err(|error| Failure::new(Kind::Type, error.to_string()))?
            .iter()
            .collect(),
        DataType::Float16 | DataType::Float32 | DataType::Float64 => {
            let cast = source
                .strict_cast(&DataType::Float64)
                .map_err(|error| Failure::new(Kind::Type, error.to_string()))?;
            let mut out = Vec::with_capacity(source.len());
            for (row, value) in cast
                .f64()
                .map_err(|error| Failure::new(Kind::Type, error.to_string()))?
                .iter()
                .enumerate()
            {
                if value.is_some_and(|value| !value.is_nan()) {
                    return Err(Failure::new(
                        Kind::Type,
                        "calendar components require integer index values, not floats",
                    )
                    .at(row));
                }
                out.push(None);
            }
            out
        }
        DataType::String => {
            let mut out = Vec::with_capacity(source.len());
            for (row, value) in source
                .str()
                .map_err(|error| Failure::new(Kind::Type, error.to_string()))?
                .iter()
                .enumerate()
            {
                if value.is_some_and(|value| !super::text::missing(value)) {
                    return Err(Failure::new(
                        Kind::Type,
                        "calendar components do not parse text numbers",
                    )
                    .at(row));
                }
                out.push(None);
            }
            out
        }
        _ => {
            return Err(Failure::new(
                Kind::Type,
                "calendar components require integers, not Boolean/date/duration values",
            ));
        }
    };
    if scalar {
        if values.len() != 1 {
            return Err(Failure::new(
                Kind::Runtime,
                "a logical scalar component must contain one value",
            ));
        }
        Ok(Column::Scalar(values[0]))
    } else {
        Ok(Column::Values(values))
    }
}
type CalendarFailure = (Failure, Option<&'static str>);

/// Evaluate the operation on native inputs and assemble its typed result.
pub fn calculate(
    sources: &[Series],
    scalars: &[bool],
    size: Option<usize>,
    operation: Operation,
    unit: Unit,
    target: Option<&Zone>,
    policy: &Policies,
) -> Result<Series, CalendarFailure> {
    if sources.len() != operation.arity() || scalars.len() != sources.len() {
        return Err((
            Failure::new(Kind::Runtime, "invalid calendar component arity"),
            None,
        ));
    }
    let parameters = operation.parameters();
    let values = sources
        .iter()
        .zip(scalars)
        .zip(parameters)
        .map(|((source, scalar), &parameter)| {
            values(source, *scalar).map_err(|mut failure| {
                if *scalar {
                    failure.row = None;
                }
                (failure, Some(parameter))
            })
        })
        .collect::<Result<Vec<_>, _>>()?;
    let columns = values.iter().collect::<Vec<_>>();
    prepared(
        &columns,
        sources[0].name().clone(),
        size,
        operation,
        unit,
        target,
        policy,
    )
}

/// Calendar evaluation over owned eager snapshots or decoded plugin fields.
pub fn prepared(
    values: &[&Column<Option<i64>>],
    name: PlSmallStr,
    size: Option<usize>,
    operation: Operation,
    unit: Unit,
    target: Option<&Zone>,
    policy: &Policies,
) -> Result<Series, CalendarFailure> {
    if values.len() != operation.arity() {
        return Err((
            Failure::new(Kind::Runtime, "invalid calendar component arity"),
            None,
        ));
    }
    let parameters = operation.parameters();
    let size = length(values.iter().map(|value| value.len()), size)
        .map_err(|message| (Failure::new(Kind::Value, message), None))?;
    // Validate every supplied low component even when another value is missing,
    // a column is empty, or all-scalar output explicitly requests zero rows.
    for (index, value) in values.iter().enumerate().skip(1) {
        let bad_row = match value {
            Column::Scalar(value) => value.is_some_and(|v| v < 1).then_some(None),
            Column::Values(values) => values
                .iter()
                .position(|v| v.is_some_and(|v| v < 1))
                .map(Some),
        };
        if let Some(row) = bad_row {
            let mut failure = Failure::new(
                Kind::Value,
                format!(
                    "{} must be at least 1",
                    if matches!(operation, Operation::Doy) {
                        "doy"
                    } else if index == 1 {
                        "ISO week"
                    } else {
                        "ISO weekday"
                    }
                ),
            );
            failure.row = row;
            return Err((failure, Some(parameters[index])));
        }
    }
    policy
        .check_len(size)
        .map_err(|failure| (Failure::from(failure), None))?;
    let mut rows = Rows::new(Unit::Microsecond);
    if size > 0 && values.iter().all(|value| value.len().is_none()) {
        push(&mut rows, values, 0, operation).map_err(|failure| (failure, None))?;
        rows.repeat(size).map_err(|failure| (failure, None))?;
    } else {
        for row in 0..size {
            push(&mut rows, values, row, operation).map_err(|failure| (failure, None))?;
        }
    }
    rows.finish(name, Some(unit), target, policy, false)
        .map_err(|failure| (failure, None))
}
fn push(
    rows: &mut Rows,
    values: &[&Column<Option<i64>>],
    row: usize,
    operation: Operation,
) -> Result<(), Failure> {
    let a = values[0].get(row);
    let b = values.get(1).map(|value| value.get(row));
    let c = values.get(2).map(|value| value.get(row));
    if a.is_none()
        || b.is_some_and(|value| value.is_none())
        || c.is_some_and(|value| value.is_none())
    {
        rows.missing();
        return Ok(());
    }
    let a =
        a.ok_or_else(|| Failure::new(Kind::Runtime, "validated calendar component was lost"))?;
    let ordinal = match operation {
        Operation::Ordinal => Ok(a),
        Operation::Doy => rstimes_core::calendar::year_day_ordinal(a, b.flatten().unwrap_or(1)),
        Operation::Iso => rstimes_core::calendar::iso_ordinal(
            a,
            b.flatten().unwrap_or(1),
            c.flatten().unwrap_or(1),
        ),
    }
    .map_err(|message| Failure::new(Kind::Capacity, message).at(row))?;
    rows.push(
        (i128::from(ordinal) - 719_163) * NS_DAY,
        0,
        false,
        Unit::Microsecond,
    );
    Ok(())
}
/// Evaluate the calendar expression on native Series.
pub fn pldt_calendar(inputs: &[Series], kwargs: Options) -> PolarsResult<Series> {
    let arity = kwargs.operation.arity();
    let entry = kwargs.operation.entry();
    polars_ensure!(kwargs.version==crate::wire::VERSION&&(inputs.len()==arity||inputs.len()==arity+1),InvalidOperation:"invalid calendar factory inputs");
    let target = kwargs
        .target
        .map(Zone::from_data)
        .transpose()
        .map_err(|message| polars_err!(ComputeError:"{}: {}",entry,message))?;
    let policy = kwargs
        .policy
        .with_optional_expression_mask(inputs.get(arity), kwargs.mask_scalar)
        .map_err(|error| polars_err!(ComputeError:"{}: {}",entry,error))?;
    // Scalar Exprs evaluate as one logical row and can be broadcast by Polars.
    let size = kwargs.scalars.iter().all(|value| *value).then_some(1);
    calculate(
        &inputs[..arity],
        &kwargs.scalars,
        size,
        kwargs.operation,
        selected(&kwargs.unit).map_err(|error| error.polars(entry))?,
        target.as_ref(),
        &policy,
    )
    .map_err(|(error, parameter)| error.polars_parameter(entry, parameter))
}
