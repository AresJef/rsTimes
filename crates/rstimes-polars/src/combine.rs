//! Native date/clock pieces, exact positional shape, and one final composition.
use super::finish::{Failure, Kind, Rows, fields_nanos};
use super::zones::Policies;
use crate::batch_shape::{Column, length};
use crate::epoch::Unit;
use crate::parser::config::NativeRules;
use crate::parser::fields::{Lenient, Nano, Precision};
use crate::parser::native;
use crate::parser::text::UnicodeVersion;
use crate::temporal_zone::{Zone, ZoneData};
use polars::prelude::*;
use serde::{Deserialize, Serialize};
/// Coordinate and index into the accompanying timezone table.
#[derive(Clone, Copy)]
pub struct Piece {
    /// Epoch or wall nanoseconds.
    pub value: i128,
    /// Index into the source-zone table.
    pub zone: usize,
}

const NS_DAY: i128 = 86_400_000_000_000;
#[derive(Clone)]
/// Source timezone attached to a date or clock coordinate.
pub enum SourceZone {
    /// Coordinates have no timezone.
    Naive,
    /// Coordinates carry a fixed offset in microseconds.
    Offset(i64),
    /// Coordinates carry named timezone rules.
    Region(Zone),
}
#[derive(Serialize, Deserialize)]
/// Serializable source timezone in a prepared clock operand.
pub enum WireZone {
    /// Coordinates have no timezone.
    Naive,
    /// Coordinates carry a fixed offset in microseconds.
    Offset(i64),
    /// Coordinates carry named timezone rules.
    Region(ZoneData),
}
impl SourceZone {
    /// Prepare an owned wire representation of this zone.
    pub fn snapshot(&self) -> WireZone {
        match self {
            Self::Naive => WireZone::Naive,
            Self::Offset(value) => WireZone::Offset(*value),
            Self::Region(zone) => WireZone::Region(zone.snapshot()),
        }
    }
}
/// Prepared date or clock coordinates with positional shape and zone metadata.
pub struct Parts {
    /// Prepared coordinates or operands in positional order.
    pub values: Column<Option<Piece>>,
    null_len: Option<usize>,
    /// Source timezone table referenced by coordinates.
    pub zones: Vec<SourceZone>,
    /// Whether the date is resolved lazily from the local day.
    pub today: bool,
    /// Declared source zone index, including for empty typed inputs.
    pub declared: Option<usize>,
    /// Whether a valid clock contains a nanosecond remainder.
    pub nano: bool,
}
impl Parts {
    /// Create the prepared value from its native inputs.
    pub fn new(
        scalar: bool,
        values: Vec<Option<Piece>>,
        zones: Vec<SourceZone>,
        declared: Option<usize>,
    ) -> Result<Self, Failure> {
        let nano = values
            .iter()
            .flatten()
            .any(|value| value.value.rem_euclid(1000) != 0);
        let values = if scalar {
            if values.len() != 1 {
                return Err(Failure::new(
                    Kind::Runtime,
                    "a scalar component must contain one value",
                ));
            }
            Column::Scalar(values[0])
        } else {
            Column::Values(values)
        };
        Ok(Self {
            values,
            null_len: None,
            zones,
            today: false,
            declared,
            nano,
        })
    }
}
/// Derive the Polars timezone name without consulting Python.
pub fn source_key(zone: &SourceZone) -> Result<Option<String>, Failure> {
    match zone {
        SourceZone::Naive => Ok(None),
        SourceZone::Region(zone) => Ok(Some(zone.key().to_owned())),
        SourceZone::Offset(offset) => fixed_source_key(*offset).map(Some),
    }
}

fn fixed_source_key(offset: i64) -> Result<String, Failure> {
    rstimes_core::zone::etc_gmt::fixed_offset_to_iana(offset).ok_or_else(|| {
        Failure::new(
            Kind::Value,
            "source fixed offset cannot be represented by Polars; pass explicit tz",
        )
    })
}

fn part_dtype(dtype: &DataType, clock: bool) -> bool {
    matches!(
        dtype,
        DataType::Date | DataType::Datetime(_, _) | DataType::Null | DataType::String
    ) || super::input::is_supported_numeric(dtype)
        || (clock && dtype == &DataType::Time)
}
/// Read date or clock coordinates, source zones and validity from a typed Series.
pub fn native_parts(
    source: &Series,
    clock: bool,
    scalar: bool,
    keep_zone: bool,
    unicode: UnicodeVersion,
) -> Result<Parts, Failure> {
    if !part_dtype(source.dtype(), clock) {
        return Err(Failure::new(
            Kind::Type,
            "unsupported date/clock dtype; Time is only a clock, Boolean/Duration are not dates",
        ));
    }
    let mut zones = vec![SourceZone::Naive];
    let mut declared = None;
    let native_zone = match source.dtype() {
        DataType::Datetime(_, Some(key)) => {
            Some(Zone::named(key.as_str()).map_err(|message| Failure::new(Kind::Value, message))?)
        }
        _ => None,
    };
    if clock
        && keep_zone
        && let Some(zone) = &native_zone
    {
        zones.push(SourceZone::Region(zone.clone()));
        declared = Some(1);
    }
    let source_id = declared.unwrap_or(0);
    if source.dtype() == &DataType::Null {
        if scalar && source.len() != 1 {
            return Err(Failure::new(
                Kind::Value,
                "a scalar component must contain one value",
            ));
        }
        let mut parts = Parts::new(true, vec![None], zones, None)?;
        parts.null_len = (!scalar).then_some(source.len());
        return Ok(parts);
    }
    let mut values = super::finish::reserved(source.len())?;
    let mut add = |ns: Option<i128>, zone: usize| {
        values.push(ns.map(|value| Piece {
            value: if clock {
                value.rem_euclid(NS_DAY)
            } else {
                value.div_euclid(NS_DAY)
            },
            zone: if clock && keep_zone { zone } else { 0 },
        }));
    };
    match source.dtype() {
        DataType::Date => {
            for value in source
                .date()
                .map_err(|error| Failure::new(Kind::Type, error.to_string()))?
                .physical()
                .iter()
            {
                add(value.map(|value| i128::from(value) * NS_DAY), 0);
            }
        }
        DataType::Datetime(unit, _) => {
            let scale = super::input::epoch_unit(*unit).nanos();
            for (row, value) in source
                .datetime()
                .map_err(|error| Failure::new(Kind::Type, error.to_string()))?
                .physical()
                .iter()
                .enumerate()
            {
                let wall = value
                    .map(|value| {
                        let value = i128::from(value) * scale;
                        if let Some(zone) = &native_zone {
                            zone.wall(value)
                                .map_err(|error| Failure::from(error).at(row))
                        } else {
                            Ok(value)
                        }
                    })
                    .transpose()?;
                add(wall, source_id);
            }
        }
        DataType::Time => {
            return Err(Failure::new(
                Kind::Runtime,
                "Time input requires its original physical clock buffer before SDK normalization",
            ));
        }
        DataType::String => {
            let mut rules = NativeRules::library();
            let mut scratch = native::Scratch::new(unicode);
            let mut offsets = std::collections::HashMap::new();
            let mut regions = std::collections::HashMap::new();
            for (row, value) in source
                .str()
                .map_err(|error| Failure::new(Kind::Type, error.to_string()))?
                .iter()
                .enumerate()
            {
                let Some(value) = value.filter(|value| !super::text::missing(value)) else {
                    values.push(None);
                    continue;
                };
                let parsed = native::parse::<Nano<Lenient>>(
                    value,
                    &mut scratch,
                    &mut rules,
                    native::Options {
                        default: clock.then_some([1970, 1, 1]),
                        yearfirst: None,
                        dayfirst: None,
                        isoformat: true,
                    },
                )
                .map_err(|error| super::text::parse_error(error).at(row))?;
                let ns = fields_nanos(
                    parsed.completed.map(i64::from),
                    i64::from(parsed.fields.fraction.tail()),
                )
                .map_err(|error| error.at(row))?;
                let zone = if clock && keep_zone {
                    if let Some(region) = parsed.region {
                        if !region.available {
                            return Err(Failure::new(
                                Kind::Value,
                                "registered source region is unavailable",
                            )
                            .at(row));
                        }
                        if let Some(offset) = region.fixed_offset_us {
                            *offsets.entry(offset).or_insert_with(|| {
                                zones.push(SourceZone::Offset(offset));
                                zones.len() - 1
                            })
                        } else if let Some(&index) = regions.get(region.key.as_str()) {
                            index
                        } else {
                            let zone = Zone::named(&region.key)
                                .map_err(|message| Failure::new(Kind::Value, message).at(row))?;
                            zones.push(SourceZone::Region(zone));
                            let index = zones.len() - 1;
                            regions.insert(region.key.clone(), index);
                            index
                        }
                    } else if parsed.fields.is_tzoffset_set() {
                        let offset = parsed.fields.timezone_microseconds();
                        *offsets.entry(offset).or_insert_with(|| {
                            zones.push(SourceZone::Offset(offset));
                            zones.len() - 1
                        })
                    } else {
                        0
                    }
                } else {
                    0
                };
                values.push(Some(Piece {
                    value: if clock {
                        ns.rem_euclid(NS_DAY)
                    } else {
                        ns.div_euclid(NS_DAY)
                    },
                    zone,
                }));
            }
        }
        dtype if dtype.is_integer() => {
            let cast = source
                .strict_cast(&DataType::Int128)
                .map_err(|error| Failure::new(Kind::Capacity, error.to_string()))?;
            for (row, value) in cast
                .i128()
                .map_err(|error| Failure::new(Kind::Type, error.to_string()))?
                .iter()
                .enumerate()
            {
                add(
                    value
                        .map(|value| {
                            value.checked_mul(1_000_000_000).ok_or_else(|| {
                                Failure::new(Kind::Capacity, "numeric seconds exceed native range")
                                    .at(row)
                            })
                        })
                        .transpose()?,
                    0,
                );
            }
        }
        dtype if super::input::is_supported_float(dtype) => {
            let cast = source
                .strict_cast(&DataType::Float64)
                .map_err(|error| Failure::new(Kind::Type, error.to_string()))?;
            for (row, value) in cast
                .f64()
                .map_err(|error| Failure::new(Kind::Type, error.to_string()))?
                .iter()
                .enumerate()
            {
                let ns = value
                    .map(|value| {
                        super::factory::float_seconds(value).map_err(|_| {
                            Failure::new(Kind::Capacity, "numeric seconds exceed native range")
                                .at(row)
                        })
                    })
                    .transpose()?
                    .flatten();
                add(ns, 0);
            }
        }
        _ => {
            return Err(Failure::new(
                Kind::Runtime,
                "validated date/clock dtype was lost",
            ));
        }
    }
    Parts::new(scalar, values, zones, declared)
}
/// Read exact nanosecond clock values and validity from the physical time companion.
pub fn time_parts(source: &Series, scalar: bool) -> Result<Parts, Failure> {
    let values = source
        .i64()
        .map_err(|error| Failure::new(Kind::Type, error.to_string()))?;
    let mut output = super::finish::reserved(values.len())?;
    for (row, value) in values.iter().enumerate() {
        if value.is_some_and(|value| !(0..NS_DAY).contains(&i128::from(value))) {
            return Err(
                Failure::new(Kind::Value, "a native Time clock must be within one day").at(row),
            );
        }
        output.push(value.map(|value| Piece {
            value: i128::from(value),
            zone: 0,
        }));
    }
    Parts::new(scalar, output, vec![SourceZone::Naive], None)
}
fn source_id(rows: &mut Rows, zone: &SourceZone) -> Result<usize, Failure> {
    match zone {
        SourceZone::Naive => Ok(0),
        SourceZone::Offset(value) => rows.offset(*value),
        SourceZone::Region(zone) => rows.zone(zone.clone()),
    }
}
#[expect(
    clippy::too_many_arguments,
    reason = "Independent date/clock roles and lazy local day before one final output"
)]
/// Evaluate the operation on native inputs and assemble its typed result.
pub fn calculate(
    date_input: impl std::borrow::Borrow<Parts>,
    time_input: impl std::borrow::Borrow<Parts>,
    size: Option<usize>,
    name: PlSmallStr,
    requested: Option<Unit>,
    target: Option<&Zone>,
    policy: &Policies,
    mut local_day: impl FnMut() -> Result<i128, Failure>,
) -> Result<Series, Failure> {
    let date = date_input.borrow();
    let time = time_input.borrow();
    let len = length(
        [
            date.null_len.or(date.values.len()),
            time.null_len.or(time.values.len()),
        ],
        size,
    )
    .map_err(|message| Failure::new(Kind::Value, message))?;
    policy.check_len(len)?;
    let mut rows = Rows::new(if time.nano {
        Unit::Nanosecond
    } else {
        Unit::Microsecond
    });
    let ids = if target.is_some() {
        vec![0; time.zones.len()]
    } else {
        time.zones
            .iter()
            .map(|zone| source_id(&mut rows, zone))
            .collect::<Result<Vec<_>, _>>()?
    };
    if let Some(zone) = time.declared {
        rows.inherit_zone(
            *ids.get(zone)
                .ok_or_else(|| Failure::new(Kind::Runtime, "invalid declared clock zone"))?,
        );
    }
    if date.null_len.is_some() || time.null_len.is_some() {
        let inherited = if let Some(index) = time.declared
            && target.is_none()
        {
            source_key(&time.zones[index])?
        } else {
            None
        };
        let unit = requested.unwrap_or(if time.nano {
            Unit::Nanosecond
        } else {
            Unit::Microsecond
        });
        drop((date_input, time_input));
        return super::finish::null_dates(
            name,
            len,
            unit,
            target.map(Zone::key).or(inherited.as_deref()),
        );
    }
    let mut today = None;
    let repeat =
        matches!(date.values, Column::Scalar(_)) && matches!(time.values, Column::Scalar(_));
    let iterations = if repeat && len != 0 { 1 } else { len };
    rows.reserve(iterations)?;
    for row in 0..iterations {
        let (Some(day), Some(clock)) = (date.values.get(row), time.values.get(row)) else {
            rows.missing();
            continue;
        };
        let day = if date.today {
            if let Some(day) = today {
                day
            } else {
                let day = local_day()?;
                today = Some(day);
                day
            }
        } else {
            day.value
        };
        let ns = day
            .checked_mul(NS_DAY)
            .and_then(|value| value.checked_add(clock.value))
            .ok_or_else(|| {
                Failure::new(Kind::Capacity, "combined date exceeds native range").at(row)
            })?;
        let zone = *ids
            .get(clock.zone)
            .ok_or_else(|| Failure::new(Kind::Runtime, "clock source zone was lost").at(row))?;
        rows.push(
            ns,
            zone,
            false,
            if clock.value.rem_euclid(1000) != 0 {
                Unit::Nanosecond
            } else {
                Unit::Microsecond
            },
        );
    }
    if repeat && len != 0 {
        rows.repeat(len)?;
    }
    drop((date_input, time_input));
    rows.finish(name, requested, target, policy, false)
}
/// Static clock precision is distinct from the public ms/us/ns output unit.
#[derive(Clone, Copy, Deserialize, Serialize)]
enum ClockPrecision {
    #[serde(rename = "us")]
    Microsecond,
    #[serde(rename = "ns")]
    Nanosecond,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
/// Owned clock companion metadata shared by the host and plugin.
pub struct Prepared {
    zones: Vec<WireZone>,
    unit: ClockPrecision,
    scalar: bool,
    declared: Option<usize>,
}
impl Prepared {
    /// Snapshot the static precision and the shape of owned clock operands.
    pub fn new(zones: Vec<WireZone>, nano: bool, scalar: bool, declared: Option<usize>) -> Self {
        let unit = if nano {
            ClockPrecision::Nanosecond
        } else {
            ClockPrecision::Microsecond
        };
        Self {
            zones,
            unit,
            scalar,
            declared,
        }
    }
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
/// Plugin options deserialized from the SDK kwargs.
pub struct Options {
    version: u8,
    unit: Option<String>,
    target: Option<ZoneData>,
    policy: Policies,
    date_scalar: bool,
    clock_scalar: bool,
    mask_scalar: bool,
    prepared: Option<Prepared>,
}
fn chosen(
    unit: Option<&str>,
    clock: &DataType,
    prepared: Option<&Prepared>,
) -> Result<Unit, Failure> {
    if let Some(unit) = unit {
        return match unit {
            "ms" => Ok(Unit::Millisecond),
            "us" => Ok(Unit::Microsecond),
            "ns" => Ok(Unit::Nanosecond),
            _ => Err(Failure::new(Kind::Value, "unit must be ms/us/ns")),
        };
    }
    if let Some(prepared) = prepared {
        return Ok(match prepared.unit {
            ClockPrecision::Nanosecond => Unit::Nanosecond,
            ClockPrecision::Microsecond => Unit::Microsecond,
        });
    }
    match clock {
        DataType::Datetime(TimeUnit::Milliseconds | TimeUnit::Microseconds, _)
        | DataType::Date
        | DataType::Null => Ok(Unit::Microsecond),
        dtype if dtype.is_integer() => Ok(Unit::Microsecond),
        _ => Err(Failure::new(
            Kind::Value,
            "a Time/Datetime(ns)/String/floating clock Expr requires an explicit unit to determine output precision",
        )),
    }
}
fn declared_key(prepared: Prepared) -> Result<Option<String>, Failure> {
    let zones = prepared.zones;
    let Some(index) = prepared.declared else {
        return Ok(None);
    };
    match zones.get(index) {
        Some(WireZone::Naive) => Ok(None),
        Some(WireZone::Region(zone)) => Ok(Some(zone.key.clone())),
        Some(WireZone::Offset(offset)) => fixed_source_key(*offset).map(Some),
        None => Err(Failure::new(
            Kind::Runtime,
            "invalid prepared clock metadata",
        )),
    }
}
/// Infer the output field from input fields and validated plugin arguments.
pub fn output_field(fields: &[Field], kwargs: Options) -> PolarsResult<Field> {
    let count = 3;
    crate::wire::plan_ensure!(
        "combine",
        kwargs.version == crate::wire::VERSION
            && (fields.len() == count || fields.len() == count + 1),
        "invalid prepared inputs"
    );
    crate::wire::plan_ensure!(
        "combine",
        part_dtype(fields[0].dtype(), false),
        "unsupported date dtype"
    );
    if kwargs.prepared.is_none() {
        crate::wire::plan_ensure!(
            "combine",
            part_dtype(fields[1].dtype(), true),
            "unsupported clock dtype"
        );
    }
    if let Some(mask) = fields.get(count) {
        crate::wire::plan_ensure!(
            "combine",
            mask.dtype() == &DataType::Boolean,
            "ambiguous Expr requires Boolean"
        );
    }
    let unit = chosen(
        kwargs.unit.as_deref(),
        fields[1].dtype(),
        kwargs.prepared.as_ref(),
    )
    .map_err(|error| error.polars("Pldt.combine"))?;
    let zone = if let Some(zone) = kwargs.target {
        Some(zone.key)
    } else if let Some(prepared) = kwargs.prepared {
        declared_key(prepared).map_err(|error| error.polars("Pldt.combine"))?
    } else {
        match fields[1].dtype() {
            DataType::Datetime(_, zone) => zone.as_ref().map(|zone| zone.to_string()),
            _ => None,
        }
    };
    Ok(Field::new(
        fields[0].name().clone(),
        DataType::Datetime(
            super::input::resolution(unit),
            TimeZone::opt_try_new(zone)
                .map_err(|error| crate::wire::plan_error("combine", error))?,
        ),
    ))
}
fn prepared_parts(source: &Series, indices: &Series, prepared: Prepared) -> Result<Parts, Failure> {
    if source.len() != indices.len() {
        return Err(Failure::new(
            Kind::Value,
            "prepared clock and zone lengths differ",
        ));
    }
    let zones = prepared.zones;
    let zones = zones
        .into_iter()
        .map(|zone| match zone {
            WireZone::Naive => Ok(SourceZone::Naive),
            WireZone::Offset(value) => Ok(SourceZone::Offset(value)),
            WireZone::Region(zone) => Zone::from_data(zone)
                .map(SourceZone::Region)
                .map_err(|message| Failure::new(Kind::Value, message)),
        })
        .collect::<Result<Vec<_>, _>>()?;
    let source = source
        .i64()
        .map_err(|error| Failure::new(Kind::Type, error.to_string()))?;
    let indices = indices
        .u32()
        .map_err(|error| Failure::new(Kind::Type, error.to_string()))?;
    let mut values = super::finish::reserved(source.len())?;
    for (row, (value, zone)) in source.iter().zip(indices.iter()).enumerate() {
        values.push(match (value, zone) {
            (Some(value), Some(zone)) => {
                if !(0..NS_DAY).contains(&i128::from(value)) || zone as usize >= zones.len() {
                    return Err(Failure::new(
                        Kind::Runtime,
                        "prepared clock value/zone is invalid",
                    )
                    .at(row));
                }
                Some(Piece {
                    value: i128::from(value),
                    zone: zone as usize,
                })
            }
            (None, None) => None,
            _ => {
                return Err(
                    Failure::new(Kind::Runtime, "prepared clock validity is inconsistent").at(row),
                );
            }
        });
    }
    Parts::new(prepared.scalar, values, zones, prepared.declared)
}
/// Evaluate the combine expression on native Series.
pub fn pldt_combine(
    inputs: &[Series],
    kwargs: Options,
    unicode: UnicodeVersion,
) -> PolarsResult<Series> {
    let count = 3;
    crate::wire::plan_ensure!(
        "combine",
        kwargs.version == crate::wire::VERSION
            && (inputs.len() == count || inputs.len() == count + 1),
        "invalid native inputs"
    );
    let unit = chosen(
        kwargs.unit.as_deref(),
        inputs[1].dtype(),
        kwargs.prepared.as_ref(),
    )
    .map_err(|error| error.polars("Pldt.combine"))?;
    let target = kwargs
        .target
        .map(Zone::from_data)
        .transpose()
        .map_err(|message| crate::wire::plan_error("combine", message))?;
    let policy = if let Some(mask) = inputs.get(count) {
        kwargs
            .policy
            .with_expression_mask(mask, kwargs.mask_scalar)
            .map_err(|error| crate::wire::plan_error("combine", error))?
    } else {
        kwargs.policy
    };
    let date = native_parts(&inputs[0], false, kwargs.date_scalar, false, unicode)
        .map_err(|error| error.polars("Pldt.combine"))?;
    let clock = if let Some(prepared) = kwargs.prepared {
        prepared_parts(&inputs[1], &inputs[2], prepared)
    } else if inputs[1].dtype() == &DataType::Time {
        time_parts(&inputs[2], kwargs.clock_scalar)
    } else {
        native_parts(
            &inputs[1],
            true,
            kwargs.clock_scalar,
            target.is_none(),
            unicode,
        )
    }
    .map_err(|error| error.polars("Pldt.combine"))?;
    if target.is_none() && inputs[1].dtype() == &DataType::String && clock.zones.len() > 1 {
        return Err(crate::wire::plan_error(
            "combine",
            "String clock Expr containing a source timezone requires an explicit tz",
        ));
    }
    let size = (kwargs.date_scalar && kwargs.clock_scalar).then_some(1);
    calculate(
        date,
        clock,
        size,
        inputs[0].name().clone(),
        Some(unit),
        target.as_ref(),
        &policy,
        || {
            Err(Failure::new(
                Kind::Runtime,
                "Expr date is explicit and cannot query today",
            ))
        },
    )
    .map_err(|error| error.polars("Pldt.combine"))
}
#[cfg(test)]
mod tests {
    use super::*;

    fn prepared_options(unit: serde_json::Value, output: Option<&str>) -> serde_json::Value {
        serde_json::json!({
            "version": 1, "unit": output, "target": null,
            "policy": Policies::strict(),
            "date_scalar": false, "clock_scalar": true, "mask_scalar": false,
            "prepared": {
                "zones": [WireZone::Naive],
                "unit": unit, "scalar": true, "declared": null
            }
        })
    }

    #[test]
    fn static_clock_precision_is_closed_before_any_output_unit_choice() {
        for output in [None, Some("ms"), Some("us"), Some("ns")] {
            for bad in [
                serde_json::json!("unknown"),
                serde_json::json!(""),
                serde_json::json!("ms"),
                serde_json::json!(0),
                serde_json::Value::Null,
            ] {
                assert!(serde_json::from_value::<Options>(prepared_options(bad, output)).is_err());
            }
            let mut missing = prepared_options(serde_json::json!("us"), output);
            missing["prepared"].as_object_mut().unwrap().remove("unit");
            assert!(serde_json::from_value::<Options>(missing).is_err());
        }
    }

    #[test]
    fn schema_precision_and_public_ms_output_remain_distinct() {
        let fields = [
            Field::new("date".into(), DataType::Date),
            Field::new("clock".into(), DataType::Int64),
            Field::new("zone".into(), DataType::UInt32),
        ];
        for precision in ["us", "ns"] {
            for output in [None, Some("ms"), Some("us"), Some("ns")] {
                let encoded = prepared_options(serde_json::json!(precision), output);
                let field = output_field(&fields, serde_json::from_value(encoded.clone()).unwrap())
                    .unwrap();
                let independent: Options = serde_json::from_value(encoded).unwrap();
                let actual = chosen(
                    independent.unit.as_deref(),
                    &DataType::Int64,
                    independent.prepared.as_ref(),
                )
                .unwrap_or_else(|error| panic!("{}", error.message));
                let (unit, expected) = match output.unwrap_or(precision) {
                    "ms" => (TimeUnit::Milliseconds, Unit::Millisecond),
                    "us" => (TimeUnit::Microseconds, Unit::Microsecond),
                    _ => (TimeUnit::Nanoseconds, Unit::Nanosecond),
                };
                assert_eq!(field.dtype(), &DataType::Datetime(unit, None));
                assert_eq!(actual, expected);
            }
        }
    }

    #[test]
    fn invalid_native_time_is_rejected_before_missing_dates_can_hide_it() {
        let source = Int64Chunked::from_vec("clock".into(), vec![-1]).into_series();
        let error = match time_parts(&source, false) {
            Ok(_) => panic!("invalid clock was accepted"),
            Err(error) => error,
        };
        assert!(matches!(error.kind, Kind::Value));
        assert_eq!(error.row, Some(0));
    }
    #[test]
    fn empty_and_missing_clocks_do_not_request_a_local_day() {
        let mut date = Parts::new(
            true,
            vec![Some(Piece { value: 0, zone: 0 })],
            vec![SourceZone::Naive],
            None,
        )
        .unwrap_or_else(|error| panic!("{}", error.message));
        date.today = true;
        let clock = Parts::new(false, vec![None, None], vec![SourceZone::Naive], None)
            .unwrap_or_else(|error| panic!("{}", error.message));
        let policy = Policies::strict();
        let result = calculate(
            &date,
            &clock,
            None,
            "time".into(),
            None,
            None,
            &policy,
            || panic!("missing clock queried today"),
        );
        assert_eq!(
            result
                .unwrap_or_else(|error| panic!("{}", error.message))
                .null_count(),
            2
        );
        let clock = Parts::new(false, Vec::new(), vec![SourceZone::Naive], None)
            .unwrap_or_else(|error| panic!("{}", error.message));
        assert_eq!(
            calculate(
                &date,
                &clock,
                None,
                "time".into(),
                None,
                None,
                &policy,
                || panic!("empty clock queried today")
            )
            .unwrap_or_else(|error| panic!("{}", error.message))
            .len(),
            0
        );
    }
}
