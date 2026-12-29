//! Shared nanosecond parser result, before Python datetime/array construction.
use crate::parser::Flag;
use crate::parser::fields::{Fields, Lenient, Nano, Policy, Strict};

use crate::error_context::{argument, external, type_error, value_error};
use polars::prelude::TimeUnit;
use pyo3::prelude::*;
use pyo3::types::PyTzInfo;
use pyo3::types::{PyDateTime, PyDelta, PyDeltaAccess, PyInt, PyString, PyTzInfoAccess};
use pyo3::{Borrowed, ffi, intern};
use pyo3_polars::PySeries;
use pyo3_polars::export::polars_arrow::temporal_conversions::{
    timestamp_ms_to_datetime_opt, timestamp_us_to_datetime_opt,
};
pub(crate) use rstimes_core::epoch::Unit;

/// Test the real cached Series ancestry without imports or name-based hints.
pub(crate) fn is_polars_series(value: &Bound<'_, PyAny>) -> bool {
    let py = value.py();
    let Some(series) = crate::interop::polars_series(py) else {
        return false;
    };
    // SAFETY: both the live object and interpreter-owned class remain valid.
    unsafe { ffi::PyType_IsSubtype(ffi::Py_TYPE(value.as_ptr()), series.as_type_ptr()) != 0 }
}

/// Validate a public unit at the Python boundary.
#[inline]
pub(crate) fn parse_unit(value: &str) -> PyResult<Unit> {
    Unit::parse(value).map_err(crate::error_context::core_error)
}

/// A prepared public unit, with unknown text deferred to the original value
/// validation phase. Binding must finish checking all argument types first.
#[derive(Clone, Copy)]
enum EpochUnit<'a, 'py> {
    Known(Unit),
    Supplied(Borrowed<'a, 'py, PyAny>),
}

impl<'a, 'py> FromPyObject<'a, 'py> for EpochUnit<'a, 'py> {
    type Error = PyErr;

    fn extract(value: Borrowed<'a, 'py, PyAny>) -> PyResult<Self> {
        Ok(Self::Supplied(value))
    }
}

enum CheckedUnit<'a, 'py> {
    Known(Unit),
    Deferred(Borrowed<'a, 'py, PyString>),
}

impl<'a, 'py> EpochUnit<'a, 'py> {
    #[inline]
    fn checked(self, parameter: &str) -> PyResult<CheckedUnit<'a, 'py>> {
        match self {
            Self::Known(unit) => Ok(CheckedUnit::Known(unit)),
            Self::Supplied(value) => Self::checked_supplied(value, parameter),
        }
    }

    #[inline(never)]
    fn checked_supplied(
        value: Borrowed<'a, 'py, PyAny>,
        parameter: &str,
    ) -> PyResult<CheckedUnit<'a, 'py>> {
        let text = value.cast::<PyString>().map_err(|_| {
            crate::error_context::expected_type(&value, "parse_to_epoch", parameter, "a str")
        })?;
        let view = crate::parser::text::TextView::new(&text);
        if view.len() <= 2 {
            let unit = match view.as_ascii_str() {
                Some("s") => Some(Unit::Second),
                Some("ms") => Some(Unit::Millisecond),
                Some("us") => Some(Unit::Microsecond),
                Some("ns") => Some(Unit::Nanosecond),
                _ => None,
            };
            if let Some(unit) = unit {
                return Ok(CheckedUnit::Known(unit));
            }
        }
        Ok(CheckedUnit::Deferred(text))
    }
}

impl CheckedUnit<'_, '_> {
    #[inline]
    fn resolve(self, parameter: &str) -> PyResult<Unit> {
        match self {
            Self::Known(unit) => Ok(unit),
            Self::Deferred(text) => resolve_deferred(parameter, text),
        }
    }
}

#[cold]
#[inline(never)]
fn resolve_deferred(parameter: &str, text: Borrowed<'_, '_, PyString>) -> PyResult<Unit> {
    crate::error_context::argument_text(&text, parameter)
        .and_then(parse_unit)
        .map_err(|error| {
            crate::error_context::unicode_argument(&text, error, "parse_to_epoch", parameter)
        })
}

/// Convert numeric ticks directly at nanosecond precision, keeping whole ticks exact.
/// The fractional multiplication uses the input float's normal arithmetic; a
/// coarser output is selected afterwards, never through a microsecond carrier.
pub(crate) fn float_nanos(number: f64, unit: Unit) -> PyResult<i128> {
    crate::precision::float_epoch_nanos(number, unit.nanos()).map_err(|error| match error {
        crate::precision::FloatEpochError::NaN => {
            crate::error_context::value_error("numeric epoch must not be NaN")
        }
        crate::precision::FloatEpochError::Capacity => {
            crate::error_context::overflow("numeric epoch is too large")
        }
    })
}

/// A timezone boundary value; ordinary parsing owns no Python object.
pub(crate) enum Zone {
    Naive,
    Offset(i64),
    Object(Py<PyAny>),
}
/// Integer time and source precision shared by scalar and batch output builders.
pub(crate) struct Parsed {
    pub nanos: i128,
    pub unit: Unit,
    pub zone: Zone,
}

/// Convert completed fields to a wide integer without allocating a datetime.
fn from_fields<P: Policy>(
    py: Python<'_>,
    parsed: &crate::parser::ParsedFields<P>,
    default: Option<&Bound<'_, PyAny>>,
    ignoretz: bool,
) -> PyResult<Parsed> {
    let f = &parsed.fields;
    let region = parsed.region.as_deref().filter(|_| !ignoretz);
    if let Some(region) = region.filter(|zone| zone.fixed_offset_us.is_none()) {
        return from_region_fields(
            py,
            f,
            region,
            parsed.region_visible,
            default,
            parsed.default_date,
        );
    }
    let completed = crate::parser::complete(f, parsed.default_date)?;
    if completed[2] < 1 {
        return Err(crate::error_context::overflow(
            "parsed date is outside the supported calendar range",
        ));
    }
    let (mut ns, unit) =
        crate::civil::text_coordinates(completed, f).map_err(crate::error_context::overflow)?;
    let zone = if let Some(region) = region {
        // Only a configuration-time proof reaches this branch. Retain the
        // actual zone identity for array consumers, without a date carrier.
        let offset = region.fixed_offset_us.ok_or_else(|| {
            crate::error_context::runtime("registered fixed zone lost its offset")
        })?;
        ns -= i128::from(offset) * 1000;
        let object = region.object.as_ref().ok_or_else(|| {
            crate::error_context::runtime("registered fixed zone lost its object")
        })?;
        Zone::Object(object.clone_ref(py))
    } else if !ignoretz && f.is_tzoffset_set() {
        if !crate::precision::valid_offset_us(f.timezone_microseconds()) {
            return Err(crate::parser::invalid_offset(py, f.timezone_microseconds()));
        }
        ns -= i128::from(f.timezone_microseconds()) * 1000;
        Zone::Offset(f.timezone_microseconds())
    } else {
        Zone::Naive
    };
    Ok(Parsed {
        nanos: ns,
        unit,
        zone,
    })
}

/// Resolve only regional wall times at the ZoneInfo boundary, keeping the
/// original nanosecond tail and using integer UTC conversion afterwards.
#[inline(never)]
fn from_region_fields<P: Policy>(
    py: Python<'_>,
    f: &Fields<P>,
    region: &crate::parser::zones::RegisteredZone,
    region_visible: bool,
    default: Option<&Bound<'_, PyAny>>,
    default_date: Option<[i32; 3]>,
) -> PyResult<Parsed> {
    let values = crate::parser::complete(f, default_date)?;
    let date = crate::parser::zones::resolve(py, region, region_visible, values, default)?;
    // resolve creates an exact builtin datetime with these checked fields.
    // Keep that necessary callback receiver and its single real offset read,
    // without reclassifying the freshly constructed date through read().
    let offset = offset_us(
        &date
            .call_method0(intern!(py, "utcoffset"))
            .map_err(crate::error_context::external)?,
    )?;
    let (mut nanos, unit) =
        crate::civil::text_coordinates(values, f).map_err(crate::error_context::overflow)?;
    let zone = if let Some(offset) = offset {
        nanos -= i128::from(offset) * 1000;
        Zone::Object(
            crate::parser::zones::object(py, region, region_visible)?
                .clone()
                .unbind(),
        )
    } else {
        Zone::Naive
    };
    Ok(Parsed { nanos, unit, zone })
}

/// Prepare text options once; all grammar work keeps native integer fields.
pub(crate) struct Options<'a, 'py> {
    pub default: Option<&'a Bound<'py, PyAny>>,
    pub yearfirst: Option<bool>,
    pub dayfirst: Option<bool>,
    pub ignoretz: bool,
    pub isoformat: bool,
    pub strict: bool,
    pub cfg: Option<&'a Bound<'py, PyAny>>,
    pub input_unit: Unit,
}

/// Parse one supported input while retaining its precision and timezone identity.
#[inline]
pub(crate) fn read(value: &Bound<'_, PyAny>, opts: &Options<'_, '_>) -> PyResult<Parsed> {
    if let Ok(text) = value.cast::<PyString>() {
        return if opts.strict {
            read_text::<Nano<Strict>>(text, opts)
        } else {
            read_text::<Nano<Lenient>>(text, opts)
        };
    }
    read_nontext(value, opts)
}

/// Keep mutually exclusive parser-policy frames out of the shared dispatch.
/// The same grammar, completion and zone result remain the only text rules.
#[inline(never)]
fn read_text<P: Policy>(input: &Bound<'_, PyString>, opts: &Options<'_, '_>) -> PyResult<Parsed> {
    let py = input.py();
    let fields = crate::parser::read_fields::<P>(
        input,
        opts.default,
        crate::parser::ParseOptions {
            yearfirst: opts.yearfirst,
            dayfirst: opts.dayfirst,
            ignoretz: opts.ignoretz,
            isoformat: opts.isoformat,
            cfg: opts.cfg,
        },
    )?;
    from_fields(py, &fields, opts.default, opts.ignoretz)
}

/// Preserve nontext validation and callbacks without the text policy frame.
#[inline(never)]
fn read_nontext(value: &Bound<'_, PyAny>, opts: &Options<'_, '_>) -> PyResult<Parsed> {
    if value.is_none() {
        return Err(crate::error_context::type_error(
            "dtobj must be a date/time value, not None",
        ));
    }
    // A native datetime is also a native date. Nondate inputs reach no
    // Python callback before this dispatch, so its negative proof also skips
    // the later datetime/date tests. Keep positive-path callback checks below.
    if unsafe { ffi::PyDate_Check(value.as_ptr()) != 0 } {
        // Missing date identity must not depend on a mutable Python class name.
        if unsafe { ffi::PyDateTime_GET_YEAR(value.as_ptr()) == 1 } {
            crate::interop::reject_nat(value, "parse_to_epoch", "dtobj")?;
        }
        let datetime = unsafe { ffi::PyDateTime_Check(value.as_ptr()) != 0 };
        if datetime && crate::interop::is_timestamp(value)? {
            let mut result = crate::interop::timestamp_ticks(value)?;
            let [year, month, day, hour, minute, second, microsecond] =
                crate::interop::timestamp_local_fields(value)?;
            let days = crate::calendar::ordinal(year, month, day) - 719_163;
            result.nanos = i128::from(days) * 86_400_000_000_000
                + ((i128::from(hour) * 60 + i128::from(minute)) * 60 + i128::from(second))
                    * 1_000_000_000
                + i128::from(microsecond) * 1000
                + result.nanos.rem_euclid(1000);
            result.zone = Zone::Naive;
            if !opts.ignoretz
                && let Some(tz) = value.cast::<PyDateTime>()?.get_tzinfo()
                && let Some(offset) = offset_us(
                    &value
                        .call_method0(intern!(value.py(), "utcoffset"))
                        .map_err(crate::error_context::external)?,
                )?
            {
                result.nanos -= i128::from(offset) * 1000;
                result.zone = Zone::Object(tz.into_any().unbind());
            }
            return Ok(result);
        }
        // SAFETY: the imported datetime API proves the native date payload before
        // reading it. Existing datetime subclasses retain their actual UTC callback.
        unsafe {
            let ptr = value.as_ptr();

            let days = crate::calendar::ordinal(
                i64::from(ffi::PyDateTime_GET_YEAR(ptr)),
                i64::from(ffi::PyDateTime_GET_MONTH(ptr)),
                i64::from(ffi::PyDateTime_GET_DAY(ptr)),
            ) - 719_163;
            let mut ns = i128::from(days) * 86_400_000_000_000;
            let mut zone = Zone::Naive;
            if datetime {
                ns += ((i128::from(ffi::PyDateTime_DATE_GET_HOUR(ptr)) * 60
                    + i128::from(ffi::PyDateTime_DATE_GET_MINUTE(ptr)))
                    * 60
                    + i128::from(ffi::PyDateTime_DATE_GET_SECOND(ptr)))
                    * 1_000_000_000
                    + i128::from(ffi::PyDateTime_DATE_GET_MICROSECOND(ptr)) * 1000;
                if !opts.ignoretz
                    && ffi::PyDateTime_DATE_GET_TZINFO(ptr) != ffi::Py_None()
                    && let Some(offset) = offset_us(
                        &value
                            .call_method0(intern!(value.py(), "utcoffset"))
                            .map_err(crate::error_context::external)?,
                    )?
                {
                    ns -= i128::from(offset) * 1000;
                    zone = Zone::Object(
                        value
                            .getattr(intern!(value.py(), "tzinfo"))
                            .map_err(crate::error_context::external)?
                            .unbind(),
                    );
                }
            }
            return Ok(Parsed {
                nanos: ns,
                unit: if datetime {
                    Unit::Microsecond
                } else {
                    Unit::Second
                },
                zone,
            });
        }
    }
    if !crate::parser::objects::builtin_number(value) {
        if let Some(result) = read_numpy(value)? {
            return Ok(result);
        }
        if is_polars_series(value) {
            return read_polars(value, opts.ignoretz);
        }
    }
    use crate::numeric::MixedNumber;
    let (nanos, unit) =
        match crate::numeric::scalar_number(value).map_err(crate::error_context::param_error)? {
            MixedNumber::Int(number) => (
                number
                    .checked_mul(opts.input_unit.nanos())
                    .ok_or_else(|| crate::error_context::overflow("numeric epoch is too large"))?,
                opts.input_unit,
            ),
            MixedNumber::Float(number) => (
                float_nanos(number, opts.input_unit)?,
                if number.fract() == 0.0 {
                    opts.input_unit
                } else {
                    Unit::Nanosecond
                },
            ),
        };
    Ok(Parsed {
        nanos,
        unit,
        zone: Zone::Naive,
    })
}

/// Read native column storage with independent validity, never a NumPy sentinel.
/// This epoch-coordinate bridge keeps its former naive carrier role; native
/// aware ticks already denote UTC. Discarding the source timezone adds its
/// offset in the wide core before projecting to the requested output unit.
fn read_polars(value: &Bound<'_, PyAny>, ignoretz: bool) -> PyResult<Parsed> {
    let py = value.py();
    let base = crate::interop::polars_series(py)
        .ok_or_else(|| crate::error_context::runtime("native Series type is unavailable"))?;
    // Capture the native owner once. Only its private clone may be renamed,
    // and neither an overridden exporter nor a nested dtype reaches the SDK.
    let handle = value.getattr("_s").map_err(external)?;
    let native = py.import("polars._plr")?.getattr("PySeries")?;
    if !handle.get_type().is(&native) {
        return Err(type_error("expected native Polars Series storage"));
    }
    let snapshot = handle.call_method0("clone").map_err(external)?;
    let dtype = snapshot.call_method0("dtype").map_err(external)?;
    let datetime = py.import("polars.datatypes.classes")?.getattr("Datetime")?;
    if !dtype.get_type().is(&datetime) {
        return Err(type_error("must be a Polars Datetime Series"));
    }
    snapshot.call_method1("rename", ("",)).map_err(external)?;
    let host = base
        .call_method1("_from_pyseries", (snapshot,))
        .map_err(external)?;
    let source = host.extract::<PySeries>().map_err(external)?;
    let dates = source
        .0
        .datetime()
        .map_err(|_| crate::error_context::type_error("must be a Polars Datetime Series"))?;
    if dates.len() != 1 {
        return Err(crate::error_context::value_error(
            "requires one value; pass a longer Series to Pddt",
        ));
    }
    let tick = dates
        .physical()
        .get(0)
        .ok_or_else(|| crate::error_context::value_error("a null value has no epoch value"))?;
    let source_unit = dates.time_unit();
    let zone = dates.time_zone().as_ref();
    let (scale, unit) = match source_unit {
        TimeUnit::Milliseconds => (1_000_000, Unit::Millisecond),
        TimeUnit::Microseconds => (1000, Unit::Microsecond),
        TimeUnit::Nanoseconds => (1, Unit::Nanosecond),
    };
    // An int64 tick times at most 1e6 is representable in int128, including
    // valid MIN. Polars has no NumPy dtype multiplier or calendar-unit codes.
    let mut parsed = Parsed {
        nanos: i128::from(tick) * scale,
        unit,
        zone: Zone::Naive,
    };
    if ignoretz && let Some(zone) = zone {
        let offset_ns = if let Some(seconds) = crate::temporal_zone::fixed_name_seconds(zone) {
            i128::from(seconds) * 1_000_000_000
        } else {
            // Retain the source engine's regional capacity (including years
            // beyond9999), without first fitting the wall coordinate to i64.
            // Its public offset kernels expect a representable Chrono value.
            let supported = match source_unit {
                TimeUnit::Milliseconds => timestamp_ms_to_datetime_opt(tick).is_some(),
                TimeUnit::Microseconds => timestamp_us_to_datetime_opt(tick).is_some(),
                TimeUnit::Nanoseconds => true,
            };
            if !supported {
                return Err(crate::error_context::overflow(
                    "regional timestamp exceeds the Polars timezone backend range",
                ));
            }
            // The locked SDK deliberately omits its optional timezone
            // kernels. Use the source engine's public offset operations on
            // a plain shell over this same captured native owner instead.
            // This neither calls a source subclass exporter nor fits the
            // shifted date into a narrow intermediate date column.
            let clock = host
                .getattr(intern!(py, "dt"))
                .map_err(crate::error_context::external)?;
            let base = clock
                .call_method0(intern!(py, "base_utc_offset"))
                .map_err(crate::error_context::external)?
                .extract::<PySeries>()?;
            let dst = clock
                .call_method0(intern!(py, "dst_offset"))
                .map_err(crate::error_context::external)?
                .extract::<PySeries>()?;
            let base = base
                .0
                .duration()
                .map_err(crate::pldt::eager_error)?
                .physical()
                .get(0);
            let dst = dst
                .0
                .duration()
                .map_err(crate::pldt::eager_error)?
                .physical()
                .get(0);
            let (Some(base), Some(dst)) = (base, dst) else {
                return Err(crate::error_context::runtime(
                    "native timezone offset is missing",
                ));
            };
            (i128::from(base) + i128::from(dst)) * 1_000_000
        };
        parsed.nanos = parsed
            .nanos
            .checked_add(offset_ns)
            .ok_or_else(|| crate::error_context::overflow("timezone offset arithmetic overflow"))?;
    }
    Ok(parsed)
}

/// Decode all supported NumPy datetime units without a microsecond round trip.
pub(crate) fn read_numpy(value: &Bound<'_, PyAny>) -> PyResult<Option<Parsed>> {
    let Some((ticks, code, multiplier)) = crate::numpy_scalar::datetime_ticks(value)? else {
        return Ok(None);
    };
    numpy_ticks(ticks, code, multiplier).map(Some)
}

/// Decode a checked NumPy buffer element with the scalar decoder's unit rules.
pub(crate) fn numpy_ticks(ticks: i64, code: i32, multiplier: i32) -> PyResult<Parsed> {
    if ticks == i64::MIN {
        return Err(crate::error_context::value_error("NaT has no epoch value"));
    }
    native_datetime_ticks(ticks, code, multiplier)
}

/// Decode a checked native tick before constructing a Python-facing carrier.
pub(crate) fn native_datetime_ticks(ticks: i64, code: i32, multiplier: i32) -> PyResult<Parsed> {
    let decoded = rstimes_core::epoch::decode_numpy_ticks(ticks, code, multiplier)
        .map_err(crate::error_context::core_error)?;
    Ok(Parsed {
        nanos: decoded.nanos,
        unit: decoded.unit,
        zone: Zone::Naive,
    })
}

/// Validate an ordinary timedelta offset without entering foreign adapters.
#[inline(always)]
fn native_offset_us(td: &Bound<'_, PyDelta>) -> PyResult<Option<i64>> {
    let days = i64::from(td.get_days());
    // A normalized offset shorter than a day can only have day 0 or -1.
    // Proving this first keeps the arithmetic safely in i64.
    if !(-1..=0).contains(&days) {
        return Err(crate::error_context::value_error(
            "utcoffset() must be strictly between -24 and +24 hours",
        ));
    }
    let value = (days * 86_400 + i64::from(td.get_seconds())) * 1_000_000
        + i64::from(td.get_microseconds());
    if !crate::precision::valid_offset_us(value) {
        return Err(crate::error_context::value_error(
            "utcoffset() must be strictly between -24 and +24 hours",
        ));
    }
    Ok(Some(value))
}

/// Validate a Python timezone callback before integer arithmetic.
#[inline(always)]
pub(crate) fn offset_us(value: &Bound<'_, PyAny>) -> PyResult<Option<i64>> {
    // SAFETY: module registration imported the datetime C API. The exact type
    // predicate reads only the live object's type, without Python callbacks.
    if unsafe { ffi::PyDelta_CheckExact(value.as_ptr()) != 0 } {
        // SAFETY: the exact timedelta type proves its native layout.
        return native_offset_us(unsafe { value.cast_unchecked::<PyDelta>() });
    }
    foreign_offset_us(value)
}

/// Read foreign duration values only when the offset is not a builtin timedelta.
#[cold]
fn foreign_offset_us(value: &Bound<'_, PyAny>) -> PyResult<Option<i64>> {
    if value.is_none() {
        return Ok(None);
    }
    let td = value.cast::<PyDelta>().map_err(|_| {
        crate::error_context::type_error("utcoffset() must return None or timedelta")
    })?;
    if let Some(nanos) = crate::interop::duration_nanoseconds(value)? {
        if !(-86_400_000_000_000 < nanos && nanos < 86_400_000_000_000) {
            return Err(crate::error_context::value_error(
                "utcoffset() must be strictly between -24 and +24 hours",
            ));
        }
        // Validate both the original span and the floor-to-microsecond result:
        // a legal -24h+1ns would otherwise become the forbidden -24h boundary.
        let micros = nanos.div_euclid(1000) as i64;
        if !crate::precision::valid_offset_us(micros) {
            return Err(crate::error_context::value_error(
                "utcoffset() must be strictly between -24 and +24 hours",
            ));
        }
        return Ok(Some(micros));
    }
    native_offset_us(td)
}

/// Allocate the final Python integer after the native parsing frame completes.
struct EpochInteger(i128);

impl<'py> IntoPyObject<'py> for EpochInteger {
    type Target = PyInt;
    type Output = Bound<'py, PyInt>;
    type Error = std::convert::Infallible;

    #[inline]
    fn into_pyobject(self, py: Python<'py>) -> Result<Self::Output, Self::Error> {
        if let Ok(native) = i64::try_from(self.0) {
            // Qualify native width once. A wide Python integer should not
            // first fail32bits and then repeat the128bit bound check for64.
            if let Ok(narrow) = i32::try_from(native) {
                narrow.into_pyobject(py)
            } else {
                native.into_pyobject(py)
            }
        } else {
            self.0.into_pyobject(py)
        }
    }
}

/// Convert a scalar date/time value directly to integer ticks since 1970-01-01.
#[pyfunction]
#[expect(
    clippy::too_many_arguments,
    reason = "PyO3 binds each public parse_to_epoch option to a separate argument"
)]
#[pyo3(signature=(dtobj,unit=EpochUnit::Known(Unit::Microsecond),default=None,yearfirst=None,dayfirst=None,ignoretz=Flag::Default(false),isoformat=Flag::Default(true),strict=Flag::Default(false),cfg=None,*,input_unit=EpochUnit::Known(Unit::Second)), text_signature="(dtobj, unit='us', default=None, yearfirst=None, dayfirst=None, ignoretz=False, isoformat=True, strict=False, cfg=None, *, input_unit='s')")]
fn parse_to_epoch(
    dtobj: &Bound<'_, PyAny>,
    unit: EpochUnit<'_, '_>,
    default: Option<&Bound<'_, PyAny>>,
    yearfirst: Option<Flag<'_, '_>>,
    dayfirst: Option<Flag<'_, '_>>,
    ignoretz: Flag<'_, '_>,
    isoformat: Flag<'_, '_>,
    strict: Flag<'_, '_>,
    cfg: Option<&Bound<'_, PyAny>>,
    input_unit: EpochUnit<'_, '_>,
) -> PyResult<EpochInteger> {
    let unit = unit.checked("unit")?;
    let yearfirst = yearfirst
        .map(|flag| flag.resolve("parse_to_epoch", "yearfirst"))
        .transpose()?;
    let dayfirst = dayfirst
        .map(|flag| flag.resolve("parse_to_epoch", "dayfirst"))
        .transpose()?;
    let ignoretz = ignoretz.resolve("parse_to_epoch", "ignoretz")?;
    let isoformat = isoformat.resolve("parse_to_epoch", "isoformat")?;
    let strict = strict.resolve("parse_to_epoch", "strict")?;
    let input_unit = input_unit.checked("input_unit")?;
    crate::parser::ConfigArg::Pending(cfg).resolve("parse_to_epoch")?;
    let unit = unit.resolve("unit")?;
    let opts = Options {
        default,
        yearfirst,
        dayfirst,
        ignoretz,
        isoformat,
        strict,
        cfg,
        input_unit: input_unit.resolve("input_unit")?,
    };
    // Ignoring UTC leaves the same wall coordinate. All other zones and
    // subclasses retain read()'s full callback and zone-identity contract.
    // SAFETY: dtobj owns a live reference throughout the attached type check.
    if unsafe { ffi::Py_TYPE(dtobj.as_ptr()) } == crate::interop::datetime_type_ptr(dtobj.py())?
        && let Ok(date) = dtobj.cast_exact::<PyDateTime>()
        && let Some(zone) = date.get_tzinfo()
        && zone.as_ptr() == PyTzInfo::utc(dtobj.py())?.as_ptr()
    {
        return Ok(EpochInteger(unit.ticks(i128::from(wall_us(date)) * 1000)));
    }
    let value = read(dtobj, &opts)
        .map(|result| unit.ticks(result.nanos))
        .map_err(|error| {
            crate::parser::entry_error(dtobj.py(), "parse_to_epoch", "dtobj", dtobj, error)
        })?;
    Ok(EpochInteger(value))
}

fn wall_us(date: &Bound<'_, PyDateTime>) -> i64 {
    crate::host_zone::wall_us(crate::interop::datetime_parts(date))
}

const MIN_MS: i64 = -62_135_596_800_000;
const MAX_MS: i64 = 253_402_300_799_999;

fn date_range_error() -> PyErr {
    crate::error_context::overflow("date value out of range")
}

/// Convert integer Unix milliseconds to a UTC-aware datetime.
#[pyfunction(text_signature = "(value)")]
fn from_unix_ms<'py>(value: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = value.py();
    let ms = crate::numeric::scalar_int_i64(value).map_err(|reject| {
        crate::error_context::from_param_reject(py, reject, "from_unix_ms", "value", value, None)
    })?;
    let convert = || {
        if !(MIN_MS..=MAX_MS).contains(&ms) {
            return Err(date_range_error());
        }
        let fields = crate::civil::microsecond_fields(
            ms.div_euclid(86_400_000) + 719_163,
            ms.rem_euclid(86_400_000) * 1000,
        )
        .map_err(|_| date_range_error())?;
        crate::interop::new_datetime_with_fold(
            py,
            fields.map(|n| n as i32),
            Some(PyTzInfo::utc(py)?.as_any()),
            0,
        )
    };
    convert().map_err(|error| argument(py, error, "from_unix_ms", "value", value))
}

/// Convert an aware datetime to integer Unix milliseconds, rounding down.
#[pyfunction(text_signature = "(value)")]
fn to_unix_ms<'py>(value: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    unix_milliseconds(value)
        .map_err(|error| argument(value.py(), error, "to_unix_ms", "value", value))
}

fn unix_milliseconds<'py>(value: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = value.py();
    let date = value
        .cast::<PyDateTime>()
        .map_err(|_| type_error("value must be a datetime"))?;
    let utc = PyTzInfo::utc(py)?;
    let exact = value.is_exact_instance_of::<PyDateTime>();
    let zone = exact.then(|| date.get_tzinfo()).flatten();
    if zone
        .as_ref()
        .is_some_and(|zone| zone.as_ptr() == utc.as_ptr())
    {
        return Ok(PyInt::new(py, wall_us(date).div_euclid(1000)).into_any());
    }
    let offset = value
        .call_method0(intern!(py, "utcoffset"))
        .map_err(external)?;
    if offset.is_none() {
        return Err(value_error("value must be timezone-aware"));
    }
    if let Some(zone) = zone
        && (crate::date_input::standard_fixed(&zone) || crate::host_zone::is_exact_zoneinfo(&zone))
        && let Ok(delta) = offset.cast_exact::<PyDelta>()
        && let Some(us) = native_offset_us(delta)?
    {
        let instant = wall_us(date) - us;
        if !(MIN_MS * 1000..(MAX_MS + 1) * 1000).contains(&instant) {
            return Err(date_range_error());
        }
        return Ok(PyInt::new(py, instant.div_euclid(1000)).into_any());
    }
    // Keep Python's evaluation order, including overloaded arithmetic on
    // attributes of a custom subtraction result. Mark every callback failure
    // before the outer argument context sees it.
    let callbacks = || {
        let converted = value.call_method1(intern!(py, "astimezone"), (utc,))?;
        // PyO3 restricts this extension to its initializing interpreter.
        // Only the builtin UTC epoch can be published, never a callback result.
        static EPOCH: pyo3::sync::PyOnceLock<Py<PyAny>> = pyo3::sync::PyOnceLock::new();
        let epoch = crate::python_cache::get_or_prepare(&EPOCH, py, || {
            crate::interop::new_datetime_with_fold(
                py,
                [1970, 1, 1, 0, 0, 0, 0],
                Some(utc.as_any()),
                0,
            )
            .map(Bound::unbind)
        })?;
        let delta = converted.sub(epoch.bind(py))?;
        if delta.is_exact_instance_of::<PyDelta>() {
            let duration = delta.cast_exact::<PyDelta>()?;
            let seconds =
                i64::from(duration.get_days()) * 86_400 + i64::from(duration.get_seconds());
            let millis = seconds * 1000 + i64::from(duration.get_microseconds() / 1000);
            return Ok(PyInt::new(py, millis).into_any());
        }
        let days = delta.getattr(intern!(py, "days"))?.mul(86_400)?;
        let seconds = days.add(delta.getattr(intern!(py, "seconds"))?)?;
        let millis = seconds.mul(1000)?;
        millis.add(
            delta
                .getattr(intern!(py, "microseconds"))?
                .floor_div(1000)?,
        )
    };
    callbacks().map_err(external)
}

/// Register the scalar epoch API beside the existing datetime parser APIs.
pub(crate) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    for function in [
        wrap_pyfunction!(from_unix_ms, module)?,
        wrap_pyfunction!(to_unix_ms, module)?,
    ] {
        function.setattr("__module__", "rstimes")?;
        module.add_function(function)?;
    }
    module.add_function(wrap_pyfunction!(parse_to_epoch, module)?)?;
    module
        .getattr("parse_to_epoch")
        .map_err(crate::error_context::external)?
        .setattr("__module__", "rstimes.parser")?;
    Ok(())
}

/// Materialize a completed native zone only at an actual Python output boundary.
pub(crate) fn zone_object(py: Python<'_>, zone: &Zone) -> PyResult<Py<PyAny>> {
    match zone {
        Zone::Naive => Ok(py.None()),
        Zone::Object(value) => Ok(value.clone_ref(py)),
        Zone::Offset(us) => {
            // SAFETY: checked offsets fit a normalized one-day timedelta. Bound
            // retains its owner through the SDK's timezone constructor.
            let delta = unsafe {
                Bound::from_owned_ptr_or_err(
                    py,
                    ffi::PyDelta_FromDSU(
                        0,
                        us.div_euclid(1_000_000) as i32,
                        us.rem_euclid(1_000_000) as i32,
                    ),
                )?
            };
            unsafe { Bound::from_owned_ptr_or_err(py, ffi::PyTimeZone_FromOffset(delta.as_ptr())) }
                .map(Bound::unbind)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::Unit;

    #[test]
    fn integer_projection_keeps_negative_floor_and_both_sides_of_the_narrow_boundary() {
        let values = [
            i128::MIN,
            i128::MIN + 1,
            i128::from(i64::MIN) - 1,
            i128::from(i64::MIN),
            i128::from(i64::MIN) + 1,
            -(1_i128 << 95) - 1,
            -(1_i128 << 95),
            -(1_i128 << 95) + 1,
            -1_000_000_001,
            -1001,
            -1000,
            -999,
            -1,
            0,
            1,
            999,
            1000,
            1001,
            1_000_000_001,
            i128::from(i64::MAX) - 1,
            i128::from(i64::MAX),
            i128::from(i64::MAX) + 1,
            (1_i128 << 95) - 1,
            1_i128 << 95,
            (1_i128 << 95) + 1,
            i128::MAX,
        ];
        for unit in [
            Unit::Second,
            Unit::Millisecond,
            Unit::Microsecond,
            Unit::Nanosecond,
        ] {
            for value in values {
                assert_eq!(unit.ticks(value), value.div_euclid(unit.nanos()));
            }
        }
    }
}
