//! Shared host date/clock protocols; container policies and final assembly stay separate.
use crate::date_input::date_missing;
use crate::epoch::{self, Options, Unit, Zone};
use crate::parser::fields::{Lenient, Nano};
use pyo3::exceptions::PyMemoryError;
use pyo3::ffi;
use pyo3::prelude::*;
use pyo3::types::{PyString, PyTime, PyTimeAccess};
use std::collections::HashMap;
const NS_DAY: i128 = 86_400_000_000_000;
#[derive(Clone, Copy)]
pub(crate) struct Piece {
    pub(crate) value: i128,
    pub(crate) zone: usize,
}

fn zone_memory(_: std::collections::TryReserveError) -> PyErr {
    PyMemoryError::new_err("cannot reserve source timezones")
}

pub(crate) struct Reader<'a, 'py> {
    clock: bool,
    pub(crate) zones: Vec<Zone>,
    offsets: HashMap<i64, usize>,
    resolved: HashMap<usize, (Py<PyAny>, usize)>,
    resolver: &'a Bound<'py, PyAny>,
}
impl<'a, 'py> Reader<'a, 'py> {
    pub(crate) fn new(clock: bool, resolver: &'a Bound<'py, PyAny>) -> PyResult<Self> {
        let mut zones = Vec::new();
        zones.try_reserve_exact(1).map_err(zone_memory)?;
        zones.push(Zone::Naive);
        Ok(Self {
            clock,
            zones,
            offsets: HashMap::new(),
            resolved: HashMap::new(),
            resolver,
        })
    }

    pub(crate) fn zone(&mut self, raw: Bound<'py, PyAny>) -> PyResult<usize> {
        if raw.is_none() {
            return Ok(0);
        }
        // Retain the source alongside its address so the address cannot be reused.
        let identity = raw.as_ptr() as usize;
        if let Some((_, id)) = self.resolved.get(&identity) {
            return Ok(*id);
        }
        let zone = self.resolver.call1((&raw,))?.unbind();
        let id = self.zones.len();
        self.zones.try_reserve(1).map_err(zone_memory)?;
        self.resolved.try_reserve(1).map_err(zone_memory)?;
        self.zones.push(Zone::Object(zone));
        self.resolved.insert(identity, (raw.unbind(), id));
        Ok(id)
    }
    pub(crate) fn read(&mut self, value: &Bound<'py, PyAny>) -> PyResult<Option<Piece>> {
        if !value.is_instance_of::<PyString>() && date_missing(value)? {
            return Ok(None);
        }
        if crate::numeric::is_bool(value) {
            return Err(crate::error_context::type_error(
                "boolean values are not date or clock fields",
            ));
        }
        if let Ok(clock) = value.cast::<PyTime>() {
            if !self.clock {
                return Err(crate::error_context::type_error(
                    "a time supplies clock fields, not a date",
                ));
            }
            let nanos = ((i128::from(clock.get_hour()) * 60 + i128::from(clock.get_minute())) * 60
                + i128::from(clock.get_second()))
                * 1_000_000_000
                + i128::from(clock.get_microsecond()) * 1000;
            // SAFETY: the validated live time retains its actual stored timezone.
            let zone = unsafe {
                Bound::from_borrowed_ptr(
                    value.py(),
                    ffi::PyDateTime_TIME_GET_TZINFO(value.as_ptr()),
                )
            };
            return Ok(Some(Piece {
                value: nanos,
                zone: self.zone(zone)?,
            }));
        }
        let opts = Options {
            default: None,
            yearfirst: None,
            dayfirst: None,
            ignoretz: true,
            isoformat: true,
            strict: false,
            cfg: None,
            input_unit: Unit::Second,
        };
        let parsed = if let Ok(text) = value.cast::<PyString>() {
            if crate::date_input::missing_text(text) {
                return Ok(None);
            }
            let mut text_opts = opts;
            text_opts.ignoretz = !self.clock;
            crate::date_input::text_fields::<Nano<Lenient>>(
                value.py(),
                text,
                if self.clock { Some([1970, 1, 1]) } else { None },
                &text_opts,
            )?
        } else {
            epoch::read(value, &opts)?
        };
        if !self.clock {
            return Ok(Some(Piece {
                value: parsed.nanos.div_euclid(NS_DAY),
                zone: 0,
            }));
        }
        let zone = if unsafe { ffi::PyDateTime_Check(value.as_ptr()) != 0 } {
            // SAFETY: actual datetime ancestry proves this timezone payload.
            self.zone(unsafe {
                Bound::from_borrowed_ptr(
                    value.py(),
                    ffi::PyDateTime_DATE_GET_TZINFO(value.as_ptr()),
                )
            })?
        } else {
            match parsed.zone {
                Zone::Naive => 0,
                Zone::Object(zone) => self.zone(zone.into_bound(value.py()))?,
                Zone::Offset(us) => {
                    if let Some(&id) = self.offsets.get(&us) {
                        id
                    } else {
                        self.zones.try_reserve(1).map_err(zone_memory)?;
                        self.offsets.try_reserve(1).map_err(zone_memory)?;
                        let id = self.zones.len();
                        self.zones.push(Zone::Offset(us));
                        self.offsets.insert(us, id);
                        id
                    }
                }
            }
        };
        Ok(Some(Piece {
            value: parsed.nanos.rem_euclid(NS_DAY),
            zone,
        }))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn zone_deduplication_uses_identity_and_retains_sources() -> PyResult<()> {
        Python::initialize();
        Python::attach(|py| {
            let resolver = py.eval(c"lambda zone: None", None, None)?;
            let mut reader = Reader::new(true, &resolver)?;
            let first = py.eval(c"[]", None, None)?;
            assert_eq!(reader.zone(first.clone())?, 1);
            assert_eq!(reader.zone(first)?, 1);
            for expected in 2..=256 {
                assert_eq!(reader.zone(py.eval(c"[]", None, None)?)?, expected);
            }
            assert_eq!(reader.resolved.len(), 256);
            Ok(())
        })
    }
}
