//! Ownership-safe export to the Python Polars runtime.
use polars::prelude::*;
use polars_core::utils::arrow::ffi::{ArrowArrayStream, export_iterator};
use pyo3::ffi;
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyCapsule, PyType};
use std::ptr::NonNull;
use std::sync::Mutex;

static SERIES_TYPE: PyOnceLock<Py<PyType>> = PyOnceLock::new();
static IMPORT_STREAM: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
const STREAM_NAME: &std::ffi::CStr = c"arrow_array_stream";

#[pyclass(frozen)]
struct SeriesStream(Mutex<Option<Py<PyCapsule>>>);

#[pymethods]
impl SeriesStream {
    #[pyo3(signature = (_requested_schema=None))]
    fn __arrow_c_stream__(
        &self,
        _requested_schema: Option<&Bound<'_, PyAny>>,
    ) -> PyResult<Py<PyCapsule>> {
        let capsule = match self.0.lock() {
            Ok(mut guard) => Ok(guard.take()),
            Err(_) => Err(()),
        };
        capsule
            .map_err(|()| crate::error_context::runtime("Series export lock poisoned"))?
            .ok_or_else(|| crate::error_context::runtime("Series export was already consumed"))
    }
}

unsafe extern "C" fn release_capsule(capsule: *mut ffi::PyObject) {
    // SAFETY: CPython passes the live capsule registered by stream_capsule.
    // Use its current name because the consumer may rename the capsule.
    let stream = unsafe {
        ffi::PyCapsule_GetPointer(capsule, ffi::PyCapsule_GetName(capsule))
            .cast::<ArrowArrayStream>()
    };
    if !stream.is_null() {
        // SAFETY: stream_capsule registered one Box for this pointer. The
        // Arrow C Stream move protocol clears the producer's release member
        // when the consumer moves the contents. Dropping the Box releases an
        // unconsumed stream and only frees the shell of a moved stream.
        let owner = unsafe { Box::from_raw(stream) };
        if let Err(payload) = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| drop(owner)))
        {
            // Even a panicking payload destructor must not unwind across CPython.
            std::mem::forget(payload);
        }
    }
}

fn stream_capsule(py: Python<'_>, stream: ArrowArrayStream) -> PyResult<Bound<'_, PyCapsule>> {
    let mut stream = Box::new(stream);
    // SAFETY: the Box keeps the aligned pointer valid during construction.
    // On success the capsule destructor takes ownership. On failure CPython
    // created no capsule and the local Box still owns the stream.
    let capsule = unsafe {
        PyCapsule::new_with_pointer_and_destructor(
            py,
            NonNull::from(stream.as_mut()).cast(),
            STREAM_NAME,
            Some(release_capsule),
        )
    }?;
    let _ = Box::into_raw(stream);
    Ok(capsule)
}

fn series_stream(source: Series) -> ArrowArrayStream {
    let compat = CompatLevel::newest();
    let field = source.dtype().to_arrow_field(source.name().clone(), compat);
    let chunks = (0..source.chunks().len()).map(move |index| Ok(source.to_arrow(index, compat)));
    export_iterator(Box::new(chunks), field)
}

static PUBLIC_TYPE: PyOnceLock<Py<PyType>> = PyOnceLock::new();
static SERIES_WRAP: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
static PUBLIC_WRAP: PyOnceLock<Py<PyAny>> = PyOnceLock::new();

pub(super) fn series_type(py: Python<'_>) -> PyResult<&Bound<'_, PyType>> {
    let base = crate::python_cache::get_or_prepare(&SERIES_TYPE, py, || {
        Ok::<_, PyErr>(
            py.import("polars.series.series")?
                .getattr("Series")?
                .cast_into::<PyType>()?
                .unbind(),
        )
    })?;
    Ok(base.bind(py))
}

pub(super) fn public_type(py: Python<'_>) -> PyResult<&Bound<'_, PyType>> {
    let public = crate::python_cache::get_or_prepare(&PUBLIC_TYPE, py, || {
        Ok::<_, PyErr>(
            py.import("rstimes.pldt")?
                .getattr("Pldt")?
                .cast_into::<PyType>()?
                .unbind(),
        )
    })?;
    Ok(public.bind(py))
}

fn wrapper<'py>(
    target: &Bound<'py, PyAny>,
    cache: &'static PyOnceLock<Py<PyAny>>,
) -> PyResult<&'py Bound<'py, PyAny>> {
    let py = target.py();
    let wrap = crate::python_cache::get_or_prepare(cache, py, || {
        target.getattr("_from_pyseries").map(Bound::unbind)
    })?;
    Ok(wrap.bind(py))
}

pub(super) fn wrap_base<'py>(handle: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    wrapper(series_type(handle.py())?, &SERIES_WRAP)?.call1((handle,))
}

pub(crate) fn export<'py>(
    py: Python<'py>,
    result: &Series,
    target: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let base = series_type(py)?;
    let target_type = target.cast::<PyType>().map_err(|_| {
        crate::error_context::type_error("Series export target must be a Polars Series class")
    })?;
    if !target_type.is_subclass(base)? {
        return Err(crate::error_context::type_error(
            "Series export target must be a Polars Series class",
        ));
    }
    let wrap = if target.is(base) {
        wrapper(target, &SERIES_WRAP)?.clone()
    } else if target.is(public_type(py)?) {
        wrapper(target, &PUBLIC_WRAP)?.clone()
    } else {
        target.getattr("_from_pyseries")?
    };
    let import = crate::python_cache::get_or_prepare(&IMPORT_STREAM, py, || {
        Ok::<_, PyErr>(
            py.import("polars._plr")?
                .getattr("PySeries")?
                .getattr("from_arrow_c_stream")?
                .unbind(),
        )
    })?;
    // SeriesExport::Drop only frees the schema and array shells. Its SDK
    // consumer uses ptr::read, which leaves no move marker in the original.
    // The C Stream consumer instead clears release on transfer, and the
    // target runs only after the official runtime owns the imported PySeries.
    // Arrow C field names are C strings. Keep embedded NULs out of the
    // schema callback and restore the name on the imported native shell.
    let original_name = result.name().as_str();
    let restore_name = original_name.as_bytes().contains(&0);
    let mut carrier = result.clone();
    if restore_name {
        carrier.rename(PlSmallStr::EMPTY);
    }
    let capsule = stream_capsule(py, series_stream(carrier))?;
    let source = Py::new(py, SeriesStream(Mutex::new(Some(capsule.unbind()))))?;
    let imported = import.bind(py).call1((source,))?;
    if restore_name {
        imported.call_method1("rename", (original_name,))?;
    }
    wrap.call1((imported,))
}

#[cfg(test)]
mod tests {
    use super::*;
    use polars_core::utils::arrow::ffi::ArrowArrayStreamReader;
    use std::sync::{
        Arc,
        atomic::{AtomicUsize, Ordering},
    };

    struct DropProbe(Arc<AtomicUsize>);

    impl Drop for DropProbe {
        fn drop(&mut self) {
            self.0.fetch_add(1, Ordering::Relaxed);
        }
    }

    #[test]
    fn capsule_destructor_releases_an_unconsumed_stream_once() -> PyResult<()> {
        Python::initialize();
        Python::attach(|py| {
            let count = Arc::new(AtomicUsize::new(0));
            let probe = DropProbe(count.clone());
            let iterator = std::iter::from_fn(move || {
                let _ = &probe;
                None
            });
            let field = DataType::Int64.to_arrow_field("x".into(), CompatLevel::newest());
            let stream = export_iterator(Box::new(iterator), field);
            let capsule = stream_capsule(py, stream)?;
            assert_eq!(count.load(Ordering::Relaxed), 0);
            drop(capsule);
            assert_eq!(count.load(Ordering::Relaxed), 1);
            Ok(())
        })
    }

    #[test]
    fn abandoned_and_moved_streams_release_the_iterator_once() {
        let count = Arc::new(AtomicUsize::new(0));
        for moved in [false, true] {
            let probe = DropProbe(count.clone());
            let field = DataType::Int64.to_arrow_field("x".into(), CompatLevel::newest());
            let iterator = std::iter::from_fn(move || {
                let _ = &probe;
                None
            });
            let mut stream = export_iterator(Box::new(iterator), field);
            if moved {
                // Simulate the Arrow stream move by replacing the producer
                // with the protocol's released value.
                let consumer = std::mem::replace(&mut stream, ArrowArrayStream::empty());
                drop(stream);
                assert_eq!(count.load(Ordering::Relaxed), 1);
                // SAFETY: consumer owns a live Arrow stream from export_iterator.
                let reader = unsafe { ArrowArrayStreamReader::try_new(Box::new(consumer)) };
                assert!(reader.is_ok());
                drop(reader);
            } else {
                drop(stream);
            }
        }
        assert_eq!(count.load(Ordering::Relaxed), 2);
    }
}
