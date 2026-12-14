//! Direct calendar/condition results and typed tables, without date objects.
use super::finish::PythonFailure;
use pyo3::prelude::*;
use pyo3_polars::PySeries;
use rstimes_polars::queries::*;

// Both eager adapters count logical source rows across all Arrow chunks.
pub(super) const DETACH_ROWS: usize = 16_384;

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
    target: Option<PySeries>,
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
    let mut inputs = vec![source.0];
    if let Some(target) = target {
        inputs.push(target.0);
    }
    let run = || execute(&inputs, &options);
    if inputs[0].len() >= DETACH_ROWS {
        py.detach(run)
    } else {
        run()
    }
    .map(PySeries)
    .map_err(|e| e.python(py, &options.entry))
}
pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(_pldt_query, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_query_clock, module)?)
}
