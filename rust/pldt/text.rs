//! Native String parsing and format adapters share grammar and final assembly.
use super::finish::PythonFailure;
use super::finish::Rows;
use super::zones::{Context, PolicyContext};
use crate::epoch::Unit;
use crate::parser::config::{Configs, FormatRules, NativeRules};
use crate::parser::formatted::{self, Format as PythonFormat};
use crate::parser::native;
use crate::parser::prepared::TextContext;
use crate::parser::text::{CharacterRead, TextView, UNICODE};
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyDict, PyString};
use pyo3_polars::PySeries;
use rstimes_core::parser::formatted::{
    Format, FormatError, FormatReader, FormattedZone, read_native,
};
use rstimes_polars::text::*;
use rstimes_polars::wire::TextData;

/// A compiled structure and immutable recognition data; no Python callbacks.
#[pyclass(frozen, skip_from_py_object, name = "_PldtFormatContext")]
struct FormatContext {
    format: Format,
    rules: NativeRules,
    custom: bool,
}
#[pymethods]
impl FormatContext {
    #[getter]
    fn has_fraction(&self) -> bool {
        self.format.has_fraction()
    }
    #[getter]
    fn has_timezone(&self) -> bool {
        self.format.has_timezone()
    }
    fn plugin_kwargs<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
        #[derive(serde::Serialize)]
        struct Prepared {
            prepared: TextData,
        }
        let kwargs = crate::py_serde::to_dict(
            py,
            &Prepared {
                prepared: TextData {
                    options: native::Options {
                        default: None,
                        yearfirst: None,
                        dayfirst: None,
                        isoformat: false,
                    },
                    strict: false,
                    rules: self.custom.then(|| self.rules.data()),
                },
            },
        )?;
        let bytes = self
            .format
            .encode()
            .map_err(crate::error_context::core_error)?;
        kwargs.set_item("format", PyBytes::new(py, &bytes))?;
        Ok(kwargs)
    }
}
#[pyfunction]
#[pyo3(signature=(format,cfg=None))]
fn _pldt_prepare_format(
    format: PyRef<'_, PythonFormat>,
    cfg: Option<&Bound<'_, PyAny>>,
) -> PyResult<FormatContext> {
    let rules = match cfg.filter(|v| !v.is_none()) {
        Some(value) => {
            let configs = value.cast::<Configs>().map_err(|_| {
                crate::error_context::expected_type(
                    value,
                    "Pldt.strptime",
                    "cfg",
                    "a Configs instance or None",
                )
            })?;
            crate::parser::config::read_rules(configs)?
        }
        None => NativeRules::library(),
    };
    Ok(FormatContext {
        format: format.native.clone(),
        rules,
        custom: cfg.is_some_and(|v| !v.is_none()),
    })
}

#[pyfunction]
fn _pldt_text_needed(source: PySeries) -> PyResult<bool> {
    let values = source.0.str().map_err(super::eager_error)?;
    Ok(values
        .iter()
        .any(|value| value.is_some_and(|value| !missing(value))))
}

#[pyfunction]
#[expect(
    clippy::too_many_arguments,
    reason = "Prepared text roles and late output metadata use one final SDK export"
)]
#[pyo3(signature=(source,target,prepared,format,unit,tz,policy,name=None))]
fn _pldt_text<'py>(
    source: PySeries,
    target: &Bound<'py, PyAny>,
    prepared: Option<PyRef<'_, TextContext>>,
    format: Option<PyRef<'_, FormatContext>>,
    unit: Option<&str>,
    tz: Option<PyRef<'_, Context>>,
    policy: PyRef<'_, PolicyContext>,
    name: Option<&Bound<'py, PyString>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = target.py();
    let requested = super::input::selected(unit)?;
    let (options, rules, strict) = if let Some(context) = prepared.as_ref() {
        (context.options, &context.rules, context.strict)
    } else if let Some(context) = format.as_ref() {
        (
            native::Options {
                default: None,
                yearfirst: None,
                dayfirst: None,
                isoformat: false,
            },
            &context.rules,
            false,
        )
    } else {
        return Err(crate::error_context::runtime("text preparation is missing"));
    };
    let zone = tz.map(|context| context.value.clone());
    let policy = policy.value.clone();
    let format = format.as_ref().map(|context| &context.format);
    let entry = if format.is_some() {
        "Pldt.strptime"
    } else {
        "Pldt.parse"
    };
    let mut result = py
        .detach(move || {
            execute(
                &source.0,
                Run {
                    unicode: UNICODE,
                    prepared: options,
                    rules,
                    strict,
                    format,
                    requested,
                    target: zone.as_ref(),
                    policy,
                    expression: false,
                },
            )
        })
        .map_err(|error| error.python(py, entry))?;
    // Name conversion stays after parsing/unit/localization validation, as in
    // the former post-export rename, without cloning a second Pldt wrapper.
    if let Some(name) = name {
        result.rename(name.to_str()?.into());
    }
    super::export(py, &result, target)
}

// Keep object diagnostics identical to the scalar strptime adapter, including
// isolated surrogates which cannot be represented by a Rust str.
#[cold]
fn object_format_error(error: FormatError, text: &Bound<'_, PyString>, format: &Format) -> PyErr {
    use crate::error_context::{overflow, preview, runtime, value_error};
    match error {
        FormatError::Value(message) => value_error(message),
        FormatError::Overflow(message) => overflow(message),
        FormatError::Runtime(message) => runtime(message),
        FormatError::Mismatch => {
            let description = || -> PyResult<String> {
                let value = preview(text.as_any())?;
                let points = &format.label()[..format.label().len().min(120)];
                let label = match points
                    .iter()
                    .copied()
                    .map(char::from_u32)
                    .collect::<Option<String>>()
                {
                    Some(label) => format!("{label:?}"),
                    None => preview(crate::parser::text::unicode(text.py(), points)?.as_any())?,
                };
                Ok(format!("time data {value} does not match format {label}"))
            };
            description().map_or_else(|error| error, value_error)
        }
    }
}

/// Mixed Python text keeps real str-subclass/iterator protocols at one boundary.
#[pyfunction]
#[expect(
    clippy::too_many_arguments,
    reason = "One formatted object input and final assembly boundary"
)]
#[pyo3(signature=(data,target,format,unit,tz,policy,cfg=None,size=None,name=""))]
fn _pldt_format_objects<'py>(
    py: Python<'py>,
    data: &Bound<'py, PyAny>,
    target: &Bound<'py, PyAny>,
    format: PyRef<'_, PythonFormat>,
    unit: Option<&str>,
    tz: Option<PyRef<'_, Context>>,
    policy: PyRef<'_, PolicyContext>,
    cfg: Option<&Bound<'py, PyAny>>,
    size: Option<usize>,
    name: &str,
) -> PyResult<Bound<'py, PyAny>> {
    let requested = super::input::selected(unit)?;
    if format.native.needs_locale() {
        return Err(crate::error_context::value_error(
            "this format requires prepared LC_TIME templates",
        ));
    }
    let rules = FormatRules::prepare(cfg)?;
    let reader = FormatReader::new(&format.native, UNICODE);
    let mut scratch = Vec::new();
    let mut rows = Rows::new(Unit::Microsecond);
    if size.is_none()
        && let Some(len) = super::input::builtin_len(data)
    {
        rows.reserve(len)
            .map_err(|error| error.python(py, "Pldt.strptime"))?;
    }
    let mut read = |value: &Bound<'py, PyAny>| -> PyResult<()> {
        if !value.is_instance_of::<PyString>() && crate::date_input::date_missing(value)? {
            rows.missing();
            return Ok(());
        }
        let text = value.cast::<PyString>().map_err(|_| {
            crate::error_context::type_error(
                "strptime requires text values, not dates or numeric input",
            )
        })?;
        if crate::date_input::missing_text(text)? {
            rows.missing();
            return Ok(());
        }
        let view = TextView::new(text);
        // read_view uses stack storage for up to 64 code points. Longer
        // vocabulary inputs share a single contiguous buffer across rows.
        let parsed = if view.len() <= 64 {
            reader.read_view(&rules, &view)
        } else {
            scratch.clear();
            scratch.extend((0..view.len()).map(|i| CharacterRead::get(&view, i)));
            read_native(&format.native, &rules, &scratch, UNICODE)
        }
        .map_err(|error| object_format_error(error, text, &format.native))?;
        let zone = match parsed.zone {
            FormattedZone::Naive => crate::epoch::Zone::Naive,
            FormattedZone::Offset(value) => crate::epoch::Zone::Offset(value),
            FormattedZone::Region(value) => crate::epoch::Zone::Object(
                value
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
        let parsed = formatted::Output {
            fields: parsed.fields,
            tail: parsed.tail,
            zone,
        }
        .into_epoch()?;
        let source = match parsed.zone {
            crate::epoch::Zone::Naive => 0,
            crate::epoch::Zone::Offset(offset) => rows
                .offset(offset)
                .map_err(|error| error.python(py, "Pldt.strptime"))?,
            crate::epoch::Zone::Object(value) => rows
                .zone(super::zones::prepare_host_zone(value.bind(py))?)
                .map_err(|error| error.python(py, "Pldt.strptime"))?,
        };
        rows.push(parsed.nanos, source, false, parsed.unit);
        Ok(())
    };
    if let Some(size) = size {
        read(data).map_err(|error| {
            crate::error_context::argument(py, error, "Pldt.strptime", "dtstr", data)
        })?;
        rows.repeat(size)
            .map_err(|error| error.python(py, "Pldt.strptime"))?;
    } else {
        for (row, value) in data
            .try_iter()
            .map_err(crate::error_context::external)?
            .enumerate()
        {
            let value = value.map_err(crate::error_context::external)?;
            read(&value).map_err(|error| {
                crate::error_context::item(
                    py,
                    error,
                    "Pldt.strptime",
                    "dtstr",
                    row,
                    Some(&value),
                    false,
                )
            })?;
        }
    }
    let result = rows
        .finish(
            name.into(),
            requested,
            tz.as_ref().map(|value| &value.value),
            &policy.value,
            true,
        )
        .map_err(|error| error.python(py, "Pldt.strptime"))?;
    super::export(py, &result, target)
}

pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_class::<FormatContext>()?;
    module.add_function(wrap_pyfunction!(_pldt_prepare_format, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_text_needed, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_text, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_format_objects, module)?)
}
