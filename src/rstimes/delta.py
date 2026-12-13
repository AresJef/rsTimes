"""Shift dates, datetimes, and rsTimes columns by calendar or clock adjustments.

rstimes.Delta and rstimes.delta.Delta are the same class. Delta values are
immutable, hashable, and compare by their normalized fields. Use apply_many
to shift an iterable in order and to_timedelta to convert to a standard
datetime.timedelta. Only unpickle Delta data from trusted sources.

Examples
--------
>>> from datetime import date
>>> from rstimes import Delta
>>> date(2024, 1, 31) + Delta(months=1)
datetime.date(2024, 2, 29)
>>> delta = Delta(microseconds=-1)
>>> (delta.days, delta.hours, delta.minutes, delta.seconds, delta.microseconds)
(-1, 23, 59, 59, 999999)
"""
from ._native import Delta

__all__ = ["Delta"]
