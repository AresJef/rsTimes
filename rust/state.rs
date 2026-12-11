//! Versioned serialization for this package's Delta objects.
//!
//! The state marker is rstimes.delta and the format version is 2. External state
//! is fully validated before allocating native state. Pickle can execute Python
//! code and is supported only for trusted data.

use crate::delta::Delta;

use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyCFunction, PyDict, PyInt, PyString, PyTuple};

static DEFAULT_STATE: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
static DELTA_STATE: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
static DELTA_REDUCE: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
static STATE_MARKER: PyOnceLock<Py<PyString>> = PyOnceLock::new();

/// Reuse only the immutable format name, never instance fields or metadata.
/// Normal module preparation initializes it; the existing reentry-safe cache
/// helper also permits a legitimate state request during partial import.
#[inline]
fn state_marker(py: Python<'_>) -> PyResult<&'static Py<PyString>> {
    crate::python_cache::get_or_prepare(&STATE_MARKER, py, || {
        Ok(PyString::new(py, "rstimes.delta").unbind())
    })
}

/// Retain the original native definitions before the class is exposed to users.
pub(crate) fn configure(py: Python<'_>) -> PyResult<()> {
    let _ = state_marker(py)?;
    let class = py.get_type::<Delta>();
    for (name, cache) in [
        ("__getstate__", &DELTA_STATE),
        ("__reduce__", &DELTA_REDUCE),
    ] {
        let method = crate::protocol::method_definition(&class, name)?
            .ok_or_else(|| crate::error_context::runtime("Delta state method is unavailable"))?;
        let _ = cache.set(py, method.unbind());
    }
    Ok(())
}

/// Resolve a subclass hook once, retaining that exact binding for the call.
fn custom_hook<'py>(
    slf: &Bound<'py, Delta>,
    name: &str,
    original: &PyOnceLock<Py<PyAny>>,
) -> PyResult<Option<Bound<'py, PyAny>>> {
    if slf.is_exact_instance_of::<Delta>() {
        return Ok(None);
    }
    let py = slf.py();
    let method = slf.getattr(name).map_err(crate::error_context::external)?;
    if method.is_exact_instance_of::<PyCFunction>() {
        let descriptor = original
            .get(py)
            .ok_or_else(|| crate::error_context::runtime("Delta state method is unavailable"))?;
        let expected = descriptor
            .bind(py)
            .call_method1("__get__", (slf, slf.get_type()))?;
        if method.eq(&expected)? {
            return Ok(None);
        }
    }
    Ok(Some(method))
}

/// Preserve an explicit whole-recipe override when pickle calls reduce_ex.
pub(crate) fn reduce_ex<'py>(slf: &Bound<'py, Delta>) -> PyResult<Bound<'py, PyAny>> {
    if let Some(method) = custom_hook(slf, "__reduce__", &DELTA_REDUCE)? {
        return method.call0().map_err(crate::error_context::external);
    }
    reduce(slf)
}

/// Capture ordinary dictionaries and inherited slots using Python's default protocol.
fn capture_metadata<'py>(slf: &Bound<'py, Delta>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    if slf.is_exact_instance_of::<Delta>() {
        return Ok(py.None().into_bound(py));
    }
    capture_object_metadata(slf.as_any())
}

/// Capture an independent dictionary/slot snapshot without a type-specific payload.
/// Explicit user getstate hooks remain the calling protocol's responsibility.
pub(crate) fn capture_object_metadata<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let getstate =
        crate::python_cache::get_or_prepare(&DEFAULT_STATE, py, || -> PyResult<Py<PyAny>> {
            Ok(py
                .import("builtins")?
                .getattr("object")
                .map_err(crate::error_context::external)?
                .getattr("__getstate__")
                .map_err(crate::error_context::external)?
                .unbind())
        })?;
    let state = getstate
        .bind(py)
        .call1((slf,))
        .map_err(crate::error_context::external)?;
    if let Ok(dictionary) = state.cast::<PyDict>() {
        return dictionary.copy().map(Bound::into_any);
    }
    if let Ok(tuple) = state.cast::<PyTuple>() {
        let dictionary = tuple.get_item(0)?;
        let dictionary = if dictionary.is_none() {
            dictionary
        } else {
            dictionary.cast::<PyDict>()?.copy()?.into_any()
        };
        return Ok((dictionary, tuple.get_item(1)?.cast::<PyDict>()?.copy()?)
            .into_pyobject(py)?
            .into_any());
    }
    Ok(state)
}

/// Capture the version-two four-item state without derived caches.
/// (marker,2,core17,metadata); business metadata retains its own real protocol.
pub fn capture<'py>(slf: &Bound<'py, Delta>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let fields = PyTuple::new(py, slf.get().snapshot())?;
    let metadata = capture_metadata(slf)?;
    let marker = state_marker(py)?;
    Ok((marker.bind(py), 2, fields, metadata)
        .into_pyobject(py)?
        .into_any())
}

/// Read an exact builtin int from external state without numeric callbacks.
///
/// # Errors
/// Rejects bool, int subclasses and non-int values with TypeError, and
/// unrepresentable signed 64-bit values with OverflowError.
fn integer(value: &Bound<'_, PyAny>) -> PyResult<i64> {
    if !value.is_exact_instance_of::<PyInt>() {
        return Err(crate::error_context::type_error(
            "Delta state integers must be exact int values",
        ));
    }
    value.extract()
}

use rstimes_core::delta::{CanonicalRecord, RecordError};

/// Validate exact builtin integers in the complete new core tuple.
fn decode_fields(data: &Bound<'_, PyAny>) -> PyResult<CanonicalRecord> {
    let data = data
        .cast_exact::<PyTuple>()
        .map_err(|_| crate::error_context::type_error("Delta state fields must be a tuple"))?;
    if data.len() != 17 {
        return Err(crate::error_context::value_error(
            "Delta state must contain 17 fields",
        ));
    }
    let mut fields = [0; 17];
    for (index, value) in data.iter_borrowed().enumerate() {
        fields[index] = integer(&value).map_err(|error| {
            crate::error_context::argument(
                data.py(),
                error,
                "",
                crate::delta::value::FIELD_NAMES[index],
                &value,
            )
        })?;
    }
    CanonicalRecord::from_fields(fields).map_err(record_error)
}

fn record_error(error: RecordError) -> PyErr {
    let message = match error {
        RecordError::Length => return unsupported_payload(),
        RecordError::Field {
            index,
            value,
            minimum,
            maximum,
            unset,
        } => {
            let name = crate::delta::value::FIELD_NAMES[index];
            if unset {
                format!(
                    "state.fields.{name}={value} must be -1 (unset) or from {minimum} through {maximum}, inclusive"
                )
            } else {
                format!(
                    "state.fields.{name}={value} must be from {minimum} through {maximum}, inclusive, in normalized state"
                )
            }
        }
    };
    crate::error_context::value_error(message)
}

fn unsupported_payload() -> PyErr {
    crate::error_context::value_error(
        "Unsupported Delta reconstruction payload; requires version 2",
    )
}

const PAYLOAD_MARKER: &[u8; 8] = b"rstDlt\0\x02";

/// Encode only the new17-field core, in fixed little-endian order.
fn encode<'py>(py: Python<'py>, fields: [i64; 17]) -> Bound<'py, PyBytes> {
    let mut bytes = [0_u8; PAYLOAD_MARKER.len() + CanonicalRecord::SIZE];
    bytes[..PAYLOAD_MARKER.len()].copy_from_slice(PAYLOAD_MARKER);
    bytes[PAYLOAD_MARKER.len()..].copy_from_slice(&CanonicalRecord::pack_fields(fields));
    PyBytes::new(py, &bytes)
}

/// Reject every old/unknown payload before allocating a Delta.
fn decode_bytes(value: &Bound<'_, PyBytes>) -> PyResult<CanonicalRecord> {
    let bytes = value
        .as_bytes()
        .strip_prefix(PAYLOAD_MARKER)
        .ok_or_else(unsupported_payload)?;
    CanonicalRecord::unpack(bytes).map_err(record_error)
}

/// Recognize internal reconstruction forms while ordinary numeric inputs continue.
/// # Errors
/// Complete byte payloads receive the same strict canonical-field validation as state.
#[inline]
pub(crate) fn construction_value(args: &Bound<'_, PyTuple>) -> PyResult<Option<Delta>> {
    // The caller checked a one-item tuple; it owns the borrowed item throughout.
    let value =
        unsafe { Borrowed::from_ptr(args.py(), pyo3::ffi::PyTuple_GET_ITEM(args.as_ptr(), 0)) };
    if let Ok(bytes) = value.cast::<PyBytes>()
        && bytes.as_bytes().starts_with(&PAYLOAD_MARKER[..7])
    {
        let record = decode_bytes(&bytes)?;
        return Ok(Some(Delta::from_value(record.value())));
    }
    Ok(None)
}

/// Validate the dictionary portion of trusted package state.
///
/// # Errors
/// Requires an exact dictionary with string keys, or None.
fn decode_dictionary<'py>(value: &Bound<'py, PyAny>) -> PyResult<Option<Bound<'py, PyDict>>> {
    if value.is_none() {
        return Ok(None);
    }
    if !value.is_exact_instance_of::<PyDict>() {
        return Err(crate::error_context::type_error(
            "Delta state dictionary must be dict or None",
        ));
    }
    let dictionary = value.cast::<PyDict>()?.copy()?;
    for (key, _) in dictionary.iter() {
        if !key.is_exact_instance_of::<PyString>() {
            return Err(crate::error_context::type_error(
                "Delta state dictionary keys must be strings",
            ));
        }
    }
    Ok(Some(dictionary))
}

/// Restore subclass metadata without changing the already constructed value.
///
/// # Errors
/// Rejects a dictionary on a base or slot-only object; setter errors propagate.
fn apply_dictionary(
    slf: &Bound<'_, Delta>,
    dictionary: Option<&Bound<'_, PyDict>>,
) -> PyResult<()> {
    let py = slf.py();
    let has_dictionary = !slf.is_exact_instance_of::<Delta>()
        && slf.as_any().hasattr(pyo3::intern!(py, "__dict__"))?;
    if !has_dictionary {
        if dictionary.is_some() {
            return Err(crate::error_context::value_error(
                "This Delta object cannot restore a dictionary",
            ));
        }
        return Ok(());
    }
    let replacement = match dictionary {
        Some(dictionary) => dictionary.clone(),
        None => PyDict::new(py),
    };
    slf.as_any()
        .setattr(pyo3::intern!(py, "__dict__"), replacement)
        .map_err(crate::error_context::external)
}

/// Restore Python's dictionary/slot metadata without touching immutable native fields.
fn apply_metadata(slf: &Bound<'_, Delta>, state: &Bound<'_, PyAny>) -> PyResult<()> {
    let py = slf.py();
    if let Ok(pair) = state.cast::<PyTuple>() {
        if pair.len() != 2 {
            return Err(crate::error_context::value_error(
                "Delta metadata must contain dictionary and slots",
            ));
        }
        let dictionary = decode_dictionary(&pair.get_item(0)?)?;
        let slots = decode_dictionary(&pair.get_item(1)?)?;
        if slf.is_exact_instance_of::<Delta>()
            && slots.as_ref().is_some_and(|slots| !slots.is_empty())
        {
            return Err(crate::error_context::value_error(
                "A base Delta cannot restore slots",
            ));
        }
        apply_dictionary(slf, dictionary.as_ref())?;
        if let Some(slots) = slots {
            // The validated slots copy stays private. PyO3's iterator returns
            // owned entries and exits its per-next critical section before setters.
            for (name, value) in slots.iter() {
                slf.setattr(name.cast::<PyString>()?, value)
                    .map_err(crate::error_context::external)
                    .map_err(|error| {
                        crate::error_context::attribute(py, error, "Delta.__setstate__", &name)
                    })?;
            }
        }
        return Ok(());
    }
    apply_dictionary(slf, decode_dictionary(state)?.as_ref())
}

/// Restore only metadata or validate a snapshot matching the existing value.
///
/// Native fields are never rewritten, even if a subclass setter reenters Python.
/// # Errors
/// Rejects malformed state, unknown versions or changed fields.
/// Pickle validation does not make untrusted pickle safe to load.
pub fn restore(slf: &Bound<'_, Delta>, state: &Bound<'_, PyAny>) -> PyResult<()> {
    if state.is_none() || state.is_exact_instance_of::<PyDict>() {
        return apply_metadata(slf, state);
    }
    if !state.is_exact_instance_of::<PyTuple>() {
        return Err(crate::error_context::type_error(
            "Delta state must be a tuple",
        ));
    }
    let state = state.cast::<PyTuple>()?;
    if state.len() == 2 {
        return apply_metadata(slf, state.as_any());
    }
    if state.len() != 4 {
        return Err(crate::error_context::value_error(
            "Delta state must contain 4 items",
        ));
    }
    let marker = state.get_item(0)?;
    if !marker.is_exact_instance_of::<PyString>()
        || marker.cast::<PyString>()?.to_str()? != "rstimes.delta"
        || integer(&state.get_item(1)?)? != 2
    {
        return Err(crate::error_context::value_error(
            "Unsupported Delta state version",
        ));
    }
    let fields = decode_fields(&state.get_item(2)?)?;
    if fields.fields() != slf.get().snapshot() {
        return Err(crate::error_context::value_error(
            "Delta values are immutable; state cannot replace fields",
        ));
    }
    apply_metadata(slf, &state.get_item(3)?)
}

use pyo3::sync::PyOnceLock;
use pyo3::types::PyType;
static RECONSTRUCTOR: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
static NEWOBJ: PyOnceLock<Py<PyAny>> = PyOnceLock::new();

/// Allocate a complete native snapshot, bypassing user subclass constructors.
///
/// # Preconditions
/// class is Delta or a real subtype, and all core fields are already validated.
/// # Errors
/// Propagates allocation and inherited native constructor errors.
fn allocate_snapshot<'py>(
    py: Python<'py>,
    class: &Bound<'py, PyType>,
    record: CanonicalRecord,
) -> PyResult<Bound<'py, PyAny>> {
    allocate_value(py, class, Delta::from_value(record.value()))
}

/// Allocate an already complete native value without unpacking unchanged fields.
/// # Preconditions
/// class is Delta or its genuine subtype; value is fully validated and immutable.
/// # Errors
/// Propagates the same checked PyO3 allocation errors as ordinary construction.
fn allocate_value<'py>(
    py: Python<'py>,
    class: &Bound<'py, PyType>,
    value: Delta,
) -> PyResult<Bound<'py, PyAny>> {
    if class.is(py.get_type::<Delta>()) {
        return Bound::new(py, value).map(Bound::into_any);
    }
    // SAFETY: Every caller proved class is Delta or a genuine subtype. This
    // pinned PyO3 0.29.3 generated-new helper delegates to its own initializer
    // and allocator, including subtype dict/weakref storage. A complete native
    // value is supplied before exposure; no payload layout is reconstructed here.
    let result = unsafe {
        let pointer = pyo3::impl_::pymethods::tp_new_impl::<_, Delta>(
            py,
            pyo3::PyClassInitializer::from(value),
            class.as_type_ptr(),
        )?;
        Bound::from_owned_ptr(py, pointer)
    };
    Ok(result)
}

/// Reconstruct a complete immutable Delta from this package's trusted pickle.
///
/// # Errors
/// Rejects non-Delta classes and malformed fields; cached hashes never replace field-derived values.
#[pyfunction]
#[pyo3(signature = (class, data))]
pub fn _restore_delta<'py>(
    class: &Bound<'py, PyType>,
    data: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = class.py();
    if !class.is_subclass(&py.get_type::<Delta>())? {
        return Err(crate::error_context::type_error(
            "Delta reconstruction requires a Delta class",
        ));
    }
    let fields = if let Ok(bytes) = data.cast::<PyBytes>() {
        decode_bytes(bytes)?
    } else {
        decode_fields(data)?
    };
    allocate_snapshot(py, class, fields)
}

/// Return a complete-value reconstructor and separate subclass state for pickle.
///
/// Fields exist before pickle installs metadata, so self references and cycles
/// cannot observe or modify an incomplete value. User constructors are bypassed.
/// # Errors
/// Propagates class/state lookup and allocation errors.
pub fn reduce<'py>(slf: &Bound<'py, Delta>) -> PyResult<Bound<'py, PyAny>> {
    reduce_with(slf, || {
        if let Some(method) = custom_hook(slf, "__getstate__", &DELTA_STATE)? {
            method.call0().map_err(crate::error_context::external)
        } else {
            capture_metadata(slf)
        }
    })
}

/// Keep the existing core preparation and post-callback constructor selection.
fn reduce_with<'py>(
    slf: &Bound<'py, Delta>,
    metadata: impl FnOnce() -> PyResult<Bound<'py, PyAny>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let constructor = crate::python_cache::get_or_prepare(&RECONSTRUCTOR, py, || {
        Ok::<_, PyErr>(
            py.import("rstimes._native")?
                .getattr("_restore_delta")
                .map_err(crate::error_context::external)?
                .unbind(),
        )
    })?;
    let payload = encode(py, slf.get().snapshot());
    let dictionary = metadata()?;
    if crate::protocol::uses_native_new(&slf.get_type()) {
        let constructor = crate::python_cache::get_or_prepare(&NEWOBJ, py, || {
            Ok::<_, PyErr>(
                py.import("copyreg")?
                    .getattr("__newobj__")
                    .map_err(crate::error_context::external)?
                    .unbind(),
            )
        })?;
        return Ok(
            (constructor.bind(py), (slf.get_type(), payload), dictionary)
                .into_pyobject(py)?
                .into_any(),
        );
    }
    Ok(
        (constructor.bind(py), (slf.get_type(), payload), dictionary)
            .into_pyobject(py)?
            .into_any(),
    )
}
