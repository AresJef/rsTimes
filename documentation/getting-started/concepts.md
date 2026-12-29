# Core concepts

Four rules explain almost every result in `rsTimes`: how wall clocks differ from instants, how calendar shifts differ from clock durations across daylight-saving time (DST), how locked storage `unit`s handle bare ticks and missing values, and when a call returns an `rsTimes` container versus a host object.

---

## 1. Wall clocks versus instants (and timezones)

- A **wall clock** is the local date and time shown on a clock (`2024-03-10 02:30`). A **naive** timestamp (no timezone) records only a wall clock.
- An **instant (epoch)** is an exact point on the UTC timeline (ticks since `1970-01-01T00:00:00Z`). An **aware** timestamp (has a timezone) represents a concrete instant.
- **Fixed-offset timezones** (`UTC`, `+08:00`, `timezone(...)`) keep a constant offset and never have DST jumps. **Regional (IANA) timezones** (`"America/New_York"`, `ZoneInfo("Europe/Berlin")`) follow historical and DST rules, creating **nonexistent** wall times (skipped during spring-forward) and **ambiguous (repeated)** wall times (occurring twice during fall-back).

Pick the timezone method that matches what you want to change:

| Goal | Operation | What changes |
| --- | --- | --- |
| Attach a zone to naive local wall clocks | `Pydt.tz_localize(tz)` (scalars); `tz_localize(tz, ambiguous=..., nonexistent=...)` (`Pddt`/`Pldt`/`Expr.pldt`) | Wall clock stays the same (except when a column DST gap/overlap policy resolves it); timestamps become aware instants. Attaching a non-`None` zone to an already-aware value raises `ValueError`. On `Pydt`, `ambiguous`/`nonexistent` are not accepted (`TypeError`): nonexistent gaps raise `ValueError` even with `fold=1`, while repeated fall-back clocks default to `fold=0` (set `fold=0`/`1` on `Pydt(...)` or `.replace(fold=...)`). On `Pddt`/`Pldt`, the missing-value policy token is `"NaT"` (`Pddt` produces `NaT`, `Pldt` produces `null`). |
| View an aware instant in another zone | `tz_convert(tz)` / `astimezone(tz)` | The UTC instant stays identical; the timezone and displayed local wall clock change. Calling `tz_convert(tz)` on a naive column or `Pydt` raises `ValueError`. |
| Drop a timezone | `tz_localize(None)` or `tz_convert(None)` | `tz_localize(None)` legally drops the timezone on aware inputs while keeping the local wall clock; `tz_convert(None)` converts to UTC first and then drops the zone. |

See [Pydt timezones](../guides/pydt-timezones-interop.md), [Pddt timezones](../guides/pddt-timezones-interop.md), [Pldt timezones](../guides/pldt-timezones.md), and [Polars expressions](../guides/expressions.md) for container-specific policies.

---

## 2. Calendar units, clock units, and DST arithmetic

`rsTimes` separates two kinds of shifts:

- **Calendar units** (`years`, `quarters`, `months`, `weekday`) follow calendar rules, where months have 28–31 days. Adding one month to January 31 clamps to February 29 (in 2024), so adding and then subtracting one month is not reversible (`Jan 31 + 1m → Feb 29`, `Feb 29 - 1m → Jan 29`).
- **Fixed-ratio units** (`weeks`, `days`, `hours`, `minutes`, `seconds`, `milliseconds`, `microseconds`, `nanoseconds`) combine at fixed ratios (`1 day = 86,400 s`). Across a regional DST transition, **columns and scalars follow different rules for `datetime.timedelta`**:

| Container | `+ Delta(hours=24)` / `+ Delta(days=1)` across spring-forward | `+ datetime.timedelta(hours=24)` across spring-forward | How to get elapsed UTC time |
| --- | --- | --- | --- |
| **`Pddt` and `Pldt` columns** | Moves local wall-clock fields (`12:00 → 12:00`) | Moves elapsed UTC instant time (`12:00 → 13:00`) | Add `datetime.timedelta(...)` directly. |
| **`Pydt` and Python `datetime` scalars** | Moves local wall-clock fields (`12:00 → 12:00`) | Moves local wall-clock fields (`12:00 → 12:00`, Python `datetime` rule) | On `Pydt`: `(dt.tz_convert("UTC") + timedelta(hours=24)).tz_convert(dt.tzinfo)`. On standard `datetime`: `(dt.astimezone(timezone.utc) + timedelta(hours=24)).astimezone(dt.tzinfo)`. |

Subtracting two aware `Pddt` or `Pldt` columns measures elapsed UTC duration, whereas subtracting two `Pydt` (or Python `datetime`) instances that share the same `tzinfo` object follows Python's wall-clock subtraction (`24h` between noon before and noon after a 23-hour spring-forward day). To get elapsed time on `Pydt`, convert both endpoints to UTC first (`late.tz_convert("UTC") - early.tz_convert("UTC")`, `23h`), or use `.diff(dtobj, "h")` (`23`) to count crossed UTC boundaries. See [Recipes](../recipes.md) for a side-by-side comparison.

---

## 3. Locked storage `unit`, bare ticks versus floats, and missing values

Every `rsTimes` container has a locked storage resolution and missing-value model:

| Container | Storage resolution (`unit`) | Missing value representation |
| --- | --- | --- |
| `Delta` | Exact nanoseconds for fixed-ratio units; calendar fields kept separately | `None` leaves a replacement field unset (except setting `millisecond`/`microsecond` with `nanosecond=None` clears sub-microsecond tails) |
| `Pydt` | Microseconds (`datetime.datetime` subclass, years 1–9999) | Single scalar (no missing sentinel) |
| `Pddt` | Locked `"s"`, `"ms"`, `"us"`, or `"ns"` (`pandas.DatetimeIndex` subclass) | pandas `NaT` (uses the `-(2**63)` sentinel) |
| `Pldt` | Locked `"ms"`, `"us"`, or `"ns"` (`polars.Series` subclass) | Polars `null` (separate validity bitmap; valid `-(2**63)` remains representable) |
| `Expr.pldt` | Determined by input/output Polars `Datetime` schema | Carried in the executed Polars `Series` validity bitmap |

### Bare integer ticks (`1`) versus floats (`1.0`) and `float("nan")`

In `rsTimes 2.0.0`, numeric bare-tick inputs never silently guess whether a floating-point number means ticks or seconds:

- **Bare-tick collections (`Pddt([...], unit=...)`, `Pldt([...], unit=...)`)**: integers (including `__index__` objects and scalar 0D integer arrays) are exact ticks in `unit`, `float("nan")` is preserved as missing (`NaT` in `Pddt`, `null` in `Pldt`), and any non-`NaN` float such as `1.0` or `inf` raises `TypeError`. Use `fromseconds(...)` when your floats represent seconds.
- **Single `date_range` endpoints (`start` / `end`)**: `None` omits that boundary, integers are ticks in `unit`, non-`NaN` floats such as `1.0` raise `TypeError`, and missing values (`float("nan")`, `NaT`, `pd.NA`) raise `ValueError`.

(concepts-bare-ticks-and-missing)=
```python
from rstimes import Pddt, Pldt

print(Pddt([1, float("nan")], unit="ms").asi8.tolist())
print(Pldt([1, float("nan")], unit="ms").to_physical().to_list())
print(Pddt.fromseconds([1.0], unit="ms").asi8.tolist())

for call in (
    lambda: Pddt([1.0], unit="ms"),
    lambda: Pldt([1.0], unit="ms"),
    lambda: Pddt.date_range(1.0, periods=1, freq="D", unit="ms"),
    lambda: Pddt.date_range(float("nan"), periods=1, freq="D", unit="ms"),
):
    try:
        call()
    except (TypeError, ValueError) as exc:
        print(type(exc).__name__)
```

**Output**

```text
[1, -9223372036854775808]
[1, None]
[1000]
TypeError
TypeError
TypeError
ValueError
```

### Locked units and true nanoseconds

1. **No silent rounding or unit changes during operations**: Existing `Pddt` and `Pldt` columns keep their locked `unit`. An operation requiring finer precision raises `ValueError`, and a value outside that unit's 64-bit range raises `OverflowError` (`"ns"` has a narrower representable year range than `"us"`, `"ms"`, or `"s"`). Call `as_unit(...)` explicitly to change resolution—it floors toward the earlier tick by default (including negative timestamps), or pass `round_ok=False` to reject lossy truncation with `ValueError`.
2. **Nanoseconds stay exact until the destination decides**: `Delta` keeps exact nanoseconds internally; `Pddt` (`unit="ns"`) and `Pldt` (`unit="ns"`) preserve them, while `Pydt` and Python `datetime` round once to the nearest microsecond (ties to even):

(units-project-nanos-at-destination)=
```python
from rstimes import Delta, Pydt

change = Delta(nanoseconds=1500)
date = Pydt(1970, 1, 1) + change
print(date.isoformat())
```

**Output**

```text
1970-01-01T00:00:00.000002
```

At `1.5` microseconds (halfway between `1` and `2`), `Pydt` rounds to the even microsecond (`2`). For lossless interchange of `Pldt` columns that contain both `null` and a valid `-(2**63)` tick, use Apache Arrow ({ref}`Exchange exact timestamps through Arrow <exchange-roundtrip-full-date-tick>`).

---

## 4. Return types, host inheritance, and parameter roles

`Pydt`, `Pddt`, and `Pldt` genuinely subclass `datetime.datetime`, `pandas.DatetimeIndex`, and `polars.Series`:

| Call category | What it returns |
| --- | --- |
| `rsTimes` eager date transformation (`+ Delta`, `to_start_of`, `tz_localize`, `tz_convert`) | The same `rsTimes` container (`Pydt`, `Pddt`, or `Pldt`) preserving locked `unit`, name, and missing positions; calendar/boundary moves keep the existing timezone, while `tz_convert(tz)` preserves the UTC instant in `tz` (and `tz_convert(None)` drops the zone to UTC wall time) |
| Field, count, or predicate query (`year`, `diff`, `is_leap_year`, `isocalendar`) | The documented scalar, NumPy array, pandas `Index`/`DataFrame`, or native Polars `Series` |
| Inherited host method (`DatetimeIndex` / `polars.Series` methods) | The host library's native return type and semantics |
| `Expr.pldt.*` expression method | A native Polars `Expr` that produces native columns when executed via `select()` or `collect()` |

Because `rsTimes` and host namespaces can share names with different conventions, call the namespace that matches the convention you want:

(returns-native-and-rstimes-weekday)=
```python
from rstimes import Pldt

dates = Pldt(["1970-01-01", None], unit="us", name="event")
print(dates.pldt.weekday.to_list())
print(dates.dt.weekday().to_list())
```

**Output**

```text
[3, None]
[4, None]
```

`rsTimes` numbers Monday as `0` (`1970-01-01`, Thursday, is `3`), whereas Polars `.dt.weekday()` numbers Monday as `1` (Thursday is `4`). For strict date-field replacement, call `Pddt.pddt.replace(...)` (on pandas 2.3 and 3.0, `pandas.DatetimeIndex` has no `.replace` method so direct calls raise `AttributeError`; on pandas 3.1+, inherited `Index.replace(...)` replaces whole values and returns a plain `pandas.DatetimeIndex`, while field keywords such as `day=1` raise `TypeError`) or `Pldt.pldt.replace(...)` (on `Pldt`, inherited `Series.replace(...)` replaces whole values).

Across all `rsTimes` entry points, numeric parameters reject `bool`, `Decimal`, `Fraction`, binary buffers (`bytes`, `bytearray`, `memoryview`), and `__float__`-only objects with `TypeError`; scalar 0D integer arrays (`np.array(1)`) implement `__index__` and work as scalar integers; boolean switches accept `bool` and NumPy boolean scalars only (rejecting `1`); and `None` means different things depending on the parameter's role (missing data, unset replacement field, or default option). Explicit `copy.copy` and `copy.deepcopy` preserve core date metadata while respecting real subclass copy hooks—see [Pydt protocols](../guides/pydt-timezones-interop.md), [Pddt protocols](../guides/pddt-timezones-interop.md), and [Pldt](../guides/pldt.md).
