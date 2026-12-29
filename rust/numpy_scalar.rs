//! Read NumPy's checked public datetime scalar prefix and convert its units.
//!
//! Only actual datetime64/timedelta64 scalar types reach the layout cast. This
//! module applies dtype multipliers before precision conversion and retains unsupported-unit errors;
//! NaT is explicitly rejected. No array interface or arbitrary NumPy ABI promise is added.

use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyDate, PyDateTime, PyType};
use rstimes_core::epoch::{NUMPY_GENERIC_CODE, NumpyUnit, scaled_ticks};

static TYPES: PyOnceLock<(Py<PyType>, Py<PyType>)> = PyOnceLock::new();

/// Interpreter-owned exact scalar identities, captured once for a native batch.
pub(crate) struct ExactTypes {
    date: *mut pyo3::ffi::PyTypeObject,
    duration: *mut pyo3::ffi::PyTypeObject,
}

impl ExactTypes {
    /// Reject exact dates before decoding NaT or units, without entering subclass dispatch.
    #[inline]
    pub(crate) fn classify_exact_delta_scalar(
        &self,
        value: &Bound<'_, PyAny>,
        accepts_date: bool,
    ) -> PyResult<ExactDeltaScalar> {
        match self.read(value, true, true, false) {
            None => Ok(ExactDeltaScalar::NotExact),
            Some(raw) if raw.datetime && !accepts_date => Ok(ExactDeltaScalar::RejectedDate),
            Some(raw) => Ok(ExactDeltaScalar::Matched(raw.delta()?)),
        }
    }

    /// Read a proven exact temporal scalar into the Delta ns model. The caller
    /// decides direction and date-only output without using item conversion.
    pub(crate) fn delta_scalar(
        &self,
        value: &Bound<'_, PyAny>,
        allow_date: bool,
    ) -> PyResult<Option<DeltaScalar>> {
        self.read(value, allow_date, true, false)
            .map(|scalar| scalar.delta())
            .transpose()
    }

    fn read(
        &self,
        value: &Bound<'_, PyAny>,
        allow_date: bool,
        allow_duration: bool,
        subclasses: bool,
    ) -> Option<RawTemporalScalar> {
        // SAFETY: the retained NumPy types and input are live. C ancestry
        // checks the actual layout even when Python overrides __class__.
        unsafe {
            let actual = pyo3::ffi::Py_TYPE(value.as_ptr());
            let matches = |base| {
                actual == base || (subclasses && pyo3::ffi::PyType_IsSubtype(actual, base) != 0)
            };
            let datetime = if matches(self.date) {
                if !allow_date {
                    return None;
                }
                true
            } else if allow_duration && matches(self.duration) {
                false
            } else {
                return None;
            };
            let prefix = &*value.as_ptr().cast::<TemporalScalarPrefix>();
            Some(RawTemporalScalar {
                ticks: prefix.ticks,
                code: prefix.metadata.unit,
                multiplier: prefix.metadata.multiplier,
                datetime,
            })
        }
    }

    fn prepare(py: Python<'_>) -> PyResult<Self> {
        let (date, duration) = scalar_types(py)?;
        Ok(Self {
            date: date.bind(py).as_type_ptr(),
            duration: duration.bind(py).as_type_ptr(),
        })
    }

    /// Reuse initialized identities without importing or touching Python values.
    pub(crate) fn cached(py: Python<'_>) -> Option<Self> {
        TYPES.get(py).map(|(date, duration)| Self {
            date: date.bind(py).as_type_ptr(),
            duration: duration.bind(py).as_type_ptr(),
        })
    }

    /// Test exact native identity; subclass methods must retain Python dispatch.
    pub(crate) fn matches(&self, value: &Bound<'_, PyAny>) -> bool {
        // SAFETY: All identities are live under the attached interpreter.
        let actual = unsafe { pyo3::ffi::Py_TYPE(value.as_ptr()) };
        actual == self.date || actual == self.duration
    }

    /// Prepare trusted identities once, without relying on a value's type name.
    /// # Errors
    /// Propagates the same NumPy import/type errors as ordinary scalar conversion.
    pub(crate) fn for_value(value: &Bound<'_, PyAny>) -> PyResult<Option<Self>> {
        let py = value.py();
        let (date, duration) = scalar_types(py)?;
        let types = Self {
            date: date.bind(py).as_type_ptr(),
            duration: duration.bind(py).as_type_ptr(),
        };
        // SAFETY: All pointers remain live under the attached interpreter.
        let actual = unsafe { pyo3::ffi::Py_TYPE(value.as_ptr()) };
        Ok((actual == types.date || actual == types.duration).then_some(types))
    }
}

/// Cache the real NumPy scalar types without changing dependency versions.
/// # Errors
/// Preserves module and attribute errors from the existing scalar entrance.
fn scalar_types(py: Python<'_>) -> PyResult<&(Py<PyType>, Py<PyType>)> {
    if let Some(types) = TYPES.get(py) {
        return Ok(types);
    }
    // Import and attribute access may reenter rstimes. Never perform them while
    // owning an initialization lock: a nested call may publish the same cache.
    let module = py.import("numpy._core._multiarray_umath")?;
    let capsule = module
        .getattr("_ARRAY_API")
        .map_err(crate::error_context::external)?;
    // SAFETY: NumPy's public multiarray API is a nameless exact capsule. Its
    // documented entries 215/216 are the actual scalar PyTypeObjects, including
    // in the supported NumPy 2.x table. Mutable Python aliases are not used.
    let candidate = unsafe {
        if pyo3::ffi::PyCapsule_CheckExact(capsule.as_ptr()) == 0 {
            return Err(crate::error_context::type_error(
                "NumPy _ARRAY_API must be a capsule",
            ));
        }
        let api = pyo3::ffi::PyCapsule_GetPointer(capsule.as_ptr(), std::ptr::null());
        if api.is_null() {
            return Err(crate::error_context::fetch(py));
        }
        let table = api.cast::<*mut pyo3::ffi::PyObject>();
        // NumPy defines entry 0 as PyArray_GetNDArrayCVersion(void).
        // The 2.x ABI guarantees both scalar entries before we offset into it.
        let version = *table;
        if version.is_null() {
            return Err(crate::error_context::runtime(
                "missing NumPy ABI version function",
            ));
        }
        let abi =
            std::mem::transmute::<*mut pyo3::ffi::PyObject, unsafe extern "C" fn() -> u32>(version);
        if abi() != 0x0200_0000 {
            return Err(crate::error_context::runtime("unsupported NumPy C ABI"));
        }
        // The ABI check above establishes entry 211, the public
        // PyArray_GetNDArrayCFeatureVersion(void) function. Require at least
        // NPY_2_0_API_VERSION before reading the temporal type entries.
        let feature = *table.add(211);
        if feature.is_null() {
            return Err(crate::error_context::runtime(
                "missing NumPy C API version function",
            ));
        }
        let api_version =
            std::mem::transmute::<*mut pyo3::ffi::PyObject, unsafe extern "C" fn() -> u32>(feature);
        if api_version() < 0x12 {
            return Err(crate::error_context::runtime("unsupported NumPy C API"));
        }
        let date = *table.add(215);
        let duration = *table.add(216);
        if date.is_null()
            || duration.is_null()
            || pyo3::ffi::PyType_Check(date) == 0
            || pyo3::ffi::PyType_Check(duration) == 0
        {
            return Err(crate::error_context::type_error(
                "invalid NumPy temporal scalar types",
            ));
        }
        let date = Bound::from_borrowed_ptr(py, date).cast_into_unchecked::<PyType>();
        let duration = Bound::from_borrowed_ptr(py, duration).cast_into_unchecked::<PyType>();
        (date.unbind(), duration.unbind())
    };
    // Publication itself invokes no user code. If a nested prepare won, retain
    // its complete value and drop only our redundant owned type references.
    let _ = TYPES.set(py, candidate);
    TYPES
        .get(py)
        .ok_or_else(|| crate::error_context::type_error("NumPy scalar types were not prepared"))
}

/// Prove genuine datetime64 ancestry without consulting names or Python aliases.
pub(crate) fn is_datetime(value: &Bound<'_, PyAny>) -> PyResult<bool> {
    let (date, _) = scalar_types(value.py())?;
    // SAFETY: the value and retained real type are live on this interpreter.
    Ok(unsafe {
        pyo3::ffi::PyType_IsSubtype(
            pyo3::ffi::Py_TYPE(value.as_ptr()),
            date.bind(value.py()).as_type_ptr(),
        ) != 0
    })
}
// The public NumPy datetime64/timedelta64 C prefixes share this layout.
#[repr(C)]
struct TemporalScalarPrefix {
    object: pyo3::ffi::PyObject,
    ticks: i64,
    metadata: TemporalMetadata,
}

#[repr(C)]
struct TemporalMetadata {
    unit: std::ffi::c_int,
    multiplier: std::ffi::c_int,
}

struct RawTemporalScalar {
    ticks: i64,
    code: i32,
    multiplier: i32,
    datetime: bool,
}

impl RawTemporalScalar {
    fn valid_ticks(self, nat_message: &'static str) -> PyResult<(i128, i32, bool)> {
        if self.ticks == i64::MIN {
            return Err(crate::error_context::value_error(nat_message));
        }
        let ticks =
            scaled_ticks(self.ticks, self.multiplier).map_err(crate::error_context::core_error)?;
        Ok((ticks, self.code, self.datetime))
    }

    fn delta(self) -> PyResult<DeltaScalar> {
        let (ticks, code, datetime) =
            self.valid_ticks("NumPy NaT has no valid date or duration")?;
        let unit = NumpyUnit::from_code(code).ok_or_else(|| unsupported_unit(code, datetime))?;
        if datetime {
            return Ok(DeltaScalar::Date(DateSource { ticks, unit }));
        }
        let (days, clock_ns) = unit.split_days(ticks);
        Ok(DeltaScalar::Duration {
            days,
            clock_ns,
            calendar_unit: unit.fixed_scale().is_none(),
        })
    }

    fn metadata(self, error: &'static str) -> PyResult<(i64, i32, i32)> {
        if self.multiplier <= 0 {
            return Err(crate::error_context::value_error(error));
        }
        Ok((self.ticks, self.code, self.multiplier))
    }

    fn microseconds(self) -> PyResult<(i64, bool)> {
        let (ticks, code, datetime) =
            self.valid_ticks("NumPy NaT has no valid date or duration")?;
        let unit = NumpyUnit::from_code(code).ok_or_else(|| unsupported_unit(code, datetime))?;
        let micros = if datetime && let Some((year, month)) = unit.calendar_parts(ticks) {
            crate::civil::ordinal(year, month, 1)
                .map_err(|_| overflow())?
                .checked_sub(719_163)
                .and_then(|days| days.checked_mul(86_400_000_000))
                .ok_or_else(overflow)?
        } else if unit == NumpyUnit::Nanosecond {
            ticks.div_euclid(1000)
        } else {
            ticks
                .checked_mul(unit.average_duration_scale() / 1000)
                .ok_or_else(overflow)?
        };
        Ok((i64::try_from(micros).map_err(|_| overflow())?, datetime))
    }
}

/// Validated source metadata, decoded only after the date operation is accepted.
/// Scaled ticks fit i128; no Python pointer or container is retained here.
#[derive(Clone, Copy)]
pub(crate) struct DateSource {
    ticks: i128,
    unit: NumpyUnit,
}
impl DateSource {
    pub(crate) fn coarse(self) -> bool {
        matches!(
            self.unit,
            NumpyUnit::Year | NumpyUnit::Month | NumpyUnit::Week | NumpyUnit::Day
        )
    }

    // One consumer owns this decode. Inline its native result so it does not
    // introduce a parts-array transfer before the required final constructor.
    #[inline(always)]
    fn civil(self) -> PyResult<crate::civil::CivilNs> {
        let (year, month, day, clock_ns) =
            if let Some((year, month)) = self.unit.calendar_parts(self.ticks) {
                (year, month, 1, 0)
            } else {
                let (days, clock_ns) = self.unit.split_days(self.ticks);
                let (year, month, day) = crate::civil::from_ordinal(days + 719_163)
                    .map_err(crate::error_context::overflow)?;
                (year, month, day, clock_ns)
            };
        if !(1..=9999).contains(&year) {
            return Err(Self::source_year_error(year));
        }
        Ok(crate::civil::CivilNs {
            year,
            month,
            day,
            clock_ns,
        })
    }

    fn source_year_error(year: i128) -> PyErr {
        crate::error_context::value_error(format!(
            "NumPy date arithmetic source year must be from 1 through 9999; got {year}"
        ))
    }
}

/// A source's exact native value, independent of its final Python container.
pub(crate) enum DeltaScalar {
    Date(DateSource),
    Duration {
        days: i128,
        clock_ns: u64,
        calendar_unit: bool,
    },
}

pub(crate) enum ExactDeltaScalar {
    Matched(DeltaScalar),
    RejectedDate,
    NotExact,
}

/// Prepare NumPy identities only after the builtin operand checks miss.
#[inline]
pub(crate) fn classify_exact_delta_scalar(
    value: &Bound<'_, PyAny>,
    accepts_date: bool,
) -> PyResult<ExactDeltaScalar> {
    ExactTypes::prepare(value.py())?.classify_exact_delta_scalar(value, accepts_date)
}

/// Resolve disjoint exact NumPy scalars before an unrelated Python type lookup.
/// Keep the general bulk/subclass route unchanged; both paths use the same
/// retained real types and the one validated scalar decoder.
#[inline]
pub(crate) fn exact_delta_scalar(
    value: &Bound<'_, PyAny>,
    allow_date: bool,
) -> PyResult<Option<DeltaScalar>> {
    ExactTypes::prepare(value.py())?.delta_scalar(value, allow_date)
}

/// Qualify genuine temporal inheritance before decoding public scalar data.
pub(crate) fn delta_scalar(
    value: &Bound<'_, PyAny>,
    allow_date: bool,
) -> PyResult<Option<DeltaScalar>> {
    ExactTypes::prepare(value.py())?
        .read(value, allow_date, true, true)
        .map(RawTemporalScalar::delta)
        .transpose()
}

/// Apply exact NumPy wall fields and construct only its required final object.
pub(crate) fn apply_delta_date<'py>(
    py: Python<'py>,
    fields: &crate::delta::value::DeltaValue,
    input: DateSource,
    sign: i64,
    date_only: bool,
) -> PyResult<Bound<'py, PyAny>> {
    // Unit-aligned microseconds fit the narrow ordinal decoder. Other sources
    // retain their full scaled coordinate through the civil projection.
    if input.unit == NumpyUnit::Microsecond
        && let Ok(micros) = i64::try_from(input.ticks)
    {
        const DAY_US: i64 = 86_400_000_000;
        let parts = crate::civil::microsecond_fields(
            micros.div_euclid(DAY_US) + 719_163,
            micros.rem_euclid(DAY_US),
        )
        .map_err(crate::error_context::overflow)?;
        if !(1..=9999).contains(&parts[0]) {
            return Err(DateSource::source_year_error(i128::from(parts[0])));
        }
        let (output, _) = crate::calendar::apply_datetime(fields, parts, sign)
            .map_err(crate::error_context::overflow)?;
        return native_datetime(py, output).map(Bound::into_any);
    }
    let civil = input.civil()?;
    if date_only {
        debug_assert_eq!(civil.clock_ns, 0);
        let (year, month, day) =
            crate::civil::apply_midnight(fields, (civil.year, civil.month, civil.day), sign)
                .map_err(crate::error_context::overflow)?;
        let year = i64::try_from(year).map_err(|_| {
            crate::error_context::overflow("integer overflow in Delta date arithmetic")
        })?;
        let year = result_year(year)?;
        return PyDate::new(py, year, month, day).map(Bound::into_any);
    }
    if civil.clock_ns == 0 {
        // DateSource::civil already checked the source year against 1..=9999.
        let parts = [
            civil.year as i64,
            i64::from(civil.month),
            i64::from(civil.day),
            0,
            0,
            0,
            0,
        ];
        let (output, _) = crate::calendar::apply_datetime(fields, parts, sign)
            .map_err(crate::error_context::overflow)?;
        return native_datetime(py, output).map(Bound::into_any);
    }
    let result =
        crate::civil::apply(fields, civil, sign).map_err(crate::error_context::overflow)?;
    let parts =
        crate::civil::project_microseconds(result).map_err(crate::error_context::overflow)?;
    native_datetime(py, parts).map(Bound::into_any)
}

/// Read a real datetime64 scalar without reducing its precision.
/// Use NumPy's public scalar prefix for the target CPython and NumPy 2.x ABI.
pub(crate) fn datetime_ticks(value: &Bound<'_, PyAny>) -> PyResult<Option<(i64, i32, i32)>> {
    ExactTypes::prepare(value.py())?
        .read(value, true, false, true)
        .map(|value| value.metadata("invalid NumPy datetime unit multiplier"))
        .transpose()
}

/// Read actual duration scalar storage without narrowing or importing display fields.
pub(crate) fn duration_ticks(value: &Bound<'_, PyAny>) -> PyResult<Option<(i64, i32, i32)>> {
    ExactTypes::prepare(value.py())?
        .read(value, false, true, true)
        .map(|value| value.metadata("invalid NumPy duration unit multiplier"))
        .transpose()
}

#[pyfunction]
pub(crate) fn _numpy_date_codes(py: Python<'_>) -> PyResult<Bound<'_, pyo3::types::PyDict>> {
    use pyo3::types::IntoPyDict;
    NumpyUnit::DATE_CODES.iter().copied().into_py_dict(py)
}

/// Convert the dtype spelling to NumPy's native code.
pub(crate) fn unit_code(name: &str) -> Option<i32> {
    NumpyUnit::from_name(name).map(|unit| unit as i32)
}

/// Number of nanoseconds in a fixed NumPy unit.
pub(crate) fn duration_scale(code: i32) -> Option<i128> {
    NumpyUnit::from_code(code)?.fixed_scale()
}

/// Decode an operand unit before checking whether its duration is fixed.
pub(crate) fn fixed_duration_scale(code: i32) -> PyResult<i128> {
    let unit = NumpyUnit::from_code(code).ok_or_else(|| unsupported_unit(code, false))?;
    unit.fixed_scale().ok_or_else(|| {
        crate::error_context::type_error("fixed durations support W, D, h, m, s, ms, us and ns")
    })
}

/// Decode a genuine timedelta64 exported by pandas without narrowing to i64.
pub(crate) fn duration_nanoseconds(value: &Bound<'_, PyAny>) -> PyResult<Option<i128>> {
    let Some(raw) = ExactTypes::prepare(value.py())?.read(value, false, true, true) else {
        return Ok(None);
    };
    let (ticks, code, _) = raw.valid_ticks("NumPy NaT has no valid duration")?;
    let scale = duration_scale(code).ok_or_else(|| {
        crate::error_context::value_error(
            "pandas duration requires a fixed unit from weeks through nanoseconds",
        )
    })?;
    ticks.checked_mul(scale).map(Some).ok_or_else(overflow)
}

/// Create the common OverflowError for checked NumPy scalar conversion.
fn overflow() -> PyErr {
    crate::error_context::overflow("integer overflow in NumPy scalar conversion")
}

/// Report unsupported units as values of an otherwise valid temporal dtype.
fn unsupported_unit(unit: i32, datetime: bool) -> PyErr {
    let name = match unit {
        11 => "ps",
        12 => "fs",
        13 => "as",
        NUMPY_GENERIC_CODE => "generic",
        _ => "unknown",
    };
    crate::error_context::value_error(format!(
        "unsupported NumPy {} unit '{name}' (code {unit}); supported units are Y, M, W, D, h, m, s, ms, us and ns",
        if datetime {
            "datetime64"
        } else {
            "timedelta64"
        },
    ))
}
/// Read a checked NumPy datetime64/timedelta64 scalar as microseconds.
///
/// # Arguments
/// allow_datetime controls whether datetime64 participates in this dispatch.
///
/// # Returns
/// Some((microseconds, is_datetime)) for a supported scalar; None for other types
/// or a datetime scalar rejected by allow_datetime. Negative nanoseconds use
/// floor division. Dtype multipliers are applied before precision conversion; NaT is
/// rejected rather than converted into a date or duration.
///
/// # Errors
/// Raises ValueError for NaT or unsupported units and OverflowError on unrepresentable
/// conversions. NumPy import/type-check errors propagate.
///
/// # Layout contract
/// The actual scalar type is checked before reading the public C scalar prefix.
/// The prefix is validated against the NumPy headers in the accepted environment.
pub fn microseconds(
    value: &Bound<'_, PyAny>,
    allow_datetime: bool,
) -> PyResult<Option<(i64, bool)>> {
    ExactTypes::prepare(value.py())?
        .read(value, allow_datetime, true, true)
        .map(RawTemporalScalar::microseconds)
        .transpose()
}

/// Decode only datetime scalars, rejecting other objects before reading the payload.
pub(crate) fn datetime_microseconds(value: &Bound<'_, PyAny>) -> PyResult<Option<i64>> {
    ExactTypes::prepare(value.py())?
        .read(value, true, false, true)
        .map(|value| value.microseconds().map(|(micros, _)| micros))
        .transpose()
}

fn result_year(year: i64) -> PyResult<i32> {
    let year = i32::try_from(year).map_err(|_| overflow())?;
    if !(1..=9999).contains(&year) {
        return Err(crate::error_context::overflow(
            "result is outside years 1 through 9999",
        ));
    }
    Ok(year)
}

/// Construct the same builtin datetime through the initialized public C API.
/// # Errors
/// Retains Python's date bounds and allocation errors.
#[inline(always)]
fn native_datetime<'py>(py: Python<'py>, parts: [i64; 7]) -> PyResult<Bound<'py, PyDateTime>> {
    result_year(parts[0])?;
    crate::interop::new_datetime_with_fold(py, parts.map(|field| field as i32), None, 0)?
        .cast_into::<PyDateTime>()
        .map_err(Into::into)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn unsupported_units_are_values() {
        Python::initialize();
        Python::attach(|py| {
            for code in [11, 12, 13, NUMPY_GENERIC_CODE] {
                for datetime in [true, false] {
                    let error = unsupported_unit(code, datetime);
                    assert!(
                        error.is_instance_of::<pyo3::exceptions::PyValueError>(py),
                        "code={code}, datetime={datetime}, error={error:?}"
                    );
                }
            }
        });
    }

    #[test]
    fn clock_split_preserves_sign_and_wide_dtype_multipliers() {
        let values = [
            -(1_i128 << 94),
            i128::from(i64::MIN) - 1,
            i128::from(i64::MIN),
            -1,
            0,
            1,
            i128::from(i64::MAX),
            i128::from(i64::MAX) + 1,
            1_i128 << 94,
        ];
        for (unit, per_day) in (5..=10).zip([
            24_i128,
            1440,
            86_400,
            86_400_000,
            86_400_000_000,
            86_400_000_000_000,
        ]) {
            for ticks in values {
                let scale = NumpyUnit::from_code(unit).unwrap().fixed_scale().unwrap();
                let (days, clock_ns) = NumpyUnit::from_code(unit).unwrap().split_days(ticks);
                let clock = clock_ns as i128 / scale;
                assert!(clock < per_day);
                assert_eq!(days * per_day + clock, ticks);
            }
        }
    }

    #[test]
    fn scalar_layout_matches_public_numpy_headers() {
        use std::mem::{align_of, align_of_val, offset_of, size_of, size_of_val};

        let object_size = size_of::<pyo3::ffi::PyObject>();
        // Infer the actual member type without constructing a PyObject.
        fn field_size<F>(_: fn(&TemporalScalarPrefix) -> &F) -> usize {
            size_of::<F>()
        }
        let value_width = field_size(|scalar| &scalar.ticks);
        let metadata = TemporalMetadata {
            unit: 0,
            multiplier: 1,
        };
        assert_eq!(offset_of!(TemporalScalarPrefix, object), 0);
        assert_eq!(offset_of!(TemporalScalarPrefix, ticks), object_size);
        assert_eq!(
            offset_of!(TemporalScalarPrefix, metadata),
            object_size + value_width
        );
        let record = serde_json::json!({
            "free_threaded": cfg!(Py_GIL_DISABLED),
            "pointer_width": size_of::<*const u8>(),
            "object_size": object_size,
            "object_align": align_of::<pyo3::ffi::PyObject>(),
            "object_offset": offset_of!(TemporalScalarPrefix, object),
            "scalar_size": size_of::<TemporalScalarPrefix>(),
            "scalar_align": align_of::<TemporalScalarPrefix>(),
            "value_offset": offset_of!(TemporalScalarPrefix, ticks),
            "value_width": value_width,
            "metadata_offset": offset_of!(TemporalScalarPrefix, metadata),
            "metadata_size": size_of::<TemporalMetadata>(),
            "metadata_align": align_of::<TemporalMetadata>(),
            "unit_offset": offset_of!(TemporalMetadata, unit),
            "unit_width": size_of_val(&metadata.unit),
            "unit_align": align_of_val(&metadata.unit),
            "multiplier_offset": offset_of!(TemporalMetadata, multiplier),
            "multiplier_width": size_of_val(&metadata.multiplier),
            "multiplier_align": align_of_val(&metadata.multiplier),
        });
        println!("RSTIMES_NUMPY_LAYOUT={record}");
    }
}
