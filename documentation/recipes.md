# End-to-end date workflows

These recipes combine parsing, calendar shifts, fixed storage units, and cross-container interchange into complete workflows. Use them to see how `rsTimes 2.0.0` moves data between text feeds, Python scalars, pandas, Polars, and Apache Arrow without losing precision or mixing container semantics.

---

## Calculate renewal dates from a Polars text feed

When raw event timestamps arrive as text in a Polars DataFrame, parse them into UTC nanosecond datetimes in one stage and apply calendar arithmetic in the next stage after the parsed column exists.

(renewal-calculate-from-text-feed)=
```python
import polars as pl
import rstimes.pldt

frame = pl.DataFrame({"raw": [
    "2024-01-31T12:00:00.000000123Z",
    None,
    "2024-02-29T12:00:00.000000789Z",
]})
parsed = pl.col("raw").pldt.parse(unit="ns", tz="UTC").alias("event")
renewal = pl.col("event").pldt.add(months=1).alias("renewal")
dates = frame.lazy().with_columns(parsed).select("event", renewal).collect()
print(dates["renewal"].to_physical().to_list())
```

**Output**

```text
[1709208000000000123, None, 1711713600000000789]
```

January 31 clamps to February 29 in leap year 2024, February 29 moves to March 29, the `123 ns` and `789 ns` sub-microsecond tails stay intact, and the `None` row stays `null` at its original position.

Calling `collect()` executes the deferred expression plan. Static options, `strptime` formats, `Configs` snapshots, and oversized static integers (such as `fsp(2**100)`) are validated immediately when you build the expression (raising ordinary Python `TypeError`, `ValueError`, or `OverflowError`), whereas schema-planning and row-evaluation failures raise `polars.exceptions.ComputeError` prefixed `Expr.pldt.<method>:` during `collect_schema()`, `select()`, or `collect()`. See [Polars expressions](guides/expressions.md) for planning, execution, and recovery details.

---

## Add a calendar month across containers

A calendar month follows month lengths rather than a fixed 30-day span. Because month-end clamping happens on each addition, moving forward one month from January 31 reaches February 29, and subtracting one month from February 29 lands on January 29 rather than January 31.

### Scalar `Pydt`

(calendar-recipe-month-to-leap-day)=
```python
from rstimes import Delta, Pydt

start = Pydt(2024, 1, 31, 12)
renewal = start + Delta(months=1)
print(renewal.isoformat())
```

**Output**

```text
2024-02-29T12:00:00
```

### Columnar `Pddt` and `Pldt`

Apply the same `Delta` to a pandas `Pddt` index and a Polars `Pldt` Series to get identical calendar dates, nanosecond tails, and column names while keeping each host's missing-value representation:

(calendar-recipe-match-column-results)=
```python
from rstimes import Delta, Pddt, Pldt

month = Delta(months=1)
values = ["2024-01-31T12:00:00.000000123", None]
index = Pddt(values, unit="ns", name="event") + month
column = Pldt(values, unit="ns", name="event") + month
print(index.isoformat().dropna().tolist())
print(column.isoformat().to_list())
```

**Output**

```text
['2024-02-29T12:00:00.000000123']
['2024-02-29T12:00:00.000000123', None]
```

`Pddt` keeps pandas `NaT` (dropped from display above by `.dropna()`) while `Pldt` keeps Polars `null`. Both retain `"ns"` storage precision; `Pydt` stores microseconds and rounds finer `Delta` changes once to the nearest microsecond (ties to even).

When your timestamps carry a regional DST timezone:

- On **`Pddt` and `Pldt`**, `+ Delta(...)` shifts **local wall-clock fields** across DST transitions, while `+ datetime.timedelta(...)` shifts **elapsed UTC instant time**.
- On **scalar `Pydt`** (matching Python `datetime`), both `+ Delta(...)` and `+ datetime.timedelta(...)` move local wall-clock fields; convert to UTC first when you need elapsed instant arithmetic.

See [Shift dates and clocks with Delta](guides/delta.md) and [Core concepts](getting-started/concepts.md) for unit, rounding, and timezone rules.

---

## Exchange exact timestamps through Arrow

Polars `Pldt` tracks missing values in a separate validity bitmap, so the minimum signed 64-bit tick (`-(2**63)`) is a valid timestamp distinct from `null`. Export through Apache Arrow (requires PyArrow) whenever you need to preserve both the full 64-bit timestamp range and nulls without collision.

(exchange-roundtrip-full-date-tick)=
```python
import polars as pl
from rstimes import Pldt

source = Pldt([-(2**63), None, 123], unit="ns", tz="UTC", name="event")
arrow = source.to_arrow()
restored = Pldt(pl.from_arrow(arrow), name=source.name)
print(restored.to_physical().to_list())
print(restored.is_null().to_list())
```

**Output**

```text
[-9223372036854775808, None, 123]
[False, True, False]
```

The Arrow timestamp array carries the `"ns"` unit and `"UTC"` timezone automatically; pass `name=source.name` when rebuilding `Pldt` from a standalone Arrow array. When constructing bare-tick columns directly (as in `Pldt([-(2**63), None, 123], ...)` or `Pddt([...])`), pass integers for raw ticks (`float("nan")` is preserved as missing `null`/`NaT`, while non-`NaN` floats such as `1.0` raise `TypeError`; use `fromseconds(...)` for floating-point seconds).

### Handling the NumPy `NaT` collision

NumPy reserves `-(2**63)` as its `NaT` sentinel, so `Pldt.to_numpy()` raises `OverflowError` if a column contains that valid minimum tick. Pass `allow_nat_collision=True` only when the destination should intentionally treat that timestamp as missing (`NaT`), turning both the valid minimum tick and existing `null` entries into `NaT`. See [Work with Polars columns](guides/pldt.md) and [Troubleshooting](troubleshooting.md) for other export and precision paths.
