"""Missing object rows retain lazy defaults, iteration and argument validation."""
import polars as pl
import pytest

from rstimes import Pldt
from rstimes.errors import ParseError

pytestmark = pytest.mark.polars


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

    if sys._is_gil_enabled():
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
        writer.join(timeout=10)
        assert not writer.is_alive()


@pytest.mark.parametrize("mode", ["mixed", "iterator", "race"])
# Force a source edit at the callback boundary without timing assumptions.
@pytest.mark.narrow_probe
def test_default_date_is_frozen_but_text_rules_follow_callbacks(mode):
    import sys
    from datetime import datetime, timedelta, timezone
    from threading import Event, Thread

    from rstimes import Configs

    if mode == "race" and sys._is_gil_enabled():
        pytest.skip("concurrent replacement requires free-threaded Python")

    class Text(str):
        pass

    class ChangeMonth(datetime):
        def utcoffset(self):
            calls.append(self.day)
            cfg.add_month("jan", 2)
            # Replaying the prefix would now fail. Read a real str subclass
            # after the callback as well as the exact final string.
            values[0] = "invalid"
            values[-2] = Text("12:30")
            return timedelta(0)

    date = ChangeMonth(2024, 1, 5, tzinfo=timezone.utc)
    january = 1_705_235_400_000_000
    february = 1_707_913_800_000_000
    cfg = Configs()
    calls = []
    values = ["12:30"] * 4 + ["14 Jan 2024 12:30"]
    if mode != "race":
        values[-3] = date
        data = iter(values) if mode == "iterator" else values
        result = Pldt.parse(data, default="14 Jan 2024", cfg=cfg, tz="UTC", unit="us")
    else:
        from rstimes._pldt.tz import prepare_timezone

        cfg.add_tzone("Asia/Shanghai")
        values[0] = "20:30 Asia/Shanghai"
        ready, replaced = Event(), Event()

        def replace():
            if ready.wait(timeout=10):
                values[-3] = date
                replaced.set()

        def synchronize(frame, event, arg):
            # The all-text scan has completed and row zero is being localized.
            if event == "call" and frame.f_code is prepare_timezone.__code__:
                if frame.f_locals["parameter"] is None and not ready.is_set():
                    ready.set()
                    assert replaced.wait(timeout=10)

        writer = Thread(target=replace)
        previous = sys.getprofile()
        writer.start()
        try:
            sys.setprofile(synchronize)
            result = Pldt.parse(values, default="14 Jan 2024", cfg=cfg, tz="UTC", unit="us")
        finally:
            sys.setprofile(previous)
            writer.join(timeout=15)
            assert not writer.is_alive()
        assert replaced.is_set()

    assert calls == [5]
    assert result.to_physical().to_list() == [
        january, january, 1_704_412_800_000_000, january, february,
    ]


# Force a source edit at the callback boundary without timing assumptions.
@pytest.mark.narrow_probe
def test_live_list_downgrade_keeps_prepared_default_and_refreshes_rules():
    import sys
    from datetime import datetime, timedelta, timezone

    from rstimes import Configs
    from rstimes._pldt.tz import prepare_timezone

    cfg = Configs()
    cfg.add_tzone("Asia/Shanghai")
    events = []
    values = ["20:30:00.123456 Asia/Shanghai", "00:00", "00:00", "14 Jan 2024 12:30"]

    class Text(str):
        pass

    class ChangeMonth(datetime):
        def utcoffset(self):
            events.append("utcoffset")
            cfg.add_month("jan", 2)
            values[0] = "invalid"
            values[-2] = Text("12:30")
            return timedelta(0)

    def replace_next(frame, event, arg):
        if event != "call" or frame.f_code is not prepare_timezone.__code__:
            return
        if frame.f_locals["parameter"] is None:
            # The first row already used the default, but the live iterator
            # has not read the second item of the all-str list yet.
            events.append(frame.f_locals["value"].key)
            if len(events) == 1:
                values[1] = ChangeMonth(2024, 1, 5, tzinfo=timezone.utc)

    previous = sys.getprofile()
    try:
        sys.setprofile(replace_next)
        result = Pldt.parse(values, default="14 Jan 2024", cfg=cfg, tz="UTC", unit="us")
    finally:
        sys.setprofile(previous)

    assert events == ["Asia/Shanghai", "utcoffset"]
    assert result.dtype == pl.Datetime("us", "UTC")
    assert len(result) == 4
    assert result.to_physical().to_list() == [
        1_705_235_400_123_456,  # Jan 14, 20:30 in Shanghai
        1_704_412_800_000_000,  # Jan 5, midnight UTC
        1_705_235_400_000_000,  # frozen Jan 14 default
        1_707_913_800_000_000,  # explicit Jan now means February
    ]
