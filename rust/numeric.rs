//! Shared, role-specific scalar preparation at Python API boundaries.

use pyo3::exceptions::PyOverflowError;
use pyo3::ffi;
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyByteArray, PyBytes, PyInt, PyMemoryView, PyString};
use pyo3::types::{PyFloat, PyType};

struct NumpyFloat {
    kind: Py<PyType>,
    read: Py<PyAny>,
}

struct NumpyScalars {
    boolean: Py<PyType>,
    floating: Py<PyType>,
    floats: [NumpyFloat; 3],
}

static NUMPY: PyOnceLock<NumpyScalars> = PyOnceLock::new();

/// Identify real boolean scalars before any integer/float protocol is invoked.
pub(crate) fn is_bool(value: &Bound<'_, PyAny>) -> bool {
    if crate::py_ffi::is_bool(value) {
        return true;
    }
    // Real int/float values cannot be NumPy boolean scalars.
    if crate::py_ffi::is_long(value) || crate::py_ffi::is_float(value) {
        return false;
    }
    NUMPY
        .get(value.py())
        .is_some_and(|types| value.get_type_ptr() == types.boolean.bind(value.py()).as_type_ptr())
}

#[derive(Debug)]
pub(crate) enum ParamReject {
    BoolDisallowed,
    FloatDisallowed,
    TextOrBufferDisallowed,
    UnsupportedType,
    Overflow,
    InvalidClosedOption,
    Callback(PyErr),
}

#[derive(Debug, PartialEq)]
pub(crate) enum MixedNumber {
    Int(i128),
    Float(f64),
}

#[inline]
pub(crate) fn scalar_bool(value: &Bound<'_, PyAny>) -> Result<bool, ParamReject> {
    // SAFETY: the live input is compared to the two interpreter singletons.
    unsafe {
        if ffi::Py_IsTrue(value.as_ptr()) != 0 {
            return Ok(true);
        }
        if ffi::Py_IsFalse(value.as_ptr()) != 0 {
            return Ok(false);
        }
    }
    if is_bool(value) {
        return value
            .is_truthy()
            .map_err(|error| ParamReject::Callback(crate::error_context::external(error)));
    }
    Err(ParamReject::UnsupportedType)
}

pub(crate) fn fold_value(value: &Bound<'_, PyAny>) -> Result<bool, ParamReject> {
    if is_bool(value) {
        return scalar_bool(value);
    }
    match scalar_int_i64(value)? {
        0 => Ok(false),
        1 => Ok(true),
        _ => Err(ParamReject::InvalidClosedOption),
    }
}

pub(crate) fn is_binary_buffer(value: &Bound<'_, PyAny>) -> bool {
    value.is_instance_of::<PyBytes>()
        || value.is_instance_of::<PyByteArray>()
        || value.is_instance_of::<PyMemoryView>()
}

#[inline]
fn check_numeric(value: &Bound<'_, PyAny>) -> Result<(), ParamReject> {
    if is_bool(value) {
        return Err(ParamReject::BoolDisallowed);
    }
    if value.is_instance_of::<PyString>() || is_binary_buffer(value) {
        return Err(ParamReject::TextOrBufferDisallowed);
    }
    Ok(())
}

fn numpy_floating(value: &Bound<'_, PyAny>) -> bool {
    NUMPY.get(value.py()).is_some_and(|types| {
        // SAFETY: both real type objects are retained while attached.
        unsafe {
            ffi::PyType_IsSubtype(
                value.get_type_ptr(),
                types.floating.bind(value.py()).as_type_ptr(),
            ) != 0
        }
    })
}

/// Only the protocol call can raise a user-supplied OverflowError.
fn index_object<'py>(value: &Bound<'py, PyAny>) -> Result<Bound<'py, PyAny>, ParamReject> {
    if !crate::py_ffi::has_index(value) {
        return Err(ParamReject::UnsupportedType);
    }
    // SAFETY: the input lives through the call. Bound takes the new reference
    // or fetches the callback's exception before any other Python operation.
    unsafe { Bound::from_owned_ptr_or_err(value.py(), ffi::PyNumber_Index(value.as_ptr())) }
        .map_err(|error| ParamReject::Callback(crate::error_context::external(error)))
}

#[inline]
fn integer<T>(
    value: &Bound<'_, PyAny>,
    read: impl FnOnce(&Bound<'_, PyAny>) -> Result<T, ParamReject>,
) -> Result<T, ParamReject> {
    if crate::py_ffi::exact_long(value) {
        return read(value);
    }
    check_numeric(value)?;
    if value.is_instance_of::<PyInt>() {
        return read(value);
    }
    if crate::py_ffi::is_float(value) || numpy_floating(value) {
        return Err(ParamReject::FloatDisallowed);
    }
    read(&index_object(value)?)
}

#[inline]
pub(crate) fn scalar_int_i64(value: &Bound<'_, PyAny>) -> Result<i64, ParamReject> {
    integer(value, read_i64)
}

#[inline]
pub(crate) fn scalar_int_i128(value: &Bound<'_, PyAny>) -> Result<i128, ParamReject> {
    integer(value, read_i128)
}

#[inline]
fn read_i128(value: &Bound<'_, PyAny>) -> Result<i128, ParamReject> {
    let mut bytes = [0u8; 16];
    // SAFETY: the caller proved a live PyLong. The writable buffer has exactly
    // 16 bytes. Signed native byte order preserves both i128 limits, and the
    // absence of ALLOW_INDEX prevents any second protocol call.
    let size = unsafe {
        ffi::PyLong_AsNativeBytes(
            value.as_ptr(),
            bytes.as_mut_ptr().cast(),
            16,
            ffi::Py_ASNATIVEBYTES_NATIVE_ENDIAN,
        )
    };
    if size < 0 {
        return Err(ParamReject::Callback(crate::error_context::fetch(
            value.py(),
        )));
    }
    if size > 16 {
        return Err(ParamReject::Overflow);
    }
    Ok(i128::from_ne_bytes(bytes))
}

#[inline]
pub(crate) fn scalar_number(value: &Bound<'_, PyAny>) -> Result<MixedNumber, ParamReject> {
    if crate::py_ffi::exact_long(value) {
        return read_i128(value).map(MixedNumber::Int);
    }
    if let Ok(number) = value.cast_exact::<PyFloat>() {
        return Ok(MixedNumber::Float(number.value()));
    }
    non_exact_number(value)
}

pub(crate) enum FixedNumber {
    Int(i64),
    Float(f64),
    Overflow,
}

#[inline]
pub(crate) fn fixed_number(value: &Bound<'_, PyAny>) -> Result<FixedNumber, ParamReject> {
    if crate::py_ffi::exact_long(value) {
        return match read_i64(value) {
            Ok(number) => Ok(FixedNumber::Int(number)),
            Err(ParamReject::Overflow) => wide_fixed_integer(value),
            Err(error) => Err(error),
        };
    }
    if let Ok(number) = value.cast_exact::<PyFloat>() {
        return Ok(FixedNumber::Float(number.value()));
    }
    Ok(match non_exact_number(value)? {
        MixedNumber::Int(number) => match i64::try_from(number) {
            Ok(number) => FixedNumber::Int(number),
            Err(_) => FixedNumber::Overflow,
        },
        MixedNumber::Float(number) => FixedNumber::Float(number),
    })
}

// Only exact integers can reach this retry. Values outside i128 fail at
// parameter conversion, while values outside i64 alone fail in normalization.
#[cold]
fn wide_fixed_integer(value: &Bound<'_, PyAny>) -> Result<FixedNumber, ParamReject> {
    read_i128(value).map(|_| FixedNumber::Overflow)
}

fn non_exact_number(value: &Bound<'_, PyAny>) -> Result<MixedNumber, ParamReject> {
    check_numeric(value)?;
    if value.is_instance_of::<PyInt>() {
        return read_i128(value).map(MixedNumber::Int);
    }
    if let Some(number) = try_float_value(value).map_err(ParamReject::Callback)? {
        return Ok(MixedNumber::Float(number));
    }
    if numpy_floating(value) {
        return Err(ParamReject::FloatDisallowed);
    }
    read_i128(&index_object(value)?).map(MixedNumber::Int)
}

#[inline]
pub(crate) fn boolean(value: &Bound<'_, PyAny>) -> PyResult<bool> {
    scalar_bool(value).map_err(|reject| match reject {
        ParamReject::UnsupportedType => crate::error_context::type_error(
            "must be a Python bool or NumPy bool scalar; pass True or False",
        ),
        other => crate::error_context::param_error(other),
    })
}

#[inline]
pub(crate) fn index_i64(value: &Bound<'_, PyAny>) -> PyResult<i64> {
    scalar_int_i64(value).map_err(crate::error_context::param_error)
}

pub(crate) fn index_i128(value: &Bound<'_, PyAny>) -> PyResult<i128> {
    scalar_int_i128(value).map_err(crate::error_context::param_error)
}

/// Recognize the explicitly supported floating types, without coercing others.
pub(crate) fn supported_float(value: &Bound<'_, PyAny>) -> bool {
    if value.is_instance_of::<PyFloat>() {
        return true;
    }
    NUMPY.get(value.py()).is_some_and(|types| {
        types
            .floats
            .iter()
            .any(|kind| numpy_float_instance(value, kind))
    })
}

/// Check real NumPy floating ancestry; names and conversion methods are not gates.
fn numpy_float_instance(value: &Bound<'_, PyAny>, kind: &NumpyFloat) -> bool {
    // SAFETY: the input and retained type belong to the attached interpreter.
    unsafe {
        ffi::PyType_IsSubtype(
            ffi::Py_TYPE(value.as_ptr()),
            kind.kind.bind(value.py()).as_type_ptr(),
        ) != 0
    }
}

/// Read a supported floating value once, with None for another actual type.
pub(crate) fn try_float_value(value: &Bound<'_, PyAny>) -> PyResult<Option<f64>> {
    if let Ok(number) = value.cast::<PyFloat>() {
        return Ok(Some(number.value()));
    }
    let Some(kind) = NUMPY.get(value.py()).and_then(|types| {
        types
            .floats
            .iter()
            .find(|kind| numpy_float_instance(value, kind))
    }) else {
        return Ok(None);
    };
    kind.read
        .bind(value.py())
        .call1((value,))
        .map_err(crate::error_context::external)?
        .extract::<f64>()
        .map(Some)
}

/// Expose strict preparation to thin Python wrappers; errors stay cold.
#[pyfunction]
fn _bool_option(value: &Bound<'_, PyAny>, entry: &str, parameter: &str) -> PyResult<bool> {
    boolean(value)
        .map_err(|error| crate::error_context::argument(value.py(), error, entry, parameter, value))
}

/// Share integer preparation with thin wrappers without a second conversion.
#[pyfunction]
fn _integer_arg(value: &Bound<'_, PyAny>, entry: &str, parameter: &str) -> PyResult<i64> {
    scalar_int_i64(value).map_err(|reject| {
        crate::error_context::from_param_reject(value.py(), reject, entry, parameter, value, None)
    })
}

/// Prepare mandatory NumPy identities once, outside ordinary computation.
pub(crate) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    let py = module.py();
    let numpy = py.import("numpy").map_err(crate::error_context::external)?;
    let kind = |name: &str| -> PyResult<Py<PyType>> {
        Ok(numpy.getattr(name)?.cast_into::<PyType>()?.unbind())
    };
    let float_kind = |name: &str| -> PyResult<NumpyFloat> {
        let kind = kind(name)?;
        let read = kind.bind(py).getattr("__float__")?.unbind();
        Ok(NumpyFloat { kind, read })
    };
    let _ = NUMPY.set(
        py,
        NumpyScalars {
            boolean: kind("bool_")?,
            floating: kind("floating")?,
            floats: [
                float_kind("float16")?,
                float_kind("float32")?,
                float_kind("float64")?,
            ],
        },
    );
    module.add_function(wrap_pyfunction!(_bool_option, module)?)?;
    module.add_function(wrap_pyfunction!(_integer_arg, module)?)?;
    Ok(())
}

/// Read an integer without accepting truncating float or text conversions.
///
/// Native integers keep the direct extraction path. Other values may implement
/// Python's integer index protocol; its callback completes before native work.
#[inline]
pub(crate) fn index_integer(value: &Bound<'_, PyAny>) -> PyResult<i64> {
    if value.is_instance_of::<PyInt>() {
        return converted_integer(value);
    }
    let integer = index_object(value).map_err(crate::error_context::param_error)?;
    converted_integer(&integer)
}

#[inline]
pub(crate) fn converted_integer(value: &Bound<'_, PyAny>) -> PyResult<i64> {
    read_i64(value).map_err(crate::error_context::param_error)
}

#[inline]
fn read_i64(value: &Bound<'_, PyAny>) -> Result<i64, ParamReject> {
    // SAFETY: the caller qualified this live value as an integer while attached.
    // The public API checks signed 64-bit range without reading private payloads.
    let number = unsafe { pyo3::ffi::PyLong_AsLongLong(value.as_ptr()) };
    // SAFETY: still attached to the same thread state immediately after conversion.
    if number == -1 && unsafe { !pyo3::ffi::PyErr_Occurred().is_null() } {
        return Err(read_i64_error(value.py()));
    }
    Ok(number as i64)
}

#[cold]
#[inline(never)]
fn read_i64_error(py: Python<'_>) -> ParamReject {
    let error = PyErr::fetch(py);
    if error.is_instance_of::<PyOverflowError>(py) {
        ParamReject::Overflow
    } else {
        ParamReject::Callback(crate::error_context::external(error))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn stored_numbers_and_index_callbacks_are_disjoint() -> PyResult<()> {
        Python::initialize();
        Python::attach(|py| {
            let cases = PyModule::from_code(
                py,
                c"
from decimal import Decimal
from fractions import Fraction
def trap(self):
    raise AssertionError('unexpected numeric conversion')
class Dual:
    calls = 0
    __float__ = trap
    def __index__(self):
        self.calls += 1
        return 41
class Native(int):
    __index__ = __int__ = trap
class Float(float):
    __index__ = __float__ = trap
class Foreign:
    __float__ = trap
rejected = [True, False, memoryview(b'1'), Decimal('1'), Fraction(1), 1j, Foreign()]
for kind in (str, bytes, bytearray):
    rejected.append(type('Label', (kind,), {'__index__': trap})())
dual = Dual()
integer = Native(42)
number = Float(1.5)
failure = OverflowError('callback')
class Broken:
    def __index__(self):
        raise failure
broken = Broken()
",
                c"numeric.py",
                c"_numeric_cases",
            )?;
            for item in cases.getattr("rejected")?.try_iter()? {
                let item = item?;
                assert!(scalar_int_i64(&item).is_err());
                assert!(scalar_int_i128(&item).is_err());
                assert!(scalar_number(&item).is_err());
            }
            let integer = cases.getattr("integer")?;
            assert!(matches!(scalar_int_i64(&integer), Ok(42)));
            assert!(matches!(scalar_number(&integer), Ok(MixedNumber::Int(42))));
            let number = cases.getattr("number")?;
            assert!(matches!(
                scalar_number(&number),
                Ok(MixedNumber::Float(1.5))
            ));
            assert!(matches!(
                scalar_int_i128(&number),
                Err(ParamReject::FloatDisallowed)
            ));
            let dual = cases.getattr("dual")?;
            assert!(matches!(scalar_number(&dual), Ok(MixedNumber::Int(41))));
            assert_eq!(dual.getattr("calls")?.extract::<usize>()?, 1);
            let failure = cases.getattr("failure")?;
            assert!(
                matches!(scalar_int_i64(&cases.getattr("broken")?), Err(ParamReject::Callback(e)) if e.value(py).is(&failure))
            );
            for n in [i128::MIN, -1, 0, 1, i128::MAX] {
                let value = n.into_pyobject(py)?;
                assert_eq!(scalar_int_i128(&value).ok(), Some(n));
                assert_eq!(scalar_int_i64(&value).ok(), i64::try_from(n).ok());
                assert_eq!(
                    fold_value(&value).ok(),
                    match n {
                        0 => Some(false),
                        1 => Some(true),
                        _ => None,
                    }
                );
                assert!(scalar_bool(&value).is_err());
            }
            for expression in [c"2**127", c"-2**127-1"] {
                assert!(matches!(
                    scalar_int_i128(&py.eval(expression, None, None)?),
                    Err(ParamReject::Overflow)
                ));
            }
            let yes = py.eval(c"True", None, None)?;
            assert!(matches!(scalar_bool(&yes), Ok(true)));
            assert!(matches!(fold_value(&yes), Ok(true)));
            Ok(())
        })
    }

    #[test]
    fn numpy_scalar_families_use_base_descriptors() -> PyResult<()> {
        Python::initialize();
        Python::attach(|py| {
            // The standalone Rust CI interpreter has no third-party packages.
            if py
                .import("importlib.util")?
                .call_method1("find_spec", ("numpy",))?
                .is_none()
            {
                return Ok(());
            }
            configure(&PyModule::new(py, "_numeric_test")?)?;
            let cases = PyModule::from_code(
                py,
                c"
import numpy as np
def trap(self):
    raise AssertionError('unexpected numeric conversion')
def sample(kind):
    return type('Number', (kind,), {'__index__': trap, '__float__': trap})(1.5)
floats = [sample(kind) for kind in (np.float16, np.float32, np.float64)]
extended = sample(np.longdouble)
independent = not issubclass(np.longdouble, (float, np.float16, np.float32, np.float64))
boolean = np.bool_(True)
",
                c"numpy_cases.py",
                c"_numpy_cases",
            )?;
            for number in cases.getattr("floats")?.try_iter()? {
                let number = number?;
                assert!(matches!(
                    scalar_number(&number),
                    Ok(MixedNumber::Float(1.5))
                ));
                assert!(scalar_int_i64(&number).is_err());
            }
            let extended = cases.getattr("extended")?;
            assert!(scalar_int_i128(&extended).is_err());
            if cases.getattr("independent")?.is_truthy()? {
                assert!(matches!(
                    scalar_number(&extended),
                    Err(ParamReject::FloatDisallowed)
                ));
            }
            let boolean = cases.getattr("boolean")?;
            assert!(matches!(fold_value(&boolean), Ok(true)));
            assert!(matches!(
                scalar_number(&boolean),
                Err(ParamReject::BoolDisallowed)
            ));
            crate::numpy_scalar::is_datetime(&boolean)?;
            Ok(())
        })
    }
}
