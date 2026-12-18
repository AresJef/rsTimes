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
        use crate::opcodes as op;
        let kind = match code {
            op::QUERY_IS_YEAR | op::QUERY_LEAP_BETWEEN => "is_year",
            op::QUERY_IS_QUARTER => "is_quarter",
            op::QUERY_IS_MONTH => "is_month",
            op::QUERY_IS_WEEKDAY => "is_weekday",
            op::QUERY_IS_DAY => "is_day",
            _ => return Err(crate::error_context::runtime("unexpected query field")),
        };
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
pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(_pldt_query, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_query_clock, module)?)
}
