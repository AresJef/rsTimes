//! Once-prepared host policies and their Python-free native execution values.
pub(super) use crate::host_zone::zone_error as error;
use crate::parser::Truth;
use crate::temporal_zone::{Zone, ZoneData};
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::PyDict;
pub(super) use rstimes_polars::zones::Policies;

static HOST_RESOLVER: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
/// Real Python source protocols stay at the host boundary, outside workers.
pub(super) fn prepare_host_zone(value: &Bound<'_, PyAny>) -> PyResult<Zone> {
    let py = value.py();
    let resolver = crate::python_cache::get_or_prepare(&HOST_RESOLVER, py, || {
        py.import("rstimes._pldt.tz")?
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
        crate::py_serde::to_dict(py, &self.value.snapshot())
    }
}

#[pyclass(frozen, skip_from_py_object, name = "_PldtPolicyContext")]
pub(super) struct PolicyContext {
    pub(super) value: Policies,
}
#[pymethods]
impl PolicyContext {
    fn plugin_kwargs<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
        crate::py_serde::to_dict(py, &self.value)
    }
    #[getter]
    fn infers(&self) -> bool {
        self.value.infer()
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
    Ok(PolicyContext {
        value: Policies(crate::host_zone::decode_policies(
            ambiguous,
            nonexistent,
            expression_mask.0,
            "Pldt",
        )?),
    })
}

pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_class::<Context>()?;
    module.add_class::<PolicyContext>()?;
    module.add_function(wrap_pyfunction!(_pldt_zone_context, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_named_zone_context, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_tzdb_info, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_available_zones, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_policies, module)?)
}
