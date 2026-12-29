# Python host protocols and library overrides

`Pydt` subclasses `datetime.datetime`, while `Delta` and `Configs` subclass `object` directly. This page documents the **13 library-owned protocol entries** (`Configs.__new__`, `Delta.__array_priority__`/`__lt__`/`__le__`/`__gt__`/`__ge__`, and `Pydt.__eq__`/`__ne__`/`__lt__`/`__le__`/`__gt__`/`__ge__`/`__hash__`), the inherited Python `datetime`/`object` protocols, and the NumPy/pandas array-dispatch metadata shared with `Pddt`.

## `Pydt` stored fields, native descriptors, output methods, and comparisons

(ref-pydt-clock-output)=
```python
from rstimes import Pydt

event = Pydt(2024, 2, 29, 12, 34, 56, 123456, tzinfo="UTC", fold=1)
clock = event.timetz()
print(clock.isoformat(), clock.fold)
```

**Output**

```text
12:34:56.123456+00:00 1
```

In `rsTimes 2.0.0`, `Pydt` exposes **81 callable native instance methods** whose receiver `self` is positional-only (call them on an instance such as `event.is_year(year=2024)` or pass the receiver positionally as `Pydt.is_year(event, year=2024)`—passing `self=` by keyword raises `TypeError`) alongside **3 read-only native properties** (`quarter`, `millisecond`, and `tz`). `Pydt` remains a true `datetime.datetime` subclass; `copy.replace(event, ...)` delegates to `event.replace(...)` via `Pydt.__replace__`. For `rsTimes` calendar and timezone methods on `Pydt`, see the [`Pydt` API reference](reference/rstimes/pydt/index.rst) and [Pydt guides](../guides/pydt.md).

### Stored fields and bounds (inherited from `datetime.datetime`)

| Entry | Type and meaning |
|---|---|
| <span id="rstimes.Pydt.year"></span>`year` | `int`, `1..9999`. |
| <span id="rstimes.Pydt.month"></span>`month` | `int`, `1..12`. |
| <span id="rstimes.Pydt.day"></span>`day` | `int`, `1` through the month's length. |
| <span id="rstimes.Pydt.hour"></span>`hour` | `int`, `0..23`. |
| <span id="rstimes.Pydt.minute"></span>`minute` | `int`, `0..59`. |
| <span id="rstimes.Pydt.second"></span>`second` | `int`, `0..59`. |
| <span id="rstimes.Pydt.microsecond"></span>`microsecond` | `int`, `0..999999`. |
| <span id="rstimes.Pydt.fold"></span>`fold` | `int`, `0` or `1`; disambiguates repeated local times. |
| <span id="rstimes.Pydt.tzinfo"></span>`tzinfo` | Stored `tzinfo` object or `None`. |
| <span id="rstimes.Pydt.min"></span>`min` | `datetime(1, 1, 1, 0, 0)`. |
| <span id="rstimes.Pydt.max"></span>`max` | `datetime(9999, 12, 31, 23, 59, 59, 999999)`. |
| <span id="rstimes.Pydt.resolution"></span>`resolution` | `timedelta(microseconds=1)`. |

### Inherited output methods on `Pydt`

| Entry | Parameters and result | Boundary or note |
|---|---|---|
| <span id="rstimes.Pydt.date"></span>`date()` | Built-in `datetime.date`. | Drops clock and timezone. |
| <span id="rstimes.Pydt.time"></span>`time()` | Built-in `datetime.time`. | Keeps `fold`, drops timezone. |
| <span id="rstimes.Pydt.timetz"></span>`timetz()` | Built-in `datetime.time` with `tzinfo` and `fold`. | Regional offsets may need a date. |
| <span id="rstimes.Pydt.toordinal"></span>`toordinal()` | `int` Gregorian day (`1` = `0001-01-01`). | Ignores clock and timezone. |
| <span id="rstimes.Pydt.isocalendar"></span>`isocalendar()` | `IsoCalendarDate(year, week, weekday)` named tuple. | Monday=`1` through Sunday=`7`. |
| <span id="rstimes.Pydt.isoformat"></span>`isoformat(sep='T', timespec='auto')` | ISO 8601 string. | Invalid `timespec` raises `ValueError`. |
| <span id="rstimes.Pydt.ctime"></span>`ctime()` | English weekday and month string without offset or fraction. | {ref}`Run the ctime example <pydt-english-ctime>`. |
| <span id="rstimes.Pydt.timestamp"></span>`timestamp()` | `float` POSIX seconds. | Naive values use the system-local zone. |
| <span id="rstimes.Pydt.utctimetuple"></span>`utctimetuple()` | `time.struct_time` in UTC for aware values. | Naive clock stays unchanged; `tm_isdst=0`. |
| <span id="rstimes.Pydt.utcoffset"></span>`utcoffset()` | `timedelta` or `None`. | Delegates to the stored `tzinfo` callback. |
| <span id="rstimes.Pydt.tzname"></span>`tzname()` | Timezone name string or `None`. | Delegates to the stored `tzinfo` callback. |

### `Pydt` comparisons (library-owned) and object protocols

`Pydt` implements its own comparison and hash methods so equality and ordering remain compatible with `datetime.datetime` while respecting nanosecond-bearing `pandas.Timestamp` operands:

| Entry | Ownership | Result and rule |
|---|---|---|
| <span id="rstimes.Pydt.__eq__"></span>`Pydt.__eq__(other)` | Library-owned | `bool` or `NotImplemented`; naive vs aware returns `False`; retains `pandas.Timestamp` nanoseconds during comparison. |
| <span id="rstimes.Pydt.__ne__"></span>`Pydt.__ne__(other)` | Library-owned | `bool` or `NotImplemented`; naive vs aware returns `True`. |
| <span id="rstimes.Pydt.__lt__"></span>`Pydt.__lt__(other)` | Library-owned | `bool` or `NotImplemented`; naive vs aware raises `TypeError`. |
| <span id="rstimes.Pydt.__le__"></span>`Pydt.__le__(other)` | Library-owned | `bool` or `NotImplemented`; same awareness rules. |
| <span id="rstimes.Pydt.__gt__"></span>`Pydt.__gt__(other)` | Library-owned | `bool` or `NotImplemented`; same awareness rules. |
| <span id="rstimes.Pydt.__ge__"></span>`Pydt.__ge__(other)` | Library-owned | `bool` or `NotImplemented`; same awareness rules. |
| <span id="rstimes.Pydt.__hash__"></span>`Pydt.__hash__()` | Library-owned | `int`; matches equal `datetime.datetime` values; subclass attributes are excluded. |
| <span id="rstimes.Pydt.__rsub__"></span>`Pydt.__rsub__(other)` | Inherited | `timedelta` for a `datetime` left operand, or `NotImplemented`. |
| <span id="rstimes.Pydt.__str__"></span>`Pydt.__str__()` | Inherited | ISO-like string with a space separator. |
| <span id="rstimes.Pydt.__init__"></span>`Pydt.__init__(*args, **kwargs)` | Inherited | No-op; immutable fields are set in `__new__`. |
| <span id="rstimes.Pydt.__getstate__"></span>`Pydt.__getstate__()` | Inherited | Subclass attribute state for copy/pickle (date fields use `__reduce_ex__`). |

See Python's [datetime reference](https://docs.python.org/3/library/datetime.html#datetime-objects) and [Pydt timezones and interop](../guides/pydt-timezones-interop.md) for runnable examples.

## `Delta` protocols and NumPy dispatch priority

(ref-delta-default-format)=
```python
from rstimes import Delta

change = Delta(nanoseconds=1)
print(format(change, "") == str(change))
```

**Output**

```text
True
```

`Delta` exposes library-owned ordering declines (because calendar months have no total duration order) and a library-owned NumPy `__array_priority__` attribute (`1000.0`) so `Delta + np.datetime64` and `Delta + Pddt` negotiate cleanly. For arithmetic, equality, hashing, and state methods, see the [`Delta` API reference](reference/rstimes/delta/index.rst) and [Delta guide](../guides/delta.md).

| Entry | Ownership | Behavior |
|---|---|---|
| <span id="rstimes.Delta.__lt__"></span>`Delta.__lt__(other)` | Library-owned | Returns `NotImplemented`; `<` raises `TypeError` if the other side also declines. |
| <span id="rstimes.Delta.__le__"></span>`Delta.__le__(other)` | Library-owned | Returns `NotImplemented`; no calendar ordering. |
| <span id="rstimes.Delta.__gt__"></span>`Delta.__gt__(other)` | Library-owned | Returns `NotImplemented`; no calendar ordering. |
| <span id="rstimes.Delta.__ge__"></span>`Delta.__ge__(other)` | Library-owned | Returns `NotImplemented`; no calendar ordering. |
| <span id="rstimes.Delta.__str__"></span>`Delta.__str__()` | Inherited | Returns the human-readable `Delta(...)` representation (not a serialization format). |
| <span id="rstimes.Delta.__format__"></span>`Delta.__format__(spec)` | Inherited | Empty `spec` returns `str(self)`; nonempty format spec raises `TypeError`. |

```{py:attribute} rstimes.Delta.__array_priority__
```

Library-owned NumPy scalar dispatch priority (`1000.0`) on `Delta` (dispatch metadata only—not a duration or tick count).

## `Configs` allocation and object protocols

(ref-configs-allocate-order)=
```python
from rstimes import Configs

config = Configs.__new__(Configs, yearfirst=False, dayfirst=True)
config.__init__(yearfirst=True, dayfirst=False)
print(config.order_hint())
```

**Output**

```text
D/M/Y
```

`Configs.__new__` is library-owned and installs the read-only `yearfirst`/`dayfirst` flags and default token tables at allocation time; `__init__` is a no-op. For vocabulary mutation and copying/pickling (use `copy.copy(cfg)` for independent instances), see the [`Configs` API reference](reference/rstimes/parser/index.rst) and [Configs guide](../guides/configs.md).

| Entry | Ownership | Behavior |
|---|---|---|
| <span id="rstimes.Configs.__new__"></span>`Configs(yearfirst=True, dayfirst=False)` | Library-owned | Allocate a `Configs` instance with default vocabulary and chosen date-order flags. |
| <span id="rstimes.Configs.__getstate__"></span>`Configs.__getstate__()` | Inherited | Returns `None`; pickle uses `__reduce__` / `__reduce_ex__` (6-tuple version 2 state). |
| <span id="rstimes.Configs.__eq__"></span><span id="rstimes.Configs.__ne__"></span>`Configs.__eq__(other)` / `Configs.__ne__(other)` | Inherited | Identity comparison; equal tables on distinct instances compare unequal. |
| <span id="rstimes.Configs.__hash__"></span>`Configs.__hash__()` | Inherited | Object identity hash. |
| <span id="rstimes.Configs.__str__"></span>`Configs.__str__()` | Inherited | Configuration summary string. |
| <span id="rstimes.Configs.__format__"></span>`Configs.__format__(spec)` | Inherited | Empty `spec` returns `str(self)`; nonempty numeric spec raises `TypeError`. |
| <span id="rstimes.Configs.__lt__"></span><span id="rstimes.Configs.__le__"></span><span id="rstimes.Configs.__gt__"></span><span id="rstimes.Configs.__ge__"></span>`Configs.__lt__` / `__le__` / `__gt__` / `__ge__` | Inherited | Return `NotImplemented`; configurations have no value ordering. |

## `Pddt` NumPy/pandas array-dispatch metadata

`Pddt` inherits pandas' NumPy/pandas array-dispatch protocol. Priority attributes control operator dispatch ordering; `__array_wrap__` wraps an already computed array into the container selected by pandas (returning a plain `pandas.DatetimeIndex`, not necessarily `Pddt`):

(ref-pddt-wrap-datetime-array)=
```python
import numpy as np
from rstimes import Pddt

source = Pddt([123, None], unit="ns", name="event")
converted = source.__array_wrap__(np.array([456, "NaT"], dtype="datetime64[ns]"))
print(type(converted).__name__, converted.name)
print(converted.isna().tolist())
```

**Output**

```text
DatetimeIndex event
[False, True]
```

<span id="rstimes.Pddt.__array_wrap__"></span>
<span id="rstimes.Pddt.__array_priority__"></span>
<span id="rstimes.Pddt.__pandas_priority__"></span>

See Python's [data model](https://docs.python.org/3/reference/datamodel.html) for reflected operator negotiation and [Pddt timezones and interop](../guides/pddt-timezones-interop.md) for checked conversions.
