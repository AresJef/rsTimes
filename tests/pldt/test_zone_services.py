"""Native timezone candidates use independent UTC answers and real TZif data."""
import hashlib
import numpy as np
import pytest
from rstimes_test_support.subproc import run_isolated_python
import json
import subprocess
import sys
from datetime import timezone, timedelta
from pathlib import Path
from rstimes import _native
from zoneinfo import ZoneInfo

pytestmark = pytest.mark.polars


def zone(key):
    from rstimes._pldt.tz import prepare_timezone
    return prepare_timezone(key)


@pytest.mark.parametrize("value", [1, 0, None, [True, 1], [None], np.array([1], dtype=np.int64)])
def test_ambiguous_true_boolean_roles(value):
    with pytest.raises(TypeError):
        _native._pldt_policies(value, "raise")


def test_simple_contexts_are_fixed_and_canonical():
    assert zone(None) is None
    assert zone("UTC") is zone(ZoneInfo("UTC"))
    assert zone("UTC").fixed_seconds == 0
    fixed = zone(timezone(timedelta(hours=8)))
    assert fixed.key == "Etc/GMT-8" and fixed.fixed_seconds == 28800
    assert fixed.plugin_kwargs()["data"] == b""
    with pytest.raises(ValueError, match="fixed|represent"):
        zone(timezone(timedelta(hours=5, minutes=30)))
    with pytest.raises(ValueError):
        zone(timezone(timedelta(hours=23)))


def test_rule_snapshot_is_native_bytes_and_versioned_by_real_data():
    context = zone(ZoneInfo("America/New_York"))
    data = context.plugin_kwargs()
    assert data["key"] == "America/New_York"
    assert type(data["data"]) is bytes and data["data"].startswith(b"TZif")
    assert len(hashlib.sha256(data["data"]).digest()) == 32
    assert data["fixed_seconds"] is None


def test_native_database_does_not_require_python_resource_lookup():
    result = run_isolated_python("-c", """
import sys
import zoneinfo
from rstimes._pldt.tz import prepare_timezone

fresh = zoneinfo.ZoneInfo.no_cache("America/New_York")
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
context = prepare_timezone(fresh)
assert context.key == "America/New_York"
assert context.fixed_seconds is None
assert context.plugin_kwargs()["data"].startswith(b"TZif")
""")
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("first", ("Asia/Shanghai","UTC","Etc/UTC"))
@pytest.mark.parametrize("mode", ("host_first","native_first","expression_first",
    "retry_host","retry_native","host_validation_precedes_publication",
    "native_success_host_unavailable","host_success_native_unavailable",
    "host_loses_native","host_loses_host","concurrent_same_name","lazy_and_explicit"))
def test_local_identity_first_success_and_backend_responsibilities(mode,first):
    result = subprocess.run([sys.executable,"-I","-B",str(Path(__file__).with_name("_product_ready_local_cases.py")),mode,first],
                            text=True, encoding="utf-8",capture_output=True,timeout=25)
    assert result.returncode == 0, result.stdout+result.stderr
    record = json.loads(result.stdout)
    assert record["checks"] and record["gil_before"] == record["gil_after"]


def test_rejected_lengths_bypass_caches_and_hot_keys_skip_validation(monkeypatch):
    from rstimes._core import localization
    from rstimes._pldt import tz

    named = localization._named_timezone
    target = tz._target_key
    before = named.cache_info(), target.cache_info()
    for key in ("", "x" * 10000):
        with pytest.raises(ValueError):
            localization.named_timezone(key)
        with pytest.raises(ValueError):
            tz.prepare_timezone(key)
    assert (named.cache_info(), target.cache_info()) == before

    checks = []
    validate = localization._valid_timezone_key

    def record(key):
        checks.append(key)
        return validate(key)

    monkeypatch.setattr(localization, "_valid_timezone_key", record)
    named.cache_clear()
    target.cache_clear()
    key = "Asia/Shanghai"
    first = tz.prepare_timezone(key)
    assert first.key == key and checks == [key]
    for _ in range(3):
        assert tz.prepare_timezone(key) is first
        assert localization.named_timezone(key).key == key
    assert checks == [key]
