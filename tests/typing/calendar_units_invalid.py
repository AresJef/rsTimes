"""Explicit None is not an initial unit selector for calendar factories."""
from rstimes import Pldt
from rstimes.pldt import _SeriesNamespace, _ExprNamespace


def calendar_none(series: _SeriesNamespace[Pldt], expr: _ExprNamespace) -> None:
    Pldt.fromordinal([1], unit=None)  # expect-error reportArgumentType
    Pldt.fromisocalendar([2024], 1, 1, unit=None)  # expect-error reportArgumentType
    Pldt.fromdayofyear([2024], 1, unit=None)  # expect-error reportArgumentType
    series.fromordinal(unit=None)  # expect-error reportArgumentType
    series.fromisocalendar(1, 1, unit=None)  # expect-error reportArgumentType
    series.fromdayofyear(1, unit=None)  # expect-error reportArgumentType
    expr.fromordinal(unit=None)  # expect-error reportArgumentType
    expr.fromisocalendar(1, 1, unit=None)  # expect-error reportArgumentType
    expr.fromdayofyear(1, unit=None)  # expect-error reportArgumentType
