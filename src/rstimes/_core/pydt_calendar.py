"""Scalar calendar queries shared by the Pydt public class."""

from __future__ import annotations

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
        """ISO week-numbering year. It can differ from the calendar year near New Year."""
        try:
            return _pydt_iso(self, True)
        except Exception as error:
            _raise_argument_context(error, "Pydt.isoyear", "arguments", None)

    def isoweek(self) -> int:
        """Return the ISO week number, from 1 through 53.

        Returns
        -------
        int
            the ISO week number, from 1 through 53.
        """
        try:
            return _pydt_iso(self, False)
        except Exception as error:
            _raise_argument_context(error, "Pydt.isoweek", "arguments", None)


    def is_year(self, year: SupportsIndex) -> bool:
        """Return whether the year equals year.

        Parameters
        ----------
        year : int
            Integer year to compare with the stored value; a nonmatching integer returns
            False.

        Returns
        -------
        bool
            Whether the stated condition holds. A legitimate nonmatch returns False;
            invalid inputs raise the documented error.

        Raises
        ------
        TypeError
            An argument has an unsupported type.
        ValueError
            An input is invalid or cannot retain the requested date/time meaning.
        OverflowError
            An integer conversion or result exceeds the supported range.
        """
        try:
            return _pydt_matches(self, 0, year)
        except Exception as error:
            _raise_argument_context(error, "Pydt.is_year", "arguments", None)

    def leap_bt_year(self, year: SupportsIndex) -> int:
        """Count leap years in the half-open interval between the two years.

        Parameters
        ----------
        year : number
            Year field in 1 through 9999.

        Returns
        -------
        int
            Count leap years in the half-open interval between the two years.

        Raises
        ------
        TypeError
            An argument has an unsupported type.
        ValueError
            An input is invalid or cannot retain the requested date/time meaning.
        OverflowError
            An integer conversion or result exceeds the supported range.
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
            return _pydt_calendar(self, 0)
        except Exception as error:
            _raise_argument_context(error, "Pydt.quarter", "arguments", None)

    def is_quarter(self, quarter: SupportsIndex) -> bool:
        """Return whether this value belongs to the requested quarter.

        Parameters
        ----------
        quarter : int
            Quarter number to compare with the stored calendar quarter, 1 through 4.

        Returns
        -------
        bool
            Whether the stated condition holds. A legitimate nonmatch returns False;
            invalid inputs raise the documented error.

        Raises
        ------
        TypeError
            An argument has an unsupported type.
        ValueError
            An input is invalid or cannot retain the requested date/time meaning.
        OverflowError
            An integer conversion or result exceeds the supported range.
        """
        try:
            return _pydt_matches(self, 1, quarter)
        except Exception as error:
            _raise_argument_context(error, "Pydt.is_quarter", "arguments", None)

    def is_month(self, month: SupportsIndex | str) -> bool:
        """Test a month number or a name in the library's default vocabulary.

        Parameters
        ----------
        month : int | str
            Integer month to compare with the stored value; a nonmatching integer
            returns False. A stored name is also accepted; unknown or empty names raise
            ValueError.

        Returns
        -------
        bool
            Whether the stated condition holds. A legitimate nonmatch returns False;
            invalid inputs raise the documented error.

        Raises
        ------
        TypeError
            An argument has an unsupported type.
        ValueError
            An input is invalid or cannot retain the requested date/time meaning.
        OverflowError
            An integer conversion or result exceeds the supported range.
        """
        try:
            return _pydt_name_matches(self, month, False)
        except Exception as error:
            _raise_argument_context(error, "Pydt.is_month", "month", month)

    def is_weekday(self, weekday: SupportsIndex | str) -> bool:
        """Test a weekday number (Monday=0) or a default weekday name.

        Parameters
        ----------
        weekday : int | str
            Integer weekday to compare with the stored value; a nonmatching integer
            returns False. A stored name is also accepted; unknown or empty names raise
            ValueError.

        Returns
        -------
        bool
            Whether the stated condition holds. A legitimate nonmatch returns False;
            invalid inputs raise the documented error.

        Raises
        ------
        TypeError
            An argument has an unsupported type.
        ValueError
            An input is invalid or cannot retain the requested date/time meaning.
        OverflowError
            An integer conversion or result exceeds the supported range.
        """
        try:
            return _pydt_name_matches(self, weekday, True)
        except Exception as error:
            _raise_argument_context(error, "Pydt.is_weekday", "weekday", weekday)

    def is_day(self, day: SupportsIndex) -> bool:
        """Return whether the day of month equals day.

        Parameters
        ----------
        day : int
            Integer day to compare with the stored value; a nonmatching integer returns
            False.

        Returns
        -------
        bool
            Whether the stated condition holds. A legitimate nonmatch returns False;
            invalid inputs raise the documented error.

        Raises
        ------
        TypeError
            An argument has an unsupported type.
        ValueError
            An input is invalid or cannot retain the requested date/time meaning.
        OverflowError
            An integer conversion or result exceeds the supported range.
        """
        try:
            return _pydt_matches(self, 2, day)
        except Exception as error:
            _raise_argument_context(error, "Pydt.is_day", "arguments", None)

    def month_name(self, locale: str | None=None) -> str:
        """Return the full month name in the requested language.

        Parameters
        ----------
        locale : str | None, default None
            CLDR locale identifier, for example 'en_US' or 'zh_CN'. None uses English.
            An unknown identifier raises ValueError; other input types raise TypeError.

        Returns
        -------
        str
            the full month name in the requested language.

        Raises
        ------
        TypeError
            An argument has an unsupported type.
        ValueError
            An input is invalid or cannot retain the requested date/time meaning.
        OverflowError
            An integer conversion or result exceeds the supported range.
        """
        try:
            return _localized_name(self, locale, False)
        except Exception as error:
            _raise_argument_context(error, "Pydt.month_name", "locale", locale)

    def weekday_name(self, locale: str | None=None) -> str:
        """Return the full weekday name in the requested language.

        Parameters
        ----------
        locale : str | None, default None
            CLDR locale identifier, for example 'en_US' or 'zh_CN'. None uses English.
            An unknown identifier raises ValueError; other input types raise TypeError.

        Returns
        -------
        str
            the full weekday name in the requested language.

        Raises
        ------
        TypeError
            An argument has an unsupported type.
        ValueError
            An input is invalid or cannot retain the requested date/time meaning.
        OverflowError
            An integer conversion or result exceeds the supported range.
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
            return _pydt_flag(self, 3)
        except Exception as error:
            _raise_argument_context(error, "Pydt.is_long_year", "arguments", None)

    def days_in_year(self) -> int:
        """Return the number of days in this year.

        Returns
        -------
        int
            the number of days in this year.
        """
        try:
            return _pydt_calendar(self, 1)
        except Exception as error:
            _raise_argument_context(error, "Pydt.days_in_year", "arguments", None)

    def days_bf_year(self) -> int:
        """Return the number of days before this year, starting at year 1.

        Returns
        -------
        int
            the number of days before this year, starting at year 1.
        """
        try:
            return _pydt_calendar(self, 2)
        except Exception as error:
            _raise_argument_context(error, "Pydt.days_bf_year", "arguments", None)


    def days_in_quarter(self) -> int:
        """Return the number of days in this quarter.

        Returns
        -------
        int
            the number of days in this quarter.
        """
        try:
            return _pydt_calendar(self, 4)
        except Exception as error:
            _raise_argument_context(error, "Pydt.days_in_quarter", "arguments", None)

    def days_bf_quarter(self) -> int:
        """Return the number of days in the year before this quarter.

        Returns
        -------
        int
            the number of days in the year before this quarter.
        """
        try:
            return _pydt_calendar(self, 5)
        except Exception as error:
            _raise_argument_context(error, "Pydt.days_bf_quarter", "arguments", None)

    def day_of_quarter(self) -> int:
        """Return the day number within this quarter, starting at 1.

        Returns
        -------
        int
            the day number within this quarter, starting at 1.
        """
        try:
            return _pydt_calendar(self, 6)
        except Exception as error:
            _raise_argument_context(error, "Pydt.day_of_quarter", "arguments", None)


    def days_bf_month(self) -> int:
        """Return the number of days in the year before this month.

        Returns
        -------
        int
            the number of days in the year before this month.
        """
        try:
            return _pydt_calendar(self, 8)
        except Exception as error:
            _raise_argument_context(error, "Pydt.days_bf_month", "arguments", None)

    def day_of_month(self) -> int:
        """Return the day number within this month.

        Returns
        -------
        int
            the day number within this month.
        """
        try:
            return _pydt_calendar(self, 9)
        except Exception as error:
            _raise_argument_context(error, "Pydt.day_of_month", "arguments", None)
