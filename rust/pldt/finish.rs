//! Map native batch failures to Python only at the eager boundary.
use crate::epoch::Unit;
use crate::precision::TickError;
use pyo3::prelude::*;
pub(super) use rstimes_polars::finish::*;
use std::borrow::Cow;

pub(super) trait PythonFailure {
    fn python(self, py: Python<'_>, entry: &str) -> PyErr;
    fn python_as_unit(self, py: Python<'_>, entry: &str, unit: Unit) -> PyErr;
    fn python_parameter(self, py: Python<'_>, entry: &str, parameter: Option<&str>) -> PyErr;
}

impl PythonFailure for Failure {
    fn python(self, py: Python<'_>, entry: &str) -> PyErr {
        self.python_parameter(py, entry, None)
    }
    #[cold]
    fn python_as_unit(mut self, py: Python<'_>, entry: &str, unit: Unit) -> PyErr {
        let Some(tick) = self.tick() else {
            return self.python(py, "Pldt");
        };
        let unit = unit.name();
        self.message = Cow::Owned(match tick {
            TickError::Precision => format!(
                "precision cannot be preserved in '{unit}'; keep the source unit or pass round_ok=True to round toward the earlier tick"
            ),
            TickError::Capacity => format!(
                "date exceeds the capacity of '{unit}'; keep the source unit or choose a coarser supported unit"
            ),
        });
        self.python(py, entry)
    }
    fn python_parameter(self, py: Python<'_>, entry: &str, parameter: Option<&str>) -> PyErr {
        let message = self.message.into_owned();
        let error = match self.kind {
            Kind::Type => crate::error_context::type_error(message),
            Kind::Value => crate::error_context::value_error(message),
            Kind::Capacity => crate::error_context::overflow(message),
            Kind::Runtime => crate::error_context::runtime(message),
            Kind::Parse => crate::error_context::domain(py, "ParseError", message),
            Kind::Memory => pyo3::exceptions::PyMemoryError::new_err(message),
        };
        if let Some(row) = self.row {
            let location = format!("{}[{row}]", parameter.unwrap_or("data"));
            crate::error_context::location(py, error, entry, &location)
        } else {
            crate::error_context::location(py, error, entry, parameter.unwrap_or("arguments"))
        }
    }
}
