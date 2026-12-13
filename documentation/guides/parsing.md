# Parse dates, epochs, and numbers

Choose the parser function based on the input you have and the output type you want:

| Function | Accepted input | Default result |
| --- | --- | --- |
| `parse_str` | One date/time `str` | Standard Python `datetime` (microsecond precision), a `datetime` subclass via `dtclass`, or `datetime \| None` from a `dtclass` callable |
| `parse` | Strings, `date`, `datetime`, epoch numbers, `np.datetime64`, or `pd.Timestamp` (rejects Polars `Series` with `TypeError`) | Standard Python `datetime` (reusing exact `datetime` inputs), a `datetime` subclass via `dtclass`, or `datetime \| None` from a `dtclass` callable |
| `parse_to_epoch` | Any scalar accepted by `parse`, plus a 1-element non-null Polars `Datetime` `Series` | Python `int` ticks in `"s"`, `"ms"`, `"us"`, or `"ns"` |
| `to_unix_ms` / `from_unix_ms` | Aware `datetime` ↔ Python `int` Unix milliseconds | Python `int` ↔ UTC `datetime` (years 1–9999) |
| `parse_to_integer` / `parse_to_float` | Numeric text (`str`), with optional grouping or prefix scan | Standard Python `int` or `float` |

For batch column parsing, use [Pddt](pddt.md), [Pldt](pldt.md), or [Polars expressions](expressions.md).

---

## Parse a date string or scalar date

Use `parse_str` when your input is always text, or `parse` when it may already be a `date`, `datetime`, epoch number, or native timestamp.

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

Passing a Python `date` to `parse` returns a naive `datetime` at midnight (`00:00:00`); an existing `datetime` keeps any timezone already attached to it:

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

Pass a `datetime` subclass to `dtclass` to construct that subclass directly instead of a plain `datetime`:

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

You can also pass any callable as `dtclass` to receive the parsed keyword fields (`year`, `month`, `day`, `hour`, `minute`, `second`, `microsecond`, `tzinfo`, `fold`). The callable **must return a `datetime` (or `datetime` subclass) or `None`**—returning any other type (such as `str` or `int`) raises `TypeError` (`must be a datetime or None`), and any exception raised by the callable propagates unchanged:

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

When input text omits date fields (such as a time-only string) or uses a two-digit year, pass a complete `date` or `datetime` as `default`:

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

A `datetime` `default` can also provide `fold`; clock fields and timezones come from the parsed text. Native date inputs ignore unused text defaults. For ambiguous numeric dates (`01/02/2024`), explicit `yearfirst` and `dayfirst` flags override `Configs` (defaults: `yearfirst=True`, `dayfirst=False`; see [Configure parsing rules](configs.md)).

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

`parse_str` and text `parse` default to `ignoretz=True` (keeping the wall clock as a naive `datetime`), whereas `parse_to_epoch` defaults to `ignoretz=False` (resolving the instant). Pass `ignoretz=False` to preserve an explicit offset or registered zone:

(parse-keep-explicit-offset)=
```python
from rstimes import parse_str

value = parse_str(
    "1970-01-01 08:00+08:00", ignoretz=False
)
print(value.isoformat())
```

**Output**

```text
1970-01-01T08:00:00+08:00
```

Register custom named offsets or exact IANA regions in [Configs](configs.md).

---

## Match explicit formats and ISO 8601 strings

When every string follows one known format, use `Pydt.strptime`. It consumes the full fractional second and keeps microsecond precision:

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

For compact or extended ISO 8601 strings—including week dates such as `"2024-W09-4"`—use `Pydt.fromisoformat`:

(parse-compact-iso-clock)=
```python
from rstimes import Pydt

value = Pydt.fromisoformat(
    "2024-01-02T103000-0430"
)
print(value.isoformat())
```

**Output**

```text
2024-01-02T10:30:00-04:30
```

The general parser's `isoformat=True` tries ISO 8601 first and falls back to the general grammar if needed.

### Import a `dateutil.parser.parserinfo` vocabulary

With the optional [dateutil extra](../getting-started/install.md) installed, convert a `dateutil` `parserinfo` instance into an independent `Configs` object via `Configs.from_parserinfo`:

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

`from_parserinfo` maps `JUMP` → `jump`, `PERTAIN` → `pertain`, `UTCZONE` → `utc`, `TZOFFSET` → `tzoffset`, `MONTHS` → `month` (1-based), `WEEKDAYS` → `weekday` (Monday = 0), `HMS` → `hms`, and `AMPM` → `ampm`. Setting any table to `None` skips it; register IANA regions separately with `add_tzone`.

---

## Read integer epoch ticks (`parse_to_epoch`) and Unix milliseconds

Use `parse_to_epoch` to turn numbers, text, or native timestamps into exact Python `int` ticks in `"s"`, `"ms"`, `"us"`, or `"ns"`:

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

Use `input_unit` when numeric inputs are already in a unit other than seconds. Coarser output units floor toward negative infinity, and `parse_to_epoch` supports years well beyond Python `datetime`'s 1–9999 limit.

### Read nanoseconds from pandas `Timestamp` and 1-element Polars `Series`

Native date scalars carry their own declared unit (`input_unit` only applies to raw numbers). Passing a pandas `Timestamp` or a single-element non-null Polars `Datetime` `Series` to `parse_to_epoch` preserves full nanosecond precision (`parse(...)` accepts `pandas.Timestamp`, but rejects Polars `Series` with `TypeError`):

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

A missing `pd.NaT`, a `null` Polars value, or a Polars `Series` whose length is not 1 raises `ValueError`; a non-`Datetime` Series raises `TypeError`. Aware `datetime` inputs use their real `utcoffset()`, and any exception from a custom `tzinfo` callback propagates unchanged.

### Narrow UTC Unix millisecond helpers (`to_unix_ms` / `from_unix_ms`)

Use `to_unix_ms` to floor an aware `datetime` to an integer Unix millisecond (naive inputs raise `ValueError`), and `from_unix_ms` to convert a Python `int` in `[-62135596800000, 253402300799999]` (years 1–9999 UTC) into a UTC `datetime`:

(unix-ms-floor-negative-fraction)=
```python
from datetime import datetime, timezone

from rstimes import to_unix_ms

value = datetime(
    1969, 12, 31, 23, 59, 59, 999999,
    tzinfo=timezone.utc,
)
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

`from_unix_ms` accepts only a Python `int` (rejecting `bool`, `float`, numeric strings, and NumPy integers with `TypeError`, and out-of-range ticks with `OverflowError`). Use `parse_to_epoch` when you need wider input types or other units.

---

## Parse integers and decimals from text

Use `parse_to_integer` for signed 128-bit integers (`-2**127` through `2**127 - 1`) and `parse_to_float` for IEEE-754 `float` values (preserving `-0.0` and scientific notation such as `1.25e-3`):

(numeric-grouped-integer)=
```python
from rstimes import parse_to_integer

quantity = parse_to_integer(
    "1,234,567", allow_grouping=True
)
print(quantity)
```

**Output**

```text
1234567
```

By default, `strict=True` requires a complete numeric token with no surrounding text or whitespace. Pass `strict=False` to scan past a non-numeric prefix and extract the first contiguous number:

(numeric-extract-decimal-amount)=
```python
from rstimes import parse_to_float

amount = parse_to_float(
    "EUR 1.234,56", strict=False,
    allow_grouping=True,
)
print(amount)
```

**Output**

```text
1234.56
```

When `allow_grouping=True`, a single separator behaves differently for integers versus floats—floats treat a single comma or dot as a decimal point, while integers treat it as a thousands separator:

(numeric-float-single-decimal)=
```python
from rstimes.parser import parse_to_float

value = parse_to_float(
    "1,234", allow_grouping=True
)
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

Malformed grouping (groups other than 3 digits after the leading 1–3 digits) raises `ValueError` in both strict and loose modes, and values outside the finite output range raise `OverflowError`:

(numeric-invalid-integer-groups)=
```python
from rstimes import parse_to_integer

try:
    parse_to_integer(
        "1,23,456", strict=False,
        allow_grouping=True,
    )
except ValueError as error:
    print(type(error).__name__)
```

**Output**

```text
ValueError
```

For full signatures and parameter defaults, see the [Parser API reference](../api/reference/rstimes/parser/index.rst) and [Configure parsing rules](configs.md).
