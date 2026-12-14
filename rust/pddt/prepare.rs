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

/// Exact builtin sequences have no iterator callback. Tuple-held real strings
/// are immutable; mutable lists retain the narrower exact-element proof.
#[expect(
    clippy::too_many_arguments,
    reason = "Callback-free collection adapter keeps parser and output roles explicit"
)]
fn plain_strings<'py, P: Policy>(
    py: Python<'py>,
    values: impl Iterator<Item = Bound<'py, PyAny>>,
    mut rows: Rows,
    opts: Options<'_, '_>,
    requested: Option<Unit>,
    target: Option<&Bound<'py, PyAny>>,
    entry: &str,
    policy: &super::zones::Policies,
) -> PyResult<Prepared<'py>> {
    let mut prepared = None;
    let mut scratch = crate::parser::native::Scratch::new(crate::parser::text::UNICODE);
    for (index, item) in values.enumerate() {
        let mut read = || -> PyResult<Option<epoch::Parsed>> {
            if item.is_none() {
                return Ok(None);
            }
            let text = item.cast::<PyString>()?;
            if missing_text(text)? {
                return Ok(None);
            }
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
            crate::date_input::finish_text(py, parsed, false).map(Some)
        };
        let parsed = read().map_err(|error| {
            crate::error_context::item(py, error, entry, "data", index, Some(&item), false)
        })?;
        if let Some(parsed) = parsed {
            rows.push(py, parsed, false)?;
        } else {
            rows.missing();
        }
    }
    finish(py, rows, requested, target, entry, policy)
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
    if !epoch::is_polars_series(data) {
        return Err(crate::error_context::expected_type(
            data,
            entry,
            "data",
            "a Polars Series",
        ));
    }
    let source = data
        .extract::<PySeries>()
        .map_err(crate::error_context::external)?
        .0;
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
    // Only these native builtin iterators and exact scalar values can prove
    // that no user callback changes configuration between text rows.
    if stable_default(default) {
        let simple =
            |item: Bound<'_, PyAny>| item.is_none() || item.is_exact_instance_of::<PyString>();
        if data.is_exact_instance_of::<PyList>() {
            let values = data.cast::<PyList>()?;
            if values.iter().all(simple) {
                rows.reserve(values.len())?;
                return if strict {
                    plain_strings::<Nano<Strict>>(
                        py,
                        values.iter(),
                        rows,
                        opts,
                        requested,
                        target,
                        entry,
                        &policy,
                    )
                } else {
                    plain_strings::<Nano<Lenient>>(
                        py,
                        values.iter(),
                        rows,
                        opts,
                        requested,
                        target,
                        entry,
                        &policy,
                    )
                };
            }
        } else if data.is_exact_instance_of::<PyTuple>() {
            let values = data.cast::<PyTuple>()?;
            if values
                .iter()
                .all(|item| item.is_none() || item.is_instance_of::<PyString>())
            {
                rows.reserve(values.len())?;
                return if strict {
                    plain_strings::<Nano<Strict>>(
                        py,
                        values.iter(),
                        rows,
                        opts,
                        requested,
                        target,
                        entry,
                        &policy,
                    )
                } else {
                    plain_strings::<Nano<Lenient>>(
                        py,
                        values.iter(),
                        rows,
                        opts,
                        requested,
                        target,
                        entry,
                        &policy,
                    )
                };
            }
        }
    }
    if let Ok(values) = data.cast_exact::<PyList>() {
        rows.reserve(values.len())?;
    } else if let Ok(values) = data.cast_exact::<PyTuple>() {
        rows.reserve(values.len())?;
    }
    rows.has_target = target.is_some_and(|zone| !zone.is_none());
    let mut reader = Reader::new(opts, rows.unit);
    reader.has_target = rows.has_target;
    let iterator = data
        .try_iter()
        .map_err(crate::error_context::external)
        .map_err(|e| crate::error_context::argument(py, e, entry, "data", data))?;
    for (i, item) in iterator.enumerate() {
        let item = item
            .map_err(crate::error_context::external)
            .map_err(|e| crate::error_context::item(py, e, entry, "data", i, None, true))?;
        let row = reader
            .read(&item, entry)
            .map_err(|e| crate::error_context::item(py, e, entry, "data", i, Some(&item), false))?;
        rows.unit = reader.unit;
        if let Some((parsed, instant)) = row {
            rows.push(py, parsed, instant)?;
        } else {
            rows.missing();
        }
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
    let len = data.len() / 8;
    if let Some(scale) = native_scale
        && mask.is_none()
        && requested == Some(rows.unit)
        && let Some(zone) = target.filter(|zone| crate::date_input::standard_fixed(zone))
    {
        policy.check_len(len)?;
        let target_zone = Zone::Object(zone.clone().unbind());
        if let Some(micros) = super::common::fixed_offset(py, &target_zone)? {
            let nanos = i128::from(micros) * 1_000;
            if nanos != 0
                && nanos % scale == 0
                && let Ok(offset) = i64::try_from(nanos / scale)
            {
                let packed = localize_fixed(py, data, offset, entry)?;
                return Ok((packed, rows.unit.name(), zone.clone().unbind()));
            }
        }
    }
    rows.reserve(len)?;
    for (index, bytes) in data.as_chunks::<8>().0.iter().enumerate() {
        let ticks = i64::from_ne_bytes(*bytes);
        if validity.missing(index, ticks) {
            rows.missing();
            continue;
        }
        if let Some(scale) = native_scale {
            rows.values.push(Some(i128::from(ticks) * scale));
            rows.sources.push(super::common::Source {
                zone: 0,
                instant: false,
            });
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

/// Input uses the pandas NaT sentinel and the offset is exact in source ticks.
fn localize_fixed<'py>(
    py: Python<'py>,
    data: &[u8],
    offset: i64,
    entry: &str,
) -> PyResult<Bound<'py, PyBytes>> {
    PyBytes::new_with(py, data.len(), |output| {
        for (index, (input, out)) in data
            .as_chunks::<8>()
            .0
            .iter()
            .zip(output.as_chunks_mut::<8>().0)
            .enumerate()
        {
            let tick = i64::from_ne_bytes(*input);
            let value = if tick == i64::MIN {
                tick
            } else {
                tick.checked_sub(offset)
                    .filter(|&v| v != i64::MIN)
                    .ok_or_else(|| {
                        super::common::pack_error(
                            py,
                            crate::precision::TickError::Capacity,
                            entry,
                            index,
                        )
                    })?
            };
            *out = value.to_ne_bytes();
        }
        Ok(())
    })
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
