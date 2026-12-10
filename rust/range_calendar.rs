//! Python carrier for prepared calendar frequencies.
pub(crate) use rstimes_core::range_calendar::*;

use crate::epoch::Unit;
use pyo3::prelude::*;
#[pyclass(frozen, name = "_RangeFrequency")]
pub(crate) struct Plan {
    pub(crate) frequency: Frequency,
    pub(crate) precision: Unit,
}
#[pymethods]
impl Plan {
    #[getter]
    fn rounding_step(&self) -> Option<i128> {
        match self.frequency.kind {
            Kind::Fixed(value) => Some(value),
            Kind::Days => Some(i128::from(self.frequency.n) * 86_400_000_000_000),
            _ => None,
        }
    }
    #[getter]
    pub(crate) fn tick(&self) -> Option<i128> {
        if let Kind::Fixed(value) = self.frequency.kind {
            Some(value)
        } else {
            None
        }
    }
}

impl Plan {
    pub(crate) fn required_unit(&self) -> Unit {
        let fraction = match self.frequency.kind {
            Kind::Fixed(value) => value,
            _ => self.frequency.offset,
        };
        self.precision.max(crate::precision::quantum_unit(fraction))
    }
}
