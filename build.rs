//! Validate the target ABI before selecting public Python C APIs.

use pyo3_build_config::{GilUsed, PythonAbiKind, PythonImplementation};

fn main() {
    let abi = pyo3_build_config::get().target_abi();
    if abi.implementation() != PythonImplementation::CPython {
        eprintln!("rsTimes requires CPython, got {abi}.");
        std::process::exit(1);
    }
    let PythonAbiKind::VersionSpecific(gil) = abi.kind() else {
        eprintln!("rsTimes requires a version-specific ABI, got {abi}.");
        std::process::exit(1);
    };
    let v = abi.version();
    if (v.major, v.minor) < (3, 13) {
        eprintln!("rsTimes requires CPython 3.13 or later, got {abi}.");
        std::process::exit(1);
    }
    if gil == GilUsed::FreeThreaded && (v.major, v.minor) < (3, 14) {
        eprintln!("rsTimes requires free-threaded CPython 3.14t or later, got {abi}.");
        std::process::exit(1);
    }
    pyo3_build_config::use_pyo3_cfgs();
}
