//! Prepared field roles and native local-calendar column transforms.
use super::finish::PythonFailure;
use super::finish::{Failure, Kind};
use super::zones::{Context, PolicyContext};
use crate::batch_shape::Column;
use polars::prelude::*;
use pyo3::prelude::*;
use pyo3::types::PyString;
use pyo3_polars::PySeries;
use rstimes_polars::operations::*;

/// Eager preparation owns the same checked values that the native call reads.
#[pyclass(frozen, skip_from_py_object, name = "_PldtField")]
pub(super) struct PreparedField {
    pub(super) values: Column<Option<i64>>,
    pub(super) role: Role,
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
    let zone = tz.as_ref().map(|v| &v.value);
    let policy = policy.as_ref().map(|v| &v.value);
    let options = Options {
        version: rstimes_polars::wire::VERSION,
        kind,
        entry,
        scalars: Vec::new(),
        target: None,
        replace_zone,
        policy: None,
        mask_scalar: false,
        layout: None,
    };
    let components = components
        .iter()
        .map(|field| field.get())
        .collect::<Vec<_>>();
    let result = py
        .detach(|| {
            transform(&source.0, &options, zone, policy, || {
                let roles = roles(&options.kind)?;
                if components.len() != roles.len()
                    || components.iter().zip(roles).any(|(field, role)| {
                        field.role.optional != role.optional
                            || field.role.selector != role.selector
                            || field.role.bounds != role.bounds
                    })
                {
                    return Err(Failure::new(Kind::Runtime, "invalid field preparation"));
                }
                Ok(components.iter().map(|field| &field.values).collect())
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
        Column::Scalar(value) => return Ok(value.into_pyobject(py)?.into_any()),
        Column::Values(values) => Series::new(name, values),
    };
    PySeries(series).into_pyobject(py).map(Bound::into_any)
}

fn field_role(py: Python<'_>, kind: &str, index: usize, entry: &str) -> PyResult<Role> {
    roles(kind)
        .and_then(|roles| {
            roles
                .get(index)
                .copied()
                .ok_or_else(|| Failure::new(Kind::Runtime, "invalid calendar component field"))
        })
        .map_err(|error| error.python(py, entry))
}

#[pyfunction]
#[pyo3(signature=(source,kind,field,entry,eager=false))]
fn _pldt_component_column<'py>(
    py: Python<'py>,
    source: PySeries,
    kind: &str,
    field: usize,
    entry: &str,
    eager: bool,
) -> PyResult<Bound<'py, PyAny>> {
    let role = field_role(py, kind, field, entry)?;
    let parameter = role.parameter;
    let column = values(&source.0, false, role)
        .map_err(|e| crate::error_context::location(py, e.python(py, entry), entry, parameter))?;
    export_field(py, source.0.name().clone(), column, role, eager)
}
#[pyfunction]
#[pyo3(signature=(data,column,kind,field,entry,eager=false))]
fn _pldt_component_objects<'py>(
    data: &Bound<'py, PyAny>,
    column: bool,
    kind: &str,
    field: usize,
    entry: &str,
    eager: bool,
) -> PyResult<(Bound<'py, PyAny>, bool)> {
    let py = data.py();
    let role = field_role(py, kind, field, entry)?;
    let parameter = role.parameter;
    let convert = |value: &Bound<'_, PyAny>| -> PyResult<Option<i64>> {
        let result = if role.optional && value.is_none() {
            None
        } else if role.selector != Selector::Numeric && value.is_instance_of::<PyString>() {
            Some(i64::from(crate::date_input::lookup_selector_py(
                value.cast::<PyString>()?,
                role.selector == Selector::Weekday,
            )?))
        } else {
            Some(crate::numeric::index_i64(value)?)
        };
        validate_value(role, result).map_err(|e| e.python(py, entry))
    };
    let scalar = crate::date_input::InputRole::Component.scalar(data, column)?;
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

/// Keep large prepared columns in their existing owner. Exact integer and
/// omitted fields require neither a Python field object nor a callback.
pub(super) enum FieldInput {
    Literal(Column<Option<i64>>),
    Prepared(Py<PreparedField>),
}

impl FieldInput {
    pub(super) fn values(&self) -> &Column<Option<i64>> {
        match self {
            Self::Literal(column) => column,
            Self::Prepared(field) => &field.get().values,
        }
    }
}

pub(super) fn component(
    value: &Bound<'_, PyAny>,
    role: Role,
    kind: &str,
    index: usize,
    entry: &str,
    prepare: &Bound<'_, PyAny>,
) -> PyResult<FieldInput> {
    let py = value.py();
    if value.is_none() && role.optional {
        return Ok(FieldInput::Literal(Column::Scalar(None)));
    }
    if value.is_exact_instance_of::<pyo3::types::PyInt>() {
        let checked = crate::numeric::index_i64(value)
            .and_then(|number| validate_value(role, Some(number)).map_err(|e| e.python(py, entry)))
            .map_err(|e| crate::error_context::argument(py, e, entry, role.parameter, value))?;
        return Ok(FieldInput::Literal(Column::Scalar(checked)));
    }
    let field = prepare
        .call1((
            value,
            entry,
            kind,
            index,
            role.parameter,
            role.selector != Selector::Numeric,
        ))?
        .extract::<Py<PreparedField>>()?;
    if field.get().role != role {
        return Err(crate::error_context::runtime("invalid field preparation"));
    }
    Ok(FieldInput::Prepared(field))
}

#[pyfunction]
fn _pldt_transform_eager<'py>(
    source: &Bound<'py, PyAny>,
    kind: String,
    entry: String,
    components: &Bound<'_, pyo3::types::PyTuple>,
    prepare: &Bound<'_, PyAny>,
    options: &Bound<'_, PyAny>,
    arguments: &Bound<'_, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = source.py();
    let snapshot = super::carrier::Snapshot::capture(source)?;
    let (tz, replace_zone, policy): (Option<Py<Context>>, bool, Option<Py<PolicyContext>>) =
        if kind == "replace" {
            options.call1((arguments,))?.extract()?
        } else {
            (None, false, None)
        };
    let roles = roles(&kind).map_err(|e| e.python(py, &entry))?;
    let mut fields = Vec::with_capacity(roles.len());
    for (index, (value, role)) in components.iter().zip(roles).enumerate() {
        fields.push(component(&value, *role, &kind, index, &entry, prepare)?);
    }
    // Match zip(strict=True) only after consuming the common prefix. A
    // preceding field callback or failure must still win over a shape error.
    if components.len() != roles.len() {
        let message = if components.len() > roles.len() {
            "zip() argument 2 is shorter than argument 1"
        } else {
            "zip() argument 2 is longer than argument 1"
        };
        return Err(pyo3::exceptions::PyValueError::new_err(message));
    }
    let input = snapshot.read_checked(
        "requires a Datetime source; use parse/fromdate first for field replacement",
    )?;
    let options = Options {
        version: rstimes_polars::wire::VERSION,
        kind,
        entry,
        scalars: Vec::new(),
        target: None,
        replace_zone,
        policy: None,
        mask_scalar: false,
        layout: None,
    };
    let zone = tz.as_ref().map(|context| &context.get().value);
    let policy = policy.as_ref().map(|context| &context.get().value);
    let result = py
        .detach(|| {
            transform(&input.0, &options, zone, policy, || {
                Ok(fields.iter().map(FieldInput::values).collect())
            })
        })
        .map_err(|e| e.python(py, &options.entry))?;
    super::carrier::date_result(source, &result)
}

pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(_pldt_transform_eager, module)?)?;
    module.add_class::<PreparedField>()?;
    module.add_function(wrap_pyfunction!(_pldt_transform, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_component_column, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_component_objects, module)?)
}
