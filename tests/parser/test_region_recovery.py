"""Region integration contracts with independent clock and integer expectations."""
import copy
import json
import pickle
import warnings
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import pytest
from rstimes import Configs, Pddt, Pydt, parse, parse_str, parse_to_epoch

pytestmark = [pytest.mark.pandas, pytest.mark.polars]


ROOT=next(parent for parent in Path(__file__).resolve().parents if (parent/"Cargo.toml").is_file())
INPUTS=json.loads((Path(__file__).with_name('data')/'region_inputs.json').read_text(encoding='utf-8'))['rows']

@pytest.mark.parametrize('row',INPUTS,ids=lambda x:x['id'])
@pytest.mark.parametrize('fn',[parse_str,parse])
def test_fixed_region_and_strict_expectations(row,fn):
    cfg=Configs();cfg.set_tzone(set(row['regions']))
    kw=dict(row['kwargs'],cfg=cfg)
    if row['default'] is not None:
        v=row['default'];kw['default']=datetime(*v[:7],fold=v[7])
    out=fn(row['text'],**kw);offset=out.utcoffset()
    actual=dict(fields=[getattr(out,k) for k in ('year','month','day','hour','minute','second','microsecond')],fold=out.fold,zone_key=getattr(out.tzinfo,'key',None),offset_seconds=None if offset is None else int(offset.total_seconds()))
    expected=dict(row['expected'])
    if row['id']=='Z07': expected.update(fields=[2024,3,10,2,30,0,0],fold=0,offset_seconds=-18000)
    if row['id']=='Z08': expected.update(fields=[2024,10,6,2,15,0,0],fold=0,offset_seconds=37800)
    assert actual==expected

@pytest.mark.parametrize('fold',[0,1])
@pytest.mark.parametrize('zone,text,hour',[('America/New_York','2024-11-03 01:30:00.123456789',1),('Australia/Lord_Howe','2024-04-07 01:45:00.123456789',1)])
def test_fold_and_nanos_are_shared_with_epoch(zone,text,hour,fold):
    cfg=Configs();cfg.add_tzone(zone);default=datetime(2024,1,1,fold=fold)
    local=datetime.fromisoformat(text[:26]).replace(tzinfo=ZoneInfo(zone),fold=fold)
    utc=local.astimezone(timezone.utc);delta=utc.replace(tzinfo=None)-datetime(1970,1,1)
    expected=((delta.days*86400+delta.seconds)*1000000+delta.microseconds)*1000+789
    assert parse_to_epoch(text+' '+zone,'ns',cfg=cfg,default=default,strict=True)==expected
    assert parse_str(text+' '+zone,cfg=cfg,ignoretz=False,default=default,strict=True).fold==fold

@pytest.mark.parametrize('zone,text,forward,backward',[('America/New_York','2024-03-10 02:30',(3,30),(1,30)),('Australia/Lord_Howe','2024-10-06 02:15',(2,45),(1,45))])
def test_gap_resolution_and_strict_error(zone,text,forward,backward):
 cfg=Configs();cfg.add_tzone(zone)
 fields=datetime.fromisoformat(text)
 for strict in (False,True):
  for default in (None,datetime(2024,1,1,fold=0),datetime(2024,1,1,fold=1)):
   out=parse_str(text+' '+zone,cfg=cfg,ignoretz=False,default=default,strict=strict)
   assert out.replace(tzinfo=None)==fields
   assert out.fold==(default.fold if default is not None else 0)
   with pytest.raises(ValueError,match='exist'):
    parse_str(text+' '+zone,cfg=cfg,ignoretz=False,default=default,strict=strict,dtclass=Pydt)

@pytest.mark.parametrize('default',[None,date(2024,1,1)])
def test_repeated_time_requests_datetime_default(default):
 cfg=Configs();cfg.add_tzone('America/New_York')
 out=parse_str('2024-11-03 01:30 America/New_York',cfg=cfg,ignoretz=False,strict=True,default=default)
 assert out.fold==0 and out.utcoffset()==timedelta(hours=-4)

@pytest.mark.parametrize('fn',[parse_str,parse])
def test_constructor_called_once_with_resolved_fields(fn):
    cfg=Configs();cfg.add_tzone('Asia/Shanghai');calls=[]
    class Child(datetime):pass
    def factory(**kwargs):calls.append(kwargs);cfg.set_tzone(None);return Child(**kwargs)
    out=fn('2024-01-02 12:00 Asia/Shanghai',cfg=cfg,ignoretz=False,dtclass=factory)
    assert type(out) is Child and out.utcoffset()==timedelta(hours=8) and len(calls)==1
    assert not cfg.tzone


def test_region_precedes_offset_and_ignored_region_requires_no_registration():
    cfg=Configs();cfg.add_tzone('Asia/Shanghai')
    assert parse_str('2024-01-02 12:00+01:00 [Asia/Shanghai]',cfg=cfg,ignoretz=False).utcoffset()==timedelta(hours=8)
    assert parse_str('2024-01-02 12:00 Asia/Shanghai')==datetime(2024,1,2,12)
    with pytest.raises(Exception,match='register'):parse_str('2024-01-02 12:00 Asia/Shanghai',ignoretz=False)

@pytest.mark.parametrize('protocol',range(pickle.HIGHEST_PROTOCOL+1))
def test_region_snapshot_roundtrips_independent(protocol):
    cfg=Configs();cfg.add_tzone('Asia/Shanghai');cfg.add_month('harvest',10)
    clone=pickle.loads(pickle.dumps(cfg,protocol=protocol));cfg.del_tzone('Asia/Shanghai')
    assert clone.tzone=={'Asia/Shanghai'} and clone.month['harvest']==10
    snap=clone.__reduce__()[2];snap[5].clear();assert clone.tzone=={'Asia/Shanghai'}


def test_legacy_v1_snapshot_is_rejected_atomically():
    cfg=Configs();cfg.add_month('harvest',10);state=cfg.__reduce__()[2]
    target = Configs()
    target.add_tzone('Asia/Shanghai')
    original = target.__reduce__()[2]
    with pytest.raises(ValueError, match='unsupported state format'):
        target.__setstate__((state[0], 1, *state[2:5]))
    assert target.__reduce__()[2] == original


def test_restore_unavailable_zone_warns_and_warning_error_is_atomic(monkeypatch):
    import zoneinfo
    cfg=Configs();cfg.add_month('harvest',10);original=cfg.month
    state=list(Configs().__reduce__()[2]);state[5]={'Asia/Shanghai'}
    def unavailable(key):raise ZoneInfoNotFoundError(key)
    monkeypatch.setattr(zoneinfo,'ZoneInfo',unavailable)
    with warnings.catch_warnings():
        warnings.simplefilter('error',RuntimeWarning)
        with pytest.raises(RuntimeWarning):cfg.__setstate__(tuple(state))
    assert cfg.month==original and not cfg.tzone
    with pytest.warns(RuntimeWarning,match='unavailable'):cfg.__setstate__(tuple(state))
    assert cfg.tzone=={'Asia/Shanghai'}
    with pytest.raises(Exception,match='unavailable'):parse_str('2024-01-02 Asia/Shanghai',cfg=cfg,ignoretz=False)


def test_shared_pydt_pddt_region_and_nano_results():
    cfg=Configs();cfg.add_tzone('Asia/Shanghai');text='2024-01-02 12:00:00.123456789 Asia/Shanghai'
    assert Pydt.parse(text,cfg=cfg,ignoretz=False).tzinfo.key=='Asia/Shanghai'
    out=Pddt([text],cfg=cfg,unit='ns')
    assert out.asi8[0]==1704168000123456789 and str(out.tz)=='Asia/Shanghai'
    assert out[0].nanosecond==789


def test_pddt_region_localization_uses_explicit_array_policy():
 cfg=Configs();cfg.add_tzone('America/New_York')
 # P10: Parser yields local fields; the array selects its actual candidate.
 out=Pddt(['2024-11-03 01:30 America/New_York'],cfg=cfg,strict=True,ambiguous=False)
 assert out.hour[0]==1 and out[0].fold==1
 with pytest.raises(ValueError):
  Pddt(['2024-11-03 01:30 America/New_York'],cfg=cfg)


def test_only_new_public_config_names_exist():
    cfg=Configs()
    for namespace in ('jump','pertain','utc','month','weekday','hms','ampm','tzoffset','tzone'):
        for verb in ('add','del','set'):assert hasattr(cfg,verb+'_'+namespace)
    assert not hasattr(cfg,'tz')
    assert not any(hasattr(cfg,verb+'_'+n) for verb in ('remove','replace') for n in ('month','tz'))


@pytest.mark.parametrize("text", ["2024-05-07", "20240507", "2024-060", "2024-W09-4",
    "2024-05-07T12:34:56.123456789", "2024-05-07T12:34+05:30", "2024-05-07 12:99",
    "May 7, 2024 3:30 pm", "2024-05-07 at 15:30", "0001-01-01", "9999-12-31"])
def test_complete_iso_epoch_matches_shared_configured_route(text):
    # An explicit default configuration keeps this route on the shared scanner.
    assert parse_to_epoch(text, "ns") == parse_to_epoch(text, "ns", cfg=Configs())


def test_epoch_explicit_sort_callback_is_not_skipped_by_iso_shortcut():
    calls = []
    class Order:
        def __bool__(self):calls.append("year"); return True
    with pytest.raises(TypeError):
        parse_to_epoch("1970-01-01", "ns", yearfirst=Order())
    assert calls == []


def test_pddt_parse_unavailable_registered_region_utf8_error(monkeypatch):
    import zoneinfo

    import polars as pl
    from rstimes.errors import ParseError

    key = "Asia/Shanghai"
    state = list(Configs().__reduce__()[2])
    state[5] = {key}
    cfg = Configs()

    def unavailable(name):
        raise ZoneInfoNotFoundError(name)

    with monkeypatch.context() as patch:
        patch.setattr(zoneinfo, "ZoneInfo", unavailable)
        with pytest.warns(RuntimeWarning, match="unavailable"):
            cfg.__setstate__(tuple(state))

    values = [None, "2024-01-02 Asia/Shanghai"]
    column = pl.Series("t", values, dtype=pl.String)
    with pytest.raises(ParseError) as caught:
        Pddt.parse(column, cfg=cfg)
    assert type(caught.value) is ParseError
    message = str(caught.value)
    for fragment in ("Pddt.parse", "data[1]", key, "install timezone data", "restore or register"):
        assert fragment in message

    with pytest.raises(ParseError, match="not registered") as unregistered:
        Pddt.parse(column, cfg=Configs())
    assert type(unregistered.value) is ParseError
    assert "cfg.add_tzone" in str(unregistered.value)

    with pytest.raises(ParseError, match="registered region is unavailable") as objects:
        Pddt.parse(values, cfg=cfg)
    assert type(objects.value) is ParseError
    assert "data[1]" in str(objects.value)

    from rstimes import Pldt
    for source in (values, column):
        with pytest.raises(ParseError, match=r"data\[1\].*unavailable") as missing:
            Pldt.parse(source, cfg=cfg)
        assert type(missing.value) is ParseError


def test_zone_key_boundaries_across_consumers(monkeypatch):
    import polars as pl
    import zoneinfo
    from rstimes import Pldt, _native
    from rstimes._core import localization
    from rstimes.errors import ConfigError

    class EvilStr(str):
        def forbidden(self, *args):
            raise AssertionError("virtual string operation")

        __len__ = __str__ = __repr__ = __hash__ = __getitem__ = lower = forbidden

    class ZoneSet(set):
        # Yield the subclass without hashing it in the test itself.
        def __iter__(self):
            yield key

    cfg = Configs()
    cfg.add_tzone("Asia/Shanghai")
    series = pl.Series("clock", [datetime(2024, 1, 1)], dtype=pl.Datetime("us"))
    targets = (Pydt(2024, 1, 1).tz_localize, Pddt(["2024-01-01"]).tz_localize,
               Pldt(series).tz_localize, series.pldt.tz_localize, pl.col("clock").pldt.tz_localize)

    lookups = []

    def missing_zone(name):
        lookups.append(name)
        raise ZoneInfoNotFoundError(name)

    monkeypatch.setattr(localization, "ZoneInfo", missing_zone)
    for text in ("a" * 64, "a" * 64 + "/" + "b" * 63, "語" * 21 + "x", "語" * 21 + "x/" + "é" * 31 + "z"):
        for key in (text, EvilStr(text)):
            assert _native._valid_timezone_key(key)
            for call in targets:
                lookups.clear()
                with pytest.raises(ValueError) as missing:
                    call(key)
                assert isinstance(missing.value.__cause__, ZoneInfoNotFoundError)
                assert lookups and all(name == text for name in lookups)

    def unexpected_lookup(name):
        pytest.fail("invalid key reached ZoneInfo")

    monkeypatch.setattr(localization, "ZoneInfo", unexpected_lookup)
    monkeypatch.setattr(zoneinfo, "ZoneInfo", unexpected_lookup)
    devices = ["CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"]
    devices.extend(prefix + number for prefix in ("COM", "LPT") for number in "123456789¹²³")
    invalid = ["x" * 10000, "a" * 65, "a" * 64 + "/" + "b" * 64, "語" * 21 + "xx",
               "語" * 21 + "x/" + "é" * 32, "X/Y./Z", "X/Y /Z", "../X", "X//Y"]
    invalid.extend("X" + chr(code) + "Y" for code in (*range(32), 127))
    invalid.extend("X" + char + "Y" for char in '\\:*?"<>|')
    invalid.extend(devices)
    invalid.extend("X/" + name.lower() + ".txt" for name in devices)
    for text in invalid:
        for key in (text, EvilStr(text)):
            assert not _native._valid_timezone_key(key)
            for call in (*targets, _native._pldt_named_zone_context):
                with pytest.raises(ValueError) as caught:
                    call(key)
                assert caught.value.__cause__ is None and len(str(caught.value)) < 1000
            with pytest.raises(ConfigError) as added:
                cfg.add_tzone(key)
            with pytest.raises(ConfigError) as replaced:
                cfg.set_tzone(ZoneSet({"unused"}))
            for error in (added.value, replaced.value):
                assert error.__cause__ is None and len(str(error)) < 1000
            assert cfg.tzone == {"Asia/Shanghai"}


def test_zoneinfo_package_directory_and_custom_tzpath(tmp_path):
    from struct import pack
    from rstimes_test_support.subproc import run_isolated_python

    root = tmp_path / "tzdata" / "zoneinfo"
    directory = root / "America" / "Argentina"
    directory.mkdir(parents=True)
    for package in (root.parent, root, directory.parent, directory):
        (package / "__init__.py").touch()
    # TZif v1, one UTC type, no transitions, standard and UT indicators.
    data = b"TZif" + bytes(16) + pack(">6I", 1, 1, 0, 0, 1, 4) + bytes(6) + b"UTC\0\1\1"
    assert len(data) == 56
    (root / "UTC").write_bytes(data)
    result = run_isolated_python("-c", """
import importlib
import os
from pathlib import Path
import sys
import zoneinfo
import pytest
from rstimes import Configs, Pydt, _native
from rstimes._core import localization
from rstimes.errors import ConfigError, ParseError
from rstimes import parse_str

root = Path.cwd() / "tzdata" / "zoneinfo"
sys.path.insert(0, str(Path.cwd()))
# Importing rstimes can preload the installed package when TZPATH is empty.
for name in tuple(sys.modules):
    if name == "tzdata" or name.startswith("tzdata."):
        del sys.modules[name]
importlib.invalidate_caches()
zoneinfo.reset_tzpath(())
zoneinfo.ZoneInfo.clear_cache()
key = "America/Argentina"
path = root / key
probe = IsADirectoryError(21, "directory", str(path))
assert "tzdata.zoneinfo" not in sys.modules
assert not _native._is_tzdata_directory_error(probe, key)
assert "tzdata.zoneinfo" not in sys.modules
assert zoneinfo.ZoneInfo.no_cache("UTC").utcoffset(None).total_seconds() == 0
assert Path(sys.modules["tzdata.zoneinfo"].__file__).parent.samefile(root)
dir_error = probe
if os.name == "nt":
    dir_error = PermissionError(13, "denied", str(path))
expected = zoneinfo.ZoneInfoNotFoundError
if sys.version_info < (3, 14):
    # gh-85702 was backported to some 3.13 builds. Exercise the native
    # fallback even when zoneinfo already translates directory errors.
    expected = (zoneinfo.ZoneInfoNotFoundError, type(dir_error))
    assert _native._is_tzdata_directory_error(dir_error, key) is True
    if os.name != "nt":
        denied = PermissionError(13, "denied", str(path))
        assert _native._is_tzdata_directory_error(denied, key) is False
else:
    assert _native._is_tzdata_directory_error(dir_error, key) is False
for error in (probe, dir_error) if os.name == "nt" else (probe,):
    assert not _native._is_tzdata_directory_error(error, "America")
    file_error = type(error)(error.errno, "file", str(root / "UTC"))
    assert not _native._is_tzdata_directory_error(file_error, "UTC")
    missing = type(error)(error.errno, "missing filename")
    assert not _native._is_tzdata_directory_error(missing, key)

with pytest.raises(expected) as direct:
    zoneinfo.ZoneInfo.no_cache(key)
cfg = Configs()
cfg.add_tzone("UTC")
before = cfg.__reduce__()[2]
for kind, call in ((ValueError, Pydt(2024, 1, 1).tz_localize),
                   (ValueError, localization._local_from_name),
                   (ConfigError, cfg.add_tzone), (ConfigError, lambda k: cfg.set_tzone({k}))):
    with pytest.raises(kind) as caught:
        call(key)
    cause = caught.value.__cause__
    assert type(cause) is type(direct.value)
    if isinstance(cause, OSError):
        assert Path(cause.filename).samefile(path)
    assert cfg.__reduce__()[2] == before
with pytest.warns(RuntimeWarning) as notes:
    cfg.__setstate__((*before[:5], {key}))
assert len(notes) == 1 and cfg.tzone == {key}
with pytest.raises(ParseError):
    parse_str("2024-01-02 " + key, cfg=cfg, ignoretz=False)

custom_root = Path.cwd() / "z"
custom_root.mkdir()
zoneinfo.reset_tzpath((str(custom_root),))
zoneinfo.ZoneInfo.clear_cache()
for custom in ("Custom/Office", "a" * 64 + "/" + "b" * 63, "語" * 21 + "x/" + "é" * 31 + "z"):
    target = custom_root / custom
    target.parent.mkdir(exist_ok=True)
    target.write_bytes((root / "UTC").read_bytes())
    assert _native._valid_timezone_key(custom)
    value = Pydt(2024, 1, 1).tz_localize(custom)
    assert value.tzinfo.key == custom and value.utcoffset().total_seconds() == 0
    cfg.set_tzone({custom})
    assert cfg.tzone == {custom}
""", cwd=tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
