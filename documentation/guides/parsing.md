# Parse dates, epochs, and numbers

(parse-date-number-or-unix-ms)=
## Choose between date text, plain numbers, Unix milliseconds, and epoch seconds

Pick the function that matches your input and the return type you need:

| What you have | Function | What you get |
| --- | --- | --- |
| One date/time `str` (`"2024-05-07"`, `"20240507"`) | `parse_str` | Standard Python `datetime.datetime` (microsecond precision), a `datetime` subclass via `dtclass`, or `datetime \| None` from a `dtclass` callable |
| Mixed scalar inputs: date `str`, `date`, `datetime`, numeric epoch seconds (`int` / `__index__` / 0D integer array / binary `float`), `np.datetime64`, or `pd.Timestamp` (rejects Polars `Series` with `TypeError`) | `parse` | Standard Python `datetime.datetime` (reusing exact `datetime` inputs), a `datetime` subclass via `dtclass`, or `datetime \| None` from a `dtclass` callable |
| Any scalar accepted by `parse`, plus a 1-element non-null Polars `Datetime` `Series`, when you want integer ticks (no `1..9999` year limit) | `parse_to_epoch` | Exact Python `int` ticks in `"s"`, `"ms"`, `"us"`, or `"ns"` |
| Integer Unix milliseconds (`int` or `__index__`, including NumPy integers and 0D integer arrays) ↔ aware `datetime` | `from_unix_ms` / `to_unix_ms` | **`from_unix_ms` returns a UTC-aware standard `datetime.datetime` (not `Pydt`)** for years `1..9999`; `to_unix_ms` returns `int` |
| Plain numeric text (`"1,234"`, `"EUR 1.234,56"`) — **not** dates | `parse_to_integer` / `parse_to_float` | Standard Python `int` (signed 128-bit) or `float` |

Two common misconceptions to clear up first:

- **All-digit text is never read as Unix epoch seconds**: `parse_str` and `parse` interpret strings as calendar date/time fields. Compact all-digit dates such as `"20240507"` parse directly (`2024-05-07T00:00:00`), and partial digit tokens such as `"123"` can fill a calendar field when paired with a complete `default` date (`parse_str("123", default=date(2024, 5, 7))` → `0123-05-07T00:00:00`); without `default`, missing required date fields raise `ParseError`. For plain numbers in text, use `parse_to_integer` or `parse_to_float`. For numeric epoch seconds, pass a real number (not a string) to `parse` or `parse_to_epoch`.
- **Boolean options and 0D integer arrays**: Boolean switches (`yearfirst`, `dayfirst`, `ignoretz`, `isoformat`, `strict`, `allow_grouping`) accept `bool` and NumPy boolean scalars only—integers such as `1` raise `TypeError`. Scalar 0D integer arrays (`np.array(1)`) implement `__index__` and work wherever an integer scalar is accepted (while 1D+ arrays follow collection rules). Numeric inputs always reject `bool`, `Decimal`, `Fraction`, binary buffers (`bytes`, `bytearray`, `memoryview`), and `__float__`-only objects with `TypeError`.

For batch column parsing, use [Pddt](pddt.md), [Pldt](pldt.md), or [Polars expressions](expressions.md).

---

## Parse a date string or scalar date

Use `parse_str` for text inputs, or `parse` when the input may already be a `date`, `datetime`, numeric epoch second, or native timestamp:

(parse-one-date-string)=
```python
from rstimes import parse_str
value = parse_str("2024-05-07 12:30")
print(value.isoformat())
```

**Output**

```text
2024-05-07T12:30:00
```

Passing a Python `date` to `parse` returns a naive `datetime` at midnight; an existing `datetime` keeps its timezone:

(parser-date-to-midnight)=
```python
from datetime import date
from rstimes import parse
value = parse(date(2024, 2, 29))
print(value.isoformat())
```

**Output**

```text
2024-02-29T00:00:00
```

### Choose the return class or callback with `dtclass`

Pass a `datetime` subclass to `dtclass` to construct that subclass directly. Note an important DST difference: because `parse_str` and `parse` default to `ignoretz=True` (discarding timezones), validating a nonexistent regional DST wall time requires **all three**—a regional zone registered in `Configs` (for example `cfg.add_tzone("Europe/Paris")`), `ignoretz=False` so the timezone is kept, and `dtclass=Pydt` so `Pydt` rejects the gap with `ValueError`. Leaving `ignoretz=True` discards the timezone and returns a naive wall clock even with `dtclass=Pydt`, passing `ignoretz=False` without registering the zone in `cfg` raises `ParseError` (`time zone 'Europe/Paris' is not registered`), and passing `ignoretz=False` with a registered zone and default `dtclass=None` returns an aware standard `datetime.datetime` without rejecting the gap:

(parse-dtclass-type)=
```python
from rstimes import Pydt, parse
value = parse("2024-05-07 12:30", dtclass=Pydt)
print(type(value).__name__, value.isoformat())
```

**Output**

```text
Pydt 2024-05-07T12:30:00
```

(parse-str-dtclass-type)=
```python
from rstimes import Pydt, parse_str
value = parse_str("2024-05-07 12:30", dtclass=Pydt)
print(type(value).__name__, value.isoformat())
```

**Output**

```text
Pydt 2024-05-07T12:30:00
```

You can also pass any callable as `dtclass` to receive the parsed keyword fields (`year`, `month`, `day`, `hour`, `minute`, `second`, `microsecond`, `tzinfo`, `fold`). It **must return a `datetime` (or subclass) or `None`**—any other return value raises `TypeError` (`must be a datetime or None`), and any exception raised inside the callback propagates unchanged:

(parse-dtclass-callable)=
```python
from rstimes import parse
captured = []
def record(**fields):
    captured.append((fields["year"], fields["month"], fields["day"], fields["hour"], fields["minute"]))
    return None
result = parse("2024-05-07 12:30", dtclass=record)
print(result, captured)
```

**Output**

```text
None [(2024, 5, 7, 12, 30)]
```

(parse-str-dtclass-callable)=
```python
from rstimes import parse_str
captured = []
def record(**fields):
    captured.append((fields["year"], fields["month"], fields["day"], fields["hour"], fields["minute"]))
    return None
result = parse_str("2024-05-07 12:30", dtclass=record)
print(result, captured)
```

**Output**

```text
None [(2024, 5, 7, 12, 30)]
```

---

## Fill missing fields, enforce strict rules, and handle offsets

### Supply missing calendar fields with `default`

Pass a complete `date` or `datetime` as `default` when text omits date fields or uses a two-digit year. A `datetime` `default` can also provide `fold`; clock fields and timezones come from the text, and native date inputs ignore unused defaults. For ambiguous numeric dates (`01/02/2024`), explicit `yearfirst` and `dayfirst` override `Configs` (defaults: `yearfirst=True`, `dayfirst=False`; see [Configure parsing rules](configs.md)):

(parse-fill-calendar-default)=
```python
from datetime import date
from rstimes import parse_str
reference = date(2024, 5, 7)
value = parse_str("12:30", default=reference)
print(value.isoformat())
```

**Output**

```text
2024-05-07T12:30:00
```

### Reject impossible or conflicting dates with `strict=True`

By default, the general parser clamps recognizable fields into valid ranges. Pass `strict=True` to raise `ParseError` on invalid calendar days, conflicting weekdays, or two-digit years:

(parse-reject-impossible-day)=
```python
from rstimes import parse_str
from rstimes.errors import ParseError
try:
    parse_str("2024-02-30", strict=True)
except ParseError as error:
    print(type(error).__name__)
```

**Output**

```text
ParseError
```

### Keep offsets written in text (`ignoretz`)

`parse_str` and text `parse` default to `ignoretz=True` (naive wall clock), whereas `parse_to_epoch` defaults to `ignoretz=False` (resolved instant). Pass `ignoretz=False` to preserve an explicit offset or a zone registered in [Configs](configs.md):

(parse-keep-explicit-offset)=
```python
from rstimes import parse_str
value = parse_str("1970-01-01 08:00+08:00", ignoretz=False)
print(value.isoformat())
```

**Output**

```text
1970-01-01T08:00:00+08:00
```

---

## Match explicit formats and ISO 8601 strings

When every string follows one known format, use `Pydt.strptime`, which consumes full fractional seconds to microsecond precision (invalid formats such as `%G` without `%V` raise `ValueError` at compile time, while text that does not match raises `ParseError`). For compact or extended ISO 8601 strings, use `Pydt.fromisoformat`, which uses the shared native ISO grammar (within `Pydt`'s `1..9999` year range and microsecond truncation); the general parser's `isoformat=True` tries ISO 8601 first and falls back to the general grammar. `Pydt.fromisoformat` accepts calendar dates, ordinal dates (`"2024-002"` and `"2024002"`), week dates including mixed basic/extended forms (`"2024-W09-4"` and `"2024W01-1"`), and consistent local end-of-day `24[:00[:00[.0+]]]` (for example, `Pydt.fromisoformat("20240229T24Z")` rolls over to `2024-03-01T00:00:00+00:00`; both the pre-rollover and post-rollover years must stay in `1..9999`). Column parsers (`Pddt.fromisoformat` and `Pldt.fromisoformat`) reject all end-of-day `24` markers with `ParseError`:

(parse-explicit-format-fraction)=
```python
from rstimes import Pydt
text = "2024-02-29 08:05:00.123456789"
fmt = "%Y-%m-%d %H:%M:%S.%f"
value = Pydt.strptime(text, fmt)
print(value.isoformat())
```

**Output**

```text
2024-02-29T08:05:00.123456
```

(parse-compact-iso-clock)=
```python
from rstimes import Pydt
value = Pydt.fromisoformat("2024-01-02T103000-0430")
print(value.isoformat())
```

**Output**

```text
2024-01-02T10:30:00-04:30
```

### Import a `dateutil.parser.parserinfo` vocabulary

With the optional [dateutil extra](../getting-started/install.md), convert a `dateutil` `parserinfo` into an independent `Configs` via `Configs.from_parserinfo` (mapping `JUMP`, `PERTAIN`, `UTCZONE`, `TZOFFSET`, 1-based `MONTHS`, Monday-0 `WEEKDAYS`, `HMS`, and `AMPM`; `None` skips a table, and IANA regions register separately via `add_tzone`):

(parserinfo-import-day-first)=
```python
from dateutil.parser import parserinfo
from rstimes import Configs, parse_str
info = parserinfo(dayfirst=True)
rules = Configs.from_parserinfo(info)
value = parse_str("01/02/2024", cfg=rules)
print(value.date())
```

**Output**

```text
2024-02-01
```

---

## Read integer epoch ticks (`parse_to_epoch`) and Unix milliseconds

Use `parse_to_epoch` to convert numbers, text, or native timestamps into Python `int` ticks in `"s"`, `"ms"`, `"us"`, or `"ns"` (pass `input_unit` for non-second raw numbers; coarser output units floor toward negative infinity, and years extend well beyond `1..9999` without a `datetime` range limit; coordinates exceeding internal limits raise `OverflowError`):

(parse-numeric-seconds-to-ms)=
```python
from rstimes import parse_to_epoch
milliseconds = parse_to_epoch(1, unit="ms")
print(milliseconds)
```

**Output**

```text
1000
```

(parse-exact-nanosecond-tick)=
```python
from rstimes import parse_to_epoch
text = "1970-01-01T00:00:00.123456789Z"
nanoseconds = parse_to_epoch(text, unit="ns")
print(nanoseconds)
```

**Output**

```text
123456789
```

### Read nanoseconds from pandas `Timestamp` and 1-element Polars `Series`

Native scalars carry their own declared unit (`input_unit` applies only to raw numbers). Passing a pandas `Timestamp` or a single-element non-null Polars `Datetime` `Series` to `parse_to_epoch` keeps full nanosecond precision (`parse(...)` accepts `pandas.Timestamp` but rejects Polars `Series` with `TypeError`):

(parser-read-pandas-nanoseconds)=
```python
import pandas as pd
from rstimes import parse_to_epoch
stamp = pd.Timestamp(123, unit="ns", tz="UTC")
ticks = parse_to_epoch(stamp, unit="ns")
print(ticks)
```

**Output**

```text
123
```

(parser-read-polars-datetime-ticks)=
```python
import polars as pl
from rstimes import parse_to_epoch
dtype = pl.Datetime("ns", "UTC")
column = pl.Series("event", [123], dtype=dtype)
ticks = parse_to_epoch(column, unit="ns")
print(ticks)
```

**Output**

```text
123
```

`pd.NaT`, a `null` Polars value, or a Polars `Series` of length != 1 raises `ValueError`; a non-`Datetime` Series raises `TypeError`. Aware `datetime` inputs call their real `utcoffset()`, propagating custom `tzinfo` exceptions unchanged.

### Narrow UTC Unix millisecond helpers (`to_unix_ms` / `from_unix_ms`)

`to_unix_ms` floors an aware `datetime` (including `Pydt`) to an exact Python `int` Unix millisecond (naive inputs raise `ValueError`). `from_unix_ms` converts an integer Unix millisecond (accepting `int` and `__index__` objects, including NumPy integers and scalar 0D integer arrays, read once) in `[-62135596800000, 253402300799999]` (UTC years `1..9999`) to a **UTC-aware standard `datetime.datetime`** (not `Pydt`). Booleans, floats (including `1.0`), strings, and binary buffers raise `TypeError`, and out-of-range ticks raise `OverflowError`; use `parse_to_epoch` for wider ranges or other units:

(unix-ms-floor-negative-fraction)=
```python
from datetime import datetime, timezone
from rstimes import to_unix_ms
value = datetime(1969, 12, 31, 23, 59, 59, 999999, tzinfo=timezone.utc)
milliseconds = to_unix_ms(value)
print(milliseconds)
```

**Output**

```text
-1
```

(unix-ms-restore-utc-datetime)=
```python
from rstimes import from_unix_ms
value = from_unix_ms(-1)
print(value.isoformat())
```

**Output**

```text
1969-12-31T23:59:59.999000+00:00
```

---

## Parse integers and decimals from text

Use `parse_to_integer` for signed 128-bit integers (`-2**127` through `2**127 - 1`) and `parse_to_float` for IEEE-754 `float` values (preserving `-0.0` and scientific notation such as `1.25e-3`). Default `strict=True` requires a complete numeric token with no surrounding text or whitespace; pass `strict=False` to skip a non-numeric prefix and extract the first contiguous number:

(numeric-grouped-integer)=
```python
from rstimes import parse_to_integer
quantity = parse_to_integer("1,234,567", allow_grouping=True)
print(quantity)
```

**Output**

```text
1234567
```

(numeric-extract-decimal-amount)=
```python
from rstimes import parse_to_float
amount = parse_to_float("EUR 1.234,56", strict=False, allow_grouping=True)
print(amount)
```

**Output**

```text
1234.56
```

With `allow_grouping=True`, floats treat a single comma or dot as a decimal point while integers treat it as a thousands separator:

(numeric-float-single-decimal)=
```python
from rstimes.parser import parse_to_float
value = parse_to_float("1,234", allow_grouping=True)
print(value)
```

**Output**

```text
1.234
```

| Token (`allow_grouping=True`) | `parse_to_integer` | `parse_to_float` |
| --- | --- | --- |
| `"1,234"` | `1234` | `1.234` |
| `"1,234,567"` | `1234567` | `1234567.0` |
| `"1.234,56"` | `ValueError` | `1234.56` |

Malformed grouping (groups other than 3 digits after the leading 1–3 digits) raises `ValueError` in both strict and loose modes, and out-of-range values raise `OverflowError`:

(numeric-invalid-integer-groups)=
```python
from rstimes import parse_to_integer
try:
    parse_to_integer("1,23,456", strict=False, allow_grouping=True)
except ValueError as error:
    print(type(error).__name__)
```

**Output**

```text
ValueError
```

---

## Error routing across parsing functions

| Failure cause | Exception | Next step |
| --- | --- | --- |
| Invalid `strptime` format (`%G` without `%V`, `%G` with `%j`) | `ValueError` (at compile time) | Fix the format string before parsing. |
| Unparseable date text, missing required date parts, `strict=True` conflict, or unregistered/unavailable IANA timezone (under `ignoretz=False`) | `ParseError` (subclass of `ValueError`) | Catch `ParseError` before `ValueError`, inspect the message preview, register the zone via `cfg.add_tzone(...)`, or supply `default` / `Configs`. |
| Valid date outside `1..9999` for `datetime`/`Pydt` (`parse_str("0000-01-01")`) or coordinate overflow in `parse_to_epoch` / `from_unix_ms` | `OverflowError` | Use `parse_to_epoch` (for wide years) or a wide `Pddt`/`Pldt` column instead of narrow `datetime`/`Pydt`. |
| Nonexistent regional DST wall clock when a registered zone (`cfg.add_tzone(...)`) is kept with `ignoretz=False` and `dtclass=Pydt` | `ValueError` | Resolve the wall time, or parse into a column with a DST `nonexistent` policy. |
| Exception raised inside a custom `dtclass` callable or custom `tzinfo.utcoffset()` | Original exception unchanged | Handle or fix the callback directly. |

For full signatures and defaults, see the [Parser API reference](../api/reference/rstimes/parser/index.rst) and [Configure parsing rules](configs.md).
