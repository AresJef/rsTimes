"""Exercise both directions of the Arrow C boundary outside the pytest process."""

from datetime import date, time
from pathlib import Path
import sys

import numpy as np
import polars as pl
import pytest

from rstimes import Pldt
from rstimes.errors import ParseError

pytestmark = pytest.mark.polars


class CustomPldt(Pldt):
    pass


def _check_names(entry):
    args = ("%Y-%m-%d",) if entry == "strptime" else ()
    values = ["1970-01-02", None]
    ticks = [86_400_000_000_000, None]
    for cls in (Pldt, CustomPldt):
        parse = getattr(cls, entry)

        def check(data, name, expected):
            original = data.name if isinstance(data, pl.Series) else None
            result = parse(data, *args, unit="ns", tz="UTC", name=name)
            if isinstance(data, pl.Series):
                assert data.name == original
            assert type(result) is cls
            assert result.name == (original if name is None else name)
            assert result.dtype == pl.Datetime("ns", "UTC")
            assert result.to_physical().to_list() == expected

        check(values, "a\0b", ticks)
        for dtype, rows, expected in [
            (pl.String, values, ticks),
            (pl.Object, values, ticks),
            (pl.String, [], []),
            (pl.Null, [None, None], [None, None]),
        ]:
            source = pl.Series("source", rows, dtype=dtype)
            check(source, None, expected)
            check(source, "a\0b", expected)
            for name in ("\0ab", "a\0b", "ab\0", "\0列\0名\0"):
                named = source.rename(name)
                for override in (None, "safe", "", "out\0put"):
                    check(named, override, expected)

    errors = []
    for name in ("source", "a\0b"):
        bad = pl.Series(name, [*values, "bad-first", "bad-second"])
        with pytest.raises(ValueError, match=r"\[2\]") as caught:
            getattr(Pldt, entry)(bad, *args)
        assert bad.name == name
        errors.append((type(caught.value), str(caught.value)))
    assert errors[0] == errors[1]

    if entry == "parse":
        for value, expected in [("00:01", 60_000_000), (None, None)]:
            data = pl.Series("a\0b", [value], dtype=pl.String)
            result = Pldt.parse(data, default="1970-01-01", unit="us")
            assert result.name == data.name == "a\0b"
            assert result.to_physical().to_list() == [expected]


def _isolated(entry, tmp_path):
    from rstimes_test_support.subproc import run_isolated_python

    child = run_isolated_python(Path(__file__).resolve(), entry, cwd=tmp_path, timeout=90)
    assert child.returncode == 0, child.stdout + child.stderr
    assert "PanicException" not in child.stderr
    assert "panicked" not in child.stderr


@pytest.mark.parametrize("entry", ["parse", "strptime", "fromisoformat"])
def test_eager_arrow_names(entry, tmp_path):
    _isolated(entry, tmp_path)


@pytest.mark.parametrize("prefix", ["7" * 72, "界" * 72])
@pytest.mark.parametrize("fmt, suffix", [("%Y%m%d", "19700102"), ("%d %B %Y", "02 January 1970")])
def test_long_strptime_rows(prefix, fmt, suffix):
    rows = [prefix + suffix, None, prefix + suffix]
    result = Pldt.strptime(rows, prefix + fmt, unit="ms")
    assert result.to_physical().to_list() == [86_400_000, None, 86_400_000]
    with pytest.raises(ValueError, match=r"dtstr\[3\]"):
        Pldt.strptime([*rows, prefix + "bad"], prefix + fmt)


_NUL = "a\0b"
_DAY = date(1970, 1, 2)
_FACTORY_CASES = (
    "seconds_override", "seconds_source", "microseconds_numpy", "datetime_pandas",
    "datetime64_numpy", "date_source", "date_override", "combine_date", "combine_time",
    "ordinal_override", "ordinal_list",
)


def _factory_call(cls, case, name):
    numbers = pl.Series(name, [1])
    days = pl.Series(name, [_DAY])
    clocks = pl.Series(name, [time()])
    ordinal = pl.Series(name, [719163])
    if case == "datetime_pandas":
        import pandas as pd

        source = pd.Series(pd.to_datetime(["1970-01-02"]), name=name)
        before = source.copy()
        result = cls.fromdatetime(source)
        assert source.equals(before) and source.name == name
        return result
    calls = {
        "seconds_override": (cls.fromseconds, (numbers.rename("x"),), {"name": name}),
        "seconds_source": (cls.fromseconds, (numbers,), {}),
        "microseconds_numpy": (cls.frommicroseconds, (np.array([1]),), {"name": name}),
        "datetime64_numpy": (cls.fromdatetime64, (np.array([0], dtype="datetime64[ns]"),), {"name": name}),
        "date_source": (cls.fromdate, (days,), {}),
        "date_override": (cls.fromdate, (days.rename("x"),), {"name": name}),
        "combine_date": (cls.combine, (days, time()), {}),
        "combine_time": (cls.combine, (_DAY, clocks), {}),
        "ordinal_override": (cls.fromordinal, (ordinal,), {"name": "safe"}),
        "ordinal_list": (cls.fromordinal, ([719163],), {"name": name}),
    }
    factory, args, kwargs = calls[case]
    inputs = [(x, x.name, x.dtype, x.to_list()) for x in args if isinstance(x, pl.Series)]
    result = factory(*args, **kwargs)
    for source, original, dtype, values in inputs:
        assert (source.name, source.dtype, source.to_list()) == (original, dtype, values)
    return result


def _check_factory(case):
    for cls in (Pldt, CustomPldt):
        normal = _factory_call(cls, case, "clock")
        actual = _factory_call(cls, case, _NUL)
        assert type(actual) is type(normal) is cls
        assert normal.name == ("safe" if case == "ordinal_override" else "clock")
        assert actual.name == ("safe" if case == "ordinal_override" else _NUL)
        assert actual.dtype == normal.dtype
        assert actual.to_physical().to_list() == normal.to_physical().to_list()


def _check_product_names():
    # Reuse the product matrix and its independent tick expectations.
    if __name__ == "__main__":
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "_support"))
    from rstimes_test_support.pldt_fixtures import ENTRIES, named_input

    for entry in ENTRIES:
        for length in (0, 2):
            normal = named_input(entry, "clock", length)
            actual = named_input(entry, _NUL, length)
            assert actual.name == _NUL and normal.name == "clock"
            assert actual.dtype == normal.dtype
            assert actual.null_count() == normal.null_count() == 0


def _check_components():
    for cls in (Pldt, CustomPldt):
        year = pl.Series(_NUL, [1970, None])
        week = pl.Series("w\0", [1, 1])
        weekday = pl.Series("\0d", [5, 6])
        for override in (None, "", "safe", "out\0put"):
            result = cls.fromisocalendar(year, week, weekday, name=override)
            assert type(result) is cls and result.dtype == pl.Datetime("us")
            assert result.name == (_NUL if override is None else override)
            assert result.to_physical().to_list() == [86_400_000_000, None]
        assert [(x.name, x.to_list()) for x in (year, week, weekday)] == [
            (_NUL, [1970, None]), ("w\0", [1, 1]), ("\0d", [5, 6]),
        ]
        for factory, values, expected in [
            (cls.fromseconds, [1, None], [1_000_000, None]),
            (cls.fromdate, [_DAY, None], [86_400_000_000, None]),
            (cls.fromordinal, [719164, None], [86_400_000_000, None]),
        ]:
            source = pl.Series(_NUL, values)
            actual = factory(source, unit="us")
            assert type(actual) is cls and actual.name == source.name == _NUL
            assert source.to_list() == values and actual.to_physical().to_list() == expected


def _check_errors():
    for factory, values, error in [
        (Pldt.fromseconds, [None, "bad", "worse"], TypeError),
        (Pldt.fromordinal, [None, "bad", "worse"], TypeError),
        (lambda s: Pldt.combine(s, time()), [None, "bad", "worse"], ValueError),
        (lambda s: Pldt.fromdate(s, unit="ns"), [_DAY, date(3000, 1, 1), date(4000, 1, 1)], OverflowError),
    ]:
        messages = []
        for name in ("clock", _NUL):
            data = pl.Series(name, values)
            with pytest.raises(error, match=r"\[1\]") as caught:
                factory(data)
            messages.append((type(caught.value), str(caught.value)))
            assert data.name == name and data.to_list() == values
        assert messages[0] == messages[1]
    with pytest.raises(ParseError, match=r"Pldt\.fromisoformat.*dtstr\[0\]") as malformed:
        Pldt.fromisoformat(pl.Series("x", ["bad"]), name="\udc80")
    assert type(malformed.value) is ParseError
    with pytest.raises(ValueError, match=r"Pldt\.fromisoformat.*name=") as invalid:
        Pldt.fromisoformat(pl.Series("x", ["2024-02-29"]), name="\udc80")
    assert type(invalid.value) is ValueError
    assert type(invalid.value.__cause__) is UnicodeEncodeError


def _check_nested():
    cases = [
        (Pldt.fromisoformat, "fromisoformat requires ISO String or Null input"),
        (Pldt.fromseconds, "numeric factories require numeric values"),
        (Pldt.fromdate, "fromdate requires Date/Datetime input"),
        (Pldt.fromdatetime, "fromdatetime requires Datetime input"),
        (lambda s, **kw: Pldt.combine(s, time(), **kw), "unsupported date/clock dtype"),
        (lambda s, **kw: Pldt.combine(_DAY, s, **kw), "unsupported date/clock dtype"),
        (Pldt.fromordinal, "ordinal: calendar components require integers"),
        (lambda s, **kw: Pldt.fromisocalendar(1970, s, 5, **kw), "week: calendar components require integers"),
        (lambda s, **kw: Pldt.fromdayofyear(1970, s, **kw), "doy: calendar components require integers"),
    ]
    messages = {}
    for field in ("ok", _NUL):
        row = {field: "1970-01-02"}
        struct = pl.DataFrame({field: ["1970-01-02"]}).select(pl.struct(pl.all())).to_series()
        assert struct.name == field
        for data in (
            struct, pl.Series(_NUL, [row]), pl.Series("x", [[row]]),
            pl.Series("x", [[row]], dtype=pl.Array(pl.Struct({field: pl.String}), 1)),
        ):
            original = data.name, data.dtype, data.to_list()
            for factory, detail in cases:
                for name in (None, "safe"):
                    with pytest.raises(TypeError) as caught:
                        factory(data, name=name)
                    message = str(caught.value)
                    assert type(caught.value) is TypeError
                    assert message.startswith("Pldt.") and detail in message
                    assert message == messages.setdefault(factory, message)
                    assert (data.name, data.dtype, data.to_list()) == original
            with pytest.raises(ValueError, match="omit size"):
                Pldt.fromisoformat(data, size=1)


@pytest.mark.parametrize("case", [*_FACTORY_CASES, "product", "components", "errors", "nested"])
def test_factory_arrow_boundary(case, tmp_path):
    if case == "datetime_pandas":
        pytest.importorskip("pandas")
    _isolated(case, tmp_path)


if __name__ == "__main__":
    case = sys.argv[1]
    if case in _FACTORY_CASES:
        _check_factory(case)
    elif case in ("parse", "strptime", "fromisoformat"):
        _check_names(case)
    else:
        checks = {"product": _check_product_names, "components": _check_components,
                  "errors": _check_errors, "nested": _check_nested}
        checks[case]()
