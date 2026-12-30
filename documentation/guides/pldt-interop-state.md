# Export, interop, and state for Pldt

`Pldt` reads native Polars, NumPy, and pandas timestamp columns directly (convert PyArrow `Array` or `ChunkedArray` inputs with `pl.from_arrow(...)` before constructing `Pldt`—passing a PyArrow array directly raises `TypeError`), exports to numbers, formatted strings, Python objects, NumPy, pandas, or Arrow, and supports shallow/deep copying and pickling with full validity preservation.

---

## Read NumPy, Polars, and pandas inputs

When constructing `Pldt` from a NumPy `datetime64` array without an explicit `unit`, units coarser than milliseconds (such as `"s"`) decode to `"ms"`, while `"ms"`, `"us"`, and `"ns"` are preserved along with any step multiplier:

(pldt-read-numpy-seconds)=
```python
import numpy as np
from rstimes import Pldt

source = np.array([1, -1, "NaT"], dtype="datetime64[s]")
events = Pldt(source, name="event")
print(events.to_physical().to_list())
```

**Output**

```text
[1000, -1000, None]
```

Passing an existing Polars `Datetime` `Series` with `copy=False` creates an independent `Pldt` handle while sharing immutable buffers safely (`copy=True` allocates a fresh buffer):

(pldt-capture-date-column)=
```python
import polars as pl
from rstimes import Pldt

source = pl.Series("event", [1, None], dtype=pl.Datetime("ns", "UTC"))
events = Pldt(source, copy=False)
source.append(pl.Series("event", [2], dtype=source.dtype))
print(events.to_physical().to_list())
```

**Output**

```text
[1, None]
```

`Pldt` implements NumPy's `__array_ufunc__` protocol for approved temporal `np.add` and `np.subtract` calls:

(reader-pldt-numpy-temporal-arithmetic)=
```python
import numpy as np
from rstimes import Pldt

events = Pldt([1], unit='ns')
result = events.__array_ufunc__(np.add, '__call__', events, np.timedelta64(2, 'ns'))
print(result.to_physical().to_list())
```

**Output**

```text
[3]
```

(pldt-pandas-source-role)=
When pandas is installed, `Pldt` reads `pandas.Series`, `DatetimeIndex`, and `DatetimeArray` inputs with their unit, timezone, and validity. Passing `tz` to `Pldt(...)` converts aware source instants to that target zone (whereas `fromdatetime(..., tz=...)` reinterprets source wall clocks in that zone, and `fromdate(...)` takes local midnight):

(pldt-read-index-utc-instants)=
```python
import pandas as pd
from rstimes import Pldt

source = pd.Series(pd.DatetimeIndex(["1970-01-01 08:00", None], tz="Asia/Shanghai"))
events = Pldt(source, unit="us", tz="UTC")
print(events.isoformat().to_list())
```

**Output**

```text
['1970-01-01T00:00:00+00:00', None]
```

---

## Export to numbers, ISO text, Python objects, and tables

### Numeric coordinates and POSIX timestamps

`tomicroseconds()` floors toward the earlier microsecond and returns nullable `Int64` (overflowing signed 64-bit ticks raises `OverflowError`); `toseconds()` returns `Float64`. Both default to local wall-clock coordinates (`utc=True` exports UTC instants for aware columns). `timestamp()` returns float POSIX seconds (interpreting naive columns in the system-local timezone—localize first with an explicit `ambiguous`/`nonexistent` rule if local clocks hit a DST transition, or `timestamp()` raises `ValueError`).

(pldt-export-utc-coordinate)=
```python
from rstimes import Pldt

events = Pldt(["1970-01-01T08:00:00.123456789", None], tz="Asia/Shanghai")
print(events.tomicroseconds().to_list())
print(events.tomicroseconds(utc=True).to_list())
```

**Output**

```text
[28800123456, None]
[123456, None]
```

(pldt-series-toseconds)=
```python
import polars as pl
import rstimes.pldt
source = pl.Series('event', [0, None], dtype=pl.Datetime('us', 'Asia/Shanghai'))
dates = source.pldt.toseconds()
print(dates.to_list())
```

**Output**

```text
[28800.0, None]
```

(pldt-series-tomicroseconds)=
```python
import polars as pl
import rstimes.pldt
source = pl.Series('event', [-1500, None], dtype=pl.Datetime('ns'))
dates = source.pldt.tomicroseconds()
print(dates.to_list())
```

**Output**

```text
[-2, None]
```

(pldt-series-timestamp)=
```python
import polars as pl
import rstimes.pldt
source = pl.Series('event', [0, None], dtype=pl.Datetime('us', 'Asia/Shanghai'))
dates = source.pldt.timestamp()
print(dates.to_list())
```

**Output**

```text
[0.0, None]
```

### Format strings and ISO calendar Structs

`isoformat(timespec=...)` selects output width: the default omits fractional seconds for whole seconds, prints 6 digits for nonzero whole microseconds, and prints 9 digits when a nanosecond tail is nonzero (for example, `[0, 1000, 123456789]` ns format with 0, 6, and 9 fractional digits). `strftime("%f")` prints 6 fractional digits for `"ms"`/`"us"` and 9 for `"ns"`; explicit `%.0f` through `%.9f` pick an exact width. Bare `%Y` and `%G` zero-pad to at least four digits on every platform across both native numeric paths and eager system-fallback paths (for example, on year `1`, `"%Y"` formats `"0001"` and the year portion of `"%A %Y"` also formats `"0001"`, giving `"Monday 0001"`, within years `1..9999` for system-fallback directives). `isoformat()`, `ctime()`, and native `strftime()` zero-pad negative years to four digits (`"-0001"`, and `0000-01-01` formats `%G` as `"-0001"`).

**Unpaired surrogates in `strftime` format strings**:
- On eager `Pldt.strftime(...)` and `Series.pldt.strftime(...)`, a format string containing an unpaired surrogate such as `"\ud800"` raises `UnicodeEncodeError` directly (`__cause__ is None`) when formatting at least one non-null element; empty (`[]`) and all-null (`[None]`) columns return `[]` or `[None]` without error.
- On `Expr.pldt.strftime(...)`, the same format string raises `ValueError` (`__cause__ is None`) immediately at expression creation regardless of row contents.
- Always pass a valid UTF-8 format string to avoid encoding errors across both eager and lazy paths.

(pldt-format-exact-fraction)=
```python
from rstimes import Pldt

events = Pldt([123456789, None], unit="ns")
print(events.strftime("%H:%M:%S%.9f").to_list())
```

**Output**

```text
['00:00:00.123456789', None]
```

(pldt-series-strftime)=
```python
import polars as pl
import rstimes.pldt
source = pl.Series('event', [123_456_789, None], dtype=pl.Datetime('ns'))
dates = source.pldt.strftime('%f|%.3f|%.0f')
print(dates.to_list())
```

**Output**

```text
['123456789|.123|', None]
```

On a native Polars `Series`, `.pldt.isocalendar()` returns a named `Struct` Series where the `year` field uses `Int64` and can be negative, and the `week` and `day` fields use `UInt32`. A missing date produces an outer `null` Struct; dates outside a named timezone's supported range raise `OverflowError`.

(pldt-series-isocalendar)=
```python
import polars as pl
import rstimes.pldt

source = pl.Series("event", ["2021-01-01", None]).str.to_datetime(time_unit="us")
dates = source.pldt.isocalendar()
print(dates.to_list())
```

**Output**

```text
[{'year': 2020, 'week': 53, 'day': 5}, None]
```

### Python objects, native Polars `Date`/`Time`, and field tables

`datetime()` returns a NumPy `object` array (`ndarray`) of `Pydt` instances (microsecond precision, years `1..9999`) and `None` for `null`s; `timetz` returns a NumPy `object` array (`ndarray`) of Python `time` objects. Exporting years outside `1..9999` through `datetime()` raises `OverflowError`—keep the wide `Pldt` column and read `.year`, `.isoformat()`, or `.isocalendar()` instead.

For native Polars temporal outputs with full 9-digit fractional precision or wider year ranges, each property enforces its own target boundary (and aware columns with a named regional timezone also require dates within that zone's supported range):

- **`.date`** (`pl.Date`, signed 32-bit day count): raises `OverflowError` if a local calendar date exceeds signed 32-bit day capacity (for example, `Pldt([-(2**63)], unit="ms").date`).
- **`.time`** (`pl.Time`, intraday nanoseconds `0..86_399_999_999_999`): preserves all 9 fractional digits across the full column range (including `Pldt([-(2**63)], unit="ms").time` and `Pldt([2**63 - 1], unit="ns", tz="Asia/Tokyo").time`).
- **`.values_naive`** (naive `pl.Datetime` in the column's current `unit`): expresses local wall-clock ticks in that `unit`, raising `OverflowError` if shifting an aware timestamp by its local UTC offset overflows signed 64-bit ticks (for example, `Pldt([2**63 - 1], unit="ns", tz="Asia/Tokyo").values_naive`, while naive `Pldt([-(2**63)], unit="ms").values_naive` preserves the minimum tick).

(pldt-export-python-datetime)=
```python
from rstimes import Pldt

events = Pldt([123456789, None], unit="ns", tz="UTC")
objects = events.datetime()
print([value.microsecond if value is not None else None for value in objects])
```

**Output**

```text
[123456, None]
```

(pldt-series-datetime)=
```python
import polars as pl
import rstimes.pldt
source = pl.Series('event', [1234, None], dtype=pl.Datetime('ns'))
dates = source.pldt.datetime()
print(type(dates[0]).__name__, dates[0].isoformat(), dates[1])
```

**Output**

```text
Pydt 1970-01-01T00:00:00.000001 None
```

(pldt-export-time-table)=
`timedf()` and `utctimedf()` return nine-column Polars DataFrames (`tm_year`, `tm_mon`, `tm_mday`, `tm_hour`, `tm_min`, `tm_sec` as a whole second, `tm_wday`, `tm_yday`, `tm_isdst`), with all nine cells `null` at missing rows. For lazy query equivalents returning a `Struct`, see [expression timezones and output](expressions-timezones-output.md).

---

## Export to NumPy, pandas, and Arrow without silent `NaT` collisions

Because Polars stores `null` separately from physical ticks, `-(2**63)` is a valid timestamp in `Pldt`, whereas NumPy and NumPy-backed pandas reserve `-(2**63)` as `NaT`.

- **`to_numpy()`**: raises `OverflowError` if a valid `-(2**63)` tick is present, unless you opt in with `allow_nat_collision=True` (which merges that valid tick with `NaT`). Passing `allow_copy=False` raises `RuntimeError` when zero-copy export is not possible (for example, when nulls must be materialized as `NaT`). Aware columns export as UTC ticks because NumPy `datetime64` has no timezone metadata.
- **`to_pandas()`**: rejects valid `-(2**63)` under NumPy-backed dtypes unless `allow_nat_collision=True`. Pass `use_pyarrow_extension_array=True` (requires pandas and PyArrow) to preserve both `-(2**63)` and independent `null` validity.

(pldt-numpy-explicit-nat-collision)=
```python
import numpy as np
from rstimes import Pldt

events = Pldt([-(2**63), None], unit="ns")
exported = events.to_numpy(allow_nat_collision=True)
print(np.isnat(exported).tolist())
```

**Output**

```text
[True, True]
```

(pldt-arrow-valid-endpoint-roundtrip)=
```python
from rstimes import Pldt

events = Pldt([-(2**63), None], unit="ns", tz="UTC", name="event")
backed = events.to_pandas(use_pyarrow_extension_array=True)
restored = Pldt(backed)
print(restored.to_physical().to_list())
print(restored.is_null().to_list())
```

**Output**

```text
[-9223372036854775808, None]
[False, True]
```

To ingest an Arrow `Array` or `ChunkedArray`, call `pl.from_arrow(...)` first and pass the resulting Polars `Series` to `Pldt(...)`.

Eager `Pldt` and `Series.pldt` paths preserve column names containing embedded NUL bytes (`"\x00"`) on single-column results across queries, timezones, period operations, formatting/output, copies, factory inputs, and Arrow-backed `to_pandas(use_pyarrow_extension_array=True)` exports (multi-field outputs such as `isocalendar()` and `timedf()` keep their field-name contracts).

---

## Copy, subclass, and pickle `Pldt`

A default shallow `copy()` creates an independent `Pldt` (or subclass) handle while keeping references to subclass attributes. Use `copy(deep=True)` or `copy.deepcopy(...)` to deep-copy subclass attributes with a shared memo.

(pldt-copy-business-column)=
```python
from rstimes import Pldt

class EventDates(Pldt):
    pass

events = EventDates([5, None], unit="ns", name="event")
events.labels = ["audit"]
copied = events.copy()
print(type(copied).__name__, copied.to_physical().to_list())
print(copied.labels is events.labels)
```

**Output**

```text
EventDates [5, None]
True
```

In `rsTimes 2.0.0`, standard `pickle` preserves `unit`, timezone, name, valid `-(2**63)` ticks, independent `null` validity, and subclass metadata (load only trusted pickle data):

(pldt-pickle-min-tick)=
```python
import pickle
from rstimes import Pldt

events = Pldt([-(2**63), None], unit="ns", tz="UTC", name="event")
restored = pickle.loads(pickle.dumps(events))
print(restored.name, restored.to_physical().to_list())
```

**Output**

```text
event [-9223372036854775808, None]
```

:::{note}
`rsTimes 2.0.0` cannot unpickle `Pldt` files saved with `1.1.1`. See the [migration guide](../compatibility/migration.md) to export legacy pickles via Arrow/Parquet in `1.1.1` and re-pickle in `2.0.0`.
:::

Eager date transformations that produce a new subclass instance call the subclass constructor on the whole column; ordinary `Series.pldt` calls return `Pldt`, while `Expr.pldt` calls return Polars `Expr` objects (see [Polars expressions](expressions.md)).
