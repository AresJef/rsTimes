//! Native numeric/date/time/name/ISO outputs, independent of Python row objects.
use super::finish::{Failure, Kind};
use crate::epoch::Unit;
use crate::temporal_zone::{Candidates, Zone};
use polars::prelude::*;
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
        0 | 3 => DataType::Float64,
        1 | 2 => DataType::Int64,
        4 => DataType::Datetime(unit, None),
        5 => DataType::Date,
        6 => DataType::Time,
        10..=14 => DataType::String,
        _ => return Err(Failure::new(Kind::Value, "unknown temporal output")),
    };
    if options.code == 10 && (options.sep.chars().count() != 1 || options.precision > 6) {
        return Err(Failure::new(Kind::Value, "invalid ISO output options"));
    }
    if matches!(options.code, 12 | 13)
        && crate::localization::native_name(options.group, 0).is_none()
    {
        return Err(Failure::new(Kind::Value, "invalid compiled locale group"));
    }
    Ok(Field::new(source.name().clone(), dtype))
}
fn execute<const K: u8>(
    source: &Series,
    options: &Options,
    local_rules: impl FnOnce() -> Result<Zone, Failure>,
) -> Result<Series, Failure> {
    let field = meta(
        &Field::new(source.name().clone(), source.dtype().clone()),
        options,
    )?;
    let (unit, key) = match source.dtype() {
        DataType::Datetime(unit, key) => (super::input::epoch_unit(*unit), key.as_ref()),
        _ => (Unit::Millisecond, None),
    };
    let aware = key.is_some();
    let utc = K == 3 || (K == 0 || K == 1) && options.utc;
    let zone = if utc {
        None
    } else {
        key.map(|key| Zone::named(key.as_str()))
            .transpose()
            .map_err(|e| Failure::new(Kind::Value, e))?
    };
    let local = if K == 3 && !aware && source.len() != source.null_count() {
        Some(local_rules()?)
    } else {
        None
    };
    // No wall shift is requested on these native integer exports. Keep the
    // original unit/null buffers or divide signed ns directly; every ns tick
    // has a representable us result, including the complete signed64 domain.
    if K == 1
        && (utc
            || !aware
            || zone
                .as_ref()
                .is_some_and(|zone| zone.fixed_seconds() == Some(0)))
        && let Ok(dates) = source.datetime()
    {
        match unit {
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
        if K == 0 || K == 3 { source.len() } else { 0 },
    );
    let mut integers = PrimitiveChunkedBuilder::<Int64Type>::new(
        source.name().clone(),
        if matches!(K, 1 | 2 | 4 | 6) {
            source.len()
        } else {
            0
        },
    );
    let mut days = PrimitiveChunkedBuilder::<Int32Type>::new(
        source.name().clone(),
        if K == 5 { source.len() } else { 0 },
    );
    let mut strings = StringChunkedBuilder::new(
        source.name().clone(),
        if K >= 10 { source.len() } else { 0 },
    );
    let mut cached = None;
    let mut iso_buffer = String::new();
    super::input::visit_nanos(source, |row, value| {
        let result = (|| {
            let Some(instant) = value else {
                match K {
                    0 | 3 => floats.append_null(),
                    1 | 2 | 4 | 6 => integers.append_null(),
                    5 => days.append_null(),
                    _ => strings.append_null(),
                };
                return Ok(());
            };
            if K == 14 {
                if let Some(zone) = &zone {
                    strings.append_value(zone.abbreviation(instant)?);
                } else {
                    strings.append_null();
                }
                return Ok(());
            }
            let (wall, iso_offset) = match &zone {
                Some(zone) if K == 10 => {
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
                0|3=>floats.append_value(crate::temporal_output::seconds_float(value,1_000_000_000)),
                1=>integers.append_value(i64::try_from(value.div_euclid(1000)).map_err(|_|Failure::new(Kind::Capacity,"microseconds exceed int64 output capacity"))?),
                2=>integers.append_value(i64::try_from(wall.div_euclid(DAY)+719_163).map_err(|_|Failure::new(Kind::Capacity,"ordinal exceeds int64 output capacity"))?),
                4=>integers.append_value(crate::precision::epoch_tick(wall,unit.nanos(),false).map_err(|_|Failure::new(Kind::Capacity,"local wall coordinates exceed current unit capacity; use as_unit explicitly"))?),
                5=>days.append_value(i32::try_from(wall.div_euclid(DAY)).map_err(|_|Failure::new(Kind::Capacity,"local date exceeds the native Date signed32-day capacity"))?),
                6=>integers.append_value(wall.rem_euclid(DAY)as i64),
                12|13=>{
                    let position=if K==12{crate::calendar_query::fact::<21>(wall,None,&mut cached)?-1}else{12+crate::calendar_query::fact::<28>(wall,None,&mut cached)?};
                    strings.append_value(crate::localization::native_name(options.group,position as usize).ok_or_else(||Failure::new(Kind::Value,"invalid compiled date name position"))?);
                },
                10|11=>{
                    let f=crate::date_transform::fields(wall).map_err(|e|Failure::from(crate::period::Error::from(e)))?;
                    if K == 10 {
                        crate::temporal_output::iso_text(
                            &mut iso_buffer, f, &options.sep, options.precision, iso_offset,
                        );
                        strings.append_value(iso_buffer.as_str());
                    } else {
                        let day = crate::calendar_query::fact::<28>(wall, None, &mut cached)? as usize;
                        strings.append_value(crate::temporal_output::ctime_text(&f, day));
                    }
                },
                _=>return Err(Failure::new(Kind::Runtime,"unknown output code")),
            }
            Ok(())
        })();
        result.map_err(|e: Failure| e.at(row))
    })?;
    Ok(match K {
        0 | 3 => floats.finish().into_series(),
        1 | 2 => integers.finish().into_series(),
        4 => {
            let DataType::Datetime(unit, _) = field.dtype else {
                return Err(Failure::new(Kind::Runtime, "invalid wall output dtype"));
            };
            integers.finish().into_datetime(unit, None).into_series()
        }
        5 => days.finish().into_date().into_series(),
        6 => integers.finish().into_time().into_series(),
        _ => strings.finish().into_series(),
    })
}
/// Select the compiled output kernel and evaluate the native source.
pub fn dispatch(
    source: &Series,
    options: &Options,
    local_rules: impl FnOnce() -> Result<Zone, Failure>,
) -> Result<Series, Failure> {
    macro_rules! codes{($($code:literal),*)=>{match options.code{$($code=>execute::<$code>(source,options,local_rules),)*_=>Err(Failure::new(Kind::Value,"unknown output code"))}};}
    codes!(0, 1, 2, 3, 4, 5, 6, 10, 11, 12, 13, 14)
}
#[derive(Deserialize)]
/// Owned plugin arguments accepted by the SDK decoder.
pub struct Kwargs {
    prepared: crate::wire::Payload<Options>,
}
/// Infer the output field from input fields and validated plugin arguments.
pub fn output_field(fields: &[Field], kwargs: Kwargs) -> PolarsResult<Field> {
    polars_ensure!(fields.len()==1,InvalidOperation:"output needs one temporal source");
    let options: Options = kwargs
        .prepared
        .into_value()
        .map_err(|e| polars_err!(ComputeError:"{}",e))?;
    meta(&fields[0], &options).map_err(|e| e.polars(&options.entry))
}
/// Evaluate the output expression on native Series.
pub fn pldt_output(
    inputs: &[Series],
    kwargs: Kwargs,
    local_rules: impl FnOnce() -> Result<Zone, Failure>,
) -> PolarsResult<Series> {
    polars_ensure!(inputs.len()==1,InvalidOperation:"output needs one temporal source");
    let options: Options = kwargs
        .prepared
        .into_value()
        .map_err(|e| polars_err!(ComputeError:"{}",e))?;
    dispatch(&inputs[0], &options, local_rules).map_err(|e| e.polars(&options.entry))
}
