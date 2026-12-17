//! Batch native rows with constant zone metadata into a shared UTF-8 buffer.
use super::{buffer::run_native, common::NS_DAY};
use crate::strftime_plan::Plan;
use pyo3::prelude::*;
use pyo3::types::{PyList, PyString};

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
                .map_err(|e| (row, e))?;
            runs.push(Run {
                end: Some(text.len()),
                count: 1,
            });
        }
        Ok((text, runs))
    })
    .map_err(|(row, error)| {
        crate::error_context::location(
            py,
            crate::error_context::calendar_query_error(error),
            "Pddt.strftime",
            &format!("data[{row}]"),
        )
    })?;

    let out = PyList::empty(py);
    let mut start = 0;
    for run in runs {
        if let Some(end) = run.end {
            // Both offsets came from String::len() after complete UTF-8 writes.
            let value = PyString::new(py, &text[start..end]);
            for _ in 0..run.count {
                out.append(&value)?;
            }
            start = end;
        } else {
            out.append(f64::NAN)?;
        }
    }
    Ok(out)
}
