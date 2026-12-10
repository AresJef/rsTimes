//! Rust/PyO3 implementation of rstimes calendar deltas.
//!
//! Python consumers import rstimes.Delta or rstimes.delta.Delta. This crate is an
//! implementation library, not a separately supported public Rust API. Private
//! modules separate checked calendar arithmetic, Python object conversion,
//! versioned state and the CPython descriptor boundary.
//!
//! Calendar behavior follows this package's approved contracts, derived from
//! the frozen cyTimes 3.1.0 reference with explicit safety and behavior changes. The
//! targets ordinary 64-bit CPython 3.12 through 3.15 and the free-threaded
//! 3.14/3.15 ABIs from this same source.

#![deny(missing_docs)]

#[cfg(not(target_pointer_width = "64"))]
compile_error!(
    "rsTimes requires a 64-bit Python interpreter and target; 32-bit builds are unsupported."
);

use pyo3::prelude::*;
use rstimes_core::batch_shape;
use rstimes_core::boundary_count;
mod bulk;
use rstimes_core::calendar;
use rstimes_core::calendar_query;
use rstimes_core::civil;
use rstimes_core::zone::clock;
mod date_input;
mod date_parts;
use rstimes_core::date_transform;
mod delta;
mod epoch;
mod error_context;
mod host_zone;
mod interop;
use rstimes_core::zone::local_infer;
mod localization;
mod numeric;
mod numeric_epoch;
mod numpy_scalar;
mod parser;
// The sibling parser extraction owns this bridge. Check its native signature
// against the current core grammar while both branches share the S1a adapter.
const _: () = {
    let _ = parser::native::parse::<parser::fields::Nano<parser::fields::Lenient>>;
    let _ = parser::text::Utf8View::new;
};
mod pddt;
use rstimes_core::period;
mod pldt;
use rstimes_core::precision;
mod protocol;
mod pydt;
mod pydt_compare;
mod python_cache;
mod range_calendar;
mod range_frequency;
use rstimes_core::range_generate;
mod state;
mod strftime_output;
use rstimes_core::format::strftime_plan;
mod temporal_operand;
use rstimes_core::format::temporal_output;
mod temporal_target;
use rstimes_core::zone::temporal_zone;

/// Return the native implementation label for installation diagnostics.
#[pyfunction]
fn runtime_info() -> &'static str {
    "rsTimes Rust/PyO3 native kernel"
}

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

/// Register Delta and diagnostic helpers in the rstimes native module.
///
/// # Errors
/// Propagates type registration and descriptor installation errors.
#[pymodule(gil_used = false)]
fn _native(module: &Bound<'_, PyModule>) -> PyResult<()> {
    delta::configure_hash(module.py());
    module.add_class::<delta::Delta>()?;
    numeric::configure(module)?;
    protocol::install(module)?;
    state::configure(module.py())?;
    localization::configure(module)?;
    parser::configure(module)?;
    pydt::configure(module)?;
    pydt_compare::configure(module)?;
    epoch::configure(module)?;
    pddt::configure(module)?;
    pldt::configure(module)?;
    range_frequency::configure(module)?;
    strftime_output::configure(module)?;
    module.add_function(wrap_pyfunction!(state::_restore_delta, module)?)?;
    module.add_function(wrap_pyfunction!(interop::_configure_optional, module)?)?;
    module.add_function(wrap_pyfunction!(runtime_info, module)?)?;
    module.add_function(wrap_pyfunction!(release_build, module)?)?;
    module.add_function(wrap_pyfunction!(_free_threaded_build, module)?)?;
    Ok(())
}
