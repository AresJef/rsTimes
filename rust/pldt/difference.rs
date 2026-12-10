//! Boundary difference reads exact target coordinates and emits one Int64 column.
use super::finish::PythonFailure;
use crate::epoch::{Options as ReadOptions, Unit};
use polars::prelude::*;
use pyo3::prelude::*;
use pyo3::types::{PyByteArray, PyBytes, PyString};
use pyo3_polars::PySeries;
use rstimes_polars::difference::*;
#[pyfunction]
#[pyo3(signature=(value,column,count=None))]
fn _pldt_diff_objects(
    value: &Bound<'_, PyAny>,
    column: bool,
    count: Option<usize>,
) -> PyResult<(PySeries, bool)> {
    let py = value.py();
    let scalar = !column
        && (crate::date_input::missing(value)
            || value.is_instance_of::<PyString>()
            || value.is_instance_of::<pyo3::types::PyDate>()
            || crate::numeric::is_bool(value)
            || crate::numeric::supported_float(value)
            || unsafe { pyo3::ffi::PyIndex_Check(value.as_ptr()) != 0 }
            || crate::numpy_scalar::datetime_ticks(value)?.is_some());
    if value.is_instance_of::<PyBytes>() || value.is_instance_of::<PyByteArray>() {
        return Err(crate::error_context::type_error(
            "byte strings are not date targets",
        ));
    }
    let options = ReadOptions {
        default: None,
        yearfirst: None,
        dayfirst: None,
        ignoretz: false,
        isoformat: true,
        strict: false,
        iso_only: false,
        cfg: None,
        input_unit: Unit::Second,
    };
    let mut builder = BinaryChunkedBuilder::new("".into(), if scalar { 1 } else { 0 });
    let mut read = |item: &Bound<'_, PyAny>, row: usize| -> PyResult<()> {
        let value = crate::temporal_target::read(item, &options).map_err(|e| {
            crate::error_context::item(py, e, ENTRY, "dtobj", row, Some(item), false)
        })?;
        if let Some(value) = value {
            builder.append_value(rstimes_polars::wire::pack_date(value.nanos, value.aware));
        } else {
            builder.append_null();
        }
        Ok(())
    };
    if scalar {
        read(value, 0)?;
    } else {
        let mut seen = 0;
        for (row, item) in value
            .try_iter()
            .map_err(crate::error_context::external)?
            .enumerate()
        {
            if count.is_some_and(|count| row >= count) {
                return Err(crate::error_context::value_error(
                    "target length must equal source length",
                ));
            }
            let item = item.map_err(crate::error_context::external)?;
            read(&item, row)?;
            seen = row + 1;
        }
        if count.is_some_and(|count| count != seen) {
            return Err(crate::error_context::value_error(
                "target length must equal source length",
            ));
        }
    }
    Ok((PySeries(builder.finish().into_series()), scalar))
}
#[pyfunction]
#[expect(
    clippy::too_many_arguments,
    reason = "One prepared native diff boundary with explicit scalar/unit/domain roles"
)]
#[pyo3(signature=(source,target,unit,absolute,inclusive,scalar,storage,numpy,aware))]
fn _pldt_diff(
    py: Python<'_>,
    source: PySeries,
    target: PySeries,
    unit: String,
    absolute: bool,
    inclusive: String,
    scalar: bool,
    storage: u8,
    numpy: Option<(i32, i32)>,
    aware: bool,
) -> PyResult<PySeries> {
    let options = Options {
        version: 1,
        unit,
        absolute,
        inclusive,
        scalar,
        storage,
        numpy,
        aware,
    };
    let inputs = [source.0, target.0];
    py.detach(|| execute(&inputs, &options, crate::parser::text::UNICODE))
        .map(PySeries)
        .map_err(|e| e.python(py, ENTRY))
}
pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(_pldt_diff, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_diff_objects, module)?)
}
