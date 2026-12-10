"""Explicit Wave 2 acceptance guards for Python boundaries and optional imports."""

import json
import re
import subprocess
import sys

import numpy as np
import polars as pl
import pytest

from rstimes import Pddt, Pldt, Pydt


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
            "Pldt.pldt.diff", "unit",
            lambda fake: Pldt([0], unit="us").pldt.diff([0], unit=fake),
            id="diff-unit",
        ),
        pytest.param(
            "Pldt.pldt.diff", "inclusive",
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
        text=True,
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
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, (result.stdout, result.stderr)
