"""Exception ownership and positions across public scalar and column entries."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event

import polars as pl
import pytest

from rstimes import Configs, Delta, Pddt, Pldt, Pydt, parse
from rstimes.errors import ParseError

pytestmark = [pytest.mark.pandas, pytest.mark.polars]


@pytest.mark.parametrize("entry,call", [
    ("Pydt", lambda: Pydt(True)),
    ("Pddt", lambda: Pddt([True])),
    ("Pldt", lambda: Pldt([True])),
    ("Series.pldt.diff", lambda: pl.Series([1]).pldt.diff(True, "D")),
    ("Expr.pldt.diff", lambda: pl.col("stamp").pldt.diff(True, "D")),
    ("parse", lambda: parse(True)),
    ("Delta", lambda: Delta(years=True)),
    ("Configs.set_month", lambda: Configs().set_month({"token": True})),
])
def test_boolean_numeric_input_is_an_owned_type_error(entry, call):
    with pytest.raises(TypeError) as caught:
        call()
    assert type(caught.value) is TypeError
    assert str(caught.value).startswith(f"{entry}():")
    assert not getattr(caught.value, "__notes__", ())


@pytest.mark.parametrize("call,error", [
    (parse, ParseError),
    (lambda text: Pddt([0], unit=text), ValueError),
    (lambda text: Pldt([0], unit=text), ValueError),
])
def test_invalid_text_preview_stops_at_96_code_points(call, error):
    prefix = "界" * 96
    text = prefix + "锚" + "不可见" * 10000
    with pytest.raises(error) as caught:
        call(text)
    message = str(caught.value)
    assert prefix in message and "锚" not in message
    assert str(len(text)) in message and len(message) < 512


def test_delta_restores_metadata_only_for_matching_v2_fields():
    class TaggedDelta(Delta):
        __slots__ = ("tag",)

    value = TaggedDelta(nanoseconds=1)
    original_hash = hash(value)
    marker, version, fields, _ = value.__getstate__()
    assert (marker, version) == ("rstimes.delta", 2)
    value.__setstate__((None, {"tag": "pair"}))
    assert value.tag == "pair"
    value.__setstate__((marker, 2, fields, (None, {"tag": "snapshot"})))
    assert value.tag == "snapshot"

    other_fields = Delta(nanoseconds=2).__getstate__()[2]
    assert other_fields != fields
    for invalid in (("unknown", 2, fields), (marker, 20, fields), (marker, 2, other_fields)):
        with pytest.raises(ValueError):
            value.__setstate__((*invalid, (None, {"tag": "invalid"})))
        assert value.tag == "snapshot"
        assert value.nanoseconds == 1 and value.__getstate__()[2] == fields
        assert hash(value) == original_hash


def test_callback_rethrow_preserves_previous_library_error():
    with pytest.raises(ValueError) as caught:
        Pldt([], unit="bad")
    original = caught.value
    original.add_note("user note")
    cause = RuntimeError("user cause")
    args = original.args

    class Index:
        def __index__(self):
            raise original from cause

    with pytest.raises(ValueError) as repeated:
        Pydt(2024, 1, 1).add(hours=Index())
    assert repeated.value is original and original.args == args
    assert original.__cause__ is cause
    user, context = original.__notes__
    assert user == "user note" and "Pydt.add" in context and "hours" in context


def test_shared_callback_error_keeps_each_threads_position(monkeypatch):
    """Force A locate, B locate, A unwind, B unwind on the same exception."""
    import rstimes.pddt as pandas_adapter
    import rstimes._pldt.input as polars_adapter
    from rstimes.errors import _raise_argument_context

    original = RuntimeError("shared")
    original.add_note("history")
    cause = ValueError("cause")
    first_located = Event()
    both_located = Barrier(2, timeout=30)
    first_finished = Event()

    def finish(error, entry, *args):
        assert error is original
        if entry == "Pddt":
            first_located.set()
        both_located.wait()
        if entry != "Pddt":
            assert first_finished.wait(30)
        _raise_argument_context(error, entry, *args)

    monkeypatch.setattr(pandas_adapter, "_raise_argument_context", finish)
    monkeypatch.setattr(polars_adapter, "_raise_argument_context", finish)

    def failing_items(count):
        yield from ["2024-01-01"] * count
        if count == 4:
            assert first_located.wait(30)
        raise original from cause

    def invoke(call, count):
        with pytest.raises(RuntimeError) as caught:
            call(failing_items(count))
        assert caught.value is original
        if count == 1:
            first_finished.set()

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(invoke, Pddt, 1)
        second = pool.submit(invoke, Pldt.fromisoformat, 4)
        first.result(timeout=60)
        second.result(timeout=60)
    assert original.args == ("shared",) and original.__cause__ is cause
    history, pandas_note, polars_note = original.__notes__
    assert history == "history"
    assert "Pddt()" in pandas_note and "data[1]" in pandas_note and "dtstr" not in pandas_note
    assert "Pldt.fromisoformat()" in polars_note and "dtstr[4]" in polars_note and "data[" not in polars_note


def test_date_export_checks_python_year_capacity():
    source = Pddt(["0000-01-01"], unit="us")
    with pytest.raises(OverflowError) as caught:
        _ = source.date
    assert str(caught.value).startswith("Pddt.date():")
    assert source.year.tolist() == [0]
