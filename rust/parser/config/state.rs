//! Versioned pickle snapshots and atomic restoration.

use super::edit::{
    NAMES, NamespaceEntries, build_display, dict_entries, replace_entries, set_entries,
};
use super::{Configs, ZoneMap, edit, new_display_cache, read, write, zones};
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyDict, PyInt, PySet, PyString, PyTuple};
use std::sync::Arc;

const STATE_TAG: &str = "rstimes.Configs";
fn snapshot_state(slf: &Bound<'_, Configs>) -> PyResult<Py<PyAny>> {
    let py = slf.py();
    let (flags, all, zones) = {
        let cfg = read(slf)?;
        (cfg.flags(), cfg.owners.clone(), cfg.zones.clone())
    };
    let mut containers = Vec::with_capacity(8);
    for (i, owner) in all.into_iter().enumerate() {
        containers.push(build_display(py, &owner, i)?);
    }
    let namespaces = PyTuple::new(py, containers)?;
    let regions = zones::names(py, &zones)?;
    Ok((STATE_TAG, 2, flags.0, flags.1, namespaces, regions)
        .into_pyobject(py)?
        .into_any()
        .unbind())
}
pub(super) fn reduction(slf: &Bound<'_, Configs>) -> PyResult<Py<PyAny>> {
    let restore = slf
        .py()
        .import("rstimes.parser")?
        .getattr("_restore_configs")
        .map_err(crate::error_context::external)?;
    Ok((restore, (), snapshot_state(slf)?)
        .into_pyobject(slf.py())?
        .into_any()
        .unbind())
}

/// Allocate the fixed configuration type for the versioned pickle protocol.
#[pyfunction]
#[pyo3(signature=(*args))]
pub(super) fn _restore_configs(args: &Bound<'_, PyTuple>) -> PyResult<Configs> {
    if !args.is_empty() {
        return Err(crate::error_context::value_error(
            "Unsupported legacy Configs pickle format",
        ));
    }
    Ok(Configs::empty())
}

impl Configs {
    pub(super) fn restore_state(slf: &Bound<'_, Self>, state: &Bound<'_, PyAny>) -> PyResult<()> {
        let _edit = edit(slf, "Configs.__setstate__")?;
        (|| {
            let state = state.cast_exact::<PyTuple>().map_err(|_| {
                crate::error_context::expected_type(state, "", "state", "an exact tuple")
            })?;
            if !matches!(state.len(), 5 | 6) {
                return Err(crate::error_context::value_error(
                    "Configs restore: unsupported state format",
                ));
            }
            let tag = state.get_item(0)?;
            let version = state.get_item(1)?;
            if !tag.is_exact_instance_of::<PyString>() {
                return Err(crate::error_context::expected_type(
                    &tag,
                    "",
                    "state.tag",
                    "an exact str",
                ));
            }
            if !version.is_exact_instance_of::<PyInt>() {
                return Err(crate::error_context::expected_type(
                    &version,
                    "",
                    "state.version",
                    "an exact int",
                ));
            }
            if tag.extract::<String>()? != STATE_TAG {
                return Err(crate::error_context::argument(
                    slf.py(),
                    crate::error_context::value_error("unsupported configuration state tag"),
                    "",
                    "state.tag",
                    &tag,
                ));
            }
            if !((state.len() == 5 && version.eq(1)?) || (state.len() == 6 && version.eq(2)?)) {
                return Err(crate::error_context::argument(slf.py(), crate::error_context::value_error(
                    "unsupported version for this state layout; use a snapshot produced by this package"), "", "state.version", &version));
            }
            let year = state.get_item(2)?;
            let year = year
                .cast_exact::<PyBool>()
                .map_err(|_| {
                    crate::error_context::expected_type(
                        &year,
                        "",
                        "state.yearfirst",
                        "an exact bool",
                    )
                })?
                .is_true();
            let day = state.get_item(3)?;
            let day = day
                .cast_exact::<PyBool>()
                .map_err(|_| {
                    crate::error_context::expected_type(&day, "", "state.dayfirst", "an exact bool")
                })?
                .is_true();
            let values = state.get_item(4)?;
            let values = values.cast_exact::<PyTuple>().map_err(|_| {
                crate::error_context::expected_type(
                    &values,
                    "",
                    "state.namespaces",
                    "an exact tuple",
                )
            })?;
            if values.len() != 8 {
                return Err(crate::error_context::value_error(
                    "Configs state requires eight namespaces",
                ));
            }
            let temporary = Py::new(slf.py(), Self::empty())?;
            let temporary = temporary.bind(slf.py());
            for (i, namespace) in NAMES.iter().enumerate() {
                let value = values.get_item(i)?;
                // Capture owned entries before canonical validation; source edits
                // cannot substitute a different value before preparation/application.
                let entries: NamespaceEntries = if i < 3 {
                    let tokens = value.cast_exact::<PySet>().map_err(|_| {
                        crate::error_context::expected_type(
                            &value, "", &format!("state.{namespace}"), "an exact set",
                        )
                    })?;
                    set_entries(tokens.as_any())?
                } else {
                    let mapping = value.cast_exact::<PyDict>().map_err(|_| {
                        crate::error_context::expected_type(
                            &value, "", &format!("state.{namespace}"), "an exact dict",
                        )
                    })?;
                    dict_entries(mapping)
                };
                for (token, number) in &entries {
                    let token = token.bind(slf.py());
                    if !token.is_exact_instance_of::<PyString>() {
                        return Err(crate::error_context::expected_type(
                            token, "", &format!("state.{namespace} {}", if i < 3 { "token" } else { "key" }), "an exact str",
                        ));
                    }
                    if let Some(number) = number {
                        let number = number.bind(slf.py());
                        if !number.is_exact_instance_of::<PyInt>() {
                            return Err(crate::error_context::expected_type(
                                number, "", &format!("state.{namespace} value"), "an exact int",
                            ));
                        }
                    }
                }
                replace_entries(temporary, i, entries)?;
            }
            let regions = if state.len() == 6 {
                let keys = state.get_item(5)?;
                // Snapshot containers must have the advertised shape even when
                // the local machine cannot load any named timezone.
                keys.cast_exact::<PySet>().map_err(|_| {
                    crate::error_context::expected_type(&keys, "", "state.tzone", "an exact set")
                })?;
                zones::from_set(Some(&keys), true)?
            } else {
                ZoneMap::new()
            };
            let mut unavailable: Vec<_> = regions
                .values()
                .filter(|zone| zone.object.is_none())
                .map(|zone| zone.key.as_str())
                .collect();
            if !unavailable.is_empty() {
                unavailable.sort_unstable();
                let shown = unavailable.iter().map(|key| {
                    crate::error_context::text_preview(slf.py(), key)
                }).collect::<PyResult<Vec<_>>>()?;
                let message = format!(
                    "Configs was restored, but these time zones are unavailable: {}. \
                     Parsing with these zones and ignoretz=False will fail. \
                     Restore the configuration again after making the time zone data available.",
                    shown.join(", ")
                );
                // Emit before committing: warnings configured as errors must not
                // leave an existing configuration partly restored.
                slf.py()
                    .import("warnings")?
                    .getattr("warn")
                    .map_err(crate::error_context::external)?
                    .call1((
                        message,
                        slf.py().get_type::<pyo3::exceptions::PyRuntimeWarning>(),
                    ))
                    .map_err(crate::error_context::external)?;
            }
            let incoming = read(temporary)?.owners.clone();
            let retired = {
                let mut cfg = write(slf)?;
                cfg.yearfirst = year;
                cfg.dayfirst = day;
                (
                    std::mem::replace(&mut cfg.owners, incoming),
                    std::mem::replace(&mut cfg.cache, new_display_cache()),
                    std::mem::replace(&mut cfg.zones, Arc::new(regions)),
                )
            };
            drop(retired);
            Ok(())
        })()
        .map_err(|error| {
            crate::error_context::argument(slf.py(), error, "Configs.__setstate__", "state", state)
        })
    }
}
