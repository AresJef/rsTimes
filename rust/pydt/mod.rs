//! Calendar operations for the real Python datetime subclass.
//!
//! Instances retain only datetime's native value. Each operation borrows that
//! value, computes with integers, then creates one result of the requested type.

mod arithmetic;
mod boundary;
mod calendar;
mod create;
mod epoch;
mod fields;
mod inputs;
mod movement;
mod state;
mod time_output;
mod timezone;

use pyo3::exceptions::PyKeyError;
use pyo3::prelude::*;
use pyo3::types::{PyDateTime, PyType};
use state::{DATETIME_NEW, REGION_OFFSET, SUB, UTC_REGIONS, ZONEINFO, ZONEINFO_KEY};

pub(crate) use calendar::lookup_selector;
pub(crate) use create::{_pydt_from_instant, try_from_fields, try_pytz_copy};
pub(crate) use fields::parts;
pub(crate) use movement::delta_calendar_fields;
pub(crate) use state::is_exact;
pub(crate) use timezone::{
    fixed_zoneinfo_offset, gap_edges, is_exact_zoneinfo, is_zoneinfo_instance, regional_offsets,
    roundtrip_offset, standard_fold_dependent, standard_region, uses_builtin_fromutc, utc_offset,
    wall_carrier, zoneinfo_class, zoneinfo_key,
};

/// Install private entry points used by the Python Pydt class.
pub(crate) fn configure(module: &Bound<'_, PyModule>) -> PyResult<()> {
    crate::python_cache::get_or_prepare(&DATETIME_NEW, module.py(), || -> PyResult<_> {
        Ok(module
            .py()
            .get_type::<PyDateTime>()
            .getattr("__new__")?
            .unbind())
    })?;
    module.add_function(wrap_pyfunction!(create::_pydt_create, module)?)?;
    module.add_function(wrap_pyfunction!(create::_pydt_copy_fold, module)?)?;
    crate::python_cache::get_or_prepare(&ZONEINFO, module.py(), || -> PyResult<_> {
        Ok(module
            .py()
            .import("zoneinfo")?
            .getattr("ZoneInfo")
            .map_err(crate::error_context::external)?
            .cast_into::<PyType>()?
            .unbind())
    })?;
    crate::python_cache::get_or_prepare(&REGION_OFFSET, module.py(), || -> PyResult<_> {
        let kind = ZONEINFO
            .get(module.py())
            .ok_or_else(|| crate::error_context::runtime("ZoneInfo class is unavailable"))?;
        Ok(kind
            .bind(module.py())
            .getattr("utcoffset")
            .map_err(crate::error_context::external)?
            .unbind())
    })?;
    crate::python_cache::get_or_prepare(&ZONEINFO_KEY, module.py(), || -> PyResult<_> {
        Ok(ZONEINFO
            .get(module.py())
            .ok_or_else(|| crate::error_context::runtime("ZoneInfo class is unavailable"))?
            .bind(module.py())
            .getattr("key")?
            .unbind())
    })?;
    crate::python_cache::get_or_prepare(&UTC_REGIONS, module.py(), || -> PyResult<_> {
        let class = ZONEINFO
            .get(module.py())
            .ok_or_else(|| crate::error_context::runtime("ZoneInfo class is unavailable"))?
            .bind(module.py());
        let mut zones = Vec::with_capacity(4);
        for key in ["UTC", "Etc/UTC", "Etc/GMT", "GMT"] {
            match class.call1((key,)).map_err(crate::error_context::external) {
                Ok(zone) => zones.push(zone.unbind()),
                // Missing tzdata must not prevent naive/fixed-offset use.
                Err(error) if error.is_instance_of::<PyKeyError>(module.py()) => {}
                Err(error) => return Err(error),
            }
        }
        Ok(zones)
    })?;
    crate::python_cache::get_or_prepare(&SUB, module.py(), || -> PyResult<_> {
        Ok(module
            .py()
            .get_type::<PyDateTime>()
            .getattr("__sub__")
            .map_err(crate::error_context::external)?
            .unbind())
    })?;
    module.add_function(wrap_pyfunction!(calendar::_pydt_name_matches, module)?)?;
    module.add_function(wrap_pyfunction!(calendar::_pydt_iso, module)?)?;
    module.add_function(wrap_pyfunction!(epoch::_pydt_from_numpy, module)?)?;
    module.add_function(wrap_pyfunction!(timezone::_pydt_is_utc, module)?)?;
    module.add_function(wrap_pyfunction!(calendar::_pydt_flag, module)?)?;
    module.add_function(wrap_pyfunction!(timezone::_pydt_is_local, module)?)?;
    module.add_function(wrap_pyfunction!(timezone::_pydt_offset_seconds, module)?)?;
    module.add_function(wrap_pyfunction!(epoch::_pydt_compare_now, module)?)?;
    module.add_function(wrap_pyfunction!(timezone::_pydt_convert, module)?)?;
    module.add_function(wrap_pyfunction!(calendar::_pydt_is_year, module)?)?;
    module.add_function(wrap_pyfunction!(calendar::_pydt_is_quarter, module)?)?;
    module.add_function(wrap_pyfunction!(calendar::_pydt_is_day, module)?)?;
    module.add_function(wrap_pyfunction!(arithmetic::_pydt_add, module)?)?;
    module.add_function(wrap_pyfunction!(arithmetic::_pydt_binary, module)?)?;
    module.add_function(wrap_pyfunction!(arithmetic::_pydt_diff, module)?)?;
    module.add_function(wrap_pyfunction!(timezone::_pydt_normalize, module)?)?;
    module.add_function(wrap_pyfunction!(create::_pydt_from_ordinal, module)?)?;
    module.add_function(wrap_pyfunction!(create::_pydt_from_doy, module)?)?;
    module.add_function(wrap_pyfunction!(create::_pydt_from_iso, module)?)?;
    module.add_function(wrap_pyfunction!(calendar::_pydt_leaps, module)?)?;
    module.add_function(wrap_pyfunction!(state::_pydt_register, module)?)?;
    module.add_function(wrap_pyfunction!(create::_pydt_copy_datetime, module)?)?;
    module.add_function(wrap_pyfunction!(epoch::_pydt_fromtimestamp, module)?)?;
    module.add_function(wrap_pyfunction!(epoch::_pydt_utcfromtimestamp, module)?)?;
    module.add_function(wrap_pyfunction!(epoch::_pydt_utcnow, module)?)?;
    module.add_function(wrap_pyfunction!(epoch::_pydt_from_isoformat, module)?)?;
    module.add_function(wrap_pyfunction!(create::_pydt_from_instant, module)?)?;
    module.add_function(wrap_pyfunction!(create::_pydt_copy_date, module)?)?;
    module.add_function(wrap_pyfunction!(create::_pydt_combine, module)?)?;
    module.add_function(wrap_pyfunction!(create::_pydt_calendar_date, module)?)?;
    module.add_function(wrap_pyfunction!(fields::_pydt_repr_fields, module)?)?;
    module.add_function(wrap_pyfunction!(create::_pydt_replace, module)?)?;
    module.add_function(wrap_pyfunction!(create::_pydt_replace_general, module)?)?;
    module.add_function(wrap_pyfunction!(fields::_pydt_stored_timezone, module)?)?;
    module.add_function(wrap_pyfunction!(fields::_pydt_millisecond, module)?)?;
    module.add_function(wrap_pyfunction!(fields::_pydt_clock, module)?)?;
    module.add_function(wrap_pyfunction!(movement::_pydt_shift, module)?)?;
    module.add_function(wrap_pyfunction!(epoch::_pydt_from_us, module)?)?;
    module.add_function(wrap_pyfunction!(epoch::_pydt_to_us, module)?)?;
    module.add_function(wrap_pyfunction!(epoch::_pydt_to_seconds, module)?)?;
    module.add_function(wrap_pyfunction!(calendar::_pydt_calendar, module)?)?;
    module.add_function(wrap_pyfunction!(calendar::_pydt_day_of_year, module)?)?;
    module.add_function(wrap_pyfunction!(calendar::_pydt_days_in_month, module)?)?;
    module.add_function(wrap_pyfunction!(calendar::_pydt_is_leap_year, module)?)?;
    module.add_function(wrap_pyfunction!(movement::_pydt_move, module)?)?;
    module.add_function(wrap_pyfunction!(movement::_pydt_adjust, module)?)?;
    module.add_function(wrap_pyfunction!(boundary::_pydt_boundary, module)?)?;
    module.add_function(wrap_pyfunction!(boundary::_pydt_is_boundary, module)?)?;
    module.add_function(wrap_pyfunction!(boundary::_pydt_round, module)?)?;
    module.add_function(wrap_pyfunction!(boundary::_pydt_snap, module)?)?;
    module.add_function(wrap_pyfunction!(boundary::_pydt_fsp, module)?)?;
    module.add_function(wrap_pyfunction!(epoch::_pydt_from_numpy_zoned, module)?)?;
    module.add_function(wrap_pyfunction!(create::_pydt_strptime, module)?)?;
    module.add_function(wrap_pyfunction!(epoch::_pydt_from_seconds, module)?)?;
    module.add_function(wrap_pyfunction!(state::_pydt_reduce, module)?)?;
    module.add_function(wrap_pyfunction!(time_output::_pydt_timedict, module)?)?;
    module.add_function(wrap_pyfunction!(time_output::_pydt_dst, module)?)?;
    module.add_function(wrap_pyfunction!(time_output::_pydt_is_dst, module)?)?;
    module.add_function(wrap_pyfunction!(time_output::_pydt_timetuple, module)?)?;
    Ok(())
}
