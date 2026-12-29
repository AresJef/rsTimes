//! Native date/clock pieces, exact positional shape, and one final composition.
use super::finish::PythonFailure;
use super::finish::{Failure, Kind};
use super::zones::{Context, PolicyContext, prepare_host_zone};
use crate::batch_shape::Column;
use crate::date_parts::Reader;
use crate::parser::text::UNICODE;
use rstimes_polars::combine::*;
const NS_DAY: i128 = 86_400_000_000_000;

#[pyclass(skip_from_py_object, name = "_PldtParts")]
struct HostParts(Option<Parts>);

impl HostParts {
    fn new(parts: Parts) -> Self {
        Self(Some(parts))
    }

    fn consumed() -> PyErr {
        crate::error_context::runtime("prepared combine input has already been consumed")
    }
}
use crate::epoch::Zone as HostZone;
use polars::prelude::*;
use pyo3::prelude::*;
use pyo3::types::PyDict;
use pyo3_polars::PySeries;
#[pymethods]
impl HostParts {
    /// Owned clock values and zone IDs remain ordinary native Expr operands.
    fn expression<'py>(
        &self,
        py: Python<'py>,
    ) -> PyResult<(PySeries, PySeries, Bound<'py, PyDict>)> {
        let parts = self.0.as_ref().ok_or_else(Self::consumed)?;
        let (values, scalar) = match &parts.values {
            Column::Scalar(value) => (std::slice::from_ref(value), true),
            Column::Values(values) => (values.as_slice(), false),
        };
        let mut clocks = super::finish::column_buffer(values.len())?;
        let mut ids = super::finish::column_buffer(values.len())?;
        for value in values {
            clocks.push(
                value
                    .map(|value| {
                        i64::try_from(value.value)
                            .map_err(|_| crate::error_context::overflow("clock exceeds one day"))
                    })
                    .transpose()?,
            );
            ids.push(
                value
                    .map(|value| {
                        u32::try_from(value.zone).map_err(|_| {
                            crate::error_context::overflow("too many distinct source zones")
                        })
                    })
                    .transpose()?,
            );
        }
        let mut snapshots = super::finish::column_buffer(parts.zones.len())?;
        snapshots.extend(parts.zones.iter().map(SourceZone::snapshot));
        let declared = if let Some(declared) = parts.declared {
            Some(declared)
        } else {
            let mut keys = super::finish::column_buffer(parts.zones.len())?;
            for zone in &parts.zones {
                keys.push(source_key(zone).map_err(|error| error.python(py, "Pldt.combine"))?);
            }
            let mut selected = None;
            for value in values.iter().flatten() {
                let current = keys
                    .get(value.zone)
                    .ok_or_else(|| crate::error_context::runtime("clock source zone was lost"))?;
                if selected.is_some_and(|previous: usize| keys[previous] != *current) {
                    return Err(crate::error_context::value_error(
                        "a concrete clock collection with different source timezones needs an explicit tz for Expr output",
                    ));
                }
                selected = Some(value.zone);
            }
            selected
        };
        let prepared = Prepared::new(snapshots, parts.nano, scalar, declared);
        let kwargs = crate::py_serde::to_dict(py, &prepared)?;
        Ok((
            PySeries(
                Int64Chunked::from_iter_options("clock".into(), clocks.into_iter()).into_series(),
            ),
            PySeries(
                UInt32Chunked::from_iter_options("zone".into(), ids.into_iter()).into_series(),
            ),
            kwargs,
        ))
    }
}
fn host_zone(py: Python<'_>, zone: &HostZone) -> PyResult<SourceZone> {
    if matches!(zone, HostZone::Naive) {
        return Ok(SourceZone::Naive);
    }
    if let Some(offset) = crate::date_input::fixed_offset(py, zone)? {
        return Ok(SourceZone::Offset(offset));
    }
    match zone {
        HostZone::Naive => Ok(SourceZone::Naive),
        HostZone::Offset(value) => Ok(SourceZone::Offset(*value)),
        HostZone::Object(value) => prepare_host_zone(value.bind(py)).map(SourceZone::Region),
    }
}
#[pyfunction]
#[pyo3(signature=(data,resolver,clock,column,keep_zone))]
fn _pldt_parts_objects(
    data: &Bound<'_, PyAny>,
    resolver: &Bound<'_, PyAny>,
    clock: bool,
    column: bool,
    keep_zone: bool,
) -> PyResult<HostParts> {
    let py = data.py();
    let parameter = if clock { "time" } else { "date" };
    let scalar = !column
        && (crate::numeric_epoch::scalar(data)? || data.is_instance_of::<pyo3::types::PyTime>());
    let mut reader = Reader::new(clock, resolver)?;
    let today = scalar && data.is_none() && !clock;
    let mut values = Vec::new();
    let piece = |value: crate::date_parts::Piece| Piece {
        value: value.value,
        zone: value.zone,
    };
    if scalar {
        values.push(if data.is_none() {
            Some(Piece { value: 0, zone: 0 })
        } else {
            reader
                .read(data)
                .map_err(|error| {
                    crate::error_context::argument(py, error, "Pldt.combine", parameter, data)
                })?
                .map(piece)
        });
    } else {
        for (row, value) in data
            .try_iter()
            .map_err(crate::error_context::external)?
            .enumerate()
        {
            let value = value
                .map_err(crate::error_context::external)
                .map_err(|error| {
                    crate::error_context::item(
                        py,
                        error,
                        "Pldt.combine",
                        parameter,
                        row,
                        None,
                        true,
                    )
                })?;
            super::finish::reserve_item(&mut values)?;
            values.push(
                reader
                    .read(&value)
                    .map_err(|error| {
                        crate::error_context::item(
                            py,
                            error,
                            "Pldt.combine",
                            parameter,
                            row,
                            Some(&value),
                            false,
                        )
                    })?
                    .map(piece),
            );
        }
    }
    let declared = if clock && scalar {
        values[0].map(|value| value.zone)
    } else {
        None
    };
    let mut zones = super::finish::column_buffer(if clock && keep_zone {
        reader.zones.len()
    } else {
        1
    })?;
    if clock && keep_zone {
        for zone in &reader.zones {
            zones.push(host_zone(py, zone)?);
        }
    } else {
        for value in values.iter_mut().flatten() {
            value.zone = 0;
        }
        zones.push(SourceZone::Naive);
    }
    let mut result = Parts::new(
        scalar,
        values,
        zones,
        if keep_zone { declared } else { None },
    )
    .map_err(|error| error.python(py, "Pldt.combine"))?;
    result.today = today;
    Ok(HostParts::new(result))
}
#[pyfunction]
fn _pldt_parts_time(py: Python<'_>, physical: PySeries) -> PyResult<HostParts> {
    py.detach(|| time_parts(&physical.0, false))
        .map(HostParts::new)
        .map_err(|error| error.python(py, "Pldt.combine"))
}

#[pyfunction]
fn _pldt_parts_column(
    py: Python<'_>,
    source: PySeries,
    clock: bool,
    keep_zone: bool,
) -> PyResult<HostParts> {
    py.detach(|| native_parts(&source.0, clock, false, keep_zone, UNICODE))
        .map(HostParts::new)
        .map_err(|error| error.python(py, "Pldt.combine"))
}
#[pyfunction]
#[expect(
    clippy::too_many_arguments,
    reason = "Real sentinel date buffer with local source metadata"
)]
fn _pldt_parts_buffer(
    py: Python<'_>,
    source: PySeries,
    clock: bool,
    code: i32,
    multiplier: i32,
    source_zone: Option<PyRef<'_, Context>>,
    offset_us: Option<i64>,
    keep_zone: bool,
) -> PyResult<HostParts> {
    let mut zones = vec![SourceZone::Naive];
    let id = if clock && keep_zone {
        if let Some(zone) = source_zone.as_ref() {
            zones.push(SourceZone::Region(zone.value.clone()));
            1
        } else if let Some(offset) = offset_us {
            zones.push(SourceZone::Offset(offset));
            1
        } else {
            0
        }
    } else {
        0
    };
    let mut values = super::finish::column_buffer(source.0.len())?;
    for (row, value) in source
        .0
        .i64()
        .map_err(|error| crate::error_context::type_error(error.to_string()))?
        .iter()
        .enumerate()
    {
        let Some(value) = value.filter(|value| *value != i64::MIN) else {
            values.push(None);
            continue;
        };
        let mut ns = super::decode_numpy_ticks(value, code, multiplier)?.nanos;
        ns = if let Some(zone) = source_zone.as_ref() {
            zone.value
                .wall(ns)
                .map_err(|error| Failure::from(error).at(row).python(py, "Pldt.combine"))?
        } else {
            ns + i128::from(offset_us.unwrap_or(0)) * 1000
        };
        values.push(Some(Piece {
            value: if clock {
                ns.rem_euclid(NS_DAY)
            } else {
                ns.div_euclid(NS_DAY)
            },
            zone: id,
        }));
    }
    Parts::new(false, values, zones, (id != 0).then_some(id))
        .map(HostParts::new)
        .map_err(|error| error.python(py, "Pldt.combine"))
}

#[pyfunction]
#[expect(
    clippy::too_many_arguments,
    reason = "Prepared date/clock pieces, lazy local date and final schema"
)]
#[pyo3(signature=(date,time,target,local,size,unit,tz,policy,name))]
fn _pldt_combine<'py>(
    py: Python<'py>,
    mut date: PyRefMut<'_, HostParts>,
    mut time: PyRefMut<'_, HostParts>,
    target: &Bound<'py, PyAny>,
    local: &Bound<'py, PyAny>,
    size: Option<usize>,
    unit: Option<&str>,
    tz: Option<PyRef<'_, Context>>,
    policy: PyRef<'_, PolicyContext>,
    #[pyo3(from_py_with = super::input::column_name)] name: &str,
) -> PyResult<Bound<'py, PyAny>> {
    let requested = super::input::selected(unit)?;
    let zone = tz.as_ref().map(|zone| &zone.value);
    let policy = &policy.value;
    // Transfer both single-use buffers and release Python borrows before callbacks.
    let days = date.0.take().ok_or_else(HostParts::consumed)?;
    let clocks = time.0.take().ok_or_else(HostParts::consumed)?;
    drop((date, time));
    let (date, time) = (days, clocks);
    if !date.today {
        let result = py
            .detach(|| {
                calculate(
                    date,
                    time,
                    size,
                    name.into(),
                    requested,
                    zone,
                    policy,
                    || {
                        Err(Failure::new(
                            Kind::Runtime,
                            "explicit date unexpectedly requested the local day",
                        ))
                    },
                )
            })
            .map_err(|error| error.python(py, "Pldt.combine"))?;
        return super::export(py, &result, target);
    }
    let mut external = None;
    let result = calculate(
        date,
        time,
        size,
        name.into(),
        requested,
        zone,
        policy,
        || {
            (|| -> PyResult<i128> {
                let raw = local.call0()?;
                let zone = prepare_host_zone(&raw)?;
                let instant = crate::clock::system_nanos(std::time::SystemTime::now());
                zone.wall(instant)
                    .map(|value| value.div_euclid(NS_DAY))
                    .map_err(|error| Failure::from(error).python(py, "Pldt.combine"))
            })()
            .map_err(|error| {
                external = Some(error);
                Failure::new(Kind::Runtime, "local date preparation failed")
            })
        },
    );
    if let Some(error) = external {
        return Err(error);
    }
    let result = result.map_err(|error| error.python(py, "Pldt.combine"))?;
    super::export(py, &result, target)
}
pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(_pldt_parts_objects, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_parts_column, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_parts_time, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_parts_buffer, module)?)?;
    module.add_function(wrap_pyfunction!(_pldt_combine, module)?)
}
