"""D01/D02 native worker boundary via the official SDK, before W13 public wiring."""
from pathlib import Path
from datetime import datetime
import gc

import polars as pl
from polars.plugins import register_plugin_function
import pytest

from rstimes import Configs
import rstimes._native as native

pytestmark = pytest.mark.polars


def expression(source=None, *, unit="us", **options):
    context = native._pldt_prepare_text(**options)
    return register_plugin_function(
        plugin_path=Path(native.__file__), function_name="pldt_parse",
        args=[pl.col("text") if source is None else source],
        kwargs={"version": 1, "unit": unit, "prepared": context.plugin_kwargs()},
        is_elementwise=True,
    )


def epoch_ns(value):
    elapsed = value - datetime(1970, 1, 1)
    return (elapsed.days * 86400 + elapsed.seconds) * 10**9 + elapsed.microseconds * 1000


@pytest.mark.parametrize("engine", ["auto", "streaming"])
def test_worker_reads_utf8_multi_chunk_slices_and_full_fraction(engine, monkeypatch):
    calls = []
    def forbidden(*args, **kwargs):
        calls.append("Python parse")
        raise AssertionError("native workers must not call Python parser functions")
    for name in ("parse", "parse_str", "parse_to_epoch"):
        monkeypatch.setattr(native, name, forbidden)
    data = pl.concat([
        pl.Series("text", ["unused", "14 février 2024", "2024-01-02 12:34:56.123456789"]),
        pl.Series("text", [None, "NaT", "2024年5月7日", "unused"]),
    ], rechunk=False).slice(1, 5)
    out = pl.DataFrame(data).lazy().select(expression(unit="ns")).collect(engine=engine)["text"]
    assert out.dtype == pl.Datetime("ns")
    assert out.cast(pl.Int64).to_list() == [
        epoch_ns(datetime(2024, 2, 14)), epoch_ns(datetime(2024, 1, 2, 12, 34, 56, 123456)) + 789,
        None, None, epoch_ns(datetime(2024, 5, 7)),
    ]
    assert calls == []


def test_worker_configuration_snapshot_and_default_callbacks_are_not_replayed():
    cfg = Configs()
    calls = []
    class Reference(str):
        def __str__(self):
            calls.append("default")
            cfg.set_month({"jan": 2})
            return "14 Jan 2024"
    old = expression(default=Reference("14 Jan 2024"), cfg=cfg)
    new = expression(default="14 Jan 2024", cfg=cfg)
    cfg.set_month({"jan": 8})
    del cfg
    gc.collect()
    lf = pl.LazyFrame({"text": ["12:30", None]})
    for _ in range(2):
        a = lf.select(old).collect()["text"]
        b = lf.select(new).collect()["text"]
        assert a.to_list() == [datetime(2024, 1, 14, 12, 30), None]
        assert b.to_list() == [datetime(2024, 1, 14, 12, 30), None]
    assert calls == []


def test_worker_explicit_config_changes_ordinary_grammar_and_missing_is_exact():
    cfg = Configs()
    cfg.add_month("收获月", 10)
    expr = expression(cfg=cfg)
    out = pl.DataFrame({"text": ["14 收获月 2024", "", "NAN", None]}).select(expr)["text"]
    assert out.to_list() == [datetime(2024, 10, 14), None, None, None]
    with pytest.raises(pl.exceptions.ComputeError, match="batch item 0.*NaT"):
        pl.DataFrame({"text": [" NaT "]}).select(expr)


@pytest.mark.parametrize("isoformat", [True, False])
def test_worker_zero_year_and_option_precedence_are_shared(isoformat):
    out = pl.DataFrame({"text": ["0000-01-01"]}).select(expression(isoformat=isoformat))["text"]
    assert out.cast(pl.Int64).to_list() == [-62167219200000000]


def test_worker_strict_errors_and_explicit_unit_precision_are_not_coerced():
    frame = pl.DataFrame({"text": ["2024-02-30"]})
    assert frame.select(expression())["text"].to_list() == [datetime(2024, 2, 29)]
    with pytest.raises(pl.exceptions.ComputeError, match="day.*30"):
        frame.select(expression(strict=True))
    with pytest.raises(pl.exceptions.ComputeError, match="precision"):
        pl.DataFrame({"text": ["2024-01-02 12:34:56.123456789"]}).select(expression(unit="us"))
    with pytest.raises(pl.exceptions.ComputeError, match="explicit output tz"):
        pl.DataFrame({"text": ["2024-01-02T12:34Z"]}).select(expression())
    with pytest.raises(pl.exceptions.ComputeError, match="not registered"):
        pl.DataFrame({"text": ["2024-01-02 Asia/Shanghai"]}).select(expression())


def test_worker_empty_typed_string_schema_and_expression_default_validation():
    expr = expression(unit="ns")
    lf = pl.DataFrame({"text": pl.Series([], dtype=pl.String)}).lazy().select(expr)
    assert lf.collect_schema()["text"] == pl.Datetime("ns")
    assert lf.collect()["text"].is_empty()
    with pytest.raises(ValueError):
        expression(default="May 7")


@pytest.mark.parametrize(
    ("frame", "ambiguous", "diagnostic"),
    [
        ({"text": [123]}, "raise", ("source", "dtype")),
        ({"text": ["2024-01-02"], "mask": [1]}, pl.col("mask"), ("ambiguous", "boolean")),
    ],
    ids=["unsupported-source-dtype", "non-boolean-mask"],
)
def test_strptime_schema_errors_report_the_formatted_entry(frame, ambiguous, diagnostic):
    expr = pl.col("text").pldt.strptime("%Y-%m-%d", ambiguous=ambiguous)
    query = pl.LazyFrame(frame).select(expr)
    with pytest.raises(pl.exceptions.ComputeError) as caught:
        query.collect_schema()
    assert type(caught.value) is pl.exceptions.ComputeError
    message = str(caught.value).splitlines()[0]
    _, entry, detail = message.partition("Expr.pldt.strptime:")
    assert entry and all(field in detail.lower() for field in diagnostic)


@pytest.mark.parametrize("values", [[], [None, None], ["2024\ufffd0102"]])
def test_strptime_surrogate_literal_survives_schema_and_never_matches_replacement(values):
    fmt = "%Y\udcff%m%d"
    payload = native._pldt_prepare_format(native._strptime_compile(fmt)).plugin_kwargs()["format"]
    assert payload.count((0xdcff).to_bytes(4, "little")) == 2
    frame = pl.DataFrame({"text": pl.Series(values, dtype=pl.String)})
    expr = pl.col("text").pldt.strptime(fmt, unit="us")
    query = frame.lazy().select(expr)
    assert query.collect_schema() == pl.Schema({"text": pl.Datetime("us")})
    for run in (lambda: frame.select(expr), query.collect, lambda: query.collect(engine="streaming")):
        if any(values):
            with pytest.raises(pl.exceptions.ComputeError, match="Expr.pldt.strptime: batch item 0.*2024�0102"):
                run()
        else:
            out = run()
            assert out.schema == query.collect_schema()
            assert out["text"].to_list() == values


def test_strptime_plugin_rejects_corrupt_programs_then_recovers():
    compiled = native._strptime_compile("%Y%m%d")
    kwargs = {"version": 1, "unit": "us", **native._pldt_prepare_format(compiled).plugin_kwargs()}
    frame = pl.DataFrame({"text": ["20240102", None, "20240229"]})

    def plugin(**changes):
        return register_plugin_function(
            plugin_path=Path(native.__file__), function_name="pldt_parse",
            args=[pl.col("text")], kwargs={**kwargs, **changes}, is_elementwise=True,
        )

    payload = kwargs["format"]
    for changes in (
        {"version": 2},
        {"format": b"BAD!" + payload[4:]},
        {"format": payload[:4] + b"\x02" + payload[5:]},
        {"format": payload[:-8] + (1).to_bytes(4, "little") + payload[-4:]},
        {"format": payload[:6] + b"\xff" * 4 + payload[10:]},
    ):
        expr = plugin(**changes)
        query = frame.lazy().select(expr)
        for run in (query.collect_schema, lambda: frame.select(expr), query.collect,
                    lambda: query.collect(engine="streaming")):
            with pytest.raises(pl.exceptions.ComputeError, match="version|invalid prepared format"):
                run()

    for expr in (plugin(), pl.col("text").pldt.strptime("%Y%m%d", unit="us")):
        query = frame.lazy().select(expr)
        assert query.collect_schema() == pl.Schema({"text": pl.Datetime("us")})
        for out in (frame.select(expr), query.collect(), query.collect(engine="streaming")):
            assert out.schema == query.collect_schema()
            assert out["text"].to_list() == [datetime(2024, 1, 2), None, datetime(2024, 2, 29)]


@pytest.mark.parametrize("values, expected", [
    ([], []),
    ([None, None], [None, None]),
    (["Jan 2024"], [datetime(2024, 1, 1)]),
    (["Feb 2024"], [datetime(2024, 2, 1)]),
    (["İ 2024", "i\u0307 2024"], [datetime(2024, 3, 1), datetime(2024, 4, 1)]),
])
def test_strptime_locale_width_validated_before_reading_rows(values, expected):
    words = {"b": [("Jan", 1), ("Feb", 2), ("İ", 3), ("i\u0307", 4)], "p": []}
    compiled = native._strptime_compile("%x", {"x": "%b %Y"}, words)
    kwargs = native._pldt_prepare_format(compiled).plugin_kwargs()
    payload = kwargs["format"]
    marker = (3).to_bytes(4, "little") + "jan".encode("utf-32-le")
    assert payload.count(marker) == 1
    offset = payload.index(marker) + len(marker)
    assert payload[offset:offset + 4] == (3).to_bytes(4, "little")
    frame = pl.DataFrame({"text": pl.Series(values, dtype=pl.String)})

    def plugin(program):
        return register_plugin_function(
            plugin_path=Path(native.__file__), function_name="pldt_parse",
            args=[pl.col("text")], is_elementwise=True,
            kwargs={"version": 1, "unit": "us", **kwargs, "format": program},
        )

    for width in (0, 1, 2, 4):
        expr = plugin(payload[:offset] + width.to_bytes(4, "little") + payload[offset + 4:])
        query = frame.lazy().select(expr)
        for run in (query.collect_schema, lambda: frame.select(expr), query.collect,
                    lambda: query.collect(engine="streaming")):
            with pytest.raises(pl.exceptions.ComputeError, match="invalid prepared format"):
                run()

    expr = plugin(payload)
    query = frame.lazy().select(expr)
    assert query.collect_schema() == pl.Schema({"text": pl.Datetime("us")})
    for out in (frame.select(expr), query.collect(), query.collect(engine="streaming")):
        assert out.schema == query.collect_schema()
        assert out["text"].to_list() == expected
