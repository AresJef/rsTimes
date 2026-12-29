# Polars host differences on `Pldt`

`Pldt` subclasses `polars.Series` with `Datetime` storage (`"ms"`, `"us"`, or `"ns"`), one optional timezone, and Polars' independent `null` validity bitmap. This page explains how `Pldt` interacts with inherited `polars.Series` methods, the native `.dt` and `.ext` accessors, NumPy array export, SQL, Arrow, and optional tensor/plotting exports. For the complete searchable list of all 326 member-index entries (325 inherited Polars members plus 1 library-owned redirect for `Pldt.pldt`; 281 entries link directly to upstream Polars documentation and 45 dunder/accessor entries carry local descriptions), see the [Polars member index](host-polars-index.rst).

## Library-owned `.pldt` and overrides vs inherited Polars methods

- **`Pldt.pldt`** is library-owned and provides `rsTimes`' registered Series date namespace (see [date namespaces](namespaces.md) and {ref}`using .pldt on Pldt <ref-pldt-native-registered-accessor>`).
- **`.dt`** remains Polars' native temporal namespace with Polars' own defaults and return types.
- **In-unit arithmetic and timezones**: `Pldt + Delta` shifts local wall-clock fields across DST transitions while `Pldt + datetime.timedelta` shifts elapsed UTC instants. `tz_localize(None)` legally drops timezone metadata from an aware `Pldt` while keeping local wall clocks; attaching a non-`None` zone to an aware `Pldt` or calling `tz_convert(...)` on a naive `Pldt` raises `ValueError`.
- **NumPy array protocol (`Pldt.__array__(dtype=None, copy=None)`)**: follows the strict Python `bool | None` contract for `copy` (passing a NumPy boolean scalar raises `TypeError`), raises `RuntimeError` when `copy=False` cannot avoid a copy, and raises `OverflowError` if a valid minimum 64-bit tick (`-(2**63)`) would collide with NumPy's `NaT` sentinel (use `to_numpy(allow_nat_collision=True)` or `to_arrow()` instead).
- **Inherited `Series` methods** (`gather`, `fill_null`, `rolling_min`, `arg_min`, `to_frame`, `to_arrow`, `sql`, etc.) execute directly through Polars and return ordinary Polars `Series`, `DataFrame`, scalar, or Arrow objects unless `rsTimes` overrides the method (such as checked `to_numpy()` / `to_pandas()`, `copy()`, and calendar operations).
- **Dtype-specific accessors** (`.arr`, `.bin`, `.cat`, `.list`, `.str`, `.struct`) remain visible on `Pldt` because it is a `Series`, but calling dtype-mismatched methods raises Polars' standard dtype errors without converting the column.
- **`.ext`** supports Polars' `Extension` wrapper (`storage()` / `to(dtype)`), preserving exact nanoseconds and independent `null` validity when round-tripped back into `Pldt`.

## Container, selection, and in-place mutation

(ref-pldt-native-gather)=
```python
from rstimes import Pldt

events = Pldt([5, None, 9], unit="ns", tz="UTC", name="event")
picked = events.gather([2, 1, 0])
print(picked.to_physical().to_list())
```

**Output**

```text
[9, None, 5]
```

Clone before calling in-place mutators such as `scatter(...)` so the original column stays unchanged:

(pldt-scatter-clone)=
```python
import polars as pl
from rstimes import Pldt

original = Pldt([1, None, 3], unit="us", tz="UTC", name="event")
edited = original.clone()
replacement = pl.Series([9], dtype=pl.Datetime("us", "UTC"))
result = edited.scatter([0], replacement)
print(edited.to_physical().to_list())
print(original.to_physical().to_list())
```

**Output**

```text
[9, None, 3]
[1, None, 3]
```

## Transformations, aggregations, windows, and comparisons

(ref-pldt-native-fill)=
```python
from rstimes import Pldt

events = Pldt([5, None, 9], unit="ns", tz="UTC", name="event")
filled = events.fill_null(strategy="forward")
print(filled.to_physical().to_list())
```

**Output**

```text
[5, 5, 9]
```

(ref-pldt-native-argmin)=
```python
from rstimes import Pldt

events = Pldt([9, None, 5], unit="ns", tz="UTC")
print(events.arg_min())
```

**Output**

```text
2
```

(ref-pldt-native-rolling-min)=
```python
from rstimes import Pldt

events = Pldt([0, 2_000_000_000, 4_000_000_000], unit="ns", tz="UTC", name="event")
rolling = events.rolling_min(window_size=2)
print(rolling.to_physical().to_list())
```

**Output**

```text
[None, 0, 2000000000]
```

(ref-pldt-native-date-comparison)=
```python
from rstimes import Pldt

events = Pldt([9, None, 5], unit="ns", name="event")
thresholds = Pldt([8, 1, 5], unit="ns")
match = events > thresholds
print(match.to_list())
```

**Output**

```text
[True, None, False]
```

(ref-pldt-native-lower-bound)=
```python
from rstimes import Pldt

events = Pldt([1, None], unit="ns", name="event")
lower = events.lower_bound()
print(lower.to_list())
```

**Output**

```text
[-9223372036854775808]
```

Note that `lower_bound()` returns the minimum physical signed 64-bit tick (`-9223372036854775808`), which is a valid Polars timestamp (not `null`). Matrix multiplication (`@` / `__rmatmul__`) and unrelated numeric operators delegate directly to Polars and raise Polars' host exceptions on `Datetime` columns (for example, `x @ x` and `x.__rmatmul__(x)` raise `polars.exceptions.InvalidOperationError`, while `x * 2` and `x / 2` raise `TypeError` advising an integer cast first).

## Native Polars `.dt` namespace

(ref-pldt-native-epoch)=
```python
from rstimes import Pldt

events = Pldt([0, 1_250_000_000, None], unit="ns", tz="UTC", name="event")
seconds = events.dt.epoch("s")
print(seconds.to_list())
```

**Output**

```text
[0, 1, None]
```

## Frames, Arrow, SQL, and optional tensor exports

(ref-pldt-native-frame)=
```python
from rstimes import Pldt

events = Pldt([5, None], unit="ns", tz="UTC", name="event")
frame = events.to_frame()
print(frame.columns)
print(frame["event"].to_physical().to_list())
```

**Output**

```text
['event']
[5, None]
```

(ref-pldt-native-arrow-array)=
```python
import pyarrow as pa
from rstimes import Pldt

events = Pldt([-(2**63), None], unit="ns", tz="UTC", name="event")
array = events.to_arrow()
print(array.cast(pa.int64()).to_pylist())
```

**Output**

```text
[-9223372036854775808, None]
```

(ref-pldt-native-sql-sort)=
```python
from rstimes import Pldt

events = Pldt([9, None, 5], unit="ns", tz="UTC", name="event")
ordered = events.sql("SELECT event FROM self WHERE event IS NOT NULL ORDER BY event")
print(ordered["event"].to_physical().to_list())
```

**Output**

```text
[5, 9]
```

Optional tensor exports (`to_torch`, `to_jax`) require the corresponding third-party library and raise `ModuleNotFoundError` when it is absent:

(ref-pldt-missing-torch)=
```python
from rstimes import Pldt

events = Pldt([1, None], unit="ns")
try:
    events.to_torch()
except ModuleNotFoundError as error:
    print(type(error).__name__)
```

**Output**

```text
ModuleNotFoundError
```

When PyTorch is installed, export physical integer ticks alongside the boolean validity mask so `null` rows stay explicit:

(ref-pldt-torch-integer-ticks)=
```python
from rstimes import Pldt

events = Pldt([123456789, None], unit="ns", tz="UTC")
ticks = events.to_physical().fill_null(0).to_torch()
valid = events.is_not_null().to_torch()
print(ticks.tolist(), valid.tolist())
```

**Output**

```text
[123456789, 0] [True, False]
```

See the [Polars member index](host-polars-index.rst) for all 326 indexed entries (325 inherited `Series`, `.dt`, `.ext`, and `.plot` entries plus the library-owned `Pldt.pldt` redirect), and the [`Pldt` reference](reference/rstimes/pldt/index.rst) for `rsTimes`-owned methods.
