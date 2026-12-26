//! Python input, context and error adapters for compiled strptime.
use super::zones::RegisteredZone;
use super::{
    config::FormatRules,
    text::{TextView, UNICODE},
};
use crate::epoch::{Parsed, Unit, Zone};
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyString};
use rstimes_core::parser::formatted::{
    Format as NativeFormat, FormatError, FormatReader, FormattedZone, NativeOutput,
};
use std::collections::HashMap;
use std::sync::Arc;

/// Python handle owning the pure strptime program.
#[pyclass(frozen, skip_from_py_object, name = "_StrptimeFormat")]
pub(crate) struct Format {
    pub(crate) native: NativeFormat,
}

#[pymethods]
impl Format {
    #[getter]
    fn needs_locale(&self) -> bool {
        self.native.needs_locale()
    }
}

#[pyfunction]
#[pyo3(signature=(fmt,templates=None,words=None))]
fn _strptime_compile(
    fmt: &Bound<'_, PyString>,
    templates: Option<&Bound<'_, PyDict>>,
    words: Option<&Bound<'_, PyDict>>,
) -> PyResult<Format> {
    let view = TextView::new(fmt);
    let label = view.range(0, view.len());
    let templates = templates
        .map(|v| v.extract::<HashMap<String, String>>())
        .transpose()?;
    // Compile first so directive failures retain precedence over word extraction.
    let words = || -> PyResult<_> {
        let mut result = HashMap::new();
        if let Some(words) = words {
            for (key, values) in words.iter() {
                let key = key.extract::<String>()?;
                let code = key
                    .chars()
                    .next()
                    .ok_or_else(|| crate::error_context::runtime("empty system word namespace"))?;
                result.insert(code, values.extract::<Vec<(String, i32)>>()?);
            }
        }
        Ok(result)
    };
    let mut native = NativeFormat::compile(label, templates.as_ref(), UNICODE)
        .map_err(crate::error_context::core_error)?;
    native.set_system_words(words()?);
    Ok(Format { native })
}

/// One call's current rules; scalar and complete column parsers share it.
pub(crate) struct Context<'a> {
    format: &'a Format,
    rules: FormatRules,
}

impl<'a> Context<'a> {
    /// Prepare shared ownership once, without caching user word meanings by identity.
    pub(crate) fn prepare(format: &'a Format, cfg: Option<&Bound<'_, PyAny>>) -> PyResult<Self> {
        if format.native.needs_locale() {
            return Err(crate::error_context::value_error(
                "this format requires prepared LC_TIME templates",
            ));
        }
        Ok(Self {
            format,
            rules: FormatRules::prepare(cfg)?,
        })
    }
}

/// Finished local fields, retaining native timezone metadata and submicroseconds.
pub(crate) struct Output {
    pub(crate) fields: [i64; 7],
    pub(crate) tail: i64,
    pub(crate) zone: Zone,
}
impl Output {
    /// Convert local fields to integer coordinates before the container's policy.
    #[inline(always)]
    pub(crate) fn into_epoch(self) -> PyResult<Parsed> {
        Ok(Parsed {
            nanos: rstimes_core::civil::fields_nanos(self.fields, self.tail)
                .map_err(crate::error_context::overflow)?,
            unit: if self.tail == 0 {
                Unit::Microsecond
            } else {
                Unit::Nanosecond
            },
            zone: self.zone,
        })
    }
}

/// Read with the CPython character view and convert only the completed result
/// and error at the existing public boundary. No worker calls this adapter.
pub(crate) fn read(context: &Context<'_>, text: &Bound<'_, PyString>) -> PyResult<Output> {
    let view = TextView::new(text);
    let parsed =
        FormatReader::new(&context.format.native, UNICODE).read_view(&context.rules, &view);
    finish_text(text.py(), parsed, context.format, || {
        crate::error_context::preview(text.as_any())
    })
}

/// Resolve host zones and construct diagnostics only after the native read.
#[inline(always)]
pub(crate) fn finish_text(
    py: Python<'_>,
    parsed: Result<NativeOutput<Arc<RegisteredZone>>, FormatError>,
    format: &Format,
    preview: impl FnOnce() -> PyResult<String>,
) -> PyResult<Output> {
    let parsed = parsed.map_err(|error| format_error(py, error, format, preview))?;
    let zone = match parsed.zone {
        FormattedZone::Naive => Zone::Naive,
        FormattedZone::Offset(value) => Zone::Offset(value),
        FormattedZone::Region(region) => Zone::Object(
            region
                .object
                .as_ref()
                .ok_or_else(|| {
                    crate::error_context::value_error(
                        "registered %Z region is unavailable; restore its timezone data",
                    )
                })?
                .clone_ref(py),
        ),
    };
    Ok(Output {
        fields: parsed.fields,
        tail: parsed.tail,
        zone,
    })
}

#[cold]
fn format_error(
    py: Python<'_>,
    error: FormatError,
    format: &Format,
    preview: impl FnOnce() -> PyResult<String>,
) -> PyErr {
    match error {
        FormatError::Parse(message) => {
            let description = || -> PyResult<String> {
                let value = preview()?;
                let label = format.native.label();
                let points = &label[..label.len().min(120)];
                let ordinary: Option<String> =
                    points.iter().map(|&point| char::from_u32(point)).collect();
                let label = match ordinary {
                    Some(label) => format!("{label:?}"),
                    None => crate::error_context::preview(
                        crate::parser::text::unicode(py, points)?.as_any(),
                    )?,
                };
                Ok(format!(
                    "time data {value} does not match format {label}: {message}"
                ))
            };
            description().map_or_else(
                |error| error,
                |message| crate::error_context::domain(py, "ParseError", message),
            )
        }
        FormatError::Format(message) => crate::error_context::value_error(message),
        FormatError::Overflow(message) => crate::error_context::overflow(message),
        FormatError::Runtime(message) => crate::error_context::runtime(message),
    }
}

pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(_strptime_compile, module)?)
}
