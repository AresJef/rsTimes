//! Function-based date/time parsing and the Python compatibility boundary.
pub(crate) use rstimes_core::parser::completion;
pub(crate) mod config;
pub(crate) use rstimes_core::parser::core;
pub(crate) use rstimes_core::parser::fields;
pub(crate) mod formatted;
pub(crate) mod iso_factory;
pub(crate) mod native;
mod numbers;
pub(crate) mod objects;
pub(crate) mod prepared;
pub(crate) mod text;
pub(crate) mod zones;

use config::Configs;
use fields::{Fields, Lenient, Nano, ParseError, Policy, Strict};

use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyAny, PyString, PyTuple};
use pyo3::{Borrowed, ffi};
use rstimes_core::parser::text_utf8::Tokens;
use std::sync::Arc;
use text::TextView;

/// Native fields plus an optional, already registered regional boundary.
pub(crate) struct ParsedFields<P: Policy> {
    pub fields: Fields<P>,
    pub region: Option<Arc<zones::RegisteredZone>>,
    pub default_date: Option<[i32; 3]>,
}
impl<P: Policy> std::ops::Deref for ParsedFields<P> {
    type Target = Fields<P>;
    fn deref(&self) -> &Self::Target {
        &self.fields
    }
}

static DATETIME_KEYWORDS: PyOnceLock<Py<PyTuple>> = PyOnceLock::new();

/// A Python boundary truth value, stored as a native bool after extraction.
pub(crate) struct Truth(pub(crate) bool);
/// Read an ordinary option once; no arbitrary truth protocol is part of the API.
#[inline]
pub(crate) fn truth(value: &Bound<'_, PyAny>) -> PyResult<bool> {
    crate::numeric::boolean(value)
}
impl<'a, 'py> FromPyObject<'a, 'py> for Truth {
    type Error = PyErr;
    fn extract(value: Borrowed<'a, 'py, PyAny>) -> PyResult<Self> {
        Ok(Self(truth(&value)?))
    }
}

#[cold]
#[inline(never)]
pub(crate) fn native_error(error: ParseError) -> PyErr {
    match error {
        ParseError::Value(message) => {
            Python::attach(|py| crate::error_context::domain(py, "ParseError", message))
        }
        ParseError::Overflow(message) => crate::error_context::overflow(message),
        ParseError::Assertion(message) => crate::error_context::runtime(message),
        ParseError::UnknownRegion(key) => Python::attach(|py| {
            let word = text::unicode(py, &key);
            match word.and_then(|word| crate::error_context::preview(&word)) {
                Ok(key) => crate::error_context::domain(
                    py,
                    "ParseError",
                    format!(
                        "time zone {key} is not registered; register the IANA name with cfg.add_tzone() and pass cfg to this call"
                    ),
                ),
                Err(error) => error,
            }
        }),
        ParseError::ConflictingRegions(key, previous) => Python::attach(|py| {
            let message = (|| -> PyResult<String> {
                Ok(format!(
                    "conflicting time zones: {} and {}",
                    crate::error_context::text_preview(py, &key)?,
                    crate::error_context::text_preview(py, &previous)?
                ))
            })();
            match message {
                Ok(message) => crate::error_context::domain(py, "ParseError", message),
                Err(error) => error,
            }
        }),
    }
}
/// Complete error context at the actual public parser entry.
#[cold]
#[inline(never)]
pub(crate) fn entry_error(
    py: Python<'_>,
    entry: &str,
    parameter: &str,
    input: &Bound<'_, PyAny>,
    error: PyErr,
) -> PyErr {
    crate::error_context::argument(py, error, entry, parameter, input)
}

#[inline]
fn is_date_default(value: &Bound<'_, PyAny>) -> bool {
    // SAFETY: the imported datetime API checks live objects under the GIL.
    // Exact date/datetime values avoid a subtype walk; subclasses retain the
    // existing native-layout check and never read overridden Python properties.
    unsafe {
        ffi::PyDate_CheckExact(value.as_ptr()) != 0
            || ffi::PyDateTime_CheckExact(value.as_ptr()) != 0
            || ffi::PyDate_Check(value.as_ptr()) != 0
    }
}

/// Complete shared native fields; Python exceptions are created only here.
#[inline]
pub(crate) fn complete<P: Policy>(f: &Fields<P>, default: Option<[i32; 3]>) -> PyResult<[i32; 7]> {
    completion::complete(f, default).map_err(native_error)
}

fn build<'py, P: Policy>(
    py: Python<'py>,
    f: &Fields<P>,
    default: Option<&Bound<'py, PyAny>>,
    default_date: Option<[i32; 3]>,
    dtclass: Option<&Bound<'py, PyAny>>,
    ignoretz: bool,
    region: Option<&zones::RegisteredZone>,
) -> PyResult<Py<PyAny>> {
    let values = complete(f, default_date)?;
    if let Some(region) = region.filter(|_| !ignoretz) {
        return build_region(py, region, values, default, dtclass);
    }
    let [yy, mm, dd, h, m, s, us] = values;
    let tz = if ignoretz || !f.is_tzoffset_set() {
        None
    } else {
        let offset_us = f.timezone_microseconds();
        if !crate::precision::valid_offset_us(offset_us) {
            return Err(invalid_offset(py, offset_us));
        }
        if offset_us == 0 {
            // SAFETY: datetime API owns the UTC singleton for this interpreter;
            // take an owned reference while the GIL and imported API are live.
            Some(unsafe { Bound::from_borrowed_ptr(py, ffi::PyDateTime_TimeZone_UTC()) })
        } else {
            // SAFETY: datetime API has been imported. Constructors consume the
            // normalized delta synchronously; owned references are checked.
            let offset = unsafe {
                Bound::from_owned_ptr_or_err(
                    py,
                    ffi::PyDelta_FromDSU(0, f.tzoffset, f.tzoffset_microsecond),
                )?
            };
            Some(unsafe {
                Bound::from_owned_ptr_or_err(py, ffi::PyTimeZone_FromOffset(offset.as_ptr()))?
            })
        }
    };
    construct(
        py,
        [yy, mm, dd, h, m, s, us],
        tz,
        zones::default_fold(default),
        dtclass,
    )
}

/// Describe the completed text offset, without rerunning any parsing or callbacks.
pub(crate) fn invalid_offset(py: Python<'_>, offset_us: i64) -> PyErr {
    let magnitude = offset_us.unsigned_abs();
    let sign = if offset_us < 0 { '-' } else { '+' };
    let hours = magnitude / 3_600_000_000;
    let minutes = magnitude / 60_000_000 % 60;
    let seconds = magnitude / 1_000_000 % 60;
    let fraction = magnitude % 1_000_000;
    let clock = if fraction == 0 {
        format!("{sign}{hours:02}:{minutes:02}:{seconds:02}")
    } else {
        format!("{sign}{hours:02}:{minutes:02}:{seconds:02}.{fraction:06}")
    };
    crate::error_context::domain(
        py,
        "ParseError",
        format!(
            "UTC offset {clock} is invalid; it must be strictly between -24:00:00 and +24:00:00"
        ),
    )
}

/// Keep regional preparation out of the ordinary date constructor's frame.
#[inline(never)]
fn build_region<'py>(
    py: Python<'py>,
    region: &zones::RegisteredZone,
    values: [i32; 7],
    default: Option<&Bound<'py, PyAny>>,
    dtclass: Option<&Bound<'py, PyAny>>,
) -> PyResult<Py<PyAny>> {
    let zone = zones::object(py, region)?;
    construct(
        py,
        values,
        Some(zone.clone()),
        zones::default_fold(default),
        dtclass,
    )
}

/// Shared final allocation and custom-constructor error contract.
#[inline(always)]
fn construct<'py>(
    py: Python<'py>,
    [yy, mm, dd, h, m, s, us]: [i32; 7],
    tz: Option<Bound<'py, PyAny>>,
    output_fold: i32,
    dtclass: Option<&Bound<'py, PyAny>>,
) -> PyResult<Py<PyAny>> {
    if let Some(cls) = dtclass.filter(|c| !c.is_none())
        && cls.as_ptr() != crate::interop::datetime_type_ptr(py)?.cast()
    {
        let zone = tz.unwrap_or_else(|| py.None().into_bound(py));
        return objects::construct_custom(
            py,
            [yy, mm, dd, h, m, s, us].map(i64::from),
            &zone,
            output_fold,
            cls,
        );
    }
    crate::interop::new_datetime_with_fold(py, [yy, mm, dd, h, m, s, us], tz.as_ref(), output_fold)
        .map(Bound::unbind)
}

/// Parse date or datetime text into a datetime.datetime (or dtclass) instance.
///
/// Recognizes ISO and natural-language date/time fields and forwards any
/// retained timezone and fold to the target constructor. Missing regional
/// local times are not repaired or rejected by the parser itself (for
/// example, Pydt rejects nonexistent local times).
///
/// Parameters
/// ----------
/// dtstr : str
///     Date or datetime text to parse.
/// default : date-like | None, default None
///     Complete fallback date used to fill missing year, month, and day only
///     (accepts date, datetime, complete date text, epoch seconds, or
///     numpy.datetime64; rejects NaT). A datetime default also supplies its
///     fold; otherwise fold=0.
/// yearfirst : bool | None, default None
///     Prefer a leading year in ambiguous numeric dates. None uses cfg (or
///     True when cfg is None).
/// dayfirst : bool | None, default None
///     Prefer day before month in ambiguous numeric dates. None uses cfg (or
///     False when cfg is None).
/// ignoretz : bool, default True
///     True discards recognized timezone offsets and names without changing
///     the clock; False attaches the recognized timezone.
/// isoformat : bool, default True
///     Try ISO 8601 forms before the general grammar (does not restrict
///     input to ISO text).
/// strict : bool, default False
///     True rejects out-of-range fields, conflicting repeated fields, a
///     weekday inconsistent with the full date, and hours outside 1..12 with
///     AM/PM. False clamps out-of-range fields without carrying and lets
///     later conflicting fields win. Two-digit years require strict=False
///     and a complete default date.
/// cfg : Configs | None, default None
///     Optional vocabulary, timezone-name, and date-order rules. None uses
///     the library defaults.
/// dtclass : type[datetime] | Callable[..., datetime subclass | None] | None, default None
///     Target datetime class or callable constructor (called with keyword
///     arguments year, month, day, hour, minute, second, microsecond, tzinfo,
///     and fold; must return a datetime instance or None). None constructs a
///     standard-library datetime.datetime.
///
/// Returns
/// -------
/// datetime.datetime | datetime subclass | None
///     Parsed datetime.datetime when dtclass is None, an instance of dtclass
///     when dtclass is a datetime subclass, or the value returned by a custom
///     dtclass callable (which may be None).
///
/// Raises
/// ------
/// TypeError
///     dtstr is not a str, an option has an unsupported type, or a custom
///     dtclass callable returns a value other than a datetime instance or
///     None.
/// ParseError
///     Text cannot be interpreted, a required date part is missing, or a
///     strict rule fails.
/// ValueError
///     default is NaN/NaT, or the target constructor rejects the completed
///     fields (such as a year outside 1..9999). Errors raised by dtclass
///     propagate unchanged.
/// OverflowError
///     An integer field exceeds the supported conversion range.
///
/// Notes
/// -----
/// Boolean options accept only bool values; other values raise TypeError.
/// yearfirst and dayfirst also accept None to inherit the Configs or library
/// default.
///
/// Examples
/// --------
/// >>> from rstimes import parse_str
/// >>> parse_str("2024-01-02 12:99").minute
/// 59
/// >>> parse_str("2024-05-07T15:30+08:00", ignoretz=False).isoformat()
/// '2024-05-07T15:30:00+08:00'
// Parameter order includes the approved strict position before cfg.
#[expect(
    clippy::too_many_arguments,
    reason = "Preserve the public Python parser signature"
)]
#[pyfunction]
#[pyo3(signature=(dtstr,default=None,yearfirst=None,dayfirst=None,ignoretz=Truth(true),isoformat=Truth(true),strict=Truth(false),cfg=None,dtclass=None),
text_signature="(dtstr, default=None, yearfirst=None, dayfirst=None, ignoretz=True, isoformat=True, strict=False, cfg=None, dtclass=None)")]
fn parse_str<'py>(
    py: Python<'py>,
    dtstr: &Bound<'py, PyAny>,
    default: Option<&Bound<'py, PyAny>>,
    yearfirst: Option<Truth>,
    dayfirst: Option<Truth>,
    ignoretz: Truth,
    isoformat: Truth,
    strict: Truth,
    cfg: Option<&Bound<'py, PyAny>>,
    dtclass: Option<&Bound<'py, PyAny>>,
) -> PyResult<Py<PyAny>> {
    let yearfirst = yearfirst.map(|flag| flag.0);
    let dayfirst = dayfirst.map(|flag| flag.0);
    let input = dtstr
        .cast::<PyString>()
        .map_err(|_| crate::error_context::expected_type(dtstr, "parse_str", "dtstr", "a str"))?;
    parse_string(
        input,
        default,
        ParseOptions {
            yearfirst,
            dayfirst,
            ignoretz: ignoretz.0,
            isoformat: isoformat.0,
            cfg: ConfigArg::Pending(cfg),
        },
        strict.0,
        dtclass,
    )
    .map_err(|error| entry_error(py, "parse_str", "dtstr", dtstr, error))
}

#[derive(Clone, Copy)]
pub(crate) enum ConfigArg<'a, 'py> {
    Pending(Option<&'a Bound<'py, PyAny>>),
    Checked(Option<&'a Bound<'py, Configs>>),
}

impl<'a, 'py> From<Option<&'a Bound<'py, PyAny>>> for ConfigArg<'a, 'py> {
    fn from(value: Option<&'a Bound<'py, PyAny>>) -> Self {
        Self::Pending(value)
    }
}

impl<'a, 'py> ConfigArg<'a, 'py> {
    #[inline]
    fn resolve(self, entry: &str) -> PyResult<Option<&'a Bound<'py, Configs>>> {
        match self {
            Self::Checked(cfg) => Ok(cfg),
            Self::Pending(None) => Ok(None),
            Self::Pending(Some(value)) => check_config(value, entry),
        }
    }
}

// Keep the explicit argument check shared across the scalar policies.
#[inline(never)]
fn check_config<'a, 'py>(
    value: &'a Bound<'py, PyAny>,
    entry: &str,
) -> PyResult<Option<&'a Bound<'py, Configs>>> {
    if value.is_none() {
        return Ok(None);
    }
    value
        .cast::<Configs>()
        .map(Some)
        .map_err(|_| invalid_config(value, entry))
}

#[cold]
#[inline(never)]
fn invalid_config(value: &Bound<'_, PyAny>, entry: &str) -> PyErr {
    crate::error_context::expected_type(value, entry, "cfg", "a Configs instance or None")
}

#[derive(Clone, Copy)]
pub(crate) struct ParseOptions<C> {
    pub(crate) yearfirst: Option<bool>,
    pub(crate) dayfirst: Option<bool>,
    pub(crate) ignoretz: bool,
    pub(crate) isoformat: bool,
    pub(crate) cfg: C,
}

#[inline]
fn parse_string<'py>(
    input: &Bound<'py, PyString>,
    default: Option<&Bound<'py, PyAny>>,
    options: ParseOptions<ConfigArg<'_, 'py>>,
    strict: bool,
    dtclass: Option<&Bound<'py, PyAny>>,
) -> PyResult<Py<PyAny>> {
    if strict {
        parse_policy::<Strict>(input, default, options, dtclass)
    } else {
        parse_policy::<Lenient>(input, default, options, dtclass)
    }
}

/// Convert text or a scalar date/time value into a datetime.datetime (or dtclass) instance.
///
/// Accepts date/datetime text, Python date or datetime, numeric epoch seconds
/// (integers and floats, rejecting bool), or a NumPy datetime64 scalar.
/// Text inputs follow parse_str; existing datetime objects keep their own
/// timezone and fold; date objects become midnight (00:00:00).
///
/// Parameters
/// ----------
/// dtobj : str | datetime.datetime | datetime.date | int | float | numpy.datetime64
///     Scalar date/time input to convert. Booleans, NaN, NaT, and sequences
///     or arrays are rejected.
/// default : date-like | None, default None
///     Complete fallback date used when dtobj is text missing year, month, or
///     day. Read and validated on text inputs (even when the text already has
///     a full date) and ignored on non-text inputs. A datetime default also
///     supplies fold; otherwise fold=0.
/// yearfirst : bool | None, default None
///     Prefer a leading year in ambiguous numeric date text. None uses cfg
///     (or True when cfg is None). Validated on both text and non-text inputs.
/// dayfirst : bool | None, default None
///     Prefer day before month in ambiguous numeric date text. None uses cfg
///     (or False when cfg is None). Validated on both text and non-text
///     inputs.
/// ignoretz : bool, default True
///     For text, True discards recognized timezone offsets and names without
///     changing the clock; False attaches the recognized timezone. Existing
///     datetime inputs keep their own timezone regardless of ignoretz.
///     Validated on both text and non-text inputs.
/// isoformat : bool, default True
///     For text, try ISO 8601 forms before the general grammar. Validated on
///     both text and non-text inputs.
/// strict : bool, default False
///     For text, True rejects invalid or conflicting fields, inconsistent
///     weekdays, and hours outside 1..12 with AM/PM; False clamps invalid
///     fields without carrying. Validated on both text and non-text inputs.
/// cfg : Configs | None, default None
///     Optional vocabulary, timezone-name, and date-order rules for text
///     inputs. Validated on both text and non-text inputs.
/// dtclass : type[datetime] | Callable[..., datetime subclass | None] | None, default None
///     Target datetime class or callable constructor (called with keyword
///     arguments year, month, day, hour, minute, second, microsecond, tzinfo,
///     and fold; must return a datetime instance or None). None constructs a
///     standard-library datetime.datetime.
///
/// Returns
/// -------
/// datetime.datetime | datetime subclass | None
///     Converted datetime.datetime when dtclass is None, an instance of
///     dtclass when dtclass is a datetime subclass, or the value returned by a
///     custom dtclass callable (which may be None).
///
/// Raises
/// ------
/// TypeError
///     dtobj or a validated option has an unsupported type (including bool for
///     dtobj), or a custom dtclass callable returns something other than a
///     datetime instance or None.
/// ParseError
///     Text cannot be interpreted, a required date part is missing, or a
///     strict rule fails.
/// ValueError
///     dtobj (or default on text inputs) is NaN or NaT, or the target
///     constructor rejects the completed fields (for example, a parsed text
///     year outside 1..9999). Errors raised by dtclass propagate unchanged.
/// OverflowError
///     A numeric epoch value (when dtclass is None) or intermediate integer
///     exceeds the supported range.
///
/// Notes
/// -----
/// Boolean options accept only bool values; other values raise TypeError.
/// yearfirst and dayfirst also accept None to inherit the Configs or library
/// default.
///
/// Examples
/// --------
/// >>> from rstimes import parse
/// >>> parse(1.1).isoformat()
/// '1970-01-01T00:00:01.100000'
#[expect(
    clippy::too_many_arguments,
    reason = "Preserve the public Python parser signature"
)]
#[pyfunction]
#[pyo3(signature=(dtobj,default=None,yearfirst=None,dayfirst=None,ignoretz=Truth(true),isoformat=Truth(true),strict=Truth(false),cfg=None,dtclass=None),
text_signature="(dtobj, default=None, yearfirst=None, dayfirst=None, ignoretz=True, isoformat=True, strict=False, cfg=None, dtclass=None)")]
fn parse<'py>(
    py: Python<'py>,
    dtobj: &Bound<'py, PyAny>,
    default: Option<&Bound<'py, PyAny>>,
    yearfirst: Option<Truth>,
    dayfirst: Option<Truth>,
    ignoretz: Truth,
    isoformat: Truth,
    strict: Truth,
    cfg: Option<&Bound<'py, PyAny>>,
    dtclass: Option<&Bound<'py, PyAny>>,
) -> PyResult<Py<PyAny>> {
    let yearfirst = yearfirst.map(|flag| flag.0);
    let dayfirst = dayfirst.map(|flag| flag.0);
    // Unlike parse_str, the object entrance checks cfg before dispatching.
    let cfg = ConfigArg::Checked(ConfigArg::Pending(cfg).resolve("parse")?);
    if let Ok(input) = dtobj.cast::<PyString>() {
        return parse_string(
            input,
            default,
            ParseOptions {
                yearfirst,
                dayfirst,
                ignoretz: ignoretz.0,
                isoformat: isoformat.0,
                cfg,
            },
            strict.0,
            dtclass,
        )
        .map_err(|error| entry_error(py, "parse", "dtobj", dtobj, error));
    }
    objects::convert(py, dtobj, dtclass)
        .map_err(|error| entry_error(py, "parse", "dtobj", dtobj, error))
}

/// Apply exactly the parser options fixed by Pydt.diff's input conversion.
#[pyfunction]
fn _pydt_diff_input<'py>(py: Python<'py>, dtobj: &Bound<'py, PyAny>) -> PyResult<Py<PyAny>> {
    parse(
        py,
        dtobj,
        None,
        None,
        None,
        Truth(false),
        Truth(true),
        Truth(false),
        None,
        None,
    )
}

// Each policy has concrete native storage. The ordinary path contains neither
// duplicate-field bookkeeping nor a history container to release.
fn parse_policy<'py, P: Policy>(
    input: &Bound<'py, PyString>,
    default: Option<&Bound<'py, PyAny>>,
    options: ParseOptions<ConfigArg<'_, 'py>>,
    dtclass: Option<&Bound<'py, PyAny>>,
) -> PyResult<Py<PyAny>> {
    let fields = read_fields::<P>(input, default, options)?;
    build(
        input.py(),
        &fields.fields,
        default,
        fields.default_date,
        dtclass,
        options.ignoretz,
        fields.region.as_deref(),
    )
}

#[cold]
fn no_match(py: Python<'_>) -> PyErr {
    crate::error_context::domain(
        py,
        "ParseError",
        "no date/time fields could be read; provide a recognizable date or time".to_owned(),
    )
}

#[inline(always)]
pub(crate) fn read_fields<'a, 'py: 'a, P: Policy>(
    input: &Bound<'py, PyString>,
    default: Option<&Bound<'py, PyAny>>,
    options: ParseOptions<impl Into<ConfigArg<'a, 'py>>>,
) -> PyResult<ParsedFields<P>> {
    let options = ParseOptions {
        cfg: options.cfg.into(),
        yearfirst: options.yearfirst,
        dayfirst: options.dayfirst,
        ignoretz: options.ignoretz,
        isoformat: options.isoformat,
    };
    read_fields_candidate::<P>(input, default, options)?.ok_or_else(|| no_match(input.py()))
}

/// String subtraction may negotiate only a genuine native no-match.
/// Real strings use native storage; field, timezone or overflow failures propagate.
pub(crate) fn arithmetic_date<'py>(operand: &Bound<'py, PyAny>) -> PyResult<Option<Py<PyAny>>> {
    let py = operand.py();
    let text = operand.cast::<PyString>()?;
    let Some(parsed) = read_fields_candidate::<Lenient>(
        text,
        None,
        ParseOptions {
            yearfirst: None,
            dayfirst: None,
            ignoretz: false,
            isoformat: true,
            cfg: ConfigArg::Checked(None),
        },
    )?
    else {
        return Ok(None);
    };
    if !(parsed.is_year_set() && parsed.is_month_set() && parsed.is_day_set()) {
        return Ok(None);
    }
    build(
        py,
        &parsed.fields,
        None,
        None,
        None,
        false,
        parsed.region.as_deref(),
    )
    .map(Some)
}

/// Shared native scanner/resolver used by datetime and epoch result builders.
#[inline(always)]
fn read_fields_candidate<'py, P: Policy>(
    input: &Bound<'py, PyString>,
    default: Option<&Bound<'py, PyAny>>,
    options: ParseOptions<ConfigArg<'_, 'py>>,
) -> PyResult<Option<ParsedFields<P>>> {
    let py = input.py();
    let default_date = prepare_default(
        py,
        default,
        options.yearfirst,
        options.dayfirst,
        options.isoformat,
        options.cfg,
        P::STRICT,
    )
    .map_err(|error| match default {
        Some(value) => entry_error(py, "", "default", value, error),
        None => error,
    })?;
    scan_prepared::<P>(input, default_date, options)
}

/// Read a batch text element after its independent default was prepared once.
#[expect(
    clippy::too_many_arguments,
    reason = "Keep the date_input batch adapter signature"
)]
pub(crate) fn read_fields_prepared<'py, P: Policy>(
    py: Python<'py>,
    input: &Bound<'py, PyString>,
    default_date: Option<[i32; 3]>,
    yearfirst: Option<bool>,
    dayfirst: Option<bool>,
    ignoretz: bool,
    isoformat: bool,
    cfg: Option<&Bound<'py, PyAny>>,
) -> PyResult<ParsedFields<P>> {
    scan_prepared::<P>(
        input,
        default_date,
        ParseOptions {
            yearfirst,
            dayfirst,
            ignoretz,
            isoformat,
            cfg: ConfigArg::Pending(cfg),
        },
    )?
    .ok_or_else(|| no_match(py))
}

/// Read a callback-free collection element with its once-prepared rule owner.
#[inline(always)]
pub(crate) fn read_collection_fields<P: Policy>(
    py: Python<'_>,
    input: &Bound<'_, PyString>,
    options: native::Options,
    rules: &config::FormatRules,
    scratch: &mut native::Scratch,
) -> PyResult<ParsedFields<P>> {
    scan_with_rules::<P, _>(
        TextView::new(input),
        options,
        false,
        &mut rules.native_view(),
        Some(scratch.tokens()),
    )
    .map_err(native_error)?
    .ok_or_else(|| no_match(py))
}

/// Shared scan/resolution body; no result object or default conversion is made here.
#[inline(always)]
fn scan_prepared<'py, P: Policy>(
    input: &Bound<'py, PyString>,
    default_date: Option<[i32; 3]>,
    ParseOptions {
        yearfirst,
        dayfirst,
        ignoretz,
        isoformat,
        cfg,
    }: ParseOptions<ConfigArg<'_, 'py>>,
) -> PyResult<Option<ParsedFields<P>>> {
    let options = native::Options {
        default: default_date,
        yearfirst,
        dayfirst,
        isoformat,
    };
    let view = TextView::new(input);
    let result = if let Some(configuration) = cfg.resolve("")? {
        // Recognition only reads native data. The registry retains every zone
        // until the borrow ends, before error conversion or Python callbacks.
        let config = config::read(configuration)?;
        scan_with_rules::<P, _>(view, options, ignoretz, &mut config.native_view(), None)
    } else {
        scan_with_rules::<P, _>(view, options, ignoretz, &mut config::DefaultView, None)
    };
    result.map_err(native_error)
}

#[inline(always)]
fn scan_with_rules<P: Policy, R>(
    mut view: TextView<'_>,
    options: native::Options,
    ignoretz: bool,
    rules: &mut R,
    scratch: Option<&mut Tokens>,
) -> fields::ParseResult<Option<ParsedFields<P>>>
where
    R: core::Recognition<Region = Arc<zones::RegisteredZone>>,
{
    let native::Options {
        default,
        yearfirst,
        dayfirst,
        isoformat,
    } = options;
    let parsed = core::read::<P, _, _>(
        &mut view, rules, default, yearfirst, dayfirst, ignoretz, isoformat, scratch,
    )?;
    Ok(parsed.map(|parsed| ParsedFields {
        fields: parsed.fields,
        region: parsed.region,
        default_date: default,
    }))
}

fn prepare_snapshot_default<P: Policy>(
    input: &Bound<'_, PyString>,
    yearfirst: Option<bool>,
    dayfirst: Option<bool>,
    isoformat: bool,
    cfg: &Configs,
) -> PyResult<Option<[i32; 3]>> {
    let parsed = scan_with_rules::<P, _>(
        TextView::new(input),
        native::Options {
            default: None,
            yearfirst,
            dayfirst,
            isoformat,
        },
        true,
        &mut cfg.native_view(),
        None,
    )
    .map_err(native_error)?
    .ok_or_else(|| no_match(input.py()))?;
    let [year, month, day, ..] = complete(&parsed.fields, None)?;
    Ok(Some([year, month, day]))
}

/// Prepare a standalone fallback once, retaining native calendar fields only.
/// Only the caller's original datetime may supply fold at the zone boundary.
#[inline]
pub(crate) fn prepare_default<'a, 'py: 'a>(
    _py: Python<'_>,
    default: Option<&Bound<'_, PyAny>>,
    yearfirst: Option<bool>,
    dayfirst: Option<bool>,
    isoformat: bool,
    cfg: impl Into<ConfigArg<'a, 'py>>,
    strict: bool,
) -> PyResult<Option<[i32; 3]>> {
    let Some(value) = default.filter(|value| !value.is_none()) else {
        return Ok(None);
    };
    let native_date = is_date_default(value);
    if native_date {
        // SAFETY: the native date predicate proves the stored field layout.
        let year = unsafe { ffi::PyDateTime_GET_YEAR(value.as_ptr()) };
        if !crate::interop::needs_true_year(year) {
            return Ok(Some(unsafe {
                [
                    year,
                    ffi::PyDateTime_GET_MONTH(value.as_ptr()),
                    ffi::PyDateTime_GET_DAY(value.as_ptr()),
                ]
            }));
        }
    }
    prepare_other_default(
        value,
        native_date,
        yearfirst,
        dayfirst,
        isoformat,
        cfg.into(),
        strict,
    )
}

/// Convert nontrivial defaults outside the ordinary date/default scan frame.
///
/// # Errors
/// Preserves missing-value, capacity, configuration and real conversion errors.
#[inline(never)]
fn prepare_other_default(
    value: &Bound<'_, PyAny>,
    native_date: bool,
    yearfirst: Option<bool>,
    dayfirst: Option<bool>,
    isoformat: bool,
    cfg: ConfigArg<'_, '_>,
    strict: bool,
) -> PyResult<Option<[i32; 3]>> {
    if native_date {
        // Plain native dates already returned in prepare_default.
        crate::interop::reject_nat(value, "parse", "default")?;
        if let Some((fields, _)) = crate::interop::timestamp_parts(value)? {
            return fields[..3]
                .iter()
                .map(|n| {
                    i32::try_from(*n).map_err(|_| {
                        crate::error_context::overflow(
                            "default year exceeds the parser integer range",
                        )
                    })
                })
                .collect::<PyResult<Vec<_>>>()
                .map(|n| Some([n[0], n[1], n[2]]));
        }
        // SAFETY: the checked native date layout owns these fields.
        return Ok(Some(unsafe {
            [
                ffi::PyDateTime_GET_YEAR(value.as_ptr()),
                ffi::PyDateTime_GET_MONTH(value.as_ptr()),
                ffi::PyDateTime_GET_DAY(value.as_ptr()),
            ]
        }));
    }
    if crate::numeric::is_bool(value) {
        return Err(crate::error_context::type_error(
            "default must be a complete date, not a boolean value",
        ));
    }
    if value.is_instance_of::<pyo3::types::PyFloat>() {
        // Numeric defaults keep the established microsecond date role; data
        // epochs may now preserve finer precision without changing this role.
        let fields = objects::wide_microsecond_fields(objects::seconds_to_wide_us(
            value.extract::<f64>()?,
        )?)?;
        let year = i32::try_from(fields[0]).map_err(|_| {
            crate::error_context::overflow("default year exceeds the parser integer range")
        })?;
        return Ok(Some([year, fields[1] as i32, fields[2] as i32]));
    }
    if let Ok(input) = value.cast::<PyString>() {
        let options = ParseOptions {
            yearfirst,
            dayfirst,
            ignoretz: true,
            isoformat,
            cfg,
        };
        let [year, month, day, ..] = if strict {
            complete(
                &read_fields::<Nano<Strict>>(input, None, options)?.fields,
                None,
            )?
        } else {
            complete(
                &read_fields::<Nano<Lenient>>(input, None, options)?.fields,
                None,
            )?
        };
        if !(1..=12).contains(&month) || day < 1 {
            return Err(crate::error_context::value_error(
                "parsed date is outside the supported calendar range",
            ));
        }
        return Ok(Some([year, month, day]));
    }
    if unsafe { ffi::PyLong_Check(value.as_ptr()) != 0 } {
        let nanos = value
            .extract::<i128>()?
            .checked_mul(crate::epoch::Unit::Second.nanos())
            .ok_or_else(|| crate::error_context::overflow("numeric epoch is too large"))?;
        let ordinal = nanos.div_euclid(86_400_000_000_000) + 719_163;
        return crate::calendar::from_ordinal(i64::try_from(ordinal).map_err(|_| {
            crate::error_context::overflow("default day exceeds the calendar range")
        })?)
        .and_then(|date| {
            let [year, month, day] = date;
            let year =
                i32::try_from(year).map_err(|_| "default year exceeds the parser integer range")?;
            Ok(Some([year, month as i32, day as i32]))
        })
        .map_err(crate::error_context::overflow);
    }
    if let Some(parsed) = crate::epoch::read_numpy(value)? {
        let fields = objects::wide_microsecond_fields(parsed.nanos.div_euclid(1000))?;
        let year = i32::try_from(fields[0]).map_err(|_| {
            crate::error_context::overflow("default year exceeds the parser integer range")
        })?;
        return Ok(Some([year, fields[1] as i32, fields[2] as i32]));
    }
    Err(crate::error_context::type_error(
        "default must independently provide a complete date: use date, datetime, a complete date string, epoch seconds or numpy.datetime64",
    ))
}

/// Register the public parser functions and initialize immutable defaults.
pub(crate) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    let py = module.py();
    // SAFETY: import initializes the per-interpreter datetime C API while the
    // GIL is held. All subsequent date reads and constructors require it.
    unsafe {
        ffi::PyDateTime_IMPORT();
    }
    let keywords = PyTuple::new(
        py,
        [
            "year",
            "month",
            "day",
            "hour",
            "minute",
            "second",
            "microsecond",
            "tzinfo",
            "fold",
        ],
    )?;
    let _ = DATETIME_KEYWORDS.set(py, keywords.unbind());
    config::configure(module)?;
    numbers::configure(module)?;
    formatted::configure(module)?;
    prepared::configure(module)?;
    module.add_function(wrap_pyfunction!(parse_str, module)?)?;
    module
        .getattr("parse_str")
        .map_err(crate::error_context::external)?
        .setattr("__module__", "rstimes.parser")?;
    module.add_function(wrap_pyfunction!(parse, module)?)?;
    module.add_function(wrap_pyfunction!(_pydt_diff_input, module)?)?;
    module
        .getattr("parse")
        .map_err(crate::error_context::external)?
        .setattr("__module__", "rstimes.parser")?;
    Ok(())
}

#[cfg(test)]
mod internal_rules_tests {
    use super::fields::Rule;

    #[test]
    fn library_module_can_read_defaults_without_python_objects() {
        for (rule, text, value) in [
            (Rule::Jump, "at", 1),
            (Rule::Pertain, "of", 1),
            (Rule::Utc, "UTC", 1),
            (Rule::Tz, "unregistered", -100_000),
            (Rule::Month, "October", 10),
            (Rule::Weekday, "Monday", 0),
            (Rule::Hms, "h", 0),
            (Rule::HmsContains, "h", 1),
            (Rule::Ampm, "pm", 1),
            (Rule::Month, "février", 2),
            (Rule::Month, "unknown", -1),
        ] {
            let token: Vec<u32> = text.chars().map(u32::from).collect();
            assert_eq!(
                rstimes_core::parser::rules::default_lookup(rule, &token),
                value
            );
        }
    }
}
