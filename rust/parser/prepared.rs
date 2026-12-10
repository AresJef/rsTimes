//! Python-side preparation only. The resulting worker context owns native
//! values and is never permitted to retain a cfg/default Python object.
use super::config::{Configs, NativeRules};
use super::{Truth, native};
use pyo3::prelude::*;
use pyo3::types::PyDict;
use rstimes_core::parser::rules::NativeRulesData;

/// Versioned values accepted by the official plugin kwargs decoder.
#[derive(Clone, serde::Serialize, serde::Deserialize)]
pub(crate) struct TextData {
    pub(crate) options: native::Options,
    pub(crate) strict: bool,
    pub(crate) rules: Option<NativeRulesData>,
}

impl<'py> IntoPyObject<'py> for TextData {
    type Target = PyDict;
    type Output = Bound<'py, PyDict>;
    type Error = PyErr;

    fn into_pyobject(self, py: Python<'py>) -> PyResult<Self::Output> {
        let data = PyDict::new(py);
        let options = PyDict::new(py);
        options.set_item("default", self.options.default)?;
        options.set_item("yearfirst", self.options.yearfirst)?;
        options.set_item("dayfirst", self.options.dayfirst)?;
        options.set_item("isoformat", self.options.isoformat)?;
        data.set_item("options", options)?;
        data.set_item("strict", self.strict)?;
        let rules = self
            .rules
            .map(|rules| -> PyResult<_> {
                let value = PyDict::new(py);
                value.set_item("version", rules.version)?;
                value.set_item("tables", rules.tables)?;
                let regions = rules
                    .regions
                    .into_iter()
                    .map(|(token, region)| -> PyResult<_> {
                        let value = PyDict::new(py);
                        value.set_item("key", region.key)?;
                        value.set_item("available", region.available)?;
                        value.set_item("fixed_offset_us", region.fixed_offset_us)?;
                        Ok((token, value))
                    })
                    .collect::<PyResult<Vec<_>>>()?;
                value.set_item("regions", regions)?;
                value.set_item("flags", rules.flags)?;
                Ok(value)
            })
            .transpose()?;
        data.set_item("rules", rules)?;
        Ok(data)
    }
}

/// A prepared eager call may reuse native Arc ownership directly. Expressions
/// export values through the official serde boundary; no process-global IDs.
#[pyclass(frozen, skip_from_py_object, name = "_PldtTextContext")]
pub(crate) struct TextContext {
    pub(crate) rules: NativeRules,
    pub(crate) options: native::Options,
    pub(crate) strict: bool,
    custom_rules: bool,
}

impl TextContext {
    /// Prepare one immediate native batch after its real default conversion.
    /// Callers validate cfg before entering; the result retains no Python owner.
    pub(crate) fn eager(
        py: Python<'_>,
        cfg: Option<&Bound<'_, PyAny>>,
        default: Option<&Bound<'_, PyAny>>,
        yearfirst: Option<bool>,
        dayfirst: Option<bool>,
        isoformat: bool,
        strict: bool,
    ) -> PyResult<Self> {
        let cfg = cfg.filter(|value| !value.is_none());
        let default =
            super::prepare_default(py, default, yearfirst, dayfirst, isoformat, cfg, strict)?;
        let rules = match cfg {
            Some(value) => super::config::read(value.cast::<Configs>()?)?.native_snapshot(),
            None => NativeRules::library(),
        };
        Ok(Self {
            rules,
            options: native::Options {
                default,
                yearfirst,
                dayfirst,
                isoformat,
            },
            strict,
            custom_rules: cfg.is_some(),
        })
    }
}

#[pymethods]
impl TextContext {
    /// Return immutable values for one versioned plugin preparation.
    fn plugin_kwargs<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
        TextData {
            options: self.options,
            strict: self.strict,
            rules: self.custom_rules.then(|| self.rules.data()),
        }
        .into_pyobject(py)
    }
}

/// Expressions freeze cfg first, then resolve the independent default against
/// that snapshot. Immediate native-string callers resolve real default callbacks
/// first and snapshot the resulting live cfg, preserving the eager contract.
#[pyfunction]
#[allow(clippy::too_many_arguments)]
#[pyo3(signature=(*,cfg=None,default=None,yearfirst=None,dayfirst=None,isoformat=Truth(true),strict=Truth(false),expression=Truth(true)))]
fn _pldt_prepare_text(
    py: Python<'_>,
    cfg: Option<&Bound<'_, PyAny>>,
    default: Option<&Bound<'_, PyAny>>,
    yearfirst: Option<Truth>,
    dayfirst: Option<Truth>,
    isoformat: Truth,
    strict: Truth,
    expression: Truth,
) -> PyResult<TextContext> {
    let cfg = cfg.filter(|value| !value.is_none());
    if let Some(value) = cfg {
        value.cast::<Configs>().map_err(|_| {
            crate::error_context::expected_type(
                value,
                "Pldt.parse",
                "cfg",
                "a Configs instance or None",
            )
        })?;
    }
    let frozen = if expression.0 {
        cfg.map(|value| {
            Py::new(
                py,
                super::config::read(value.cast::<Configs>()?)?.independent(),
            )
        })
        .transpose()?
    } else {
        None
    };
    let selected = frozen.as_ref().map(|value| value.bind(py).as_any()).or(cfg);
    let yearfirst = yearfirst.map(|value| value.0);
    let dayfirst = dayfirst.map(|value| value.0);
    TextContext::eager(
        py,
        selected,
        default,
        yearfirst,
        dayfirst,
        isoformat.0,
        strict.0,
    )
}

pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_class::<TextContext>()?;
    module.add_function(wrap_pyfunction!(_pldt_prepare_text, module)?)
}
