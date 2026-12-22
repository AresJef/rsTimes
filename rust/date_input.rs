//! Scalar temporal input roles shared by native column adapters.
//!
//! The Reader prepares default lazily once and preserves actual source precision.
//! Its const sentinel policy applies only to bare numeric ticks: NumPy dates keep
//! their own NaT semantics while Polars numeric input uses all signed64 values.
use crate::epoch::{self, Options, Parsed, Unit, Zone};
use crate::parser::fields::{Lenient, Nano, Policy, Strict};
use pyo3::ffi;
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{
    PyByteArray, PyBytes, PyDate, PyDateAccess, PyDateTime, PyDelta, PyFloat, PyInt, PyString,
    PyTime, PyTimeAccess,
};

const NS_DAY: i128 = 86_400_000_000_000;
static MISSING: PyOnceLock<(Py<PyAny>, Py<PyAny>)> = PyOnceLock::new();

pub(crate) use rstimes_core::format::temporal_output::missing_text as missing_utf8;

#[derive(Clone, Copy)]
pub(crate) enum ScalarClass {
    Missing,
    Bool,
    Integer,
    Float,
    Text,
    Bytes,
    Date,
    Time,
    NumpyDate,
    NumpyDuration,
    Timedelta,
    Delta,
    FloatProtocol,
    Other,
}

#[derive(Clone, Copy)]
pub(crate) enum InputRole {
    Component,
    IntegerFactory,
    DateFactory,
    DateTarget,
    Combine,
    NumericEpoch,
}

/// Callback-bearing defaults keep the adopted live Reader path. Real strings
/// use immutable storage; the other admitted builtin values have no callbacks.
pub(crate) fn stable_default(value: Option<&Bound<'_, PyAny>>) -> bool {
    value.is_none_or(|value| {
        value.is_none()
            || value.is_instance_of::<PyString>()
            || value.is_exact_instance_of::<PyInt>()
            || value.is_exact_instance_of::<PyFloat>()
            || value.is_exact_instance_of::<PyDateTime>()
            || value.is_exact_instance_of::<PyDate>()
    })
}

pub(crate) use crate::py_ffi::has_index;

use crate::py_ffi::has_float;

/// Query immutable default month/weekday vocabulary, without Python Configs.
#[inline]
pub(crate) fn lookup_selector(py: Python<'_>, token: &str, weekday: bool) -> PyResult<i32> {
    let value = lookup_default_name(token, weekday);
    if value < 0 {
        Err(crate::error_context::value_error(format!(
            "unknown {} name {}",
            if weekday { "weekday" } else { "month" },
            crate::error_context::text_preview(py, token)?,
        )))
    } else {
        Ok(value)
    }
}

/// Query the shared immutable default vocabulary without converting each name.
pub(crate) fn lookup_default_name(token: &str, weekday: bool) -> i32 {
    crate::parser::config::default_calendar_name(token, weekday)
}

/// Decode stored selector text before any automatic UTF-8 extraction.
pub(crate) fn lookup_selector_py(text: &Bound<'_, PyString>, weekday: bool) -> PyResult<i32> {
    // Leave the location unset until the caller knows the actual row.
    match text.to_str() {
        Ok(token) => lookup_selector(text.py(), token, weekday),
        Err(error) if error.is_instance_of::<pyo3::exceptions::PyUnicodeEncodeError>(text.py()) => {
            Err(crate::error_context::value_error(format!(
                "name {} contains an unpaired surrogate",
                crate::error_context::unicode_preview(text)?,
            )))
        }
        Err(error) => Err(error),
    }
}

impl ScalarClass {
    fn read(value: &Bound<'_, PyAny>) -> PyResult<Self> {
        if missing(value) {
            Ok(Self::Missing)
        } else if crate::numeric::is_bool(value) {
            Ok(Self::Bool)
        } else if value.is_instance_of::<PyString>() {
            Ok(Self::Text)
        } else if value.is_instance_of::<PyBytes>() || value.is_instance_of::<PyByteArray>() {
            Ok(Self::Bytes)
        } else if value.is_instance_of::<PyInt>() {
            Ok(Self::Integer)
        } else if crate::numeric::supported_float(value) {
            Ok(Self::Float)
        } else if value.is_instance_of::<PyDate>() {
            Ok(Self::Date)
        } else if value.is_instance_of::<PyTime>() {
            Ok(Self::Time)
        } else if value.is_instance_of::<PyDelta>() {
            Ok(Self::Timedelta)
        } else if value.is_instance_of::<crate::delta::Delta>() {
            Ok(Self::Delta)
        } else if crate::numpy_scalar::is_datetime(value)? {
            Ok(Self::NumpyDate)
        } else if crate::numpy_scalar::duration_ticks(value)?.is_some() {
            Ok(Self::NumpyDuration)
        } else if has_float(value) {
            Ok(Self::FloatProtocol)
        } else {
            Ok(Self::Other)
        }
    }
}

impl InputRole {
    /// Decide the input shape without running __iter__, __index__, or __float__.
    pub(crate) fn scalar(self, value: &Bound<'_, PyAny>, column: bool) -> PyResult<bool> {
        use ScalarClass::*;
        if column {
            return Ok(false);
        }
        if matches!(
            self,
            Self::NumericEpoch | Self::IntegerFactory | Self::DateFactory | Self::Combine
        ) {
            let missing = if matches!(self, Self::NumericEpoch) {
                crate::numeric_epoch::missing(value)?
            } else {
                date_missing(value)?
            };
            if missing {
                return Ok(true);
            }
        }
        let class = ScalarClass::read(value)?;
        let inherent_scalar = match class {
            Missing | Bool | Integer | Float | Text => true,
            Bytes => matches!(
                self,
                Self::Component | Self::IntegerFactory | Self::DateFactory | Self::NumericEpoch
            ),
            Date | NumpyDate => matches!(
                self,
                Self::DateFactory | Self::DateTarget | Self::Combine | Self::NumericEpoch
            ),
            Time => {
                matches!(self, Self::Combine)
                    || matches!(self, Self::NumericEpoch) && has_float(value)
            }
            NumpyDuration => matches!(self, Self::NumericEpoch),
            Timedelta | Delta => matches!(self, Self::NumericEpoch) && has_float(value),
            FloatProtocol => matches!(self, Self::NumericEpoch),
            Other => false,
        };
        // A real index slot qualifies the shape in every role, including
        // subclasses whose stored type has a separate validation path.
        Ok(inherent_scalar || has_index(value))
    }
}

/// Validate shared ISO output options in separator-then-timespec order.
pub(crate) fn iso_output_options<'a>(
    separator: Option<&'a Bound<'_, PyAny>>,
    timespec: Option<&Bound<'_, PyAny>>,
    invalid_timespec: &'static str,
) -> PyResult<(&'a str, u8)> {
    let separator = if let Some(value) = separator {
        value
            .cast::<PyString>()
            .map_err(|_| crate::error_context::type_error("sep must be one Unicode character"))?
            .to_str()?
    } else {
        "T"
    };
    if separator.chars().count() != 1 {
        return Err(crate::error_context::value_error(
            "sep must be one Unicode character",
        ));
    }
    let timespec = if let Some(value) = timespec {
        value
            .cast::<PyString>()
            .map_err(|_| crate::error_context::type_error("timespec must be a string"))?
            .to_str()?
    } else {
        "auto"
    };
    let precision = crate::temporal_output::iso_precision(timespec)
        .ok_or_else(|| crate::error_context::value_error(invalid_timespec))?;
    Ok((separator, precision))
}

/// Cache actual optional pandas missing singletons once; no pandas import here.
pub(crate) fn register_missing(py: Python<'_>, na: Py<PyAny>, nat: Py<PyAny>) {
    let _ = MISSING.set(py, (na, nat));
}

/// Decode completed local fields; region localization belongs to Pddt, not Parser.
pub(crate) fn text_fields<P: Policy>(
    py: Python<'_>,
    text: &Bound<'_, PyString>,
    default: Option<[i32; 3]>,
    opts: &Options<'_, '_>,
) -> PyResult<Parsed> {
    let parsed = crate::parser::read_fields_prepared::<P>(
        py,
        text,
        default,
        opts.yearfirst,
        opts.dayfirst,
        opts.ignoretz,
        opts.isoformat,
        opts.cfg,
    )?;
    finish_text(py, parsed, opts.ignoretz)
}

pub(crate) use crate::civil::text_coordinates;

/// Finish shared parsed fields without repeating recognition or building a date.
#[inline]
pub(crate) fn finish_text<P: Policy>(
    py: Python<'_>,
    parsed: crate::parser::ParsedFields<P>,
    ignoretz: bool,
) -> PyResult<Parsed> {
    let completed = crate::parser::complete(&parsed.fields, parsed.default_date)?;
    let (nanos, unit) =
        text_coordinates(completed, &parsed.fields).map_err(crate::error_context::overflow)?;
    let zone = if ignoretz {
        Zone::Naive
    } else if let Some(region) = parsed.region {
        let object = region.object.as_ref().ok_or_else(|| {
            crate::error_context::value_error(
                "the registered region is unavailable in this environment",
            )
        })?;
        Zone::Object(object.clone_ref(py))
    } else if parsed.fields.is_tzoffset_set() {
        let offset = parsed.fields.timezone_microseconds();
        if !crate::precision::valid_offset_us(offset) {
            return Err(crate::parser::invalid_offset(py, offset));
        }
        Zone::Offset(offset)
    } else {
        Zone::Naive
    };
    Ok(Parsed { nanos, unit, zone })
}

/// Check only the tiny ASCII missing literals without UTF8-encoding date text.
#[inline]
pub(crate) fn missing_text(text: &Bound<'_, PyString>) -> bool {
    // SAFETY: the checked live PyString proves Unicode layout and keeps its owner.
    let length = unsafe { ffi::PyUnicode_GET_LENGTH(text.as_ptr()) };
    if length == 0 {
        return true;
    }
    if length != 3 {
        return false;
    }
    use crate::parser::text::{CharacterRead, TextView};
    TextView::new(text).byte_slice().is_some_and(|bytes| {
        rstimes_core::format::temporal_output::MISSING_TEXT
            .iter()
            .any(|token| token.to_bytes() == bytes)
    })
}

pub(crate) fn missing(value: &Bound<'_, PyAny>) -> bool {
    value.is_none()
        || MISSING.get(value.py()).is_some_and(|(na, nat)| {
            value.is(na.bind(value.py())) || value.is(nat.bind(value.py()))
        })
}

/// Recognize explicit missing markers before reaching NumPy date storage.
/// None means the caller must check whether this is a NumPy datetime scalar.
pub(crate) fn non_numpy_date_missing(value: &Bound<'_, PyAny>) -> PyResult<Option<bool>> {
    if missing(value) {
        return Ok(Some(true));
    }
    if let Ok(text) = value.cast::<PyString>() {
        return Ok(Some(missing_text(text)));
    }
    if let Some(number) = crate::numeric::try_float_value(value)? {
        return Ok(Some(number.is_nan()));
    }
    Ok(None)
}

/// Missing date values at typed factory/field boundaries; no truth coercion.
pub(crate) fn date_missing(value: &Bound<'_, PyAny>) -> PyResult<bool> {
    if let Some(missing) = non_numpy_date_missing(value)? {
        return Ok(missing);
    }
    if let Some((ticks, code, _)) = crate::numpy_scalar::datetime_ticks(value)? {
        scalar_unit(code)?;
        return Ok(ticks == i64::MIN);
    }
    Ok(false)
}

/// Named source roles share ordinary field reading, not public constructors.
#[derive(Clone, Copy)]
pub(crate) enum DateSource {
    Date,
    Datetime,
    Numpy,
}

/// Read real source fields with the already adopted local/instant distinction.
pub(crate) fn named_date(
    value: &Bound<'_, PyAny>,
    kind: DateSource,
    replace: bool,
) -> PyResult<Option<(Parsed, bool)>> {
    if date_missing(value)? {
        return Ok(None);
    }
    if matches!(kind, DateSource::Numpy) {
        let (ticks, code, multiplier) =
            crate::numpy_scalar::datetime_ticks(value)?.ok_or_else(|| {
                crate::error_context::type_error(
                    "requires a NumPy datetime64 value; use fromdatetime for Python datetime",
                )
            })?;
        return epoch::numpy_ticks(ticks, code, multiplier).map(|value| Some((value, false)));
    }
    let valid = if matches!(kind, DateSource::Date) {
        crate::py_ffi::is_date(value)
    } else {
        crate::py_ffi::is_datetime(value)
    };
    if !valid {
        return Err(crate::error_context::type_error(
            if matches!(kind, DateSource::Date) {
                "requires date or datetime values; use parse for text and fromdatetime64 for NumPy dates"
            } else {
                "requires datetime values, not plain date, text or numeric data"
            },
        ));
    }
    let opts = Options {
        default: None,
        yearfirst: None,
        dayfirst: None,
        ignoretz: replace || matches!(kind, DateSource::Date),
        isoformat: true,
        strict: false,
        cfg: None,
        input_unit: Unit::Second,
    };
    let mut parsed = epoch::read(value, &opts)?;
    if matches!(kind, DateSource::Date) {
        parsed.nanos = parsed.nanos.div_euclid(NS_DAY) * NS_DAY;
        parsed.zone = Zone::Naive;
    }
    let instant =
        matches!(kind, DateSource::Datetime) && !replace && !matches!(parsed.zone, Zone::Naive);
    Ok(Some((parsed, instant)))
}

pub(crate) fn nat(py: Python<'_>) -> PyResult<Bound<'_, PyAny>> {
    MISSING
        .get(py)
        .map(|(_, nat)| nat.bind(py).clone())
        .ok_or_else(|| crate::error_context::runtime("Pddt missing values are not registered"))
}

pub(crate) fn scalar_unit(code: i32) -> PyResult<Unit> {
    rstimes_core::epoch::numpy_date_unit(code).map_err(crate::error_context::core_error)
}

/// One-pass scalar decoding reused by columns, range endpoints and date targets.
pub(crate) struct Reader<'a, 'py, const SENTINEL: bool> {
    pub(crate) opts: Options<'a, 'py>,
    pub unit: Unit,
    prepared_default: Option<Option<[i32; 3]>>,
    pub has_target: bool,
    last_fixed: Option<(Py<PyAny>, i64)>,
}
impl<'a, 'py, const SENTINEL: bool> Reader<'a, 'py, SENTINEL> {
    pub fn new(opts: Options<'a, 'py>, unit: Unit) -> Self {
        Self {
            opts,
            unit,
            prepared_default: None,
            has_target: false,
            last_fixed: None,
        }
    }
    pub fn read(
        &mut self,
        item: &Bound<'_, PyAny>,
        entry: &str,
    ) -> PyResult<Option<(Parsed, bool)>> {
        let result = self.read_value(item, entry)?;
        if let Some((parsed, _)) = &result {
            self.unit = self.unit.max(parsed.unit);
        }
        Ok(result)
    }
    fn exact_datetime(&mut self, date: &Bound<'_, PyDateTime>) -> PyResult<Parsed> {
        let py = date.py();
        // SAFETY: the exact immutable datetime owns the borrowed tzinfo slot
        // throughout this call. The imported capsule owns the UTC singleton.
        let (tz, utc) = unsafe {
            (
                Borrowed::from_ptr(py, ffi::PyDateTime_DATE_GET_TZINFO(date.as_ptr())),
                (*ffi::PyDateTimeAPI()).TimeZone_UTC,
            )
        };
        let mut parsed = Parsed {
            nanos: i128::from(
                crate::calendar::ordinal(
                    date.get_year().into(),
                    date.get_month().into(),
                    date.get_day().into(),
                ) - 719_163,
            ) * NS_DAY
                + ((i128::from(date.get_hour()) * 60 + i128::from(date.get_minute())) * 60
                    + i128::from(date.get_second()))
                    * 1_000_000_000
                + i128::from(date.get_microsecond()) * 1000,
            unit: Unit::Microsecond,
            zone: Zone::Naive,
        };
        if self.opts.ignoretz || tz.is_none() {
            return Ok(parsed);
        }
        let fixed = standard_fixed(&tz);
        let offset = if tz.as_ptr() == utc {
            0
        } else if let Some((previous, offset)) = &self.last_fixed
            && previous.as_ptr() == tz.as_ptr()
        {
            *offset
        } else {
            let delta = date
                .call_method0(pyo3::intern!(py, "utcoffset"))
                .map_err(crate::error_context::external)?;
            let Some(offset) = epoch::offset_us(&delta)? else {
                return Ok(parsed);
            };
            if fixed {
                self.last_fixed = Some((tz.to_owned().unbind(), offset));
            }
            offset
        };
        parsed.nanos -= i128::from(offset) * 1000;
        parsed.zone = if fixed && self.has_target {
            Zone::Offset(offset)
        } else {
            Zone::Object(tz.to_owned().unbind())
        };
        Ok(parsed)
    }

    pub(crate) fn prepare_default(
        &mut self,
        py: Python<'_>,
        entry: &str,
    ) -> PyResult<Option<[i32; 3]>> {
        if let Some(value) = self.prepared_default {
            return Ok(value);
        }
        let opts = &self.opts;
        let value = crate::parser::prepare_default(
            py,
            opts.default,
            opts.yearfirst,
            opts.dayfirst,
            opts.isoformat,
            opts.cfg,
            opts.strict,
        )
        .map_err(|e| match opts.default {
            Some(v) => crate::error_context::argument(py, e, entry, "default", v),
            None => e,
        })?;
        self.prepared_default = Some(value);
        Ok(value)
    }

    fn read_value(
        &mut self,
        item: &Bound<'_, PyAny>,
        entry: &str,
    ) -> PyResult<Option<(Parsed, bool)>> {
        if let Ok(date) = item.cast_exact::<PyDateTime>() {
            let parsed = self.exact_datetime(date)?;
            let instant = !matches!(parsed.zone, Zone::Naive);
            return Ok(Some((parsed, instant)));
        }
        let py = item.py();
        let strict = self.opts.strict;
        let numeric = self.opts.input_unit;
        if missing(item) {
            return Ok(None);
        }
        if crate::numeric::is_bool(item) {
            return Err(crate::error_context::type_error(
                "boolean values are not date inputs",
            ));
        }
        if let Ok(text) = item.cast::<PyString>() {
            if missing_text(text) {
                return Ok(None);
            }
            let fallback = self.prepare_default(py, entry)?;
            let opts = &self.opts;
            let value = if strict {
                text_fields::<Nano<Strict>>(py, text, fallback, opts)?
            } else {
                text_fields::<Nano<Lenient>>(py, text, fallback, opts)?
            };
            return Ok(Some((value, false)));
        }
        if let Some((ticks, code, multiplier)) = crate::numpy_scalar::datetime_ticks(item)? {
            self.unit = self.unit.max(scalar_unit(code)?);
            if ticks == i64::MIN {
                return Ok(None);
            }
            return epoch::numpy_ticks(ticks, code, multiplier).map(|p| Some((p, false)));
        }
        if item.is_instance_of::<PyInt>() || has_index(item) {
            let ticks = crate::numeric::index_i64(item)?;
            self.unit = self.unit.max(numeric);
            if SENTINEL && ticks == i64::MIN {
                return Ok(None);
            }
            return Ok(Some((
                Parsed {
                    nanos: i128::from(ticks) * numeric.nanos(),
                    unit: numeric,
                    zone: Zone::Naive,
                },
                true,
            )));
        }
        if let Some(value) = crate::numeric::try_float_value(item)? {
            if value.is_nan() {
                return Ok(None);
            }
            if !value.is_finite() || value < i64::MIN as f64 || value >= 9223372036854775808.0 {
                return Err(crate::error_context::overflow(
                    "numeric date tick exceeds signed64",
                ));
            }
            if value.fract() != 0.0 {
                return Err(crate::error_context::value_error(
                    "numeric construction requires an integer tick; use fromseconds for fractional seconds",
                ));
            }
            self.unit = self.unit.max(numeric);
            if SENTINEL && value == i64::MIN as f64 {
                return Ok(None);
            }
            return Ok(Some((
                Parsed {
                    nanos: i128::from(value as i64) * numeric.nanos(),
                    unit: numeric,
                    zone: Zone::Naive,
                },
                true,
            )));
        }
        // Actual datetime/date subclasses keep the existing live-field and
        // offset protocol. Other iterable objects are not scalar dates.
        if crate::py_ffi::is_date(item) {
            let parsed = epoch::read(item, &self.opts)?;
            let instant = !matches!(parsed.zone, Zone::Naive);
            return Ok(Some((parsed, instant)));
        }
        Err(crate::error_context::type_error(
            "expected date/time text, date, datetime, NumPy datetime64 or a supported numeric tick",
        ))
    }
}

pub(crate) fn standard_fixed(zone: &Bound<'_, PyAny>) -> bool {
    // SAFETY: datetime's initialized capsule owns its standard UTC object.
    unsafe { ffi::Py_TYPE(zone.as_ptr()) == ffi::Py_TYPE((*ffi::PyDateTimeAPI()).TimeZone_UTC) }
}

/// Fixed timezone preparation shared by host-side source readers.
pub(crate) fn fixed_offset(py: Python<'_>, zone: &Zone) -> PyResult<Option<i64>> {
    match zone {
        Zone::Naive => Ok(Some(0)),
        Zone::Offset(us) => Ok(Some(*us)),
        Zone::Object(value) => {
            let zone = value.bind(py);
            if standard_fixed(zone) {
                return crate::epoch::offset_us(
                    &zone
                        .call_method1("utcoffset", (py.None(),))
                        .map_err(crate::error_context::external)?,
                );
            }
            crate::host_zone::fixed_zoneinfo_offset(zone)
        }
    }
}

/// Only exact standard zones can preserve the subsecond part without callbacks.
pub(crate) fn whole_second_zone(py: Python<'_>, zone: &Bound<'_, PyAny>) -> PyResult<bool> {
    if zone.is_none() || crate::host_zone::is_exact_zoneinfo(zone) {
        return Ok(true);
    }
    if !standard_fixed(zone) {
        return Ok(false);
    }
    Ok(fixed_offset(py, &Zone::Object(zone.clone().unbind()))?
        .is_some_and(|us| us % 1_000_000 == 0))
}
