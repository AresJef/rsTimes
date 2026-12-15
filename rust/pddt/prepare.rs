//! One-pass collection preparation, with no Python datetime text intermediate.
use super::common::{Rows, finish};
use crate::epoch::{self, Options, Unit, Zone};
use crate::parser::config::{Configs, FormatRules};
use crate::parser::fields::{Lenient, Nano, Policy, Strict};
use polars::prelude::Series;
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyDate, PyDateTime, PyFloat, PyInt, PyList, PyString, PyTuple};
use pyo3_polars::PySeries;

#[pyfunction]
fn _pddt_register(py: Python<'_>, na: Py<PyAny>, nat: Py<PyAny>, resolver: Py<PyAny>) {
    crate::date_input::register_missing(py, na, nat);
    super::common::register_zone_resolver(py, resolver);
}

// This specialization retains the adopted pandas NaT numeric-sentinel contract.
pub(super) type Reader<'a, 'py> = crate::date_input::Reader<'a, 'py, true>;
pub(super) use crate::date_input::{missing_text, nat, scalar_unit};

type Prepared<'py> = (Bound<'py, PyBytes>, &'static str, Py<PyAny>);

/// Callback-bearing defaults keep the adopted live Reader path. Real strings
/// use immutable storage; the other admitted builtin values have no callbacks.
fn stable_default(value: Option<&Bound<'_, PyAny>>) -> bool {
    value.is_none_or(|value| {
        value.is_none()
            || value.is_instance_of::<PyString>()
            || value.is_exact_instance_of::<PyInt>()
            || value.is_exact_instance_of::<PyFloat>()
            || value.is_exact_instance_of::<PyDateTime>()
            || value.is_exact_instance_of::<PyDate>()
    })
}

/// Only a definition-module identity can justify bypassing Python iteration.
/// Top-level aliases are mutable and may have been cached while rebound.
pub(super) fn string_series(data: &Bound<'_, PyAny>) -> PyResult<Option<Series>> {
    let py = data.py();
    let Some(series) = crate::interop::loaded_module(py, pyo3::intern!(py, "polars.series.series"))
    else {
        return Ok(None);
    };
    if !series
        .dict()
        .get_item("Series")?
        .is_some_and(|ty| data.get_type().is(&ty))
    {
        return Ok(None);
    }
    let Some(dtypes) =
        crate::interop::loaded_module(py, pyo3::intern!(py, "polars.datatypes.classes"))
    else {
        return Ok(None);
    };
    let Some(string) = dtypes.dict().get_item("String")? else {
        return Ok(None);
    };
    if !data.getattr("dtype")?.get_type().is(&string) {
        return Ok(None);
    }

    // Arrow exports the field name as a CString. Check the native name on
    // the same cheap, buffer-sharing snapshot we export, so concurrent
    // renaming of the caller's column cannot invalidate this check.
    let snapshot = data
        .call_method0("clone")
        .map_err(crate::error_context::external)?;
    if !snapshot.get_type().is(data.get_type()) {
        return Ok(None);
    }
    let storage = snapshot.getattr("_s")?;
    let name = storage.call_method0("name")?;
    if name.cast::<PyString>()?.to_str()?.contains('\0')
        || !storage.call_method0("dtype")?.get_type().is(&string)
    {
        return Ok(None);
    }
    let source = snapshot
        .extract::<PySeries>()
        .map_err(crate::error_context::external)?
        .0;
    Ok((source.dtype() == &polars::prelude::DataType::String).then_some(source))
}

/// Both text factories report logical row numbers, independent of chunk offsets.
pub(super) fn read_dtstr(
    py: Python<'_>,
    source: &Series,
    rows: &mut Rows,
    entry: &str,
    mut parse: impl FnMut(&str) -> PyResult<epoch::Parsed>,
) -> PyResult<()> {
    use pyo3_polars::export::polars_arrow::array::Array;
    rows.reserve(source.len())?;
    let values = source
        .str()
        .map_err(|error| crate::error_context::type_error(error.to_string()))?;
    let mut read = |value: Option<&str>| -> PyResult<()> {
        let Some(value) = value.filter(|text| !crate::date_input::missing_utf8(text)) else {
            rows.missing();
            return Ok(());
        };
        let parsed = parse(value).map_err(|error| {
            let item = PyString::new(py, value);
            crate::error_context::item(
                py,
                error,
                entry,
                "dtstr",
                rows.values.len(),
                Some(item.as_any()),
                false,
            )
        })?;
        rows.push(py, parsed, false)
    };
    for chunk in values.downcast_iter() {
        if chunk.null_count() == 0 {
            for value in chunk.values_iter() {
                read(Some(value))?;
            }
        } else {
            for value in chunk.iter() {
                read(value)?;
            }
        }
    }
    Ok(())
}

fn native_strings<'py, P: Policy>(
    py: Python<'py>,
    source: &Series,
    policy: &super::zones::Policies,
    requested: Option<Unit>,
    opts: Options<'_, '_>,
    target: Option<&Bound<'py, PyAny>>,
    entry: &str,
) -> PyResult<Prepared<'py>> {
    let values = source.str().map_err(|_| {
        crate::error_context::type_error("native date-text input must have Polars String dtype")
    })?;
    let mut rows = Rows::new(Unit::Second);
    rows.reserve(source.len())?;
    let mut prepared: Option<(crate::parser::native::Options, FormatRules)> = None;
    let mut scratch = crate::parser::native::Scratch::new(crate::parser::text::UNICODE);
    for (index, value) in values.iter().enumerate() {
        let Some(value) = value.filter(|value| !crate::date_input::missing_utf8(value)) else {
            rows.missing();
            continue;
        };
        if prepared.is_none() {
            let default = crate::parser::prepare_default(
                py,
                opts.default,
                opts.yearfirst,
                opts.dayfirst,
                opts.isoformat,
                opts.cfg,
                opts.strict,
            )
            .map_err(|error| match opts.default {
                Some(default) => {
                    crate::error_context::argument(py, error, entry, "default", default)
                }
                None => error,
            })?;
            // Snapshot once after default preparation. The existing host view
            // also implements native recognition and retains exact ZoneInfo
            // identities here; detached workers still use NativeRules alone.
            let zones = FormatRules::prepare(opts.cfg)?;
            prepared = Some((
                crate::parser::native::Options {
                    default,
                    yearfirst: opts.yearfirst,
                    dayfirst: opts.dayfirst,
                    isoformat: opts.isoformat,
                },
                zones,
            ));
        }
        let (options, zones) = prepared.as_ref().ok_or_else(|| {
            crate::error_context::runtime("native date-text preparation is unavailable")
        })?;
        let mut read = || -> PyResult<epoch::Parsed> {
            let parsed = crate::parser::native::parse_view::<P>(
                value,
                &mut scratch,
                &mut zones.native_view(),
                *options,
            )
            .map_err(crate::parser::native_error)?;
            let zone = if let Some(region) = parsed.region {
                Zone::Object(crate::parser::zones::object(py, &region)?.clone().unbind())
            } else if parsed.fields.is_tzoffset_set() {
                let offset = parsed.fields.timezone_microseconds();
                if !crate::precision::valid_offset_us(offset) {
                    return Err(crate::parser::invalid_offset(py, offset));
                }
                Zone::Offset(offset)
            } else {
                Zone::Naive
            };
            let (nanos, unit) =
                crate::date_input::text_coordinates(parsed.completed, &parsed.fields)
                    .map_err(crate::error_context::overflow)?;
            Ok(epoch::Parsed { nanos, unit, zone })
        };
        let parsed = read()
            .map_err(|error| crate::error_context::text_item(py, error, entry, index, value))?;
        rows.push(py, parsed, false)?;
    }
    finish(py, rows, requested, target, entry, policy)
}

/// A naive wall time has no source-zone lookup or instant conversion.
#[inline]
fn push_wall(rows: &mut Rows, nanos: i128) {
    rows.values.push(Some(nanos));
    rows.sources.push(super::common::Source {
        zone: 0,
        instant: false,
    });
}

/// Monomorphize the loop for each native iterator. Tuple elements remain
/// borrowed, whereas mutable list items must be retained across callbacks.
fn plain_strings<'py, P: Policy>(
    py: Python<'py>,
    values: impl Iterator<Item = PyResult<impl AsRef<Bound<'py, PyAny>>>>,
    rows: &mut Rows,
    reader: &mut Reader<'_, '_>,
    entry: &str,
    exact_text: bool,
) -> PyResult<()> {
    let mut prepared = None;
    let mut scratch = crate::parser::native::Scratch::new(crate::parser::text::UNICODE);
    let mut plain = true;
    for (index, item) in values.enumerate() {
        let item = item
            .map_err(crate::error_context::external)
            .map_err(|e| crate::error_context::item(py, e, entry, "data", index, None, true))?;
        let item = item.as_ref();
        if plain && item.is_none() {
            rows.missing();
            continue;
        }
        let text = if !plain {
            None
        } else if exact_text {
            item.cast_exact::<PyString>().ok()
        } else {
            item.cast::<PyString>().ok()
        };
        let Some(text) = text else {
            plain = false;
            live_row(py, item, rows, reader, entry, index)?;
            continue;
        };
        let mut read = || -> PyResult<Option<epoch::Parsed>> {
            if missing_text(text)? {
                return Ok(None);
            }
            if prepared.is_none() {
                let default = reader.prepare_default(py, entry)?;
                let opts = &reader.opts;
                prepared = Some((
                    crate::parser::native::Options {
                        default,
                        yearfirst: opts.yearfirst,
                        dayfirst: opts.dayfirst,
                        isoformat: opts.isoformat,
                    },
                    FormatRules::prepare(opts.cfg)?,
                ));
            }
            let (options, rules) = prepared.as_ref().ok_or_else(|| {
                crate::error_context::runtime("date-text preparation is unavailable")
            })?;
            let parsed = crate::parser::read_collection_fields::<P>(
                py,
                text,
                *options,
                rules,
                &mut scratch,
            )?;
            // A registered zone can call host code during row insertion.
            if parsed.region.is_some() && reader.opts.cfg.is_some() {
                plain = false;
            }
            crate::date_input::finish_text(py, parsed, false).map(Some)
        };
        let parsed = read().map_err(|error| {
            crate::error_context::item(py, error, entry, "data", index, Some(item), false)
        })?;
        match parsed {
            Some(parsed) if matches!(parsed.zone, Zone::Naive) => {
                rows.unit = rows.unit.max(parsed.unit);
                push_wall(rows, parsed.nanos);
            }
            Some(parsed) => rows.push(py, parsed, false)?,
            None => rows.missing(),
        }
    }
    Ok(())
}

fn builtin_strings<P: Policy>(
    data: &Bound<'_, PyAny>,
    rows: &mut Rows,
    mut reader: Reader<'_, '_>,
    entry: &str,
    list: bool,
) -> PyResult<()> {
    let py = data.py();
    if !list {
        let items = data.cast::<PyTuple>()?.as_slice().iter().map(Ok);
        return plain_strings::<P>(py, items, rows, &mut reader, entry, false);
    }
    if cfg!(Py_GIL_DISABLED) {
        // Fetch a strong reference without a per-item list critical section.
        return plain_strings::<P>(py, data.try_iter()?, rows, &mut reader, entry, true);
    }
    let list = data.cast::<PyList>()?;
    plain_strings::<P>(py, list.iter().map(Ok), rows, &mut reader, entry, true)?;
    // A PyO3 list iterator stops at its initial length, but a callback
    // in the live path can append additional rows.
    while rows.values.len() < list.len() {
        for item in list.iter().skip(rows.values.len()) {
            live_row(py, &item, rows, &mut reader, entry, rows.values.len())?;
        }
    }
    Ok(())
}

#[inline]
fn live_row(
    py: Python<'_>,
    item: &Bound<'_, PyAny>,
    rows: &mut Rows,
    reader: &mut Reader<'_, '_>,
    entry: &str,
    index: usize,
) -> PyResult<()> {
    let row = reader
        .read(item, entry)
        .map_err(|e| crate::error_context::item(py, e, entry, "data", index, Some(item), false))?;
    rows.unit = rows.unit.max(reader.unit);
    match row {
        Some((parsed, false)) if matches!(parsed.zone, Zone::Naive) => {
            push_wall(rows, parsed.nanos)
        }
        Some((parsed, instant)) => rows.push(py, parsed, instant)?,
        None => rows.missing(),
    }
    Ok(())
}

#[pyfunction]
#[expect(
    clippy::too_many_arguments,
    reason = "Prepared native String collection boundary"
)]
#[pyo3(signature=(data,policy,unit=None,default=None,yearfirst=None,dayfirst=None,isoformat=true,strict=false,cfg=None,target=None,entry="Pddt"))]
fn _pddt_strings<'py>(
    py: Python<'py>,
    data: &Bound<'py, PyAny>,
    policy: PyRef<'_, super::zones::Policies>,
    unit: Option<&str>,
    default: Option<&Bound<'py, PyAny>>,
    yearfirst: Option<bool>,
    dayfirst: Option<bool>,
    isoformat: bool,
    strict: bool,
    cfg: Option<&Bound<'py, PyAny>>,
    target: Option<&Bound<'py, PyAny>>,
    entry: &str,
) -> PyResult<Option<Prepared<'py>>> {
    let requested = unit.map(crate::epoch::parse_unit).transpose()?;
    if let Some(cfg) = cfg.filter(|value| !value.is_none()) {
        cfg.cast::<Configs>().map_err(|_| {
            crate::error_context::expected_type(cfg, entry, "cfg", "a Configs instance or None")
        })?;
    }
    if !stable_default(default) {
        return Ok(None);
    }
    let Some(source) = string_series(data)? else {
        return Ok(None);
    };
    let opts = Options {
        default,
        yearfirst,
        dayfirst,
        ignoretz: false,
        isoformat,
        strict,
        iso_only: false,
        cfg,
        input_unit: requested.unwrap_or(Unit::Nanosecond),
    };
    if strict {
        native_strings::<Nano<Strict>>(py, &source, &policy, requested, opts, target, entry)
    } else {
        native_strings::<Nano<Lenient>>(py, &source, &policy, requested, opts, target, entry)
    }
    .map(Some)
}

#[pyfunction]
#[expect(
    clippy::too_many_arguments,
    reason = "One prepared collection boundary"
)]
#[pyo3(signature=(data,policy,unit=None,base_unit=None,default=None,yearfirst=None,dayfirst=None,isoformat=true,strict=false,cfg=None,target=None,entry="Pddt"))]
fn _pddt_prepare<'py>(
    py: Python<'py>,
    data: &Bound<'py, PyAny>,
    policy: PyRef<'_, super::zones::Policies>,
    unit: Option<&str>,
    base_unit: Option<&str>,
    default: Option<&Bound<'py, PyAny>>,
    yearfirst: Option<bool>,
    dayfirst: Option<bool>,
    isoformat: bool,
    strict: bool,
    cfg: Option<&Bound<'py, PyAny>>,
    target: Option<&Bound<'py, PyAny>>,
    entry: &str,
) -> PyResult<(Bound<'py, PyBytes>, &'static str, Py<PyAny>)> {
    let requested = unit.map(crate::epoch::parse_unit).transpose()?;
    if let Some(cfg) = cfg.filter(|c| !c.is_none()) {
        cfg.cast::<crate::parser::config::Configs>().map_err(|_| {
            crate::error_context::expected_type(cfg, entry, "cfg", "a Configs instance or None")
        })?;
    }
    let mut rows = Rows::new(
        base_unit
            .map(crate::epoch::parse_unit)
            .transpose()?
            .unwrap_or(Unit::Second),
    );
    let numeric = requested.unwrap_or(Unit::Nanosecond);
    let opts = Options {
        default,
        yearfirst,
        dayfirst,
        ignoretz: false,
        isoformat,
        strict,
        iso_only: false,
        cfg,
        input_unit: numeric,
    };
    rows.has_target = target.is_some_and(|zone| !zone.is_none());
    let mut reader = Reader::new(opts, rows.unit);
    reader.has_target = rows.has_target;
    let list = data.is_exact_instance_of::<PyList>();
    if list || data.is_exact_instance_of::<PyTuple>() {
        rows.reserve(data.len()?)?;
        // Explicit configuration stays live for callback-bearing collections.
        if stable_default(default)
            && (cfg.is_none()
                || if list {
                    data.cast::<PyList>()?
                        .iter()
                        .all(|item| item.is_none() || item.is_exact_instance_of::<PyString>())
                } else {
                    data.cast::<PyTuple>()?
                        .iter()
                        .all(|item| item.is_none() || item.is_instance_of::<PyString>())
                })
        {
            if strict {
                builtin_strings::<Nano<Strict>>(data, &mut rows, reader, entry, list)?;
            } else {
                builtin_strings::<Nano<Lenient>>(data, &mut rows, reader, entry, list)?;
            }
            return finish(py, rows, requested, target, entry, &policy);
        }
    }
    let iterator = data
        .try_iter()
        .map_err(crate::error_context::external)
        .map_err(|e| crate::error_context::argument(py, e, entry, "data", data))?;
    for (i, item) in iterator.enumerate() {
        let item = item
            .map_err(crate::error_context::external)
            .map_err(|e| crate::error_context::item(py, e, entry, "data", i, None, true))?;
        live_row(py, &item, &mut rows, &mut reader, entry, i)?;
    }
    finish(py, rows, requested, target, entry, &policy)
}

/// Decode a homogeneous owned date snapshot without creating scalar objects.
#[pyfunction]
#[expect(
    clippy::too_many_arguments,
    reason = "Prepared buffer metadata boundary"
)]
#[pyo3(signature=(data,policy,source,multiplier=1,unit=None,source_zone=None,target=None,entry="Pddt",mask=None))]
fn _pddt_dates<'py>(
    py: Python<'py>,
    data: super::buffer::InputBytes<'py>,
    policy: PyRef<'_, super::zones::Policies>,
    source: &str,
    multiplier: i32,
    unit: Option<&str>,
    source_zone: Option<&Bound<'py, PyAny>>,
    target: Option<&Bound<'py, PyAny>>,
    entry: &str,
    mask: Option<&[u8]>,
) -> PyResult<(Bound<'py, PyBytes>, &'static str, Py<PyAny>)> {
    let data = data.as_slice()?;
    use rstimes_core::epoch::NumpyUnit;

    let source = NumpyUnit::from_name(source).ok_or_else(|| {
        crate::error_context::value_error(
            "unsupported NumPy date unit; use years through nanoseconds",
        )
    })?;
    if !data.len().is_multiple_of(8) || multiplier < 1 {
        return Err(crate::error_context::value_error(
            "invalid date buffer metadata",
        ));
    }
    let validity = super::validity::TemporalValidity::new(mask, data.len() / 8)?;
    let requested = unit.map(crate::epoch::parse_unit).transpose()?;
    let mut rows = Rows::new(source.resolution());
    let source_zone = source_zone.filter(|z| !z.is_none());
    // A homogeneous native-unit snapshot has one known source role. Decode
    // its ticks directly; mixed zones and calendar units keep full preparation.
    let native_scale = (multiplier == 1
        && source_zone.is_none()
        && matches!(
            source,
            NumpyUnit::Second
                | NumpyUnit::Millisecond
                | NumpyUnit::Microsecond
                | NumpyUnit::Nanosecond
        ))
    .then_some(rows.unit.nanos());
    for (index, bytes) in data.as_chunks::<8>().0.iter().enumerate() {
        let ticks = i64::from_ne_bytes(*bytes);
        if validity.missing(index, ticks) {
            rows.missing();
            continue;
        }
        if let Some(scale) = native_scale {
            push_wall(&mut rows, i128::from(ticks) * scale);
            continue;
        }
        let mut parsed =
            epoch::native_datetime_ticks(ticks, source as i32, multiplier).map_err(|error| {
                crate::error_context::location(py, error, entry, &format!("data[{index}]"))
            })?;
        if let Some(zone) = source_zone {
            parsed.zone = Zone::Object(zone.clone().unbind());
        }
        rows.push(py, parsed, source_zone.is_some())?;
    }
    // Typed all-NaT/empty aware sources retain their declared timezone too.
    finish(py, rows, requested, target.or(source_zone), entry, &policy)
}

pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(_pddt_result_type, module)?)?;
    module.add_function(wrap_pyfunction!(_pddt_register, module)?)?;
    module.add_function(wrap_pyfunction!(_pddt_prepare, module)?)?;
    module.add_function(wrap_pyfunction!(_pddt_strings, module)?)?;
    module.add_function(wrap_pyfunction!(_pddt_dates, module)?)
}

/// New date results require real ancestry, never a displayed class or ABC hook.
#[pyfunction]
fn _pddt_result_type(
    value: &Bound<'_, PyAny>,
    class: &Bound<'_, pyo3::types::PyType>,
    base: &Bound<'_, pyo3::types::PyType>,
) -> bool {
    // SAFETY: the live value and both validated Python type objects are held
    // under the GIL. The C predicate reads actual inheritance without callbacks.
    unsafe {
        let actual = pyo3::ffi::Py_TYPE(value.as_ptr());
        pyo3::ffi::PyType_IsSubtype(actual, class.as_type_ptr()) != 0
            && pyo3::ffi::PyType_IsSubtype(actual, base.as_type_ptr()) != 0
    }
}
