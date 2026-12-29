"""Regression probes for the timestamp, diff and replace native boundaries."""

from datetime import UTC, datetime, timedelta, tzinfo
from inspect import Parameter, signature

import numpy as np
import pytest

from rstimes import Pydt
from rstimes.pydt import _UNSET

pytestmark = pytest.mark.core


@pytest.mark.parametrize("factory", [Pydt.fromtimestamp, Pydt.utcfromtimestamp])
def test_timestamp_index_boundary(factory):
    calls = []
    failure = OverflowError("inside index")

    class Index:
        def __init__(self, result):
            self.result = result

        def __index__(self):
            calls.append("index")
            if self.result is failure:
                raise failure
            return self.result

    def convert(value):
        if factory.__name__ == "fromtimestamp":
            return factory(value, UTC)
        return factory(value)

    for value in (1, np.int64(1), Index(1)):
        assert convert(value) == datetime(1970, 1, 1, 0, 0, 1, tzinfo=UTC)
    for value in (True, np.bool_(True)):
        with pytest.raises(TypeError, match="boolean values"):
            convert(value)
    for value in (2**200, Index(2**200), 253402300800):
        diagnostic = r"\b1\b.*\b9999\b" if value == 253402300800 else "ts=.*range"
        with pytest.raises(OverflowError, match=diagnostic):
            convert(value)
    with pytest.raises(OverflowError) as caught:
        convert(Index(failure))
    assert caught.value is failure
    assert failure.__notes__ == [f"Pydt.{factory.__name__}(): ts=<Index> failed"]
    assert calls == ["index"] * 3


def test_fromseconds_prefers_index_and_projects_down():
    calls = []

    class Both:
        def __float__(self):
            calls.append("float")
            return -0.0000006

        def __index__(self):
            calls.append("index")
            return 1

    assert Pydt.fromseconds(-0.0000006) == datetime(1969, 12, 31, 23, 59, 59, 999999)
    assert Pydt.fromseconds(Both()).second == 1
    assert Pydt.utcfromtimestamp(Both()).second == 1
    assert calls == ["index", "index"]


def test_diff_checks_options_before_parsing_and_offsets():
    events = []

    class Seconds:
        def __index__(self):
            events.append("index")
            return 0

    class Invalid:
        def __bool__(self):
            raise AssertionError("no truth coercion")

        def __str__(self):
            raise AssertionError("no text coercion")

    class Zone(tzinfo):
        def utcoffset(self, value):
            events.append((value.day, type(value)))
            return timedelta(0)

        def dst(self, value):
            return timedelta(0)

    left = Pydt(1970, 1, 2, tzinfo=Zone())
    right = Pydt(1970, 1, 1, tzinfo=Zone())
    events.clear()
    bad = Invalid()
    with pytest.raises(TypeError, match="unit") as caught:
        left.diff(bad, bad, bad, "both")
    assert type(caught.value) is TypeError
    assert not getattr(caught.value, "__notes__", ())
    assert events == []

    seconds = Seconds()
    naive = Pydt(1970, 1, 2)
    assert naive.diff(seconds, "D", False, "both") == 2
    assert events == ["index"]
    events.clear()
    for unit, absolute, inclusive, field in (
        (bad, False, "both", "unit"),
        ("D", bad, "both", "absolute"),
        ("D", False, bad, "inclusive"),
    ):
        with pytest.raises(TypeError) as caught:
            naive.diff(seconds, unit, absolute, inclusive)
        assert type(caught.value) is TypeError
        assert str(caught.value).startswith(f"Pydt.diff(): {field}=")
        assert not getattr(caught.value, "__notes__", ())
        assert events == []
    for unit, parameter in ((bad, "unit"), ("D", "inclusive")):
        with pytest.raises(TypeError) as caught:
            left.diff(right, unit, False, bad)
        assert type(caught.value) is TypeError
        assert str(caught.value).startswith(f"Pydt.diff(): {parameter}=")
        assert events == []
    for unit, parameter in (("invalid", "unit"), ("D", "inclusive")):
        with pytest.raises(ValueError, match=parameter) as caught:
            left.diff(right, unit, False, "invalid")
        assert type(caught.value) is ValueError
        assert not getattr(caught.value, "__notes__", ())
        assert events == []
    for other in (right, datetime(1970, 1, 1, tzinfo=Zone())):
        assert left.diff(other, "D", np.bool_(True)) == 1
        assert events == [(2, Pydt), (1, datetime)]
        events.clear()
    assert left.diff("1970-01-01T00:00:00Z", "D") == 1
    assert events == [(2, Pydt)]


def test_diff_parser_callback_failure_keeps_identity_and_note():
    failure = OverflowError("seconds callback")
    calls = []

    class Seconds:
        def __index__(self):
            calls.append("index")
            raise failure

    with pytest.raises(OverflowError) as caught:
        Pydt(2024, 1, 1).diff(Seconds(), "D")
    assert calls == ["index"]
    assert caught.value is failure
    assert failure.__notes__ == ["Pydt.diff(): dtobj=<Seconds> failed"]


def test_diff_unit_semantics_precede_offset_failure():
    failure = RuntimeError("offset")
    calls = []

    class Zone(tzinfo):
        def utcoffset(self, value):
            calls.append(value.day)
            raise failure

        def dst(self, value):
            return timedelta(0)

    left = Pydt(2024, 1, 2, tzinfo=Zone())
    right = datetime(2024, 1, 1, tzinfo=Zone())
    calls.clear()
    with pytest.raises(ValueError, match="unit") as invalid:
        left.diff(right, "invalid", False, "invalid")
    assert type(invalid.value) is ValueError
    assert calls == []
    with pytest.raises(RuntimeError) as caught:
        left.diff(right, "D")
    assert calls == [2]
    assert caught.value is failure
    assert failure.__notes__ == ["Pydt.diff(): processing arguments failed"]


def test_replace_defaults_and_both_constructor_paths():
    class Child(Pydt):
        pass

    parameters = signature(Pydt.replace).parameters
    assert parameters["tzinfo"].default is _UNSET
    assert parameters["fold"].kind is Parameter.KEYWORD_ONLY
    for name in ("year", "month", "day", "hour", "minute", "second", "microsecond", "fold"):
        assert parameters[name].default is None
    for cls in (Pydt, Child):
        value = cls(2020, 2, 2, tzinfo=UTC)
        assert value.replace().tzinfo is UTC
        assert value.replace(tzinfo=None).tzinfo is None
        changed = value.replace(2021, 3, 4, 5, 6, 7, 8)
        assert type(changed) is cls
        assert changed == datetime(2021, 3, 4, 5, 6, 7, 8, UTC)
        with pytest.raises(TypeError, match="boolean"):
            value.replace(month=True)
        with pytest.raises(ValueError):
            value.replace(day=32)
