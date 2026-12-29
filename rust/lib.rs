//! Thin PyO3 host extension built on `rstimes-core` and `rstimes-polars`.
//!
//! The host adapts Python inputs, results and exceptions for Delta, Parser,
//! Configs, Pydt, Pddt and Pldt. It also exports Polars Expr plugins whose
//! workers operate on native data without calling Python.
//!
//! Targets 64-bit CPython 3.13 through 3.15 and free-threaded CPython 3.14t
//! and 3.15t. The Rust implementation is internal to the Python package.

#![deny(missing_docs)]

#[cfg(not(target_pointer_width = "64"))]
compile_error!(
    "rsTimes requires a 64-bit Python interpreter and target; 32-bit builds are unsupported."
);

#[cfg(not(Py_3_13))]
compile_error!("rsTimes requires 64-bit CPython 3.13 or later.");

#[cfg(all(Py_GIL_DISABLED, not(Py_3_14)))]
compile_error!(
    "rsTimes requires free-threaded CPython 3.14t or later. Experimental 3.13t is unsupported."
);

#[cfg(any(PyPy, GraalPy, RustPython, Py_LIMITED_API))]
compile_error!("rsTimes requires a version-specific CPython ABI without the limited API.");

use pyo3::prelude::*;

// Shared kernel imports
use rstimes_core::batch_shape;
use rstimes_core::boundary_count;
use rstimes_core::calendar;
use rstimes_core::calendar_query;
use rstimes_core::civil;
use rstimes_core::date_transform;
use rstimes_core::format::strftime_plan;
use rstimes_core::format::temporal_output;
use rstimes_core::opcodes;
use rstimes_core::period;
use rstimes_core::precision;
use rstimes_core::range_generate;
use rstimes_core::temporal_operand::TemporalOperand;
use rstimes_core::zone::clock;
use rstimes_core::zone::local_infer;
use rstimes_core::zone::temporal_zone;

// Shared host bridges
mod bulk;
mod date_input;
mod date_parts;
mod epoch;
mod error_context;
mod host_zone;
mod interop;
mod localization;
mod numeric;
mod numeric_epoch;
mod numpy_scalar;
mod protocol;
mod py_ffi;
mod py_serde;
mod python_cache;
mod range_calendar;
mod range_frequency;
mod state;
mod strftime_output;
mod temporal_operand;
mod temporal_target;

// Public entry adapters
mod delta;
mod parser;
mod pddt;
mod pldt;
mod pydt;
mod pydt_compare;

/// Report whether this extension was compiled without debug assertions.
///
/// Use this flag to reject debug wheels before release performance measurements.
#[pyfunction]
fn release_build() -> bool {
    !cfg!(debug_assertions)
}

/// Report the binary's compiled free-threaded ABI, independently of runtime GIL state.
#[pyfunction]
fn _free_threaded_build() -> bool {
    cfg!(Py_GIL_DISABLED)
}

/// Register native types, Python adapters and build diagnostics for rsTimes.
///
/// # Errors
/// Propagates type registration and descriptor installation errors.
#[pymodule(gil_used = false)]
fn _native(module: &Bound<'_, PyModule>) -> PyResult<()> {
    for (name, spellings) in [
        ("_STORAGE_UNITS", rstimes_core::epoch::Unit::SPELLINGS),
        (
            "_POLARS_STORAGE_UNITS",
            rstimes_core::epoch::Unit::POLARS_SPELLINGS,
        ),
        ("_DIFF_UNITS", boundary_count::Bucket::SPELLINGS),
        ("_PYDT_DIFF_UNITS", boundary_count::Bucket::PYDT_SPELLINGS),
        ("_DIFF_INCLUSIVE", boundary_count::Inclusive::SPELLINGS),
        (
            "_DATE_RANGE_INCLUSIVE",
            range_generate::Inclusive::SPELLINGS,
        ),
        ("_ISO_TIMESPECS", temporal_output::TIMESPEC_SPELLINGS),
        ("_PYDT_ROUND_FREQS", period::Period::PYDT_ROUND_SPELLINGS),
        (
            "_AMBIGUOUS_STRATEGIES",
            rstimes_core::zone::policies::Ambiguous::SPELLINGS,
        ),
        (
            "_NONEXISTENT_STRATEGIES",
            rstimes_core::zone::policies::Nonexistent::SPELLINGS,
        ),
    ] {
        module.add(name, pyo3::types::PyTuple::new(module.py(), spellings)?)?;
    }
    delta::configure_names(module.py());
    module.add_class::<delta::Delta>()?;
    numeric::configure(module)?;
    protocol::install(module)?;
    state::configure(module.py())?;
    localization::configure(module)?;
    module.add_function(wrap_pyfunction!(numpy_scalar::_numpy_date_codes, module)?)?;
    // parser::configure completes PyDateTime_IMPORT before zone caches can reenter.
    parser::configure(module)?;
    host_zone::configure(module)?;
    module.add_function(wrap_pyfunction!(host_zone::_zoneinfo_is_named, module)?)?;
    pydt::configure(module)?;
    pydt_compare::configure(module)?;
    epoch::configure(module)?;
    pddt::configure(module)?;
    pldt::configure(module)?;
    range_frequency::configure(module)?;
    strftime_output::configure(module)?;
    module.add_function(wrap_pyfunction!(state::_restore_delta, module)?)?;
    module.add_function(wrap_pyfunction!(interop::_configure_optional, module)?)?;
    module.add_function(wrap_pyfunction!(release_build, module)?)?;
    module.add_function(wrap_pyfunction!(_free_threaded_build, module)?)?;
    Ok(())
}
