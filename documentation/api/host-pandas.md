# pandas host differences on `Pddt`

`Pddt` subclasses `pandas.DatetimeIndex`, so all standard `DatetimeIndex` and `Index` methods remain available. This page explains where `Pddt` preserves its subclass and fixed `unit` versus where pandas delegation returns a plain `pandas.DatetimeIndex` or another pandas container. For the complete searchable list of all 180 inherited members with upstream pandas documentation links, see the [pandas member index](host-pandas-index.rst).

## Subclass preservation vs pandas delegation

| Operation category | What `Pddt` returns | Key rule |
| --- | --- | --- |
| In-unit `rsTimes` calendar methods (`add`, `sub`, `to_*`, `pddt.replace` keeping `tzinfo`) | `Pddt` (or subclass) | Preserves fixed `unit` (`s`/`ms`/`us`/`ns`) and timezone; never silently widens or rounds. `+ Delta` shifts local wall-clock fields across DST transitions, while `+ datetime.timedelta` shifts elapsed UTC instants. |
| Explicit unit conversion (`as_unit(unit, round_ok=True)`) | `Pddt` (or subclass) | Changes storage to `"s"`, `"ms"`, `"us"`, or `"ns"`; default `round_ok=True` floors toward the earlier tick when coarsening (`round_ok=False` raises `ValueError` on inexact ticks). |
| Timezone operations (`tz_localize`, `tz_convert`, `tz_switch`, `astimezone`, `pddt.replace(tzinfo=...)`) | `Pddt` (or subclass) | Attaches, converts, or removes (`None`) the timezone as requested while keeping the column's `unit`. `tz_localize(None)` legally drops timezone metadata from an aware `Pddt` while keeping local wall clocks; attaching a non-`None` zone to an aware `Pddt` or calling `tz_convert(...)` on a naive `Pddt` raises `ValueError`. |
| Subsetting and selection (slicing, `dropna()`, `unique()`, `take()`, `repeat()`) | `Pddt` (or subclass) | `take` and `repeat` delegate directly to pandas without wrapping host exceptions, while preserving `unit`, `tz`, and `NaT` positions. |
| Inherited `reindex(...)` | 2-tuple `(pandas.Index, ndarray \| None)` | Delegates to pandas; the returned label type depends on `target` (matching or reordered `Pddt` targets stay `Pddt`, while non-date targets return a plain `pandas.Index`). When source and target labels match in the same order, `indexer` is `None` (check `indexer is None` before using it); wrap the returned labels in `Pddt(...)` only when they are dates or timestamps and you need `Pddt` methods. |
| Single-element indexing (`pddt[i]`) | `pd.Timestamp` or `pd.NaT` | Standard pandas scalar indexing. |
| pandas `DateOffset` arithmetic (`pddt + pd.offsets.MonthEnd()`) | Plain `pandas.DatetimeIndex` | Delegated directly to pandas' offset engine. |
| Field replacement (`pddt.pddt.replace(...)`) | `Pddt` | `pandas.DatetimeIndex` has no `.replace` on pandas 2.3/3.0; on pandas 3.1, inherited `Index.replace(...)` replaces whole values and returns a plain `DatetimeIndex`. |
| Exports (`to_series`, `to_frame`, `to_list`, `datetime()`, `date`) | pandas `Series` / `DataFrame` / Python `list` / `ndarray` | Standard pandas containers. `Pddt.datetime()` and `Pddt.date` raise `OverflowError` for years outside `1..9999`; keep wide columns in `Pddt` and read `.year`, `.isoformat()`, or `.isocalendar()` instead. |

## Inherited pandas operations on `Pddt`

### Calendar fields (inherited pandas properties)

Inherited pandas properties such as `.quarter`, `.month`, `.day`, and `.hour` return pandas `Index` objects (float with `NaN` when `NaT` is present in NumPy-backed indexes; `.year` is overridden by `rsTimes` to support wide `int64` years without pandas `int32` overflow):

(ref-pddt-native-field)=
```python
from rstimes import Pddt

events = Pddt(["2024-01-01", "2024-07-01", None], unit="us", tz="UTC")
quarters = events.quarter
print(quarters[:2].tolist())
print(quarters.isna().tolist())
```

**Output**

```text
[1.0, 3.0]
[False, False, True]
```

### Positional `take` and pandas version compatibility

`take` delegates directly to pandas without wrapping host errors, preserving `allow_fill` and `fill_value` semantics across supported pandas versions (pandas 2.3.3, 3.0.6, and 3.1+):

(ref-pddt-take-missing)=
```python
import pandas as pd
from rstimes import Pddt

events = Pddt(["2024-01-01", "2024-01-03"], unit="ns", tz="UTC")
selected = events.take([0, -1], allow_fill=True, fill_value=pd.NaT)
print(selected.isna().tolist())
```

**Output**

```text
[False, True]
```

### Container filtering and deduplication

(ref-pddt-drop-missing-duplicates)=
```python
from rstimes import Pddt

dates = Pddt(["2024-02-29", None, "2024-02-29", "2024-03-01"], unit="us", name="event")
selected = dates.dropna().unique()
print(selected.isoformat().tolist())
```

**Output**

```text
['2024-02-29T00:00:00', '2024-03-01T00:00:00']
```

### Label lookup and indexing

(ref-pddt-exact-label)=
```python
from rstimes import Pddt

dates = Pddt(["2024-01-01", "2024-01-03"], unit="us", name="event")
print(int(dates.get_loc("2024-01-03")))
```

**Output**

```text
1
```

### Series export and NumPy ufunc comparisons

(ref-pddt-export-index-series)=
```python
from rstimes import Pddt

events = Pddt([5, None], unit="ns", tz="UTC", name="event")
series = events.to_series(index=["first", "second"])
print(series.index.tolist())
print(series.isna().tolist())
```

**Output**

```text
['first', 'second']
[False, True]
```

(ref-pddt-numpy-equality)=
```python
import numpy as np
from rstimes import Pddt

events = Pddt(["2024-02-29", None], unit="ns")
match = np.equal(events, events)
print(match.tolist())
```

**Output**

```text
[True, False]
```

See the [pandas member index](host-pandas-index.rst) for all 180 inherited `DatetimeIndex` and `Index` entries, and the [`Pddt` reference](reference/rstimes/pddt/index.rst) for `rsTimes`-owned methods.
