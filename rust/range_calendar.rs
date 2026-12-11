//! Python carrier for prepared calendar frequencies.
pub(crate) use rstimes_core::range_calendar::*;

use crate::epoch::Unit;
use pyo3::prelude::*;

type CalendarMetadata = (&'static str, i64, Vec<(&'static str, i64)>);
#[pyclass(frozen, name = "_RangeFrequency")]
pub(crate) struct Plan {
    pub(crate) frequency: Frequency,
    pub(crate) precision: Unit,
    pub(crate) metadata_scale: i128,
}
impl From<TextFrequency> for Plan {
    fn from(parsed: TextFrequency) -> Self {
        Self {
            frequency: parsed.frequency,
            precision: parsed.precision,
            metadata_scale: parsed.metadata_scale,
        }
    }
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

    #[getter]
    fn fixed_metadata_scale(&self) -> i128 {
        self.metadata_scale
    }

    fn with_inferred_precision(&self) -> Self {
        Self {
            frequency: self.frequency.clone(),
            precision: Unit::Second,
            metadata_scale: self.metadata_scale,
        }
    }

    #[getter]
    fn calendar_metadata(&self) -> Option<CalendarMetadata> {
        let (class, kwargs) = match self.frequency.kind {
            Kind::Fixed(_) => return None,
            Kind::Days => ("Day", vec![]),
            Kind::Week(weekday) => (
                "Week",
                weekday.map(|v| ("weekday", v)).into_iter().collect(),
            ),
            Kind::Business { custom: false } => ("BusinessDay", vec![]),
            Kind::Business { custom: true } => ("CustomBusinessDay", vec![]),
            Kind::Boundary {
                stride,
                anchor,
                start,
                business,
            } => match (stride, start, business) {
                (1, true, false) => ("MonthBegin", vec![]),
                (1, false, false) => ("MonthEnd", vec![]),
                (1, true, true) => ("BusinessMonthBegin", vec![]),
                (1, false, true) => ("BusinessMonthEnd", vec![]),
                (3, true, false) => ("QuarterBegin", vec![("startingMonth", anchor)]),
                (3, false, false) => ("QuarterEnd", vec![("startingMonth", anchor)]),
                (3, true, true) => ("BQuarterBegin", vec![("startingMonth", anchor)]),
                (3, false, true) => ("BQuarterEnd", vec![("startingMonth", anchor)]),
                (12, true, false) => ("YearBegin", vec![("month", anchor)]),
                (12, false, false) => ("YearEnd", vec![("month", anchor)]),
                (12, true, true) => ("BYearBegin", vec![("month", anchor)]),
                (12, false, true) => ("BYearEnd", vec![("month", anchor)]),
                _ => return None,
            },
            Kind::CustomBusinessMonth { start } => (
                if start {
                    "CustomBusinessMonthBegin"
                } else {
                    "CustomBusinessMonthEnd"
                },
                vec![],
            ),
            Kind::Semi { start, day } => (
                if start {
                    "SemiMonthBegin"
                } else {
                    "SemiMonthEnd"
                },
                vec![("day_of_month", day)],
            ),
            Kind::WeekOfMonth {
                weekday,
                week,
                last: false,
            } => ("WeekOfMonth", vec![("weekday", weekday), ("week", week)]),
            Kind::WeekOfMonth {
                weekday,
                last: true,
                ..
            } => ("LastWeekOfMonth", vec![("weekday", weekday)]),
        };
        Some((class, self.frequency.n, kwargs))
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
