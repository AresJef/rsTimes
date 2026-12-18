//! Once-read real temporal operands, kept native until one final result container.
use super::arguments::Column;
use super::common::{pack, pack_error, pack_tick};
use crate::delta::Delta;
use crate::epoch::{Unit, Zone};
use crate::opcodes as op;
pub(super) use crate::temporal_operand::numpy_code;
use crate::temporal_operand::{Value, column_callback, native_span, overridden, read, span_scale};
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyDelta, PyDict};

#[pyclass(frozen, name = "_PddtOperand")]
pub(super) struct Operand(Prepared);

enum Prepared {
    General(General),
    // Keep native spans compact. A full Value also reserves space for Delta.
    Duration { ticks: Vec<Option<i64>>, unit: Unit },
}

struct General {
    values: Column<Value>,
    kind: u8,
    unit: Unit,
    date_domain: Option<bool>,
    callbacks: Vec<(usize, Py<PyAny>, &'static str)>,
}
#[pymethods]
impl Operand {
    #[getter]
    fn date(&self) -> bool {
        matches!(&self.0, Prepared::General(value) if value.kind == op::OPERAND_DATE)
    }
}
impl General {
    fn get(&self, i: usize) -> &Value {
        match &self.values {
            Column::Scalar(v) => v,
            Column::Values(v) => &v[i],
        }
    }
}
fn kind(v: &Value) -> u8 {
    match v {
        Value::Delta(_) => op::OPERAND_DELTA,
        Value::Span(_) => op::OPERAND_SPAN,
        Value::Date(_, _) => op::OPERAND_DATE,
        Value::Missing(kind) => *kind,
    }
}

#[pyfunction]
fn _pddt_duration(source: pyo3_polars::PySeries, dates: &Bound<'_, PyAny>) -> PyResult<Operand> {
    let series = source.0;
    let polars::prelude::DataType::Duration(unit) = series.dtype() else {
        return Err(crate::error_context::type_error(
            "expected a Duration column",
        ));
    };
    let ticks = rstimes_polars::arithmetic::duration_ticks(&series)
        .map_err(|error| crate::error_context::type_error(error.message.into_owned()))?
        .iter()
        .collect::<Vec<_>>();
    // A Pddt subclass may mutate an external duration alias in __len__.
    // Finish reading all physical values and validity before that callback.
    if ticks.len() != dates.len()? {
        return Err(crate::error_context::value_error(
            "operand column length must equal source length",
        ));
    }
    Ok(Operand(Prepared::Duration {
        ticks,
        unit: rstimes_polars::input::epoch_unit(*unit),
    }))
}

#[pyfunction]
#[expect(
    clippy::too_many_arguments,
    reason = "One operand preparation boundary over optional native temporal storage"
)]
#[pyo3(signature=(data,column,length,entry,subtract=false,reflected=false,buffer=None,storage=None,source=None,multiplier=1,source_zone=None,mask=None))]
fn _pddt_operand<'py>(
    data: &Bound<'py, PyAny>,
    column: bool,
    length: usize,
    entry: &str,
    subtract: bool,
    reflected: bool,
    buffer: Option<super::buffer::InputBytes<'py>>,
    storage: Option<&str>,
    source: Option<&str>,
    multiplier: i32,
    source_zone: Option<&Bound<'_, PyAny>>,
    mask: Option<&[u8]>,
) -> PyResult<Option<Operand>> {
    let py = data.py();
    let mut unit = Unit::Second;
    if let Some(bytes) = &buffer {
        let bytes = bytes.as_slice()?;
        if bytes.len() % 8 != 0 {
            return Err(crate::error_context::runtime("invalid operand buffer"));
        }
        if bytes.len() / 8 != length {
            return Err(crate::error_context::value_error(
                "operand column length must equal source length",
            ));
        }
        let validity = super::validity::TemporalValidity::new(mask, length)?;
        let code = numpy_code(source.unwrap_or(""))?;
        unit = super::prepare::scalar_unit(code)?;
        let date_domain = (storage == Some("M")).then(|| source_zone.is_some_and(|v| !v.is_none()));
        let duration_scale = if date_domain.is_some() {
            1
        } else {
            span_scale(code, multiplier)?
        };
        // Compute a fixed column's scale once. A product of two i64 values
        // always fits i128. Calendar units, larger scales and invalid
        // multipliers retain the original decoder at the first valid row.
        let date_scale = date_domain
            .and_then(|_| crate::numpy_scalar::duration_scale(code))
            .filter(|_| multiplier > 0)
            .and_then(|scale| i64::try_from(scale * i128::from(multiplier)).ok());
        let mut values = Vec::with_capacity(length);
        for (i, bytes) in bytes.as_chunks::<8>().0.iter().enumerate() {
            let raw: [u8; 8] = *bytes;
            let ticks = i64::from_ne_bytes(raw);
            let value = if let Some(aware) = date_domain {
                if validity.missing(i, ticks) {
                    Value::Missing(op::OPERAND_DATE)
                } else {
                    let nanos = match date_scale {
                        Some(scale) => i128::from(ticks) * i128::from(scale),
                        None => crate::epoch::native_datetime_ticks(ticks, code, multiplier)?.nanos,
                    };
                    Value::Date(nanos, aware)
                }
            } else if validity.missing(i, ticks) {
                Value::Missing(op::OPERAND_SPAN)
            } else {
                native_span(ticks, duration_scale).map_err(|e| {
                    crate::error_context::location(py, e, entry, &format!("other[{i}]"))
                })?
            };
            values.push(value);
        }
        return Ok(Some(Operand(Prepared::General(General {
            values: Column::Values(values),
            kind: if date_domain.is_some() {
                op::OPERAND_DATE
            } else {
                op::OPERAND_SPAN
            },
            unit,
            date_domain,
            callbacks: Vec::new(),
        }))));
    }
    if !column {
        if data.is_none() {
            return Ok(None);
        }
        if let Some(value) = read(data, &mut unit)? {
            if matches!(value, Value::Delta(_))
                && !reflected
                && overridden(data, &py.get_type::<Delta>(), subtract)?
            {
                return Ok(None);
            }
            if matches!(value, Value::Span(_)) && !reflected {
                let base = if let Some(base) = crate::interop::timedelta_type(py) {
                    if data.get_type().is_subclass(&base)? {
                        base
                    } else {
                        py.get_type::<PyDelta>()
                    }
                } else {
                    py.get_type::<PyDelta>()
                };
                if data.is_instance_of::<PyDelta>() && overridden(data, &base, subtract)? {
                    return Ok(None);
                }
            }
            let kind = if matches!(value, Value::Missing(op::OPERAND_UNKNOWN)) {
                if subtract {
                    op::OPERAND_DATE
                } else {
                    op::OPERAND_SPAN
                }
            } else {
                kind(&value)
            };
            return Ok(Some(Operand(Prepared::General(General {
                values: Column::Scalar(value),
                kind,
                unit,
                date_domain: if let Value::Date(_, aware) = value {
                    Some(aware)
                } else {
                    None
                },
                callbacks: Vec::new(),
            }))));
        }
        if data.is_instance_of::<pyo3::types::PyString>()
            || data.is_instance_of::<pyo3::types::PyBytes>()
            || data.is_instance_of::<pyo3::types::PyByteArray>()
        {
            return Ok(None);
        }
        // Only iterables enter a row path; scalar unsupported operands retain
        // normal Python/pandas NotImplemented negotiation.
        if !crate::temporal_operand::has_row_protocol(data) {
            return Ok(None);
        }
    }
    let iterator = data.try_iter().map_err(crate::error_context::external)?;
    let mut values = Vec::with_capacity(length);
    let mut selected = op::OPERAND_UNKNOWN;
    let mut callbacks = Vec::new();
    let bases = (
        py.get_type::<Delta>(),
        py.get_type::<PyDelta>(),
        crate::interop::timedelta_type(py),
    );
    for (i, value) in iterator.enumerate() {
        let value = value
            .map_err(crate::error_context::external)
            .map_err(|e| crate::error_context::item(py, e, entry, "other", i, None, true))?;
        if i == length {
            return Err(crate::error_context::value_error(
                "operand collection is longer than source dates",
            ));
        }
        let parsed=read(&value,&mut unit).map_err(|e|crate::error_context::item(py,e,entry,"other",i,Some(&value),false))?
            .ok_or_else(||crate::error_context::item(py,crate::error_context::type_error("requires actual Delta, fixed-duration or date values; strings and numeric guesses are not arithmetic operands"),entry,"other",i,Some(&value),false))?;
        let kind = kind(&parsed);
        let callback = if crate::py_ffi::exact_type(&value, &bases.0)
            || crate::py_ffi::exact_type(&value, &bases.1)
            || bases
                .2
                .as_ref()
                .is_some_and(|base| crate::py_ffi::exact_type(&value, base))
        {
            None
        } else {
            column_callback(&value, &parsed, subtract, reflected, &bases)?
        };
        if let Some(name) = callback {
            callbacks.push((i, value.clone().unbind(), name));
        }
        if kind != op::OPERAND_UNKNOWN {
            if selected != op::OPERAND_UNKNOWN && selected != kind {
                return Err(crate::error_context::type_error(
                    "do not mix date, duration and Delta values in one arithmetic operand column",
                ));
            }
            selected = kind;
        }
        values.push(parsed);
    }
    if values.len() != length {
        return Err(crate::error_context::value_error(
            "operand collection length must equal source dates",
        ));
    }
    if selected == op::OPERAND_UNKNOWN {
        if !subtract {
            return Err(crate::error_context::type_error(
                "an arithmetic increment column cannot consist only of missing values; use Delta() for no calendar adjustment",
            ));
        }
        selected = op::OPERAND_DATE;
    }
    if selected == op::OPERAND_DELTA && values.iter().any(|v| matches!(v, Value::Missing(_))) {
        return Err(crate::error_context::type_error(
            "Delta increments cannot be missing; use Delta() for no adjustment",
        ));
    }
    Ok(Some(Operand(Prepared::General(General {
        values: Column::Values(values),
        kind: selected,
        unit,
        date_domain: None,
        callbacks,
    }))))
}

type Output<'py> = (Bound<'py, PyBytes>, &'static str, bool, bool);

#[pyfunction]
fn _pddt_binary<'py>(
    py: Python<'py>,
    data: super::buffer::InputBytes<'py>,
    unit: &str,
    zone: Option<&Bound<'py, PyAny>>,
    operand: PyRef<'_, Operand>,
    subtract: bool,
    entry: &str,
) -> PyResult<Output<'py>> {
    let data = data.as_slice()?;
    match &operand.0 {
        Prepared::Duration {
            ticks,
            unit: span_unit,
        } => {
            let unit = crate::epoch::parse_unit(unit)?;
            if !data.len().is_multiple_of(8) || ticks.len() != data.len() / 8 {
                return Err(crate::error_context::value_error(
                    "operand length must equal source dates",
                ));
            }
            let sign = if subtract { -1 } else { 1 };
            let (packed, changed) = write_ticks::<false>(py, data, entry, false, |i, tick| {
                let Some(span) = ticks[i] else {
                    return Ok((i64::MIN, true));
                };
                if unit == *span_unit {
                    // Subtract directly: negating a valid i64::MIN span would overflow.
                    let result = if subtract {
                        tick.checked_sub(span)
                    } else {
                        tick.checked_add(span)
                    }
                    .filter(|value| *value != i64::MIN)
                    .ok_or(TickFailure::Pack(crate::precision::TickError::Capacity))?;
                    return Ok((result, span != 0));
                }
                // Even i64 seconds plus i64 milliseconds fit i128 nanoseconds.
                // Project only the sum so a wide span can cancel against the date.
                let nanos =
                    i128::from(tick) * unit.nanos() + i128::from(span) * span_unit.nanos() * sign;
                Ok((
                    pack_tick(nanos, unit, true).map_err(TickFailure::Pack)?,
                    span != 0,
                ))
            })?;
            Ok((packed, unit.name(), false, changed))
        }
        Prepared::General(value) if value.callbacks.is_empty() => {
            binary::<false>(py, data, unit, zone, value, subtract, entry)
        }
        Prepared::General(value) => binary::<true>(py, data, unit, zone, value, subtract, entry),
    }
}

/// Only a genuinely overridden row needs a scalar; ordinary loops stay native.
fn callback_date(
    py: Python<'_>,
    callback: &(usize, Py<PyAny>, &'static str),
    ticks: i64,
    unit: Unit,
    zone: Option<&Bound<'_, PyAny>>,
) -> PyResult<Option<Option<i128>>> {
    let kwargs = PyDict::new(py);
    kwargs.set_item("unit", unit.name())?;
    if let Some(zone) = zone {
        kwargs.set_item("tz", zone)?;
    }
    let date = crate::interop::timestamp_class(py)?
        .call((ticks,), Some(&kwargs))
        .map_err(crate::error_context::external)?;
    let result = crate::protocol::call_special(callback.1.bind(py), callback.2, &date)?;
    if result.is(py.NotImplemented()) {
        if callback.2 == "__add__" {
            // The forward method declined: the existing reflected native
            // Pddt path may still accept the actual duration/Delta value.
            return Ok(None);
        }
        return Err(crate::error_context::type_error(
            "the operand's reflected arithmetic returned NotImplemented",
        ));
    }
    let mut result_unit = unit;
    match read(&result, &mut result_unit)? {
        Some(Value::Date(ns, aware)) if aware == zone.is_some() => Ok(Some(Some(ns))),
        Some(Value::Missing(_)) => Ok(Some(None)),
        Some(Value::Date(_, _)) => Err(crate::error_context::type_error(
            "arithmetic result and source must have matching timezone awareness",
        )),
        _ => Err(crate::error_context::type_error(
            "an arithmetic operand callback must return a date value",
        )),
    }
}

enum TickFailure {
    Compute(&'static str),
    Pack(crate::precision::TickError),
}

/// Date subtraction must report arithmetic failures before projection errors.
/// A computation failure is definitive. Only a failed projection needs to
/// inspect later nonmissing inputs for an earlier-stage failure.
#[cold]
fn first_failure(
    data: &[u8],
    row: usize,
    failure: TickFailure,
    apply: impl Fn(usize, i64) -> Result<(i64, bool), TickFailure>,
) -> (usize, TickFailure) {
    if matches!(failure, TickFailure::Pack(_)) {
        for (i, bytes) in data.as_chunks::<8>().0.iter().enumerate().skip(row + 1) {
            let tick = i64::from_ne_bytes(*bytes);
            if tick != i64::MIN
                && let Err(error @ TickFailure::Compute(_)) = apply(i, tick)
            {
                return (i, error);
            }
        }
    }
    (row, failure)
}

/// Write native ticks into the unpublished result. Packing errors are raised
/// only after the detached loop returns to the interpreter.
fn write_ticks<'py, const TWO_STAGE: bool>(
    py: Python<'py>,
    data: &[u8],
    entry: &str,
    mut changed: bool,
    apply: impl Fn(usize, i64) -> Result<(i64, bool), TickFailure> + Sync,
) -> PyResult<(Bound<'py, PyBytes>, bool)> {
    let packed = PyBytes::new_with(py, data.len(), |output| {
        super::buffer::run_native(py, data.len(), || {
            for (i, (input, out)) in data
                .as_chunks::<8>()
                .0
                .iter()
                .zip(output.as_chunks_mut::<8>().0)
                .enumerate()
            {
                let tick = i64::from_ne_bytes(*input);
                let value = if tick == i64::MIN {
                    tick
                } else {
                    let (result, different) = apply(i, tick).map_err(|error| {
                        if TWO_STAGE {
                            first_failure(data, i, error, &apply)
                        } else {
                            (i, error)
                        }
                    })?;
                    changed |= different;
                    result
                };
                *out = value.to_ne_bytes();
            }
            Ok(())
        })
        .map_err(|(i, error)| match error {
            TickFailure::Pack(error) => pack_error(py, error, entry, i),
            TickFailure::Compute(message) => crate::error_context::location(
                py,
                crate::error_context::overflow(message),
                entry,
                &format!("result[{i}]"),
            ),
        })
    })?;
    Ok((packed, changed))
}

fn binary<'py, const DYNAMIC: bool>(
    py: Python<'py>,
    data: &[u8],
    unit: &str,
    zone: Option<&Bound<'py, PyAny>>,
    operand: &General,
    subtract: bool,
    entry: &str,
) -> PyResult<Output<'py>> {
    if !data.len().is_multiple_of(8) {
        return Err(crate::error_context::runtime("invalid date source buffer"));
    }
    if operand.kind == op::OPERAND_DATE && !subtract {
        return Err(crate::error_context::type_error(
            "adding two dates has no date meaning",
        ));
    }
    let unit = crate::epoch::parse_unit(unit)?;
    let selected = if operand.kind == op::OPERAND_DATE {
        unit.max(operand.unit)
    } else {
        unit
    };
    let zone = zone.filter(|v| !v.is_none());
    if operand.kind == op::OPERAND_DATE
        && operand
            .date_domain
            .is_some_and(|aware| aware != zone.is_some())
    {
        return Err(crate::error_context::type_error(
            "cannot subtract timezone-aware and timezone-naive date domains",
        ));
    }
    let fixed = if operand.kind == op::OPERAND_DELTA {
        super::common::fixed_offset(
            py,
            &zone.map_or(Zone::Naive, |v| Zone::Object(v.clone().unbind())),
        )?
    } else {
        Some(0)
    };
    let count = data.len() / 8;
    if operand.values.len().is_some_and(|n| n != count) {
        return Err(crate::error_context::value_error(
            "operand length must equal source dates",
        ));
    }
    let sign = if subtract { -1 } else { 1 };
    // A scalar's canonical Delta never changes across rows. Per-row operands
    // and real callback results retain their complete generic path.
    let scalar_hours = match &operand.values {
        Column::Scalar(Value::Delta(value)) => crate::calendar::batch_hours(value),
        _ => None,
    };
    if let (Some(offset), Some(hours), Column::Scalar(Value::Delta(fields))) =
        (fixed, scalar_hours, &operand.values)
        && operand.callbacks.is_empty()
    {
        let (packed, changed) = write_ticks::<false>(py, data, entry, false, |_, tick| {
            let result = crate::civil::apply_fixed_hours_tick(
                tick,
                unit,
                offset,
                fields,
                hours,
                sign as i64,
            )
            .map_err(TickFailure::Compute)?;
            if result == i64::MIN {
                return Err(TickFailure::Pack(crate::precision::TickError::Capacity));
            }
            Ok((result, result != tick))
        })?;
        return Ok((packed, unit.name(), false, changed));
    }
    if operand.callbacks.is_empty() {
        if let Column::Scalar(Value::Span(span)) = &operand.values
            && let Some(delta) = crate::civil::fixed_span_tick_delta(*span, unit, sign)
        {
            let (packed, changed) = write_ticks::<false>(py, data, entry, false, |_, tick| {
                let result = tick
                    .checked_add(delta)
                    .filter(|v| *v != i64::MIN)
                    .ok_or(TickFailure::Pack(crate::precision::TickError::Capacity))?;
                Ok((result, delta != 0))
            })?;
            return Ok((packed, unit.name(), false, changed));
        }
        // Mixed Python columns must diagnose awareness before any packing error.
        if operand.kind == op::OPERAND_DATE
            && (operand.date_domain.is_some()
                || (0..count).all(
                    |i| !matches!(operand.get(i), Value::Date(_, aware) if *aware != zone.is_some()),
                ))
        {
            let (packed, changed) = write_ticks::<true>(py, data, entry, selected != unit, |i, tick| {
                let Value::Date(other, _) = operand.get(i) else {
                    return Ok((i64::MIN, true));
                };
                let difference = (i128::from(tick) * unit.nanos())
                    .checked_sub(*other)
                    .ok_or(TickFailure::Compute("date difference overflow"))?;
                Ok((pack_tick(difference, selected, true).map_err(TickFailure::Pack)?, *other != 0))
            })?;
            return Ok((packed, selected.name(), true, changed));
        }
    }
    let mut out = Vec::with_capacity(count);
    let mut changed = selected != unit;
    let mut callbacks = operand.callbacks.iter().peekable();
    for (i, bytes) in data.as_chunks::<8>().0.iter().enumerate() {
        let raw: [u8; 8] = *bytes;
        let ticks = i64::from_ne_bytes(raw);
        let other = operand.get(i);
        let callback = if DYNAMIC && callbacks.peek().is_some_and(|v| v.0 == i) {
            callbacks.next()
        } else {
            None
        };
        if let Value::Date(_, aware) = other
            && *aware != zone.is_some()
        {
            return Err(crate::error_context::location(
                py,
                crate::error_context::type_error(
                    "cannot subtract timezone-aware and timezone-naive dates",
                ),
                entry,
                &format!("other[{i}]"),
            ));
        }
        if ticks == i64::MIN || matches!(other, Value::Missing(_)) {
            changed |= ticks != i64::MIN;
            out.push(None);
            continue;
        }
        let source = i128::from(ticks) * unit.nanos();
        if let Some(callback) = callback
            && let Some(result) = callback_date(py, callback, ticks, unit, zone)
                .map_err(|e| crate::error_context::location(py, e, entry, &format!("other[{i}]")))?
        {
            changed |= result != Some(source);
            out.push(result);
            continue;
        }
        let value = (|| -> PyResult<i128> {
            match other {
                Value::Span(value) => source
                    .checked_add(*value * sign)
                    .ok_or_else(|| crate::error_context::overflow("duration addition overflow")),
                Value::Date(value, _) => source
                    .checked_sub(*value)
                    .ok_or_else(|| crate::error_context::overflow("date difference overflow")),
                Value::Delta(fields) => {
                    let wall = if let Some(offset) = fixed {
                        source + i128::from(offset) * 1000
                    } else {
                        super::zones::utc_wall(
                            source,
                            zone.ok_or_else(|| {
                                crate::error_context::runtime("missing source region")
                            })?,
                            None,
                        )?
                    };
                    let changed = if let Some(hours) = scalar_hours {
                        let input = super::operations::fields(wall)?;
                        let (output, _) = crate::calendar::apply_hours(
                            fields,
                            [
                                input[0], input[1], input[2], input[3], input[4], input[5],
                                input[6],
                            ],
                            sign as i64,
                            true,
                            hours,
                        )
                        .map_err(crate::error_context::overflow)?;
                        crate::civil::fields_nanos(output, input[7])
                            .map_err(crate::error_context::overflow)?
                    } else {
                        crate::civil::apply_wall_delta(fields, wall, sign as i64)
                            .map_err(crate::error_context::overflow)?
                    };
                    if changed == wall {
                        return Ok(source);
                    }
                    if let Some(offset) = fixed {
                        Ok(changed - i128::from(offset) * 1000)
                    } else {
                        super::operations::automatic(
                            changed,
                            source,
                            wall,
                            zone.ok_or_else(|| {
                                crate::error_context::runtime("missing source region")
                            })?,
                        )
                    }
                }
                Value::Missing(_) => {
                    Err(crate::error_context::runtime("missing arithmetic operand"))
                }
            }
        })()
        .map_err(|e| crate::error_context::location(py, e, entry, &format!("result[{i}]")))?;
        changed |= value != source;
        out.push(Some(value));
    }
    let packed = pack(py, &out, selected, true, entry)?;
    Ok((
        packed,
        selected.name(),
        operand.kind == op::OPERAND_DATE,
        changed,
    ))
}

pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(_pddt_duration, module)?)?;
    module.add_function(wrap_pyfunction!(_pddt_operand, module)?)?;
    module.add_function(wrap_pyfunction!(_pddt_binary, module)?)
}

#[cfg(test)]
mod tests {
    use super::{TickFailure, first_failure};
    use crate::precision::TickError;

    #[test]
    fn date_subtraction_overflow_precedes_packing_and_skips_nat() {
        let ticks = [0, i64::MIN, 0, -86400, -86400];
        let data = ticks.map(i64::to_ne_bytes);
        let failure = first_failure(
            data.as_flattened(),
            0,
            TickFailure::Pack(TickError::Capacity),
            |row, _| match row {
                2 => Err(TickFailure::Pack(TickError::Capacity)),
                3 => Err(TickFailure::Compute("date difference overflow")),
                _ => {
                    panic!("must inspect only the valid suffix through the first computation error")
                }
            },
        );
        assert!(matches!(
            failure,
            (3, TickFailure::Compute("date difference overflow"))
        ));
    }
}
