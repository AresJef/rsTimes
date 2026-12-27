"""Host snapshots, delayed target validation and compact expression plans."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
import io
import pickle
import subprocess
import sys
import threading
import zoneinfo

import numpy as np
import polars as pl
import pytest

from rstimes import Configs, Delta, Pldt, _native
from rstimes._pldt import input as inputs, transform, tz

pytestmark = pytest.mark.polars


@pytest.mark.parametrize("cls", [pl.Series, Pldt])
@pytest.mark.parametrize("method", ["is_month", "add", "replace", "add_delta"])
def test_append_after_source_capture(cls, method):
    name = "a\0b"
    source = cls(pl.Series(name, [0, None], dtype=pl.Datetime("us")))
    tail = pl.Series(name, [9], dtype=source.dtype)
    calls = []

    def append():
        calls.append(source.name)
        source.append(tail)

    class Index:
        def __index__(self):
            append()
            return 1

    class Callback(Delta):
        def __radd__(self, other):
            assert other is source
            append()
            return pl.Series("callback", [3, None], dtype=source.dtype)

    if method == "is_month":
        result = source.pldt.is_month(Index())
        assert result.to_list() == [True, False]
    elif method == "add_delta":
        result = source.pldt.add_delta(Callback())
        assert result.to_physical().to_list() == [3, None]
    else:
        result = source.pldt.add(days=Index()) if method == "add" else source.pldt.replace(day=Index())
        assert result.to_physical().to_list() == [86_400_000_000 if method == "add" else 0, None]
    assert calls == [name]
    assert source.name == result.name == name
    assert source.to_physical().to_list() == [0, None, 9]


def test_default_prefix_and_live_rules(monkeypatch):
    name = "t\0ime"
    source = pl.concat([pl.Series(name, [None, "NaT"]), pl.Series(name, ["14 Jan 2024"])], rechunk=False)
    original = inputs._pldt_prepare_text
    cfg = Configs()
    calls = []

    def prepare(**kwargs):
        calls.append(kwargs["default"])
        source.append(pl.Series(name, ["bad"]))
        cfg.add_month("jan", 2)
        return original(**kwargs)

    monkeypatch.setattr(inputs, "_pldt_prepare_text", prepare)
    result = Pldt.parse(source, default=date(2024, 1, 1), cfg=cfg)
    assert calls == [date(2024, 1, 1)]
    assert source.name == result.name == name and len(source) == 4
    assert result.to_list() == [None, None, datetime(2024, 2, 14)]
    empty = pl.Series([None, "NaT", ""], dtype=pl.String)
    assert Pldt.parse(empty, default=object()).null_count() == 3


def test_object_callback_preserves_prefix_and_uses_live_rules():
    cfg = Configs()

    class Text(str):
        def __str__(self):
            raise AssertionError("must read stored text")

    class Change(datetime):
        def utcoffset(self):
            values[0] = "bad"
            cfg.add_month("jan", 2)
            return timedelta(0)

    values = [Text("14 Jan 2024"), Change(2024, 1, 2, tzinfo=timezone.utc), Text("14 Jan 2024")]
    result = Pldt.parse(iter(values), cfg=cfg, tz="UTC")
    assert result.to_physical().to_list() == [1705190400000000, 1704153600000000, 1707868800000000]
    assert Pldt.parse(pl.Series(["12:30"]), default=Text("2024-01-02"))[0] == datetime(2024, 1, 2, 12, 30)


def test_single_capture_and_business_construction():
    events = []

    class Plain(pl.Series):
        def __getattribute__(self, name):
            if name == "_s":
                events.append(name)
            return super().__getattribute__(name)

    plain = Plain("s", [1], dtype=pl.Datetime("us"))
    events.clear()
    result = plain.pldt.add(days=1)
    assert type(result) is Pldt and events == ["_s"]

    class AuditSeries(pl.Series):
        def __init__(self, carrier):
            events.append(type(carrier))
            super().__init__(carrier)

    class Business(Pldt, AuditSeries):
        pass

    events.clear()
    original = Business([1], unit="us")
    assert type(original.add(days=1)) is Business
    assert events == [pl.Series, pl.Series]
    assert type(original.year) is pl.Series
    assert type(original - original) is pl.Series
    assert events == [pl.Series, pl.Series]

    marker = object()

    class Foreign(Pldt):
        def __new__(cls, value):
            if type(value) is pl.Series:
                events.append(value.name)
                return marker
            return super().__new__(cls)

    events.clear()
    assert Foreign([0]).add(days=1) is marker
    assert events == [""]


def test_plain_sdk_and_duration_restore_only_output_names():
    source = Pldt([3, None], unit="ns", name="a\0b")
    other = Pldt([1, 2], unit="ns", name="c\0d")
    for result, dtype in ((source.pldt.diff(other, "ns"), pl.Int64), (source - other, pl.Duration("ns"))):
        assert type(result) is pl.Series and result.name == source.name == "a\0b"
        assert result.dtype == dtype and result.to_physical().to_list() == [2, None]
    assert other.name == "c\0d"


def test_constructor_has_no_external_writable_alias():
    array = np.array([1, 2], dtype=np.int64)
    direct = Pldt(array, unit="us", copy=False)
    copied = Pldt(pl.Series(array, dtype=pl.Int64), unit="us", copy=True)
    array[:] = 10
    for result in (direct, copied):
        assert result.to_physical().to_list() == [1, 2]


def test_cold_missing_zoneinfo_and_pure_series():
    from rstimes_test_support.subproc import run_isolated_python

    result = run_isolated_python( "-c", """
import sys, zoneinfo
import polars as pl
from rstimes import _native
_native._pldt_native(pl.Series([1]), pl.Series, "us")
assert "rstimes.pldt" not in sys.modules
import importlib
for name in tuple(sys.modules):
    if name == "tzdata" or name.startswith("tzdata."):
        del sys.modules[name]
sys.modules["tzdata"] = None
zoneinfo.reset_tzpath(())
importlib.invalidate_caches()
zoneinfo.ZoneInfo.clear_cache()
assert not any(name.startswith("tzdata.") for name in sys.modules)
for name in ("UTC", "America/New_York"):
    try:
        zoneinfo.ZoneInfo.no_cache(name)
    except zoneinfo.ZoneInfoNotFoundError:
        pass
    else:
        raise AssertionError(name)
from rstimes import Pldt
try:
    Pldt([], tz="x" * 10000)
except ValueError as error:
    assert len(str(error)) < 1000
else:
    raise AssertionError("invalid long target")
key = "America/New_York"
_native._pldt_named_zone_context(key)
for call in (lambda: Pldt([], unit="us", tz=key), lambda: pl.col("t").pldt.tz_localize(key)):
    try:
        call()
    except ValueError as error:
        while error is not None and not isinstance(error, zoneinfo.ZoneInfoNotFoundError):
            error = error.__cause__
        assert error is not None
    else:
        raise AssertionError("native rules cannot authorize a target")
""", timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr


def test_target_origin_and_policy_isolation():
    class Custom(zoneinfo.ZoneInfo):
        pass

    assert tz.prepare_timezone("LOCAL").key == tz.prepare_timezone("local").key
    assert tz.prepare_timezone("Etc/UTC").key == "UTC"
    data = tz.prepare_timezone("America/New_York").plugin_kwargs()["data"]
    for zone in (Custom("UTC"), zoneinfo.ZoneInfo.from_file(io.BytesIO(data), key="America/New_York")):
        with pytest.raises(ValueError):
            tz.prepare_timezone(zone)
    with pytest.raises(ValueError) as caught:
        # An invalid normalized path fails before optional tzdata accesses
        # a filesystem with a platform-specific component length limit.
        tz.prepare_timezone("../" + "x" * 10000)
    assert len(str(caught.value)) < 1000

    class NoEquality:
        def __eq__(self, other):
            raise AssertionError("unexpected equality")

    for args in ((NoEquality(), "raise"), ("raise", NoEquality())):
        with pytest.raises((TypeError, ValueError)):
            tz._timezone_policy(*args, expression=True)
    policy, mask, scalar = tz._timezone_policy("raise", "raise", expression=True)
    assert policy is tz._STRICT_POLICY and mask is None and not scalar
    for owner in (policy, tz.prepare_timezone("America/New_York")):
        payload = owner.plugin_kwargs()
        expected = payload.copy()
        payload.clear()
        assert owner.plugin_kwargs() == expected
    assert type(data) is bytes


@pytest.mark.parametrize("target", ["Series", "Pldt", "public_type"])
@pytest.mark.parametrize("mode", ["retry", "reenter", "concurrent"])
def test_cold_wrapper(target, mode):
    subprocess.run([sys.executable, "-I", "-B", __file__, target, mode], check=True, timeout=30)


def cold_wrapper(target, mode):
    cls = pl.Series if target == "Series" else Pldt
    source = pl.Series("t", [7, None])
    original = cls._from_pyseries
    barrier = threading.Barrier(4, timeout=10)
    calls = []
    failure = RuntimeError("wrapper failure")

    def export():
        result = _native._pldt_native(source, cls, "us")
        assert type(result) is cls and result.name == "t"

    def observe(owner):
        calls.append(owner)
        if mode == "concurrent":
            barrier.wait()
        elif len(calls) == 1:
            if mode == "retry":
                raise failure
            export()

    if target == "public_type":
        module = sys.modules["rstimes.pldt"]

        class ModuleHook(type(module)):
            def __getattribute__(self, name):
                if name == "Pldt":
                    observe(cls)
                return super().__getattribute__(name)

        module.__class__ = ModuleHook
    else:
        class Hook:
            def __get__(self, obj, owner):
                observe(owner)
                return original

        cls._from_pyseries = Hook()
    if mode == "concurrent":
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda _: export(), range(4)))
    else:
        if mode == "retry":
            with pytest.raises(RuntimeError) as caught:
                export()
            assert caught.value is failure
        export()
    export()
    assert calls == [cls] * (4 if mode == "concurrent" else 2)


def test_compact_producer_and_round_trip(monkeypatch):
    saved = []
    register = transform.register_plugin_function

    def capture(**kwargs):
        saved.append(kwargs)
        return register(**kwargs)

    monkeypatch.setattr(transform, "register_plugin_function", capture)
    frame = pl.DataFrame({"t": [datetime(2024, 1, 1), None], "n": [1, 2], "mask": [True, False]})
    column = pl.col("t").pldt
    static = column.to_datetime(day=2)
    mixed = column.add(months=pl.col("n"), days=pl.col("n").max())
    concrete = column.replace(day=2, ambiguous=[True, False])
    dynamic = column.replace(day=2, ambiguous=pl.col("mask"))
    assert [item["is_elementwise"] for item in saved] == [True, False, False, False]
    assert [item["kwargs"]["layout"]["mask"] for item in saved] == [False, False, False, True]
    assert [len(item["args"]) for item in saved] == [1, 3, 1, 2]
    assert [i for i, slot in enumerate(saved[1]["kwargs"]["layout"]["slots"]) if slot is None] == [2, 4]
    for original in (static, mixed, concrete, dynamic):
        expected = datetime(2024, 2, 3) if original is mixed else datetime(2024, 1, 2)
        for expr in (original, pickle.loads(pickle.dumps(original)), pl.Expr.deserialize(original.meta.serialize())):
            lazy = frame.lazy().select(expr)
            assert lazy.collect_schema() == {"t": pl.Datetime("us")}
            for output in (frame.select(expr), lazy.collect(), lazy.collect(engine="streaming")):
                assert output["t"].to_list() == [expected, None]
    with pytest.raises(pl.exceptions.ComputeError):
        frame.select(column.add(days=pl.col("n").head(1)))


@pytest.mark.parametrize(("factory", "entry"), [(Pldt, "Pldt()"), (Pldt.parse, "Pldt.parse()")])
@pytest.mark.parametrize(
    ("ticks", "unit", "target", "error"),
    [
        (16_725_225_600_000, "ms", "ns", OverflowError),
        (1, "ns", "us", ValueError),
        (0, "us", "us", ValueError),
    ],
)
def test_explicit_name_after_conversion(factory, entry, ticks, unit, target, error):
    source = pl.Series("clk", [ticks], dtype=pl.Datetime(unit))
    invalid_name = b"file-\x80".decode("utf-8", "surrogateescape")
    with pytest.raises(error) as caught:
        factory(source, unit=target, name=invalid_name)
    exc = caught.value
    assert type(exc) is error
    if target == unit:
        assert type(exc.__cause__) is UnicodeEncodeError
        assert str(exc).startswith(f"{entry}: name=")
    else:
        assert str(exc).startswith(f"{entry}: data[0]:")
    assert source.name == "clk"
    assert source.to_physical().to_list() == [ticks]

    result = factory(source, unit=unit, name="new\0clock")
    assert result.name == "new\0clock"
    assert result.to_physical().to_list() == [ticks]
    assert source.name == "clk"
    assert source.to_physical().to_list() == [ticks]


if __name__ == "__main__":
    cold_wrapper(*sys.argv[1:])


@pytest.mark.parametrize("path,entry", [
    ("parse", "Pldt.parse"), ("seconds", "Pldt.fromseconds"),
    ("zone", "Pldt.tz_localize"), ("namespace", "Series.pldt.parse"),
])
def test_inherited_constructor_failure_keeps_external_identity(path, entry):
    calls = []

    class Business(Pldt):
        def __init__(self, *args, **kwargs):
            if armed:
                calls.append(type(self))
                raise original
            super().__init__(*args, **kwargs)

    class Child(Business):
        pass

    armed = False
    source = Child([0])
    armed = True
    with pytest.raises(TypeError) as saved:
        Pldt([True])
    original = saved.value
    args = original.args
    cause = RuntimeError("business cause")
    original.__cause__ = cause
    original.add_note("business note")
    operations = {
        "parse": lambda: Child.parse([1]),
        "seconds": lambda: Child.fromseconds([1]),
        "zone": lambda: source.tz_localize("UTC"),
        "namespace": lambda: source.pldt.parse(),
    }
    with pytest.raises(TypeError) as caught:
        operations[path]()
    assert calls == [Child]
    assert caught.value is original and original.args == args and original.__cause__ is cause
    assert len(original.__notes__) == 2 and original.__notes__[0] == "business note"
    assert original.__notes__[1].startswith(entry + "():")


def test_file_timezone_is_not_retained_as_a_negative_cache_entry():
    import gc
    from importlib.resources import files
    from pathlib import Path
    import weakref

    path = next((Path(root, "UTC") for root in zoneinfo.TZPATH if Path(root, "UTC").is_file()), None)
    if path is None:
        path = files("tzdata.zoneinfo").joinpath("UTC")
    with path.open("rb") as stream:
        zone = zoneinfo.ZoneInfo.from_file(stream, key="UTC")
    reference = weakref.ref(zone)
    assert tz.prepare_source_timezone(zone) is None
    with pytest.raises(ValueError) as caught:
        tz.prepare_timezone(zone)
    assert type(caught.value) is ValueError
    del caught
    del zone
    gc.collect()
    assert reference() is None


def test_text_target_overflow_keeps_its_role():
    text = "9" * 5000
    with pytest.raises(OverflowError, match=r"Pldt\.combine\(\): date\[1\]"):
        Pldt.combine([None, text], None)
    with pytest.raises(OverflowError, match=r"Series\.pldt\.diff\(\): dtobj\[1\]"):
        Pldt([0, 1]).pldt.diff([None, text], "s")


def test_named_source_cache_does_not_retain_zone_instances():
    import gc
    import weakref

    class Key(str):
        pass

    tz._cached.cache_clear()
    fresh = zoneinfo.ZoneInfo.no_cache(Key("America/New_York"))
    ref = weakref.ref(fresh)
    context = tz.prepare_source_timezone(fresh)
    assert context is not None
    assert context is tz.prepare_source_timezone(zoneinfo.ZoneInfo.no_cache("America/New_York"))
    del fresh
    gc.collect()
    assert ref() is None
    assert tz._cached.cache_info().currsize == 1
    file_zone = zoneinfo.ZoneInfo.from_file(io.BytesIO(context.plugin_kwargs()["data"]), key="UTC")
    before = tz._cached.cache_info()
    assert tz.prepare_source_timezone(file_zone) is None
    assert tz._cached.cache_info() == before


def test_import_uses_defining_series_class_even_if_alias_is_restored():
    from rstimes_test_support.subproc import run_isolated_python

    result = run_isolated_python("-c", """
import pickle
import polars as pl
from polars.series.series import Series

events = []
def traced(name):
    def read(self):
        events.append(name)
        return getattr(super(Traced, self), name)
    return property(read)

class Traced(Series):
    dtype = traced("dtype")
    flags = traced("flags")
    name = traced("name")

pl.Series = Traced
try:
    from rstimes import Pldt
finally:
    pl.Series = Series

assert Series in Pldt.__mro__ and Traced not in Pldt.__mro__
s = Pldt.fromseconds([1], tz="UTC", name="event")
assert s.is_utc() and type(s.is_local()) is bool and str(s.tzinfo) == "UTC"
for value, name in ((s.copy(), "event"), (s.copy(name="new"), "new"),
                    (pickle.loads(pickle.dumps(s)), "event")):
    assert type(value) is Pldt and value.name == name and value.dtype == s.dtype
    assert value.to_physical().to_list() == [1000000]
assert events == [], events
""", timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.heavy
@pytest.mark.parametrize("mode", ["absent", pytest.param("loaded", marks=pytest.mark.pandas)])
def test_strptime_releases_temporary_series_alias(mode):
    from rstimes_test_support.subproc import run_isolated_python

    result = run_isolated_python("-c", """
from datetime import datetime
import gc
import sys
import weakref
import polars as pl

loaded = sys.argv[1] == "loaded"
if loaded:
    import pandas
assert ("pandas" in sys.modules) == loaded
assert "rstimes" not in sys.modules
base = pl.Series
events = []

class Meta(type(base)):
    def __subclasscheck__(cls, other):
        events.append("subclass")
        return super().__subclasscheck__(other)

    def __instancecheck__(cls, other):
        events.append("instance")
        return super().__instancecheck__(other)

class Traced(base, metaclass=Meta):
    pass

ref = weakref.ref(Traced)
pl.Series = Traced
try:
    from rstimes import Pldt
finally:
    pl.Series = base
del Traced
gc.collect()
assert ref() is None
values = ["2024-01-01"]
fmt = "%Y-%m-%d"
assert Pldt.strptime(values, fmt).to_list() == [datetime(2024, 1, 1)]
frame = pl.DataFrame({"event": values})
expr = pl.col("event").pldt.strptime(fmt)
lazy = frame.lazy().select(expr)
assert lazy.collect_schema() == pl.Schema({"event": pl.Datetime("us")})
for output in (frame.select(expr), lazy.collect()):
    assert output["event"].to_list() == [datetime(2024, 1, 1)]
assert events == [], events
assert ("pandas" in sys.modules) == loaded
""", mode)
    assert result.returncode == 0, result.stdout + result.stderr
