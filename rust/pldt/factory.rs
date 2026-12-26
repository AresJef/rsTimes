//! Native current-time and numerical factories; one final date column only.
use super::finish::PythonFailure;
use super::input::selected;
use super::zones::{Context, PolicyContext, prepare_host_zone};
use crate::numeric_epoch::Quantity;
use crate::temporal_zone::Zone;
use pyo3::prelude::*;
use pyo3_polars::PySeries;
use rstimes_polars::factory::*;
use std::time::SystemTime;

fn operation(value: &str) -> PyResult<Operation> {
    match value {
        "seconds" => Ok(Operation::Seconds),
        "micros" => Ok(Operation::Micros),
        "timestamp" => Ok(Operation::Timestamp),
        "local_timestamp" => Ok(Operation::LocalTimestamp),
        "utc_timestamp" => Ok(Operation::UtcTimestamp),
        _ => Err(crate::error_context::runtime("unknown numerical factory")),
    }
}
#[pyfunction]
#[pyo3(signature=(target,count,unit,name,zone,naive))]
fn _pldt_now<'py>(
    target: &Bound<'py, PyAny>,
    count: usize,
    unit: &str,
    #[pyo3(from_py_with = super::input::column_name)] name: &str,
    zone: Option<PyRef<'_, Context>>,
    naive: bool,
) -> PyResult<Bound<'py, PyAny>> {
    let py = target.py();
    let unit =
        selected(Some(unit))?.ok_or_else(|| crate::error_context::runtime("clock unit missing"))?;
    let value = current(
        count,
        unit,
        name.into(),
        zone.as_ref().map(|zone| &zone.value),
        naive,
        || crate::clock::system_nanos(SystemTime::now()),
    )
    .map_err(|error| error.python(py, "Pldt.now"))?;
    super::export(py, &value, target)
}

fn actual_number(value: &Bound<'_, PyAny>, quantity: Quantity) -> PyResult<Option<i128>> {
    if crate::date_input::missing(value) {
        return Ok(None);
    }
    if let Some((ticks, code, _)) = crate::numpy_scalar::datetime_ticks(value)? {
        crate::date_input::scalar_unit(code)?;
        if ticks == i64::MIN {
            return Ok(None);
        }
        return Err(crate::error_context::type_error(
            "datetime64 is a date, not a numeric epoch quantity; use fromdatetime64",
        ));
    }
    // SAFETY: only the real date ancestry of this live bound value is inspected.
    if unsafe { pyo3::ffi::PyDate_Check(value.as_ptr()) != 0 }
        || crate::numpy_scalar::duration_ticks(value)?.is_some()
    {
        return Err(crate::error_context::type_error(
            "date/datetime/timedelta values are not numeric epoch quantities",
        ));
    }
    crate::numeric_epoch::read(value, quantity)
}
fn local_zone<'py>(
    py: Python<'py>,
    needed: bool,
    local: Option<&Bound<'py, PyAny>>,
) -> PyResult<Option<Zone>> {
    if !needed {
        return Ok(None);
    }
    let resolver =
        local.ok_or_else(|| crate::error_context::runtime("local timestamp resolver missing"))?;
    let value = resolver.call0()?;
    prepare_host_zone(&value).map(Some).map_err(|error| {
        crate::error_context::location(py, error, "Pldt.fromtimestamp", "local timezone")
    })
}
#[pyfunction]
#[pyo3(signature=(source,target,kind,unit,tz,policy,local=None))]
fn _pldt_number_column<'py>(
    source: PySeries,
    target: &Bound<'py, PyAny>,
    kind: &str,
    unit: Option<&str>,
    tz: Option<PyRef<'_, Context>>,
    policy: PyRef<'_, PolicyContext>,
    local: Option<&Bound<'py, PyAny>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = target.py();
    let operation = operation(kind)?;
    let requested = selected(unit)?;
    let source = source.0;
    let values = py
        .detach(|| native_values(&source, operation))
        .map_err(|error| error.python(py, operation.entry()))?;
    let local = local_zone(
        py,
        matches!(operation, Operation::LocalTimestamp) && values.nanos.iter().any(Option::is_some),
        local,
    )?;
    let zone = tz.as_ref().map(|zone| &zone.value);
    let policy = &policy.value;
    let result = py
        .detach(|| {
            finish(
                values,
                source.name().clone(),
                operation,
                requested,
                zone,
                local.as_ref(),
                policy,
            )
        })
        .map_err(|error| error.python(py, operation.entry()))?;
    super::export(py, &result, target)
}
#[pyfunction]
#[expect(
    clippy::too_many_arguments,
    reason = "One actual numeric scalar/collection protocol boundary"
)]
#[pyo3(signature=(data,target,kind,unit,tz,policy,size=None,name="",local=None,column=false,float_column=false))]
fn _pldt_number_objects<'py>(
    py: Python<'py>,
    data: &Bound<'py, PyAny>,
    target: &Bound<'py, PyAny>,
    kind: &str,
    unit: Option<&str>,
    tz: Option<PyRef<'_, Context>>,
    policy: PyRef<'_, PolicyContext>,
    size: Option<usize>,
    #[pyo3(from_py_with = super::input::column_name)] name: &str,
    local: Option<&Bound<'py, PyAny>>,
    column: bool,
    float_column: bool,
) -> PyResult<Bound<'py, PyAny>> {
    let operation = operation(kind)?;
    let requested = selected(unit)?;
    let mut values = Vec::new();
    let mut prepared_local = None;
    let mut repeat = None;
    if !column && crate::numeric_epoch::scalar(data)? {
        let count = size.ok_or_else(|| {
            crate::error_context::value_error("a scalar numeric factory input requires size")
        })?;
        let value = actual_number(data, quantity(operation)).map_err(|error| {
            crate::error_context::argument(py, error, operation.entry(), "data", data)
        })?;
        prepared_local = local_zone(
            py,
            matches!(operation, Operation::LocalTimestamp) && count != 0 && value.is_some(),
            local,
        )?;
        count
            .checked_mul(32)
            .filter(|size| *size <= isize::MAX as usize)
            .ok_or_else(|| {
                crate::error_context::overflow("size exceeds the native date allocation range")
            })?;
        if count > 1 && policy.value.is_scalar() {
            repeat = Some(count);
            values.push(value);
        } else {
            policy.value.check_len(count).map_err(|error| {
                super::finish::Failure::from(error).python(py, operation.entry())
            })?;
            values.try_reserve_exact(count).map_err(|_| {
                pyo3::exceptions::PyMemoryError::new_err("cannot reserve numeric factory dates")
            })?;
            values.resize(count, value);
        }
    } else {
        if !column && !crate::temporal_operand::has_row_protocol(data) {
            return Err(crate::error_context::argument(
                py,
                crate::error_context::type_error("expected a numeric epoch quantity or collection"),
                operation.entry(),
                "data",
                data,
            ));
        }
        if size.is_some() {
            return Err(crate::error_context::value_error(
                "omit size for a collection input",
            ));
        }
        for (row, value) in data
            .try_iter()
            .map_err(crate::error_context::external)?
            .enumerate()
        {
            let value = value
                .map_err(crate::error_context::external)
                .map_err(|error| {
                    crate::error_context::item(
                        py,
                        error,
                        operation.entry(),
                        "data",
                        row,
                        None,
                        true,
                    )
                })?;
            let nanos = if float_column && matches!(operation, Operation::Micros) {
                crate::date_input::floating_missing(&value)
            } else {
                actual_number(&value, quantity(operation))
            }
            .map_err(|error| {
                crate::error_context::item(
                    py,
                    error,
                    operation.entry(),
                    "data",
                    row,
                    Some(&value),
                    false,
                )
            })?;
            if matches!(operation, Operation::LocalTimestamp)
                && nanos.is_some()
                && prepared_local.is_none()
            {
                prepared_local = local_zone(py, true, local)?;
            }
            super::finish::reserve_item(&mut values)?;
            values.push(nanos);
        }
    }
    let result = finish(
        Values {
            nanos: values,
            repeat,
        },
        name.into(),
        operation,
        requested,
        tz.as_ref().map(|zone| &zone.value),
        prepared_local.as_ref(),
        &policy.value,
    )
    .map_err(|error| error.python(py, operation.entry()))?;
    super::export(py, &result, target)
}
pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(_pldt_now, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_number_column, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_number_objects, module)?)
}

fn quantity(operation: Operation) -> Quantity {
    if matches!(operation, Operation::Micros) {
        Quantity::Microseconds
    } else {
        Quantity::Seconds
    }
}
