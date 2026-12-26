//! Python-side preparation only. The resulting worker context owns native
//! values and is never permitted to retain a cfg/default Python object.
use super::config::{Configs, NativeRules};
use super::fields::{Lenient, Nano, Strict};
use super::{Truth, native};
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyString};
use rstimes_polars::wire::TextData;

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
            super::prepare_default(py, default, yearfirst, dayfirst, isoformat, cfg, strict)
                .map_err(|error| match default {
                    Some(value) => crate::error_context::argument(py, error, "", "default", value),
                    None => error,
                })?;
        let rules = match cfg {
            Some(value) => super::config::read_rules(value.cast::<Configs>()?)?,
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
        crate::py_serde::to_dict(
            py,
            &TextData {
                options: self.options,
                strict: self.strict,
                rules: self.custom_rules.then(|| self.rules.data()),
            },
        )
    }
}

/// Expressions freeze cfg first, then resolve the independent default against
/// that snapshot. Immediate native-string callers resolve real default callbacks
/// first and snapshot the resulting live cfg, preserving the eager contract.
#[pyfunction]
#[expect(
    clippy::too_many_arguments,
    reason = "PyO3 binds the keyword-only parser options and expression mode individually"
)]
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
    let configuration = cfg
        .map(|value| {
            value.cast::<Configs>().map_err(|_| {
                crate::error_context::expected_type(
                    value,
                    "Pldt.parse",
                    "cfg",
                    "a Configs instance or None",
                )
            })
        })
        .transpose()?;
    let yearfirst = yearfirst.map(|value| value.0);
    let dayfirst = dayfirst.map(|value| value.0);
    if let Some(configuration) = configuration.filter(|_| expression.0) {
        let frozen = super::config::freeze_expression_config(configuration)?;
        let default = if let Some(text) = default.and_then(|value| value.cast::<PyString>().ok()) {
            if strict.0 {
                super::prepare_snapshot_default::<Nano<Strict>>(
                    text,
                    yearfirst,
                    dayfirst,
                    isoformat.0,
                    &frozen,
                )
            } else {
                super::prepare_snapshot_default::<Nano<Lenient>>(
                    text,
                    yearfirst,
                    dayfirst,
                    isoformat.0,
                    &frozen,
                )
            }
        } else {
            // Non-text defaults do not consult recognition rules, and may
            // call Python. The owned snapshot holds no live configuration borrow.
            super::prepare_default(
                py,
                default,
                yearfirst,
                dayfirst,
                isoformat.0,
                None,
                strict.0,
            )
        }
        .map_err(|error| match default {
            Some(value) => crate::error_context::argument(py, error, "", "default", value),
            None => error,
        })?;
        return Ok(TextContext {
            rules: frozen.native_snapshot(),
            options: native::Options {
                default,
                yearfirst,
                dayfirst,
                isoformat: isoformat.0,
            },
            strict: strict.0,
            custom_rules: true,
        });
    }
    TextContext::eager(py, cfg, default, yearfirst, dayfirst, isoformat.0, strict.0)
}

pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_class::<TextContext>()?;
    module.add_function(wrap_pyfunction!(_pldt_prepare_text, module)?)
}
