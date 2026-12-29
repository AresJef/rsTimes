//! Native numeric/date/time/name/ISO outputs, independent of Python row objects.
use super::finish::{Failure, Kind};
use crate::epoch::Unit;
use crate::opcodes as op;
use crate::temporal_zone::{Candidates, Zone};
use polars::prelude::*;
use rstimes_core::zone::local::local_zone_rules;
use serde::{Deserialize, Serialize};
const DAY: i128 = 86_400_000_000_000;
#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
/// Plugin options deserialized from the SDK kwargs.
pub struct Options {
    /// Accepted version of this plugin payload.
    pub version: u8,
    /// Prepared operation code.
    pub code: u8,
    /// Whether to use UTC coordinates.
    pub utc: bool,
    /// Compiled locale group for calendar names.
    pub group: usize,
    /// ISO separator used by the prepared formatter.
    pub sep: String,
    /// Prepared fractional output precision.
    pub precision: u8,
    /// Public entry used in diagnostics.
    pub entry: String,
}
fn meta(source: &Field, options: &Options) -> Result<Field, Failure> {
    if options.version != crate::wire::VERSION {
        return Err(Failure::new(
            Kind::Value,
            "invalid output preparation version",
        ));
    }
    let unit = match source.dtype() {
        DataType::Datetime(unit, _) => *unit,
        DataType::Date => TimeUnit::Milliseconds,
        _ => {
            return Err(Failure::new(
                Kind::Type,
                "requires a Date or Datetime source",
            ));
        }
    };
    let dtype = match options.code {
        op::OUTPUT_SECONDS | op::OUTPUT_TIMESTAMP => DataType::Float64,
        op::OUTPUT_MICROSECONDS | op::OUTPUT_ORDINAL => DataType::Int64,
        op::OUTPUT_NAIVE => DataType::Datetime(unit, None),
        op::OUTPUT_DATE => DataType::Date,
        op::OUTPUT_TIME => DataType::Time,
        op::OUTPUT_ISOFORMAT..=op::OUTPUT_TZNAME => DataType::String,
        _ => return Err(Failure::new(Kind::Value, "unknown temporal output")),
    };
    if options.code == op::OUTPUT_ISOFORMAT
        && (options.sep.chars().count() != 1 || options.precision > 6)
    {
        return Err(Failure::new(Kind::Value, "invalid ISO output options"));
    }
    if matches!(
        options.code,
        op::OUTPUT_MONTH_NAME | op::OUTPUT_WEEKDAY_NAME
    ) && crate::localization::native_name(options.group, 0).is_none()
    {
        return Err(Failure::new(Kind::Value, "invalid compiled locale group"));
    }
    Ok(Field::new(source.name().clone(), dtype))
}
fn execute<const K: u8>(source: &Series, options: &Options) -> Result<Series, Failure> {
    let field = meta(
        &Field::new(source.name().clone(), source.dtype().clone()),
        options,
    )?;
    let (unit, key) = match source.dtype() {
        DataType::Datetime(unit, key) => (super::input::epoch_unit(*unit), key.as_ref()),
        _ => (Unit::Millisecond, None),
    };
    if K == op::OUTPUT_NAIVE && matches!(source.dtype(), DataType::Datetime(_, None)) {
        return Ok(source.clone());
    }
    let aware = key.is_some();
    let utc = K == op::OUTPUT_TIMESTAMP
        || (K == op::OUTPUT_SECONDS || K == op::OUTPUT_MICROSECONDS) && options.utc;
    let zone = if utc {
        None
    } else {
        key.map(|key| Zone::named(key.as_str()))
            .transpose()
            .map_err(|e| Failure::new(Kind::Value, e))?
    };
    let local = if K == op::OUTPUT_TIMESTAMP && !aware && source.len() != source.null_count() {
        Some(local_zone_rules().map_err(|error| Failure::new(Kind::Value, error))?)
    } else {
        None
    };
    // With no local conversion, consume physical ticks directly and preserve validity.
    if matches!(K, op::OUTPUT_SECONDS | op::OUTPUT_TIMESTAMP)
        && zone.is_none()
        && local.is_none()
        && let Ok(dates) = source.datetime()
    {
        let denominator = unit.ticks_per_second();
        let seconds: Float64Chunked = dates
            .physical()
            .apply_nonnull_values_generic(DataType::Float64, |tick| {
                crate::temporal_output::seconds_float(i128::from(tick), denominator)
            });
        return Ok(seconds.into_series());
    }
    // No wall shift is requested on these native integer exports. Keep the
    // original unit/null buffers or divide signed ns directly; every ns tick
    // has a representable us result, including the complete signed64 domain.
    if K == op::OUTPUT_MICROSECONDS
        && (utc
            || !aware
            || zone
                .as_ref()
                .is_some_and(|zone| zone.fixed_seconds() == Some(0)))
        && let Ok(dates) = source.datetime()
    {
        match unit {
            Unit::Millisecond => {
                let mut output = super::finish::NumericOutput::<Int64Type>::new(
                    source.name().clone(),
                    source.len(),
                    source.null_count() == 0,
                );
                for (row, tick) in dates.physical().iter().enumerate() {
                    match tick {
                        Some(tick) => {
                            output.append_value(tick.checked_mul(1000).ok_or_else(|| {
                                Failure::new(
                                    Kind::Capacity,
                                    "microseconds exceed int64 output capacity",
                                )
                                .at(row)
                            })?)
                        }
                        None => output.append_null(),
                    }
                }
                return Ok(output.finish().into_series());
            }
            Unit::Microsecond => return Ok(dates.physical().clone().into_series()),
            Unit::Nanosecond => {
                return Ok(dates
                    .physical()
                    .apply_values(|tick| tick.div_euclid(1000))
                    .into_series());
            }
            _ => {}
        }
    }
    let mut floats = PrimitiveChunkedBuilder::<Float64Type>::new(
        source.name().clone(),
        if K == op::OUTPUT_SECONDS || K == op::OUTPUT_TIMESTAMP {
            source.len()
        } else {
            0
        },
    );
    let mut integers = PrimitiveChunkedBuilder::<Int64Type>::new(
        source.name().clone(),
        if matches!(
            K,
            op::OUTPUT_MICROSECONDS | op::OUTPUT_ORDINAL | op::OUTPUT_NAIVE | op::OUTPUT_TIME
        ) {
            source.len()
        } else {
            0
        },
    );
    let mut days = PrimitiveChunkedBuilder::<Int32Type>::new(
        source.name().clone(),
        if K == op::OUTPUT_DATE {
            source.len()
        } else {
            0
        },
    );
    let mut strings = StringChunkedBuilder::new(
        source.name().clone(),
        if K >= op::OUTPUT_ISOFORMAT {
            source.len()
        } else {
            0
        },
    );
    let mut cached = None;
    let mut calendar = None;
    let mut iso_buffer = String::new();
    super::input::visit_nanos(source, |row, value| {
        let result = (|| {
            let Some(instant) = value else {
                match K {
                    op::OUTPUT_SECONDS | op::OUTPUT_TIMESTAMP => floats.append_null(),
                    op::OUTPUT_MICROSECONDS
                    | op::OUTPUT_ORDINAL
                    | op::OUTPUT_NAIVE
                    | op::OUTPUT_TIME => integers.append_null(),
                    op::OUTPUT_DATE => days.append_null(),
                    _ => strings.append_null(),
                };
                return Ok(());
            };
            if K == op::OUTPUT_TZNAME {
                if let Some(zone) = &zone {
                    zone.with_offset_name(instant, |_, name| strings.append_value(name))?;
                } else {
                    strings.append_null();
                }
                return Ok(());
            }
            let (wall, iso_offset) = match &zone {
                Some(zone) if K == op::OUTPUT_ISOFORMAT => {
                    let (wall, offset) = zone.wall_and_offset(instant)?;
                    (wall, Some(i64::from(offset) * 1_000_000))
                }
                Some(zone) => (zone.wall(instant)?, None),
                None => (instant, None),
            };
            let value = if let Some(local) = &local {
                match local.candidates(wall)? {
                    Candidates::One(value) => value,
                    Candidates::Repeated(..) => {
                        return Err(Failure::new(
                            Kind::Value,
                            "local time occurs twice; call tz_localize with an explicit ambiguous policy before timestamp()",
                        ));
                    }
                    Candidates::Gap { .. } => {
                        return Err(Failure::new(
                            Kind::Value,
                            "local time is nonexistent; call tz_localize with an explicit nonexistent policy before timestamp()",
                        ));
                    }
                }
            } else {
                wall
            };
            match K {
                op::OUTPUT_SECONDS | op::OUTPUT_TIMESTAMP => {
                    floats.append_value(crate::temporal_output::wall_seconds(value, unit));
                }
                op::OUTPUT_MICROSECONDS=>integers.append_value(i64::try_from(value.div_euclid(1000)).map_err(|_|Failure::new(Kind::Capacity,"microseconds exceed int64 output capacity"))?),
                op::OUTPUT_ORDINAL=>integers.append_value(i64::try_from(wall.div_euclid(DAY)+719_163).map_err(|_|Failure::new(Kind::Capacity,"ordinal exceeds int64 output capacity"))?),
                op::OUTPUT_NAIVE=>integers.append_value(crate::precision::epoch_tick(wall,unit.nanos(),false).map_err(|_|Failure::new(Kind::Capacity,"local wall coordinates exceed current unit capacity; use as_unit explicitly"))?),
                op::OUTPUT_DATE=>days.append_value(i32::try_from(wall.div_euclid(DAY)).map_err(|_|Failure::new(Kind::Capacity,"local date exceeds the native Date signed32-day capacity"))?),
                op::OUTPUT_TIME=>integers.append_value(wall.rem_euclid(DAY)as i64),
                op::OUTPUT_MONTH_NAME|op::OUTPUT_WEEKDAY_NAME=>{
                    let position=if K==op::OUTPUT_MONTH_NAME{crate::calendar_query::fact::<{ op::QUERY_MONTH }>(wall,None,&mut cached)?-1}else{12+crate::calendar_query::fact::<{ op::QUERY_WEEKDAY }>(wall,None,&mut cached)?};
                    strings.append_value(crate::localization::native_name(options.group,position as usize).ok_or_else(||Failure::new(Kind::Value,"invalid compiled date name position"))?);
                },
                op::OUTPUT_ISOFORMAT | op::OUTPUT_CTIME => {
                    // Cache Gregorian facts only. The wall clock and UTC offset
                    // can both change within a local day, including at a fold.
                    let ordinal = i64::try_from(wall.div_euclid(DAY) + 719_163)
                        .map_err(|_| Failure::new(Kind::Capacity, "calendar day exceeds native range"))?;
                    let day = crate::calendar_query::CalendarDay::resolve(ordinal, &mut calendar)?;
                    let [year, month, date] = day.fields;
                    let clock = wall.rem_euclid(DAY) as i64;
                    let fields = [
                        year, month, date,
                        clock / 3_600_000_000_000,
                        clock / 60_000_000_000 % 60,
                        clock / 1_000_000_000 % 60,
                        clock / 1000 % 1_000_000,
                        clock % 1000,
                    ];
                    if K == op::OUTPUT_ISOFORMAT {
                        crate::temporal_output::iso_text(
                            &mut iso_buffer, fields, &options.sep, options.precision, iso_offset,
                        );
                    } else {
                        crate::temporal_output::ctime_text(&mut iso_buffer, &fields, usize::from(day.weekday));
                    }
                    strings.append_value(iso_buffer.as_str());
                }
                _=>return Err(Failure::new(Kind::Runtime,"unknown output code")),
            }
            Ok(())
        })();
        result.map_err(|e: Failure| e.at(row))
    })?;
    Ok(match K {
        op::OUTPUT_SECONDS | op::OUTPUT_TIMESTAMP => floats.finish().into_series(),
        op::OUTPUT_MICROSECONDS | op::OUTPUT_ORDINAL => integers.finish().into_series(),
        op::OUTPUT_NAIVE => {
            let DataType::Datetime(unit, _) = field.dtype else {
                return Err(Failure::new(Kind::Runtime, "invalid wall output dtype"));
            };
            integers.finish().into_datetime(unit, None).into_series()
        }
        op::OUTPUT_DATE => days.finish().into_date().into_series(),
        op::OUTPUT_TIME => integers.finish().into_time().into_series(),
        _ => strings.finish().into_series(),
    })
}
/// Select the compiled output kernel and evaluate the native source.
pub fn dispatch(source: &Series, options: &Options) -> Result<Series, Failure> {
    macro_rules! codes {
        ($($code:path),*) => {
            match options.code {
                $($code => execute::<{ $code }>(source, options),)*
                _ => Err(Failure::new(Kind::Value, "unknown output code")),
            }
        };
    }
    codes!(
        op::OUTPUT_SECONDS,
        op::OUTPUT_MICROSECONDS,
        op::OUTPUT_ORDINAL,
        op::OUTPUT_TIMESTAMP,
        op::OUTPUT_NAIVE,
        op::OUTPUT_DATE,
        op::OUTPUT_TIME,
        op::OUTPUT_ISOFORMAT,
        op::OUTPUT_CTIME,
        op::OUTPUT_MONTH_NAME,
        op::OUTPUT_WEEKDAY_NAME,
        op::OUTPUT_TZNAME
    )
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
/// Owned plugin arguments accepted by the SDK decoder.
pub struct Kwargs {
    prepared: Options,
}
/// Infer the output field from input fields and validated plugin arguments.
pub fn output_field(fields: &[Field], kwargs: Kwargs) -> PolarsResult<Field> {
    crate::wire::plan_ensure!(
        &kwargs.prepared.entry,
        fields.len() == 1,
        "output needs one temporal source"
    );
    let options = kwargs.prepared;
    meta(&fields[0], &options).map_err(|e| e.polars(&options.entry))
}
/// Evaluate the output expression on native Series.
pub fn pldt_output(inputs: &[Series], kwargs: Kwargs) -> PolarsResult<Series> {
    crate::wire::plan_ensure!(
        &kwargs.prepared.entry,
        inputs.len() == 1,
        "output needs one temporal source"
    );
    let options = kwargs.prepared;
    dispatch(&inputs[0], &options).map_err(|e| e.polars(&options.entry))
}
