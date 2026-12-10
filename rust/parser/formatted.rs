//! Python input, context and error adapters for compiled strptime.
use super::{
    config::FormatRules,
    text::{TextView, UNICODE},
};
use crate::epoch::{Parsed, Unit, Zone};
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyString};
use rstimes_core::parser::formatted::{
    Format as NativeFormat, FormatError, FormattedZone, read_native,
};
use std::collections::HashMap;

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
    pub(crate) fn into_epoch(self) -> PyResult<Parsed> {
        let [y, m, d, h, mi, s, us] = self.fields;
        let ordinal =
            crate::calendar::checked_ordinal(y, m, d).map_err(crate::error_context::overflow)?;
        Ok(Parsed {
            nanos: (i128::from(ordinal) - 719_163) * 86_400_000_000_000
                + ((i128::from(h) * 60 + i128::from(mi)) * 60 + i128::from(s)) * 1_000_000_000
                + i128::from(us) * 1000
                + i128::from(self.tail),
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
    let input = view.range(0, view.len());
    let parsed = read_native(&context.format.native, &context.rules, &input, UNICODE)
        .map_err(|error| python_error(error, text, context.format.native.label()))?;
    let zone = match parsed.zone {
        FormattedZone::Naive => Zone::Naive,
        FormattedZone::Offset(value) => Zone::Offset(value),
        FormattedZone::Region(value) => Zone::Object(
            value
                .object
                .as_ref()
                .ok_or_else(|| {
                    crate::error_context::value_error(
                        "registered %Z region is unavailable; restore its timezone data",
                    )
                })?
                .clone_ref(text.py()),
        ),
    };
    Ok(Output {
        fields: parsed.fields,
        tail: parsed.tail,
        zone,
    })
}

fn python_error(error: FormatError, text: &Bound<'_, PyString>, format: &[u32]) -> PyErr {
    match error {
        FormatError::Mismatch => mismatch(text, format),
        FormatError::Value(message) => crate::error_context::value_error(message),
        FormatError::Overflow(message) => crate::error_context::overflow(message),
        FormatError::Runtime(message) => crate::error_context::runtime(message),
    }
}

fn mismatch(text: &Bound<'_, PyString>, fmt: &[u32]) -> PyErr {
    let description = (|| -> PyResult<String> {
        let value = crate::error_context::preview(text.as_any())?;
        let points = &fmt[..fmt.len().min(120)];
        let ordinary: Option<String> = points.iter().map(|&point| char::from_u32(point)).collect();
        let label = if let Some(format) = ordinary {
            // Retain the existing Rust-quoted diagnostic for ordinary formats.
            format!("{format:?}")
        } else {
            let format = super::text::unicode(text.py(), points)?;
            crate::error_context::preview(format.as_any())?
        };
        Ok(format!("time data {value} does not match format {label}"))
    })();
    match description {
        Ok(message) => crate::error_context::value_error(message),
        Err(error) => error,
    }
}

pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(_strptime_compile, module)?)
}
