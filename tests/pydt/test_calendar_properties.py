"""Calendar properties, ISO boundaries and factory protocols."""
import pytest
import calendar
import numpy as np
from datetime import date, datetime, timedelta
from rstimes import Pydt

pytestmark = pytest.mark.core


@pytest.mark.heavy
def test_complete_400_year_cycle_matches_independent_stdlib_iso_answers():
    for ordinal in range(date(2000, 1, 1).toordinal(), date(2400, 1, 1).toordinal()):
        plain = date.fromordinal(ordinal)
        expected = plain.isocalendar()
        value = Pydt(plain.year, plain.month, plain.day)
        assert (value.isoyear(), value.isoweek()) == (expected.year, expected.week)


@pytest.mark.parametrize('year', [1, 4, 100, 400, 1600, 1900, 2000, 2020, 2099, 9999])
@pytest.mark.parametrize('month,day', [(1, 1), (1, 2), (1, 3), (1, 4), (1, 5),
                                        (12, 27), (12, 28), (12, 29), (12, 30), (12, 31)])
def test_year_endpoints_and_52_or_53_week_transitions_match_stdlib(year, month, day):
    plain = date(year, month, day)
    value = Pydt(year, month, day, 23, 59, 59, 999999)
    expected = plain.isocalendar()
    assert (value.isoyear(), value.isoweek()) == (expected.year, expected.week)


def test_shared_iso_query_reads_actual_datetime_storage_without_subclass_hooks():
    class Business(Pydt):
        @property
        def year(self):
            raise AssertionError('public date hook must not be read')
        def isocalendar(self):
            raise AssertionError('business ISO hook must not be called')
    value = Business(2021, 1, 1)
    assert (value.isoyear(), value.isoweek()) == (2020, 53)


@pytest.mark.parametrize("name", ["day_of_year", "days_in_month", "is_leap_year"])
@pytest.mark.parametrize("year,month,day", [(1900, 2, 28), (2000, 2, 29), (2024, 12, 31)])
def test_native_property_reads_stored_fields_and_keeps_its_documentation(name, year, month, day):
    class Child(Pydt):
        year = property(lambda self: 1)
        month = property(lambda self: 1)
        day = property(lambda self: 1)

    date = datetime(year, month, day)
    expected = {
        "day_of_year": date.timetuple().tm_yday,
        "days_in_month": calendar.monthrange(year, month)[1],
        "is_leap_year": calendar.isleap(year),
    }[name]
    descriptor = getattr(Pydt, name)
    assert isinstance(descriptor, property)
    expected_help = {
        "day_of_year": ("day of the year", "1 through 365", "366"),
        "days_in_month": ("calendar month", "28 through 31"),
        "is_leap_year": ("gregorian calendar year", "february 29"),
    }
    doc = descriptor.__doc__.lower()
    assert all(phrase in doc for phrase in expected_help[name])
    assert "none represents" not in doc and doc != descriptor.fget.__doc__.lower()
    assert descriptor.fget(date) == expected
    value = Child(year, month, day)
    assert getattr(value, name) == expected
    with pytest.raises(AttributeError):
        setattr(value, name, expected)


@pytest.mark.parametrize("name", ["day_of_year", "days_in_month", "is_leap_year"])
def test_native_property_bad_receiver_names_the_public_entry(name):
    with pytest.raises(TypeError, match="Pydt[.]" + name):
        getattr(Pydt, name).fget(object())


def test_iso_scalar_queries_match_standard_calendar_boundaries():
    # Include century exceptions, ISO 53-week years and the datetime endpoints.
    for year in (1, 2, 4, 100, 400, 1900, 1999, 9999):
        first = date(year, 1, 1)
        last = date(year, 12, 31)
        for days in range((last - first).days + 1):
            day = first + timedelta(days=days)
            value = Pydt(day.year, day.month, day.day)
            expected = day.isocalendar()
            assert (value.isoyear(), value.isoweek()) == (expected.year, expected.week)


def test_numpy_factory_retains_the_parsers_keyword_constructor_shape():
    class Child(Pydt):
        calls = []
        def __new__(cls, *args, **kwargs):
            cls.calls.append((args, kwargs.copy()))
            return super().__new__(cls, *args, **kwargs)

    value = Child.fromdatetime64(np.datetime64('2024-05-07T12:30:45.123456789'))
    assert type(value) is Child and value.microsecond == 123456
    assert Child.calls == [((), dict(year=2024, month=5, day=7, hour=12,
        minute=30, second=45, microsecond=123456, tzinfo=None, fold=0))]


def test_local_timezone_resolves_at_first_use_and_then_stays_cached():
    from rstimes_test_support.subproc import run_isolated_python
    code = """import os
os.environ['TZ'] = 'UTC'
import rstimes
os.environ['TZ'] = 'America/New_York'
from rstimes.pydt import _local_timezone
assert str(_local_timezone()) == 'America/New_York'
os.environ['TZ'] = 'UTC'
assert str(_local_timezone()) == 'America/New_York'
"""
    run_isolated_python('-c', code, check=True)
