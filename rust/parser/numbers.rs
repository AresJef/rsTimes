//! Independent numeric text grammars, without date fields or Python callbacks.
use super::text::{CharacterRead, TextView};
use pyo3::Borrowed;
use pyo3::exceptions::PyMemoryError;
use pyo3::prelude::*;
use pyo3::types::{PyInt, PyString};

/// Prepare an option once and add its exact public context only on failure.
struct Flag<const FLOAT: bool, const GROUP: bool>(bool);
impl<'a, 'py, const FLOAT: bool, const GROUP: bool> FromPyObject<'a, 'py> for Flag<FLOAT, GROUP> {
    type Error = PyErr;
    fn extract(value: Borrowed<'a, 'py, PyAny>) -> PyResult<Self> {
        crate::numeric::boolean(&value).map(Self).map_err(|error| {
            crate::error_context::argument(
                value.py(),
                error,
                if FLOAT {
                    "parse_to_float"
                } else {
                    "parse_to_integer"
                },
                if GROUP { "allow_grouping" } else { "strict" },
                &value,
            )
        })
    }
}

use rstimes_core::parser::numbers::{Bytes, Failure, direct_float, floating, integer};

#[cold]
fn failure(py: Python<'_>, entry: &str, token: &Bound<'_, PyAny>, error: Failure) -> PyErr {
    let error = match error {
        Failure::Value(pos, reason) => {
            crate::error_context::value_error(format!("{reason} at position {pos}"))
        }
        Failure::Overflow(pos) => crate::error_context::overflow(format!(
            "numeric value exceeds the supported range at position {pos}"
        )),
        Failure::Memory => {
            return PyMemoryError::new_err("numeric normalization allocation failed");
        }
    };
    crate::error_context::argument(py, error, entry, "token", token)
}

fn text<'a, 'py>(
    py: Python<'py>,
    token: &'a Bound<'py, PyAny>,
    entry: &str,
) -> PyResult<&'a Bound<'py, PyString>> {
    token.cast::<PyString>().map_err(|_| {
        crate::error_context::argument(
            py,
            crate::error_context::type_error("must be a string"),
            entry,
            "token",
            token,
        )
    })
}

/// Parse an integer string or extract the first contiguous integer fragment.
///
/// Parameters
/// ----------
/// token : str
///     Text containing ASCII digits with an optional adjacent + or - sign.
/// strict : bool, default True
///     True requires the entire string to match (whitespace is not stripped).
///     False skips a non-numeric prefix and stops at the first non-integer
///     character.
/// allow_grouping : bool, default False
///     Accept consistent dot or comma thousands groups (first group 1..3
///     digits, every following group exactly 3). Malformed groups and
///     decimal/exponent forms raise ValueError even when strict=False.
///
/// Returns
/// -------
/// int
///     Parsed Python integer in [-2**127, 2**127 - 1], with no float
///     conversion.
///
/// Raises
/// ------
/// TypeError
///     token is not a str, or strict/allow_grouping is not a bool.
/// ValueError
///     No ASCII integer is found, grouping is malformed, or strict=True sees
///     extra characters. Empty strings raise ValueError.
/// OverflowError
///     The parsed integer exceeds signed 128-bit range in either mode.
///
/// Examples
/// --------
/// >>> from rstimes import parse_to_integer
/// >>> parse_to_integer("9223372036854775808")
/// 9223372036854775808
/// >>> parse_to_integer("quantity 1.234 items", strict=False, allow_grouping=True)
/// 1234
/// >>> parse_to_integer("12.5", strict=False)
/// 12
#[pyfunction]
#[pyo3(signature=(token, *, strict=Flag::<false, false>(true), allow_grouping=Flag::<false, true>(false)),
text_signature="(token, *, strict=True, allow_grouping=False)")]
fn parse_to_integer<'py>(
    py: Python<'py>,
    token: &Bound<'py, PyAny>,
    strict: Flag<false, false>,
    allow_grouping: Flag<false, true>,
) -> PyResult<Bound<'py, PyInt>> {
    let input = text(py, token, "parse_to_integer")?;
    let view = TextView::new(input);
    let value = if let Some(bytes) = view.byte_slice() {
        if strict.0 && !allow_grouping.0 {
            let sign = usize::from(matches!(bytes.first(), Some(b'+' | b'-')));
            let digits = bytes.len() - sign;
            if (1..=9).contains(&digits) {
                let value = Bytes(bytes).number(sign, digits, 0, 999_999_999);
                if value >= 0 {
                    let signed = if bytes.first() == Some(&b'-') {
                        -value
                    } else {
                        value
                    };
                    return Ok(signed.into_pyobject(py)?);
                }
            }
        }
        integer(&Bytes(bytes), strict.0, allow_grouping.0)
    } else {
        integer(&view, strict.0, allow_grouping.0)
    }
    .map_err(|error| failure(py, "parse_to_integer", token, error))?;
    if let Ok(small) = i64::try_from(value) {
        Ok(small.into_pyobject(py)?)
    } else {
        Ok(value.into_pyobject(py)?)
    }
}

/// Parse a floating-point string or extract the first numeric fragment.
///
/// Parameters
/// ----------
/// token : str
///     Text containing ASCII digits, an optional adjacent + or - sign, a dot
///     or comma decimal separator, and an optional e/E exponent.
/// strict : bool, default True
///     True requires the entire string to match (whitespace is not stripped).
///     False skips a non-numeric prefix and extracts the first complete
///     numeric fragment.
/// allow_grouping : bool, default False
///     Validate three-digit thousands groups without guessing a locale. A
///     single dot or comma is treated as a decimal separator (so "1,234"
///     becomes 1.234); repeated identical marks are thousands groups; mixed
///     marks treat the final mark as decimal and validate preceding groups.
///     Malformed groups raise ValueError in both modes.
///
/// Returns
/// -------
/// float
///     Correctly rounded 64-bit float preserving signed zero and normal
///     underflow.
///
/// Raises
/// ------
/// TypeError
///     token is not a str, or strict/allow_grouping is not a bool.
/// ValueError
///     No ASCII number is found, syntax or grouping is invalid, or
///     strict=True sees extra characters. "nan" and "inf" are rejected.
/// OverflowError
///     The number exceeds the finite 64-bit float range (even when
///     strict=False).
///
/// Examples
/// --------
/// >>> from rstimes import parse_to_float
/// >>> parse_to_float("0.3")
/// 0.3
/// >>> parse_to_float("price 1.234,56 EUR", strict=False, allow_grouping=True)
/// 1234.56
/// >>> parse_to_float("1,234", allow_grouping=True)
/// 1.234
/// >>> parse_to_float("1,234,567", allow_grouping=True)
/// 1234567.0
#[pyfunction]
#[pyo3(signature=(token, *, strict=Flag::<true, false>(true), allow_grouping=Flag::<true, true>(false)),
text_signature="(token, *, strict=True, allow_grouping=False)")]
fn parse_to_float(
    py: Python<'_>,
    token: &Bound<'_, PyAny>,
    strict: Flag<true, false>,
    allow_grouping: Flag<true, true>,
) -> PyResult<f64> {
    let input = text(py, token, "parse_to_float")?;
    let view = TextView::new(input);
    if let Some(bytes) = view.byte_slice() {
        if strict.0
            && !allow_grouping.0
            && let Some(value) = direct_float(bytes)
        {
            return value.map_err(|error| failure(py, "parse_to_float", token, error));
        }
        floating(&Bytes(bytes), strict.0, allow_grouping.0)
    } else {
        floating(&view, strict.0, allow_grouping.0)
    }
    .map_err(|error| failure(py, "parse_to_float", token, error))
}

/// Register the utilities without changing the date grammar or its hot paths.
pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(parse_to_integer, module)?)?;
    module.add_function(wrap_pyfunction!(parse_to_float, module)?)?;
    for name in ["parse_to_integer", "parse_to_float"] {
        module
            .getattr(name)?
            .setattr("__module__", "rstimes.parser")?;
    }
    Ok(())
}
