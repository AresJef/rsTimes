//! Boundary difference reads exact target coordinates and emits one Int64 column.
use super::finish::PythonFailure;
use crate::epoch::{Options as ReadOptions, Unit};
use polars::prelude::*;
use pyo3::prelude::*;
use pyo3::types::{PyByteArray, PyBytes};
use pyo3_polars::PySeries;
use rstimes_polars::difference::*;
type Epoch = Option<(i128, bool)>;

fn run_eager(
    py: Python<'_>,
    rows: usize,
    calculate: impl FnOnce() -> Result<Series, rstimes_polars::finish::Failure> + Send,
) -> PyResult<PySeries> {
    let result = if rows >= 16_384 {
        py.detach(calculate)
    } else {
        calculate()
    };
    result
        .map(PySeries)
        .map_err(|error| error.python(py, ENTRY))
}

fn object_is_scalar(value: &Bound<'_, PyAny>, column: bool) -> PyResult<bool> {
    let scalar = crate::date_input::InputRole::DateTarget.scalar(value, column)?;
    if value.is_instance_of::<PyBytes>() || value.is_instance_of::<PyByteArray>() {
        return Err(crate::error_context::type_error(
            "byte strings are not date targets",
        ));
    }
    Ok(scalar)
}

fn read_object(item: &Bound<'_, PyAny>) -> PyResult<Epoch> {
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
    crate::temporal_target::read(item, &options)
        .map(|value| value.map(|date| (date.nanos, date.aware)))
}

fn read_object_column(
    value: &Bound<'_, PyAny>,
    count: Option<usize>,
    mut push: impl FnMut(Epoch),
) -> PyResult<()> {
    let length_error =
        || crate::error_context::value_error("target length must equal source length");
    let mut seen = 0;
    for (row, item) in value
        .try_iter()
        .map_err(crate::error_context::external)?
        .enumerate()
    {
        let item = item
            .map_err(crate::error_context::external)
            .map_err(|error| {
                crate::error_context::item(value.py(), error, ENTRY, "dtobj", row, None, true)
            })?;
        if count.is_some_and(|count| row >= count) {
            return Err(length_error());
        }
        push(read_object(&item).map_err(|error| {
            crate::error_context::item(value.py(), error, ENTRY, "dtobj", row, Some(&item), false)
        })?);
        seen = row + 1;
    }
    if count.is_some_and(|count| count != seen) {
        return Err(length_error());
    }
    Ok(())
}

#[pyfunction]
fn _pldt_diff_objects<'py>(
    value: &Bound<'py, PyAny>,
    column: bool,
) -> PyResult<(Bound<'py, PyAny>, bool)> {
    let py = value.py();
    if object_is_scalar(value, column)? {
        let packed = read_object(value)
            .map_err(|error| crate::error_context::argument(py, error, ENTRY, "dtobj", value))?
            .map(|(nanos, aware)| PyBytes::new(py, &rstimes_polars::wire::pack_date(nanos, aware)));
        return Ok((
            packed.map_or_else(|| py.None().into_bound(py), Bound::into_any),
            true,
        ));
    }
    let mut builder = BinaryChunkedBuilder::new("".into(), 0);
    read_object_column(value, None, |value| {
        if let Some((nanos, aware)) = value {
            builder.append_value(rstimes_polars::wire::pack_date(nanos, aware));
        } else {
            builder.append_null();
        }
    })?;
    let target = PySeries(builder.finish().into_series());
    Ok((target.into_pyobject(py)?.into_any(), false))
}

#[pyfunction]
fn _pldt_diff_objects_eager(
    source: PySeries,
    value: &Bound<'_, PyAny>,
    column: bool,
    unit: &str,
    absolute: bool,
    inclusive: &str,
) -> PyResult<PySeries> {
    let py = value.py();
    let source = &source.0;
    let values;
    let target =
        if object_is_scalar(value, column)? {
            EpochTargets::Scalar(read_object(value).map_err(|error| {
                crate::error_context::argument(py, error, ENTRY, "dtobj", value)
            })?)
        } else {
            let mut epochs = Vec::new();
            read_object_column(value, Some(source.len()), |value| epochs.push(value))?;
            values = epochs;
            EpochTargets::Slice(&values)
        };
    run_eager(py, source.len(), || {
        execute_epochs(source, target, unit, absolute, inclusive)
    })
}

#[pyfunction]
fn _pldt_diff_numpy(
    source: PySeries,
    target: &Bound<'_, PyBytes>,
    unit: &str,
    absolute: bool,
    inclusive: &str,
    numpy: (i32, i32),
    aware: bool,
) -> PyResult<PySeries> {
    let py = target.py();
    // The bytes own the snapshot for the entire detach. Decode native-endian
    // ticks without imposing alignment or borrowing a mutable ndarray.
    let (values, remainder) = target.as_bytes().as_chunks::<8>();
    if !remainder.is_empty() {
        return Err(crate::error_context::value_error(
            "invalid datetime target buffer",
        ));
    }
    let ticks = values.iter().copied().map(i64::from_ne_bytes);
    run_eager(py, source.0.len(), || {
        execute_numpy_ticks(&source.0, ticks, unit, absolute, inclusive, numpy, aware)
    })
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
    let options = Options::Columns(ColumnOptions {
        version: rstimes_polars::wire::VERSION,
        unit,
        absolute,
        inclusive,
        scalar,
        storage,
        numpy,
        aware,
    });
    let inputs = [source.0, target.0];
    run_eager(py, inputs[0].len(), || {
        execute(&inputs, &options, crate::parser::text::UNICODE)
    })
}
pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(_pldt_diff, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_diff_objects, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_diff_objects_eager, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_diff_numpy, module)?)
}
