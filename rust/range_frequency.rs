//! Python boundary for the shared native frequency parser.
use crate::epoch::Unit;
use crate::range_calendar::{Business, Frequency, FrequencyError, Kind, Plan, parse_frequency};
use pyo3::prelude::*;
use pyo3::types::{PyDelta, PyDeltaAccess, PyString};

pub(crate) fn frequency_error(error: FrequencyError) -> PyErr {
    match error {
        FrequencyError::Value(message) => crate::error_context::value_error(message),
        FrequencyError::Capacity(message) => crate::error_context::overflow(message),
    }
}

fn fixed(step: i128, precision: Unit) -> PyResult<Plan> {
    if step == 0 {
        return Err(crate::error_context::value_error(
            "frequency must not be zero",
        ));
    }
    Ok(Plan {
        frequency: Frequency {
            kind: Kind::Fixed(step),
            n: if step < 0 { -1 } else { 1 },
            normalize: false,
            offset: 0,
            business: Business {
                mask: [true, true, true, true, true, false, false],
                holidays: Vec::new(),
            },
        },
        precision,
        metadata_scale: 0,
    })
}

#[pyfunction]
fn _pldt_frequency(value: &Bound<'_, PyAny>) -> PyResult<Option<Plan>> {
    if let Ok(text) = value.cast::<PyString>() {
        return text
            .to_str()
            .map_err(|_| {
                crate::error_context::value_error("frequency must be ASCII without whitespace")
            })
            .and_then(|text| parse_frequency(text).map_err(frequency_error))
            .map(|parsed| parsed.map(Plan::from));
    }
    if let Some(value) = crate::interop::duration_nanoseconds(value)? {
        return fixed(value, crate::precision::quantum_unit(value)).map(Some);
    }
    if let Ok(value) = value.cast::<PyDelta>() {
        let ns = (i128::from(value.get_days()) * 86400 + i128::from(value.get_seconds()))
            * 1_000_000_000
            + i128::from(value.get_microseconds()) * 1000;
        return fixed(ns, crate::precision::quantum_unit(ns)).map(Some);
    }
    Err(crate::error_context::type_error(
        "freq must be a current frequency string, timedelta or supported pandas DateOffset",
    ))
}
pub(crate) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(_pldt_frequency, module)?)
}
