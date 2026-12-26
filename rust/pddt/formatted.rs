//! Batch formatted strings use one native format and one effective rules snapshot.
use super::common::{Rows, finish_truncated};
use crate::epoch::Unit;
use crate::parser::config::FormatRules;
use crate::parser::formatted::{Format, finish_text};
use crate::parser::text::{TextView, UNICODE};
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyDict, PyFrozenSet, PyList, PySet, PyString, PyTuple};
use rstimes_core::parser::formatted::FormatReader;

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
            if super::prepare::missing_text(text) {
                rows.missing()?;
                return Ok(());
            }
            let view = TextView::new(text);
            let parsed = reader.read_view_with_scratch(&rules, &view, &mut scratch);
            let parsed = finish_text(py, parsed, &format, || {
                crate::error_context::preview(text.as_any())
            })?
            .into_epoch()?;
            rows.push(py, parsed, false)
        } else if super::arguments::date_missing(value)? {
            rows.missing()?;
            Ok(())
        } else {
            Err(crate::error_context::type_error(
                "strptime requires text values, not dates or numeric input",
            ))
        }
    };
    crate::date_input::reject_binary_buffer(data)
        .map_err(|error| crate::error_context::argument(py, error, entry, "dtstr", data))?;
    let scalar = !column
        && (data.is_instance_of::<PyString>()
            || super::arguments::date_missing(data)?
            || crate::py_ffi::has_index(data)
            || crate::py_ffi::is_date(data)
            || crate::numeric::supported_float(data));
    if scalar {
        let size = size.ok_or_else(|| {
            crate::error_context::value_error("a scalar strptime input requires size")
        })?;
        read(&mut rows, data)
            .map_err(|e| crate::error_context::argument(py, e, entry, "dtstr", data))?;
        Rows::check_capacity(size)?;
        if size > 1
            && policy.is_scalar()
            && super::common::standard_source(py, &rows.zones[rows.sources[0].zone])
            && target.is_none_or(super::common::standard_zone)
        {
            let (packed, unit, zone) =
                finish_truncated(py, rows, requested, target, entry, &policy)?;
            return Ok((
                super::common::broadcast_tick(py, &packed, size)?,
                unit,
                zone,
            ));
        }
        policy.check_len(size)?;
        rows.reserve(size.saturating_sub(1))?;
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
                })?
                .into_epoch()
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
