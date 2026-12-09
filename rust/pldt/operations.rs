//! Prepared field roles and native local-calendar column transforms.
use super::finish::{Failure, Kind, Rows};
use super::zones::{Context, Policies, PolicyContext};
use crate::batch_shape::Column;
use crate::date_transform;
use crate::temporal_zone::{Candidates, Zone, ZoneData};
use polars::prelude::*;
use pyo3::prelude::*;
use pyo3::types::{PyByteArray, PyBytes, PyString};
use pyo3_polars::{PySeries, derive::polars_expr};
use serde::Deserialize;
use std::borrow::Borrow;

/// Eager preparation owns the same checked values that the native call reads.
#[pyclass(frozen, skip_from_py_object, name = "_PldtField")]
struct PreparedField {
    values: Column<Option<i64>>,
    role: Role,
}

#[derive(Clone, Copy, PartialEq, Eq)]
struct Role {
    optional: bool,
    names: u8,
    low: Option<i64>,
    high: Option<i64>,
}
impl Role {
    fn value(self, value: Option<i64>) -> Result<Option<i64>, Failure> {
        if value.is_none() && !self.optional {
            return Err(Failure::new(
                Kind::Type,
                "relative increments require integers; use 0 rather than None/null",
            ));
        }
        if value.is_some_and(|v| {
            self.low.is_some_and(|low| v < low) || self.high.is_some_and(|high| v > high)
        }) {
            return Err(Failure::new(
                Kind::Value,
                format!(
                    "field must be in the inclusive range {} through {}",
                    self.low.unwrap_or(i64::MIN),
                    self.high.unwrap_or(i64::MAX)
                ),
            ));
        }
        Ok(value)
    }
    fn name(self, text: &str) -> Result<i64, Failure> {
        let value = crate::pydt::lookup_default_name(text, self.names == 2);
        if value < 0 {
            Err(Failure::new(
                Kind::Value,
                format!(
                    "unknown {} name {}",
                    if self.names == 2 { "weekday" } else { "month" },
                    crate::error_context::native_text_preview(text, '"'),
                ),
            ))
        } else {
            Ok(i64::from(value))
        }
    }
}
const REQUIRED: Role = Role {
    optional: false,
    names: 0,
    low: None,
    high: None,
};
const OPTIONAL: Role = Role {
    optional: true,
    ..REQUIRED
};
const fn bounded(low: i64, high: i64, names: u8) -> Role {
    Role {
        low: Some(low),
        high: Some(high),
        names,
        ..OPTIONAL
    }
}

fn roles(kind: &str) -> Result<&'static [Role], Failure> {
    Ok(match kind {
        "replace" | "adjust" => {
            const {
                &[
                    OPTIONAL,
                    bounded(1, 12, 0),
                    bounded(1, 31, 0),
                    bounded(0, 23, 0),
                    bounded(0, 59, 0),
                    bounded(0, 59, 0),
                    bounded(0, 999_999, 0),
                    bounded(0, 999, 0),
                ]
            }
        }
        "add" | "sub" => &[REQUIRED; 11],
        "year" => const { &[REQUIRED, bounded(1, 12, 1), bounded(1, 31, 0)] },
        "quarter" => const { &[REQUIRED, bounded(1, 3, 0), bounded(1, 31, 0)] },
        "month" => const { &[REQUIRED, bounded(1, 31, 0)] },
        "weekday" => const { &[REQUIRED, bounded(0, 6, 2)] },
        "day" => &[REQUIRED],
        _ => return Err(Failure::new(Kind::Runtime, "unknown calendar transform")),
    })
}
fn values(source: &Series, scalar: bool, role: Role) -> Result<Column<Option<i64>>, Failure> {
    let mut output = Vec::with_capacity(source.len());
    match source.dtype() {
        DataType::Null if role.optional => output.resize(source.len(), None),
        dtype if dtype.is_integer() => {
            let cast = source
                .strict_cast(&DataType::Int64)
                .map_err(|_| Failure::new(Kind::Capacity, "integer field exceeds signed64"))?;
            for (row, value) in cast
                .i64()
                .map_err(|e| Failure::new(Kind::Type, e.to_string()))?
                .iter()
                .enumerate()
            {
                output.push(role.value(value).map_err(|e| e.at(row))?);
            }
        }
        DataType::String if role.names != 0 => {
            for (row, value) in source
                .str()
                .map_err(|e| Failure::new(Kind::Type, e.to_string()))?
                .iter()
                .enumerate()
            {
                let value = value
                    .map(|value| role.name(value))
                    .transpose()
                    .map_err(|e| e.at(row))?;
                output.push(role.value(value).map_err(|e| e.at(row))?);
            }
        }
        _ => {
            return Err(Failure::new(
                Kind::Type,
                "requires integer fields, not Boolean/float/date/duration values; only optional selectors accept saved names",
            ));
        }
    }
    if scalar {
        if output.len() != 1 {
            return Err(Failure::new(
                Kind::Value,
                "a logical scalar field must contain exactly one value",
            ));
        }
        Ok(Column::Scalar(output[0]))
    } else {
        Ok(Column::Values(output))
    }
}

pub(super) fn query_values(
    source: &Series,
    scalar: bool,
    names: u8,
) -> Result<Column<Option<i64>>, Failure> {
    values(
        source,
        scalar,
        Role {
            optional: false,
            names,
            low: None,
            high: None,
        },
    )
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Options {
    version: u8,
    kind: String,
    entry: String,
    scalars: Vec<bool>,
    target: Option<ZoneData>,
    replace_zone: bool,
    policy: Option<Policies>,
    mask_scalar: bool,
}
fn schema(source: &Field, options: &Options) -> PolarsResult<Field> {
    let (unit, zone) = match source.dtype() {
        DataType::Datetime(unit, zone) => (*unit, zone.clone()),
        DataType::Date if !matches!(options.kind.as_str(), "replace" | "adjust") => {
            (TimeUnit::Milliseconds, None)
        }
        _ => {
            polars_bail!(InvalidOperation:"{} requires Datetime input; use parse/fromdate first for field replacement",options.entry)
        }
    };
    let output = if options.replace_zone {
        TimeZone::opt_try_new(options.target.as_ref().map(|value| value.key.as_str()))?
    } else {
        zone
    };
    Ok(Field::new(
        source.name().clone(),
        DataType::Datetime(unit, output),
    ))
}

fn output_field(fields: &[Field], kwargs: Options) -> PolarsResult<Field> {
    let roles = roles(&kwargs.kind).map_err(|e| e.polars(&kwargs.entry))?;
    polars_ensure!(kwargs.version==1&&kwargs.scalars.len()==roles.len()&&(fields.len()==roles.len()+1||fields.len()==roles.len()+2),InvalidOperation:"invalid native transform preparation");
    for (field, role) in fields[1..=roles.len()].iter().zip(roles) {
        polars_ensure!(field.dtype().is_integer()||(role.optional&&field.dtype()==&DataType::Null)||(role.names!=0&&field.dtype()==&DataType::String),InvalidOperation:"{}: invalid field dtype for {}",kwargs.entry,field.name());
    }
    if let Some(field) = fields.get(kwargs.scalars.len() + 1) {
        polars_ensure!(field.dtype()==&DataType::Boolean,InvalidOperation:"ambiguous Expr requires Boolean dtype")
    }
    schema(&fields[0], &kwargs)
}
pub(super) fn automatic(
    wall: i128,
    instant: i128,
    source_wall: i128,
    zone: &Zone,
) -> Result<i128, Failure> {
    let source_offset = source_wall - instant;
    let select = |wall, a, b| crate::calendar::calendar_repeat(wall, source_offset, a, b);
    let candidate = zone.candidates(wall)?;
    let Candidates::Gap { before, after } = candidate else {
        return Ok(match candidate {
            Candidates::One(value) => value,
            Candidates::Repeated(a, b) => select(wall, a, b),
            Candidates::Gap { .. } => unreachable!(),
        });
    };
    let before = i128::from(before) * 1_000_000_000;
    let after = i128::from(after) * 1_000_000_000;
    let forward =
        crate::calendar::calendar_gap_forward(wall, source_wall, source_offset, before, after);
    for shifted in crate::calendar::calendar_gap_targets(wall, after - before, forward)
        .into_iter()
        .flatten()
    {
        match zone.candidates(shifted)? {
            Candidates::One(value) => return Ok(value),
            Candidates::Repeated(a, b) => return Ok(select(shifted, a, b)),
            Candidates::Gap { .. } => {}
        }
    }
    Err(Failure::new(
        Kind::Value,
        "the selected calendar day has no valid local result; choose another date",
    ))
}
fn transform<C: Borrow<Column<Option<i64>>>>(
    source: &Series,
    options: &Options,
    target: Option<&Zone>,
    policy: Option<&Policies>,
    prepare: impl FnOnce() -> Result<Vec<C>, Failure>,
) -> Result<Series, Failure> {
    let (unit, source_name) = match source.dtype() {
        DataType::Datetime(resolution, zone) => {
            (super::input::epoch_unit(*resolution), zone.as_ref())
        }
        DataType::Date if !matches!(options.kind.as_str(), "replace" | "adjust") => {
            (crate::epoch::Unit::Millisecond, None)
        }
        _ => {
            return Err(Failure::new(
                Kind::Type,
                "requires a Datetime source; use parse/fromdate first for field replacement",
            ));
        }
    };
    let values = prepare()?;
    if values
        .iter()
        .any(|value| value.borrow().len().is_some_and(|len| len != source.len()))
    {
        return Err(Failure::new(
            Kind::Value,
            "every field collection must equal the source length; length-one collections are not scalar",
        ));
    }
    let increment =
        date_transform::scalar_increment(&options.kind, |i| values[i].borrow().scalar().flatten());
    let shift = date_transform::short_wall_shift(&options.kind, increment.as_ref(), || {
        values[0].borrow().scalar().flatten()
    });
    let source_zone = source_name
        .map(|key| Zone::named(key.as_str()))
        .transpose()
        .map_err(|message| Failure::new(Kind::Value, message))?;
    let output = if options.replace_zone {
        target
    } else {
        source_zone.as_ref()
    };
    if let Some(policy) = policy {
        policy.check_len(source.len())?;
    }
    let same = source_name.map(|v| v.as_str()) == output.map(Zone::key);
    let transform_row = |row: usize,
                         value: Option<i128>|
     -> Result<Option<(i128, bool)>, Failure> {
        let Some(instant) = value else {
            return Ok(None);
        };
        let wall = source_zone
            .as_ref()
            .map_or(Ok(instant), |zone| zone.wall(instant))
            .map_err(|e| Failure::from(e).at(row))?;
        let changed = shift
            .map_or_else(
                || {
                    date_transform::transform(wall, &options.kind, increment.as_ref(), |index| {
                        values[index].borrow().get(row)
                    })
                },
                |delta| date_transform::shift_wall(wall, delta),
            )
            .map_err(|error| match error {
                crate::date_transform::Error::Value(message) => Failure::new(Kind::Value, message),
                crate::date_transform::Error::Capacity(message) => {
                    Failure::new(Kind::Capacity, message)
                }
            })
            .map_err(|e| e.at(row))?;
        let unchanged = changed == wall && same;
        let known = unchanged || policy.is_none();
        let value = if unchanged {
            instant
        } else if policy.is_some() {
            changed
        } else {
            match output {
                None => changed,
                Some(zone) => {
                    if let Some(offset) = zone.fixed_seconds() {
                        changed - i128::from(offset) * 1_000_000_000
                    } else {
                        automatic(changed, instant, wall, zone).map_err(|e| e.at(row))?
                    }
                }
            }
        };
        Ok(Some((value, known)))
    };
    if policy.is_none() {
        let mut output_ticks =
            PrimitiveChunkedBuilder::<Int64Type>::new(source.name().clone(), source.len());
        let mut first_output_error = None;
        super::input::visit_nanos(source, |row, instant| {
            let Some((value, _)) = transform_row(row, instant)? else {
                output_ticks.append_null();
                return Ok(());
            };
            // Constant quanta let the exact checked encoder specialize each
            // native unit. Nanoseconds need only the signed64 capacity check.
            let tick = match unit {
                crate::epoch::Unit::Nanosecond => {
                    i64::try_from(value).map_err(|_| crate::precision::TickError::Capacity)
                }
                crate::epoch::Unit::Microsecond => crate::precision::epoch_tick(value, 1000, false),
                crate::epoch::Unit::Millisecond => {
                    crate::precision::epoch_tick(value, 1_000_000, false)
                }
                crate::epoch::Unit::Second => {
                    crate::precision::epoch_tick(value, 1_000_000_000, false)
                }
            };
            match tick {
                Ok(tick) => output_ticks.append_value(tick),
                Err(error) => {
                    if first_output_error.is_none() {
                        first_output_error = Some((row, error));
                    }
                    output_ticks.append_null();
                }
            }
            Ok(())
        })?;
        // Every source transform still runs before a selected-unit failure.
        // A later calendar/zone error therefore retains its original priority.
        if let Some((row, error)) = first_output_error {
            return Err(super::finish::tick_error(error, row));
        }
        return Ok(output_ticks
            .finish()
            .into_datetime(
                super::input::resolution(unit),
                TimeZone::opt_try_new(output.map(Zone::key))
                    .map_err(|error| Failure::new(Kind::Value, error.to_string()))?,
            )
            .into_series());
    }
    let mut rows = Rows::new(unit);
    rows.reserve(source.len())?;
    super::input::visit_nanos(source, |row, instant| {
        match transform_row(row, instant)? {
            Some((value, known)) => rows.push(value, 0, known, unit),
            None => rows.missing(),
        }
        Ok(())
    })?;
    rows.finish(
        source.name().clone(),
        Some(unit),
        output,
        policy.unwrap_or(&Policies::strict()),
        false,
    )
}
#[polars_expr(output_type_func_with_kwargs=output_field)]
fn pldt_transform(inputs: &[Series], kwargs: Options) -> PolarsResult<Series> {
    let arity = kwargs.scalars.len();
    polars_ensure!(kwargs.version==1&&(inputs.len()==arity+1||inputs.len()==arity+2),InvalidOperation:"invalid transform inputs");
    let target = kwargs
        .target
        .clone()
        .map(Zone::from_data)
        .transpose()
        .map_err(|message| polars_err!(ComputeError:"{}: {}",kwargs.entry,message))?;
    let policy = if let Some(mask) = inputs.get(arity + 1) {
        Some(
            kwargs
                .policy
                .as_ref()
                .ok_or_else(|| polars_err!(InvalidOperation:"unexpected ambiguous mask"))?
                .with_expression_mask(mask, kwargs.mask_scalar)
                .map_err(|e| polars_err!(ComputeError:"{}: {}",kwargs.entry,e))?,
        )
    } else {
        kwargs.policy.clone()
    };
    transform(
        &inputs[0],
        &kwargs,
        target.as_ref(),
        policy.as_ref(),
        || {
            let roles = roles(&kwargs.kind)?;
            if arity != roles.len() {
                return Err(Failure::new(Kind::Runtime, "invalid field preparation"));
            }
            inputs[1..=arity]
                .iter()
                .zip(&kwargs.scalars)
                .zip(roles.iter().copied())
                .map(|((source, scalar), role)| values(source, *scalar, role))
                .collect()
        },
    )
    .map_err(|e| e.polars(&kwargs.entry))
}
#[pyfunction]
#[pyo3(signature=(source,components,target,kind,entry,tz,replace_zone,policy))]
#[expect(
    clippy::too_many_arguments,
    reason = "One prepared native transform with independent source, roles, target and explicit policy"
)]
fn _pldt_transform<'py>(
    source: PySeries,
    components: Vec<Py<PreparedField>>,
    target: &Bound<'py, PyAny>,
    kind: String,
    entry: String,
    tz: Option<PyRef<'_, Context>>,
    replace_zone: bool,
    policy: Option<PyRef<'_, PolicyContext>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = target.py();
    let zone = tz.map(|v| v.value.clone());
    let policy = policy.map(|v| v.value.clone());
    let options = Options {
        version: 1,
        kind,
        entry,
        scalars: Vec::new(),
        target: None,
        replace_zone,
        policy: None,
        mask_scalar: false,
    };
    let result = py
        .detach(|| {
            transform(&source.0, &options, zone.as_ref(), policy.as_ref(), || {
                let roles = roles(&options.kind)?;
                if components.len() != roles.len()
                    || components
                        .iter()
                        .zip(roles)
                        .any(|(field, role)| field.get().role != *role)
                {
                    return Err(Failure::new(Kind::Runtime, "invalid field preparation"));
                }
                Ok(components.iter().map(|field| &field.get().values).collect())
            })
        })
        .map_err(|e| e.python(py, &options.entry))?;
    super::export(py, &result, target)
}

fn export_field<'py>(
    py: Python<'py>,
    name: PlSmallStr,
    column: Column<Option<i64>>,
    role: Role,
    eager: bool,
) -> PyResult<Bound<'py, PyAny>> {
    if eager {
        return Bound::new(
            py,
            PreparedField {
                values: column,
                role,
            },
        )
        .map(Bound::into_any);
    }
    let series = match column {
        Column::Scalar(value) => Series::new(name, [value]),
        Column::Values(values) => Series::new(name, values),
    };
    PySeries(series).into_pyobject(py).map(Bound::into_any)
}

#[pyfunction]
#[pyo3(signature=(source,role,entry,parameter,eager=false))]
fn _pldt_component_column<'py>(
    py: Python<'py>,
    source: PySeries,
    role: (bool, u8, Option<i64>, Option<i64>),
    entry: &str,
    parameter: &str,
    eager: bool,
) -> PyResult<Bound<'py, PyAny>> {
    let (optional, names, low, high) = role;
    let role = Role {
        optional,
        names,
        low,
        high,
    };
    let column = values(&source.0, false, role)
        .map_err(|e| crate::error_context::location(py, e.python(py, entry), entry, parameter))?;
    export_field(py, source.0.name().clone(), column, role, eager)
}
#[pyfunction]
#[pyo3(signature=(data,column,role,entry,parameter,eager=false))]
fn _pldt_component_objects<'py>(
    data: &Bound<'py, PyAny>,
    column: bool,
    role: (bool, u8, Option<i64>, Option<i64>),
    entry: &str,
    parameter: &str,
    eager: bool,
) -> PyResult<(Bound<'py, PyAny>, bool)> {
    let py = data.py();
    let (optional, names, low, high) = role;
    let role = Role {
        optional,
        names,
        low,
        high,
    };
    let convert = |value: &Bound<'_, PyAny>| -> PyResult<Option<i64>> {
        let result = if optional && value.is_none() {
            None
        } else if names != 0 && value.is_instance_of::<PyString>() {
            Some(
                role.name(value.cast::<PyString>()?.to_str()?)
                    .map_err(|e| e.python(py, entry))?,
            )
        } else {
            Some(crate::numeric::index_i64(value)?)
        };
        role.value(result).map_err(|e| e.python(py, entry))
    };
    let scalar = !column
        && (data.is_none()
            || unsafe { pyo3::ffi::PyIndex_Check(data.as_ptr()) != 0 }
            || crate::numeric::supported_float(data)
            || data.is_instance_of::<PyString>()
            || data.is_instance_of::<PyBytes>()
            || data.is_instance_of::<PyByteArray>());
    let prepared = if scalar {
        Column::Scalar(
            convert(data)
                .map_err(|e| crate::error_context::argument(py, e, entry, parameter, data))?,
        )
    } else {
        let mut values = Vec::new();
        for (row, value) in data
            .try_iter()
            .map_err(crate::error_context::external)?
            .enumerate()
        {
            let value = value.map_err(crate::error_context::external).map_err(|e| {
                crate::error_context::item(py, e, entry, parameter, row, None, true)
            })?;
            values.push(convert(&value).map_err(|e| {
                crate::error_context::item(py, e, entry, parameter, row, Some(&value), false)
            })?);
        }
        Column::Values(values)
    };
    Ok((
        export_field(py, parameter.into(), prepared, role, eager)?,
        scalar,
    ))
}
pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_class::<PreparedField>()?;
    module.add_function(wrap_pyfunction!(_pldt_transform, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_component_column, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_component_objects, module)?)
}
