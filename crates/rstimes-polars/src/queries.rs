//! Direct calendar/condition results and typed tables, without date objects.
use super::finish::{Failure, Kind};
use crate::opcodes as op;
use crate::temporal_zone::Zone;
use polars::prelude::*;
use polars_core::utils::arrow::bitmap::BitmapBuilder;
use rstimes_core::batch_shape::Column;
use rstimes_core::zone::local::local_zone_rules;
use serde::Deserialize;
const DAY: i128 = 86_400_000_000_000;

impl From<crate::calendar_query::Error> for Failure {
    fn from(error: crate::calendar_query::Error) -> Self {
        match error {
            crate::calendar_query::Error::Capacity(message) => Self::new(Kind::Capacity, message),
            crate::calendar_query::Error::Internal(message) => Self::new(Kind::Runtime, message),
        }
    }
}
#[derive(Clone, Deserialize)]
#[serde(deny_unknown_fields)]
/// Plugin options deserialized from the SDK kwargs.
pub struct Options {
    /// Accepted version of this plugin payload.
    pub version: u8,
    /// Prepared operation code.
    pub code: u8,
    /// Whether the companion represents a logical scalar.
    pub scalar: bool,
    /// Reference clock in two signed limbs.
    pub reference: Option<(i64, i64)>,
    /// Public entry used in diagnostics.
    pub entry: String,
}
fn target_names(code: u8) -> u8 {
    match code {
        op::QUERY_IS_MONTH => 1,
        op::QUERY_IS_WEEKDAY => 2,
        _ => 0,
    }
}
fn targeted(code: u8) -> bool {
    code == op::QUERY_LEAP_BETWEEN || (op::QUERY_IS_YEAR..=op::QUERY_IS_DAY).contains(&code)
}
fn temporal(dtype: &DataType) -> Result<Option<&TimeZone>, Failure> {
    match dtype {
        DataType::Date => Ok(None),
        DataType::Datetime(_, zone) => Ok(zone.as_ref()),
        _ => Err(Failure::new(
            Kind::Type,
            "requires a Date or Datetime source",
        )),
    }
}
const TIME_NAMES: [&str; 9] = [
    "tm_year", "tm_mon", "tm_mday", "tm_hour", "tm_min", "tm_sec", "tm_wday", "tm_yday", "tm_isdst",
];
const ISO_FIELDS: [(&str, DataType); 3] = [
    ("year", DataType::Int64),
    ("week", DataType::UInt32),
    ("day", DataType::UInt32),
];

fn meta(source: &Field, options: &Options) -> Result<Field, Failure> {
    temporal(source.dtype())?;
    Ok(Field::new(source.name().clone(), query_dtype(options)?))
}

fn query_dtype(options: &Options) -> Result<DataType, Failure> {
    let dtype = match options.code {
        op::QUERY_ISO_YEAR..=op::QUERY_UTC_OFFSET | op::QUERY_YEAR..=op::QUERY_QUARTER => {
            DataType::Int64
        }
        op::QUERY_IS_YEAR..=op::QUERY_IS_LEAP_YEAR => DataType::Boolean,
        op::QUERY_ISO_CALENDAR => DataType::Struct(
            ISO_FIELDS
                .into_iter()
                .map(|(name, dtype)| Field::new(name.into(), dtype))
                .collect(),
        ),
        op::QUERY_TIMEDF | op::QUERY_UTC_TIMEDF => DataType::Struct(
            TIME_NAMES
                .into_iter()
                .enumerate()
                .map(|(i, name)| {
                    Field::new(
                        name.into(),
                        match i {
                            0 => DataType::Int64,
                            7 => DataType::Int16,
                            _ => DataType::Int8,
                        },
                    )
                })
                .collect(),
        ),
        _ => return Err(Failure::new(Kind::Value, "unknown calendar query")),
    };
    validate_version(options)?;
    Ok(dtype)
}

fn validate_version(options: &Options) -> Result<(), Failure> {
    if options.version != crate::wire::VERSION {
        return Err(Failure::new(
            Kind::Value,
            "unsupported query preparation version",
        ));
    }
    Ok(())
}
use super::input::visit_ticks as visit;
use crate::calendar_query::LocalDay;

// Only callers that prove a valid input always yields a valid result may
// select Dense. Keep a nullable builder for missing inputs.
enum NumericOutput<T: PolarsNumericType> {
    Dense(PlSmallStr, Vec<T::Native>),
    Nullable(PrimitiveChunkedBuilder<T>),
}

impl<T: PolarsNumericType> NumericOutput<T> {
    fn new(name: PlSmallStr, len: usize, dense: bool) -> Self {
        if dense {
            Self::Dense(name, Vec::with_capacity(len))
        } else {
            Self::Nullable(PrimitiveChunkedBuilder::new(name, len))
        }
    }

    #[inline]
    fn append_value(&mut self, value: T::Native) {
        match self {
            Self::Dense(_, values) => values.push(value),
            Self::Nullable(builder) => builder.append_value(value),
        }
    }

    fn append_null(&mut self) {
        match self {
            Self::Nullable(builder) => builder.append_null(),
            Self::Dense(name, values) => {
                // Fail safe if a future operation introduces missing results.
                let mut builder = PrimitiveChunkedBuilder::new(name.clone(), values.capacity());
                for &value in values.iter() {
                    builder.append_value(value);
                }
                builder.append_null();
                *self = Self::Nullable(builder);
            }
        }
    }

    fn finish(self) -> ChunkedArray<T> {
        match self {
            Self::Dense(name, values) => ChunkedArray::from_vec(name, values),
            Self::Nullable(builder) => builder.finish(),
        }
    }
}

fn calendar_source(source: &Series, zone: Option<&Zone>) -> (i128, Option<LocalDay>) {
    // visit_ticks projects Date into milliseconds.
    let unit = match source.dtype() {
        DataType::Datetime(unit, _) => super::input::epoch_unit(*unit),
        _ => crate::epoch::Unit::Millisecond,
    };
    let fixed = zone
        .map_or(Some(0), Zone::fixed_seconds)
        .map(|seconds| LocalDay::new(unit, i64::from(seconds) * 1_000_000));
    (unit.nanos(), fixed)
}

fn single<const Q: u8>(
    zone_name: Option<&TimeZone>,
    source: &Series,
    targets: Option<&Column<Option<i64>>>,
    options: &Options,
) -> Result<Series, Failure> {
    let boolean = (op::QUERY_IS_YEAR..op::QUERY_INDEX_YEAR).contains(&Q);
    // Keep both the scalar and the borrowed slice local to the query.
    // A one-element slice still participates in strict positional pairing.
    let (scalar, column) = match targets {
        Some(Column::Scalar(value)) => (*value, None),
        Some(Column::Values(values)) => {
            if values.len() != source.len() {
                return Err(Failure::new(
                    Kind::Value,
                    "query target length must equal source length; a one-element collection is not a scalar",
                ));
            }
            (None, Some(values.as_slice()))
        }
        None => (None, None),
    };
    let clock = Q == op::QUERY_IS_PAST || Q == op::QUERY_IS_FUTURE;
    let reference = if clock && source.null_count() != source.len() {
        let (high, low) = options
            .reference
            .ok_or_else(|| Failure::new(Kind::Runtime, "missing prepared query reference"))?;
        let utc = (i128::from(high) << 64) | i128::from(low as u64);
        Some(if zone_name.is_some() {
            utc
        } else {
            local_zone_rules()
                .map_err(|error| Failure::new(Kind::Value, error))?
                .wall(utc)?
        })
    } else {
        None
    };
    // Every supported native zone offset is an integral number of seconds.
    // Fraction fields therefore need no regional calendar/offset lookup.
    let zone = if clock || crate::calendar_query::is_whole_second_invariant(Q) {
        None
    } else {
        zone_name
            .as_ref()
            .map(|key| Zone::named(key.as_str()))
            .transpose()
            .map_err(|e| Failure::new(Kind::Value, e))?
    };
    if Q == op::QUERY_UTC_OFFSET && zone.is_none() {
        return Ok(Int64Chunked::full_null(source.name().clone(), source.len()).into_series());
    }
    let (quantum, local) = calendar_source(source, zone.as_ref());
    // Naive offsets returned above. All remaining integer queries on a
    // present instant produce a value or abort the entire column.
    let mut integers = NumericOutput::<Int64Type>::new(
        source.name().clone(),
        if boolean { 0 } else { source.len() },
        source.null_count() == 0,
    );
    let mut flags = BitmapBuilder::with_capacity(if boolean { source.len() } else { 0 });
    let mut cached = None;
    // With a fixed target and offset, the predicate is constant throughout
    // each run of equal local dates. Flush the run directly as packed bits.
    if boolean
        && !clock
        && Q != op::QUERY_IS_DST
        && column.is_none()
        && source.null_count() == 0
        && let Some(local) = local
        && matches!(source.dtype(), DataType::Datetime(..))
    {
        let datetime = source
            .datetime()
            .map_err(|e| Failure::new(Kind::Type, e.to_string()))?;
        let mut start = 0;
        let mut previous = None;
        for (row, tick) in datetime
            .physical()
            .data_views()
            .flatten()
            .copied()
            .enumerate()
        {
            let ordinal = local.ordinal(tick);
            if let Some((day, flag)) = previous {
                if day == ordinal {
                    continue;
                }
                flags.extend_constant(row - start, flag);
            }
            let value = crate::calendar_query::date_fact::<Q>(ordinal, scalar, &mut cached)
                .map_err(|error| Failure::from(error).at(row))?;
            previous = Some((ordinal, value != 0));
            start = row;
        }
        if let Some((_, flag)) = previous {
            flags.extend_constant(source.len() - start, flag);
        }
        return Ok(
            BooleanChunked::from_bitmap(source.name().clone(), flags.freeze()).into_series(),
        );
    }
    visit(source, |row, value| {
        let selected = if targeted(Q) {
            column.map_or(scalar, |values| values[row])
        } else {
            None
        };
        let Some(tick) = value else {
            if boolean {
                flags.push(false)
            } else {
                integers.append_null()
            };
            return Ok(());
        };
        let instant = i128::from(tick) * quantum;
        let value = (|| {
            Ok::<Option<i64>, Failure>(if clock {
                let reference = reference
                    .ok_or_else(|| Failure::new(Kind::Runtime, "missing query reference"))?;
                Some(i64::from(if Q == op::QUERY_IS_PAST {
                    instant < reference
                } else {
                    instant > reference
                }))
            } else if Q == op::QUERY_UTC_OFFSET {
                zone.as_ref()
                    .map(|zone| zone.offset_seconds(instant).map(i64::from))
                    .transpose()?
            } else if Q == op::QUERY_IS_DST {
                Some(i64::from(
                    zone.as_ref()
                        .map(|zone| zone.is_dst(instant))
                        .transpose()?
                        .unwrap_or(false),
                ))
            } else if let Some(local) = local {
                Some(local.fact::<Q>(tick, selected, &mut cached)?)
            } else {
                let wall = zone
                    .as_ref()
                    .map_or(Ok(instant), |zone| zone.wall(instant))?;
                Some(
                    crate::calendar_query::fact::<Q>(wall, selected, &mut cached)
                        .map_err(Failure::from)?,
                )
            })
        })()
        .map_err(|e| e.at(row))?;
        if boolean {
            flags.push(value.is_some_and(|v| v != 0));
        } else if let Some(value) = value {
            integers.append_value(value)
        } else {
            integers.append_null()
        };
        Ok(())
    })?;
    Ok(if boolean {
        BooleanChunked::from_bitmap(source.name().clone(), flags.freeze()).into_series()
    } else {
        integers.finish().into_series()
    })
}
struct TableRow {
    day: [i64; 3],
    day_of_year: i16,
    weekday: i8,
    clock: i64,
    daylight: i8,
}

fn visit_table<const ISO: bool>(
    source: &Series,
    zone: Option<&Zone>,
    utc: bool,
    mut append: impl FnMut(Option<TableRow>),
) -> Result<(), Failure> {
    // Consecutive instants often share a local day. Clock and DST still
    // depend on each instant, including within a repeated local hour.
    let (quantum, local) = calendar_source(source, zone);
    let mut cached_day = None;
    visit(source, |row, value| {
        let Some(tick) = value else {
            append(None);
            return Ok(());
        };
        let result = (|| {
            let (ordinal, clock, daylight) = if ISO && let Some(local) = local {
                (local.ordinal(tick), 0, -1)
            } else {
                let instant = i128::from(tick) * quantum;
                let (wall, daylight) = match zone {
                    Some(zone) if ISO => (zone.wall(instant)?, -1),
                    Some(zone) => zone.wall_daylight(instant)?,
                    None => (instant, if utc { 0 } else { -1 }),
                };
                let ordinal = i64::try_from(wall.div_euclid(DAY) + 719_163)
                    .map_err(|_| Failure::new(Kind::Capacity, "calendar day overflow"))?;
                (
                    ordinal,
                    if ISO { 0 } else { wall.rem_euclid(DAY) as i64 },
                    daylight,
                )
            };
            let (day, day_of_year, weekday) = match cached_day {
                Some((previous, facts)) if previous == ordinal => facts,
                _ => {
                    let date = rstimes_core::calendar::from_ordinal(ordinal)
                        .map_err(|e| Failure::new(Kind::Capacity, e))?;
                    let facts = if ISO {
                        (crate::calendar_query::iso_at(date[0], ordinal)?, 0, 0)
                    } else {
                        let first = rstimes_core::calendar::checked_ordinal(date[0], 1, 1)
                            .map_err(|e| Failure::new(Kind::Capacity, e))?;
                        // Ordinal and first are in the same Gregorian year.
                        (
                            date,
                            (ordinal - first + 1) as i16,
                            (ordinal - 1).rem_euclid(7) as i8,
                        )
                    };
                    cached_day = Some((ordinal, facts));
                    facts
                }
            };
            append(Some(TableRow {
                day,
                day_of_year,
                weekday,
                clock,
                daylight: daylight as i8,
            }));
            Ok(())
        })();
        result.map_err(|e: Failure| e.at(row))
    })
}

fn table(source: &Series, options: &Options) -> Result<Series, Failure> {
    let name = temporal(source.dtype())?;
    validate_version(options)?;
    let utc = options.code == op::QUERY_UTC_TIMEDF;
    let zone = if utc {
        None
    } else {
        name.as_ref()
            .map(|key| Zone::named(key.as_str()))
            .transpose()
            .map_err(|e| Failure::new(Kind::Value, e))?
    };
    let len = source.len();
    if options.code == op::QUERY_ISO_CALENDAR {
        let dense = source.null_count() == 0;
        let mut year = NumericOutput::<Int64Type>::new(ISO_FIELDS[0].0.into(), len, dense);
        let [mut week, mut day] =
            [1, 2].map(|i| NumericOutput::<UInt32Type>::new(ISO_FIELDS[i].0.into(), len, dense));
        visit_table::<true>(source, zone.as_ref(), false, |row| {
            if let Some(row) = row {
                // ISO week and weekday are bounded by 53 and 7 respectively.
                year.append_value(row.day[0]);
                week.append_value(row.day[1] as u32);
                day.append_value(row.day[2] as u32);
            } else {
                year.append_null();
                week.append_null();
                day.append_null();
            }
        })?;
        finish_table(
            source,
            [
                year.finish().into_series(),
                week.finish().into_series(),
                day.finish().into_series(),
            ],
        )
    } else {
        let mut year = PrimitiveChunkedBuilder::<Int64Type>::new(TIME_NAMES[0].into(), len);
        let mut narrow = [1, 2, 3, 4, 5, 6]
            .map(|i| PrimitiveChunkedBuilder::<Int8Type>::new(TIME_NAMES[i].into(), len));
        let mut yday = PrimitiveChunkedBuilder::<Int16Type>::new(TIME_NAMES[7].into(), len);
        let mut dst = PrimitiveChunkedBuilder::<Int8Type>::new(TIME_NAMES[8].into(), len);
        visit_table::<false>(source, zone.as_ref(), utc, |row| {
            if let Some(row) = row {
                let seconds = row.clock / 1_000_000_000;
                year.append_value(row.day[0]);
                let values = [
                    row.day[1] as i8,
                    row.day[2] as i8,
                    (seconds / 3_600) as i8,
                    (seconds / 60 % 60) as i8,
                    (seconds % 60) as i8,
                    row.weekday,
                ];
                for (builder, value) in narrow.iter_mut().zip(values) {
                    builder.append_value(value);
                }
                yday.append_value(row.day_of_year);
                dst.append_value(row.daylight);
            } else {
                year.append_null();
                for builder in &mut narrow {
                    builder.append_null();
                }
                yday.append_null();
                dst.append_null();
            }
        })?;
        let [month, mday, hour, minute, second, weekday] =
            narrow.map(|builder| builder.finish().into_series());
        finish_table(
            source,
            [
                year.finish().into_series(),
                month,
                mday,
                hour,
                minute,
                second,
                weekday,
                yday.finish().into_series(),
                dst.finish().into_series(),
            ],
        )
    }
}

fn finish_table<const N: usize>(source: &Series, columns: [Series; N]) -> Result<Series, Failure> {
    let validity = columns[0].chunks()[0].validity().cloned();
    Ok(
        StructChunked::from_series(source.name().clone(), source.len(), columns.iter())
            .map_err(|e| Failure::new(Kind::Runtime, e.to_string()))?
            .with_outer_validity(validity)
            .into_series(),
    )
}
/// Run the prepared operation on native Series without Python objects.
pub fn execute(inputs: &[Series], options: &Options) -> Result<Series, Failure> {
    if inputs.len() != 1 + usize::from(targeted(options.code)) {
        return Err(Failure::new(Kind::Value, "invalid query input count"));
    }
    evaluate(&inputs[0], options, || {
        inputs
            .get(1)
            .map(|value| {
                super::operations::query_values(value, options.scalar, target_names(options.code))
            })
            .transpose()
    })
}

/// Evaluate a checked eager field without converting it back into a Series.
pub fn prepared(
    source: &Series,
    target: Option<&Column<Option<i64>>>,
    options: &Options,
) -> Result<Series, Failure> {
    if targeted(options.code) != target.is_some() {
        return Err(Failure::new(Kind::Value, "invalid query input count"));
    }
    evaluate(source, options, || Ok(target))
}

fn evaluate<T: std::borrow::Borrow<Column<Option<i64>>>>(
    source: &Series,
    options: &Options,
    read: impl FnOnce() -> Result<Option<T>, Failure>,
) -> Result<Series, Failure> {
    if matches!(options.code, op::QUERY_ISO_CALENDAR..=op::QUERY_UTC_TIMEDF) {
        return table(source, options);
    }
    let zone_name = temporal(source.dtype())?;
    query_dtype(options)?;
    let column = read()?;
    let target = column.as_ref().map(std::borrow::Borrow::borrow);
    macro_rules! dispatch {
        ($($id:path),*) => {
            match options.code {
                $($id => single::<{ $id }>(zone_name, source, target, options),)*
                _ => Err(Failure::new(Kind::Value, "unknown query code")),
            }
        };
    }
    dispatch!(
        op::QUERY_ISO_YEAR,
        op::QUERY_ISO_WEEK,
        op::QUERY_ISO_WEEKDAY,
        op::QUERY_DAYS_IN_YEAR,
        op::QUERY_DAYS_BEFORE_YEAR,
        op::QUERY_DAYS_IN_QUARTER,
        op::QUERY_DAYS_BEFORE_QUARTER,
        op::QUERY_DAY_OF_QUARTER,
        op::QUERY_DAYS_BEFORE_MONTH,
        op::QUERY_DAY_OF_MONTH,
        op::QUERY_MILLISECOND,
        op::QUERY_LEAP_BETWEEN,
        op::QUERY_UTC_OFFSET,
        op::QUERY_YEAR,
        op::QUERY_MONTH,
        op::QUERY_DAY,
        op::QUERY_HOUR,
        op::QUERY_MINUTE,
        op::QUERY_SECOND,
        op::QUERY_MICROSECOND,
        op::QUERY_NANOSECOND,
        op::QUERY_WEEKDAY,
        op::QUERY_DAY_OF_YEAR,
        op::QUERY_DAYS_IN_MONTH,
        op::QUERY_QUARTER,
        op::QUERY_IS_YEAR,
        op::QUERY_IS_QUARTER,
        op::QUERY_IS_MONTH,
        op::QUERY_IS_WEEKDAY,
        op::QUERY_IS_DAY,
        op::QUERY_IS_LONG_YEAR,
        op::QUERY_IS_DST,
        op::QUERY_IS_PAST,
        op::QUERY_IS_FUTURE,
        op::QUERY_IS_LEAP_YEAR
    )
}
/// Infer the output field from input fields and validated plugin arguments.
pub fn output_field(fields: &[Field], options: Options) -> PolarsResult<Field> {
    polars_ensure!(fields.len()==1+usize::from(targeted(options.code)),InvalidOperation:"invalid query input count");
    if targeted(options.code) {
        polars_ensure!(fields[1].dtype().is_integer()||(target_names(options.code)!=0&&fields[1].dtype()==&DataType::String),InvalidOperation:"query targets require integers or supported names without missing values");
    }
    meta(&fields[0], &options).map_err(|e| e.polars(&options.entry))
}
/// Evaluate the query expression on native Series.
pub fn pldt_query(inputs: &[Series], kwargs: Options) -> PolarsResult<Series> {
    execute(inputs, &kwargs).map_err(|e| e.polars(&kwargs.entry))
}
