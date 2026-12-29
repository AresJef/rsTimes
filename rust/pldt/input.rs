//! One-time host input preparation and pure, fixed-resolution conversion.
use super::finish::PythonFailure;
use super::finish::Rows;
use super::zones::{Context, PolicyContext, prepare_host_zone};
use crate::epoch::{Options as ParseOptions, Unit, Zone};
use crate::parser::Truth;
use crate::parser::config::FormatRules;
use crate::parser::fields::{Lenient, Nano, Strict};
use crate::precision::TickError as ScaleError;
use polars::prelude::*;
use pyo3::prelude::*;
use pyo3::types::{PyList, PyString, PyTuple};
use pyo3_polars::PySeries;
use rstimes_polars::input::*;
pub(super) use rstimes_polars::input::{epoch_unit, factory_unit, resolution, visit_nanos};

pub(super) fn selected(unit: Option<&str>) -> PyResult<Option<Unit>> {
    unit.map(|value| {
        factory_unit(value).or_else(|_| {
            crate::epoch::parse_unit(value)?;
            Err(crate::error_context::value_error(
                "Pldt: unit must be 'ms', 'us' or 'ns'; seconds are an input/output quantity, not a Polars Datetime storage unit",
            ))
        })
    }).transpose()
}

fn scale_error(py: Python<'_>, error: ScaleError, row: usize) -> PyErr {
    let error = match error {
        ScaleError::Precision => crate::error_context::value_error(
            "source precision cannot fit the selected unit without loss; use a finer unit or explicitly request as_unit(round_ok=True)",
        ),
        ScaleError::Capacity => crate::error_context::overflow(
            "date exceeds the selected unit capacity; choose a coarser supported unit; seconds-only sources may require keeping their NumPy or Pddt representation",
        ),
    };
    crate::error_context::location(py, error, "Pldt", &format!("data[{row}]"))
}

fn native_error(error: PolarsError) -> PyErr {
    super::eager_error(error)
}

fn convert_unit<'py>(
    source: &Series,
    target: &Bound<'py, PyAny>,
    unit: Unit,
    round_ok: bool,
    entry: &str,
) -> PyResult<Bound<'py, PyAny>> {
    let py = target.py();
    let result = py
        .detach(|| as_unit(source, unit, round_ok))
        .map_err(|error| error.python_as_unit(py, entry, unit))?;
    super::export(py, &result, target)
}

/// Convert existing date coordinates with independent validity and no timezone change.
#[pyfunction]
#[pyo3(signature=(source,target,unit,round_ok=Truth(false),*,entry="Pldt.as_unit"))]
fn _pldt_as_unit<'py>(
    source: PySeries,
    target: &Bound<'py, PyAny>,
    unit: &str,
    round_ok: Truth,
    entry: &str,
) -> PyResult<Bound<'py, PyAny>> {
    let unit = factory_unit(unit)
        .map_err(|error| error.python_parameter(target.py(), entry, Some("unit")))?;
    convert_unit(&source.0, target, unit, round_ok.0, entry)
}

/// Read known native dtype and metadata once, without Python scalar dates.
#[pyfunction]
#[expect(
    clippy::too_many_arguments,
    reason = "One native dtype/unit/timezone preparation boundary"
)]
#[pyo3(signature=(source,target,unit=None,copy=Truth(false),round_ok=Truth(false),numpy_date=None,numpy_zone=None,tz=None,policy=None))]
fn _pldt_native<'py>(
    source: PySeries,
    target: &Bound<'py, PyAny>,
    unit: Option<&str>,
    copy: Truth,
    round_ok: Truth,
    numpy_date: Option<(i32, i32)>,
    numpy_zone: Option<&str>,
    tz: Option<PyRef<'_, Context>>,
    policy: Option<PyRef<'_, PolicyContext>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = target.py();
    let source = source.0;
    let requested = selected(unit)?;
    let strict;
    let policy = if let Some(value) = policy.as_ref() {
        &value.value
    } else {
        strict = super::zones::Policies::strict();
        &strict
    };
    policy
        .check_len(source.len())
        .map_err(super::zones::error)?;
    // Localize before narrowing the output unit: a valid final offset result
    // must not be rejected by an unnecessarily narrow naive intermediate.
    if let (Some(target_zone), Some((code, multiplier))) = (tz.as_ref(), numpy_date)
        && numpy_zone.is_none()
    {
        let chosen =
            requested.unwrap_or(crate::date_input::scalar_unit(code)?.max(Unit::Millisecond));
        if multiplier < 1 {
            return Err(crate::error_context::value_error(
                "invalid NumPy date multiplier",
            ));
        }
        let mut rows = Rows::new(chosen);
        rows.reserve(source.len())
            .map_err(|error| error.python(py, "Pldt"))?;
        for value in source.i64().map_err(native_error)?.iter() {
            if let Some(value) = value.filter(|value| *value != i64::MIN) {
                let parsed = super::decode_numpy_ticks(value, code, multiplier)?;
                rows.push(parsed.nanos, 0, false, parsed.unit)
            } else {
                rows.missing()
            }
        }
        let result = rows
            .finish(
                source.name().clone(),
                Some(chosen),
                Some(&target_zone.value),
                policy,
                round_ok.0,
            )
            .map_err(|error| error.python(py, "Pldt"))?;
        return super::export(py, &result, target);
    }
    let result = if let Some((code, multiplier)) = numpy_date {
        let original = crate::date_input::scalar_unit(code)?;
        let chosen = requested.unwrap_or(original.max(Unit::Millisecond));
        if multiplier < 1 {
            return Err(crate::error_context::value_error(
                "invalid NumPy date multiplier",
            ));
        }
        let values = source.i64().map_err(native_error)?;
        let output = if multiplier == 1 && (8..=10).contains(&code) && chosen == original {
            copy_numpy_ticks(values)
        } else {
            let mut output =
                PrimitiveChunkedBuilder::<Int64Type>::new(source.name().clone(), source.len());
            for (row, value) in values.iter().enumerate() {
                let result = match value.filter(|value| *value != i64::MIN) {
                    None => None,
                    Some(value) => Some(
                        scale(
                            super::decode_numpy_ticks(value, code, multiplier)?.nanos,
                            chosen,
                            false,
                        )
                        .map_err(|error| scale_error(py, error, row))?,
                    ),
                };
                output.append_option(result);
            }
            output.finish()
        };
        output
            .into_datetime(
                resolution(chosen),
                TimeZone::opt_try_new(numpy_zone).map_err(native_error)?,
            )
            .into_series()
    } else {
        let zone = tz.as_ref().map(|zone| &zone.value);
        return super::export(
            py,
            &py.detach(|| {
                column(
                    &source,
                    NativeOptions {
                        requested,
                        target: zone,
                        policy,
                        copy: copy.0,
                        round_ok: round_ok.0,
                    },
                )
            })
            .map_err(|error| error.python(py, "Pldt"))?,
            target,
        );
    };
    let result = if let Some(zone) = tz {
        let dates = result.datetime().map_err(native_error)?;
        dates
            .physical()
            .clone()
            .into_datetime(
                dates.time_unit(),
                TimeZone::opt_try_new(Some(zone.value.key())).map_err(native_error)?,
            )
            .into_series()
    } else {
        result
    };
    super::export(py, &result, target)
}

pub(super) fn builtin_len(data: &Bound<'_, PyAny>) -> Option<usize> {
    if let Ok(values) = data.cast_exact::<PyList>() {
        Some(values.len())
    } else {
        data.cast_exact::<PyTuple>().ok().map(|values| values.len())
    }
}

// Only inspect exact builtin sequences. The result is a hint: a concurrent
// writer can change the next item before the live iterator reaches it.
fn plain_strings(data: &Bound<'_, PyAny>) -> PyResult<bool> {
    for item in data.try_iter().map_err(crate::error_context::external)? {
        let item = item?;
        if !item.is_none() && !item.is_exact_instance_of::<PyString>() {
            return Ok(false);
        }
    }
    Ok(true)
}

/// Once-prepared object protocol path. Native String columns use W13's worker.
#[pyfunction]
#[expect(
    clippy::too_many_arguments,
    reason = "One host input preparation boundary"
)]
#[pyo3(signature=(data,target,unit=None,base_unit=None,name=None,default=None,yearfirst=None,dayfirst=None,isoformat=Truth(true),strict=Truth(false),cfg=None,tz=None,policy=None,float_column=false), text_signature="(data,target,unit=None,base_unit=None,name='',default=None,yearfirst=None,dayfirst=None,isoformat=...,strict=...,cfg=None,tz=None,policy=None,float_column=False)")]
fn _pldt_objects<'py>(
    py: Python<'py>,
    data: &Bound<'py, PyAny>,
    target: &Bound<'py, PyAny>,
    unit: Option<&str>,
    base_unit: Option<&str>,
    name: Option<&Bound<'py, PyAny>>,
    default: Option<&Bound<'py, PyAny>>,
    yearfirst: Option<Truth>,
    dayfirst: Option<Truth>,
    isoformat: Truth,
    strict: Truth,
    cfg: Option<&Bound<'py, PyAny>>,
    tz: Option<PyRef<'_, Context>>,
    policy: Option<PyRef<'_, PolicyContext>>,
    float_column: bool,
) -> PyResult<Bound<'py, PyAny>> {
    let requested = selected(unit)?;
    crate::date_input::reject_binary_buffer(data)?;
    let cfg = cfg.filter(|value| !value.is_none());
    if let Some(value) = cfg {
        value
            .cast::<crate::parser::config::Configs>()
            .map_err(|_| {
                crate::error_context::expected_type(
                    value,
                    "Pldt",
                    "cfg",
                    "a Configs instance or None",
                )
            })?;
    }
    let yearfirst = yearfirst.map(|v| v.0);
    let dayfirst = dayfirst.map(|v| v.0);
    let options = ParseOptions {
        default,
        yearfirst,
        dayfirst,
        ignoretz: false,
        isoformat: isoformat.0,
        strict: strict.0,
        cfg,
        input_unit: requested.unwrap_or(Unit::Nanosecond),
    };
    let mut reader = crate::date_input::Reader::<false>::new(
        options,
        base_unit
            .map(crate::epoch::parse_unit)
            .transpose()?
            .unwrap_or(Unit::Second),
    );
    let mut rows = Rows::new(Unit::Second);
    let mut plain = false;
    if let Some(len) = builtin_len(data) {
        rows.reserve(len)
            .map_err(|error| error.python(py, "Pldt"))?;
        // With explicit rules a later callback-capable item must keep
        // the whole sequence on the live configuration path.
        plain =
            crate::date_input::stable_default(default) && (cfg.is_none() || plain_strings(data)?);
    }
    let mut prepared = None;
    let mut read_item = |item: &Bound<'py, PyAny>| -> PyResult<_> {
        if float_column {
            return crate::date_input::floating_missing(item);
        }
        let text = if plain && let Ok(text) = item.cast_exact::<PyString>() {
            text
        } else {
            // Keep live configuration reads after the first possible callback.
            plain = false;
            if prepared.is_none() {
                return reader.read(item, "Pldt");
            }
            let Ok(text) = item.cast::<PyString>() else {
                return reader.read(item, "Pldt");
            };
            text
        };
        if crate::date_input::missing_text(text) {
            return Ok(None);
        }
        if prepared.is_none() {
            let fallback = reader.prepare_default(py, "Pldt")?;
            prepared = Some((
                crate::parser::native::Options {
                    default: fallback,
                    yearfirst,
                    dayfirst,
                    isoformat: isoformat.0,
                },
                FormatRules::prepare(cfg)?,
                crate::parser::native::Scratch::new(crate::parser::text::UNICODE),
            ));
        }
        let (options, rules, scratch) = prepared
            .as_mut()
            .ok_or_else(|| crate::error_context::runtime("date-text preparation is unavailable"))?;
        if !plain {
            // A callback may change how the next text is read, but it cannot
            // reinterpret the default YMD already stored in options.
            *rules = FormatRules::prepare(cfg)?;
        }
        let parsed = if strict.0 {
            let fields = crate::parser::read_collection_fields::<Nano<Strict>>(
                py, text, *options, rules, scratch,
            )?;
            crate::date_input::finish_text(py, fields, false)?
        } else {
            let fields = crate::parser::read_collection_fields::<Nano<Lenient>>(
                py, text, *options, rules, scratch,
            )?;
            crate::date_input::finish_text(py, fields, false)?
        };
        // Resolving a registered region below may call back into Python
        // even if every item in the sequence is an exact str.
        if cfg.is_some() && matches!(parsed.zone, Zone::Object(_)) {
            plain = false;
        }
        Ok(Some((parsed, false)))
    };
    for (row, item) in data
        .try_iter()
        .map_err(crate::error_context::external)?
        .enumerate()
    {
        let item = item
            .map_err(crate::error_context::external)
            .map_err(|error| {
                crate::error_context::item(py, error, "Pldt", "data", row, None, true)
            })?;
        rows.ensure_one()
            .map_err(|error| error.python(py, "Pldt"))?;
        // None cannot change reader precision or invoke date/default protocols.
        // Keep iteration and final validation while avoiding general dispatch.
        if item.is_none() {
            rows.missing();
            continue;
        }
        let parsed = read_item(&item).map_err(|e| {
            crate::error_context::item(py, e, "Pldt", "data", row, Some(&item), false)
        })?;
        match parsed {
            None => rows.missing(),
            Some((parsed, instant)) => {
                let source = (|| -> PyResult<usize> {
                    Ok(if instant && tz.is_some() {
                        0
                    } else {
                        match parsed.zone {
                            Zone::Naive => 0,
                            Zone::Offset(offset) => rows
                                .offset(offset)
                                .map_err(|error| error.at(row).python(py, "Pldt"))?,
                            Zone::Object(value) => rows
                                .zone(prepare_host_zone(value.bind(py))?)
                                .map_err(|error| error.at(row).python(py, "Pldt"))?,
                        }
                    })
                })()
                .map_err(|error| {
                    crate::error_context::item(py, error, "Pldt", "data", row, Some(&item), false)
                })?;
                rows.push(parsed.nanos, source, instant, parsed.unit);
            }
        }
    }
    rows.include_unit(reader.unit);
    let fallback;
    let policy = if let Some(value) = policy.as_ref() {
        &value.value
    } else {
        fallback = super::zones::Policies::strict();
        &fallback
    };
    let mut result = rows
        .finish(
            Default::default(),
            requested,
            tz.as_ref().map(|value| &value.value),
            policy,
            false,
        )
        .map_err(|error| error.python(py, "Pldt"))?;
    if let Some(name) = name {
        super::input::rename(&mut result, name)?;
    }
    super::export(py, &result, target)
}

#[pyfunction]
fn _pldt_register_missing(py: Python<'_>, na: Py<PyAny>, nat: Py<PyAny>) {
    crate::date_input::register_missing(py, na, nat);
}

#[pyfunction]
#[pyo3(signature=(source,unit,copy,tz,policy))]
fn _pldt_input_eager<'py>(
    source: &Bound<'py, PyAny>,
    unit: Option<&str>,
    copy: Truth,
    tz: Option<PyRef<'_, Context>>,
    policy: PyRef<'_, PolicyContext>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = source.py();
    let input = super::carrier::Snapshot::capture(source)?.read()?;
    _pldt_native(
        input,
        super::export::series_type(py)?,
        unit,
        copy,
        Truth(false),
        None,
        None,
        tz,
        Some(policy),
    )
}

pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(_pldt_input_eager, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_as_unit, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_native, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_objects, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_register_missing, module)?)
}

pub(super) fn rename(result: &mut Series, name: &Bound<'_, PyAny>) -> PyResult<()> {
    result.rename(column_name(name)?.into());
    Ok(())
}

pub(super) fn column_name<'a>(name: &'a Bound<'_, PyAny>) -> PyResult<&'a str> {
    let text = name
        .cast::<PyString>()
        .map_err(|_| crate::error_context::type_error("name must be a string"))?;
    crate::error_context::argument_text(text, "name")
}
