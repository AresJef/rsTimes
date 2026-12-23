//! Checked resolution changes over owned, initialized int64 date buffers.

use pyo3::buffer::PyBuffer;
use pyo3::exceptions::PyBufferError;
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyByteArray, PyBytes, PyType};

static ARRAY_TYPE: PyOnceLock<Py<PyType>> = PyOnceLock::new();

/// Captured at the old snapshot point, before any later Python argument runs.
/// Geometry cannot change and the exact bytes owner is genuinely immutable.
#[pyclass(frozen, skip_from_py_object, name = "_PddtTicks")]
struct TickSpan {
    owner: Py<PyBytes>,
    start: usize,
    end: usize,
}

/// Both forms own immutable bytes through the kernel's last read. A span never
/// constructs an immutable Rust slice over a writable ndarray or PyBuffer.
pub(crate) struct InputBytes<'py> {
    owner: Bound<'py, PyBytes>,
    start: usize,
    end: usize,
}
impl<'a, 'py> FromPyObject<'a, 'py> for InputBytes<'py> {
    type Error = PyErr;
    fn extract(value: Borrowed<'a, 'py, PyAny>) -> PyResult<Self> {
        if let Ok(bytes) = value.cast::<PyBytes>() {
            return Ok(Self {
                owner: bytes.to_owned(),
                start: 0,
                end: bytes.as_bytes().len(),
            });
        }
        let span = value.cast::<TickSpan>()?.borrow();
        Ok(Self {
            owner: span.owner.bind(value.py()).clone(),
            start: span.start,
            end: span.end,
        })
    }
}
impl InputBytes<'_> {
    #[inline]
    pub(crate) fn as_slice(&self) -> PyResult<&[u8]> {
        self.owner
            .as_bytes()
            .get(self.start..self.end)
            .ok_or_else(|| {
                crate::error_context::runtime("captured date bytes exceed their immutable owner")
            })
    }
}

/// Capture a column before evaluating any later Python argument. Only exact
/// NumPy arrays may bypass their actual tobytes protocol.
pub(crate) fn snapshot_ticks<'py>(data: &Bound<'py, PyAny>) -> PyResult<InputBytes<'py>> {
    let py = data.py();
    let snapshot = || -> PyResult<InputBytes<'py>> {
        let owner = data
            .call_method0(pyo3::intern!(py, "tobytes"))
            .map_err(crate::error_context::external)?
            .cast_into::<PyBytes>()?;
        Ok(InputBytes {
            start: 0,
            end: owner.as_bytes().len(),
            owner,
        })
    };
    let kind = ARRAY_TYPE
        .get(py)
        .ok_or_else(|| crate::error_context::runtime("NumPy date buffer type is unavailable"))?
        .bind(py);
    if !data.get_type().is(kind) {
        return snapshot();
    }
    let dtype = data.getattr(pyo3::intern!(py, "dtype"))?;
    if !dtype.getattr(pyo3::intern!(py, "isnative"))?.is_truthy()? {
        return snapshot();
    }
    let view;
    let data = if matches!(
        dtype
            .getattr(pyo3::intern!(py, "kind"))?
            .extract::<char>()?,
        'M' | 'm' | 'f' | 'u'
    ) && dtype
        .getattr(pyo3::intern!(py, "itemsize"))?
        .extract::<usize>()?
        == 8
    {
        view = data.call_method1(pyo3::intern!(py, "view"), (pyo3::intern!(py, "int64"),))?;
        &view
    } else {
        data
    };
    let buffer = match PyBuffer::<i64>::get(data) {
        Ok(buffer) => buffer,
        Err(error) if error.is_instance_of::<PyBufferError>(py) => return snapshot(),
        Err(error) => return Err(error),
    };
    if buffer.dimensions() != 1
        || !buffer.readonly()
        || buffer.len_bytes() == 0
        || buffer.as_slice(py).is_none()
    {
        return snapshot();
    }
    // The exact ndarray type was proved above. Start at its real base rather
    // than cloning and testing the same array again; retain the full proof.
    let mut owner = data.getattr(pyo3::intern!(py, "base"))?;
    while owner.get_type().is(kind) {
        owner = owner.getattr(pyo3::intern!(py, "base"))?;
    }
    if !owner.is_exact_instance_of::<PyBytes>() {
        return snapshot();
    }
    let owner = owner.cast_into::<PyBytes>()?;
    let Some(start) = (buffer.buf_ptr() as usize).checked_sub(owner.as_bytes().as_ptr() as usize)
    else {
        return snapshot();
    };
    let Some(end) = start
        .checked_add(buffer.len_bytes())
        .filter(|end| *end <= owner.as_bytes().len())
    else {
        return snapshot();
    };
    Ok(InputBytes { owner, start, end })
}

impl InputBytes<'_> {
    fn into_span(self) -> TickSpan {
        TickSpan {
            owner: self.owner.unbind(),
            start: self.start,
            end: self.end,
        }
    }
}

#[pyfunction]
fn _pddt_data<'py>(data: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let input = snapshot_ticks(data)?;
    if input.start == 0 && input.end == input.owner.as_bytes().len() {
        return Ok(input.owner.into_any());
    }
    Ok(Bound::new(data.py(), input.into_span())?.into_any())
}

/// Frozen operands hold owners only. Resolve slices before detaching and
/// keep this value alive until the last native read.
pub(crate) struct OwnedTicks {
    ticks: TickSpan,
    mask: Option<Py<PyBytes>>,
}

impl OwnedTicks {
    #[allow(
        dead_code,
        reason = "W2B operands will consume this constructor. Remove at S3-INT."
    )]
    pub(crate) fn new(input: InputBytes<'_>, mask: Option<Py<PyBytes>>) -> PyResult<Self> {
        let size = input.as_slice()?.len();
        if !size.is_multiple_of(8)
            || mask
                .as_ref()
                .is_some_and(|m| m.bind(input.owner.py()).as_bytes().len() != size / 8)
        {
            return Err(crate::error_context::value_error(
                "invalid operand buffer or mask length",
            ));
        }
        Ok(Self {
            ticks: input.into_span(),
            mask,
        })
    }

    #[allow(
        dead_code,
        reason = "W2B operands will borrow before detach. Remove at S3-INT."
    )]
    pub(crate) fn slices<'a>(&'a self, py: Python<'a>) -> (&'a [u8], Option<&'a [u8]>) {
        // new validated the immutable span and no field is externally mutable.
        let bytes = self.ticks.owner.bind(py).as_bytes();
        (
            &bytes[self.ticks.start..self.ticks.end],
            self.mask.as_ref().map(|m| m.bind(py).as_bytes()),
        )
    }
}

/// One private pair per output column, including all-valid columns. Neither
/// buffer escapes until both zero-initialized allocations and the fill succeed.
#[allow(
    dead_code,
    reason = "W2A queries and exports will fill nullable columns. Remove at S3-INT."
)]
pub(crate) fn integer_column<'py>(
    py: Python<'py>,
    rows: usize,
    width: usize,
    fill: impl FnOnce(&mut [u8], &mut [u8]) -> PyResult<()>,
) -> PyResult<(Bound<'py, PyByteArray>, Bound<'py, PyByteArray>)> {
    let size = rows
        .checked_mul(width)
        .filter(|&size| matches!(width, 1 | 2 | 4 | 8) && size <= isize::MAX as usize)
        .ok_or_else(|| crate::error_context::overflow("invalid integer column size"))?;
    let mut mask = None;
    let data = PyByteArray::new_with(py, size, |data| {
        mask = Some(PyByteArray::new_with(py, rows, |missing| {
            fill(data, missing)
        })?);
        Ok(())
    })?;
    Ok((
        data,
        mask.ok_or_else(|| crate::error_context::runtime("missing integer column mask"))?,
    ))
}

/// Change an immutable tick snapshot without Python scalars in the loop.
#[pyfunction]
#[pyo3(signature=(data, source_unit, target_unit, round_ok, entry, multiplier=1))]
fn _pddt_rescale<'py>(
    py: Python<'py>,
    data: InputBytes<'py>,
    source_unit: &str,
    target_unit: &str,
    round_ok: bool,
    entry: &str,
    multiplier: i64,
) -> PyResult<Bound<'py, PyBytes>> {
    let data = data.as_slice()?;
    let source = crate::epoch::parse_unit(source_unit)?.nanos();
    let target = crate::epoch::parse_unit(target_unit)?.nanos();
    if !data.len().is_multiple_of(8) || multiplier < 1 {
        return Err(crate::error_context::value_error(
            "invalid date buffer or dtype multiplier",
        ));
    }
    let scale = source
        .checked_mul(i128::from(multiplier))
        .ok_or_else(|| crate::error_context::overflow("date unit multiplier is too large"))?;
    let factor = crate::precision::TickScale::new(scale, target);
    use crate::precision::TickError;
    enum RescaleError {
        Overflow,
        Tick(usize, TickError),
    }
    PyBytes::new_with(py, data.len(), |output| {
        let fill = || {
            for (index, (input, output)) in data
                .as_chunks::<8>()
                .0
                .iter()
                .zip(output.as_chunks_mut::<8>().0)
                .enumerate()
            {
                let tick = i64::from_ne_bytes(*input);
                let value = if tick == i64::MIN {
                    tick
                } else {
                    let converted = if let Some(factor) = factor {
                        factor.convert(tick, round_ok)
                    } else {
                        let nanos = i128::from(tick)
                            .checked_mul(scale)
                            .ok_or(RescaleError::Overflow)?;
                        crate::precision::epoch_tick(nanos, target, round_ok)
                    };
                    match converted {
                        Ok(i64::MIN) => return Err(RescaleError::Tick(index, TickError::Capacity)),
                        Ok(value) => value,
                        Err(error) => return Err(RescaleError::Tick(index, error)),
                    }
                };
                *output = value.to_ne_bytes();
            }
            Ok(())
        };
        run_native(py, data.len(), fill).map_err(|error| {
            let (index, error) = match error {
                RescaleError::Overflow => {
                    return crate::error_context::overflow("date unit conversion overflow");
                }
                RescaleError::Tick(index, TickError::Precision) => (index,
                    crate::error_context::value_error(
                        "cannot preserve the date at this unit; choose a finer unit or explicitly allow rounding",
                    )),
                RescaleError::Tick(index, TickError::Capacity) => (index,
                    crate::error_context::overflow(
                        "date is outside the requested unit range; choose a coarser unit",
                    )),
            };
            crate::error_context::location(py, error, entry, &format!("data[{index}]"))
        })
    })
}

/// Keep tiny loops attached. Large fills only receive native fields and
/// immutable input slices or exclusive, unpublished output storage.
#[inline]
pub(super) fn run_native<T: Send>(
    py: Python<'_>,
    input_bytes: usize,
    run: impl FnOnce() -> T + Send,
) -> T {
    if input_bytes >= 16_384 * 8 {
        py.detach(run)
    } else {
        run()
    }
}

/// Register the small buffer boundary without changing scalar parser semantics.
pub(super) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    let py = module.py();
    let kind = py
        .import("numpy")?
        .getattr("ndarray")?
        .cast_into::<PyType>()?
        .unbind();
    let _ = ARRAY_TYPE.set(py, kind);
    module.add_class::<TickSpan>()?;
    module.add_function(wrap_pyfunction!(_pddt_data, module)?)?;
    module.add_function(wrap_pyfunction!(_pddt_rescale, module)?)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn frozen_operand_outlives_input_and_detaches() -> PyResult<()> {
        Python::initialize();
        Python::attach(|py| {
            let input = || InputBytes {
                owner: PyBytes::new(py, &[7; 18]),
                start: 1,
                end: 17,
            };
            let owned = OwnedTicks::new(input(), Some(PyBytes::new(py, &[0, 1]).unbind()))?;
            let (ticks, mask) = owned.slices(py);
            py.detach(|| {
                assert_eq!(ticks, &[7; 16]);
                assert_eq!(mask, Some([0, 1].as_slice()));
            });
            assert!(OwnedTicks::new(input(), None)?.slices(py).1.is_none());
            assert!(OwnedTicks::new(input(), Some(PyBytes::new(py, &[0]).unbind())).is_err());
            for end in [0, 16, 19] {
                assert!(OwnedTicks::new(InputBytes { end, ..input() }, None).is_err());
            }
            Ok(())
        })
    }

    #[test]
    fn private_columns_are_zeroed_and_fail_atomically() -> PyResult<()> {
        Python::initialize();
        Python::attach(|py| {
            for rows in [0, 1, 4] {
                for width in [1, 2, 4, 8] {
                    let (data, mask) = integer_column(py, rows, width, |data, mask| {
                        assert_eq!(data, vec![0; rows * width]);
                        assert_eq!(mask, vec![0; rows]);
                        data.fill(7);
                        Ok(())
                    })?;
                    let (other, valid) = integer_column(py, rows, width, |_, _| Ok(()))?;
                    assert!(!data.is(&other) && !mask.is(&valid) && !data.is(&mask));
                    assert_eq!(data.to_vec(), vec![7; rows * width]);
                    assert_eq!(mask.to_vec(), vec![0; rows]);
                }
            }
            assert!(integer_column(py, usize::MAX, 8, |_, _| Ok(())).is_err());
            assert!(integer_column(py, 1, 0, |_, _| Ok(())).is_err());
            assert!(
                integer_column(py, 2, 4, |data, mask| {
                    data[0] = 1;
                    mask[1] = 1;
                    Err(PyBufferError::new_err("failed fill"))
                })
                .is_err()
            );
            Ok(())
        })
    }
}
