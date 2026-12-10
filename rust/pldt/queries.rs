//! Direct calendar/condition results and typed tables, without date objects.
use super::finish::PythonFailure;
use super::finish::{Failure, Kind};
use crate::temporal_zone::Zone;
use pyo3::prelude::*;
use pyo3_polars::PySeries;
use rstimes_polars::queries::*;
use std::sync::OnceLock;
/// Validate native rules before publishing the shared first successful identity.
/// Workers retain only Rust rules; no Python access or discovery occurs per row.
pub(super) fn local_rules() -> Result<Zone, Failure> {
    static LOCAL: OnceLock<Zone> = OnceLock::new();
    if let Some(zone) = LOCAL.get() {
        return Ok(zone.clone());
    }
    let key = if let Some(key) = crate::localization::local_timezone_identity() {
        std::borrow::Cow::Borrowed(key)
    } else {
        std::borrow::Cow::Owned(match std::env::var("TZ") {
            Ok(name) => name.strip_prefix(':').unwrap_or(&name).to_owned(),
            Err(std::env::VarError::NotPresent) => iana_time_zone::get_timezone().map_err(|e| {
                Failure::new(Kind::Value, format!("local timezone is unavailable: {e}"))
            })?,
            Err(error) => {
                return Err(Failure::new(
                    Kind::Value,
                    format!("local timezone is invalid: {error}"),
                ));
            }
        })
    };
    let load = |key: &str| {
        Zone::named(key).map_err(|e| {
            Failure::new(
                Kind::Value,
                format!("local timezone {key:?} is unavailable: {e}"),
            )
        })
    };
    let zone = load(&key)?;
    let winner = crate::localization::publish_local_timezone_identity(&key);
    let zone = if winner == key.as_ref() {
        zone
    } else {
        load(winner)?
    };
    let _ = LOCAL.set(zone.clone());
    Ok(LOCAL.get().cloned().unwrap_or(zone))
}

#[pyfunction]
fn _pldt_query_clock() -> (i64, i64) {
    let value = crate::clock::system_nanos(std::time::SystemTime::now());
    ((value >> 64) as i64, value as i64)
}
#[pyfunction]
#[pyo3(signature=(source,code,entry,target=None,scalar=false,reference=None))]
fn _pldt_query(
    py: Python<'_>,
    source: PySeries,
    code: u8,
    entry: String,
    target: Option<PySeries>,
    scalar: bool,
    reference: Option<(i64, i64)>,
) -> PyResult<PySeries> {
    let options = Options {
        version: 1,
        code,
        scalar,
        reference,
        entry,
    };
    let mut inputs = vec![source.0];
    if let Some(target) = target {
        inputs.push(target.0);
    }
    py.detach(|| execute(&inputs, &options, local_rules))
        .map(PySeries)
        .map_err(|e| e.python(py, &options.entry))
}
pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(_pldt_query, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_query_clock, module)?)
}
