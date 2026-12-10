"""Thin real-Series preparation; no user constructor is used to borrow a column."""
import numpy as np

from .optional import loaded_polars

_BASE = None


def register(base):
    global _BASE
    _BASE = base


def plain_series(value):
    """Retain a native owner without business clone or constructor callbacks."""
    pl = loaded_polars()
    if pl is None:
        raise RuntimeError("Polars Series type is unavailable")
    kind = type(value)
    series = pl.Series
    if kind is not series and kind is not _BASE and issubclass(kind, series):
        # Public host methods capture _s once and return an independent base
        # shell. Unlike SDK exchange, this also preserves Object payloads.
        return series.to_frame(value).to_series()
    return series(value)


def null_bytes(series):
    """Keep Polars validity separate from the physical NumPy date ticks."""
    if series.null_count() == 0:
        return b""
    return np.asarray(series.is_null().to_numpy(), dtype="uint8").tobytes()
