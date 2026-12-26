//! Once-read integer components shared by column factories and operations.
use crate::date_transform::{Role, Selector, roles};
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyInt, PyList, PyString, PyTuple};

pub(super) use crate::batch_shape::Column;

#[pyclass(frozen, name = "_PddtIntegers")]
pub(super) struct Integers(pub Column<Option<i64>>);

pub(super) fn date_missing(value: &Bound<'_, PyAny>) -> PyResult<bool> {
    crate::date_input::date_missing(value)
}

fn integer(value: &Bound<'_, PyAny>) -> PyResult<Option<i64>> {
    if date_missing(value)? {
        Ok(None)
    } else {
        crate::numeric::index_i64(value).map(Some)
    }
}

#[pyfunction]
#[pyo3(signature=(data,column,entry,parameter,buffer=None,kind=None,mask=None))]
fn _pddt_integers(
    data: &Bound<'_, PyAny>,
    column: bool,
    entry: &str,
    parameter: &str,
    buffer: Option<super::InputBytes<'_>>,
    kind: Option<&str>,
    mask: Option<&[u8]>,
) -> PyResult<Integers> {
    let py = data.py();
    if let Some(bytes) = buffer {
        let bytes = bytes.as_slice()?;
        if bytes.len() % 8 != 0 || mask.is_some_and(|m| m.len() != bytes.len() / 8) {
            return Err(crate::error_context::runtime(
                "invalid integer column metadata",
            ));
        }
        let kind = kind.unwrap_or("");
        if !matches!(kind, "i" | "u" | "f") {
            return Err(crate::error_context::runtime("invalid integer storage"));
        }
        let mut values = super::common::vector(bytes.len() / 8)?;
        for (i, bytes) in bytes.as_chunks::<8>().0.iter().enumerate() {
            if mask.is_some_and(|m| m[i] != 0) {
                values.push(None);
                continue;
            }
            let raw: [u8; 8] = *bytes;
            let result = match kind {
                "i" => Some(i64::from_ne_bytes(raw)),
                "u" => Some(i64::try_from(u64::from_ne_bytes(raw)).map_err(|_| {
                    crate::error_context::location(
                        py,
                        crate::error_context::overflow("integer component exceeds signed64"),
                        entry,
                        &format!("{parameter}[{i}]"),
                    )
                })?),
                _ if f64::from_ne_bytes(raw).is_nan() => None,
                _ => {
                    return Err(crate::error_context::location(
                        py,
                        crate::error_context::type_error(
                            "requires integer index values, not floats",
                        ),
                        entry,
                        &format!("{parameter}[{i}]"),
                    ));
                }
            };
            values.push(result);
        }
        return Ok(Integers(Column::Values(values)));
    }
    let scalar = crate::date_input::InputRole::IntegerFactory
        .scalar(data, column)
        .map_err(|error| crate::error_context::argument(py, error, entry, parameter, data))?;
    if scalar || (!column && !crate::temporal_operand::has_row_protocol(data)) {
        return integer(data)
            .map(|v| Integers(Column::Scalar(v)))
            .map_err(|e| crate::error_context::argument(py, e, entry, parameter, data));
    }
    let iterator = data.try_iter().map_err(crate::error_context::external)?;
    let mut values = super::common::input_vector(data, usize::MAX)?;
    for (i, item) in iterator.enumerate() {
        let item = item
            .map_err(crate::error_context::external)
            .map_err(|e| crate::error_context::item(py, e, entry, parameter, i, None, true))?;
        super::common::reserve_next(&mut values)?;
        let number = if kind == Some("f") {
            crate::date_input::floating_missing(&item)
        } else {
            integer(&item)
        };
        values.push(number.map_err(|e| {
            crate::error_context::item(py, e, entry, parameter, i, Some(&item), false)
        })?);
    }
    Ok(Integers(Column::Values(values)))
}

pub(super) fn length(
    lengths: impl IntoIterator<Item = Option<usize>>,
    size: Option<usize>,
) -> PyResult<usize> {
    crate::batch_shape::length(lengths, size).map_err(crate::error_context::value_error)
}

pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(_date_transform_roles, module)?)?;
    module.add_function(wrap_pyfunction!(_pddt_component, module)?)?;
    module.add_function(wrap_pyfunction!(_pddt_integers, module)?)
}

#[pyfunction]
fn _date_transform_roles(kind: &str) -> PyResult<Vec<(&'static str, bool)>> {
    roles(kind)
        .map(|roles| {
            roles
                .iter()
                .map(|role| (role.parameter, role.selector != Selector::Numeric))
                .collect()
        })
        .ok_or_else(|| crate::error_context::runtime("unknown calendar transform"))
}

fn component_range(value: Option<i64>, role: Role) -> PyResult<Option<i64>> {
    if let Some((low, high)) = role.bounds
        && value.is_some_and(|n| !(low..=high).contains(&n))
    {
        return Err(crate::error_context::value_error(format!(
            "must be in the inclusive range {low} through {high}; use None only when the field may be retained",
        )));
    }
    Ok(value)
}

#[pyfunction]
#[expect(
    clippy::too_many_arguments,
    reason = "One-time native parameter preparation with role and optional typed buffer"
)]
#[pyo3(signature=(data,column,length,entry,transform,field,buffer=None,dtype=None,mask=None))]
fn _pddt_component(
    data: &Bound<'_, PyAny>,
    column: bool,
    length: usize,
    entry: &str,
    transform: &str,
    field: usize,
    buffer: Option<super::InputBytes<'_>>,
    dtype: Option<&str>,
    mask: Option<&[u8]>,
) -> PyResult<Integers> {
    let py = data.py();
    let role = *roles(transform)
        .and_then(|roles| roles.get(field))
        .ok_or_else(|| crate::error_context::runtime("invalid calendar component field"))?;
    let parameter = role.parameter;
    let convert = |value: &Bound<'_, PyAny>, row: Option<usize>| {
        let value_error = |error| match row {
            Some(i) => {
                crate::error_context::item(py, error, entry, parameter, i, Some(value), false)
            }
            None => crate::error_context::argument(py, error, entry, parameter, value),
        };
        // Only None retains an optional field. A name lookup owns its own
        // text preview; the outer argument contributes its actual position.
        let number = if role.optional && value.is_none() {
            None
        } else if role.selector != Selector::Numeric
            && let Ok(text) = value.cast::<PyString>()
        {
            let selected =
                crate::date_input::lookup_selector_py(text, role.selector == Selector::Weekday)
                    .map_err(|error| match row {
                        Some(i) => {
                            crate::error_context::item(py, error, entry, parameter, i, None, false)
                        }
                        None => crate::error_context::location(py, error, entry, parameter),
                    })?;
            Some(i64::from(selected))
        } else {
            Some(crate::numeric::index_i64(value).map_err(value_error)?)
        };
        component_range(number, role).map_err(value_error)
    };
    if let Some(bytes) = buffer {
        let bytes = bytes.as_slice()?;
        if bytes.len() % 8 != 0 || mask.is_some_and(|m| m.len() != bytes.len() / 8) {
            return Err(crate::error_context::runtime(
                "invalid component buffer metadata",
            ));
        }
        if bytes.len() / 8 != length {
            return Err(crate::error_context::location(
                py,
                crate::error_context::value_error(format!(
                    "collection length {} must equal source length {length}; a one-element collection is not a scalar",
                    bytes.len() / 8
                )),
                entry,
                parameter,
            ));
        }
        if !matches!(dtype, Some("i" | "u")) {
            return Err(crate::error_context::argument(
                py,
                crate::error_context::type_error(
                    "requires integer fields, not a floating or non-integer dtype",
                ),
                entry,
                parameter,
                data,
            ));
        }
        let mut out = super::common::vector(length)?;
        for (i, bytes) in bytes.as_chunks::<8>().0.iter().enumerate() {
            if mask.is_some_and(|m| m[i] != 0) {
                return Err(crate::error_context::location(
                    py,
                    crate::error_context::type_error(
                        "missing target parameter is not an integer; only explicit None may retain an optional field",
                    ),
                    entry,
                    &format!("{parameter}[{i}]"),
                ));
            }
            let raw: [u8; 8] = *bytes;
            let value = if dtype == Some("i") {
                i64::from_ne_bytes(raw)
            } else {
                i64::try_from(u64::from_ne_bytes(raw)).map_err(|_| {
                    crate::error_context::location(
                        py,
                        crate::error_context::overflow("integer component exceeds signed64"),
                        entry,
                        &format!("{parameter}[{i}]"),
                    )
                })?
            };
            out.push(component_range(Some(value), role).map_err(|e| {
                crate::error_context::location(py, e, entry, &format!("{parameter}[{i}]"))
            })?);
        }
        return Ok(Integers(Column::Values(out)));
    }
    let scalar = crate::date_input::InputRole::Component
        .scalar(data, column)
        .map_err(|error| crate::error_context::argument(py, error, entry, parameter, data))?;
    if scalar {
        return convert(data, None).map(|n| Integers(Column::Scalar(n)));
    }
    let iterator = data.try_iter().map_err(crate::error_context::external)?;
    let mut values = super::common::input_vector(data, length)?;
    for (i, value) in iterator.enumerate() {
        let value = value
            .map_err(crate::error_context::external)
            .map_err(|e| crate::error_context::item(py, e, entry, parameter, i, None, true))?;
        if i == length {
            return Err(crate::error_context::location(
                py,
                crate::error_context::value_error(format!(
                    "collection has more than {length} elements; targets must match source length"
                )),
                entry,
                parameter,
            ));
        }
        super::common::reserve_next(&mut values)?;
        values.push(convert(&value, Some(i))?);
    }
    if values.len() != length {
        return Err(crate::error_context::location(
            py,
            crate::error_context::value_error(format!(
                "collection length {} must equal source length {length}",
                values.len()
            )),
            entry,
            parameter,
        ));
    }
    Ok(Integers(Column::Values(values)))
}

/// Builtin fields and sequences need no Python carrier. Other inputs retain
/// host dtype, mask and protocol checks in their original exception order.
pub(super) enum Component {
    Native(Integers),
    Prepared(Py<Integers>),
}

impl Component {
    pub fn read(
        value: &Bound<'_, PyAny>,
        length: usize,
        entry: &str,
        kind: &str,
        field: usize,
        adapt: &Bound<'_, PyAny>,
    ) -> PyResult<Self> {
        let scalar = value.is_none()
            || value.is_exact_instance_of::<PyInt>()
            || value.is_exact_instance_of::<PyString>()
            || value.is_exact_instance_of::<PyBool>();
        if scalar
            || value.is_exact_instance_of::<PyList>()
            || value.is_exact_instance_of::<PyTuple>()
        {
            return _pddt_component(value, !scalar, length, entry, kind, field, None, None, None)
                .map(Self::Native);
        }
        let role = roles(kind)
            .and_then(|r| r.get(field))
            .ok_or_else(|| crate::error_context::runtime("invalid calendar component field"))?;
        let prepared = adapt.call1((value, length, entry, kind, field, role.parameter))?;
        Ok(Self::Prepared(prepared.extract()?))
    }

    pub fn values(&self) -> &Integers {
        match self {
            Self::Native(value) => value,
            Self::Prepared(value) => value.get(),
        }
    }
}
