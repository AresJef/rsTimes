//! Host adapters around the shared pure fractional output plan.
use crate::parser::text::{CharacterRead, TextView};
use crate::strftime_plan::{Directives, Plan, SystemFormat};
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{
    PyAny, PyDateAccess, PyDateTime, PyDict, PyInt, PyList, PyString, PyTimeAccess, PyTuple,
    PyTzInfoAccess,
};

static STANDARD: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
pub(crate) fn standard(py: Python<'_>) -> PyResult<&Py<PyAny>> {
    crate::python_cache::get_or_prepare(&STANDARD, py, || {
        py.import("datetime")?
            .getattr("datetime")?
            .getattr("strftime")
            .map(Bound::unbind)
    })
}
#[pyclass(frozen, skip_from_py_object, name = "_StrftimeContext")]
pub(crate) struct Context {
    pub(crate) plan: Plan,
}
#[pymethods]
impl Context {
    fn native(&self) -> bool {
        self.plan.native()
    }
    fn modified(&self) -> bool {
        self.plan.modified()
    }
    fn plugin_data<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
        crate::py_serde::to_dict(py, &self.plan)
    }
}
#[pyfunction]
fn _strftime_prepare(format: &Bound<'_, PyAny>) -> PyResult<Context> {
    let format = format.cast::<PyString>().map_err(|_| {
        crate::error_context::type_error("format must be a string; an empty string is allowed")
    })?;
    let view = TextView::new(format);
    Ok(Context {
        plan: Plan::parse_points((0..view.len()).map(|index| CharacterRead::get(&view, index)))
            .map_err(crate::error_context::value_error)?,
    })
}

/// Host-only reconstruction; worker plans contain Rust-owned data exclusively.
pub(crate) fn system_format<'py>(
    py: Python<'py>,
    plan: &Plan,
    nanos: u32,
    digits: u8,
    date: [i64; 3],
) -> PyResult<Bound<'py, PyAny>> {
    let [year, month, day] = date;
    let iso = local_iso_year(year, month, day)?;
    python_format(py, plan.system_format(nanos, digits, Some(year), Some(iso)))
}

fn local_iso_year(year: i64, month: i64, day: i64) -> PyResult<i64> {
    if !(1..=12).contains(&month) {
        return Err(crate::error_context::value_error("month out of range"));
    }
    let ordinal = crate::calendar::checked_ordinal(year, month, day)
        .map_err(crate::error_context::overflow)?;
    Ok(crate::calendar_query::iso_at(year, ordinal)
        .map_err(crate::error_context::calendar_query_error)?[0])
}

fn python_format(py: Python<'_>, format: SystemFormat) -> PyResult<Bound<'_, PyAny>> {
    match format {
        SystemFormat::Utf8(text) => Ok(PyString::new(py, &text).into_any()),
        SystemFormat::Codepoints(points) => {
            crate::parser::text::unicode(py, &points).map(Bound::into_any)
        }
    }
}

fn has_surrogate(text: &Bound<'_, PyString>) -> bool {
    let view = TextView::new(text);
    view.as_ascii_str().is_none()
        && (0..view.len()).any(|i| char::from_u32(CharacterRead::get(&view, i)).is_none())
}

fn format_ordinary<'py>(
    value: &Bound<'py, PyDateTime>,
    format: &Bound<'py, PyAny>,
    points: impl Iterator<Item = u32> + Clone,
) -> PyResult<Bound<'py, PyAny>> {
    let py = value.py();
    let directives = Directives::scan(points.clone()).map_err(crate::error_context::value_error)?;
    let tz = value.get_tzinfo();
    if directives.native
        && tz.as_ref().is_none_or(|z| {
            crate::date_input::standard_fixed(z) || crate::host_zone::is_exact_zoneinfo(z)
        })
    {
        let rendered = Plan::render_native_streaming(
            points.clone(),
            crate::interop::datetime_parts(value),
            6,
            |code, out| {
                if let Some(zone) = &tz {
                    if code == b'z' {
                        if let Some(us) =
                            crate::epoch::offset_us(&crate::host_zone::utc_offset(value)?)?
                        {
                            Plan::write_offset(out, us);
                        }
                    } else {
                        let name = zone
                            .call_method1("tzname", (value,))
                            .map_err(crate::error_context::external)?;
                        if !name.is_none() {
                            let text = name.cast::<PyString>()?;
                            if has_surrogate(text) {
                                return Ok(false);
                            }
                            out.push_str(text.to_str()?);
                        }
                    }
                }
                Ok(true)
            },
            crate::error_context::value_error,
        )?;
        if let Some(text) = rendered {
            return Ok(PyString::new(py, &text).into_any());
        }
    }
    let prepared = if directives.rewrite {
        let year = i64::from(value.get_year());
        let iso_year = if directives.iso_year {
            local_iso_year(
                year,
                i64::from(value.get_month()),
                i64::from(value.get_day()),
            )?
        } else {
            year
        };
        let adjusted =
            Plan::system_format_points(points, value.get_microsecond() * 1000, 6, year, iso_year)
                .map_err(crate::error_context::value_error)?;
        python_format(py, adjusted)?
    } else {
        format.clone()
    };
    standard(py)?
        .bind(py)
        .call1((value, prepared))
        .map_err(crate::error_context::external)
}

// Only inspect stored integers within time.strftime's C int range. Leave
// validation and any user index conversions to the system formatter.
fn tuple_date(tuple: &Bound<'_, PyAny>) -> Option<[i64; 3]> {
    let [year, month, day, ..] = tuple.cast::<PyTuple>().ok()?.as_slice() else {
        return None;
    };
    let field = |item: &Bound<'_, PyAny>| {
        item.cast::<PyInt>()
            .ok()?
            .extract::<i32>()
            .ok()
            .map(i64::from)
    };
    Some([field(year)?, field(month)?, field(day)?])
}

pub(crate) fn _pydt_strftime<'py>(
    value: &Bound<'py, PyDateTime>,
    format: &Bound<'py, PyAny>,
    ordinary: bool,
) -> PyResult<Bound<'py, PyAny>> {
    let py = value.py();
    if ordinary
        && crate::pydt::is_exact(value)
        && let Ok(text) = format.cast::<PyString>()
    {
        let view = TextView::new(text);
        return format_ordinary(
            value,
            format,
            (0..view.len()).map(|i| CharacterRead::get(&view, i)),
        );
    }
    let context = _strftime_prepare(format)?;
    let tuple = value
        .call_method0("timetuple")
        .map_err(crate::error_context::external)?;
    let plan = &context.plan;
    let iso = plan.iso_year();
    let needs_date = iso || plan.calendar_year();
    let prepared = if needs_date || plan.modified() {
        let date = if needs_date { tuple_date(&tuple) } else { None };
        let iso_year = match date {
            Some([year, month @ 1..=12, day]) if iso => Some(local_iso_year(year, month, day)?),
            _ => None,
        };
        python_format(
            py,
            plan.system_format(
                value.get_microsecond() * 1000,
                6,
                date.map(|d| d[0]),
                iso_year,
            ),
        )?
    } else {
        format.clone()
    };
    py.import("rstimes.pydt")?
        .getattr("_format_tuple")?
        .call1((value, tuple, prepared))
        .map_err(crate::error_context::external)
}

pub(crate) fn fixed_carrier<'py>(
    py: Python<'py>,
    wall: i128,
    zone: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyDateTime>> {
    let fields = crate::parser::objects::wide_microsecond_fields(wall.div_euclid(1000))?;
    if !(1..=9999).contains(&fields[0]) {
        return Err(crate::error_context::overflow(
            "system strftime requires a Python date carrier in years 1 through 9999; use native numeric directives for wide years",
        ));
    }
    if !zone.is_none() {
        return crate::host_zone::wall_carrier(py, fields, zone);
    }
    PyDateTime::new(
        py,
        fields[0] as i32,
        fields[1] as u8,
        fields[2] as u8,
        fields[3] as u8,
        fields[4] as u8,
        fields[5] as u8,
        fields[6] as u32,
        None,
    )
}

#[pyfunction]
fn _pddt_strftime<'py>(
    py: Python<'py>,
    data: crate::pddt::InputBytes<'py>,
    unit: &str,
    zone: &Bound<'py, PyAny>,
    context: PyRef<'_, Context>,
) -> PyResult<(Bound<'py, PyList>, bool)> {
    render_index(py, data, unit, zone, &context.plan)
}

/// Missing rows retain the initial NaN. A valid empty string always overwrites it.
pub(crate) fn output_list(py: Python<'_>, rows: usize) -> PyResult<Bound<'_, PyList>> {
    let missing = pyo3::types::PyFloat::new(py, f64::NAN);
    PyList::new(py, std::iter::repeat_n(&missing, rows))
}

pub(crate) fn render_index<'py>(
    py: Python<'py>,
    data: crate::pddt::InputBytes<'py>,
    unit: &str,
    zone: &Bound<'py, PyAny>,
    plan: &Plan,
) -> PyResult<(Bound<'py, PyList>, bool)> {
    let data = data.as_slice()?;
    if !data.len().is_multiple_of(8) {
        return Err(crate::error_context::runtime("invalid date output buffer"));
    }
    let quantum = crate::epoch::parse_unit(unit)?.nanos();
    let digits = if unit == "ns" { 9 } else { 6 };
    let native = plan.native();
    let name_needed = native && plan.needs_name() && !zone.is_none();
    let fixed = if zone.is_none() {
        Some(0)
    } else if crate::date_input::standard_fixed(zone) {
        crate::date_input::fixed_offset(py, &crate::epoch::Zone::Object(zone.clone().unbind()))?
    } else if native
        && !name_needed
        && !plan.needs_offset()
        && !plan.needs_wall()
        && crate::date_input::whole_second_zone(py, zone)?
    {
        Some(0)
    } else {
        None
    };
    let mut text = String::new();
    let mut surrogate = false;
    let mut last = None;
    let cacheable = native && crate::host_zone::is_exact_zoneinfo(zone);
    let fixed_name = if fixed.is_some() && name_needed {
        Some(zone.call_method1("tzname", (py.None(),))?)
    } else {
        None
    };
    if native && let Some(offset) = fixed {
        let name = fixed_name
            .as_ref()
            .map(|s| s.cast::<PyString>())
            .transpose()?;
        if !name.is_some_and(has_surrogate) {
            let offset = (!zone.is_none()).then_some(offset);
            let name = name.map(|s| s.to_str()).transpose()?;
            let values = crate::pddt::format_fixed(py, data, quantum, digits, plan, offset, name)?;
            return Ok((values, false));
        }
    }
    let out = output_list(py, data.len() / 8)?;
    for (row, raw) in data.as_chunks::<8>().0.iter().enumerate() {
        let tick = i64::from_ne_bytes(*raw);
        if tick == i64::MIN {
            continue;
        }
        let ns = i128::from(tick) * quantum;
        let result = (|| -> PyResult<()> {
            let second = ns.div_euclid(1_000_000_000);
            let mut carrier = None;
            let (offset, name) = if let Some(offset) = fixed {
                (offset, fixed_name.as_ref())
            } else {
                if !cacheable || last.as_ref().is_none_or(|(key, _, _)| *key != second) {
                    let (local, offset, _) = crate::host_zone::utc_local(ns, zone)?;
                    let name = if name_needed {
                        Some(
                            zone.call_method1("tzname", (&local,))
                                .map_err(crate::error_context::external)?,
                        )
                    } else {
                        None
                    };
                    carrier = Some(local);
                    last = Some((second, offset, name));
                }
                let (_, offset, name) = last
                    .as_ref()
                    .ok_or_else(|| crate::error_context::runtime("missing local offset"))?;
                (*offset, name.as_ref())
            };
            let wall = ns + i128::from(offset) * 1000;
            let name = name
                .filter(|v| !v.is_none())
                .map(|v| v.cast::<PyString>())
                .transpose()?;
            if native {
                let offset = (!zone.is_none()).then_some(offset);
                if let Some(label) = name.filter(|s| has_surrogate(s)) {
                    let view = TextView::new(label);
                    let points: Vec<_> = (0..view.len())
                        .map(|i| CharacterRead::get(&view, i))
                        .collect();
                    let rendered = plan
                        .render_with_name_points(wall, digits, offset, &points)
                        .map_err(crate::error_context::calendar_query_error)?;
                    surrogate = true;
                    return out.set_item(row, crate::parser::text::unicode(py, &rendered)?);
                }
                plan.render_into(
                    wall,
                    digits,
                    offset,
                    name.map(|s| s.to_str()).transpose()?,
                    &mut text,
                )
                .map_err(crate::error_context::calendar_query_error)?;
                return out.set_item(row, text.as_str());
            }
            let local = match carrier {
                Some(local) => local,
                None => fixed_carrier(py, wall, zone)?,
            };
            let [y, m, d, ..] = crate::interop::datetime_parts(&local);
            let format = system_format(
                py,
                plan,
                wall.rem_euclid(1_000_000_000) as u32,
                digits,
                [y, m, d],
            )?;
            let value = standard(py)?
                .bind(py)
                .call1((local, format))
                .map_err(crate::error_context::external)?;
            surrogate |= has_surrogate(value.cast::<PyString>()?);
            out.set_item(row, value)
        })();
        result.map_err(|e| {
            crate::error_context::location(py, e, "Pddt.strftime", &format!("data[{row}]"))
        })?;
    }
    Ok((out, surrogate))
}
pub(crate) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(_strftime_prepare, module)?)?;
    module.add_function(wrap_pyfunction!(_pddt_strftime, module)?)
}
