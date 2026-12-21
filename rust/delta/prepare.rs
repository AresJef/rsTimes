//! One-time public/source numeric preparation for the exact Delta value.

use super::fixed;
use super::value::{AbsoluteField, AbsoluteFields, DeltaValue, ValueError};
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyDict, PyFloat, PyInt, PyString, PyTuple};

pub(crate) const NAMES: [&str; 21] = [
    "years",
    "quarters",
    "months",
    "weeks",
    "days",
    "hours",
    "minutes",
    "seconds",
    "milliseconds",
    "microseconds",
    "year",
    "month",
    "day",
    "weekday",
    "hour",
    "minute",
    "second",
    "millisecond",
    "microsecond",
    "nanoseconds",
    "nanosecond",
];

static KEYWORD_NAMES: PyOnceLock<[Py<PyString>; 21]> = PyOnceLock::new();

/// Prepare module-owned keyword identities once, retaining full text fallback.
pub(crate) fn configure_names(py: Python<'_>) {
    let _ = keyword_names(py);
}

fn keyword_names(py: Python<'_>) -> &[Py<PyString>; 21] {
    KEYWORD_NAMES.get_or_init(py, || NAMES.map(|name| PyString::intern(py, name).unbind()))
}

#[derive(Clone, Copy)]
enum ParamRole {
    Calendar(i128),
    Fixed(u64),
    Absolute(AbsoluteField, i64),
    Millisecond,
}

impl ParamRole {
    fn relative(self) -> bool {
        matches!(self, Self::Calendar(_) | Self::Fixed(_))
    }
}

const ROLES: [ParamRole; 21] = {
    use AbsoluteField::*;
    use ParamRole::*;
    [
        Calendar(12),
        Calendar(3),
        Calendar(1),
        Fixed(604_800_000_000_000),
        Fixed(86_400_000_000_000),
        Fixed(3_600_000_000_000),
        Fixed(60_000_000_000),
        Fixed(1_000_000_000),
        Fixed(1_000_000),
        Fixed(1000),
        Absolute(Year, 9999),
        Absolute(Month, 12),
        Absolute(Day, 31),
        Absolute(Weekday, 6),
        Absolute(Hour, 23),
        Absolute(Minute, 59),
        Absolute(Second, 59),
        Millisecond,
        Absolute(Microsecond, 999_999),
        Fixed(1),
        Absolute(Nanosecond, 999),
    ]
};

fn keyword_index(key: &Bound<'_, PyAny>) -> PyResult<usize> {
    if let Some(index) = keyword_names(key.py())
        .iter()
        .position(|name| name.as_ptr() == key.as_ptr())
    {
        return Ok(index);
    }
    let text = key.cast::<PyString>()?.to_str()?;
    NAMES.iter().position(|name| *name == text).ok_or_else(|| {
        crate::error_context::type_error(format!(
            "Delta() got an unexpected keyword argument {}",
            crate::error_context::native_text_preview(text, char::from(39)),
        ))
    })
}

/// Carry whole nanoseconds alongside the core sum across dateutil's field reader.
#[derive(Default)]
pub(crate) struct FixedInputs {
    integer_ns: i128,
    fractions: fixed::FixedFractions,
}

pub(crate) use FixedInputs as FixedFractions;

impl FixedInputs {
    fn is_empty(&self) -> bool {
        self.integer_ns == 0 && matches!(self.fractions, fixed::FixedFractions::Empty)
    }

    fn finish(self, base: i128) -> Result<i128, ValueError> {
        self.fractions.finish(base + self.integer_ns)
    }
}

/// Convert a native preparation error at the Python entry boundary.
pub(crate) fn python_error(error: ValueError) -> PyErr {
    match error {
        ValueError::Overflow => {
            crate::error_context::overflow("integer overflow in Delta normalization")
        }
        ValueError::NotANumber => {
            crate::error_context::value_error("Delta duration must be finite; NaN is not accepted")
        }
        ValueError::AbsoluteRange(field) => crate::error_context::value_error(format!(
            "Delta absolute field {field:?} is outside its legal range"
        )),
        ValueError::NonCanonical => {
            crate::error_context::value_error("Delta state must contain canonical fields")
        }
    }
}

/// Read relative input once. Source adapters retain their meaningful bool role;
/// the public constructor rejects bool before calling this helper.
#[inline]
fn floating_input(number: f64, coefficient: u64, fraction: &mut FixedFractions) -> PyResult<i64> {
    fraction
        .fractions
        .add_float(number, coefficient, &mut fraction.integer_ns)
        .map_err(python_error)?;
    // The entire scaled value is already accounted for, including its whole part.
    Ok(0)
}

/// Qualify foreign numeric types before the shared primitive float reader.
pub(crate) fn relative_input(
    value: &Bound<'_, PyAny>,
    index: usize,
    fraction: &mut FixedFractions,
) -> PyResult<i64> {
    if value.is_instance_of::<PyInt>() {
        return crate::numeric::converted_integer(value);
    }
    if let ParamRole::Fixed(coefficient) = ROLES[index]
        && let Some(number) = crate::numeric::try_float_value(value)?
    {
        return floating_input(number, coefficient, fraction);
    }
    crate::numeric::index_integer(value)
}

fn absolute_input(value: &Bound<'_, PyAny>, index: usize) -> PyResult<i64> {
    if value.is_none() {
        return Ok(-1);
    }
    // Qualify the public role before conversion. A genuine index callback still
    // runs once and keeps its original exception; unsupported inputs get the
    // established field-specific explanation rather than a generic cast error.
    if !crate::py_ffi::has_index(value) {
        return Err(crate::error_context::type_error(format!(
            "{} must be an integer or None",
            NAMES[index]
        )));
    }
    absolute_number(crate::numeric::index_integer(value)?, index)
}

/// Validate the same absolute role after an already qualified integer read.
fn absolute_number(number: i64, index: usize) -> PyResult<i64> {
    let (field, maximum) = match ROLES[index] {
        ParamRole::Absolute(field, maximum) => (field, maximum),
        ParamRole::Millisecond => (AbsoluteField::Microsecond, 999),
        _ => unreachable!("absolute role"),
    };
    if matches!(
        field,
        AbsoluteField::Year | AbsoluteField::Month | AbsoluteField::Day
    ) {
        if number <= 0 {
            return Err(crate::error_context::value_error(format!(
                "{} must be a positive integer or None",
                NAMES[index]
            )));
        }
        Ok(number.min(maximum))
    } else if !(0..=maximum).contains(&number) {
        Err(crate::error_context::value_error(format!(
            "{} must be from 0 through {maximum}, inclusive, or None",
            NAMES[index]
        )))
    } else {
        Ok(number)
    }
}

fn single_integer(index: usize, number: i64) -> PyResult<DeltaValue> {
    let mut value = DeltaValue::ZERO;
    match ROLES[index] {
        ParamRole::Calendar(scale) => {
            let months = i128::from(number) * scale;
            value.years = months.div_euclid(12) as i64;
            value.set_months(months.rem_euclid(12) as u8);
        }
        ParamRole::Fixed(scale) => {
            return DeltaValue::from_totals(
                0,
                i128::from(number) * i128::from(scale),
                AbsoluteFields::EMPTY,
            )
            .map_err(python_error);
        }
        role => {
            let number = absolute_number(number, index)?;
            let (field, number) = match role {
                ParamRole::Millisecond => (AbsoluteField::Microsecond, number * 1000),
                ParamRole::Absolute(field, _) => (field, number),
                _ => unreachable!("absolute role"),
            };
            value
                .set_absolute_field(field, Some(number))
                .map_err(python_error)?;
        }
    }
    Ok(value)
}

/// Complete a single proven primitive value without executing any user hook.
fn single_primitive(value: &Bound<'_, PyAny>, index: usize) -> Option<PyResult<DeltaValue>> {
    if value.is_exact_instance_of::<PyInt>() {
        return Some(
            crate::numeric::converted_integer(value)
                .and_then(|number| single_integer(index, number)),
        );
    }
    if let Ok(float) = value.cast::<PyFloat>()
        && let ParamRole::Fixed(scale) = ROLES[index]
    {
        return Some((|| {
            let mut fraction = FixedFractions::default();
            floating_input(float.value(), scale, &mut fraction)?;
            let ns = fraction.finish(0).map_err(python_error)?;
            DeltaValue::from_totals(0, ns, AbsoluteFields::EMPTY).map_err(python_error)
        })());
    }
    if !ROLES[index].relative() && value.is_none() {
        return Some(Ok(DeltaValue::ZERO));
    }
    None
}

/// Finish a single captured argument without rebinding a full parameter table.
/// The primitive path remains first; actual protocols still run exactly once
/// while the caller owns this value, with the same field-specific completion.
fn single_input(value: &Bound<'_, PyAny>, index: usize) -> PyResult<DeltaValue> {
    if let Some(result) = single_primitive(value, index) {
        return result;
    }
    if crate::numeric::is_bool(value) {
        return Err(crate::error_context::type_error(
            "boolean values are not accepted as numeric fields",
        ));
    }
    let mut fraction = FixedFractions::default();
    let number = if ROLES[index].relative() {
        relative_input(value, index, &mut fraction)?
    } else {
        absolute_input(value, index)?
    };
    if !ROLES[index].relative() && number == -1 {
        return Ok(DeltaValue::ZERO);
    }
    if fraction.is_empty() {
        return single_integer(index, number);
    }
    let mut components = Components::default();
    components.add(index, number).map_err(python_error)?;
    components.finish(fraction).map_err(python_error)
}

/// Accumulate each already-read role directly. Eight signed64 fixed inputs and
/// their bounded unit factors fit i128; final group bounds remain in DeltaValue.
/// The paired fractional-second aliases need only their two native option values.
#[derive(Default)]
struct Components {
    months: i128,
    fixed_ns: i128,
    absolute: AbsoluteFields,
    millisecond: Option<i64>,
    microsecond: Option<i64>,
}

impl Components {
    #[inline]
    fn add(&mut self, index: usize, number: i64) -> Result<(), ValueError> {
        match ROLES[index] {
            ParamRole::Calendar(scale) => self.months += i128::from(number) * scale,
            ParamRole::Fixed(scale) => self.fixed_ns += i128::from(number) * i128::from(scale),
            ParamRole::Millisecond => self.millisecond = (number != -1).then_some(number),
            ParamRole::Absolute(AbsoluteField::Microsecond, _) => {
                self.microsecond = (number != -1).then_some(number)
            }
            ParamRole::Absolute(field, _) => {
                if number != -1 {
                    self.absolute.set(field, Some(number))?;
                }
            }
        }
        Ok(())
    }

    #[inline]
    fn finish(mut self, fraction: FixedFractions) -> Result<DeltaValue, ValueError> {
        let microsecond = self.millisecond.map_or(self.microsecond, |ms| {
            Some(ms * 1000 + self.microsecond.map_or(0, |us| us % 1000))
        });
        if let Some(microsecond) = microsecond {
            self.absolute
                .set(AbsoluteField::Microsecond, Some(microsecond))?;
        }
        if self.months == 0 && self.fixed_ns == 0 && fraction.is_empty() {
            // The lanes are validated above; no relative quantity remains to
            // normalize. Explicit zero absolute clock selections stay present.
            return Ok(DeltaValue::ZERO.with_absolute(self.absolute));
        }
        DeltaValue::from_totals(self.months, fraction.finish(self.fixed_ns)?, self.absolute)
    }
}

impl super::Delta {
    pub(crate) fn construct_tuple_dict<'py>(
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Self> {
        // NEWOBJ passes the private payload as the sole positional argument.
        // Borrow it from the immutable tuple before creating owned iterators.
        if kwargs.is_none()
            && args.len() == 1
            && let Some(item) = args.iter_borrowed().next()
            && let Some(value) = crate::state::construction_value(&item)?
        {
            return Ok(value);
        }
        Self::construct_tuple_dict_frame(args, kwargs)
    }

    // Keep the full binding frame off the successful NEWOBJ path.
    #[inline(never)]
    fn construct_tuple_dict_frame<'py>(
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Self> {
        Self::construct_frame(
            args.py(),
            args.len(),
            args.iter(),
            kwargs.into_iter().flat_map(|dict| dict.iter()),
        )
    }

    /// Both CPython entry points supply owned handles lazily. Bind the complete
    /// frame before any numeric callback, even on a free-threaded interpreter.
    #[inline]
    pub(crate) fn construct_frame<'py>(
        py: Python<'py>,
        count: usize,
        mut positional: impl Iterator<Item = Bound<'py, PyAny>>,
        mut keywords: impl Iterator<Item = (Bound<'py, PyAny>, Bound<'py, PyAny>)>,
    ) -> PyResult<Self> {
        let context = |error| {
            crate::error_context::argument(
                py,
                error,
                "Delta",
                "arguments",
                &py.None().into_bound(py),
            )
        };
        if count > 19 {
            return Err(context(crate::error_context::type_error(format!(
                "Delta() takes at most 19 positional arguments ({count} given)"
            ))));
        }
        let first = keywords.next();
        if first.is_none() && count <= 1 {
            let Some(item) = positional.next() else {
                return Ok(Self::from_value(DeltaValue::ZERO));
            };
            if let Some(value) = crate::state::construction_value(&item)? {
                return Ok(value);
            }
            return single(&item, 0).map(Self::from_value).map_err(context);
        }
        let second = keywords.next();
        if count == 0
            && second.is_none()
            && let Some((key, item)) = &first
        {
            let index = keyword_index(key).map_err(context)?;
            return single(item, index).map(Self::from_value).map_err(context);
        }
        bind(positional, first.into_iter().chain(second).chain(keywords))
            .map(Self::from_value)
            .map_err(context)
    }
}

fn single(value: &Bound<'_, PyAny>, index: usize) -> PyResult<DeltaValue> {
    single_input(value, index).map_err(|error| {
        crate::error_context::argument(value.py(), error, "Delta", NAMES[index], value)
    })
}

fn bind<'py>(
    positional: impl Iterator<Item = Bound<'py, PyAny>>,
    keywords: impl Iterator<Item = (Bound<'py, PyAny>, Bound<'py, PyAny>)>,
) -> PyResult<DeltaValue> {
    let mut values: [Option<Bound<'_, PyAny>>; 21] = std::array::from_fn(|_| None);
    for (index, value) in positional.enumerate() {
        values[index] = Some(value);
    }
    for (key, value) in keywords {
        let index = keyword_index(&key)?;
        if values[index].is_some() {
            return Err(crate::error_context::type_error(format!(
                "Delta() got multiple values for keyword argument '{}'",
                NAMES[index]
            )));
        }
        values[index] = Some(value);
    }
    let mut components = Components::default();
    let mut fraction = FixedFractions::default();
    for (index, value) in values.iter().enumerate() {
        let Some(value) = value else {
            continue;
        };
        let mut read = || {
            if crate::numeric::is_bool(value) {
                return Err(crate::error_context::type_error(
                    "boolean values are not accepted as numeric fields",
                ));
            }
            if ROLES[index].relative() {
                relative_input(value, index, &mut fraction)
            } else {
                absolute_input(value, index)
            }
        };
        let number = read().map_err(|error| {
            crate::error_context::argument(value.py(), error, "Delta", NAMES[index], value)
        })?;
        components.add(index, number).map_err(python_error)?;
    }
    components.finish(fraction).map_err(python_error)
}

/// Fold dateutil's once-read units after resolving its calendar selection rules.
pub(crate) fn normalize_relative_fields(
    [years, months, days, hours, minutes, seconds, micros]: [i64; 7],
    selections: &[Option<i64>; 8],
    fraction: FixedFractions,
) -> PyResult<DeltaValue> {
    let months = i128::from(years) * 12 + i128::from(months);
    let seconds = ((i128::from(days) * 24 + i128::from(hours)) * 60 + i128::from(minutes)) * 60
        + i128::from(seconds);
    let mut absolute = AbsoluteFields::EMPTY;
    for (&field, &number) in AbsoluteField::ALL[..8].iter().zip(selections.iter()) {
        if let Some(value) = number {
            absolute.set(field, Some(value)).map_err(python_error)?;
        }
    }
    let fixed_ns = fraction
        .finish(seconds * 1_000_000_000 + i128::from(micros) * 1000)
        .map_err(python_error)?;
    DeltaValue::from_totals(months, fixed_ns, absolute).map_err(python_error)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::delta::value::NS_PER_DAY;

    fn normalize(fields: [i64; 21], fraction: FixedFractions) -> Result<DeltaValue, ValueError> {
        let mut components = Components::default();
        for (index, number) in fields.into_iter().enumerate() {
            components.add(index, number)?;
        }
        components.finish(fraction)
    }

    fn defaults() -> [i64; 21] {
        let mut fields = [0; 21];
        fields[10..19].fill(-1);
        fields[20] = -1;
        fields
    }

    #[test]
    fn mixed_fraction_shortcuts_keep_exact_sum_and_final_parity() {
        let fractions = [0.5, -0.5, 0.25, -0.125, 0.1, -0.1, f64::from_bits(1)];
        for a in fractions {
            for b in fractions {
                for c in fractions {
                    for base in [-1001, -1, 0, 1, 1001] {
                        let mut prepared = FixedFractions::default();
                        let mut exact = fixed::FixedNsAccumulator::new();
                        for (number, coefficient) in [(a, 1_000_000_000), (b, 1000), (c, 1)] {
                            prepared
                                .fractions
                                .add_float(number, coefficient, &mut prepared.integer_ns)
                                .unwrap();
                            exact.add(number, coefficient).unwrap();
                        }
                        assert_eq!(
                            prepared.finish(base),
                            exact.rounded(base),
                            "{a} {b} {c} base={base}"
                        );
                    }
                }
            }
        }
    }

    #[test]
    fn negative_microsecond_carries_to_previous_day() {
        let mut fields = defaults();
        fields[9] = -1;
        assert_eq!(
            &normalize(fields, FixedFractions::default())
                .unwrap()
                .core17()[2..8],
            &[-1, 23, 59, 59, 999_999, 0]
        );
    }

    #[test]
    fn negative_month_carries_to_previous_year() {
        let mut fields = defaults();
        fields[2] = -1;
        assert_eq!(
            &normalize(fields, FixedFractions::default())
                .unwrap()
                .core17()[..2],
            &[-1, 11]
        );
    }

    #[test]
    fn absolute_millisecond_replaces_only_that_part() {
        let mut fields = defaults();
        fields[17] = 2;
        fields[18] = 123_456;
        let value = normalize(fields, FixedFractions::default()).unwrap();
        assert_eq!(value.absolute().get(AbsoluteField::Microsecond), Some(2456));
        assert_eq!(value.absolute().get(AbsoluteField::Nanosecond), None);
    }

    #[test]
    fn wide_intermediate_is_normalized_before_final_range_check() {
        let mut fields = defaults();
        fields[8] = i64::MAX;
        fields[9] = i64::MIN;
        let result = normalize(fields, FixedFractions::default()).unwrap();
        let expected_ns = (i128::from(i64::MAX) * 1000 + i128::from(i64::MIN)) * 1000;
        assert_eq!(i128::from(result.days), expected_ns.div_euclid(NS_PER_DAY));
        assert_eq!(
            i128::from(result.clock_ns()),
            expected_ns.rem_euclid(NS_PER_DAY)
        );
        assert!(
            DeltaValue::from_totals(
                0,
                i128::from(i64::MAX) * 7 * NS_PER_DAY,
                AbsoluteFields::EMPTY
            )
            .is_err()
        );
        assert!(
            DeltaValue::from_totals(i128::from(i64::MAX) * 12 + 12, 0, AbsoluteFields::EMPTY)
                .is_err()
        );
    }
}
