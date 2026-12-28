"""Explicit Wave 2 acceptance guards for Python boundaries and optional imports."""

import ast
from collections import abc
import importlib.util
import inspect
import json
from pathlib import Path
import re
import subprocess
import sys
import typing

import numpy as np
import polars as pl
import pytest

from rstimes import Pddt, Pldt, Pydt, errors

pytestmark = [pytest.mark.pandas, pytest.mark.polars]


def test_runtime_annotations_resolve():
    methods = {}
    for name in vars(Pddt):
        if name.startswith("_") and name != "__new__":
            continue
        method = getattr(Pddt, name)
        if getattr(method, "__annotations__", None):
            methods[name] = method
    assert {"__new__", "today", "is_month"} <= methods.keys()

    functions = []
    for entry in vars(errors).values():
        if getattr(entry, "__module__", None) != errors.__name__:
            continue
        if inspect.isfunction(entry) and entry.__annotations__:
            functions.append(entry)
        elif inspect.isclass(entry):
            typing.get_type_hints(entry)
            for member in vars(entry).values():
                if isinstance(member, property):
                    member = member.fget
                if inspect.isfunction(member) and member.__annotations__:
                    functions.append(member)
    assert functions
    for entry in [*methods.values(), *functions]:
        typing.get_type_hints(entry)
        inspect.signature(entry, eval_str=True)

    assert typing.get_type_hints(Pddt.today)["name"] == abc.Hashable | None
    month = typing.get_type_hints(Pddt.is_month)["month"]
    assert abc.Iterable[typing.SupportsIndex | str] in typing.get_args(month)


def test_lazy_collection_aliases_resolve():
    from rstimes import _pldt, pddt

    for module in (pddt, _pldt):
        members = typing.get_args(module._DateCollection.__value__)
        assert any(typing.get_origin(member) is abc.Iterable for member in members)


def _runtime_abc_imports(node):
    # Only the positive branch is type-only. Keep checking the else suite.
    if isinstance(node, ast.If) and isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING":
        children = node.orelse
    else:
        children = ast.iter_child_nodes(node)
    if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module == "collections.abc":
        yield node.lineno
    if isinstance(node, ast.Import) and any(alias.name == "collections.abc" for alias in node.names):
        yield node.lineno
    for child in children:
        yield from _runtime_abc_imports(child)


def test_collections_import_syntax():
    allowed = """
from collections import abc as _abc
if TYPE_CHECKING:
    from collections.abc import Sized
    import collections.abc
"""
    assert not list(_runtime_abc_imports(ast.parse(allowed)))
    rejected = """from collections.abc import Mapping
import os, collections.abc as abc
def load():
    from collections.abc import Sized
    import collections.abc
if TYPE_CHECKING:
    pass
else:
    import collections.abc
"""
    assert list(_runtime_abc_imports(ast.parse(rejected))) == [1, 2, 4, 5, 9]


_COLD_IMPORT = """
import builtins
from importlib.machinery import SourceFileLoader
import sys
import threading

assert 'collections' not in sys.modules and 'rstimes' not in sys.modules
paused = threading.Event()
resume = threading.Event()
original_exec = SourceFileLoader.exec_module
original_import = builtins.__import__


def controlled_exec(loader, module):
    if module.__name__ == 'collections':
        paused.set()
        assert resume.wait(15), 'parent import was never requested'
    original_exec(loader, module)


def controlled_import(name, *args, **kwargs):
    # Release the loader only when the main thread requests the parent.
    # A direct child lookup on 3.13 must encounter the unregistered alias.
    if name == 'collections' and threading.current_thread() is threading.main_thread():
        resume.set()
    return original_import(name, *args, **kwargs)


worker = threading.Thread(target=original_import, args=('collections',))
try:
    SourceFileLoader.exec_module = controlled_exec
    builtins.__import__ = controlled_import
    worker.start()
    assert paused.wait(15)
    parent = sys.modules['collections']
    assert parent.__spec__._initializing and 'collections.abc' not in sys.modules
    import rstimes
    assert resume.is_set()
finally:
    resume.set()
    builtins.__import__ = original_import
    SourceFileLoader.exec_module = original_exec
    if worker.ident is not None:
        worker.join(15)
        assert not worker.is_alive()

assert sys.modules['collections'] is parent and parent.abc is sys.modules['collections.abc']
import rstimes._core.types
import numpy as np
try:
    rstimes.Pydt.fromdatetime64(np.datetime64(1, 'ps'))
except ValueError as error:
    assert type(error) is ValueError
else:
    raise AssertionError('unsupported unit accepted')
"""


@pytest.mark.heavy
def test_cold_import_during_collections_initialization():
    script = _COLD_IMPORT + "\nimport rstimes.pddt\nimport rstimes.pldt"
    subprocess.run([sys.executable, "-I", "-B", "-c", script], check=True, timeout=60)


def _python_violations(source):
    tree = ast.parse(source)
    for line in _runtime_abc_imports(tree):
        yield line, "collections.abc"
    for node in ast.walk(tree):
        match node:
            case ast.Assert():
                yield node.lineno, "assert"
            case ast.Call(func=ast.Name(id="exec" | "eval" as name)):
                yield node.lineno, name
            case ast.Call(func=ast.Attribute(value=ast.Call(func=ast.Name(id="vars")), attr="update")):
                yield node.lineno, "vars().update"


def test_production_python_boundaries():
    package = Path(__file__).resolve().parents[2] / "src" / "rstimes"
    paths = sorted(package.rglob("*.py"))
    assert paths, package
    for path in paths:
        assert not list(_python_violations(path.read_text(encoding="utf-8"))), path


def test_python_boundary_syntax():
    assert not list(_python_violations("obj.eval(); obj.exec(); vars(x); copy._reconstruct(x)"))
    source = "eval(code)\nassert ok\nexec(code)\nvars(x).update(fields)"
    assert sorted(_python_violations(source)) == [
        (1, "eval"), (2, "assert"), (3, "exec"), (4, "vars().update"),
    ]


def _assert_own_argument_error(error, entry, parameter):
    notes = getattr(error, "__notes__", None) or []
    assert all("processing arguments failed" not in note for note in notes), (str(error), notes)
    prefix = re.escape(f"{entry}(): {parameter}")
    assert re.match(prefix + r"(?:=[^\n]+)?: .+", str(error)), (str(error), notes)


@pytest.mark.parametrize(
    "data,error_type",
    [
        pytest.param(np.array([[1]]), ValueError, id="two-dimensional-array"),
        pytest.param(pl.Series([1]).cast(pl.Time), TypeError, id="time-series"),
        pytest.param(pl.Series([{"x": 1}]), TypeError, id="struct-series"),
        pytest.param(pl.DataFrame({"x": [1]}), TypeError, id="dataframe"),
    ],
)
def test_w2_01_pddt_outer_preserves_own_error_origin(data, error_type):
    with pytest.raises(error_type) as caught:
        Pddt(data)
    _assert_own_argument_error(caught.value, "Pddt", "data")


@pytest.mark.parametrize(
    "data,error_type",
    [
        pytest.param(np.array([[1]]), ValueError, id="two-dimensional-array"),
        pytest.param(np.array([False]), TypeError, id="boolean-array"),
        pytest.param(np.array([1j]), TypeError, id="complex-array"),
        pytest.param(pl.Series([1]).cast(pl.Time), TypeError, id="time-series"),
        pytest.param(pl.Series([{"x": 1}]), TypeError, id="struct-series"),
        pytest.param({"x": 1}, TypeError, id="dict"),
        pytest.param({1}, TypeError, id="set"),
    ],
)
def test_w2_02_pldt_construct_preserves_own_error_origin(data, error_type):
    with pytest.raises(error_type) as caught:
        Pldt(data)
    _assert_own_argument_error(caught.value, "Pldt", "data")


@pytest.mark.parametrize(
    "entry,parameter,call",
    [
        pytest.param("Pddt", "unit", lambda fake: Pddt([0], unit=fake), id="pddt-unit"),
        pytest.param("Pldt", "unit", lambda fake: Pldt([0], unit=fake), id="pldt-unit"),
        pytest.param(
            "Series.pldt.diff", "unit",
            lambda fake: Pldt([0], unit="us").pldt.diff([0], unit=fake),
            id="diff-unit",
        ),
        pytest.param(
            "Series.pldt.diff", "inclusive",
            lambda fake: Pldt([0], unit="us").pldt.diff([0], unit="us", inclusive=fake),
            id="diff-inclusive",
        ),
        pytest.param(
            "Pydt.strptime", "fmt", lambda fake: Pydt.strptime("2024-01-02", fake),
            id="pydt-strptime-format",
        ),
        pytest.param(
            "Pddt.strptime", "fmt", lambda fake: Pddt.strptime(["2024-01-02"], fake),
            id="pddt-strptime-format",
        ),
        pytest.param(
            "Pldt.strptime", "fmt", lambda fake: Pldt.strptime(["2024-01-02"], fake),
            id="pldt-strptime-format",
        ),
    ],
)
def test_w2_03_spoofed_str_class_rejected_without_side_effects(entry, parameter, call):
    class SpoofedString:
        str_calls = 0

        @property
        def __class__(self):
            return str

        def __str__(self):
            self.str_calls += 1
            return "us"

    fake = SpoofedString()
    try:
        with pytest.raises(TypeError) as caught:
            call(fake)
    finally:
        assert fake.str_calls == 0
    _assert_own_argument_error(caught.value, entry, parameter)


def test_shared_unit_validation_uses_stored_text_and_preserves_container_rules():
    class UnitText(str):
        def __str__(self):
            raise AssertionError("unit validation must not call a text override")

        def __eq__(self, other):
            raise AssertionError("unit validation must compare builtin strings")

    assert Pddt([0], unit=UnitText("s")).unit == "s"
    assert Pldt([0], unit=UnitText("us")).dtype == pl.Datetime("us")
    with pytest.raises(TypeError, match="must be a string unit"):
        Pddt([0], unit=1)
    with pytest.raises(ValueError, match=r"Polars has no Datetime\(s\)"):
        Pldt([0], unit=UnitText("s"))


@pytest.mark.parametrize("entry", ["core", "Pddt", "Pldt"])
def test_w2_04_scheme_a_core_import_no_optional_backends(entry, tmp_path):
    script = """
from datetime import datetime
import json
import sys

backend_names = {"pandas", "polars"}

def loaded():
    return sorted(backend_names.intersection(sys.modules))

assert sys.flags.isolated and sys.flags.dont_write_bytecode
assert loaded() == []
import rstimes

entry = sys.argv[1]
if entry == "core":
    states = {"import rstimes": loaded()}
    expected = datetime(2024, 1, 2)
    assert rstimes.Pydt(2024, 1, 1) + rstimes.Delta(days=1) == expected
    assert rstimes.parse_str("2024-01-02") == expected
    states["core calls"] = loaded()
else:
    assert getattr(rstimes, entry).__name__ == entry
    states = {entry: loaded()}
print(json.dumps(states))
"""
    result = subprocess.run(
        [sys.executable, "-I", "-B", "-c", script, entry],
        cwd=tmp_path,
        capture_output=True,
        text=True, encoding="utf-8",
        timeout=30,
    )
    assert result.returncode == 0, (result.stdout, result.stderr)
    states = json.loads(result.stdout)
    if entry == "core":
        assert states == {"import rstimes": [], "core calls": []}
    else:
        other = "polars" if entry == "Pddt" else "pandas"
        assert other not in states[entry], states


@pytest.mark.parametrize("scenario", [
    "pandas-first", "pandas-late", "polars-first",
    "pddt-pldt", "pldt-pddt", "pddt-polars", "pldt-pandas",
])
def test_passive_optional_interop(scenario, tmp_path):
    script = r"""
import sys
from datetime import datetime

assert sys.flags.isolated and sys.flags.dont_write_bytecode
assert all(name not in sys.modules for name in ("pandas", "polars"))
scenario = sys.argv[1]

if scenario in ("pandas-first", "pandas-late"):
    if scenario == "pandas-first":
        import pandas as pd
        import rstimes
    else:
        import rstimes
        assert rstimes.Pydt(2024, 1, 1) == rstimes.Pydt(2024, 1, 1)
        assert "pandas" not in sys.modules
        import pandas as pd
    timestamp = pd.Timestamp("2024-01-01 00:00:00.000000123")
    assert rstimes.parse(timestamp) == datetime(2024, 1, 1)
    assert rstimes.parse_to_epoch(timestamp, unit="ns") == 1704067200000000123
    assert rstimes.Pydt(2024, 1, 1) == pd.Timestamp("2024-01-01")
    assert rstimes.Pydt(2024, 1, 1) != timestamp
    try:
        rstimes.parse(pd.NaT)
    except ValueError as error:
        assert "NaT" in str(error)
    else:
        raise AssertionError("parse accepted NaT")
    assert "rstimes.pddt" not in sys.modules and "polars" not in sys.modules
elif scenario == "polars-first":
    import polars as pl
    import rstimes
    source = pl.Series([1704067200000000], dtype=pl.Datetime("us"))
    assert rstimes.parse_to_epoch(source, unit="us") == 1704067200000000
    assert "rstimes.pldt" not in sys.modules and "pandas" not in sys.modules
else:
    if scenario in ("pddt-pldt", "pddt-polars"):
        from rstimes import Pddt
        assert "polars" not in sys.modules
        if scenario == "pddt-pldt":
            from rstimes import Pldt
        import polars as pl
        import pandas as pd
        source = pl.Series([1704067200000000], dtype=pl.Datetime("us"))
        assert Pddt(source)[0] == datetime(2024, 1, 1)
    else:
        from rstimes import Pldt
        assert "pandas" not in sys.modules
        if scenario == "pldt-pddt":
            from rstimes import Pddt
        import pandas as pd
    if scenario != "pddt-polars":
        assert Pldt(pd.Series([pd.Timestamp("2024-01-01")]))[0] == datetime(2024, 1, 1)
        assert Pldt([pd.NA, pd.NaT]).null_count() == 2
        assert Pldt.date_range("2024-01-01", periods=2, freq=pd.offsets.Day()).to_list() == [
            datetime(2024, 1, 1), datetime(2024, 1, 2),
        ]
    if scenario == "pldt-pddt":
        assert Pddt(Pldt(["2024-01-01"]))[0] == datetime(2024, 1, 1)
"""
    result = subprocess.run(
        [sys.executable, "-I", "-B", "-c", script, scenario],
        cwd=tmp_path,
        capture_output=True,
        text=True, encoding="utf-8",
        timeout=30,
    )
    assert result.returncode == 0, (result.stdout, result.stderr)


def _run_isolated(source, cwd, *args):
    return subprocess.run(
        [sys.executable, "-I", "-B", "-c", source, *args],
        cwd=cwd, capture_output=True, text=True, encoding="utf-8", timeout=30,
    )


@pytest.mark.parametrize("backend", ["pytz", "pandas", "polars"])
def test_native_passive_read_does_not_wait_for_partial_import(backend, tmp_path):
    if importlib.util.find_spec(backend) is None:
        pytest.skip(f"requires {backend}")
    result = _run_isolated("""
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, tzinfo
from threading import Event

from rstimes import Pydt, parse_to_epoch

backend = sys.argv[1]
assert backend not in sys.modules
first_export = {"pytz": "__version__", "pandas": "__version__", "polars": "Series"}
published, release = Event(), Event()

def trace(frame, event, arg):
    if (event == "line" and frame.f_code.co_name == "<module>"
            and frame.f_globals.get("__name__") == backend):
        assert sys.modules[backend].__dict__ is frame.f_globals
        assert first_export[backend] not in frame.f_globals
        published.set()
        assert release.wait(12)
        sys.settrace(None)
        return None
    return trace

def load():
    sys.settrace(trace)
    try:
        return __import__(backend)
    finally:
        sys.settrace(None)

class CustomZone(tzinfo):
    def utcoffset(self, value):
        return timedelta(hours=1)

class CustomDatetime(datetime):
    pass

def check_while_import_paused():
    if backend == "pytz":
        zone = CustomZone()
        value = Pydt(2024, 1, 1, tzinfo=zone)
        assert value.tzinfo is zone and value.utcoffset() == timedelta(hours=1)
    elif backend == "pandas":
        assert parse_to_epoch(CustomDatetime(1970, 1, 1), unit="ns") == 0
    else:
        try:
            parse_to_epoch(object())
        except TypeError as error:
            assert str(error).startswith("parse_to_epoch(): dtobj=")
        else:
            raise AssertionError("unsupported epoch input accepted")

with ThreadPoolExecutor(2) as pool:
    pending = pool.submit(load)
    try:
        assert published.wait(10)
        pool.submit(check_while_import_paused).result(timeout=2)
    finally:
        release.set()
    module = pending.result(timeout=12)

if backend == "pytz":
    value = Pydt(2024, 1, 1, tzinfo=module.timezone("America/New_York"))
    assert value.tzinfo.key == "America/New_York"
    assert value.utcoffset() == timedelta(hours=-5)
elif backend == "pandas":
    assert parse_to_epoch(module.Timestamp(7, unit="ns"), unit="ns") == 7
else:
    series = module.Series([7], dtype=module.Datetime("ns"))
    assert parse_to_epoch(series, unit="ns") == 7
print(True)
""", tmp_path, backend)
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert result.stdout.strip() == "True"


def test_pddt_does_not_wait_for_partially_initialized_polars(tmp_path):
    result = _run_isolated("""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import sys

import pandas as pd
from rstimes import Pddt

assert "polars" not in sys.modules
release, published = Event(), Event()

def trace(frame, event, arg):
    if event == "line" and frame.f_code.co_name == "<module>" and frame.f_globals.get("__name__") == "polars":
        assert sys.modules["polars"].__dict__ is frame.f_globals
        assert "Series" not in frame.f_globals
        published.set()
        assert release.wait(10)
        sys.settrace(None)
        return None
    return trace

def first_import():
    sys.settrace(trace)
    try:
        import polars
        return polars
    finally:
        sys.settrace(None)

with ThreadPoolExecutor(max_workers=1) as pool:
    pending = pool.submit(first_import)
    assert published.wait(10)
    try:
        assert Pddt(pd.Series(["2024-01-01"]))[0].year == 2024
    finally:
        release.set()
    pl = pending.result(timeout=10)
assert Pddt(pl.Series(["2024-01-01"]))[0].year == 2024
""", tmp_path)
    assert result.returncode == 0, (result.stdout, result.stderr)


def test_passive_module_readiness_does_not_cache_missing_or_replaced_modules(tmp_path):
    result = _run_isolated("""
import builtins
import sys
from types import ModuleType
from rstimes._core.optional import loaded_pandas, loaded_polars

real_import = builtins.__import__
attempts = []

def observe(name, *args, **kwargs):
    if name in ("pandas", "polars"):
        attempts.append(name)
    return real_import(name, *args, **kwargs)

builtins.__import__ = observe

class Impostor:
    @property
    def __class__(self):
        raise AssertionError("passive lookup invoked the object's __class__")

class Module(ModuleType):
    def __getattribute__(self, name):
        if name == "__dict__":
            raise AssertionError("passive lookup invoked the module's __dict__ override")
        return super().__getattribute__(name)

exports = {
    "pandas": ("Series", "Index", "DataFrame", "MultiIndex", "Timestamp", "Timedelta",
               "NA", "NaT", "__version__", "api", "arrays", "ArrowDtype"),
    "polars": ("Series", "DataFrame", "LazyFrame", "Date", "Datetime", "Time",
               "List", "Array", "Struct", "String", "Duration", "Int64", "__version__"),
}
for name, probe in (("pandas", loaded_pandas), ("polars", loaded_polars)):
    assert name not in sys.modules and probe() is None
    sys.modules[name] = Impostor()
    assert probe() is None
    first = Module(name)
    sys.modules[name] = first
    assert probe() is None
    for symbol in exports[name]:
        setattr(first, symbol, object())
    assert probe() is None
    second = ModuleType(name)
    sys.modules[name] = second
    assert probe() is None
    for symbol in exports[name]:
        setattr(second, symbol, object())
    assert probe() is second
    sys.modules.pop(name)
    assert probe() is None
assert attempts == []
""", tmp_path)
    assert result.returncode == 0, (result.stdout, result.stderr)


def test_pydt_version_one_instance_pickle_contract():
    from datetime import UTC
    import pickle
    from rstimes.pydt import _restore_pydt

    fields = (2020, 2, 29, 23, 59, 59, 123456)
    value = Pydt(*fields, tzinfo=UTC, fold=1)
    value.marker = {"roundtrip": 42}
    # The frozen M2 instance format restores the fields before applying metadata.
    assert value.__reduce_ex__(5) == (_restore_pydt, (Pydt, 1, fields, UTC, 1), {"marker": value.marker})
    restored = pickle.loads(pickle.dumps(value, protocol=5))
    assert type(restored) is Pydt and restored == value
    assert restored.fold == 1 and restored.tzinfo is UTC and restored.marker == value.marker


def test_public_python_methods_use_their_public_pickle_paths(tmp_path):
    result = _run_isolated("""
from concurrent.futures import ProcessPoolExecutor
from inspect import getattr_static, isgetsetdescriptor, ismethoddescriptor
from multiprocessing import get_context
import pickle
from types import ClassMethodDescriptorType, FunctionType

import polars as pl
from rstimes import Pddt, Pldt, Pydt

for owner, expected_module in (
    (Pydt, "rstimes.pydt"), (Pddt, "rstimes.pddt"), (Pldt, "rstimes.pldt"),
    (Pldt.pldt, "rstimes.pldt"), (pl.Expr.pldt, "rstimes.pldt"),
):
    checked = 0
    for name in dir(owner):
        if name.startswith("_"):
            continue
        descriptor = getattr_static(owner, name)
        function = descriptor
        if type(descriptor) is property:
            function = descriptor.fget
        elif type(descriptor) in (classmethod, staticmethod):
            function = descriptor.__func__
        if type(function) is not FunctionType or not function.__module__.startswith("rstimes."):
            continue
        assert function.__module__ == expected_module, (owner, name, function.__module__)
        checked += 1
        if type(descriptor) is property:
            # A property is a value descriptor, and its getter is not the
            # object reached when pickle resolves the descriptor's name.
            continue
        method = getattr(owner, name)
        restored = pickle.loads(pickle.dumps(method))
        if type(descriptor) is classmethod:
            assert restored.__func__ is method.__func__ and restored.__self__ is owner, (owner, name)
        else:
            assert restored is method, (owner, name)
    assert checked > 0, owner

base = Pydt.__base__
for name, descriptor in vars(base).items():
    if name in {"__hash__", "__lt__", "__le__", "__eq__", "__ne__", "__gt__", "__ge__"}:
        continue
    if isgetsetdescriptor(descriptor):
        assert getattr_static(Pydt, name) is descriptor
    elif ismethoddescriptor(descriptor):
        method = getattr(Pydt, name)
        restored = pickle.loads(pickle.dumps(method))
        if isinstance(descriptor, ClassMethodDescriptorType):
            assert restored.__self__ is Pydt and restored == method
        else:
            assert restored is descriptor

with ProcessPoolExecutor(max_workers=1, mp_context=get_context("spawn")) as pool:
    scalar = Pydt(2024, 1, 15)
    scalar.marker = {"roundtrip": 42}
    assert pool.submit(Pydt.fromordinal, scalar.toordinal()).result(10) == scalar
    assert pool.submit(scalar.days_in_year).result(10) == 366
    restored = pool.submit(pickle.loads, pickle.dumps(scalar)).result(10)
    assert type(restored) is Pydt and restored == scalar and restored.marker == scalar.marker
    column = Pldt(["2024-01-15", None])
    assert pool.submit(Pydt.days_in_year, scalar).result(10) == 366
    assert pool.submit(Pydt.is_month, scalar, 1).result(10) is True
    assert pool.submit(Pldt.is_year, column, 2024).result(10).to_list() == [True, False]
    assert pool.submit(Pldt.to_first_of, column, "M").result(10).day.to_list() == [1, None]
""", tmp_path)
    assert result.returncode == 0, (result.stdout, result.stderr)


@pytest.mark.parametrize("module,selection,expected_exit", [
    ("test_shared_strftime.py", "pddt", 2),
    ("test_fixed_snap_grid.py", "pddt_seconds", 2),
    ("test_state_and_native_boundaries.py", "other_date_classes", 1),
])
@pytest.mark.parametrize("failure,marker", [
    ("nested", "pandas._libs missing from installed package"),
    ("binary", "pandas binary ABI probe failed"),
])
def test_pandas_test_lanes_propagate_broken_backends(module, selection, expected_exit, failure, marker, tmp_path):
    target = Path(__file__).resolve().parents[2] / "tests" / "pldt" / module
    result = _run_isolated("""
import builtins
import sys

import pytest

target, selection, failure, marker = sys.argv[1:]
real_import = builtins.__import__

def candidate_import(name, globals=None, locals=None, fromlist=(), level=0):
    if name == "pandas" and (globals or {}).get("__name__") == "rstimes._core.optional":
        if failure == "nested":
            raise ModuleNotFoundError(marker, name="pandas._libs")
        raise ImportError(marker)
    return real_import(name, globals, locals, fromlist, level)

builtins.__import__ = candidate_import
raise SystemExit(pytest.main(["-rs", "-q", "-p", "no:cacheprovider", "-o", "addopts=", target, "-k", selection]))
""", tmp_path, str(target), selection, failure, marker)
    assert result.returncode == expected_exit, (result.stdout, result.stderr)
    assert marker in result.stdout, (result.stdout, result.stderr)


def test_to_pandas_names_the_requesting_entry_when_pandas_is_missing(tmp_path):
    result = _run_isolated("""
import sys

from rstimes import Pldt

assert "pandas" not in sys.modules
sys.modules["pandas"] = None
try:
    Pldt([0], unit="us").to_pandas()
except ImportError as error:
    assert "Pldt.to_pandas requires pandas" in str(error)
    assert "rstimes[pandas]" in str(error)
else:
    raise AssertionError("to_pandas accepted a missing pandas dependency")
""", tmp_path)
    assert result.returncode == 0, (result.stdout, result.stderr)


def test_require_polars_marks_missing_dependency_and_preserves_nested_import_error(tmp_path):
    result = _run_isolated("""
import builtins
import sys

from rstimes._core.optional import require_polars
from rstimes.errors import _ORIGIN_KEY, _OWN_TOKEN

assert "polars" not in sys.modules
real_import = builtins.__import__
missing = ModuleNotFoundError("test missing Polars", name="polars")
nested = ModuleNotFoundError("test broken Polars", name="polars._utils")
failure = missing

def import_polars(name, *args, **kwargs):
    if name == "polars":
        raise failure
    return real_import(name, *args, **kwargs)

builtins.__import__ = import_polars
try:
    require_polars()
except ImportError as error:
    assert type(error) is ImportError
    assert all(term in str(error) for term in ("Pldt", "Polars", "install", "rstimes[polars]"))
    assert vars(error)[_ORIGIN_KEY][0] is _OWN_TOKEN
else:
    raise AssertionError("expected the missing Polars error")

failure = nested
try:
    require_polars()
except ImportError as error:
    assert error is nested
    assert _ORIGIN_KEY not in vars(error)
else:
    raise AssertionError("expected the original nested import error")

builtins.__import__ = real_import
assert require_polars() is sys.modules["polars"]
""", tmp_path)
    assert result.returncode == 0, (result.stdout, result.stderr)


def _pandas_version_reads(source):
    tree = ast.parse(source)
    aliases = {"pd", "pandas"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            aliases.update(item.asname or item.name for item in node.names if item.name == "pandas")
        if isinstance(node, ast.ImportFrom) and node.module == "pandas":
            if any(item.name == "__version__" for item in node.names):
                yield node.lineno
    for node in ast.walk(tree):
        match node:
            case ast.Attribute(value=ast.Name(id=name), attr="__version__") if name in aliases:
                yield node.lineno
            case ast.Call(func=ast.Name(id="getattr"), args=[ast.Name(id=name), ast.Constant(value="__version__"), *_]) if name in aliases:
                yield node.lineno
            case ast.Call(func=ast.Name(id="version") | ast.Attribute(attr="version"), args=[ast.Constant(value="pandas")]):
                yield node.lineno


def test_pandas_versions_are_confined_to_optional():
    package = Path(__file__).resolve().parents[2] / "src" / "rstimes"
    paths = sorted(package.rglob("*.py"))
    assert paths, package
    for path in paths:
        if path != package / "_core" / "optional.py":
            assert not list(_pandas_version_reads(path.read_text(encoding="utf-8"))), path


@pytest.mark.parametrize("source", [
    'if pd.__version__ == "3.0.6": pass',
    'import pandas as backend\nversion = backend.__version__',
    'from pandas import __version__ as version',
    'getattr(pd, "__version__")',
    'metadata.version("pandas")',
])
def test_pandas_version_guard_rejects_adapter_special_cases(source):
    assert list(_pandas_version_reads(source))
    assert not list(_pandas_version_reads("pl.__version__"))


@pytest.mark.parametrize("backend,entry", [("pandas", "Pddt"), ("polars", "Pldt")])
def test_lazy_import_distinguishes_absent_and_broken_dependencies(tmp_path, backend, entry):
    result = _run_isolated("""
import builtins
import sys
import rstimes

backend, entry = sys.argv[1:]
assert backend not in sys.modules and entry not in vars(rstimes)
original_import = builtins.__import__
cause = RuntimeError("dependency initialization")
nested = ImportError("nested initialization", name=backend + ".internal")

def intercept(name, *args, **kwargs):
    if name == backend:
        if broken:
            raise nested from cause
        raise ModuleNotFoundError(name, name=name)
    return original_import(name, *args, **kwargs)

builtins.__import__ = intercept
for broken in (False, True):
    try:
        getattr(rstimes, entry)
    except ImportError as error:
        if broken:
            assert error is nested and error.__cause__ is cause
            assert error.msg == "nested initialization"
        else:
            assert type(error) is ImportError and error.msg is None
            assert error.__suppress_context__ is True and error.__cause__ is None
            assert isinstance(error.__context__, ModuleNotFoundError)
            assert entry in str(error) and backend in str(error).lower()
        assert entry not in vars(rstimes)
    else:
        raise AssertionError("missing dependency accepted")
""", tmp_path, backend, entry)
    assert result.returncode == 0, (result.stdout, result.stderr)
