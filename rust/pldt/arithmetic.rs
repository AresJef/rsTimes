//! Exact Delta, elapsed-duration and date arithmetic with host-only callbacks.
use super::finish::PythonFailure;
use crate::delta::Delta;
use crate::epoch::Unit;
use crate::opcodes as op;
use crate::temporal_operand::{self, Value};
use rstimes_core::delta::CanonicalRecord;
use rstimes_polars::arithmetic::*;
const DAY: i128 = 86_400_000_000_000;
use crate::temporal_zone::Zone;
use polars::prelude::*;
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyDelta};
use pyo3_polars::PySeries;
#[pyclass(frozen, skip_from_py_object, name = "_PldtOperand")]
struct Operand {
    data: Data,
    callbacks: Vec<(usize, Py<PyAny>, &'static str)>,
}
#[pymethods]
impl Operand {
    #[getter]
    fn kind(&self) -> u8 {
        self.data.kind
    }
    #[getter]
    fn scalar_dynamic(&self) -> bool {
        self.data.scalar && !self.callbacks.is_empty()
    }
    #[getter]
    fn dynamic(&self) -> bool {
        !self.callbacks.is_empty()
    }
    fn plugin_column(&self) -> PyResult<PySeries> {
        if self.data.physical.is_some() || self.data.scalar || !self.callbacks.is_empty() {
            return Err(crate::error_context::type_error(
                "requires a concrete ordinary Delta collection",
            ));
        }
        let mut output = BinaryChunkedBuilder::new("delta".into(), self.data.values.len());
        for value in &self.data.values {
            let Value::Delta(fields) = value else {
                return Err(crate::error_context::type_error(
                    "requires nonmissing Delta values",
                ));
            };
            output.append_value(CanonicalRecord::from(*fields).pack());
        }
        Ok(PySeries(output.finish().into_series()))
    }
    #[getter]
    fn scalar(&self) -> bool {
        self.data.scalar
    }
    fn plugin_data<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyBytes>> {
        if !self.callbacks.is_empty() {
            return Err(crate::error_context::type_error(
                "dynamic Python arithmetic is not supported by native Expr; use ordinary Delta values or integer named add/sub",
            ));
        }
        let [Value::Delta(fields)] = self.data.values.as_slice() else {
            return Err(crate::error_context::type_error(
                "requires one ordinary Delta snapshot",
            ));
        };
        if !self.data.scalar {
            return Err(crate::error_context::type_error(
                "requires one ordinary Delta snapshot",
            ));
        }
        Ok(PyBytes::new(py, &CanonicalRecord::from(*fields).pack()))
    }
}
fn prepare(
    data: &Bound<'_, PyAny>,
    column: bool,
    subtract: bool,
    reflected: bool,
    named: bool,
    entry: &str,
) -> PyResult<Option<Operand>> {
    let py = data.py();
    let mut unit = Unit::Second;
    let mut values = Vec::new();
    let mut callbacks = Vec::new();
    let mut selected = op::OPERAND_UNKNOWN;
    let bases = (
        py.get_type::<Delta>(),
        py.get_type::<PyDelta>(),
        crate::interop::timedelta_type(py),
    );
    let scalar_value = if !column && !data.is_none() {
        temporal_operand::read(data, &mut unit)?
    } else {
        None
    };
    let scalar = scalar_value.is_some();
    let mut push = |row: usize,
                    item: &Bound<'_, PyAny>,
                    value: Value,
                    scalar: bool|
     -> PyResult<()> {
        let current = value.kind();
        if current != op::OPERAND_UNKNOWN {
            if selected != op::OPERAND_UNKNOWN && selected != current {
                return Err(crate::error_context::type_error(
                    "do not mix Delta, fixed-duration and date values in one arithmetic collection",
                ));
            }
            selected = current;
        }
        if !(scalar && reflected)
            && let Some(name) =
                temporal_operand::column_callback(item, &value, subtract, reflected, &bases)?
        {
            callbacks.push((row, item.clone().unbind(), name));
        }
        values.push(value);
        Ok(())
    };
    if let Some(value) = scalar_value {
        push(0, data, value, true)?;
    } else {
        if !column
            && (data.is_none()
                || data.is_instance_of::<pyo3::types::PyString>()
                || data.is_instance_of::<pyo3::types::PyBytes>()
                || data.is_instance_of::<pyo3::types::PyByteArray>())
        {
            return Ok(None);
        }
        if !column && !temporal_operand::has_row_protocol(data) {
            return Ok(None);
        }
        for (row, item) in data
            .try_iter()
            .map_err(crate::error_context::external)?
            .enumerate()
        {
            let item = item
                .map_err(crate::error_context::external)
                .map_err(|e| crate::error_context::item(py, e, entry, "other", row, None, true))?;
            let value=temporal_operand::read(&item,&mut unit).map_err(|e|crate::error_context::item(py,e,entry,"other",row,Some(&item),false))?.ok_or_else(||crate::error_context::item(py,crate::error_context::type_error("requires actual Delta, fixed-duration or date values; strings and numeric guesses are not operands"),entry,"other",row,Some(&item),false))?;
            push(row, &item, value, false).map_err(|e| {
                crate::error_context::item(py, e, entry, "other", row, Some(&item), false)
            })?;
        }
    }
    let selected = operand_kind(selected, scalar, subtract, named, &values)?;
    Ok(Some(Operand {
        data: Data {
            physical: None,
            version: rstimes_polars::wire::VERSION,
            kind: selected,
            unit: unit.name().into(),
            scalar,
            domain: None,
            values,
        },
        callbacks,
    }))
}
fn operand_kind(
    mut selected: u8,
    scalar: bool,
    subtract: bool,
    named: bool,
    values: &[Value],
) -> PyResult<u8> {
    if named && values.iter().any(|value| !matches!(value, Value::Delta(_))) {
        return Err(crate::error_context::type_error(
            "add_delta/sub_delta require actual nonmissing Delta values",
        ));
    }
    if named {
        selected = op::OPERAND_DELTA
    }
    if selected == op::OPERAND_UNKNOWN {
        if scalar {
            selected = if subtract {
                op::OPERAND_DATE
            } else {
                op::OPERAND_SPAN
            }
        } else if subtract {
            selected = op::OPERAND_DATE
        } else {
            return Err(crate::error_context::type_error(
                "an increment collection cannot consist only of missing values; use Delta() for no adjustment",
            ));
        }
    }
    if selected == op::OPERAND_DELTA
        && values
            .iter()
            .any(|value| matches!(value, Value::Missing(_)))
    {
        return Err(crate::error_context::type_error(
            "Delta increments cannot be missing; use Delta()",
        ));
    }
    Ok(selected)
}
#[pyfunction]
#[pyo3(signature=(data,column,subtract,reflected,named,entry))]
fn _pldt_operand_objects(
    data: &Bound<'_, PyAny>,
    column: bool,
    subtract: bool,
    reflected: bool,
    named: bool,
    entry: &str,
) -> PyResult<Option<Operand>> {
    prepare(data, column, subtract, reflected, named, entry)
}
#[pyfunction]
#[pyo3(signature=(source,subtract=false,named=false))]
fn _pldt_operand_column(
    py: Python<'_>,
    source: PySeries,
    subtract: bool,
    named: bool,
) -> PyResult<Operand> {
    if source.0.dtype() == &DataType::Null {
        // Every row has the same unknown role. Decide invalid operations
        // before allocating any row storage, retaining empty Delta semantics.
        let missing = [Value::Missing(op::OPERAND_UNKNOWN)];
        let sample = &missing[..source.0.len().min(1)];
        let kind = operand_kind(op::OPERAND_UNKNOWN, false, subtract, named, sample)?;
        let values = vec![missing[0]; source.0.len()];
        return Ok(Operand {
            data: Data {
                physical: None,
                version: rstimes_polars::wire::VERSION,
                kind,
                unit: Unit::Second.name().into(),
                scalar: false,
                domain: None,
                values,
            },
            callbacks: Vec::new(),
        });
    }
    column_values(&source.0)
        .map(|data| Operand {
            data,
            callbacks: Vec::new(),
        })
        .map_err(|e| e.python(py, "Pldt arithmetic"))
}
#[pyfunction]
#[pyo3(signature=(source,storage,code,multiplier,aware,sentinel))]
fn _pldt_operand_ticks(
    source: PySeries,
    storage: &str,
    code: i32,
    multiplier: i32,
    aware: bool,
    sentinel: bool,
) -> PyResult<Operand> {
    let unit = crate::date_input::scalar_unit(code)?;
    let mut values = Vec::with_capacity(source.0.len());
    let kind = if storage == "M" {
        op::OPERAND_DATE
    } else {
        op::OPERAND_SPAN
    };
    for value in source.0.i64().map_err(super::eager_error)?.iter() {
        values.push(match value {
            None => Value::Missing(kind),
            Some(i64::MIN) if sentinel => Value::Missing(kind),
            Some(value) if kind == op::OPERAND_DATE => Value::Date(
                super::decode_numpy_ticks(value, code, multiplier)?.nanos,
                aware,
            ),
            Some(value) => temporal_operand::span(value, code, multiplier)?,
        });
    }
    Ok(Operand {
        data: Data {
            physical: None,
            version: rstimes_polars::wire::VERSION,
            kind,
            unit: unit.name().into(),
            scalar: false,
            domain: if kind == op::OPERAND_DATE {
                Some(aware)
            } else {
                None
            },
            values,
        },
        callbacks: Vec::new(),
    })
}
fn dynamic<'py>(
    py: Python<'py>,
    source: &Series,
    operand: &Operand,
    subtract: bool,
    entry: &str,
    carrier: &Bound<'py, PyAny>,
    reader: &Bound<'py, PyAny>,
) -> PyResult<Series> {
    let (source_unit, source_zone) = date_meta(source.dtype()).map_err(|e| e.python(py, entry))?;
    let (unit, dtype) = result_meta(source.dtype(), &operand.data, subtract, false)
        .map_err(|e| e.python(py, entry))?;
    if !operand.data.scalar && operand.data.values.len() != source.len() {
        return Err(crate::error_context::value_error(
            "operand collection length must equal the complete source length",
        ));
    }
    let values = operand.data.values.as_slice();
    let zone = source_zone
        .map(|key| Zone::named(key.as_str()))
        .transpose()
        .map_err(crate::error_context::value_error)?;
    let mut output = Vec::with_capacity(source.len());
    let mut callbacks = operand.callbacks.iter().peekable();
    // Holding only immutable native inputs/owners across an actual external call
    // allows reentrancy; no mutable PyClass borrow or native cache lock survives it.
    for row in 0..source.len() {
        let value = match source.dtype() {
            DataType::Date => source
                .date()
                .map_err(super::eager_error)?
                .physical()
                .get(row)
                .map(|value| i128::from(value) * DAY),
            DataType::Datetime(_, _) => source
                .datetime()
                .map_err(super::eager_error)?
                .physical()
                .get(row)
                .map(|value| i128::from(value) * source_unit.nanos()),
            _ => return Err(crate::error_context::type_error("requires a date source")),
        };
        let callback = if callbacks.peek().is_some_and(|value| value.0 == row) {
            callbacks.next()
        } else {
            None
        };
        let other = &values[if operand.data.scalar { 0 } else { row }];
        let Some(value) = value else {
            output.push(None);
            continue;
        };
        let mut result = None;
        if let Some((_, object, name)) = callback {
            let mut single = source.slice(row as i64, 1);
            if single.dtype() == &DataType::Date {
                single = single
                    .cast(&DataType::Datetime(TimeUnit::Milliseconds, None))
                    .map_err(super::eager_error)?;
            }
            let single = super::export(py, &single, carrier)?;
            let returned = crate::protocol::call_special(object.bind(py), name, &single)
                .map_err(|e| crate::error_context::item(py, e, entry, "other", row, None, true))?;
            if returned.is(py.NotImplemented()) {
                if *name != "__add__" {
                    return Err(crate::error_context::location(
                        py,
                        crate::error_context::type_error(
                            "the actual reflected arithmetic callback returned NotImplemented",
                        ),
                        entry,
                        &format!("other[{row}]"),
                    ));
                }
            } else if crate::date_input::missing(&returned) {
                result = Some(None)
            } else {
                let prepared = reader
                    .call1((&returned, entry))
                    .map_err(crate::error_context::external)?;
                let prepared = prepared
                    .cast::<Operand>()
                    .map_err(|_| {
                        crate::error_context::type_error(
                            "an arithmetic callback must return one date or one date row",
                        )
                    })?
                    .borrow();
                let returned = match &prepared.data.physical {
                    Some(Physical::Days(days)) if days.len() == 1 => {
                        Some(days.get(0).map_or(Value::Missing(op::OPERAND_DATE), |day| {
                            Value::Date(i128::from(day) * DAY, false)
                        }))
                    }
                    Some(Physical::Ticks(ticks, unit)) if ticks.len() == 1 => Some(
                        ticks
                            .get(0)
                            .map_or(Value::Missing(op::OPERAND_DATE), |tick| {
                                Value::Date(
                                    i128::from(tick) * unit.nanos(),
                                    prepared.data.domain == Some(true),
                                )
                            }),
                    ),
                    None if prepared.data.values.len() == 1 => {
                        prepared.data.values.first().copied()
                    }
                    _ => None,
                };
                let Some(returned) = returned.filter(|_| {
                    prepared.data.kind == op::OPERAND_DATE && prepared.callbacks.is_empty()
                }) else {
                    return Err(crate::error_context::type_error(
                        "an arithmetic callback must return exactly one date row, not text/numbers/duration or another length",
                    ));
                };
                if prepared
                    .data
                    .domain
                    .is_some_and(|aware| aware != zone.is_some())
                {
                    return Err(crate::error_context::type_error(
                        "callback date and source must have matching timezone awareness",
                    ));
                }
                result = Some(
                    one(value, &returned, zone.as_ref(), false, true)
                        .map_err(|e| e.at(row).python(py, entry))?,
                );
            }
        }
        let result = match result {
            Some(value) => value,
            None => one(value, other, zone.as_ref(), subtract, false)
                .map_err(|e| e.at(row).python(py, entry))?,
        };
        output.push(
            result
                .map(|value| project(value, unit, row))
                .transpose()
                .map_err(|e| e.python(py, entry))?,
        );
    }
    finish(source, output, dtype).map_err(|e| e.python(py, entry))
}

#[pyfunction]
#[pyo3(signature=(source,operand,target,subtract,entry,return_only=false,carrier=None,reader=None))]
#[expect(
    clippy::too_many_arguments,
    reason = "One native arithmetic exit, with optional host-only actual callback adapters"
)]
fn _pldt_binary<'py>(
    source: PySeries,
    operand: PyRef<'_, Operand>,
    target: &Bound<'py, PyAny>,
    subtract: bool,
    entry: &str,
    return_only: bool,
    carrier: Option<&Bound<'py, PyAny>>,
    reader: Option<&Bound<'py, PyAny>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = target.py();
    let result = binary_result(
        &source.0,
        &operand,
        subtract,
        entry,
        return_only,
        carrier,
        reader,
    )?;
    super::export(py, &result, target)
}

fn binary_result(
    source: &Series,
    operand: &PyRef<'_, Operand>,
    subtract: bool,
    entry: &str,
    return_only: bool,
    carrier: Option<&Bound<'_, PyAny>>,
    reader: Option<&Bound<'_, PyAny>>,
) -> PyResult<Series> {
    let py = operand.py();
    if return_only && (operand.data.kind != op::OPERAND_DATE || operand.data.scalar) {
        return Err(crate::error_context::type_error(
            "a whole-column callback must return an equal-length date collection",
        ));
    }
    let result = if operand.callbacks.is_empty() {
        let data = &operand.data;
        py.detach(|| calculate(source, data, subtract, return_only))
            .map_err(|e| e.python(py, entry))?
    } else {
        if operand.data.scalar {
            return Err(crate::error_context::type_error(
                "scalar callback belongs to normal whole-column Python negotiation",
            ));
        }
        dynamic(
            py,
            source,
            operand,
            subtract,
            entry,
            carrier.ok_or_else(|| {
                crate::error_context::runtime("missing actual Series callback carrier")
            })?,
            reader.ok_or_else(|| crate::error_context::runtime("missing callback date reader"))?,
        )?
    };
    Ok(result)
}
#[pyfunction]
fn _pldt_scalar_callback<'py>(
    operand: PyRef<'_, Operand>,
    source: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let Some((_, value, name)) = operand.callbacks.first() else {
        return Err(crate::error_context::runtime(
            "missing actual arithmetic callback",
        ));
    };
    if !operand.data.scalar {
        return Err(crate::error_context::runtime(
            "expected one scalar arithmetic callback",
        ));
    }
    crate::protocol::call_special(value.bind(source.py()), name, source)
}

#[pyfunction]
fn _pldt_binary_eager<'py>(
    source: &Bound<'py, PyAny>,
    other: &Bound<'py, PyAny>,
    entry: &str,
    flags: (bool, bool, bool),
    adapter: &Bound<'py, PyAny>,
    reader: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    use super::carrier::Snapshot;
    let py = source.py();
    let (subtract, reflected, named) = flags;
    let snapshot = Snapshot::capture(source)?;
    let (operand, return_only) = if other.is_exact_instance_of::<Delta>()
        || (!named && other.is_exact_instance_of::<PyDelta>())
    {
        let Some(operand) = prepare(other, false, subtract, reflected, named, entry)? else {
            return Ok(py.NotImplemented().into_bound(py));
        };
        (Bound::new(py, operand)?, false)
    } else if !named && other.get_type().is(super::export::public_type(py)?) {
        let input = Snapshot::capture(other)?.read()?;
        (
            Bound::new(py, _pldt_operand_column(py, input, subtract, false)?)?,
            false,
        )
    } else {
        let response = adapter.call1((source, other, entry, subtract, reflected, named))?;
        if response.is(py.NotImplemented()) {
            return Ok(response);
        }
        response.extract::<(Bound<'_, Operand>, bool)>()?
    };
    let duration = operand.get().data.kind == op::OPERAND_DATE && !return_only;
    if duration && !subtract {
        return Ok(py.NotImplemented().into_bound(py));
    }
    let input = snapshot.read_checked("requires a Date/Datetime source")?;
    let base = super::export::series_type(py)?;
    let result = binary_result(
        &input.0,
        &operand.borrow(),
        subtract,
        entry,
        return_only,
        Some(base),
        Some(reader),
    )?;
    if duration {
        super::export(py, &result, base)
    } else {
        super::carrier::date_result(source, &result)
    }
}

pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(_pldt_binary_eager, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_operand_objects, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_operand_column, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_operand_ticks, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_binary, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_scalar_callback, module)?)
}
