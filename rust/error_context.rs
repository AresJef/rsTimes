//! Failure-only ownership and context at the Rust/Python boundary.
//!
//! Native scanners/calendars keep their Result types. At a Python adapter, an
//! error created by this library is marked at its creation site. A callback
//! failure is explicitly external instead, even when it raises ParseError.
//! This does not infer origin from an exception class or message. Successful
//! calls create no error state, preview, Python container or extra reference.
use pyo3::PyErrArguments;
use pyo3::exceptions::{
    PyException, PyMemoryError, PyOverflowError, PyRuntimeError, PyTypeError, PyValueError,
};
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::PyString;

static HELPERS: PyOnceLock<[Py<PyAny>; 7]> = PyOnceLock::new();

#[cfg(test)]
fn test_module(py: Python<'_>) -> PyResult<Bound<'_, PyModule>> {
    // Concurrent cache candidates must never share a sys.modules dictionary.
    let module = PyModule::new(py, "_rstimes_error_tests")?;
    py.run(
        pyo3::ffi::c_str!(include_str!("../src/rstimes/errors.py")),
        Some(&module.dict()),
        None,
    )?;
    Ok(module)
}

/// Prepare callback-capable helper lookups before publishing the shared cache.
fn helper<'py>(py: Python<'py>, index: usize) -> PyResult<&'py Bound<'py, PyAny>> {
    let helpers = crate::python_cache::get_or_prepare(&HELPERS, py, || {
        #[cfg(not(test))]
        let module = py.import("rstimes.errors")?;
        // The Rust-only CI job runs before building a wheel. Exercise the
        // actual inline helpers without importing a stale installed extension.
        #[cfg(test)]
        let module = test_module(py)?;
        Ok::<_, PyErr>([
            module.getattr("_own_error")?.unbind(),
            module.getattr("_external_error")?.unbind(),
            module.getattr("_argument_error")?.unbind(),
            module.getattr("_location_error")?.unbind(),
            module.getattr("_binary_error")?.unbind(),
            module.getattr("_preview")?.unbind(),
            module.getattr("_critical")?.unbind(),
        ])
    })?;
    Ok(helpers[index].bind(py))
}

/// Tag a library failure at the known origin, not by its Python category.
#[cold]
#[inline(never)]
pub(crate) fn own(error: PyErr) -> PyErr {
    Python::attach(
        |py| match helper(py, 0).and_then(|f| f.call1((error.value(py),))) {
            Ok(_) => error,
            Err(secondary) => secondary,
        },
    )
}

/// Keep an exception crossing an actual user/third-party callback boundary.
#[cold]
#[inline(never)]
pub(crate) fn external(error: PyErr) -> PyErr {
    Python::attach(|py| {
        if fast_critical(py, &error) {
            return error;
        }
        match helper(py, 1).and_then(|f| f.call1((error.value(py),))) {
            Ok(_) => error,
            Err(secondary) => secondary,
        }
    })
}

/// No helper calls or explanatory arguments are needed for exits or memory failure.
fn fast_critical(py: Python<'_>, error: &PyErr) -> bool {
    !error.is_instance_of::<PyException>(py) || error.is_instance_of::<PyMemoryError>(py)
}

/// Used only where an optional capability may legitimately decline ordinary failure.
pub(crate) fn critical(py: Python<'_>, error: &PyErr) -> PyResult<bool> {
    if fast_critical(py, error) {
        return Ok(true);
    }
    helper(py, 6)?.call1((error.value(py),))?.extract()
}

/// Add only the outer call's known context; never reconstruct a callback error.
#[cold]
#[inline(never)]
pub(crate) fn argument(
    py: Python<'_>,
    error: PyErr,
    entry: &str,
    parameter: &str,
    value: &Bound<'_, PyAny>,
) -> PyErr {
    if fast_critical(py, &error) {
        return error;
    }
    match helper(py, 2).and_then(|f| f.call1((error.value(py), entry, parameter, value))) {
        Ok(value) => PyErr::from_value(value),
        Err(secondary) => secondary,
    }
}

/// Create one owned TypeError at a known unsupported-type check.
#[cold]
#[inline(never)]
pub(crate) fn type_error<A: PyErrArguments + Send + Sync + 'static>(args: A) -> PyErr {
    own(PyTypeError::new_err(args))
}
/// Create one owned ValueError at a known invalid-value check.
#[cold]
#[inline(never)]
pub(crate) fn value_error<A: PyErrArguments + Send + Sync + 'static>(args: A) -> PyErr {
    own(PyValueError::new_err(args))
}
/// Create one owned OverflowError for a genuine representability failure.
#[cold]
#[inline(never)]
pub(crate) fn overflow<A: PyErrArguments + Send + Sync + 'static>(args: A) -> PyErr {
    own(PyOverflowError::new_err(args))
}
/// Report an internal invariant without presenting it as bad user input.
#[cold]
#[inline(never)]
pub(crate) fn runtime<A: PyErrArguments + Send + Sync + 'static>(args: A) -> PyErr {
    own(PyRuntimeError::new_err(args))
}

/// Create one domain exception for a native failure at its Python adapter.
#[cold]
#[inline(never)]
pub(crate) fn domain(py: Python<'_>, name: &str, message: String) -> PyErr {
    create_domain(py, name, message, None)
}

/// Only an explicitly controlled translation receives a new cause relationship.
#[cold]
#[inline(never)]
pub(crate) fn caused_domain(py: Python<'_>, name: &str, message: String, cause: PyErr) -> PyErr {
    create_domain(py, name, message, Some(cause))
}

/// Construct a single domain failure, retaining a deliberately translated cause.
#[cold]
#[inline(never)]
fn create_domain(py: Python<'_>, name: &str, message: String, cause: Option<PyErr>) -> PyErr {
    match py
        .import("rstimes.errors")
        .and_then(|m| m.getattr(name))
        .and_then(|c| c.call1((message,)))
        .map_err(external)
    {
        Ok(value) => {
            let error = PyErr::from_value(value);
            if let Err(secondary) = helper(py, 0).and_then(|f| f.call1((error.value(py),))) {
                return secondary;
            }
            if let Some(cause) = cause {
                error.set_cause(py, Some(cause));
            }
            error
        }
        Err(secondary) => secondary,
    }
}

/// A C API error came from the called Python operation, not our constructors.
#[cold]
#[inline(never)]
pub(crate) fn fetch(py: Python<'_>) -> PyErr {
    external(PyErr::fetch(py))
}

/// The input slot may have been removed by a callback; only its index is known.
#[cold]
#[inline(never)]
pub(crate) fn location(py: Python<'_>, error: PyErr, entry: &str, parameter: &str) -> PyErr {
    if fast_critical(py, &error) {
        return error;
    }
    match helper(py, 3).and_then(|f| f.call1((error.value(py), entry, parameter))) {
        Ok(value) => PyErr::from_value(value),
        Err(secondary) => secondary,
    }
}

/// Both numeric-slot operands are retained by CPython throughout the callback.
#[cold]
#[inline(never)]
pub(crate) fn binary(
    py: Python<'_>,
    error: PyErr,
    entry: &str,
    left: &Bound<'_, PyAny>,
    right: &Bound<'_, PyAny>,
) -> PyErr {
    if fast_critical(py, &error) {
        return error;
    }
    match helper(py, 4).and_then(|f| f.call1((error.value(py), entry, left, right))) {
        Ok(value) => PyErr::from_value(value),
        Err(secondary) => secondary,
    }
}

/// Format only a failing builtin value; custom display methods are never called.
pub(crate) fn preview(value: &Bound<'_, PyAny>) -> PyResult<String> {
    helper(value.py(), 5)?.call1((value,))?.extract()
}

/// Bound a native string before creating the Python fragment used for escaping.
pub(crate) fn text_preview(py: Python<'_>, value: &str) -> PyResult<String> {
    let length = value.chars().count();
    let fragment: String = value.chars().take(96).collect();
    helper(py, 5)?.call1((fragment, length))?.extract()
}

pub(crate) use rstimes_core::error::native_text_preview;

/// Complete a native UTF8 row error without copying its whole text into Python.
#[cold]
#[inline(never)]
pub(crate) fn text_item(
    py: Python<'_>,
    error: PyErr,
    entry: &str,
    index: usize,
    value: &str,
) -> PyErr {
    text_item_in(py, error, entry, "data", index, value)
}

#[cold]
#[inline(never)]
pub(crate) fn text_item_in(
    py: Python<'_>,
    error: PyErr,
    entry: &str,
    group: &str,
    index: usize,
    value: &str,
) -> PyErr {
    match critical(py, &error) {
        Ok(true) => return error,
        Err(secondary) => return secondary,
        Ok(false) => {}
    }
    let parameter = format!("{group}[{index}]");
    match text_preview(py, value).and_then(|preview| {
        helper(py, 2)?.call1((
            error.value(py),
            entry,
            parameter,
            py.None(),
            true,
            preview,
            (group, index),
        ))
    }) {
        Ok(value) => PyErr::from_value(value),
        Err(secondary) => secondary,
    }
}

/// Known parameter binding failures need no fallible type-name fallback.
#[cold]
#[inline(never)]
pub(crate) fn expected_type(
    value: &Bound<'_, PyAny>,
    entry: &str,
    parameter: &str,
    allowed: &str,
) -> PyErr {
    argument(
        value.py(),
        type_error(format!("must be {allowed}")),
        entry,
        parameter,
        value,
    )
}

/// Build an element position only after ruling out a critical exception.
pub(crate) fn item(
    py: Python<'_>,
    error: PyErr,
    entry: &str,
    group: &str,
    index: usize,
    value: Option<&Bound<'_, PyAny>>,
    reading: bool,
) -> PyErr {
    match critical(py, &error) {
        Ok(true) => return error,
        Err(secondary) => return secondary,
        Ok(false) => {}
    }
    let parameter = if reading {
        format!("reading {group}[{index}]")
    } else {
        format!("{group}[{index}]")
    };
    let annotated = match value {
        Some(value) => helper(py, 2).and_then(|f| {
            f.call1((
                error.value(py),
                entry,
                parameter,
                value,
                true,
                py.None(),
                (group, index),
            ))
        }),
        None => {
            helper(py, 3).and_then(|f| f.call1((error.value(py), entry, parameter, (group, index))))
        }
    };
    match annotated {
        Ok(value) => PyErr::from_value(value),
        Err(secondary) => secondary,
    }
}

/// A metadata setter's name is known, but displaying its object is unnecessary.
pub(crate) fn attribute(
    py: Python<'_>,
    error: PyErr,
    entry: &str,
    name: &Bound<'_, PyAny>,
) -> PyErr {
    match critical(py, &error) {
        Ok(true) => return error,
        Err(secondary) => return secondary,
        Ok(false) => {}
    }
    match preview(name) {
        Ok(name) => location(py, error, entry, &format!("state.slots[{name}]")),
        Err(secondary) => secondary,
    }
}

/// Bind a host-independent failure to the existing Python error classes.
#[cold]
pub(crate) fn core_error(error: rstimes_core::error::CoreError) -> PyErr {
    use rstimes_core::error::CoreError;
    match error {
        CoreError::Type(message) => type_error(message.into_owned()),
        CoreError::Value(message) => value_error(message.into_owned()),
        CoreError::Overflow(message) => overflow(message.into_owned()),
        CoreError::Parse(message) => {
            Python::attach(|py| domain(py, "ParseError", message.into_owned()))
        }
        CoreError::Config(message) => {
            Python::attach(|py| domain(py, "ConfigError", message.into_owned()))
        }
        CoreError::Capacity(message) => overflow(message.into_owned()),
        CoreError::Runtime(message) => runtime(message.into_owned()),
    }
}

#[cold]
pub(crate) fn boundary_count_error(error: crate::boundary_count::Error) -> PyErr {
    match error {
        crate::boundary_count::Error::Value(message) => crate::error_context::value_error(message),
        crate::boundary_count::Error::Capacity(message) => crate::error_context::overflow(message),
    }
}

#[cold]
pub(crate) fn calendar_query_error(error: crate::calendar_query::Error) -> PyErr {
    match error {
        crate::calendar_query::Error::Capacity(message) => crate::error_context::overflow(message),
        crate::calendar_query::Error::Internal(message) => crate::error_context::runtime(message),
    }
}

#[cold]
pub(crate) fn period_error(error: crate::period::Error) -> PyErr {
    match error {
        crate::period::Error::Value(message) => crate::error_context::value_error(message),
        crate::period::Error::Capacity(message) => crate::error_context::overflow(message),
        crate::period::Error::Internal(message) => crate::error_context::runtime(message),
    }
}

#[cold]
pub(crate) fn range_generate_error(error: crate::range_generate::Error) -> PyErr {
    match error {
        crate::range_generate::Error::Value(message) => crate::error_context::value_error(message),
        crate::range_generate::Error::Capacity(message) => crate::error_context::overflow(message),
    }
}

/// Decode a native string without invoking subclass display hooks on encoding failure.
#[inline]
pub(crate) fn argument_text<'a>(
    text: &'a Bound<'_, pyo3::types::PyString>,
    parameter: &str,
) -> PyResult<&'a str> {
    match text.to_str() {
        Ok(value) => Ok(value),
        Err(error) if error.is_instance_of::<pyo3::exceptions::PyUnicodeEncodeError>(text.py()) => {
            let translated = value_error("contains an unpaired surrogate");
            translated.set_cause(text.py(), Some(error));
            Err(unicode_argument(text, translated, "", parameter))
        }
        Err(error) => Err(error),
    }
}

#[cold]
pub(crate) fn unicode_preview(text: &Bound<'_, PyString>) -> PyResult<String> {
    preview_string(text)?.extract()
}

#[cold]
fn preview_string<'py>(text: &Bound<'py, PyString>) -> PyResult<Bound<'py, PyString>> {
    use crate::parser::text::{CharacterRead, TextView, unicode};
    let py = text.py();
    let view = TextView::new(text);
    let fragment;
    let bounded = if view.len() <= 96 && text.is_exact_instance_of::<PyString>() {
        text
    } else {
        fragment = unicode(py, &CharacterRead::range(&view, 0, view.len().min(96)))?;
        &fragment
    };
    Ok(helper(py, 5)?
        .call1((bounded, view.len()))?
        .cast_into::<PyString>()?)
}

/// Supply a bounded builtin fragment even when the source overrides display hooks.
#[cold]
pub(crate) fn unicode_argument(
    text: &Bound<'_, pyo3::types::PyString>,
    error: PyErr,
    entry: &str,
    parameter: &str,
) -> PyErr {
    let py = text.py();
    if fast_critical(py, &error) {
        return error;
    }
    match preview_string(text).and_then(|preview| {
        helper(py, 2)?.call1((error.value(py), entry, parameter, py.None(), true, preview))
    }) {
        Ok(value) => PyErr::from_value(value),
        Err(secondary) => secondary,
    }
}

#[cold]
#[inline(never)]
pub(crate) fn param_error(reject: crate::numeric::ParamReject) -> PyErr {
    use crate::numeric::ParamReject::*;
    match reject {
        BoolDisallowed => type_error("boolean values are not accepted as numbers"),
        FloatDisallowed => type_error("unsupported floating-point input"),
        TextOrBufferDisallowed => type_error("text and byte buffers are not numeric inputs"),
        UnsupportedType => type_error("an integer is required for index conversion"),
        Overflow => overflow("integer exceeds the supported range"),
        InvalidClosedOption => value_error("expected one of the permitted values"),
        Callback(error) => error,
    }
}

#[cold]
#[inline(never)]
pub(crate) fn from_param_reject(
    py: Python<'_>,
    reject: crate::numeric::ParamReject,
    entry: &str,
    parameter: &str,
    value: &Bound<'_, PyAny>,
    index: Option<usize>,
) -> PyErr {
    let error = param_error(reject);
    match index {
        Some(row) => item(py, error, entry, parameter, row, Some(value), false),
        None => argument(py, error, entry, parameter, value),
    }
}

#[cold]
pub(crate) fn preview_codepoints(py: Python<'_>, points: &[u32]) -> PyResult<String> {
    let fragment = crate::parser::text::unicode(py, &points[..points.len().min(96)])?;
    helper(py, 5)?.call1((fragment, points.len()))?.extract()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn concurrent_helpers_keep_one_ownership_token() -> PyResult<()> {
        Python::initialize();
        let start = std::sync::Barrier::new(4);
        let results = std::thread::scope(|scope| {
            let workers: Vec<_> = (0..4)
                .map(|_| {
                    scope.spawn(|| {
                        start.wait();
                        Python::attach(|py| {
                            // Exercise preparation even when another test warmed HELPERS.
                            let candidate = test_module(py)?;
                            let error = value_error("invalid unit");
                            assert!(error.get_type(py).is(py.get_type::<PyValueError>()));
                            let globals = helper(py, 0)?.getattr("__globals__")?;
                            let token = globals.get_item("_OWN_TOKEN")?;
                            let origin = error
                                .value(py)
                                .getattr(globals.get_item("_ORIGIN_KEY")?.cast::<PyString>()?)?;
                            assert!(origin.get_item(0)?.is(&token));
                            assert!(
                                !py.import("sys")?
                                    .getattr("modules")?
                                    .contains("_rstimes_error_tests")?
                            );
                            Ok((candidate.unbind(), globals.unbind(), token.unbind()))
                        })
                    })
                })
                .collect();
            workers
                .into_iter()
                .map(|worker| worker.join().unwrap())
                .collect::<PyResult<Vec<_>>>()
        })?;
        Python::attach(|py| {
            for (i, (candidate, globals, token)) in results.iter().enumerate() {
                for (other, _, _) in &results[..i] {
                    assert!(!candidate.is(other));
                }
                assert!(globals.is(&results[0].1));
                assert!(token.is(&results[0].2));
                assert!(globals.bind(py).get_item("_OWN_TOKEN")?.is(token));
            }
            Ok(())
        })
    }

    #[test]
    fn preview_bounds_before_unicode_construction() -> PyResult<()> {
        Python::initialize();
        Python::attach(|py| {
            let mut points = [0x61; 1000];
            points[0] = 0xd800;
            points[96] = u32::MAX;
            let text = preview_codepoints(py, &points)?;
            assert!(text.starts_with("'\\ud800"));
            assert!(text.ends_with("(length 1000)"));
            assert!(text.len() <= 120);
            Ok(())
        })
    }
}
