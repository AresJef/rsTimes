//! Own a shell before argument callbacks, and cross Arrow only after preparation.
use polars::prelude::*;
use pyo3::prelude::*;
use pyo3_polars::PySeries;

pub(super) struct Snapshot<'py> {
    shell: Bound<'py, PyAny>,
}

impl<'py> Snapshot<'py> {
    pub(super) fn capture(source: &Bound<'py, PyAny>) -> PyResult<Self> {
        let py = source.py();
        let base = super::export::series_type(py)?;
        let kind = source.get_type();
        let shell = if kind.is(base) || kind.is(super::export::public_type(py)?) {
            // Clone the native handle, not the Python reference. append() mutates
            // the caller's handle even when its Python identity is unchanged.
            let handle = source.getattr("_s")?.call_method0("clone")?;
            super::export::wrap_base(&handle)?
        } else {
            base.call_method1("to_frame", (source,))?
                .call_method0("to_series")?
        };
        Ok(Self { shell })
    }

    pub(super) fn has_values(&self) -> PyResult<bool> {
        Ok(self.shell.len()? != self.shell.call_method0("null_count")?.extract::<usize>()?)
    }

    pub(super) fn dtype(&self) -> PyResult<Bound<'py, PyAny>> {
        self.shell.getattr("dtype")
    }

    pub(super) fn read_checked(self, message: &'static str) -> PyResult<PySeries> {
        if self.dtype()?.call_method0("is_nested")?.is_truthy()? {
            return Err(crate::error_context::type_error(message));
        }
        self.extract()
    }

    pub(super) fn read(self) -> PyResult<PySeries> {
        if self.dtype()?.call_method0("is_nested")?.is_truthy()? {
            // Preserve M4's unsupported Boolean placeholder and validation order.
            return Ok(PySeries(
                BooleanChunked::full(PlSmallStr::EMPTY, false, self.shell.len()?).into_series(),
            ));
        }
        self.extract()
    }

    fn extract(self) -> PyResult<PySeries> {
        let handle = self.shell.getattr("_s")?;
        let name = handle.call_method0("name")?.extract::<String>()?;
        let hidden = name.contains('\0');
        if hidden {
            handle.call_method1("rename", ("",))?;
        }
        let mut series = self.shell.extract::<PySeries>()?;
        if hidden {
            series.0.rename(name.into());
        }
        Ok(series)
    }
}

/// Only a real Pldt subclass has a business constructor. Ordinary Series
/// subclasses get the public date class, and plain outputs bypass this path.
pub(super) fn date_result<'py>(
    source: &Bound<'py, PyAny>,
    result: &Series,
) -> PyResult<Bound<'py, PyAny>> {
    let py = source.py();
    let public = super::export::public_type(py)?;
    let cls = source.get_type();
    if cls.is(public) || !cls.is_subclass(public)? {
        super::export(py, result, public)
    } else {
        let plain = super::export(py, result, super::export::series_type(py)?)?;
        cls.call1((plain,))
    }
}

/// The SDK export also uses C field names. Restore on its new shell only.
pub(super) fn plain_result(py: Python<'_>, mut result: PySeries) -> PyResult<Bound<'_, PyAny>> {
    if !result.0.name().as_bytes().contains(&0) {
        return result.into_pyobject(py);
    }
    let name = result.0.name().clone();
    result.0.rename(PlSmallStr::EMPTY);
    let output = result.into_pyobject(py)?;
    output
        .getattr("_s")?
        .call_method1("rename", (name.as_str(),))?;
    Ok(output)
}
