"""Scalar calendar queries shared by the Pydt public class."""

from __future__ import annotations

from .opcodes import (
    QUERY_DAYS_BEFORE_MONTH as _QUERY_DAYS_BEFORE_MONTH,
    QUERY_DAYS_BEFORE_QUARTER as _QUERY_DAYS_BEFORE_QUARTER,
    QUERY_DAYS_BEFORE_YEAR as _QUERY_DAYS_BEFORE_YEAR,
    QUERY_DAYS_IN_QUARTER as _QUERY_DAYS_IN_QUARTER,
    QUERY_DAYS_IN_YEAR as _QUERY_DAYS_IN_YEAR,
    QUERY_DAY_OF_MONTH as _QUERY_DAY_OF_MONTH,
    QUERY_DAY_OF_QUARTER as _QUERY_DAY_OF_QUARTER,
    QUERY_IS_DAY as _QUERY_IS_DAY,
    QUERY_IS_LONG_YEAR as _QUERY_IS_LONG_YEAR,
    QUERY_IS_QUARTER as _QUERY_IS_QUARTER,
    QUERY_IS_YEAR as _QUERY_IS_YEAR,
    QUERY_QUARTER as _QUERY_QUARTER,
)
from typing import TYPE_CHECKING, SupportsIndex

from .._native import (
    _pydt_calendar, _pydt_flag, _pydt_iso, _pydt_leaps, _pydt_matches,
    _pydt_millisecond, _pydt_name_matches,
)
from ..errors import _raise_argument_context
from .localization import _localized_name


if TYPE_CHECKING:
    from datetime import datetime as _CalendarBase
else:
    _CalendarBase = object


class _CalendarMethods(_CalendarBase):
    """Calendar queries over the scalar datetime storage inherited by Pydt."""

    __slots__ = ()

    def isoyear(self) -> int:
        """Return the ISO week-numbering year.

        Near January 1 or December 31, the ISO year can differ by one from the
        Gregorian calendar year.

        Returns
        -------
        int
            ISO week-numbering year.

        Examples
        --------
        >>> from rstimes import Pydt
        >>> (Pydt(2021, 1, 1).year, Pydt(2021, 1, 1).isoyear())
        (2021, 2020)
        """
        try:
            return _pydt_iso(self, True)
        except Exception as error:
            _raise_argument_context(error, "Pydt.isoyear", "arguments", None)

    def isoweek(self) -> int:
        """Return the ISO week number (1..53).

        Returns
        -------
        int
            ISO week number from 1 through 53.
        """
        try:
            return _pydt_iso(self, False)
        except Exception as error:
            _raise_argument_context(error, "Pydt.isoweek", "arguments", None)


    def is_year(self, year: SupportsIndex) -> bool:
        """Return True if this datetime's calendar year equals year.

        Parameters
        ----------
        year : int
            Calendar year to compare against. Booleans and floats are rejected.

        Returns
        -------
        bool
            True if self.year == year; False otherwise.

        Raises
        ------
        TypeError
            year is not an int (booleans are rejected).
        OverflowError
            year exceeds the supported integer range.
        """
        try:
            return _pydt_matches(self, _QUERY_IS_YEAR, year)
        except Exception as error:
            _raise_argument_context(error, "Pydt.is_year", "arguments", None)

    def leap_bt_year(self, year: SupportsIndex) -> int:
        """Count leap years in the half-open range [min(self.year, year), max(self.year, year)).

        Includes the smaller year if it is a leap year and excludes the larger
        year; the result is always non-negative regardless of argument order.

        Parameters
        ----------
        year : int
            Target year in 1 through 9999. Booleans and floats are rejected.

        Returns
        -------
        int
            Non-negative count of leap years from the smaller year (inclusive)
            up to the larger year (exclusive).

        Raises
        ------
        TypeError
            year is not an int (booleans are rejected).
        ValueError
            year is outside 1..9999.
        OverflowError
            year exceeds the supported integer range.
        """
        try:
            return _pydt_leaps(self, year)
        except Exception as error:
            _raise_argument_context(error, "Pydt.leap_bt_year", "arguments", None)

    @property
    def quarter(self) -> int:
        """Calendar quarter, 1 through 4.

        Returns
        -------
        int
            Calendar quarter, 1 through 4.
        """
        try:
            return _pydt_calendar(self, _QUERY_QUARTER)
        except Exception as error:
            _raise_argument_context(error, "Pydt.quarter", "arguments", None)

    def is_quarter(self, quarter: SupportsIndex) -> bool:
        """Return True if this datetime falls in the given calendar quarter (1..4).

        Parameters
        ----------
        quarter : int
            Quarter number to compare against (1 through 4). Non-matching
            integers return False; booleans and floats raise TypeError.

        Returns
        -------
        bool
            True if self.quarter == quarter; False otherwise.

        Raises
        ------
        TypeError
            quarter is not an int (booleans are rejected).
        OverflowError
            quarter exceeds the supported integer range.
        """
        try:
            return _pydt_matches(self, _QUERY_IS_QUARTER, quarter)
        except Exception as error:
            _raise_argument_context(error, "Pydt.is_quarter", "arguments", None)

    def is_month(self, month: SupportsIndex | str) -> bool:
        """Return True if this datetime's month matches a month number or name.

        Parameters
        ----------
        month : int | str
            Month number (1..12) or a month name in rsTimes's default
            vocabulary (for example, "Feb" or "February"). Non-matching
            integers return False; unknown or empty names raise ValueError.

        Returns
        -------
        bool
            True if the calendar month matches month; False otherwise.

        Raises
        ------
        TypeError
            month is neither an int nor a str (booleans are rejected).
        ValueError
            month is an unknown or empty month name.
        OverflowError
            An integer month exceeds the supported range.
        """
        try:
            return _pydt_name_matches(self, month, False)
        except Exception as error:
            _raise_argument_context(error, "Pydt.is_month", "month", month)

    def is_weekday(self, weekday: SupportsIndex | str) -> bool:
        """Return True if this datetime's weekday matches a number (0=Monday) or name.

        Parameters
        ----------
        weekday : int | str
            Weekday number (0=Monday through 6=Sunday) or a weekday name in
            rsTimes's default vocabulary (for example, "Mon" or "Monday").
            Non-matching integers return False; unknown or empty names raise
            ValueError.

        Returns
        -------
        bool
            True if the weekday matches weekday; False otherwise.

        Raises
        ------
        TypeError
            weekday is neither an int nor a str (booleans are rejected).
        ValueError
            weekday is an unknown or empty weekday name.
        OverflowError
            An integer weekday exceeds the supported range.
        """
        try:
            return _pydt_name_matches(self, weekday, True)
        except Exception as error:
            _raise_argument_context(error, "Pydt.is_weekday", "weekday", weekday)

    def is_day(self, day: SupportsIndex) -> bool:
        """Return True if this datetime's day of the month equals day.

        Parameters
        ----------
        day : int
            Day of month to compare against. Non-matching integers return
            False; booleans and floats raise TypeError.

        Returns
        -------
        bool
            True if self.day == day; False otherwise.

        Raises
        ------
        TypeError
            day is not an int (booleans are rejected).
        OverflowError
            day exceeds the supported integer range.
        """
        try:
            return _pydt_matches(self, _QUERY_IS_DAY, day)
        except Exception as error:
            _raise_argument_context(error, "Pydt.is_day", "arguments", None)

    def month_name(self, locale: str | None=None) -> str:
        """Return the full month name in the requested locale (default English).

        Parameters
        ----------
        locale : str | None, default None
            CLDR locale identifier (for example, 'en_US' or 'zh_CN'). None
            returns the English name.

        Returns
        -------
        str
            Full localized month name.

        Raises
        ------
        TypeError
            locale is neither None nor a str.
        ValueError
            locale is not a recognized CLDR locale identifier.
        """
        try:
            return _localized_name(self, locale, False)
        except Exception as error:
            _raise_argument_context(error, "Pydt.month_name", "locale", locale)

    def weekday_name(self, locale: str | None=None) -> str:
        """Return the full weekday name in the requested locale (default English).

        Parameters
        ----------
        locale : str | None, default None
            CLDR locale identifier (for example, 'en_US' or 'zh_CN'). None
            returns the English name.

        Returns
        -------
        str
            Full localized weekday name.

        Raises
        ------
        TypeError
            locale is neither None nor a str.
        ValueError
            locale is not a recognized CLDR locale identifier.
        """
        try:
            return _localized_name(self, locale, True)
        except Exception as error:
            _raise_argument_context(error, "Pydt.weekday_name", "locale", locale)

    @property
    def millisecond(self) -> int:
        """Millisecond part of the current second, from 0 through 999.

        Returns
        -------
        int
            Millisecond part of the current second, from 0 through 999.
        """
        try:
            return _pydt_millisecond(self)
        except Exception as error:
            _raise_argument_context(error, "Pydt.millisecond", "arguments", None)


    def is_long_year(self) -> bool:
        """Return whether the local calendar year contains 53 ISO weeks.

        Use the datetime's local Gregorian year even when the date's ISO week belongs
        to the preceding or following year.

        Returns
        -------
        bool
            True if the local calendar year contains 53 ISO weeks.

        Examples
        --------
        >>> from rstimes import Pydt
        >>> Pydt(2021, 1, 1).is_long_year()
        False
        >>> Pydt(2020, 1, 1).is_long_year()
        True
        """
        try:
            return _pydt_flag(self, _QUERY_IS_LONG_YEAR)
        except Exception as error:
            _raise_argument_context(error, "Pydt.is_long_year", "arguments", None)

    def days_in_year(self) -> int:
        """Return the total number of days in this datetime's calendar year (365 or 366).

        Returns
        -------
        int
            366 in a leap year, or 365 otherwise.
        """
        try:
            return _pydt_calendar(self, _QUERY_DAYS_IN_YEAR)
        except Exception as error:
            _raise_argument_context(error, "Pydt.days_in_year", "arguments", None)

    def days_bf_year(self) -> int:
        """Return the total number of calendar days before January 1 of this year, from year 1.

        Returns
        -------
        int
            Zero-based day count from 0001-01-01 to the start of self.year.
        """
        try:
            return _pydt_calendar(self, _QUERY_DAYS_BEFORE_YEAR)
        except Exception as error:
            _raise_argument_context(error, "Pydt.days_bf_year", "arguments", None)


    def days_in_quarter(self) -> int:
        """Return the total number of days in this datetime's calendar quarter (90..92).

        Returns
        -------
        int
            Number of days in self.quarter (90 to 92 depending on quarter and
            leap year).
        """
        try:
            return _pydt_calendar(self, _QUERY_DAYS_IN_QUARTER)
        except Exception as error:
            _raise_argument_context(error, "Pydt.days_in_quarter", "arguments", None)

    def days_bf_quarter(self) -> int:
        """Return the number of days in this year before the start of this quarter.

        Returns
        -------
        int
            Elapsed days in self.year prior to the first day of self.quarter.
        """
        try:
            return _pydt_calendar(self, _QUERY_DAYS_BEFORE_QUARTER)
        except Exception as error:
            _raise_argument_context(error, "Pydt.days_bf_quarter", "arguments", None)

    def day_of_quarter(self) -> int:
        """Return the one-based day number within this calendar quarter (1..92).

        Returns
        -------
        int
            Day number within self.quarter, starting at 1.
        """
        try:
            return _pydt_calendar(self, _QUERY_DAY_OF_QUARTER)
        except Exception as error:
            _raise_argument_context(error, "Pydt.day_of_quarter", "arguments", None)


    def days_bf_month(self) -> int:
        """Return the number of days in this year before the first day of this month.

        Returns
        -------
        int
            Elapsed days in self.year prior to the first day of self.month.
        """
        try:
            return _pydt_calendar(self, _QUERY_DAYS_BEFORE_MONTH)
        except Exception as error:
            _raise_argument_context(error, "Pydt.days_bf_month", "arguments", None)

    def day_of_month(self) -> int:
        """Return the one-based day of the month (1..31).

        Returns
        -------
        int
            Day number within self.month (same value as self.day).
        """
        try:
            return _pydt_calendar(self, _QUERY_DAY_OF_MONTH)
        except Exception as error:
            _raise_argument_context(error, "Pydt.day_of_month", "arguments", None)
