//! Prepared static frequency plans and native range generation.
use super::common::{Rows, finish, pack_error, pack_tick};
use crate::epoch::{Parsed, Unit, Zone};
use crate::error_context::range_generate_error;
use crate::range_calendar::{Business, Frequency, Kind, Plan};
use crate::range_generate::Inclusive;
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyDelta, PyDict, PyTzInfo};

type RangeOutput<'py> = (Bound<'py, PyBytes>, &'static str, Py<PyAny>, usize, usize);

fn integer(props: &Bound<'_, PyDict>, key: &str, default: i64) -> PyResult<i64> {
    props.get_item(key)?.map_or(Ok(default), |v| v.extract())
}
fn boolean(props: &Bound<'_, PyDict>, key: &str, default: bool) -> PyResult<bool> {
    props
        .get_item(key)?
        .map_or(Ok(default), |v| crate::numeric::boolean(&v))
}
fn duration(props: &Bound<'_, PyDict>) -> PyResult<i128> {
    let Some(value) = props.get_item("duration")? else {
        return Ok(0);
    };
    if let Some(ns) = crate::interop::duration_nanoseconds(&value)? {
        return Ok(ns);
    }
    let delta = value
        .cast::<PyDelta>()
        .map_err(|_| crate::error_context::type_error("frequency offset must be a timedelta"))?;
    Ok(crate::numeric_epoch::timedelta_nanoseconds(delta))
}

#[pyfunction]
fn _pddt_frequency(kind: &str, n: i64, props: &Bound<'_, PyDict>) -> PyResult<Plan> {
    if n == 0 {
        return Err(crate::error_context::value_error(
            "frequency must not be zero",
        ));
    }
    let mut mask = [true, true, true, true, true, false, false];
    if let Some(value) = props.get_item("mask")? {
        let bytes = value.extract::<&[u8]>()?;
        if bytes.len() != 7 || bytes.iter().any(|v| *v > 1) || !bytes.contains(&1) {
            return Err(crate::error_context::value_error(
                "business weekmask requires seven booleans and at least one working day",
            ));
        }
        for (out, value) in mask.iter_mut().zip(bytes) {
            *out = *value != 0;
        }
    }
    let mut holidays = Vec::new();
    if let Some(value) = props.get_item("holidays")? {
        let bytes = value.extract::<&[u8]>()?;
        if bytes.len() % 8 != 0 {
            return Err(crate::error_context::runtime("invalid holiday snapshot"));
        }
        for bytes in bytes.as_chunks::<8>().0.iter() {
            let raw: [u8; 8] = *bytes;
            let value = i64::from_ne_bytes(raw);
            if value != i64::MIN && mask[Business::weekday(i128::from(value))] {
                holidays.push(value);
            }
        }
        holidays.sort_unstable();
        holidays.dedup();
    }
    let offset = duration(props)?;
    let weekday = props
        .get_item("weekday")?
        .filter(|v| !v.is_none())
        .map_or(Ok(-1), |v| v.extract::<i64>())?;
    let kind = match kind {
        "fixed" => Kind::Fixed(
            props
                .get_item("tick")?
                .ok_or_else(|| crate::error_context::runtime("fixed frequency lacks its tick"))?
                .extract::<i128>()?,
        ),
        "duration" => Kind::Fixed(offset),
        "days" => Kind::Days,
        "week" => {
            let weekday = if props.get_item("weekday")?.is_none_or(|v| v.is_none()) {
                None
            } else {
                Some(weekday)
            };
            if weekday.is_some_and(|v| !(0..=6).contains(&v)) {
                return Err(crate::error_context::value_error(
                    "frequency weekday must be in 0..6",
                ));
            }
            Kind::Week(weekday)
        }
        "business" => Kind::Business { custom: false },
        "custom_business" => Kind::Business { custom: true },
        "boundary" => {
            let stride = integer(props, "stride", 1)?;
            let anchor = integer(props, "anchor", 1)?;
            if ![1, 3, 12].contains(&stride) || !(1..=12).contains(&anchor) {
                return Err(crate::error_context::value_error(
                    "invalid frequency month anchor",
                ));
            }
            Kind::Boundary {
                stride,
                anchor,
                start: boolean(props, "start", false)?,
                business: boolean(props, "business", false)?,
            }
        }
        "custom_business_month" => Kind::CustomBusinessMonth {
            start: boolean(props, "start", false)?,
        },
        "semi" => {
            let day = integer(props, "day", 15)?;
            let start = boolean(props, "start", false)?;
            crate::range_calendar::validate_semi_month(start, day)
                .map_err(crate::range_frequency::frequency_error)?;
            Kind::Semi { start, day }
        }
        "wom" => {
            let week = integer(props, "week", 0)?;
            if !(0..=6).contains(&weekday) || !(0..=3).contains(&week) {
                return Err(crate::error_context::value_error(
                    "invalid weekday-of-month frequency",
                ));
            }
            Kind::WeekOfMonth {
                weekday,
                week,
                last: boolean(props, "last", false)?,
            }
        }
        _ => {
            return Err(crate::error_context::runtime(
                "unknown native frequency plan",
            ));
        }
    };
    if matches!(kind, Kind::Fixed(0)) {
        return Err(crate::error_context::value_error(
            "frequency must not be zero",
        ));
    }
    Ok(Plan {
        metadata_scale: 0,
        precision: props
            .get_item("precision")?
            .map(|v| crate::epoch::parse_unit(v.extract::<&str>()?))
            .transpose()?
            .unwrap_or(Unit::Second),
        frequency: Frequency {
            kind,
            n,
            normalize: boolean(props, "normalize", false)?,
            offset,
            business: Business { mask, holidays },
        },
    })
}

fn append(rows: &mut Rows, py: Python<'_>, value: i128, unit: Unit, instant: bool) -> PyResult<()> {
    if rows.values.len() == rows.values.capacity() {
        rows.reserve(rows.values.capacity().max(16))?;
    }
    rows.push(
        py,
        Parsed {
            nanos: value,
            unit,
            zone: Zone::Naive,
        },
        instant,
    )
}

/// Write an exact positive one-endpoint range after proving its full lattice.
fn pack_linear_naive_range<'py>(
    py: Python<'py>,
    input: &crate::range_generate::Input<'_>,
    length: usize,
) -> PyResult<Option<RangeOutput<'py>>> {
    let (Some(first), None, Some(frequency)) = (input.start, input.end, input.frequency) else {
        return Ok(None);
    };
    if !matches!(input.inclusive, Inclusive::Both) || length < 2 {
        return Ok(None);
    }
    let nanos = match frequency.kind {
        Kind::Fixed(step) if step > 0 && step % input.unit.nanos() == 0 => step,
        Kind::Days if frequency.n == 1 => super::common::NS_DAY,
        _ => return Ok(None),
    };
    let Some((first, last)) = frequency.roll(first, 1).ok().and_then(|first| {
        let offset = i64::try_from(length - 1).ok()?;
        let last = frequency.apply(first, offset).ok()?;
        Some((
            pack_tick(first, input.unit, true).ok()?,
            pack_tick(last, input.unit, true).ok()?,
        ))
    }) else {
        // An invalid endpoint stays with generate, which owns the original
        // error ordering and location of the first unrepresentable row.
        return Ok(None);
    };
    // Every intermediate tick lies between the two representable endpoints.
    // A positive step can span more than i64::MAX ticks across zero.
    let Ok(step) = u64::try_from(nanos / input.unit.nanos()) else {
        return Ok(None);
    };
    let bytes = PyBytes::new_with(py, length * 8, |bytes| {
        let Some((final_slot, preceding)) = bytes.as_chunks_mut::<8>().0.split_last_mut() else {
            return Err(crate::error_context::runtime("missing linear range output"));
        };
        let mut tick = first;
        for slot in preceding {
            *slot = tick.to_ne_bytes();
            tick = tick.wrapping_add_unsigned(step);
        }
        *final_slot = last.to_ne_bytes();
        Ok(())
    })?;
    Ok(Some((bytes, input.unit.name(), py.None(), 0, 0)))
}

fn pack_naive_range<'py>(
    py: Python<'py>,
    input: crate::range_generate::Input<'_>,
    length: usize,
) -> PyResult<RangeOutput<'py>> {
    // Keep the range's original capacity check before running the generator.
    Rows::check_capacity(length)?;
    if let Some(output) = pack_linear_naive_range(py, &input, length)? {
        return Ok(output);
    }
    let unit = input.unit;
    let mut trim = crate::range_generate::Trim { left: 0, right: 0 };
    let data = PyBytes::new_with(py, length * 8, |bytes| {
        let mut slots = bytes.as_chunks_mut::<8>().0.iter_mut();
        let mut failure = None;
        trim = crate::range_generate::generate::<GenerateError>(input, |value, _| {
            let slot = slots.next().ok_or_else(|| {
                crate::error_context::runtime("fixed range exceeded its requested length")
            })?;
            match pack_tick(value, unit, true) {
                Ok(tick) => *slot = tick.to_ne_bytes(),
                Err(error) => {
                    // A generation failure still takes priority over a bad output tick.
                    failure.get_or_insert((length - slots.len() - 1, error));
                }
            }
            Ok(())
        })
        .map_err(|error| error.0)?;
        if slots.len() != 0 {
            return Err(crate::error_context::runtime(
                "fixed range did not reach its requested length",
            ));
        }
        if let Some((row, error)) = failure {
            return Err(pack_error(py, error, "Pddt.date_range", row));
        }
        Ok(())
    })?;
    Ok((data, unit.name(), py.None(), trim.left, trim.right))
}

fn endpoint_utc(
    py: Python<'_>,
    ns: i128,
    zone: &Zone,
    policy: &super::zones::Policies,
    unit: Unit,
) -> PyResult<i128> {
    let Zone::Object(value) = zone else {
        return Ok(ns);
    };
    let mut pending = if policy.infers() {
        vec![None]
    } else {
        Vec::new()
    };
    let result = super::zones::localize(ns, value.bind(py), policy, unit, 0, 0, &mut pending)?;
    let mut values = [result];
    if !pending.is_empty() {
        super::zones::infer(&mut values, &pending)?;
    }
    values[0].ok_or_else(|| {
        crate::error_context::value_error(
            "a range endpoint cannot become NaT; choose a usable localization policy",
        )
    })
}

fn validate_endpoint_unit(ns: i128, unit: Unit) -> PyResult<()> {
    if ns.rem_euclid(unit.nanos()) != 0 {
        return Err(crate::error_context::value_error(
            "endpoint cannot be preserved at the requested unit; choose a finer unit",
        ));
    }
    let tick = ns.div_euclid(unit.nanos());
    if tick <= i128::from(i64::MIN) || tick > i128::from(i64::MAX) {
        return Err(crate::error_context::overflow(
            "endpoint is outside the requested unit; choose a coarser unit",
        ));
    }
    Ok(())
}

#[pyfunction]
#[expect(
    clippy::too_many_arguments,
    reason = "One prepared range boundary over shared scalar decoding"
)]
#[pyo3(signature=(start,end,periods,plan,policy,unit=None,target=None,inclusive="both",normalize=false,default=None,yearfirst=None,dayfirst=None,isoformat=true,strict=false,cfg=None))]
fn _pddt_range<'py>(
    py: Python<'py>,
    start: Option<&Bound<'py, PyAny>>,
    end: Option<&Bound<'py, PyAny>>,
    periods: Option<usize>,
    plan: Option<PyRef<'_, Plan>>,
    policy: PyRef<'_, super::zones::Policies>,
    unit: Option<&str>,
    target: Option<&Bound<'py, PyAny>>,
    inclusive: &str,
    normalize: bool,
    default: Option<&Bound<'py, PyAny>>,
    yearfirst: Option<bool>,
    dayfirst: Option<bool>,
    isoformat: bool,
    strict: bool,
    cfg: Option<&Bound<'py, PyAny>>,
) -> PyResult<RangeOutput<'py>> {
    let calendar = plan
        .as_ref()
        .is_some_and(|p| !matches!(p.frequency.kind, Kind::Fixed(_)));
    let minimum_unit = plan.as_ref().map_or(Unit::Second, |p| p.required_unit());
    let inputs = prepare_endpoints(
        py,
        start,
        end,
        &policy,
        unit,
        target,
        normalize,
        default,
        yearfirst,
        dayfirst,
        isoformat,
        strict,
        cfg,
        calendar,
        minimum_unit,
    )?;
    let target = (!inputs.zone.bind(py).is_none()).then(|| inputs.zone.bind(py));
    _pddt_range_sequence(
        py,
        inputs.coordinates[0],
        inputs.coordinates[1],
        periods,
        plan,
        policy,
        Some(inputs.unit.name()),
        target,
        inclusive,
        inputs.known[0],
        inputs.known[1],
    )
}

#[pyclass(frozen, name = "_PddtRangeEndpoints")]
struct Endpoints {
    coordinates: [Option<i128>; 2],
    known: [Option<i128>; 2],
    unit: Unit,
    zone: Py<PyAny>,
}
impl Endpoints {
    fn carrier_unit(&self) -> PyResult<Unit> {
        for unit in [
            Unit::Second,
            Unit::Millisecond,
            Unit::Microsecond,
            Unit::Nanosecond,
        ] {
            if unit < self.unit {
                continue;
            }
            if self.coordinates.iter().flatten().all(|ns| {
                ns.rem_euclid(unit.nanos()) == 0
                    && i64::try_from(ns.div_euclid(unit.nanos()))
                        .is_ok_and(|value| value != i64::MIN)
            }) {
                return Ok(unit);
            }
        }
        Err(crate::error_context::overflow(
            "local range endpoints exceed the supported intermediate date container",
        ))
    }
}
#[pymethods]
impl Endpoints {
    fn carrier(&self) -> PyResult<(Option<i64>, Option<i64>, &'static str)> {
        let unit = self.carrier_unit()?;
        // carrier_unit proved these same immutable coordinates exact, within
        // i64 and distinct from NaT. No callback or new value intervenes.
        let tick = |ns: i128| ns.div_euclid(unit.nanos()) as i64;
        Ok((
            self.coordinates[0].map(tick),
            self.coordinates[1].map(tick),
            unit.name(),
        ))
    }
    #[getter]
    fn unit(&self) -> &'static str {
        self.unit.name()
    }
    #[getter]
    fn zone(&self, py: Python<'_>) -> Py<PyAny> {
        self.zone.clone_ref(py)
    }
}

#[expect(
    clippy::too_many_arguments,
    reason = "Shared endpoint decoding for native and explicitly delegated rules"
)]
fn prepare_endpoints<'py>(
    py: Python<'py>,
    start: Option<&Bound<'py, PyAny>>,
    end: Option<&Bound<'py, PyAny>>,
    policy: &super::zones::Policies,
    unit: Option<&str>,
    target: Option<&Bound<'py, PyAny>>,
    normalize: bool,
    default: Option<&Bound<'py, PyAny>>,
    yearfirst: Option<bool>,
    dayfirst: Option<bool>,
    isoformat: bool,
    strict: bool,
    cfg: Option<&Bound<'py, PyAny>>,
    calendar: bool,
    minimum_unit: Unit,
) -> PyResult<Endpoints> {
    let requested = unit.map(crate::epoch::parse_unit).transpose()?;
    let options = crate::epoch::Options {
        default,
        yearfirst,
        dayfirst,
        ignoretz: false,
        isoformat,
        strict,
        iso_only: false,
        cfg,
        input_unit: requested.unwrap_or(Unit::Nanosecond),
    };
    let mut reader = super::prepare::Reader::new(options, Unit::Second);
    let mut rows = Rows::new(Unit::Second);
    for (value, name) in [(start, "start"), (end, "end")] {
        if let Some(value) = value {
            let parsed = reader
                .read(value, "Pddt.date_range")
                .map_err(|e| crate::error_context::argument(py, e, "Pddt.date_range", name, value))?
                .ok_or_else(|| {
                    crate::error_context::argument(
                        py,
                        crate::error_context::value_error(
                            "range endpoint must not be NaT or another missing value",
                        ),
                        "Pddt.date_range",
                        name,
                        value,
                    )
                })?;
            rows.push(py, parsed.0, parsed.1)?;
        } else {
            rows.missing();
        }
    }
    let selected = if let Some(target) = target {
        Zone::Object(target.clone().unbind())
    } else {
        let mut selected = 0;
        for source in &rows.sources {
            if source.zone == 0 {
                continue;
            }
            if selected != 0 && selected != source.zone {
                return Err(crate::error_context::value_error(
                    "range endpoints have different timezones; pass an explicit target tz",
                ));
            }
            selected = source.zone;
        }
        match &rows.zones[selected] {
            Zone::Naive => Zone::Naive,
            Zone::Offset(v) => Zone::Offset(*v),
            Zone::Object(v) => Zone::Object(v.clone_ref(py)),
        }
    };
    let selected_object = super::common::zone_object(py, &selected)?;
    let selected_fixed = super::common::fixed_offset(py, &selected)?;
    let selected_unit = requested.unwrap_or(reader.unit.max(minimum_unit));
    let mut coordinates = [None, None];
    let mut known = [None, None];
    for (i, (input, name)) in [(start, "start"), (end, "end")].into_iter().enumerate() {
        let Some(input) = input else {
            continue;
        };
        let Some(ns) = rows.values[i] else {
            continue;
        };
        let source = &rows.sources[i];
        let source_zone = &rows.zones[source.zone];
        let same = super::common::same_zone(py, source_zone, &selected)?;
        let endpoint_policy = policy.endpoint(i == 1);
        let fresh_local = !source.instant && (source.zone == 0 || same);
        let mut utc = None;
        let mut wall = if fresh_local {
            ns
        } else {
            let value = if source.instant {
                ns
            } else if let Some(offset) = super::common::fixed_offset(py, source_zone)? {
                ns.checked_sub(i128::from(offset) * 1000)
                    .ok_or_else(|| crate::error_context::overflow("range source offset overflow"))?
            } else {
                endpoint_utc(py, ns, source_zone, &endpoint_policy, selected_unit)?
            };
            utc = Some(value);
            if let Some(offset) = selected_fixed {
                value
                    .checked_add(i128::from(offset) * 1000)
                    .ok_or_else(|| crate::error_context::overflow("range target offset overflow"))?
            } else {
                super::zones::utc_wall(value, selected_object.bind(py), None)?
            }
        };
        if normalize {
            wall = wall.div_euclid(super::common::NS_DAY) * super::common::NS_DAY;
            utc = None;
        }
        let coordinate = if calendar {
            wall
        } else if let Some(utc) = utc {
            utc
        } else if let Some(offset) = selected_fixed {
            wall.checked_sub(i128::from(offset) * 1000)
                .ok_or_else(|| crate::error_context::overflow("range offset overflow"))?
        } else {
            endpoint_utc(py, wall, &selected, &endpoint_policy, selected_unit)?
        };
        if let Some(unit) = requested {
            // Validate every supplied endpoint, even if rolling, inclusive or
            // an empty range omits it. Calendar generation retains wall fields;
            // unit precision belongs to the stored instant after localization.
            let stored = if calendar {
                if let Some(utc) = utc {
                    utc
                } else if let Some(offset) = selected_fixed {
                    wall.checked_sub(i128::from(offset) * 1000)
                        .ok_or_else(|| crate::error_context::overflow("range offset overflow"))?
                } else {
                    let value = endpoint_utc(py, wall, &selected, &endpoint_policy, unit)?;
                    utc = Some(value);
                    value
                }
            } else {
                coordinate
            };
            validate_endpoint_unit(stored, unit).map_err(|error| {
                crate::error_context::argument(py, error, "Pddt.date_range", name, input)
            })?;
        }
        coordinates[i] = Some(coordinate);
        if calendar {
            known[i] = utc;
        }
    }
    Ok(Endpoints {
        coordinates,
        known,
        unit: selected_unit,
        zone: selected_object,
    })
}

#[pyfunction]
#[expect(
    clippy::too_many_arguments,
    reason = "Prepared endpoint coordinates, frequency and final array policy"
)]
#[pyo3(signature=(start,end,periods,plan,policy,unit=None,target=None,inclusive="both",known_start=None,known_end=None))]
fn _pddt_range_sequence<'py>(
    py: Python<'py>,
    start: Option<i128>,
    end: Option<i128>,
    periods: Option<usize>,
    plan: Option<PyRef<'_, Plan>>,
    policy: PyRef<'_, super::zones::Policies>,
    unit: Option<&str>,
    target: Option<&Bound<'py, PyAny>>,
    inclusive: &str,
    known_start: Option<i128>,
    known_end: Option<i128>,
) -> PyResult<RangeOutput<'py>> {
    let inclusive = Inclusive::parse(inclusive).map_err(crate::error_context::value_error)?;
    crate::range_generate::arity(
        start.is_some(),
        end.is_some(),
        periods.is_some(),
        plan.is_some(),
    )
    .map_err(range_generate_error)?;
    let finest = if start
        .into_iter()
        .chain(end)
        .any(|v| v.rem_euclid(1000) != 0)
        || plan
            .as_ref()
            .is_some_and(|p| matches!(p.frequency.kind,Kind::Fixed(v)if v.rem_euclid(1000)!=0))
    {
        Unit::Nanosecond
    } else {
        Unit::Microsecond
    };
    let unit = unit
        .map(crate::epoch::parse_unit)
        .transpose()?
        .unwrap_or(finest);
    let input = crate::range_generate::Input {
        start,
        end,
        periods,
        frequency: plan.as_ref().map(|plan| &plan.frequency),
        unit,
        inclusive,
        known_start,
        known_end,
    };
    // A plain fixed step with exactly one endpoint emits exactly length rows.
    // Localized dates, masks and calendar-driven lengths still need Rows.
    if let Some(length) = periods
        && target.is_none()
        && known_start.is_none()
        && known_end.is_none()
        && policy.is_scalar()
        && input.frequency.is_some_and(|frequency| {
            !frequency.normalize
                && frequency.offset == 0
                && matches!(frequency.kind, Kind::Fixed(_) | Kind::Days)
        })
    {
        return pack_naive_range(py, input, length);
    }
    if input.frequency.is_none()
        && policy.is_scalar()
        && match target {
            None => true,
            Some(zone) => zone.as_ptr() == PyTzInfo::utc(py)?.as_ptr(),
        }
        && let Some(range) = crate::range_generate::physical_range(&input, i64::MIN + 1)
    {
        Rows::check_capacity(range.len)?;
        let data = PyBytes::new_with(py, range.len * 8, |bytes| {
            for (slot, tick) in bytes.as_chunks_mut::<8>().0.iter_mut().zip(range.ticks()) {
                *slot = tick.to_ne_bytes();
            }
            Ok(())
        })?;
        let zone = target.map_or_else(|| py.None(), |zone| zone.clone().unbind());
        return Ok((data, unit.name(), zone, range.trim.left, range.trim.right));
    }
    let mut rows = Rows::new(unit);
    if let Some(length) = periods {
        rows.reserve(length)?;
    }
    let trim = crate::range_generate::generate::<GenerateError>(input, |value, instant| {
        append(&mut rows, py, value, unit, instant)?;
        Ok(())
    })
    .map_err(|error| error.0)?;
    let (data, unit, zone) = finish(py, rows, Some(unit), target, "Pddt.date_range", &policy)?;
    Ok((data, unit, zone, trim.left, trim.right))
}

#[pyfunction]
#[expect(
    clippy::too_many_arguments,
    reason = "Prepared public range parameters, without another text parser"
)]
#[pyo3(signature=(start,end,policy,unit=None,target=None,normalize=false,default=None,yearfirst=None,dayfirst=None,isoformat=true,strict=false,cfg=None))]
fn _pddt_range_endpoints<'py>(
    py: Python<'py>,
    start: Option<&Bound<'py, PyAny>>,
    end: Option<&Bound<'py, PyAny>>,
    policy: PyRef<'_, super::zones::Policies>,
    unit: Option<&str>,
    target: Option<&Bound<'py, PyAny>>,
    normalize: bool,
    default: Option<&Bound<'py, PyAny>>,
    yearfirst: Option<bool>,
    dayfirst: Option<bool>,
    isoformat: bool,
    strict: bool,
    cfg: Option<&Bound<'py, PyAny>>,
) -> PyResult<Endpoints> {
    prepare_endpoints(
        py,
        start,
        end,
        &policy,
        unit,
        target,
        normalize,
        default,
        yearfirst,
        dayfirst,
        isoformat,
        strict,
        cfg,
        true,
        Unit::Second,
    )
}

#[pyfunction]
#[pyo3(signature=(inputs,data,source,policy,inclusive,unit=None,infer=false))]
#[expect(
    clippy::too_many_arguments,
    reason = "Final external buffer boundary separates working precision and requested output"
)]
fn _pddt_range_external<'py>(
    py: Python<'py>,
    inputs: PyRef<'_, Endpoints>,
    data: super::buffer::InputBytes<'py>,
    source: &str,
    policy: PyRef<'_, super::zones::Policies>,
    inclusive: &str,
    unit: Option<&str>,
    infer: bool,
) -> PyResult<RangeOutput<'py>> {
    let data = data.as_slice()?;
    let inclusive = Inclusive::parse(inclusive).map_err(crate::error_context::value_error)?;
    if !data.len().is_multiple_of(8) {
        return Err(crate::error_context::runtime(
            "invalid generated date buffer",
        ));
    }
    let source = crate::epoch::parse_unit(source)?;
    let count = data.len() / 8;
    let mut selected = unit
        .map(crate::epoch::parse_unit)
        .transpose()?
        .unwrap_or(source);
    let mut rows = Rows::new(selected);
    rows.reserve(count)?;
    let mut first = None;
    let mut last = None;
    for (i, bytes) in data.as_chunks::<8>().0.iter().enumerate() {
        let raw: [u8; 8] = *bytes;
        let value = i64::from_ne_bytes(raw);
        if value == i64::MIN {
            rows.missing();
            continue;
        }
        let ns = i128::from(value) * source.nanos();
        if infer && ns.rem_euclid(selected.nanos()) != 0 {
            selected = if ns.rem_euclid(1000) == 0 {
                Unit::Microsecond
            } else {
                Unit::Nanosecond
            };
        }
        if i == 0 {
            first = Some(ns);
        }
        if i + 1 == count {
            last = Some(ns);
        }
        let known = if i == 0 && Some(ns) == inputs.coordinates[0] {
            inputs.known[0]
        } else if i + 1 == count && Some(ns) == inputs.coordinates[1] {
            inputs.known[1]
        } else {
            None
        };
        append(&mut rows, py, known.unwrap_or(ns), source, known.is_some())?;
    }
    let (trim_left, trim_right) = crate::range_generate::trim_external_bounds(
        inputs.coordinates,
        first,
        last,
        count,
        inclusive,
    );
    let target = (!inputs.zone.bind(py).is_none()).then(|| inputs.zone.bind(py));
    let (data, unit, zone) = finish(py, rows, Some(selected), target, "Pddt.date_range", &policy)?;
    Ok((data, unit, zone, trim_left, trim_right))
}

pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(_pddt_frequency, module)?)?;
    module.add_function(wrap_pyfunction!(_pddt_range, module)?)?;
    module.add_function(wrap_pyfunction!(_pddt_range_endpoints, module)?)?;
    module.add_function(wrap_pyfunction!(_pddt_range_external, module)?)?;
    module.add_function(wrap_pyfunction!(_pddt_range_sequence, module)?)
}

// Keep native generation failures distinct from host localization failures
// until the same Python boundary that previously accepted both.
struct GenerateError(PyErr);

impl From<PyErr> for GenerateError {
    fn from(error: PyErr) -> Self {
        Self(error)
    }
}

impl From<crate::range_generate::Error> for GenerateError {
    fn from(error: crate::range_generate::Error) -> Self {
        Self(range_generate_error(error))
    }
}
