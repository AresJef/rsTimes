//! Registered ZoneInfo objects; Python is used only at configuration/build boundaries.
use super::text::TextView;
use pyo3::ffi;
use pyo3::prelude::*;
use pyo3::types::{PySet, PyString};
use rstimes_core::parser::rules::{PrefixIndex, RegionSummary};
use rstimes_core::zone::key::{MAX_KEY_BYTES, is_normalized_relative_key, is_valid_lookup_key};
use std::collections::HashMap;
use std::sync::{Arc, OnceLock};

/// Construct one checked builtin datetime; user constructors are called later.
fn datetime<'py>(
    py: Python<'py>,
    values: [i32; 7],
    zone: &Bound<'py, PyAny>,
    fold: i32,
) -> PyResult<Bound<'py, PyAny>> {
    crate::interop::new_datetime_with_fold(py, values, Some(zone), fold)
}

/// Read fold only from the stored layout of a datetime default.
pub(crate) fn default_fold(default: Option<&Bound<'_, PyAny>>) -> i32 {
    // SAFETY: the predicate qualifies datetime storage, including true subclasses.
    default
        .filter(|value| unsafe { ffi::PyDateTime_Check(value.as_ptr()) != 0 })
        .map_or(0, |value| unsafe {
            i32::from(ffi::PyDateTime_DATE_GET_FOLD(value.as_ptr()))
        })
}

/// Borrow a previously registered ZoneInfo without validating a wall time.
pub(crate) fn object<'a, 'py>(
    py: Python<'py>,
    zone: &'a RegisteredZone,
    region_visible: bool,
) -> PyResult<&'a Bound<'py, PyAny>> {
    match zone.object.as_ref() {
        Some(object) => Ok(object.bind(py)),
        None => {
            const UNAVAILABLE: &str = "is unavailable on this machine; install timezone data and restore or register the configuration again";
            let message = if region_visible {
                let preview = crate::error_context::text_preview(py, &zone.key)?;
                format!("time zone {preview} {UNAVAILABLE}")
            } else {
                format!("the registered region {UNAVAILABLE}")
            };
            Err(crate::error_context::domain(py, "ParseError", message))
        }
    }
}

/// Build the requested wall fields; existence policy belongs to the output type.
pub(crate) fn resolve<'py>(
    py: Python<'py>,
    zone: &RegisteredZone,
    region_visible: bool,
    values: [i32; 7],
    default: Option<&Bound<'py, PyAny>>,
) -> PyResult<Bound<'py, PyAny>> {
    datetime(
        py,
        values,
        object(py, zone, region_visible)?,
        default_fold(default),
    )
}

pub(crate) struct RegisteredZone {
    pub(crate) key: String,
    pub(crate) object: Option<Py<PyAny>>,
    pub(crate) fixed_offset_us: Option<i64>,
}

#[derive(Default)]
pub(super) struct ZoneRegistry {
    entries: HashMap<Vec<u32>, Arc<RegisteredZone>>,
    summary: RegionSummary,
    prefix: OnceLock<PrefixIndex>,
}

impl Clone for ZoneRegistry {
    fn clone(&self) -> Self {
        Self {
            entries: self.entries.clone(),
            summary: self.summary.clone(),
            prefix: OnceLock::new(),
        }
    }
}

impl ZoneRegistry {
    pub(super) fn shared(self) -> Option<Arc<Self>> {
        (!self.entries.is_empty()).then(|| Arc::new(self))
    }
    pub(super) fn iter(&self) -> impl Iterator<Item = (&Vec<u32>, &Arc<RegisteredZone>)> {
        self.entries.iter()
    }
    pub(super) fn may_match_region_shape(&self, length: usize, first: u32) -> bool {
        self.summary.may_match_region_shape(length, first)
    }
    pub(super) fn may_match_region(&self, token: &[u32]) -> bool {
        self.summary.may_match_region(token)
    }
    pub(super) fn get(&self, token: &[u32]) -> Option<&Arc<RegisteredZone>> {
        if !self.may_match_region(token) {
            return None;
        }
        self.entries.get(token)
    }
    pub(super) fn longest(&self, input: &[u32]) -> Option<(Arc<RegisteredZone>, usize)> {
        self.prefix
            .get_or_init(|| PrefixIndex::new(&self.entries))
            .region(&self.entries, input)
    }
    pub(super) fn insert(
        &mut self,
        token: Vec<u32>,
        zone: Arc<RegisteredZone>,
    ) -> Option<Arc<RegisteredZone>> {
        self.prefix.take();
        self.summary.include(&token);
        self.entries.insert(token, zone)
    }
    pub(super) fn remove(
        registry: &mut Option<Arc<Self>>,
        token: &[u32],
    ) -> Option<Arc<RegisteredZone>> {
        let zones = registry.as_mut()?;
        zones.get(token)?;
        let zones = Arc::make_mut(zones);
        let retired = zones.entries.remove(token);
        if zones.entries.is_empty() {
            *registry = None;
        } else {
            zones.prefix.take();
            zones.summary = RegionSummary::default();
            for key in zones.entries.keys() {
                zones.summary.include(key);
            }
        }
        retired
    }
}

/// Validate serialized keys even when the receiving machine lacks zoneinfo.
fn key_text(value: &Bound<'_, PyAny>, restoring: bool) -> PyResult<String> {
    let text = value
        .cast::<PyString>()
        .map_err(|_| crate::error_context::expected_type(value, "", "key", "a str"))?;
    if !restoring && TextView::new(text).len() > MAX_KEY_BYTES {
        return Err(crate::error_context::domain(
            value.py(),
            "ConfigError",
            format!(
                "time zone key {} exceeds {MAX_KEY_BYTES} bytes",
                crate::error_context::unicode_preview(text)?
            ),
        ));
    }
    let key = text.extract::<String>().map_err(|error| {
        if error.is_instance_of::<pyo3::exceptions::PyUnicodeEncodeError>(value.py()) {
            let error = crate::error_context::caused_domain(
                value.py(),
                "ConfigError",
                "time zone key must contain valid Unicode characters".to_owned(),
                error,
            );
            crate::error_context::argument(value.py(), error, "", "key", value)
        } else {
            error
        }
    })?;
    if !is_normalized_relative_key(&key) {
        return Err(crate::error_context::domain(
            value.py(),
            "ConfigError",
            "a time zone key must be a normalized relative name, such as 'Asia/Shanghai'"
                .to_owned(),
        ));
    }
    if !restoring && !is_valid_lookup_key(&key) {
        return Err(crate::error_context::domain(
            value.py(),
            "ConfigError",
            format!(
                "invalid time zone key {}; provide an IANA name",
                crate::error_context::text_preview(value.py(), &key)?
            ),
        ));
    }
    Ok(key)
}

fn unavailable(py: Python<'_>, error: &PyErr, key: &str) -> PyResult<bool> {
    if crate::error_context::critical(py, error)? {
        return Ok(false);
    }
    let class = py
        .import("zoneinfo")?
        .getattr("ZoneInfoNotFoundError")
        .map_err(crate::error_context::external)?;
    Ok(error.is_instance(py, &class)
        || crate::localization::is_tzdata_directory_error(py, error.value(py), key))
}

/// Keep missing keys only during restore, so configuration intent survives.
pub(super) fn load(value: &Bound<'_, PyAny>, restoring: bool) -> PyResult<Arc<RegisteredZone>> {
    load_key(value.py(), key_text(value, restoring)?, restoring)
}

/// Load a previously validated owned key, outside any caller-owned iterator.
fn load_key(py: Python<'_>, key: String, restoring: bool) -> PyResult<Arc<RegisteredZone>> {
    if restoring && !is_valid_lookup_key(&key) {
        return Ok(Arc::new(RegisteredZone {
            key,
            object: None,
            fixed_offset_us: None,
        }));
    }
    let object = py
        .import("zoneinfo")
        .and_then(|m| {
            m.getattr("ZoneInfo")
                .map_err(crate::error_context::external)
        })
        .and_then(|cls| cls.call1((&key,)).map_err(crate::error_context::external));
    let object = match object {
        Ok(object) => Some(object.unbind()),
        Err(error) if unavailable(py, &error, &key)? => {
            if restoring {
                None
            } else {
                return Err(crate::error_context::caused_domain(
                    py,
                    "ConfigError",
                    format!(
                        "time zone {} is invalid or timezone data is unavailable; provide an installed IANA name",
                        crate::error_context::text_preview(py, &key)?,
                    ),
                    error,
                ));
            }
        }
        Err(error) => return Err(error),
    };
    let fixed_offset_us = match object.as_ref() {
        Some(zone) => crate::host_zone::fixed_zoneinfo_offset(zone.bind(py))?,
        None => None,
    };
    Ok(Arc::new(RegisteredZone {
        key,
        object,
        fixed_offset_us,
    }))
}

pub(super) fn from_set(
    value: Option<&Bound<'_, PyAny>>,
    restoring: bool,
) -> PyResult<ZoneRegistry> {
    let mut result = ZoneRegistry::default();
    if let Some(value) = value.filter(|v| !v.is_none()) {
        let values = value
            .cast::<PySet>()
            .map_err(|_| crate::error_context::expected_type(value, "", "keys", "a set"))?;
        // Validate all names before ZoneInfo can re-enter Python and mutate
        // the original set. The completed map is committed by the caller once.
        let mut keys = Vec::new();
        for item in values.try_iter().map_err(crate::error_context::external)? {
            let item = item.map_err(crate::error_context::external)?;
            keys.push(key_text(&item, restoring)?);
        }
        for key in keys {
            let zone = load_key(value.py(), key, restoring)?;
            result.insert(zone.key.chars().map(u32::from).collect(), zone);
        }
    }
    Ok(result)
}

pub(super) fn names<'py>(
    py: Python<'py>,
    zones: Option<&ZoneRegistry>,
) -> PyResult<Bound<'py, PySet>> {
    let Some(zones) = zones else {
        return PySet::empty(py);
    };
    PySet::new(py, zones.entries.values().map(|zone| zone.key.as_str()))
}

pub(super) fn token(value: &Bound<'_, PyAny>) -> PyResult<Vec<u32>> {
    let key = value
        .cast::<PyString>()
        .map_err(|_| crate::error_context::type_error("A time zone name must be a string."))?;
    let view = TextView::new(key);
    Ok(view.range(0, view.len()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn missing_deletion_neither_allocates_nor_detaches() {
        let mut registry = None;
        assert!(ZoneRegistry::remove(&mut registry, &[65]).is_none());
        assert!(registry.is_none());

        let mut zones = ZoneRegistry::default();
        zones.insert(
            vec![65],
            Arc::new(RegisteredZone {
                key: "A".to_owned(),
                object: None,
                fixed_offset_us: None,
            }),
        );
        let saved = Arc::new(zones);
        registry = Some(saved.clone());
        assert!(ZoneRegistry::remove(&mut registry, &[66]).is_none());
        assert!(
            registry
                .as_ref()
                .is_some_and(|current| Arc::ptr_eq(current, &saved))
        );
        assert!(ZoneRegistry::remove(&mut registry, &[65]).is_some());
        assert!(registry.is_none());
        assert!(saved.get(&[65]).is_some());
    }
}
