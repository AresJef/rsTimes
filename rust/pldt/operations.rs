//! Prepared field roles and native local-calendar column transforms.
use super::finish::PythonFailure;
use super::finish::{Failure, Kind};
use super::zones::{Context, PolicyContext};
use crate::batch_shape::Column;
use polars::prelude::*;
use pyo3::prelude::*;
use pyo3::types::{PyByteArray, PyBytes, PyString};
use pyo3_polars::PySeries;
use rstimes_polars::operations::*;

/// Eager preparation owns the same checked values that the native call reads.
#[pyclass(frozen, skip_from_py_object, name = "_PldtField")]
struct PreparedField {
    values: Column<Option<i64>>,
    role: Role,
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
    let components = components
        .iter()
        .map(|field| field.get())
        .collect::<Vec<_>>();
    let result = py
        .detach(|| {
            transform(&source.0, &options, zone.as_ref(), policy.as_ref(), || {
                let roles = roles(&options.kind)?;
                if components.len() != roles.len()
                    || components
                        .iter()
                        .zip(roles)
                        .any(|(field, role)| field.role != *role)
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
    let role = Role::new(optional, names, low, high);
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
    let role = Role::new(optional, names, low, high);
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
