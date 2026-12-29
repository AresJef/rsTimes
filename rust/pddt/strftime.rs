//! Batch native rows with constant zone metadata into a shared UTF-8 buffer.
use super::{buffer::run_native, common::NS_DAY};
use crate::parser::text::{CharacterRead, TextView};
use crate::strftime_plan::Plan;
use pyo3::prelude::*;
use pyo3::types::{PyList, PyString};
use std::collections::VecDeque;
use std::sync::{Arc, Mutex};

// FIFO, at most 32 plans of at most 256 source code points. Plan nodes
// contain only syntax, with at most one node per input point.
const MAX_PLANS: usize = 32;
const MAX_POINTS: usize = 256;
type Plans = VecDeque<(Box<[u32]>, Arc<Plan>)>;
static PLANS: Mutex<Plans> = Mutex::new(VecDeque::new());

fn plan(format: &Bound<'_, PyString>) -> PyResult<Arc<Plan>> {
    let view = TextView::new(format);
    let points = (0..view.len()).map(|i| CharacterRead::get(&view, i));
    if view.len() > MAX_POINTS {
        return Plan::parse_points(points)
            .map(Arc::new)
            .map_err(crate::error_context::value_error);
    }
    let mut key = [0; MAX_POINTS];
    let key = &mut key[..view.len()];
    for (slot, point) in key.iter_mut().zip(points) {
        *slot = point;
    }
    let lookup = |plans: &Plans| {
        plans
            .iter()
            .find(|(stored, _)| stored.as_ref() == key)
            .map(|(_, plan)| Arc::clone(plan))
    };
    if let Some(plan) = lookup(&PLANS.lock().unwrap_or_else(|e| e.into_inner())) {
        return Ok(plan);
    }
    // Parse outside the lock, publishing only successful, pure Rust plans.
    let parsed = Arc::new(
        Plan::parse_points(key.iter().copied()).map_err(crate::error_context::value_error)?,
    );
    let mut plans = PLANS.lock().unwrap_or_else(|e| e.into_inner());
    if let Some(plan) = lookup(&plans) {
        return Ok(plan);
    }
    if plans.len() == MAX_PLANS {
        plans.pop_front();
    }
    plans.push_back((Box::from(&*key), Arc::clone(&parsed)));
    Ok(parsed)
}

#[pyfunction]
fn _pddt_strftime_index<'py>(
    index: &Bound<'py, PyAny>,
    format: &Bound<'py, PyString>,
) -> PyResult<(Bound<'py, PyList>, bool)> {
    let plan = plan(format)?;
    let source = super::common::Snapshot::read(index)?;
    crate::strftime_output::render_index(
        index.py(),
        source.data,
        source.unit.to_str()?,
        &source.zone,
        &plan,
    )
}

pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(_pddt_strftime_index, module)?)
}

/// Each offset marks the end of a distinct run. Missing and empty text differ.
struct Run {
    end: Option<usize>,
    count: usize,
}

pub(crate) fn format_fixed<'py>(
    py: Python<'py>,
    data: &[u8],
    quantum: i128,
    digits: u8,
    plan: &Plan,
    offset: Option<i64>,
    name: Option<&str>,
) -> PyResult<Bound<'py, PyList>> {
    let delta = i128::from(offset.unwrap_or_default()) * 1000;
    let day_only = !plan.needs_clock();
    let name = name.map(str::to_owned);
    let (text, runs) = run_native(py, data.len(), || {
        let mut text = String::new();
        let mut runs: Vec<Run> = Vec::new();
        let mut last_day = None;
        for (row, raw) in data.as_chunks::<8>().0.iter().enumerate() {
            let tick = i64::from_ne_bytes(*raw);
            if tick == i64::MIN {
                last_day = None;
                runs.try_reserve(1).map_err(|_| None)?;
                runs.push(Run {
                    end: None,
                    count: 1,
                });
                continue;
            }
            let wall = i128::from(tick) * quantum + delta;
            if day_only {
                let day = wall.div_euclid(NS_DAY);
                if last_day == Some(day)
                    && let Some(run) = runs.last_mut()
                {
                    run.count += 1;
                    continue;
                }
                last_day = Some(day);
            }
            plan.render_append(wall, digits, offset, name.as_deref(), &mut text)
                .map_err(|e| Some((row, e)))?;
            runs.try_reserve(1).map_err(|_| None)?;
            runs.push(Run {
                end: Some(text.len()),
                count: 1,
            });
        }
        Ok((text, runs))
    })
    .map_err(|failure| {
        let Some((row, error)) = failure else {
            return pyo3::exceptions::PyMemoryError::new_err("cannot grow formatted date runs");
        };
        crate::error_context::location(
            py,
            crate::error_context::calendar_query_error(error),
            "Pddt.strftime",
            &format!("data[{row}]"),
        )
    })?;

    let out = crate::strftime_output::output_list(py, data.len() / 8)?;
    let mut row = 0;
    let mut start = 0;
    for run in runs {
        if let Some(end) = run.end {
            // Both offsets came from String::len() after complete UTF-8 writes.
            let value = PyString::new(py, &text[start..end]);
            for _ in 0..run.count {
                out.set_item(row, &value)?;
                row += 1;
            }
            start = end;
        } else {
            row += run.count;
        }
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn cache_limits_preserve_retained_plans_and_bypass_long_formats() -> PyResult<()> {
        Python::initialize();
        Python::attach(|py| {
            let format = PyString::new(py, "stored %Y");
            let retained = plan(&format)?;
            assert!(Arc::ptr_eq(&retained, &plan(&format)?));
            let long = PyString::new(py, &"🌏".repeat(MAX_POINTS + 1));
            assert!(!Arc::ptr_eq(&plan(&long)?, &plan(&long)?));
            for index in 0..MAX_PLANS {
                plan(&PyString::new(py, &format!("{index} %m")))?;
            }
            assert!(!Arc::ptr_eq(&retained, &plan(&format)?));
            assert!(retained.native());
            let plans = PLANS.lock().unwrap_or_else(|error| error.into_inner());
            assert_eq!(plans.len(), MAX_PLANS);
            assert!(plans.iter().all(|(key, _)| key.len() <= MAX_POINTS));
            Ok(())
        })
    }
}
