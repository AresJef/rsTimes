"""Exercise the installed scalar descriptors, their frames and Python hooks."""

import ast
import copy
from concurrent.futures import CancelledError, ThreadPoolExecutor
import ctypes
from datetime import UTC, datetime, timedelta, tzinfo
import inspect
import multiprocessing
from pathlib import Path
import pickle
import sys
import types
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import numpy as np
import pytest

from rstimes import Pydt, _native, pydt
from rstimes._core import localization

pytestmark = pytest.mark.core


PYTHON = set("""
    __new__ replace weekday isoweekday is_leap_year day_of_year days_in_month
    tz_available today combine strptime is_local is_past is_future __replace__
    __repr__ __format__ __reduce_ex__ __reduce__ __setstate__
""".split())


def test_storage_and_descriptors():
    base = Pydt.__base__
    assert base is _native._PydtBase and base.__base__ is datetime
    assert base.__basicsize__ == datetime.__basicsize__
    assert Pydt.__rsub__ is datetime.__rsub__
    assert not {"__new__", "__vectorcall__"} & vars(base).keys()
    assert {"__add__", "__radd__", "__sub__"} <= vars(base).keys()
    assert PYTHON <= vars(Pydt).keys()
    with pytest.raises(TypeError):
        base.days_in_year = None

    class Child(Pydt):
        pass

    value = Child(2024)
    value.custom = 2
    assert value.to_tomorrow().__class__ is Child
    assert value.custom == 2
    with pytest.raises(TypeError):
        Pydt.isoyear(datetime(2020, 1, 1))
    for name in ("quarter", "millisecond", "tz"):
        with pytest.raises(AttributeError):
            setattr(value, name, 0)
    leap_day = datetime(2024, 2, 29)
    for name, expected in (("is_leap_year", True), ("day_of_year", 60), ("days_in_month", 29)):
        descriptor = vars(Pydt)[name]
        assert isinstance(descriptor, property)
        assert descriptor.fget is getattr(_native, "_pydt_" + name)
        assert descriptor.fget(leap_day) == expected
    assert inspect.signature(Pydt.replace).parameters["tzinfo"].default is pydt._UNSET


def test_installed_signatures_and_summaries():
    stub = Path(pydt.__file__).with_suffix(".pyi").read_text(encoding="utf-8")
    assert "_PydtBase" not in stub
    cls = next(n for n in ast.parse(stub).body if isinstance(n, ast.ClassDef) and n.name == "Pydt")
    methods = {n.name: n for n in cls.body if isinstance(n, ast.FunctionDef)}
    assert methods
    native = methods.keys() - PYTHON - {"__add__", "__radd__", "__sub__"}
    assert native == {name for name in vars(Pydt.__base__) if not name.startswith("_")}
    assert not native.intersection(vars(Pydt))
    for name in native:
        node = methods[name]
        descriptor = vars(Pydt.__base__)[name]
        assert descriptor.__doc__.strip().splitlines()[0] == ast.get_docstring(node).splitlines()[0], name
        if isinstance(descriptor, types.GetSetDescriptorType):
            continue
        parameters = list(inspect.signature(getattr(Pydt, name)).parameters.values())
        if not isinstance(descriptor, types.ClassMethodDescriptorType):
            receiver = parameters.pop(0)
            assert receiver.name == "self" and receiver.kind is inspect.Parameter.POSITIONAL_ONLY
        assert [p.name for p in parameters] == [a.arg for a in node.args.args], name
        defaults = [ast.literal_eval(x) for x in node.args.defaults]
        assert [p.default for p in parameters if p.default is not inspect.Parameter.empty] == defaults
        assert all(p.kind is inspect.Parameter.POSITIONAL_OR_KEYWORD for p in parameters)


def test_real_empty_keyword_tuple_and_keyword_only_frame():
    vectorcall = ctypes.pythonapi.PyObject_Vectorcall
    vectorcall.argtypes = (ctypes.py_object, ctypes.POINTER(ctypes.py_object),
                           ctypes.c_size_t, ctypes.py_object)
    vectorcall.restype = ctypes.py_object
    value = Pydt(2024, 1, 31)
    assert vectorcall(value.to_curr_month, None, 0, ()) is value
    values = (ctypes.py_object * 2)(29, 1)
    assert vectorcall(value.to_month, values, 0, ("day", "offset")) == datetime(2024, 2, 29)
    with pytest.raises(TypeError):
        vectorcall(value.to_month, values, 0, ("offset", "offset"))


def test_binding_precedes_business_conversion():
    seen = []

    class Index:
        def __init__(self, label, number):
            self.label = label
            self.number = number

        def __index__(self):
            seen.append(self.label)
            return self.number

    value = Pydt(2024)
    offset = Index("offset", 1)
    for call in (lambda: value.to_year(offset, offset=0),
                 lambda: value.to_year(offset, surprise=1),
                 lambda: value.to_year(offset, 1, 1, 1),
                 lambda: Pydt.fromordinal(offset, object())):
        with pytest.raises(TypeError):
            call()
    assert not seen
    with pytest.raises(ValueError):
        value.to_year(offset, Index("month", 1), Index("day", 32))
    assert seen == ["offset", "day", "month"]


class DynamicZone(tzinfo):
    def utcoffset(self, dt):
        return timedelta(0)

    def dst(self, dt):
        return timedelta(0)


def test_lazy_zones_and_diff(monkeypatch):
    events = []

    class Observed(DynamicZone):
        def utcoffset(self, dt):
            events.append("offset")
            return timedelta(0)

    value = Pydt(2024, tzinfo=Observed())
    events.clear()
    with pytest.raises(TypeError):
        value.diff(datetime(2023, 1, 1), object(), absolute=1)
    assert events == []
    with pytest.raises(TypeError):
        value.tz_convert(object())
    assert events == ["offset"]
    with pytest.raises(TypeError):
        value.tz_switch(None, object(), naive=1)
    assert value.tz_switch(None, object()).tz is None
    assert value.tz_switch(UTC, object()).tz is UTC
    monkeypatch.setattr(pydt, "_local_timezone", lambda: events.append("local") or UTC)
    with pytest.raises(OverflowError):
        Pydt.fromtimestamp(253402300800)
    assert "local" not in events
    assert Pydt.fromtimestamp(0) == datetime(1970, 1, 1)
    assert events[-1] == "local"


def test_live_base_copy(monkeypatch):
    class Child(Pydt):
        @classmethod
        def fromdatetime(cls, *args):
            raise AssertionError("base conversion must bypass this override")

    seen = []
    failure = RuntimeError("live hook")

    def hook(cls, *args):
        seen.append((cls, len(args)))
        raise failure

    monkeypatch.setattr(pydt, "_local_timezone", lambda: UTC)
    assert Child(2024).astimezone(UTC).tz is UTC
    monkeypatch.setattr(Pydt, "fromdatetime", classmethod(hook))
    for source, target in ((Child(2024), UTC), (Child(2024, tzinfo=UTC), DynamicZone())):
        with pytest.raises(RuntimeError) as caught:
            source.astimezone(target)
        assert caught.value is failure
    assert seen == [(Child, 2), (Child, 1)]


def test_timetuple_overrides_and_utc_identity(monkeypatch):
    class FakeUTC(DynamicZone):
        def __eq__(self, other):
            raise AssertionError("timezone identity only")

    value = Pydt(2024, tzinfo=FakeUTC())
    assert not value.is_utc()
    assert value.tz_convert(UTC).tz is UTC
    monkeypatch.setattr(Pydt, "timetuple", lambda self: datetime(2001, 1, 1).timetuple())
    assert value.strftime("%Y") == "2001"
    value.timetuple = lambda: datetime(2002, 1, 1).timetuple()
    assert value.strftime("%Y") == "2002"


def test_spawn_and_version_one():
    fields = (2024, 2, 29, 1, 2, 3, 4)
    value = pydt._restore_pydt(Pydt, 1, fields, UTC, 1)
    value.marker = "preserved"
    with multiprocessing.get_context("spawn").Pool(1) as pool:
        restored = pool.apply_async(pickle.loads, (pickle.dumps(value),)).get(timeout=30)
    assert type(restored) is Pydt
    assert restored == datetime(*fields, tzinfo=UTC, fold=1)
    assert restored.fold == 1 and restored.marker == "preserved"


def test_concurrent_frames():
    start = sys._is_gil_enabled()
    value = Pydt(2024, 1, 31)

    def work(i):
        result = value.to_month(day=1, offset=i % 12)
        return result.month, result.quarter, result.strftime("%d")

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert list(pool.map(work, range(512))) == [
            (i % 12 + 1, i % 12 // 3 + 1, "01") for i in range(512)
        ]
    assert sys._is_gil_enabled() == start


def test_live_namespace_and_missing_resolver(monkeypatch):
    value = Pydt(2024)
    failure = ArithmeticError("membership")

    class Namespace(dict):
        def __contains__(self, name):
            assert name == "timetuple"
            raise failure

    value.__dict__ = Namespace()
    with pytest.raises(ArithmeticError) as caught:
        value.strftime("%Y")
    assert caught.value is failure
    monkeypatch.delattr(pydt, "_local_timezone")
    assert Pydt.fromtimestamp(0, UTC) == datetime(1970, 1, 1, tzinfo=UTC)
    with pytest.raises(OverflowError):
        Pydt.fromtimestamp(253402300800)
    with pytest.raises(NameError):
        Pydt.fromtimestamp(0)


def test_conversion_notes():
    for call, error, field in (
        (lambda: Pydt.frommicroseconds(10**100), OverflowError, "us"),
        (lambda: Pydt(2020).add(hours="bad"), TypeError, "hours"),
        (lambda: Pydt(2020).to_date(day=object()), TypeError, "day"),
    ):
        with pytest.raises(error) as caught:
            call()
        assert str(caught.value).startswith("Pydt.")
        assert f"(): {field}=" in str(caught.value)


@pytest.mark.parametrize("hook", ["__new__", "__init__"])
def test_localize_observes_constructor_replacement(monkeypatch, hook):
    value = Pydt(2024, 2, 29, 12)
    zone = ZoneInfo("America/New_York")
    expected = datetime(2024, 2, 29, 12, tzinfo=zone)
    assert value.tz_localize(zone) == expected
    failure = RuntimeError(hook)

    def replaced(*args, **kwargs):
        raise failure

    with monkeypatch.context() as patches:
        patches.setattr(Pydt, hook, staticmethod(replaced) if hook == "__new__" else replaced)
        with pytest.raises(RuntimeError) as caught:
            value.tz_localize(zone)
        assert caught.value is failure
    assert value.tz_localize(zone) == expected


def test_local_timezone_reads_current_module_entry(monkeypatch):
    value = Pydt(2024, 2, 29, 12)
    for key, hour in (("America/New_York", 17), ("Asia/Shanghai", 4)):
        zone = ZoneInfo(key)
        monkeypatch.setattr(pydt, "_local_timezone", lambda: zone)
        assert value.astimezone(UTC) == datetime(2024, 2, 29, hour, tzinfo=UTC)
        assert Pydt.fromtimestamp(0) == datetime.fromtimestamp(0, zone).replace(tzinfo=None)


@pytest.mark.parametrize("invalid, error", [(1, TypeError), (timedelta(days=1), ValueError)])
def test_custom_offset_validation_before_target_lookup(invalid, error):
    class InvalidOffset(DynamicZone):
        def utcoffset(self, dt):
            return invalid

    value = Pydt(2024, tzinfo=InvalidOffset())
    with pytest.raises(error, match="offset"):
        value.tz_convert(object())
    with pytest.raises(error, match="offset"):
        value.tz_switch(UTC)


ZONE_CALLS = {
    "now": lambda tz: Pydt.now(tz),
    "fromordinal": lambda tz: Pydt.fromordinal(1, tz),
    "fromdate": lambda tz: Pydt.fromdate(datetime(2024, 1, 1).date(), tz),
    "fromdatetime": lambda tz: Pydt.fromdatetime(datetime(2024, 1, 1), tz),
    "fromtimestamp": lambda tz: Pydt.fromtimestamp(0, tz),
    "frommicroseconds": lambda tz: Pydt.frommicroseconds(0, tz),
    "fromisocalendar": lambda tz: Pydt.fromisocalendar(2024, 1, 1, tz),
    "fromdayofyear": lambda tz: Pydt.fromdayofyear(2024, 1, tz),
    "astimezone": lambda tz: Pydt(2024).astimezone(tz),
    "tz_localize": lambda tz: Pydt(2024).tz_localize(tz),
    "tz_convert": lambda tz: Pydt(2024, tzinfo=UTC).tz_convert(tz),
}


@pytest.mark.parametrize("entry", ZONE_CALLS)
def test_public_timezone_error_ownership(entry, monkeypatch):
    call = ZONE_CALLS[entry]
    prefix = f"Pydt.{entry}(): "
    with pytest.raises(TypeError) as invalid:
        call(42)
    assert len(invalid.value.args) == 1
    assert str(invalid.value).startswith(prefix + "tz=42:")
    assert all(term in str(invalid.value) for term in ("IANA", "tzinfo", "None"))
    assert invalid.value.__cause__ is None
    assert not hasattr(invalid.value, "__notes__")

    with pytest.raises(ValueError) as missing:
        call("Not/Zone")
    assert len(missing.value.args) == 1
    assert str(missing.value).startswith(prefix + "tz='Not/Zone':")
    assert all(term in str(missing.value) for term in ("invalid", "timezone data", "unavailable"))
    assert isinstance(missing.value.__cause__, ZoneInfoNotFoundError)
    assert "Not/Zone" in str(missing.value.__cause__)
    assert not hasattr(missing.value, "__notes__")

    failure = RuntimeError("callback")
    cause = ValueError("existing cause")
    failure.__cause__ = cause
    failure.add_note("existing note")

    def fail(name):
        assert name == "Callback/Zone"
        raise failure

    monkeypatch.setattr(localization, "_named_timezone", fail)
    with pytest.raises(RuntimeError) as caught:
        call("Callback/Zone")
    assert caught.value is failure and failure.__cause__ is cause
    assert failure.args == ("callback",)
    assert failure.__notes__ == ["existing note", prefix + "tz='Callback/Zone' failed"]


class CopyChild(Pydt):
    @classmethod
    def fromdatetime(cls, *args):
        raise AssertionError("the base copy must bypass the child override")


@pytest.mark.parametrize("cls", [Pydt, CopyChild])
@pytest.mark.parametrize("naive", [True, False])
def test_base_copy_restored_builtin_and_live_bindings(monkeypatch, cls, naive):
    monkeypatch.setattr(pydt, "_local_timezone", lambda: UTC)
    source = cls(2024, tzinfo=None if naive else UTC)
    target = UTC if naive else DynamicZone()

    def convert():
        return source.astimezone(target)

    saved = Pydt.fromdatetime
    assert type(convert()) is cls
    failure = RuntimeError("copy failure")
    calls = []

    def hook(actual, *args):
        calls.append((actual, len(args)))
        raise failure

    class Proxy:
        __func__ = staticmethod(hook)

        def __call__(self, *args):
            raise AssertionError("use the supplied function")

    class Descriptor:
        def __get__(self, instance, owner):
            assert instance is None and owner is Pydt
            # Rebinding here must not change the definition already in use.
            Pydt.fromdatetime = saved
            return Proxy()

    for replacement in (classmethod(hook), Proxy(), Descriptor()):
        monkeypatch.setattr(Pydt, "fromdatetime", replacement)
        with pytest.raises(RuntimeError) as caught:
            convert()
        assert caught.value is failure
        assert calls.pop() == (cls, 2 if naive else 1)
        Pydt.fromdatetime = saved
        restored = convert()
        assert type(restored) is cls
        assert restored.tz is target and restored.year == 2024

    class DynamicProxy:
        def __getattr__(self, name):
            assert name == "__func__"
            return hook

    monkeypatch.setattr(Pydt, "fromdatetime", DynamicProxy())
    with pytest.raises(RuntimeError) as caught:
        convert()
    assert caught.value is failure
    assert calls.pop() == (cls, 2 if naive else 1)

    class Callable:
        __slots__ = ()

        def __call__(self, *args):
            assert len(args) == (2 if naive else 1)
            raise failure

    class DictCallable(Callable):
        pass

    for replacement in (Callable(), DictCallable()):
        monkeypatch.setattr(Pydt, "fromdatetime", replacement)
        with pytest.raises(RuntimeError) as caught:
            convert()
        assert caught.value is failure


@pytest.mark.parametrize("naive", [True, False])
def test_base_copy_subclass_bound_builtin(monkeypatch, naive):
    class A(Pydt):
        pass

    class B(Pydt):
        pass

    monkeypatch.setattr(pydt, "_local_timezone", lambda: UTC)
    monkeypatch.setattr(Pydt, "fromdatetime", A.fromdatetime)
    target = UTC if naive else DynamicZone()
    result = B(2024, tzinfo=None if naive else UTC).astimezone(target)
    assert type(result) is B and result.tz is target


@pytest.mark.parametrize("naive", [True, False])
@pytest.mark.parametrize("declaration", ["direct", "inherited", "multilevel", "metaclass"])
def test_base_copy_class_delegate_failure(monkeypatch, naive, declaration):
    events = []
    failure = AttributeError("missing backend")
    failure.add_note("original note")
    cause = LookupError("backend storage")

    class Delegate:
        def __get__(self, instance, owner):
            events.append("delegate")
            raise failure from cause

    class Fallback:
        def __new__(cls, dt, tz=None):
            events.append("fallback")
            return Pydt(2001, tzinfo=tz or dt.tzinfo)

    class Factory(Fallback):
        __func__ = Delegate()

    class ChildFactory(Factory):
        pass

    class GrandchildFactory(ChildFactory):
        pass

    class Meta(type):
        __func__ = Delegate()

    class MetaFactory(Fallback, metaclass=Meta):
        pass

    factories = {
        "direct": Factory,
        "inherited": ChildFactory,
        "multilevel": GrandchildFactory,
        "metaclass": MetaFactory,
    }
    monkeypatch.setattr(Pydt, "fromdatetime", factories[declaration])
    monkeypatch.setattr(pydt, "_local_timezone", lambda: events.append("local") or UTC)
    source = Pydt(2024, tzinfo=None if naive else UTC)
    with pytest.raises(AttributeError) as caught:
        source.astimezone(UTC if naive else DynamicZone())
    assert caught.value is failure and failure.args == ("missing backend",)
    assert failure.__cause__ is cause
    assert failure.__notes__ == ["original note", "Pydt.astimezone(): processing arguments failed"]
    assert events == ["delegate"]


@pytest.mark.parametrize("naive", [True, False])
@pytest.mark.parametrize("dynamic", [True, False])
def test_base_copy_class_factory_dispatch(monkeypatch, naive, dynamic):
    events = []
    saved = Pydt.fromdatetime

    def copy(cls, dt, tz=None):
        assert cls is Pydt
        events.append("copy")
        return saved(dt, tz)

    class DynamicMeta(type):
        def __getattr__(cls, name):
            assert name == "__func__"
            events.append("delegate")
            return copy

    class Factory:
        def __new__(cls, dt, tz=None):
            events.append("factory")
            return saved(dt, tz)

    class DynamicFactory(Factory, metaclass=DynamicMeta):
        pass

    monkeypatch.setattr(Pydt, "fromdatetime", DynamicFactory if dynamic else Factory)
    monkeypatch.setattr(pydt, "_local_timezone", lambda: events.append("local") or UTC)
    target = UTC if naive else DynamicZone()
    result = Pydt(2024, tzinfo=None if naive else UTC).astimezone(target)
    assert result.year == 2024 and result.tz is target
    expected = ["delegate"] if dynamic else []
    if naive:
        expected.append("local")
    expected.append("copy" if dynamic else "factory")
    assert events == expected


@pytest.mark.parametrize("naive", [True, False])
@pytest.mark.parametrize("declaration", ["property", "instance"])
def test_base_copy_declared_delegate_failure(monkeypatch, naive, declaration):
    events = []
    failure = AttributeError("missing delegate")
    cause = LookupError("delegate storage")
    failure.add_note("original note")

    class Proxy:
        def __call__(self, *args):
            events.append("call")
            return Pydt(2001)

    def fail(self):
        events.append("get")
        raise failure from cause

    class PropertyProxy(Proxy):
        __func__ = property(fail)

    class InstanceProxy(Proxy):
        def __init__(self):
            self.__func__ = None

        def __getattribute__(self, name):
            if name == "__func__":
                return fail(self)
            return super().__getattribute__(name)

    proxy = PropertyProxy() if declaration == "property" else InstanceProxy()

    monkeypatch.setattr(Pydt, "fromdatetime", proxy)
    monkeypatch.setattr(pydt, "_local_timezone", lambda: events.append("local") or UTC)
    source = Pydt(2024, tzinfo=None if naive else UTC)
    with pytest.raises(AttributeError) as caught:
        source.astimezone(UTC if naive else DynamicZone())
    assert caught.value is failure and failure.args == ("missing delegate",)
    assert failure.__cause__ is cause
    assert failure.__notes__ == ["original note", "Pydt.astimezone(): processing arguments failed"]
    assert events == ["get"]


@pytest.mark.parametrize(
    "entry, argument", [("fromseconds", 0), ("fromdatetime64", np.datetime64("2024-01-01"))]
)
def test_child_factory_binds_replace_before_zone(monkeypatch, entry, argument):
    events = []
    failure = LookupError("replace lookup")
    reject_lookup = True

    class Child(Pydt):
        def __getattribute__(self, name):
            if name == "replace":
                events.append("lookup")
                if reject_lookup:
                    raise failure
            return super().__getattribute__(name)

        def replace(self, *, tzinfo):
            events.append(("call", tzinfo))
            return super().replace(tzinfo=tzinfo)

    resolve = localization._named_timezone

    def observe(name):
        events.append(name)
        return UTC if name == "Test/Zone" else resolve(name)

    monkeypatch.setattr(localization, "_named_timezone", observe)
    factory = getattr(Child, entry)
    assert factory(argument).tzinfo is None and events == []
    with pytest.raises(LookupError) as caught:
        factory(argument, "Not/Real")
    assert caught.value is failure and events == ["lookup"]
    reject_lookup = False
    events.clear()
    with pytest.raises(ValueError) as caught:
        factory(argument, "Not/Real")
    assert str(caught.value).startswith(f"Pydt.{entry}(): tz='Not/Real'")
    assert events == ["lookup", "Not/Real"]
    events.clear()
    result = factory(argument, "Test/Zone")
    assert type(result) is Child and result.tzinfo is UTC
    assert events == ["lookup", "Test/Zone", ("call", UTC)]


def test_naive_copy_binds_before_local_zone(monkeypatch):
    events = []
    failure = RuntimeError("binding")
    reject_binding = True
    saved = Pydt.fromdatetime

    class Proxy:
        @property
        def __func__(self):
            events.append("delegate")
            return copy

    class Descriptor:
        def __get__(self, instance, owner):
            events.append("bind")
            if reject_binding:
                raise failure
            return Proxy()

    def copy(cls, value, zone):
        events.append(("call", cls, zone))
        return saved(value, zone)

    def local():
        events.append("local")
        if reject_binding:
            raise ValueError("unresolved local timezone")
        return UTC

    monkeypatch.setattr(pydt, "_local_timezone", local)
    monkeypatch.setattr(Pydt, "fromdatetime", Descriptor())
    with pytest.raises(RuntimeError) as caught:
        Pydt(2024).astimezone(UTC)
    assert caught.value is failure and events == ["bind"]
    reject_binding = False
    events.clear()
    assert Pydt(2024).astimezone(UTC).tzinfo is UTC
    assert events == ["bind", "delegate", "local", ("call", Pydt, UTC)]


@pytest.mark.parametrize("exception", [MemoryError, CancelledError, KeyboardInterrupt, SystemExit])
@pytest.mark.parametrize("entry", ["add", "to_month", "frommicroseconds", "diff"])
def test_critical_argument_failure_preserves_notes(exception, entry):
    failure = exception("critical")
    failure.add_note("original note")

    class Index:
        def __index__(self):
            raise failure

    value = Pydt(2024)
    with pytest.raises(exception) as caught:
        if entry == "diff":
            value.diff(Index(), "D")
        else:
            getattr(value, entry)(Index())
    assert caught.value is failure and failure.__notes__ == ["original note"]


@pytest.mark.parametrize("parameter", ["unit", "inclusive"])
@pytest.mark.parametrize("invalid, error", [(object(), TypeError), ("\ud800", ValueError)])
def test_diff_text_extraction_notes(parameter, invalid, error):
    unit = invalid if parameter == "unit" else "D"
    inclusive = invalid if parameter == "inclusive" else "both"
    with pytest.raises(error) as caught:
        Pydt(2024).diff(Pydt(2023), unit, False, inclusive)
    assert type(caught.value) is error
    assert str(caught.value).startswith(f"Pydt.diff(): {parameter}=")
    if error is ValueError:
        assert type(caught.value.__cause__) is UnicodeEncodeError


@pytest.mark.parametrize("factory, parameter", [(Pydt(2024).to_day, "offset"), (Pydt.fromordinal, "ordinal")])
def test_keyword_unicode_and_comparison_protocol(factory, parameter):
    for key in ("bad\udcff", "\ud800" + "x" * 10000, "x" * 10000, "bad\x00key"):
        with pytest.raises(TypeError, match="unexpected keyword") as caught:
            factory(**{key: 2})
        assert len(str(caught.value)) < 220
    failure = RuntimeError("keyword comparison")

    class Name(str):
        __hash__ = str.__hash__

        def __eq__(self, other):
            raise failure

    with pytest.raises(RuntimeError) as caught:
        factory(**{Name(parameter): 2})
    assert caught.value is failure

    class Alias(str):
        __hash__ = str.__hash__

        def __eq__(self, other):
            return other == parameter

        def __str__(self):
            raise AssertionError("do not coerce keyword subclasses")

    assert factory(**{Alias("alias"): 2}) == factory(2)
    with pytest.raises(TypeError, match="multiple values"):
        factory(1, **{Alias("alias"): 2})


def test_excess_positional_message_and_order():
    class Index:
        def __index__(self):
            raise AssertionError("binding precedes extraction")

    with pytest.raises(TypeError) as caught:
        Pydt(2024).to_year(Index(), 2, 3, 4)
    assert len(caught.value.args) == 1
    assert all(term in str(caught.value) for term in ("Pydt.to_year()", "at most 3", "positional", "4"))


@pytest.mark.parametrize("kind, code", [
    (PermissionError, 13), (OSError, 5), (OSError, 22), (MemoryError, 1), (CancelledError, 1),
])
@pytest.mark.parametrize("entry", ["named", "local", "tz_localize"])
def test_zone_lookup_preserves_external_failure(monkeypatch, kind, code, entry):
    value = Pydt(2024, 1, 1)
    key = "Uncached/Scalar"
    calls = []
    error = kind(code, "lookup")
    args = error.args
    cause = LookupError("source")
    error.__cause__ = cause
    error.add_note("original")

    def fail(name):
        calls.append(name)
        raise error

    monkeypatch.setattr(localization, "ZoneInfo", fail)
    call = {"named": localization.named_timezone, "local": localization._local_from_name,
            "tz_localize": value.tz_localize}[entry]
    with pytest.raises(kind) as caught:
        call(key)
    assert caught.value is error and calls == [key]
    assert error.args == args and error.__cause__ is cause
    assert error.__notes__[0] == "original"
    if entry == "tz_localize" and isinstance(error, OSError):
        assert len(error.__notes__) == 2 and "tz_localize" in error.__notes__[1]
    else:
        assert error.__notes__ == ["original"]
    assert value.tzinfo is None and value == datetime(2024, 1, 1)


def test_calendar_arithmetic_checks_final_year_without_wrapping():
    start = Pydt(2024, 1, 1)
    for factory in (Pydt, start.replace, start.__replace__):
        with pytest.raises(ValueError, match="year") as caught:
            factory(year=2**32 + 2024)
        assert type(caught.value) is ValueError
    with pytest.raises(OverflowError):
        start.add(years=2**62)
    for operation in (start.add, start.sub):
        with pytest.raises(OverflowError):
            operation(microseconds=-(1 << 63))
    with pytest.raises(OverflowError):
        Pydt.frommicroseconds(-(1 << 63))

    def days_before(year):
        prior = year - 1
        return 365 * prior + prior // 4 - prior // 100 + prior // 400

    assert start.add(hours=2**40, minutes=-60 * 2**40) == start
    assert start.sub(microseconds=-(1 << 63), milliseconds=9223372036854775) == datetime(
        2024, 1, 1, microsecond=808
    )
    years = 2**40
    days = days_before(2024) - days_before(2024 + years)
    assert start.add(years=years, days=days) == datetime(2024, 1, 1)


def test_fold_closed_domain_and_text_before_index():
    class StrWithIndex(str):
        def __index__(self):
            raise AssertionError("text cannot supply an integer field")

    start = Pydt(2024)
    for factory in (Pydt, start.replace, start.__replace__):
        for good in (False, True, 0, 1, np.bool_(True), np.int64(1)):
            assert factory(fold=good).fold == int(good)
        for invalid in (-1, 2, 2**32):
            with pytest.raises(ValueError, match="fold") as caught:
                factory(fold=invalid)
            assert type(caught.value) is ValueError
        for invalid in (1.0, StrWithIndex("1"), b"1"):
            with pytest.raises(TypeError):
                factory(fold=invalid)
        with pytest.raises(TypeError):
            factory(year=StrWithIndex("2024"))


@pytest.mark.parametrize("state,error", [
    ((), ValueError), ((None,), ValueError), ((None, None, None), ValueError),
    (([], None), TypeError), ((None, {1: "x"}), TypeError),
])
def test_business_state_shape_and_field_types_are_atomic(state, error):
    class Child(Pydt):
        pass

    value = Child(2024)
    value.label = "original"
    with pytest.raises(error) as caught:
        value.__setstate__(state)
    assert type(caught.value) is error
    assert value.__dict__ == {"label": "original"}


def test_internal_timezone_errors_keep_entry_and_external_constructor_keeps_args(monkeypatch):
    from rstimes.errors import _own_error

    def unavailable():
        raise _own_error(ValueError("missing local zone"))

    monkeypatch.setattr(pydt, "_local_timezone", unavailable)
    value = Pydt(2024, 1, 1, tzinfo=UTC)
    bad = "Not/A_Zone"
    for entry, call in (
        ("replace", lambda: value.replace(tzinfo=bad)),
        ("__replace__", lambda: value.__replace__(tzinfo=bad)),
        ("fromseconds", lambda: Pydt.fromseconds(0, tz=bad)),
        ("fromdatetime64", lambda: Pydt.fromdatetime64(np.datetime64("2024-01-01"), tz=bad)),
        ("is_local", value.is_local),
    ):
        with pytest.raises(ValueError) as caught:
            call()
        assert str(caught.value).startswith(f"Pydt.{entry}()")

    marker = caught.value
    args = marker.args

    class Business(Pydt):
        def __new__(cls, *args, **kwargs):
            raise marker

    with pytest.raises(ValueError) as reraised:
        Business.fromdate(value.date())
    assert reraised.value is marker and marker.args == args


def test_fmt_and_config_validation_before_locale(monkeypatch):
    with pytest.raises(ValueError, match="fmt="):
        Pydt.strptime("invalid", "%G %c")

    def forbidden(*args):
        raise AssertionError("locale accessed before cfg validation")

    monkeypatch.setattr("locale.setlocale", forbidden)
    with pytest.raises(TypeError, match="cfg"):
        Pydt.strptime("invalid", "%c", cfg=1)


def test_scalar_error_entry_and_parameter_positions():
    with pytest.raises(TypeError) as invalid:
        Pydt.fromdatetime64(object())
    assert str(invalid.value).count("Pydt.fromdatetime64()") == 1
    value = Pydt(2024, 1, 1)
    for call, parameter in ((Pydt.fromisoformat, "dtstr"), (value.to_first_of, "unit"),
                            (value.round, "freq")):
        with pytest.raises(ValueError, match=parameter + "="):
            call("bad")


class InheritedReplace(Pydt):
    pass


def _direct_replace(value, **changes):
    return value.__replace__(**changes)


@pytest.mark.parametrize("replace", [copy.replace, _direct_replace])
@pytest.mark.parametrize("mode", ["override", "instance", "descriptor", "lookup", "attribute"])
def test_replace_preserves_external_error_and_dispatches_once(replace, mode):
    with pytest.raises(ValueError) as previous:
        Pydt(2024, 1, 1).replace(fold=2)
    error = previous.value
    args = error.args
    cause = error.__cause__ = LookupError("original cause")
    error.add_note("original note")
    notes = error.__notes__.copy()
    events = []

    def callback(**changes):
        events.append(("call", changes))
        raise error

    class Business(Pydt):
        def replace(self, **changes):
            return callback(**changes)

    class Descriptor:
        def __get__(self, instance, owner):
            events.append("get")
            if mode == "lookup":
                raise error
            return callback

    class Custom(Pydt):
        replace = Descriptor()

    class Lookup(Pydt):
        def __getattribute__(self, name):
            if name == "replace":
                events.append("get")
                raise error
            return super().__getattribute__(name)

    if mode == "attribute":
        value = Lookup(2024)
    elif mode == "override":
        value = Business(2024)
    elif mode == "instance":
        value = InheritedReplace(2024)
        value.__dict__["replace"] = callback
    else:
        value = Custom(2024)

    with pytest.raises(ValueError) as caught:
        replace(value, day=2)
    assert caught.value is error and error.args == args and error.__cause__ is cause
    assert error.__notes__[:-1] == notes and "Pydt.__replace__" in error.__notes__[-1]
    expected = ["get"] if mode in ("descriptor", "lookup", "attribute") else []
    if mode not in ("lookup", "attribute"):
        expected.append(("call", {"day": 2}))
    assert events == expected


@pytest.mark.parametrize("replace", [copy.replace, _direct_replace])
@pytest.mark.parametrize("cls", [Pydt, InheritedReplace])
def test_replace_inherited_validation_and_result(replace, cls):
    value = cls(2024, 1, 1)
    for changes, error in (({"fold": 2}, ValueError), ({"tzinfo": object()}, TypeError)):
        with pytest.raises(error) as caught:
            replace(value, **changes)
        message = str(caught.value)
        assert message.startswith("Pydt.__replace__()")
        assert message.count("Pydt.__replace__()") == 1 and "Pydt.replace()" not in message
    result = replace(value, day=2, tzinfo=UTC)
    assert type(result) is cls and result == datetime(2024, 1, 2, tzinfo=UTC)
    assert result.tzinfo is UTC and value == datetime(2024, 1, 1)
