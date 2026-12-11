"""Native timezone candidates use independent UTC answers and real TZif data."""

from datetime import timezone, timedelta
from zoneinfo import ZoneInfo
import hashlib
import numpy as np
import pytest

from rstimes import _native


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


def test_native_database_does_not_require_python_resource_lookup(monkeypatch):
    from rstimes._pldt import tz as _pldt_timezone
    fresh = ZoneInfo.no_cache("America/New_York")
    monkeypatch.setattr(_pldt_timezone.zoneinfo, "TZPATH", ())
    context = _pldt_timezone.prepare_timezone(fresh)
    assert context.key == "America/New_York"
    assert context.fixed_seconds is None
    assert context.plugin_kwargs()["data"].startswith(b"TZif")
