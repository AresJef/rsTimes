"""Independent formatted longest-name answers and live configuration lifecycle."""
import copy
from datetime import datetime, timedelta, timezone
import pickle
import polars as pl
import pytest
from rstimes import Configs, Pddt, Pldt, Pydt, _native
from rstimes.errors import ConfigError, ParseError

pytestmark = [pytest.mark.pandas, pytest.mark.polars]


FMT = "%d %B %Y"


def _ticks(month):
    delta = datetime(2024, month, 14) - datetime(1970, 1, 1)
    return delta.days * 86_400_000_000_000


def _read(entry, text, cfg, fmt=FMT):
    if entry == "Pydt":
        return Pydt.strptime(text, fmt, cfg=cfg)
    if entry == "Pddt":
        return Pddt.strptime([text, None], fmt, unit="ns", cfg=cfg).asi8.tolist()
    if entry == "Pldt":
        return Pldt.strptime([text, None], fmt, unit="ns", cfg=cfg).to_physical().to_list()
    frame = pl.DataFrame({"text": [text, None]})
    options = {"tz": "UTC"} if "%Z" in fmt or "%z" in fmt else {}
    expr = pl.col("text").pldt.strptime(fmt, unit="ns", cfg=cfg, **options)
    return frame.select(expr).to_series().cast(pl.Int64).to_list()


@pytest.mark.parametrize("entry", ["Pydt", "Pddt", "Pldt", "Expr"])
@pytest.mark.parametrize("word,month", [("har", 2), ("harvest", 3), ("harvester", 4)])
def test_longest_registered_prefix_keeps_its_own_month(entry, word, month):
    cfg = Configs()
    cfg.set_month({"harvest": 3, "har": 2, "harvester": 4})
    actual = _read(entry, "14 " + word + " 2024", cfg)
    if entry == "Pydt":
        assert actual == Pydt(2024, month, 14)
    elif entry == "Pddt":
        assert actual == [_ticks(month), -(1 << 63)]
    else:
        assert actual == [_ticks(month), None]


@pytest.mark.parametrize("word", ["字", "éé", "𐐀𐐀", "a" * 128, "b" * 512])
def test_codepoint_lengths_and_long_aliases_preserve_answers(word):
    cfg = Configs()
    cfg.set_month({word: 10})
    assert Pydt.strptime("14 " + word + " 2024", FMT, cfg=cfg) == Pydt(2024, 10, 14)
    assert _read("Expr", "14 " + word + " 2024", cfg) == [_ticks(10), None]


@pytest.mark.parametrize("restore", [copy.copy, copy.deepcopy, lambda cfg: pickle.loads(pickle.dumps(cfg))])
def test_edits_and_copy_keep_old_expression_values(restore):
    cfg = Configs(yearfirst=False, dayfirst=True)
    cfg.set_month({"harvest": 10})
    saved = restore(cfg)
    old = pl.col("text").pldt.strptime(FMT, unit="ns", cfg=cfg)
    assert cfg.add_month("harvest", 11)
    new = pl.col("text").pldt.strptime(FMT, unit="ns", cfg=cfg)
    frame = pl.DataFrame({"text": ["14 harvest 2024", None]})
    assert frame.select(old).to_series().cast(pl.Int64).to_list() == [_ticks(10), None]
    assert frame.select(new).to_series().cast(pl.Int64).to_list() == [_ticks(11), None]
    assert Pydt.strptime("14 harvest 2024", FMT, cfg=saved) == Pydt(2024, 10, 14)
    assert not saved.yearfirst and saved.dayfirst


def test_delete_empty_default_and_reset_have_distinct_roles():
    cfg = Configs(yearfirst=False, dayfirst=True)
    cfg.set_month({"har": 2, "harvest": 10})
    assert cfg.del_month("harvest")
    assert Pydt.strptime("14 har 2024", FMT, cfg=cfg) == Pydt(2024, 2, 14)
    with pytest.raises(ValueError):
        Pydt.strptime("14 harvest 2024", FMT, cfg=cfg)
    cfg.set_month({})
    with pytest.raises(ValueError):
        Pydt.strptime("14 May 2024", FMT, cfg=cfg)
    cfg.set_month(None)
    assert Pydt.strptime("14 May 2024", FMT, cfg=cfg) == Pydt(2024, 5, 14)
    cfg.set_month({"harvest": 10})
    cfg.reset_settings()
    assert Pydt.strptime("14 May 2024", FMT, cfg=cfg) == Pydt(2024, 5, 14)
    assert not cfg.yearfirst and cfg.dayfirst


def test_invalid_edit_and_repeated_init_preserve_published_rules():
    cfg = Configs()
    cfg.set_month({"harvest": 10})
    before = pickle.dumps(cfg)
    with pytest.raises(ConfigError):
        cfg.add_month("2bad", 4)
    cfg.__init__()
    assert pickle.dumps(cfg) == before
    assert Pydt.strptime("14 harvest 2024", FMT, cfg=cfg) == Pydt(2024, 10, 14)


@pytest.mark.parametrize("entry", ["Pydt", "Pddt", "Pldt", "Expr"])
@pytest.mark.parametrize("namespace", ["utc", "tzoffset", "ampm", "weekday"])
def test_each_formatted_name_namespace_keeps_its_own_value(entry, namespace):
    cfg = Configs()
    cfg.set_month({"harvest": 10})
    expected = datetime(2024, 10, 14)
    if namespace == "utc":
        cfg.add_utc("zuluword")
        text, fmt = "14 harvest 2024 zuluword", "%d %B %Y %Z"
        expected = expected.replace(tzinfo=timezone.utc)
    elif namespace == "tzoffset":
        cfg.add_tzoffset("xst", hours=1)
        text, fmt = "14 harvest 2024 xst", "%d %B %Y %Z"
        expected = expected.replace(tzinfo=timezone(timedelta(hours=1)))
    elif namespace == "ampm":
        cfg.add_ampm("darkness", 1)
        text, fmt = "14 harvest 2024 03 darkness", "%d %B %Y %I %p"
        expected = expected.replace(hour=15)
    else:
        cfg.add_weekday("workday", 0)
        text, fmt = "workday 14 harvest 2024", "%A %d %B %Y"
    actual = _read(entry, text, cfg, fmt)
    if entry == "Pydt":
        assert actual == expected
    else:
        origin = datetime(1970, 1, 1, tzinfo=timezone.utc if expected.tzinfo else None)
        delta = expected - origin
        tick = (delta.days * 86_400 + delta.seconds) * 1_000_000_000
        assert actual == [tick, -(1 << 63) if entry == "Pddt" else None]


@pytest.mark.parametrize("count", [10, 11])
@pytest.mark.parametrize("entry", ["Pydt", "Pddt", "Pldt", "Expr"])
def test_long_name_table_boundary_keeps_every_complete_prefix(entry, count):
    cfg = Configs()
    words = ["a" * 128 + chr(97 + i) for i in range(count)]
    cfg.set_month({word: 10 for word in words})
    actual = _read(entry, "14 " + words[-1] + " 2024", cfg)
    if entry == "Pydt":
        assert actual == Pydt(2024, 10, 14)
    else:
        assert actual == [_ticks(10), -(1 << 63) if entry == "Pddt" else None]


def _assert_native_formatted_batch(fmt, chunks, expected, **options):
    source = pl.concat([pl.Series("text", chunk, dtype=pl.String) for chunk in chunks],
                       rechunk=False)
    assert source.n_chunks() == len(chunks)
    frame = pl.DataFrame(source)
    dtype = pl.Datetime("ns", options.get("tz"))
    expr = pl.col("text").pldt.strptime(fmt, unit="ns", **options)
    query = frame.lazy().select(expr)
    assert query.collect_schema()["text"] == dtype
    for result in (Pldt.strptime(source, fmt, unit="ns", **options),
                   frame.select(expr)["text"], query.collect()["text"],
                   query.collect(engine="streaming")["text"]):
        assert result.name == "text"
        assert result.dtype == dtype
        assert result.to_physical().to_list() == expected


def test_formatted_ascii_distinct_rows_and_null_across_chunks():
    base = datetime(1969, 12, 31, 23, 52)
    values = [base + timedelta(seconds=i) for i in range(1024)]
    fmt = "%Y-%m-%dT%H:%M:%S"
    texts = [value.strftime(fmt) for value in values]
    expected = [(i - 480) * 1_000_000_000 for i in range(len(values))]
    _assert_native_formatted_batch(fmt, [texts[:512], [None, *texts[512:]]],
                                  [*expected[:512], None, *expected[512:]])
    for index in (0, 480, 1023):
        assert Pydt.strptime(texts[index], fmt) == values[index]


def test_formatted_adjacent_widths_unicode_digits_and_fraction():
    fmt = "%Y%m%dT%H%M%S.%f"
    ascii_text = "19700101T000000.123456789"
    unicode_text = "١٩٦٩١٢٣١T٢٣٥٩٥٩.٩٩٩٩٩٩٩٩٩"
    _assert_native_formatted_batch(fmt, [[ascii_text, None], [unicode_text]],
                                  [123_456_789, None, -1])
    native_format = _native._strptime_compile(fmt)
    assert _native._pydt_strptime(Pydt, unicode_text, native_format) == (
        datetime(1969, 12, 31, 23, 59, 59, 999999)
    )


@pytest.mark.parametrize("zone_text", ["+08:00", "eastword"])
def test_formatted_unicode_literal_and_timezones_keep_true_ns(zone_text):
    cfg = Configs()
    cfg.add_tzoffset("eastword", hours=8)
    directive = "%z" if zone_text.startswith("+") else "%Z"
    fmt = f"%Y年%m月%d日 %H:%M:%S.%f {directive}"
    text = f"1970年01月01日 08:00:00.000000007 {zone_text}"
    _assert_native_formatted_batch(fmt, [[text], [None, text]], [7, None, 7],
                                  tz="UTC", cfg=cfg)


def test_formatted_locale_words_use_the_expanded_format():
    import locale

    previous = locale.setlocale(locale.LC_TIME)
    try:
        locale.setlocale(locale.LC_TIME, "C")
        values = [datetime(1970, 1, 1), datetime(1970, 1, 2, 12)]
        texts = [value.strftime("%c") for value in values]
        _assert_native_formatted_batch("%c", [[texts[0]], [None, texts[1]]],
                                      [0, None, 129_600_000_000_000])
        assert Pydt.strptime(texts[1], "%c") == values[1]
    finally:
        locale.setlocale(locale.LC_TIME, previous)


def test_formatted_multichunk_first_bad_row_preserves_bounded_control_preview():
    fmt = "%Y-%m-%d"
    first = "2024\x00" + "A" * 180
    source = pl.concat([
        pl.Series("text", ["1970-01-01", None]),
        pl.Series("text", [first, "2024-02-30"]),
    ], rechunk=False)
    frame = pl.DataFrame(source)
    # The ordered DST policy retains all rows in one plugin input batch.
    expr = pl.col("text").pldt.strptime(fmt, unit="ns", tz="UTC", ambiguous="infer")
    query = frame.lazy().select(expr)
    assert query.collect_schema()["text"] == pl.Datetime("ns", "UTC")
    for error_type, execute in (
        (ParseError, lambda: Pldt.strptime(source, fmt, unit="ns")),
        (pl.exceptions.ComputeError, lambda: frame.select(expr)),
        (pl.exceptions.ComputeError, query.collect),
        (pl.exceptions.ComputeError, lambda: query.collect(engine="streaming")),
    ):
        with pytest.raises(error_type) as caught:
            execute()
        message = str(caught.value)
        assert type(caught.value) is error_type
        prefix = 'Pldt.strptime(): dtstr[2]=' if error_type is ParseError else 'Expr.pldt.strptime: batch item 2 (input '
        assert prefix + r'"2024\0AAAA' in message
        assert "row 2" not in message
        assert f"(length {len(first)})" in message
        assert "\x00" not in message and "2024-02-30" not in message
    assert frame["text"].to_list() == ["1970-01-01", None, first, "2024-02-30"]


@pytest.mark.parametrize("length", [256, 257])
@pytest.mark.parametrize("directive", ["%Y", "%c"])
def test_format_cache_admission_counts_native_code_points(length, directive):
    from rstimes._core import formatting

    class Label(str):
        def __len__(self):
            raise AssertionError("use the stored code points")

        def __hash__(self):
            raise AssertionError("cache only exact strings")

    prefix = "🌐" * (length - len(directive))
    fmt = Label(prefix + directive)
    first = formatting.prepare_format(fmt)
    before = [cache.cache_info() for cache in (formatting._compile, formatting._with_locale)]
    second = formatting.prepare_format(fmt)
    after = [cache.cache_info() for cache in (formatting._compile, formatting._with_locale)]
    assert (first is second) == (length == 256)
    assert after[0].hits - before[0].hits == int(length == 256)
    assert after[1].hits - before[1].hits == int(length == 256 and directive == "%c")
    if length > 256:
        assert before == after
    if directive == "%Y":
        assert Pydt.strptime(prefix + "2024", fmt) == datetime(2024, 1, 1)


def test_invalid_long_option_does_not_copy_stored_unicode():
    from rstimes_test_support.subproc import run_isolated_python

    run_isolated_python("-c", """
import tracemalloc
from rstimes import parse_to_epoch

class Unit(str):
    def __str__(self):
        raise AssertionError("avoid displaying user text")
    __repr__ = __str__

value = Unit("x" * 4_000_000)
parse_to_epoch(0, unit="us")
tracemalloc.start()
try:
    parse_to_epoch(0, unit=value)
except ValueError as error:
    assert type(error) is ValueError and "length 4000000" in str(error)
    assert len(str(error)) < 400
else:
    raise AssertionError("accepted invalid unit")
assert tracemalloc.get_traced_memory()[1] < 1_000_000
""", check=True)


def test_long_zone_and_config_errors_preserve_bounded_escaped_previews():
    from rstimes import parse_str

    region = "Asia/" + "a" * 500_000
    with pytest.raises(ParseError) as unknown:
        parse_str("2024-01-01 " + region, ignoretz=False)
    assert "length 500005" in str(unknown.value) and len(str(unknown.value)) < 500
    for prefix in ("a", "a\ud800"):
        key = prefix + "a" * 500_000 + " b"
        with pytest.raises(ConfigError) as invalid:
            Configs().add_month(key, 3)
        message = str(invalid.value)
        assert f"length {len(key)}" in message and len(message) < 500
        if "\ud800" in prefix:
            assert r"\ud800" in message


def test_formatted_year_overflow_survives_column_transport():
    values = ["2024-02-29", "999999999999999999-01-01"]
    for source in (values, pl.Series(values)):
        with pytest.raises(OverflowError, match=r"dtstr\[1\]"):
            Pldt.strptime(source, "%Y-%m-%d")


def _assert_bounded_errors(text, scalar, pandas, polars, expr, detail):
    frame = pl.DataFrame({"event": [text]})
    lazy = frame.lazy().select(expr)
    assert lazy.collect_schema()["event"] == pl.Datetime("us")
    for error_type, execute in (
        (ParseError, scalar), (ParseError, pandas), (ParseError, polars),
        (pl.exceptions.ComputeError, lambda: frame.select(expr)),
        (pl.exceptions.ComputeError, lazy.collect),
        (pl.exceptions.ComputeError, lambda: lazy.collect(engine="streaming")),
    ):
        with pytest.raises(error_type) as caught:
            execute()
        message = str(caught.value)
        assert detail in message and f"... (length {len(text)})" in message
        for hidden in ("SECRET", "Shanghai", "Paris", "\0"):
            assert hidden not in message and hidden not in str(getattr(caught.value, "__notes__", []))
        if "\0" in text:
            assert r"\0" in message or r"\x00" in message
        start = message.index("2024-02-29") - 1
        assert message[start] in ("'", '"')
        marker = f"... (length {len(text)})"
        end = message.index(marker, start) + len(marker)
        assert end - start <= 120


@pytest.mark.parametrize("char, consumed", [
    ("x", 0), ("x", 86), ("界", 86), ("😀", 86), ("\x01", 86), ("\0", 86), ("x", 90),
])
def test_unconverted_tail_uses_absolute_preview_position(char, consumed):
    text = "2024-02-29" + char * max(86, consumed) + "SECRET"
    fmt = "%Y-%m-%d" + char * consumed
    tail = len(text) - 10 - consumed
    _assert_bounded_errors(
        text, lambda: Pydt.strptime(text, fmt), lambda: Pddt.strptime([text], fmt),
        lambda: Pldt.strptime(pl.Series([text]), fmt),
        pl.col("event").pldt.strptime(fmt, unit="us"), f"... (length {tail})",
    )


@pytest.mark.parametrize("first, key", [
    (11, "Asia/" + "Z" * 80 + "SECRET"), (92, "Foo/SECRET"),
    (96, "SECRET/Test"), (101, "SECRET/Test"), (100, "Asia/Shanghai Europe/Paris"),
])
def test_region_details_respect_absolute_preview_position(first, key):
    cfg = Configs()
    cfg.add_tzone("Asia/Shanghai")
    cfg.add_tzone("Europe/Paris")
    text = "2024-02-29" + " " * (first - 10) + key
    detail = "conflicting time zones" if " " in key else f"... (length {len(key)})"
    _assert_bounded_errors(
        text, lambda: Pydt.parse(text, ignoretz=False, cfg=cfg, strict=True),
        lambda: Pddt.parse([text], cfg=cfg, strict=True),
        lambda: Pldt.parse(pl.Series([text]), cfg=cfg, strict=True),
        pl.col("event").pldt.parse(unit="us", cfg=cfg, strict=True), detail,
    )


@pytest.mark.parametrize("start", [11, 85, 86, 90, 96, 101])
@pytest.mark.parametrize("padding, delimiter", [(" ", " "), ("\u2003", " "), ("\u2003", "[")])
def test_unavailable_zone_detail_stays_inside_original_preview(start, padding, delimiter):
    from unittest.mock import patch
    import zoneinfo
    from rstimes import parse, parse_str, parse_to_epoch

    key = "Area/ABCDEZ"
    alternate = {86: "Area/ABCDEQ", 90: "Area/AFFFFQ"}.get(start, "Mock/FFFFFQ")
    prefix = "2024-01-01".ljust(start - 1, padding) + delimiter
    suffix = "]" if delimiter == "[" else ""
    text = prefix + key + suffix
    state = list(Configs().__reduce__()[2])
    state[5] = {key, alternate}
    cfg = Configs()
    with patch.object(zoneinfo, "ZoneInfo", side_effect=zoneinfo.ZoneInfoNotFoundError):
        with pytest.warns(RuntimeWarning, match="unavailable"):
            cfg.__setstate__(tuple(state))

    def failure(call, value):
        with pytest.raises(ParseError) as caught:
            call(value)
        error = caught.value
        return str(error), error.args, getattr(error, "__notes__", [])

    for call in (
        lambda value: parse_str(value, cfg=cfg, ignoretz=False),
        lambda value: parse(value, cfg=cfg, ignoretz=False),
        lambda value: Pydt.parse(value, cfg=cfg, ignoretz=False),
        lambda value: parse_to_epoch(value, "ns", cfg=cfg),
    ):
        actual = failure(call, text)
        message = actual[0]
        assert "unavailable" in message and "restore" in message and "register" in message
        if start + len(key) <= 96:
            # The detail must identify the region even if it also appears in the preview.
            assert key in message.rsplit(":", 1)[-1]
        else:
            other = prefix + alternate + suffix
            assert len(text) == len(other) and text[:96] == other[:96]
            assert actual == failure(call, other)
            assert "Z" not in repr(actual) and "Q" not in repr(actual)
            assert f"(length {len(text)})" in message
