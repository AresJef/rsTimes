"""Missing object rows retain lazy defaults, iteration and argument validation."""
import polars as pl
import pytest

from rstimes import Pldt
from rstimes.errors import ParseError


@pytest.mark.parametrize("unit", ["ms", "us", "ns"])
def test_missing_object_rows_do_not_read_an_irrelevant_default(unit):
    values = [None, None, None]
    result = Pldt.parse(iter(values), unit=unit, name="events", default="May 7")
    assert result.dtype == pl.Datetime(unit)
    assert result.name == "events"
    assert result.to_physical().to_list() == values
    assert values == [None, None, None]


def test_iterator_failure_after_missing_rows_keeps_identity_and_order():
    error = RuntimeError("missing-input iterator sentinel")
    events = []

    def values():
        for index in range(3):
            events.append(index)
            yield None
        events.append("failure")
        raise error

    with pytest.raises(RuntimeError) as caught:
        Pldt.parse(values(), unit="ns")
    assert caught.value is error
    assert events == [0, 1, 2, "failure"]


def test_invalid_configs_are_checked_before_missing_iterator_rows():
    events = []

    def values():
        events.append("read")
        yield None

    with pytest.raises(TypeError, match="cfg"):
        Pldt.parse(values(), cfg=object())
    assert events == []


@pytest.mark.parametrize("carrier", [list, tuple])
def test_missing_text_does_not_prepare_invalid_default(carrier):
    values = carrier(["NaT", ""])
    assert Pldt.parse(values, default="invalid default").null_count() == 2
    assert Pldt.fromisoformat(values).null_count() == 2
    with pytest.raises(ParseError, match=r"data\[0\]"):
        Pldt.parse(carrier(["2024-01-01"]), default="invalid default")


@pytest.mark.parametrize("factory", [Pldt.parse, Pldt.fromisoformat])
def test_collection_reservation_never_probes_external_length_or_replays(factory):
    events = []
    marker = RuntimeError("iterator failure")

    class Values:
        def __len__(self):
            raise AssertionError("length requested")

        def __iter__(self):
            events.append("start")
            yield "NaT"
            events.append("failure")
            raise marker

    with pytest.raises(RuntimeError) as caught:
        factory(Values())
    assert caught.value is marker
    assert events == ["start", "failure"]


def test_concurrent_list_replacements_keep_current_scalar_type():
    import sys
    from datetime import datetime
    from threading import Event, Thread

    if getattr(sys, "_is_gil_enabled", lambda: True)():
        pytest.skip("requires free-threaded Python")

    text = "1970-01-01"
    date = datetime(1970, 1, 2)
    values = [text] * 4096
    started = Event()
    stop = Event()

    def replace():
        while not stop.is_set():
            values[-1] = date
            started.set()
            values[-1] = text

    writer = Thread(target=replace)
    writer.start()
    try:
        assert started.wait(5)
        for _ in range(32):
            result = Pldt.parse(values, unit="ms").to_physical()
            assert len(result) == len(values)
            assert result[-1] in (0, 86_400_000)
    finally:
        stop.set()
        writer.join()
