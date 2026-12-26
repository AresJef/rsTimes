//! Prepared field roles and native local-calendar column transforms.
use super::finish::{Failure, Kind, Rows};
use super::zones::Policies;
use crate::batch_shape::Column;
use crate::date_transform;
use crate::temporal_zone::{Zone, ZoneData};
use polars::prelude::*;
use rstimes_core::error::native_text_preview;
use rstimes_core::zone::regional;
use serde::Deserialize;
use std::borrow::Borrow;

pub use date_transform::{Role, Selector};

/// Validate one numeric value in the component role.
pub fn validate_value(role: Role, value: Option<i64>) -> Result<Option<i64>, Failure> {
    if value.is_none() && !role.optional {
        return Err(Failure::new(
            Kind::Type,
            "relative increments require integers; use 0 rather than None/null",
        ));
    }
    if let Some((low, high)) = role.bounds
        && value.is_some_and(|value| !(low..=high).contains(&value))
    {
        return Err(Failure::new(
            Kind::Value,
            format!("field must be in the inclusive range {low} through {high}"),
        ));
    }
    Ok(value)
}

/// Resolve a supported calendar name for a component role.
pub fn selector_name(text: &str, selector: Selector) -> Result<i64, Failure> {
    let weekday = selector == Selector::Weekday;
    let value = crate::parser::config::default_calendar_name(text, weekday);
    if value < 0 {
        return Err(Failure::new(
            Kind::Value,
            format!(
                "unknown {} name {}",
                if weekday { "weekday" } else { "month" },
                native_text_preview(text, '"'),
            ),
        ));
    }
    Ok(i64::from(value))
}

/// Resolve the shared roles with the worker's diagnostic type.
pub fn roles(kind: &str) -> Result<&'static [Role], Failure> {
    date_transform::roles(kind)
        .ok_or_else(|| Failure::new(Kind::Runtime, "unknown calendar transform"))
}

/// Read typed values in the requested component role.
pub fn values(source: &Series, scalar: bool, role: Role) -> Result<Column<Option<i64>>, Failure> {
    // Even a malformed logical scalar must finish cast and role validation first.
    let mut output = if scalar {
        Column::Scalar(None)
    } else {
        Column::Values(super::finish::reserved(source.len())?)
    };
    let mut push = |value| match &mut output {
        Column::Scalar(slot) => *slot = value,
        Column::Values(values) => values.push(value),
    };
    match source.dtype() {
        DataType::Null if role.optional => {
            if let Column::Values(values) = &mut output {
                values.resize(source.len(), None);
            }
        }
        dtype if dtype.is_integer() => {
            let cast = source
                .strict_cast(&DataType::Int64)
                .map_err(|_| Failure::new(Kind::Capacity, "integer field exceeds signed64"))?;
            for (row, value) in cast
                .i64()
                .map_err(|e| Failure::new(Kind::Type, e.to_string()))?
                .iter()
                .enumerate()
            {
                push(validate_value(role, value).map_err(|e| e.at(row))?);
            }
        }
        DataType::String if role.selector != Selector::Numeric => {
            for (row, value) in source
                .str()
                .map_err(|e| Failure::new(Kind::Type, e.to_string()))?
                .iter()
                .enumerate()
            {
                let value = value
                    .map(|value| selector_name(value, role.selector))
                    .transpose()
                    .map_err(|e| e.at(row))?;
                push(validate_value(role, value).map_err(|e| e.at(row))?);
            }
        }
        _ => {
            return Err(Failure::new(
                Kind::Type,
                "requires integer fields, not Boolean/float/date/duration values; only optional selectors accept saved names",
            ));
        }
    }
    if scalar && source.len() != 1 {
        return Err(Failure::new(
            Kind::Value,
            "a logical scalar field must contain exactly one value",
        ));
    }
    Ok(output)
}

pub(super) fn query_values(
    source: &Series,
    scalar: bool,
    names: u8,
) -> Result<Column<Option<i64>>, Failure> {
    let kind = match names {
        1 => "is_month",
        2 => "is_weekday",
        _ => "is_day",
    };
    values(source, scalar, roles(kind)?[0])
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
/// Plugin options deserialized from the SDK kwargs.
pub struct Options {
    /// Wire payload version.
    pub version: u8,
    /// Named transform operation.
    pub kind: String,
    /// Public entry used in diagnostics.
    pub entry: String,
    /// Logical scalar role for each component.
    pub scalars: Vec<bool>,
    /// Prepared target timezone data.
    pub target: Option<ZoneData>,
    /// Whether the transform replaces timezone metadata.
    pub replace_zone: bool,
    /// Prepared ambiguity and gap choices.
    pub policy: Option<Policies>,
    /// Whether the ambiguity companion is a logical scalar.
    pub mask_scalar: bool,
    /// Absent for legacy plans with a physical column per role.
    #[serde(default)]
    pub layout: Option<Layout>,
}

/// Version-one compact layout. A null slot consumes one physical input.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Layout {
    slots: Vec<Option<StaticField>>,
    mask: bool,
}

/// A static optional null is distinct from a dynamic slot.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct StaticField {
    #[serde(deserialize_with = "Option::deserialize")]
    value: Option<i64>,
}

impl Options {
    fn fixed(&self, index: usize) -> Option<Option<i64>> {
        self.layout.as_ref()?.slots[index]
            .as_ref()
            .map(|field| field.value)
    }
}
fn schema(source: &Field, options: &Options) -> PolarsResult<Field> {
    let (unit, zone) = match source.dtype() {
        DataType::Datetime(unit, zone) => (*unit, zone.clone()),
        DataType::Date if !matches!(options.kind.as_str(), "replace" | "adjust") => {
            (TimeUnit::Milliseconds, None)
        }
        _ => {
            return Err(crate::wire::plan_error(
                &options.entry,
                "requires Datetime input; use parse/fromdate first for field replacement",
            ));
        }
    };
    let output = if options.replace_zone {
        TimeZone::opt_try_new(options.target.as_ref().map(|value| value.key.as_str()))
            .map_err(|error| crate::wire::plan_error(&options.entry, error))?
    } else {
        zone
    };
    Ok(Field::new(
        source.name().clone(),
        DataType::Datetime(unit, output),
    ))
}

// Both SDK entry points receive untrusted kwargs independently. Only execution
// has access to column lengths, validity and logical scalar cardinality.
fn validate_layout<'a>(
    options: &Options,
    count: usize,
    dtype: impl Fn(usize) -> &'a DataType,
) -> PolarsResult<(&'static [Role], usize)> {
    use rstimes_core::zone::policies::Ambiguous;
    crate::wire::plan_ensure!(
        &options.entry,
        !options.kind.starts_with("is_"),
        "query operations cannot be used as transforms"
    );
    let roles = roles(&options.kind).map_err(|e| e.polars(&options.entry))?;
    crate::wire::plan_ensure!(
        &options.entry,
        options.version == crate::wire::VERSION
            && options.scalars.len() == roles.len()
            && options
                .layout
                .as_ref()
                .is_none_or(|layout| layout.slots.len() == roles.len()),
        "invalid native transform preparation"
    );
    let mut cursor = 1;
    for (index, &role) in roles.iter().enumerate() {
        if let Some(value) = options.fixed(index) {
            crate::wire::plan_ensure!(
                &options.entry,
                options.scalars[index],
                "static transform field must be scalar"
            );
            validate_value(role, value).map_err(|error| error.polars(&options.entry))?;
        } else {
            crate::wire::plan_ensure!(&options.entry, cursor < count, "missing transform input");
            let field = dtype(cursor);
            crate::wire::plan_ensure!(
                &options.entry,
                field.is_integer()
                    || (role.optional && field == &DataType::Null)
                    || (role.selector != Selector::Numeric && field == &DataType::String),
                "invalid field dtype for {}",
                role.parameter
            );
            cursor += 1;
        }
    }
    let mask = options
        .layout
        .as_ref()
        .map_or(count == cursor + 1, |layout| layout.mask);
    crate::wire::plan_ensure!(
        &options.entry,
        count == cursor + usize::from(mask) && (!options.mask_scalar || mask),
        "invalid transform inputs"
    );
    if let Some(policy) = &options.policy {
        crate::wire::plan_ensure!(
            &options.entry,
            policy.mask.iter().all(|&choice| choice <= 1)
                && (policy.mask.is_empty() || matches!(policy.ambiguous, Ambiguous::Mask)),
            "invalid concrete ambiguous mask"
        );
    }
    if mask {
        crate::wire::plan_ensure!(
            &options.entry,
            options
                .policy
                .as_ref()
                .is_some_and(
                    |policy| matches!(policy.ambiguous, Ambiguous::Mask) && policy.mask.is_empty()
                ),
            "unexpected ambiguous mask"
        );
        crate::wire::plan_ensure!(
            &options.entry,
            dtype(cursor) == &DataType::Boolean,
            "ambiguous Expr requires Boolean dtype"
        );
    }
    crate::wire::plan_ensure!(
        &options.entry,
        options.kind != "replace" || options.policy.is_some(),
        "replace transform requires timezone policy"
    );
    Ok((roles, cursor))
}

/// Infer the output field from input fields and validated plugin arguments.
pub fn output_field(fields: &[Field], kwargs: Options) -> PolarsResult<Field> {
    validate_layout(&kwargs, fields.len(), |index| fields[index].dtype())?;
    schema(&fields[0], &kwargs)
}
/// Resolve a calendar shift using the original wall and offset.
pub fn automatic(
    wall: i128,
    instant: i128,
    source_wall: i128,
    zone: &Zone,
) -> Result<i128, Failure> {
    regional::automatic(wall, instant, source_wall, zone).map_err(Failure::from)
}
/// Apply the prepared date transform to typed positional inputs.
pub fn transform<C: Borrow<Column<Option<i64>>>>(
    source: &Series,
    options: &Options,
    target: Option<&Zone>,
    policy: Option<&Policies>,
    prepare: impl FnOnce() -> Result<Vec<C>, Failure>,
) -> Result<Series, Failure> {
    let (unit, source_name) = match source.dtype() {
        DataType::Datetime(resolution, zone) => {
            (super::input::epoch_unit(*resolution), zone.as_ref())
        }
        DataType::Date if !matches!(options.kind.as_str(), "replace" | "adjust") => {
            (crate::epoch::Unit::Millisecond, None)
        }
        _ => {
            return Err(Failure::new(
                Kind::Type,
                "requires a Datetime source; use parse/fromdate first for field replacement",
            ));
        }
    };
    let values = prepare()?;
    if values
        .iter()
        .any(|value| value.borrow().len().is_some_and(|len| len != source.len()))
    {
        return Err(Failure::new(
            Kind::Value,
            "every field collection must equal the source length; length-one collections are not scalar",
        ));
    }
    let increment =
        date_transform::scalar_increment(&options.kind, |i| values[i].borrow().scalar().flatten());
    let shift = date_transform::short_wall_shift(&options.kind, increment.as_ref(), || {
        values[0].borrow().scalar().flatten()
    });
    let source_zone = source_name
        .map(|key| Zone::named(key.as_str()))
        .transpose()
        .map_err(|message| Failure::new(Kind::Value, message))?;
    let output = if options.replace_zone {
        target
    } else {
        source_zone.as_ref()
    };
    if let Some(policy) = policy {
        policy.check_len(source.len())?;
    }
    let same = source_name.map(|v| v.as_str()) == output.map(Zone::key);
    let fixed_offset = |zone: Option<&Zone>| zone.map_or(Some(0), Zone::fixed_seconds);
    let mut tick_shift = None;
    let mut move_day = None;
    if policy.is_none()
        && let (Some(from), Some(to)) = (fixed_offset(source_zone.as_ref()), fixed_offset(output))
    {
        if let Some(delta) = shift {
            tick_shift = date_transform::fixed_tick_shift(
                delta,
                i128::from(from) * 1_000_000_000,
                i128::from(to) * 1_000_000_000,
                unit.nanos(),
            );
        } else {
            move_day = date_transform::fixed_day_move(&options.kind, increment.as_ref(), |i| {
                values[i].borrow().scalar()
            });
        }
    }
    let mut transform_row =
        |row: usize, value: Option<i128>| -> Result<Option<(i128, bool)>, Failure> {
            let Some(instant) = value else {
                return Ok(None);
            };
            let wall = source_zone
                .as_ref()
                .map_or(Ok(instant), |zone| zone.wall(instant))
                .map_err(|e| Failure::from(e).at(row))?;
            let changed = if let Some(move_day) = &mut move_day {
                move_day(wall)
            } else if let Some(delta) = shift {
                date_transform::shift_wall(wall, delta)
            } else {
                date_transform::transform(wall, &options.kind, increment.as_ref(), |index| {
                    values[index].borrow().get(row)
                })
            }
            .map_err(|error| match error {
                crate::date_transform::Error::Value(message) => Failure::new(Kind::Value, message),
                crate::date_transform::Error::Capacity(message) => {
                    Failure::new(Kind::Capacity, message)
                }
            })
            .map_err(|e| e.at(row))?;
            let unchanged = changed == wall && same;
            let known = unchanged || policy.is_none();
            let value = if unchanged {
                instant
            } else if policy.is_some() {
                changed
            } else {
                match output {
                    None => changed,
                    Some(zone) => {
                        if let Some(offset) = zone.fixed_seconds() {
                            changed - i128::from(offset) * 1_000_000_000
                        } else {
                            automatic(changed, instant, wall, zone).map_err(|e| e.at(row))?
                        }
                    }
                }
            };
            Ok(Some((value, known)))
        };
    if policy.is_none() {
        if tick_shift == Some(0) && same && matches!(source.dtype(), DataType::Datetime(..)) {
            return Ok(source.clone());
        }
        let mut output_ticks = super::finish::NumericOutput::<Int64Type>::new(
            source.name().clone(),
            source.len(),
            source.null_count() == 0,
        );
        if let Some(delta) = tick_shift {
            super::input::visit_ticks(source, |row, tick| {
                if let Some(tick) = tick {
                    let result = tick.checked_add(delta).ok_or_else(|| {
                        super::finish::tick_error(crate::precision::TickError::Capacity, row)
                    })?;
                    output_ticks.append_value(result);
                } else {
                    output_ticks.append_null();
                }
                Ok(())
            })?;
        } else {
            let mut first_output_error = None;
            super::input::visit_nanos(source, |row, instant| {
                let transformed = transform_row(row, instant)?;
                if first_output_error.is_none() {
                    match transformed {
                        None => output_ticks.append_null(),
                        Some((value, _)) => match crate::precision::unit_tick(value, unit, false) {
                            Ok(tick) => output_ticks.append_value(tick),
                            Err(error) => first_output_error = Some((row, error)),
                        },
                    }
                }
                Ok(())
            })?;
            // Every source transform still runs before a selected-unit failure.
            // A later calendar/zone error therefore retains its original priority.
            if let Some((row, error)) = first_output_error {
                return Err(super::finish::tick_error(error, row));
            }
        }
        return Ok(output_ticks
            .finish()
            .into_datetime(
                super::input::resolution(unit),
                TimeZone::opt_try_new(output.map(Zone::key))
                    .map_err(|error| Failure::new(Kind::Value, error.to_string()))?,
            )
            .into_series());
    }
    let mut rows = Rows::new(unit);
    rows.reserve(source.len())?;
    super::input::visit_nanos(source, |row, instant| {
        match transform_row(row, instant)? {
            Some((value, known)) => rows.push(value, 0, known, unit),
            None => rows.missing(),
        }
        Ok(())
    })?;
    rows.finish(
        source.name().clone(),
        Some(unit),
        output,
        policy.unwrap_or(&Policies::strict()),
        false,
    )
}
/// Evaluate the transform expression on native Series.
pub fn pldt_transform(inputs: &[Series], mut kwargs: Options) -> PolarsResult<Series> {
    let (roles, end) = validate_layout(&kwargs, inputs.len(), |index| inputs[index].dtype())?;
    let target = kwargs
        .target
        .take()
        .map(Zone::from_data)
        .transpose()
        .map_err(|message| crate::wire::plan_error(&kwargs.entry, message))?;
    let policy = if let Some(mask) = inputs.get(end) {
        Some(
            kwargs
                .policy
                .as_ref()
                .ok_or_else(|| crate::wire::plan_error(&kwargs.entry, "unexpected ambiguous mask"))?
                .with_expression_mask(mask, kwargs.mask_scalar)
                .map_err(|e| crate::wire::plan_error(&kwargs.entry, e))?,
        )
    } else {
        kwargs.policy.take()
    };
    transform(
        &inputs[0],
        &kwargs,
        target.as_ref(),
        policy.as_ref(),
        || {
            let mut dynamic = inputs[1..end].iter();
            roles
                .iter()
                .enumerate()
                .map(|(index, &role)| {
                    if let Some(value) = kwargs.fixed(index) {
                        return Ok(Column::Scalar(value));
                    }
                    let source = dynamic
                        .next()
                        .ok_or_else(|| Failure::new(Kind::Runtime, "missing transform input"))?;
                    values(source, kwargs.scalars[index], role)
                })
                .collect()
        },
    )
    .map_err(|e| e.polars(&kwargs.entry))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::{Value, json};

    fn options() -> Value {
        json!({
            "version": 1, "entry": "Pldt.to_year", "kind": "year",
            "scalars": [true, true, true], "replace_zone": false, "mask_scalar": false,
            "layout": {"slots": [{"value": 0}, {"value": 2}, {"value": null}], "mask": false}
        })
    }

    fn source() -> Series {
        Int64Chunked::from_slice("time".into(), &[0, 0])
            .into_datetime(TimeUnit::Milliseconds, None)
            .into_series()
    }

    #[test]
    fn both_transform_readers_enforce_layout() {
        let source = source();
        let mut invalid = Vec::new();
        for (key, value) in [
            ("/layout/slots/0/value", Value::Null),
            ("/layout/slots/1/value", json!(13)),
            ("/scalars/2", json!(false)),
            ("/scalars", json!([])),
            ("/layout/mask", json!(true)),
            ("/layout/slots", json!([])),
        ] {
            let mut bad = options();
            *bad.pointer_mut(key).unwrap() = value;
            invalid.push(bad);
        }
        for bad in invalid {
            let decode = || serde_json::from_value(bad.clone()).unwrap();
            assert!(output_field(&[source.field().into_owned()], decode()).is_err());
            assert!(pldt_transform(std::slice::from_ref(&source), decode()).is_err());
        }
        for bad in [
            json!({}),
            json!({"value": true}),
            json!({"value": 1,"extra": 2}),
        ] {
            let mut payload = options();
            payload["layout"]["slots"][2] = bad;
            assert!(serde_json::from_value::<Options>(payload).is_err());
        }
    }

    #[test]
    fn both_transform_readers_require_policy_only_for_replace() {
        let check = |payload: &Value, inputs: &[Series], expected: Option<&str>| {
            let fields: Vec<_> = inputs.iter().map(|s| s.field().into_owned()).collect();
            let decode = || serde_json::from_value(payload.clone()).unwrap();
            for result in [
                output_field(&fields, decode()).map(|_| ()),
                pldt_transform(inputs, decode()).map(|_| ()),
            ] {
                match expected {
                    Some(message) => {
                        let error = result.unwrap_err();
                        assert!(matches!(error, PolarsError::ComputeError(_)));
                        assert_eq!(error.to_string(), format!("Expr.pldt.replace: {message}"));
                    }
                    None => result.unwrap(),
                }
            }
        };
        check(&options(), &[source()], None);
        let values = [2024, 1, 1, 0, 0, 0, 0, 0];
        for compact in [true, false] {
            let mut inputs = vec![source()];
            let mut payload = json!({
                "version": 1, "entry": "Pldt.replace", "kind": "replace",
                "scalars": vec![true; 8], "replace_zone": false, "mask_scalar": false
            });
            if compact {
                let slots = values.map(|value| json!({"value": value}));
                payload["layout"] = json!({"slots": slots, "mask": false});
            } else {
                inputs.extend(values.map(|value| Series::new("field".into(), [value])));
            }
            let missing = Some("replace transform requires timezone policy");
            check(&payload, &inputs, missing);
            payload["policy"] = Value::Null;
            check(&payload, &inputs, missing);

            let mut masked = payload.clone();
            if compact {
                masked["layout"]["mask"] = json!(true);
            }
            inputs.push(Series::new("choice".into(), [true, false]));
            check(&masked, &inputs, Some("unexpected ambiguous mask"));
            inputs.pop();

            payload["policy"] = json!({
                "ambiguous": "raise", "nonexistent": "raise", "mask": [], "shift_ns": [0, 0]
            });
            check(&payload, &inputs, None);
            inputs[0] = source().slice(0, 0);
            check(&payload, &inputs, None);
        }
    }

    #[test]
    fn compact_and_legacy_fields_preserve_logical_shape() {
        let source = source();
        let mut payload = options();
        let run = |data: &Value, columns: &[Series]| {
            pldt_transform(columns, serde_json::from_value(data.clone()).unwrap())
        };
        let compact = run(&payload, std::slice::from_ref(&source)).unwrap();
        payload.as_object_mut().unwrap().remove("layout");
        let legacy = run(
            &payload,
            &[
                source.clone(),
                Series::new("offset".into(), [0]),
                Series::new("month".into(), [2]),
                Series::full_null("day".into(), 1, &DataType::Null),
            ],
        )
        .unwrap();
        assert!(compact.equals_missing(&legacy));
        let mut payload = options();
        payload["layout"]["slots"][0] = Value::Null;
        for size in [0, 2] {
            assert!(
                run(
                    &payload,
                    &[source.clone(), Series::new("offset".into(), vec![0; size])]
                )
                .is_err()
            );
        }
        payload["scalars"][0] = json!(false);
        assert!(run(&payload, &[source, Series::new("offset".into(), [0])]).is_err());
    }

    #[test]
    fn mask_companion_checks_shape_and_validity_at_execution() {
        let source = source();
        let mut payload = options();
        payload["layout"]["mask"] = json!(true);
        payload["policy"] = json!({
            "ambiguous": "mask", "nonexistent": "raise", "mask": [], "shift_ns": [0, 0]
        });
        for (scalar, mask, valid) in [
            (false, vec![Some(true), Some(false)], true),
            (true, vec![Some(true)], true),
            (false, vec![Some(true)], false),
            (true, vec![Some(true), Some(false)], false),
            (false, vec![Some(true), None], false),
        ] {
            payload["mask_scalar"] = json!(scalar);
            let inputs = [source.clone(), Series::new("choice".into(), mask)];
            let decode = || serde_json::from_value(payload.clone()).unwrap();
            assert!(
                output_field(&inputs.each_ref().map(|s| s.field().into_owned()), decode()).is_ok()
            );
            assert_eq!(pldt_transform(&inputs, decode()).is_ok(), valid);
        }
    }
}
