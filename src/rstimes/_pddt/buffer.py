"""Own snapshots and borrow native result buffers at the pandas boundary."""

from __future__ import annotations

import numpy as np
from .._native import _pddt_data, _pddt_dates, _pddt_wall


def pack_ticks(values):
    """Capture ticks for an older native signature that accepts only bytes."""
    if type(values) is not np.ndarray:
        return values.tobytes()
    captured = snapshot_ticks(values)
    return captured if type(captured) is bytes else values.tobytes()


def snapshot_ticks(values, *, native_fallback=False):
    """Capture native ticks at the call site before evaluating later arguments."""
    if type(values) is np.ndarray:
        if values.size <= 8 or values.flags.writeable:
            return values.tobytes()
        if values.dtype.kind in ("M", "m") and values.dtype.isnative:
            # NumPy exposes no datetime/timedelta buffer format. The integer
            # view has identical byte order, geometry and immutable base.
            values = values.view("int64")
        return _pddt_data(values)
    return _pddt_data(values) if native_fallback else values.tobytes()


def pack_validity(values):
    return np.asarray(values, dtype="uint8").tobytes()


def date_ticks(packed, unit):
    return np.frombuffer(packed, dtype=f"datetime64[{unit}]")


def duration_ticks(packed, unit):
    return np.frombuffer(packed, dtype=f"timedelta64[{unit}]")


def int_ticks(packed):
    return np.frombuffer(packed, dtype="int64")


def boolean_ticks(packed):
    return np.frombuffer(packed, dtype="bool")


def restore_ticks(packed, unit):
    """Read portable little-endian state in the host integer byte order."""
    return np.frombuffer(packed, dtype="<i8").astype("int64", copy=False).view(f"datetime64[{unit}]")


read_ticks = np.frombuffer
_date_ticks = date_ticks


def _utc_values(array):
    return array.asi8.view(f"datetime64[{array.unit}]")

def _wall_values(array, entry):
    if array.tz is None:
        return _utc_values(array)
    packed = _pddt_wall(snapshot_ticks(array.asi8), array.unit, array.tz, entry)
    return _date_ticks(packed, array.unit)

def _localize_values(values, target, policy, entry):
    source, multiplier = np.datetime_data(values.dtype)
    packed, unit, _ = _pddt_dates(snapshot_ticks(values), policy, source,
        multiplier, source, None, target, entry)
    return _date_ticks(packed, unit)
