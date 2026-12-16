//! Calendar fields, name queries and predicates.

use super::fields::parts;
use super::inputs::Integer;
use crate::opcodes as op;
use pyo3::prelude::*;
use pyo3::types::PyDateAccess;
use pyo3::types::PyDateTime;

/// Query immutable default month/weekday vocabulary, without Python Configs.
#[inline]
pub(crate) fn lookup_selector(py: Python<'_>, token: &str, weekday: bool) -> PyResult<i32> {
    let value = lookup_default_name(token, weekday);
    if value < 0 {
        Err(crate::error_context::value_error(format!(
            "unknown {} name {}",
            if weekday { "weekday" } else { "month" },
            crate::error_context::text_preview(py, token)?,
        )))
    } else {
        Ok(value)
    }
}

/// Query the shared immutable default vocabulary without converting each name.
pub(crate) fn lookup_default_name(token: &str, weekday: bool) -> i32 {
    crate::parser::config::default_calendar_name(token, weekday)
}

/// Match a real Unicode name or integer selector against stored calendar fields.
/// Native dispatch avoids a second Python type test; fake displayed classes
/// never authorize name handling or change the existing integer protocol.
#[pyfunction]
pub(super) fn _pydt_name_matches(
    value: &Bound<'_, PyDateTime>,
    token: &Bound<'_, PyAny>,
    weekday: bool,
) -> PyResult<bool> {
    // One real Unicode check accepts genuine subclasses without consulting a
    // displayed __class__. A non-string keeps the original integer protocol.
    let token = match token.cast::<pyo3::types::PyString>() {
        Ok(text) => text.to_str()?,
        Err(_) => {
            return _pydt_matches(
                value,
                if weekday {
                    op::QUERY_IS_WEEKDAY
                } else {
                    op::QUERY_IS_MONTH
                },
                token.extract()?,
            );
        }
    };
    let actual = if weekday {
        (crate::calendar::ordinal(
            i64::from(value.get_year()),
            i64::from(value.get_month()),
            i64::from(value.get_day()),
        ) - 1)
            % 7
    } else {
        i64::from(value.get_month())
    };
    let selected = lookup_selector(value.py(), token, weekday).map_err(|error| {
        crate::error_context::location(
            value.py(),
            error,
            "",
            if weekday { "weekday" } else { "month" },
        )
    })?;
    Ok(actual == i64::from(selected))
}

/// Read one ISO calendar field without allocating the complete Python result.
#[pyfunction]
pub(super) fn _pydt_iso(value: &Bound<'_, PyDateTime>, year_field: bool) -> PyResult<i64> {
    let year = i64::from(value.get_year());
    let ordinal = crate::calendar::ordinal(
        year,
        i64::from(value.get_month()),
        i64::from(value.get_day()),
    );
    // Native datetime fields already enforce1..9999, so January1 fits ordinal.
    let start = crate::calendar::ordinal(year, 1, 1);
    let iso = crate::calendar_query::iso_from_start(year, ordinal, start)
        .map_err(crate::error_context::calendar_query_error)?;
    Ok(iso[usize::from(!year_field)])
}

/// Read the year position directly for the readonly Python property.
#[pyfunction]
pub(super) fn _pydt_day_of_year(value: &Bound<'_, PyAny>) -> PyResult<i64> {
    let date = value.cast::<PyDateTime>().map_err(|error| {
        crate::error_context::argument(
            value.py(),
            error.into(),
            "Pydt.day_of_year",
            "arguments",
            value,
        )
    })?;
    let year = i64::from(date.get_year());
    Ok(crate::calendar::day_of_year(
        year,
        i64::from(date.get_month()),
        i64::from(date.get_day()),
    ))
}

/// Read month capacity without a Python property function frame.
#[pyfunction]
pub(super) fn _pydt_days_in_month(value: &Bound<'_, PyAny>) -> PyResult<i64> {
    let date = value.cast::<PyDateTime>().map_err(|error| {
        crate::error_context::argument(
            value.py(),
            error.into(),
            "Pydt.days_in_month",
            "arguments",
            value,
        )
    })?;
    Ok(crate::calendar::days_in_month(
        i64::from(date.get_year()),
        i64::from(date.get_month()),
    ))
}

/// Read leap status without a Python property function frame.
#[pyfunction]
pub(super) fn _pydt_is_leap_year(value: &Bound<'_, PyAny>) -> PyResult<bool> {
    let date = value.cast::<PyDateTime>().map_err(|error| {
        crate::error_context::argument(
            value.py(),
            error.into(),
            "Pydt.is_leap_year",
            "arguments",
            value,
        )
    })?;
    Ok(crate::calendar::leap(i64::from(date.get_year())))
}

/// Read calendar facts from the same Gregorian helpers used by Delta and Parser.
#[pyfunction]
pub(super) fn _pydt_calendar(value: &Bound<'_, PyDateTime>, query: u8) -> PyResult<i64> {
    let [year, month, day, ..] = parts(value);
    crate::calendar_query::field_fact(
        query,
        [year, month, day],
        || Ok(crate::calendar::ordinal(year, month, day)),
        None,
    )
    .map_err(|error| match error {
        crate::calendar_query::Error::Internal(_) => {
            crate::error_context::runtime("unknown Pydt calendar query")
        }
        other => crate::error_context::calendar_query_error(other),
    })
}

/// Count Gregorian leap years in the half-open interval between two years.
#[pyfunction]
pub(super) fn _pydt_leaps(value: &Bound<'_, PyDateTime>, year: Integer) -> PyResult<i64> {
    if !(1..=9999).contains(&year.0) {
        return Err(crate::error_context::value_error("year must be in 1..9999"));
    }
    use crate::calendar_query::leap_count;
    // Both years are within datetime's checked 1..=9999 range.
    Ok((leap_count(i64::from(value.get_year())) - leap_count(year.0)).abs() as i64)
}

/// Return calendar predicates directly without an intermediate Python integer.
#[pyfunction]
pub(super) fn _pydt_flag(value: &Bound<'_, PyDateTime>, query: u8) -> PyResult<bool> {
    let year = i64::from(value.get_year());
    match query {
        op::QUERY_IS_LEAP_YEAR => Ok(crate::calendar::leap(year)),
        op::QUERY_IS_LONG_YEAR => crate::calendar_query::long_year(year)
            .map_err(crate::error_context::calendar_query_error),
        _ => Err(crate::error_context::runtime("unknown Pydt boolean query")),
    }
}

/// Test integer calendar fields with the frozen convenience conversion.
#[pyfunction]
pub(super) fn _pydt_matches(
    value: &Bound<'_, PyDateTime>,
    query: u8,
    expected: Integer,
) -> PyResult<bool> {
    let actual = match query {
        op::QUERY_IS_YEAR => i64::from(value.get_year()),
        op::QUERY_IS_QUARTER => _pydt_calendar(value, op::QUERY_QUARTER)?,
        op::QUERY_IS_DAY => i64::from(value.get_day()),
        op::QUERY_IS_MONTH => i64::from(value.get_month()),
        op::QUERY_IS_WEEKDAY => _pydt_calendar(value, op::QUERY_WEEKDAY)?,
        _ => return Err(crate::error_context::runtime("unknown calendar field")),
    };
    Ok(actual == expected.0)
}
