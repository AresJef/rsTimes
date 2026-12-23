//! Direct calendar/condition results and typed tables, without date objects.
use super::finish::PythonFailure;
use pyo3::prelude::*;
use pyo3_polars::PySeries;
use rstimes_polars::queries::*;
#[pyfunction]
fn _pldt_query_clock() -> (i64, i64) {
    let value = crate::clock::system_nanos(std::time::SystemTime::now());
    ((value >> 64) as i64, value as i64)
}
#[pyfunction]
#[pyo3(signature=(source,code,entry,target=None,scalar=false,reference=None))]
fn _pldt_query(
    py: Python<'_>,
    source: PySeries,
    code: u8,
    entry: String,
    target: Option<PyRef<'_, super::operations::PreparedField>>,
    scalar: bool,
    reference: Option<(i64, i64)>,
) -> PyResult<PySeries> {
    let options = Options {
        version: rstimes_polars::wire::VERSION,
        code,
        scalar,
        reference,
        entry,
    };
    if let Some(field) = &target {
        let kind = query_kind(code)?;
        if crate::date_transform::roles(kind) != Some(&[field.role][..])
            || field.values.len().is_none() != scalar
        {
            return Err(crate::error_context::runtime(
                "invalid query field preparation",
            ));
        }
    }
    let target = target.as_ref().map(|field| &field.values);
    py.detach(|| prepared(&source.0, target, &options))
        .map(PySeries)
        .map_err(|e| e.python(py, &options.entry))
}

fn query_kind(code: u8) -> PyResult<&'static str> {
    use crate::opcodes as op;
    let kind = match code {
        op::QUERY_IS_YEAR | op::QUERY_LEAP_BETWEEN => "is_year",
        op::QUERY_IS_QUARTER => "is_quarter",
        op::QUERY_IS_MONTH => "is_month",
        op::QUERY_IS_WEEKDAY => "is_weekday",
        op::QUERY_IS_DAY => "is_day",
        _ => return Err(crate::error_context::runtime("unexpected query field")),
    };
    Ok(kind)
}

#[pyfunction]
fn _pldt_query_eager<'py>(
    source: &Bound<'py, PyAny>,
    code: u8,
    entry: String,
    value: &Bound<'_, PyAny>,
    prepare: &Bound<'_, PyAny>,
    clock: &Bound<'_, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    use crate::opcodes as op;
    let py = source.py();
    let snapshot = super::carrier::Snapshot::capture(source)?;
    let field = if matches!(
        code,
        op::QUERY_IS_YEAR
            | op::QUERY_LEAP_BETWEEN
            | op::QUERY_IS_QUARTER
            | op::QUERY_IS_MONTH
            | op::QUERY_IS_WEEKDAY
            | op::QUERY_IS_DAY
    ) {
        let kind = query_kind(code)?;
        let Some(&[role]) = crate::date_transform::roles(kind) else {
            return Err(crate::error_context::runtime("invalid query role"));
        };
        Some(super::operations::component(
            value, role, kind, 0, &entry, prepare,
        )?)
    } else {
        None
    };
    let target = field.as_ref().map(super::operations::FieldInput::values);
    let reference =
        if matches!(code, op::QUERY_IS_PAST | op::QUERY_IS_FUTURE) && snapshot.has_values()? {
            Some(clock.call0()?.extract()?)
        } else {
            None
        };
    let input = snapshot.read()?;
    let options = Options {
        version: rstimes_polars::wire::VERSION,
        code,
        entry,
        reference,
        scalar: target.is_some_and(|column| column.len().is_none()),
    };
    let result = py
        .detach(|| prepared(&input.0, target, &options))
        .map_err(|e| e.python(py, &options.entry))?;
    let output = super::carrier::plain_result(py, PySeries(result))?;
    if matches!(code, op::QUERY_TIMEDF | op::QUERY_UTC_TIMEDF) {
        output.getattr("struct")?.call_method0("unnest")
    } else {
        Ok(output)
    }
}

pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(_pldt_query_eager, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_query, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_query_clock, module)?)
}
