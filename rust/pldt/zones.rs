//! Once-prepared host policies and their Python-free native execution values.
use crate::parser::Truth;
use crate::temporal_zone::{Zone, ZoneData, ZoneError};
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyDelta, PyDeltaAccess, PyDict, PyString, PyType};
pub(super) use rstimes_polars::zones::Policies;
use rstimes_polars::zones::{Ambiguous, Nonexistent};

static HOST_RESOLVER: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
/// Check native named provenance and live behavior without business hooks.
///
/// Parameters
/// ----------
/// value : object
///     A ZoneInfo subclass instance being prepared as a native target.
/// base : type
///     The original standard ZoneInfo type.
/// storage_type : type
///     The builtin get-set descriptor type for real instance storage.
///
/// Returns
/// -------
/// bool
///     Whether provenance, methods and storage retain native named IANA rules.
///     File-origin rules return false; lookup/metadata failures propagate.
///     No mutable class capability or business owner is cached.
#[pyfunction]
fn _pldt_native_zone_rules(
    value: &Bound<'_, PyAny>,
    base: &Bound<'_, PyType>,
    storage_type: &Bound<'_, PyType>,
) -> PyResult<bool> {
    crate::host_zone::native_named_zone_rules(value, base, storage_type)
}

/// Real Python source protocols stay at the host boundary, outside workers.
pub(super) fn prepare_host_zone(value: &Bound<'_, PyAny>) -> PyResult<Zone> {
    let py = value.py();
    let resolver = crate::python_cache::get_or_prepare(&HOST_RESOLVER, py, || {
        py.import("rstimes._pldt_timezone")?
            .getattr("prepare_timezone")
            .map(Bound::unbind)
    })?;
    // This is an implicit rule from a source or local resolver. Its public
    // reader owns the actual data/date/time/endpoint location, not "tz".
    let context = resolver.bind(py).call1((value, py.None()))?;
    Ok(context.cast::<Context>()?.borrow().value.clone())
}

/// No source Python tzinfo is held by this immutable native context.
#[pyclass(frozen, skip_from_py_object, name = "_PldtZoneContext")]
pub(super) struct Context {
    pub(super) value: Zone,
}
#[pymethods]
impl Context {
    #[getter]
    fn key(&self) -> &str {
        self.value.key()
    }
    #[getter]
    fn fixed_seconds(&self) -> Option<i32> {
        self.value.fixed_seconds()
    }
    fn plugin_kwargs<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
        let snapshot = self.value.snapshot();
        let data = PyDict::new(py);
        data.set_item("key", snapshot.key)?;
        data.set_item("data", snapshot.data)?;
        data.set_item("fixed_seconds", snapshot.fixed_seconds)?;
        Ok(data)
    }
}

#[pyclass(frozen, skip_from_py_object, name = "_PldtPolicyContext")]
pub(super) struct PolicyContext {
    pub(super) value: Policies,
}
#[pymethods]
impl PolicyContext {
    fn plugin_kwargs<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
        let result = PyDict::new(py);
        result.set_item(
            "ambiguous",
            match self.value.ambiguous {
                Ambiguous::Raise => "raise",
                Ambiguous::Missing => "missing",
                Ambiguous::Infer => "infer",
                Ambiguous::First => "first",
                Ambiguous::Second => "second",
                Ambiguous::Mask => "mask",
            },
        )?;
        result.set_item(
            "nonexistent",
            match self.value.nonexistent {
                Nonexistent::Raise => "raise",
                Nonexistent::Missing => "missing",
                Nonexistent::Forward => "forward",
                Nonexistent::Backward => "backward",
                Nonexistent::Shift => "shift",
            },
        )?;
        result.set_item("mask", &self.value.mask)?;
        result.set_item(
            "shift_ns",
            (
                (self.value.shift_ns >> 64) as i64,
                self.value.shift_ns as i64,
            ),
        )?;
        Ok(result)
    }
    #[getter]
    fn infers(&self) -> bool {
        self.value.infer()
    }
}

pub(super) fn error(error: ZoneError) -> PyErr {
    match error {
        ZoneError::Type(message) => crate::error_context::type_error(message),
        ZoneError::Capacity(message) => crate::error_context::overflow(message),
        ZoneError::Value(message) => crate::error_context::value_error(message),
    }
}

#[pyfunction]
fn _pldt_zone_context(key: String, data: &[u8], fixed_seconds: Option<i32>) -> PyResult<Context> {
    Ok(Context {
        value: Zone::from_data(ZoneData {
            key,
            data: data.to_vec(),
            fixed_seconds,
        })
        .map_err(crate::error_context::value_error)?,
    })
}

#[pyfunction]
fn _pldt_named_zone_context(key: &str) -> PyResult<Context> {
    Ok(Context {
        value: Zone::named(key).map_err(crate::error_context::value_error)?,
    })
}

#[pyfunction]
fn _pldt_tzdb_info() -> (&'static str, &'static str, usize) {
    (
        crate::temporal_zone::DATABASE_VERSION,
        crate::temporal_zone::DATABASE_HASH,
        crate::temporal_zone::DATABASE_NAMES.len(),
    )
}

#[pyfunction]
fn _pldt_available_zones() -> Vec<&'static str> {
    static AVAILABLE: std::sync::OnceLock<Vec<&'static str>> = std::sync::OnceLock::new();
    AVAILABLE
        .get_or_init(|| {
            crate::temporal_zone::DATABASE_NAMES
                .iter()
                .copied()
                .filter(|key| {
                    Zone::named(key).is_ok()
                        && polars::prelude::TimeZone::opt_try_new(Some(*key)).is_ok()
                })
                .collect()
        })
        .clone()
}

#[pyfunction]
#[pyo3(signature=(ambiguous,nonexistent,expression_mask=Truth(false)))]
fn _pldt_policies(
    ambiguous: &Bound<'_, PyAny>,
    nonexistent: &Bound<'_, PyAny>,
    expression_mask: Truth,
) -> PyResult<PolicyContext> {
    let py = ambiguous.py();
    let mut mask = Vec::new();
    let choice = (|| -> PyResult<Ambiguous> {
        Ok(if expression_mask.0 {
        Ambiguous::Mask
    } else if crate::numeric::is_bool(ambiguous) {
        if crate::numeric::boolean(ambiguous)? {
            Ambiguous::First
        } else {
            Ambiguous::Second
        }
    } else if let Ok(text) = ambiguous.cast::<PyString>() {
        match text.to_str()? {
            "raise" => Ambiguous::Raise,
            "NaT" => Ambiguous::Missing,
            "infer" => Ambiguous::Infer,
            _ => {
                return Err(crate::error_context::value_error(
                    "ambiguous must be 'raise', 'NaT', 'infer', a true boolean or an equal-length boolean collection",
                ));
            }
        }
    } else {
        for (row, item) in ambiguous
            .try_iter()
            .map_err(crate::error_context::external)?
            .enumerate()
        {
            let item = item.map_err(crate::error_context::external)?;
            mask.push(u8::from(crate::numeric::boolean(&item).map_err(
                |error| {
                    crate::error_context::item(
                        py,
                        error,
                        "Pldt",
                        "ambiguous",
                        row,
                        Some(&item),
                        false,
                    )
                },
            )?));
        }
        Ambiguous::Mask
        })
    })().map_err(|error| crate::error_context::argument(py, error, "Pldt", "ambiguous", ambiguous))?;
    let mut shift_ns = 0;
    let missing = (|| -> PyResult<Nonexistent> {
        Ok(if let Ok(text) = nonexistent.cast::<PyString>() {
        match text.to_str()? {
            "raise" => Nonexistent::Raise,
            "NaT" => Nonexistent::Missing,
            "shift_forward" => Nonexistent::Forward,
            "shift_backward" => Nonexistent::Backward,
            _ => {
                return Err(crate::error_context::value_error(
                    "nonexistent must be 'raise', 'NaT', 'shift_forward', 'shift_backward' or one timedelta",
                ));
            }
        }
    } else {
        let delta = nonexistent.cast::<PyDelta>().map_err(|_| {
            crate::error_context::type_error(
                "nonexistent requires a supported policy string or one timedelta",
            )
        })?;
        shift_ns = if let Some(value) = crate::interop::duration_nanoseconds(nonexistent)? {
            value
        } else {
            (i128::from(delta.get_days()) * 86400 + i128::from(delta.get_seconds())) * 1_000_000_000
                + i128::from(delta.get_microseconds()) * 1000
        };
        Nonexistent::Shift
        })
    })().map_err(|error| crate::error_context::argument(py, error, "Pldt", "nonexistent", nonexistent))?;
    Ok(PolicyContext {
        value: Policies {
            ambiguous: choice,
            nonexistent: missing,
            mask,
            shift_ns,
        },
    })
}

/// Minimal private candidate proof path; public column wiring shares this data.
#[pyfunction]
fn _pldt_zone_probe(
    walls: Vec<Option<i128>>,
    zone: PyRef<'_, Context>,
    policy: PyRef<'_, PolicyContext>,
    unit: &str,
) -> PyResult<Vec<Option<i128>>> {
    let unit = crate::epoch::parse_unit(unit)?;
    policy.value.check_len(walls.len()).map_err(error)?;
    let mut pending = if policy.value.infer() && zone.value.fixed_seconds().is_none() {
        vec![None; walls.len()]
    } else {
        Vec::new()
    };
    let mut values = Vec::with_capacity(walls.len());
    for (row, value) in walls.into_iter().enumerate() {
        values.push(
            value
                .map(|wall| {
                    policy
                        .value
                        .localize(wall, &zone.value, unit, row, 0, &mut pending)
                })
                .transpose()
                .map_err(error)?
                .flatten(),
        );
    }
    policy
        .value
        .complete(&mut values, &pending)
        .map_err(error)?;
    Ok(values)
}

pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_class::<Context>()?;
    module.add_class::<PolicyContext>()?;
    module.add_function(wrap_pyfunction!(_pldt_zone_context, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_named_zone_context, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_native_zone_rules, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_tzdb_info, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_available_zones, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_policies, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_zone_probe, module)?)
}
