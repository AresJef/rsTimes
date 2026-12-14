# Core concepts

Four rules explain almost every result in `rsTimes`: how wall clocks differ from instants, how calendar shifts differ from clock durations, why every column keeps a fixed storage `unit` with its host's missing-value model, and when an operation returns an `rsTimes` container versus a native host object.

---

## 1. Wall clocks versus instants (and timezones)

- A **wall clock** is the local date and time shown on a clock (`2024-03-10 02:30`). A **naive** timestamp (no timezone) records only a wall clock.
- An **instant (epoch)** is an exact point on the UTC timeline (ticks since `1970-01-01T00:00:00Z`). An **aware** timestamp (has a timezone) represents a concrete instant.
- **Fixed-offset timezones** (`UTC`, `+08:00`, `timezone(...)`) have a constant offset and never experience daylight-saving transitions. **Regional (IANA) timezones** (`"America/New_York"`, `ZoneInfo("Europe/Berlin")`) follow historical and DST rules, creating **nonexistent** wall times (skipped during spring-forward) and **ambiguous (repeated)** wall times (occurring twice during fall-back).

Pick the timezone method that matches what you want to change:

| Goal | Operation | What changes |
| --- | --- | --- |
| Attach a zone to naive local wall clocks | `Pydt.tz_localize(tz)` (scalars); `tz_localize(tz, ambiguous=..., nonexistent=...)` (`Pddt`/`Pldt`/`Expr.pldt`) | Wall clock stays the same (except when a column DST gap/overlap policy resolves it); timestamps become aware instants. On `Pydt`, `ambiguous`/`nonexistent` are not accepted (`TypeError`): nonexistent gaps raise `ValueError` even with `fold=1`, while repeated fall-back clocks default to `fold=0` (set `fold=0`/`1` on `Pydt(...)` or `.replace(fold=...)`). On `Pddt`/`Pldt`, the missing-value policy token is `"NaT"` (`Pddt` produces `NaT`, `Pldt` produces `null`). |
| View an aware instant in another zone | `tz_convert(tz)` / `astimezone(tz)` | The UTC instant stays identical; the timezone and displayed local wall clock change. |
| Drop a timezone | `tz_localize(None)` or `tz_convert(None)` | `tz_localize(None)` keeps the local wall clock; `tz_convert(None)` converts to UTC first and drops the zone. |

See [Pydt timezones](../guides/pydt-timezones-interop.md), [Pddt timezones](../guides/pddt-timezones-interop.md), [Pldt timezones](../guides/pldt-timezones.md), and [Polars expressions](../guides/expressions.md) for container-specific policies.

---

## 2. Calendar units versus clock units

`rsTimes` separates two kinds of time arithmetic:

- **Calendar units** (`years`, `quarters`, `months`, `weekday`) follow the calendar, where months have 28–31 days. Adding one month to January 31 clamps to February 29 (in 2024), so adding and then subtracting one month is not reversible (`Jan 31 + 1m → Feb 29`, `Feb 29 - 1m → Jan 29`).
- **Clock (fixed-duration) units** (`weeks`, `days`, `hours`, `minutes`, `seconds`, `milliseconds`, `microseconds`, `nanoseconds`) represent fixed unit counts (`1 day = 86,400 s`). Across a regional DST transition, container rules differ:
  - On **`Pddt` and `Pldt`**, `+ timedelta(hours=24)` adds 24 elapsed UTC hours (shifting the local clock across a spring-forward jump, e.g. `12:00 → 13:00`), whereas `+ Delta(hours=24)` or `+ Delta(days=1)` shifts local wall time (`12:00 → 12:00`).
  - On **`Pydt` and Python `datetime`**, adding `timedelta(hours=24)` or `Delta(hours=24)` to a single aware timestamp keeps Python's wall-clock arithmetic (`12:00 → 12:00`).

Similarly, subtracting two aware `Pddt` or `Pldt` columns measures elapsed UTC duration, whereas subtracting two `Pydt` (or Python `datetime`) instances that share the same `tzinfo` object follows Python's wall-clock subtraction (`24h` between noon before and noon after a 23-hour spring-forward day). To get true elapsed time on `Pydt`, convert both endpoints to UTC first (`late.tz_convert("UTC") - early.tz_convert("UTC")`, `23h`), or use `.diff(dtobj, "h")` (`23`) to count crossed UTC boundaries. See [Recipes](../recipes.md) for a side-by-side comparison across `Pydt`, `Pddt`, and `Pldt`.

---

## 3. Fixed storage `unit`, true nanoseconds, and missing values

Every `rsTimes` container has an explicit resolution and missing-value model:

| Container | Storage resolution (`unit`) | Missing value representation |
| --- | --- | --- |
| `Delta` | Exact nanoseconds for fixed durations; calendar fields kept separately | `None` leaves an absolute field unset |
| `Pydt` | Microseconds (`datetime.datetime` subclass, years 1–9999) | Single scalar (no missing sentinel) |
| `Pddt` | Fixed `"s"`, `"ms"`, `"us"`, or `"ns"` (`pandas.DatetimeIndex` subclass) | pandas `NaT` (uses `i64::MIN` sentinel) |
| `Pldt` | Fixed `"ms"`, `"us"`, or `"ns"` (`polars.Series` subclass) | Polars `null` (separate validity bitmap; valid `i64::MIN` remains representable) |
| `Expr.pldt` | Determined by input/output Polars `Datetime` schema | Carried in the executed Polars `Series` validity bitmap |

Two practical consequences:

1. **No silent rounding or unit changes during operations**: Existing `Pddt` and `Pldt` columns keep their fixed `unit`. An operation that requires finer precision raises `ValueError`, and a value outside that unit's 64-bit range raises `OverflowError` (`"ns"` has a narrower representable year range than `"us"`, `"ms"`, or `"s"`). Call `as_unit(...)` explicitly when you want to change resolution—it floors toward the earlier tick by default (including negative timestamps), or pass `round_ok=False` to reject lossy truncation with `ValueError`.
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
| `rsTimes` eager date transformation (`+ Delta`, `to_start_of`, `tz_localize`, `tz_convert`) | The same `rsTimes` container (`Pydt`, `Pddt`, or `Pldt`) preserving storage `unit`, name, and missing positions; calendar/boundary moves keep the existing timezone, while `tz_convert(tz)` preserves the UTC instant in the target timezone (and `tz_convert(None)` drops the timezone to UTC wall time) |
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

Numeric parameters always reject `bool` values, and `None` means different things depending on the parameter's role (missing data, unset field replacement, or default option). Explicit `copy.copy` and `copy.deepcopy` preserve core date metadata while respecting real subclass copy hooks—see [Pydt protocols](../guides/pydt-timezones-interop.md), [Pddt protocols](../guides/pddt-timezones-interop.md), and [Pldt](../guides/pldt.md).
