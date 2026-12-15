//! Batch formatted strings use one native format and one effective rules snapshot.
use super::common::{Rows, finish_truncated};
use crate::epoch::{Parsed, Unit, Zone};
use crate::parser::config::FormatRules;
use crate::parser::formatted::{Format, Output};
use crate::parser::text::{CharacterRead, TextView, UNICODE};
use crate::parser::zones::RegisteredZone;
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyDict, PyFrozenSet, PyList, PySet, PyString, PyTuple};
use rstimes_core::parser::formatted::{
    FormatError, FormatReader, FormattedZone, NativeOutput, read_native,
};
use std::sync::Arc;

// The scalar adapter accepts only Python strings. Keep its diagnostics and
// registered host identities without replaying a failed row against live cfg.
fn finish_text(
    py: Python<'_>,
    parsed: Result<NativeOutput<Arc<RegisteredZone>>, FormatError>,
    format: &Format,
    preview: impl FnOnce() -> PyResult<String>,
) -> PyResult<Parsed> {
    let parsed = match parsed {
        Ok(parsed) => parsed,
        Err(FormatError::Mismatch) => {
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
            return Err(crate::error_context::value_error(format!(
                "time data {value} does not match format {label}"
            )));
        }
        Err(FormatError::Value(message)) => return Err(crate::error_context::value_error(message)),
        Err(FormatError::Overflow(message)) => return Err(crate::error_context::overflow(message)),
        Err(FormatError::Runtime(message)) => return Err(crate::error_context::runtime(message)),
    };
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
    Output {
        fields: parsed.fields,
        tail: parsed.tail,
        zone,
    }
    .into_epoch()
}

#[pyfunction]
#[expect(
    clippy::too_many_arguments,
    reason = "Prepared format/rules and one-dimensional data boundary"
)]
#[pyo3(signature=(data,format,policy,cfg=None,size=None,column=false,unit=None,entry="Pddt.strptime",target=None))]
fn _pddt_strptime<'py>(
    py: Python<'py>,
    data: &Bound<'py, PyAny>,
    format: PyRef<'_, Format>,
    policy: PyRef<'_, super::zones::Policies>,
    cfg: Option<&Bound<'py, PyAny>>,
    size: Option<usize>,
    column: bool,
    unit: Option<&str>,
    entry: &str,
    target: Option<&Bound<'py, PyAny>>,
) -> PyResult<(Bound<'py, PyBytes>, &'static str, Py<PyAny>)> {
    // Context keeps its rules private. Mirror its validation order and
    // prepare the same host rules once for both Unicode and UTF-8 inputs.
    if format.native.needs_locale() {
        return Err(crate::error_context::value_error(
            "this format requires prepared LC_TIME templates",
        ));
    }
    let rules = FormatRules::prepare(cfg)?;
    let requested = unit.map(crate::epoch::parse_unit).transpose()?;
    let mut rows = Rows::new(Unit::Microsecond);
    let reader = FormatReader::new(&format.native, UNICODE);
    let mut scratch = Vec::new();
    let mut read = |rows: &mut Rows, value: &Bound<'py, PyAny>| -> PyResult<()> {
        if let Ok(text) = value.cast::<PyString>() {
            if super::prepare::missing_text(text)? {
                rows.missing();
                return Ok(());
            }
            let view = TextView::new(text);
            // read_view uses a stack buffer for short vocabulary lookups.
            // Longer names can reuse the same code-point storage across rows.
            let parsed = if view.len() <= 64 {
                reader.read_view(&rules, &view)
            } else if let Some(ascii) = view.as_ascii_str() {
                reader.read(&rules, ascii, &mut scratch)
            } else {
                scratch.clear();
                scratch.extend((0..view.len()).map(|i| view.get(i)));
                read_native(&format.native, &rules, &scratch, UNICODE)
            };
            let parsed = finish_text(py, parsed, &format, || {
                crate::error_context::preview(text.as_any())
            })?;
            rows.push(py, parsed, false)
        } else if super::arguments::date_missing(value)? {
            rows.missing();
            Ok(())
        } else {
            Err(crate::error_context::type_error(
                "strptime requires text values, not dates or numeric input",
            ))
        }
    };
    let scalar = !column
        && (data.is_instance_of::<PyString>()
            || super::arguments::date_missing(data)?
            || unsafe {
                pyo3::ffi::PyIndex_Check(data.as_ptr()) != 0
                    || pyo3::ffi::PyDate_Check(data.as_ptr()) != 0
            }
            || crate::numeric::supported_float(data)
            || data.is_instance_of::<pyo3::types::PyBytes>()
            || data.is_instance_of::<pyo3::types::PyByteArray>());
    if scalar {
        let size = size.ok_or_else(|| {
            crate::error_context::value_error("a scalar strptime input requires size")
        })?;
        read(&mut rows, data)
            .map_err(|e| crate::error_context::argument(py, e, entry, "dtstr", data))?;
        if size > 1
            && policy.is_scalar()
            && target.is_none_or(|zone| zone.is_none())
            && rows.sources[0].zone == 0
            && let Some(wall) = rows.values[0]
        {
            Rows::check_capacity(size)?;
            let unit = requested.unwrap_or(rows.unit);
            let packed = PyBytes::new_with(py, size * 8, |out| {
                let tick = super::common::pack_tick(wall, unit, false)
                    .map_err(|error| super::common::pack_error(py, error, entry, 0))?;
                let bytes = tick.to_ne_bytes();
                for cell in out.as_chunks_mut::<8>().0 {
                    *cell = bytes;
                }
                Ok(())
            })?;
            return Ok((packed, unit.name(), py.None()));
        }
        rows.reserve(size)?;
        rows.empty_zone = rows.sources[0].zone;
        rows.values.resize(size, rows.values[0]);
        rows.sources.resize(size, rows.sources[0]);
    } else {
        if size.is_some() {
            return Err(crate::error_context::value_error(
                "omit size for a collection",
            ));
        }
        // Do not call a user-defined __len__ or length hint before iteration.
        if data.is_exact_instance_of::<PyList>()
            || data.is_exact_instance_of::<PyTuple>()
            || data.is_exact_instance_of::<PyDict>()
            || data.is_exact_instance_of::<PySet>()
            || data.is_exact_instance_of::<PyFrozenSet>()
            || (column
                && crate::interop::loaded_module(py, pyo3::intern!(py, "numpy"))
                    .and_then(|module| module.dict().get_item("ndarray").transpose())
                    .transpose()?
                    .is_some_and(|ty| data.get_type().is(&ty)))
        {
            rows.reserve(data.len()?)?;
        } else if let Some(source) = super::prepare::string_series(data)? {
            super::prepare::read_dtstr(py, &source, &mut rows, entry, |text| {
                let parsed = reader.read(&rules, text, &mut scratch);
                finish_text(py, parsed, &format, || {
                    crate::error_context::text_preview(py, text)
                })
            })?;
            return finish_truncated(py, rows, requested, target, entry, &policy);
        }
        for (i, item) in data
            .try_iter()
            .map_err(crate::error_context::external)?
            .enumerate()
        {
            let item = item
                .map_err(crate::error_context::external)
                .map_err(|e| crate::error_context::item(py, e, entry, "dtstr", i, None, true))?;
            read(&mut rows, &item).map_err(|e| {
                crate::error_context::item(py, e, entry, "dtstr", i, Some(&item), false)
            })?;
        }
    }
    finish_truncated(py, rows, requested, target, entry, &policy)
}

pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(_pddt_strptime, module)?)
}
