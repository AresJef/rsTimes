"""Exercise both directions of the Arrow C boundary outside the pytest process."""

from pathlib import Path
import subprocess
import sys

import polars as pl
import pytest

from rstimes import Pldt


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


@pytest.mark.parametrize("entry", ["parse", "strptime", "fromisoformat"])
def test_eager_arrow_names(entry, tmp_path):
    child = subprocess.run(
        [sys.executable, "-I", "-B", str(Path(__file__).resolve()), entry],
        cwd=tmp_path, capture_output=True, text=True, timeout=90,
    )
    assert child.returncode == 0, child.stdout + child.stderr
    assert "PanicException" not in child.stderr


@pytest.mark.parametrize("prefix", ["7" * 72, "界" * 72])
@pytest.mark.parametrize("fmt, suffix", [("%Y%m%d", "19700102"), ("%d %B %Y", "02 January 1970")])
def test_long_strptime_rows(prefix, fmt, suffix):
    rows = [prefix + suffix, None, prefix + suffix]
    result = Pldt.strptime(rows, prefix + fmt, unit="ms")
    assert result.to_physical().to_list() == [86_400_000, None, 86_400_000]
    with pytest.raises(ValueError, match=r"dtstr\[3\]"):
        Pldt.strptime([*rows, prefix + "bad"], prefix + fmt)


if __name__ == "__main__":
    _check_names(sys.argv[1])
