"""Scalar epoch boundary, callback and public export contracts."""

import ast
from datetime import datetime, timedelta, timezone, tzinfo
import inspect
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

import rstimes
from rstimes import Delta, Pydt, from_unix_ms, parse_to_epoch, to_unix_ms

pytestmark = pytest.mark.core


UTC = timezone.utc
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
MIN_MS = -62_135_596_800_000
MAX_MS = 253_402_300_799_999


@pytest.mark.parametrize("field", ["unit", "input_unit"])
@pytest.mark.parametrize("character", ["x", "月", "🌙"])
def test_unit_preview_uses_native_code_points(field, character):
    calls = []

    class Literal(str):
        def __repr__(self):
            calls.append("repr")
            raise AssertionError

        def __len__(self):
            raise AssertionError

    text = Literal(character * 1_000_000)
    with pytest.raises(ValueError) as caught:
        parse_to_epoch(0, **{field: text})
    preview = repr(character * 96) + "... (length 1000000)"
    assert str(caught.value).startswith(f"parse_to_epoch(): {field}={preview}: ")
    with pytest.raises(ValueError, match=field) as invalid:
        parse_to_epoch(0, **{field: Literal("x" * 100 + "\ud800")})
    assert type(invalid.value) is ValueError
    assert type(invalid.value.__cause__) is UnicodeEncodeError
    assert calls == []


def test_binding_precedes_invalid_unit_resolution():
    with pytest.raises(TypeError) as caught:
        parse_to_epoch(EPOCH, "bad", strict=1)
    assert "strict" in " ".join([str(caught.value), *getattr(caught.value, "__notes__", [])])
    with pytest.raises(ValueError, match="input_unit"):
        parse_to_epoch(EPOCH, input_unit="bad")


@pytest.mark.parametrize("number", [-1, -(2**63) - 1, 2**63, 2**127 - 1, -(2**127)])
def test_integer_width_and_negative_floor(number):
    assert parse_to_epoch(number, "us", input_unit="ns") == number // 1000


def test_subclass_timezone_attribute_remains_observable():
    class Date(datetime):
        @property
        def tzinfo(self):
            raise LookupError("timezone read")

    date = Date(1970, 1, 1, tzinfo=UTC)
    with pytest.raises(LookupError, match="timezone read"):
        parse_to_epoch(date)
    assert parse_to_epoch(date, ignoretz=True) == 0


@pytest.mark.parametrize("ignore", [True, False])
@pytest.mark.parametrize("unit, scale", [("s", 10**9), ("ms", 10**6), ("us", 1000), ("ns", 1)])
def test_utc_projection(ignore, unit, scale):
    for value in (datetime.min, datetime(1969, 12, 31, 23, 59, 59, 999999),
                  datetime(2400, 2, 29), datetime.max):
        date = value.replace(tzinfo=UTC)
        us = (date - EPOCH) // timedelta(microseconds=1)
        assert parse_to_epoch(date, unit, ignoretz=ignore) == us * 1000 // scale


@pytest.mark.parametrize("number", [MIN_MS, -1, 0, MAX_MS])
def test_integer_storage_and_utc_singleton(number):
    class Tick(int):
        def __index__(self):
            raise AssertionError

        def __int__(self):
            raise AssertionError

    result = from_unix_ms(value=Tick(number))
    assert type(result) is datetime and result.tzinfo is UTC and result.fold == 0
    assert result == EPOCH + timedelta(milliseconds=number)


@pytest.mark.parametrize("number", [MIN_MS - 1, MAX_MS + 1, 10**100, -(10**100)])
def test_range_note(number):
    class Large(int):
        pass

    with pytest.raises(OverflowError, match="range") as caught:
        from_unix_ms(Large(number))
    assert str(caught.value).startswith("from_unix_ms(): value=<Large>:")


def test_bad_arguments():
    with pytest.raises(TypeError, match="boolean values"):
        from_unix_ms(True)
    with pytest.raises(TypeError, match="value must be a datetime"):
        to_unix_ms(1)
    with pytest.raises(ValueError, match="value must be timezone-aware"):
        to_unix_ms(datetime.min)


@pytest.mark.parametrize("date, offset", [(datetime.min, 1), (datetime.max, -1)])
def test_submillisecond_overflow(date, offset):
    with pytest.raises(OverflowError, match="range") as caught:
        to_unix_ms(date.replace(tzinfo=timezone(timedelta(microseconds=offset))))
    assert str(caught.value).startswith("to_unix_ms(): value=<datetime>:")


@pytest.mark.parametrize("date, name", [(datetime.min, "Etc/GMT-1"), (datetime.max, "Etc/GMT+1")])
def test_zoneinfo_utc_range(date, name):
    with pytest.raises(OverflowError, match="range") as caught:
        to_unix_ms(date.replace(tzinfo=ZoneInfo(name)))
    assert str(caught.value).startswith("to_unix_ms(): value=<datetime>:")


def test_offsets_and_fold():
    zone = ZoneInfo("America/New_York")
    for fold, expected in enumerate([1_636_263_000_000, 1_636_266_600_000]):
        assert to_unix_ms(datetime(2021, 11, 7, 1, 30, tzinfo=zone, fold=fold)) == expected
    assert to_unix_ms(EPOCH.replace(tzinfo=timezone(timedelta(microseconds=1)))) == -1
    assert to_unix_ms(Pydt(1970, 1, 1, tzinfo=UTC)) == 0


def test_custom_zone_repeats_offset_during_astimezone():
    calls = []

    class Zone(tzinfo):
        def utcoffset(self, date):
            calls.append(date)
            return timedelta(hours=len(calls))

    value = EPOCH.replace(tzinfo=Zone())
    assert to_unix_ms(value) == -7_200_000
    assert calls == [value, value]


STEPS = ["utcoffset", "astimezone", "sub", "days", "seconds", "microseconds"]


@pytest.mark.parametrize("failure", [None, *STEPS])
def test_callback_order_and_previously_owned_error(failure):
    with pytest.raises(ValueError) as initial:
        Delta(hour=24)
    error = initial.value
    original = error.args
    calls = []

    def step(name):
        calls.append(name)
        if name == failure:
            raise error

    class Difference:
        def __getattr__(self, name):
            step(name)
            return {"days": -1, "seconds": 86399, "microseconds": 999999}[name]

    class Date(datetime):
        def utcoffset(self):
            step("utcoffset")
            return timedelta()

        def astimezone(self, zone):
            step("astimezone")
            assert zone is UTC
            return self

        def __sub__(self, other):
            step("sub")
            assert other == EPOCH
            return Difference()

    value = Date(1970, 1, 1, tzinfo=UTC)
    if failure is None:
        assert to_unix_ms(value) == -1
        assert calls == STEPS
    else:
        with pytest.raises(ValueError) as caught:
            to_unix_ms(value)
        assert caught.value is error and error.args == original
        note, = error.__notes__
        assert (note.field, note.preview) == ("value", "<Date>")
        assert calls == STEPS[:STEPS.index(failure) + 1]


@pytest.mark.parametrize("function", [from_unix_ms, to_unix_ms])
def test_root_signature_and_documentation(function):
    assert function.__module__ == "rstimes"
    assert str(inspect.signature(function)) == "(value)"
    stub = Path(rstimes.__file__).with_suffix(".pyi")
    declaration = next(node for node in ast.parse(stub.read_text(encoding="utf-8")).body
                       if isinstance(node, ast.FunctionDef) and node.name == function.__name__)
    doc = ast.get_docstring(declaration)
    assert doc is not None
    summary, details = doc.split("\n\n", 1)
    assert summary == summary.strip() and len(summary.splitlines()) == 1
    assert function.__doc__ == summary
    for section in ("Parameters", "Returns", "Raises", "Examples"):
        assert f"\n{section}\n{'-' * len(section)}\n" in details
    assert f">>> {function.__name__}(" in details


def test_epoch_identity_reentry_and_timedelta_subclass():
    epochs = []

    class Difference(timedelta):
        @property
        def days(self):
            return 2

    class Date(datetime):
        def __sub__(self, other):
            epochs.append(other)
            if len(epochs) == 1:
                assert to_unix_ms(self) == 172_800_000
                return timedelta(days=-2, microseconds=-1)
            return Difference()

    assert to_unix_ms(Date(1970, 1, 1, tzinfo=UTC)) == -172_800_001
    assert len(epochs) == 2
    assert epochs[0] is epochs[1]
    assert type(epochs[0]) is datetime and epochs[0] == EPOCH
