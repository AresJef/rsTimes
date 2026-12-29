# Parsing numeric text

Choose the right parser for what your text or number actually contains:

| What you have | Entry point | Result |
|---|---|---|
| Plain numeric text (`"1.234,56"` with `allow_grouping=True`; `"quantity -123 items"` with `strict=False`) | `parse_to_integer` / `parse_to_float` | Python `int` or `float` (never dates) |
| General date or datetime text (`"2024-01-31"`, `"Jan 2, 2024"`) | Scalar: `parse_str` / `parse`; strict ISO only: `Pydt.fromisoformat("2024-01-31")` (non-ISO text raises `ParseError`); columns: `Pddt.parse(["Jan 2, 2024"])` / `Pldt.parse(["Jan 2, 2024"])` | `datetime.datetime`, `Pydt`, `Pddt`, or `Pldt` |
| Integer Unix milliseconds (`1704067200000`) | `from_unix_ms(1704067200000)` (or `to_unix_ms(...)` in reverse) | UTC-aware `datetime.datetime` (not `Pydt`), or Python `int` in reverse |
| Epoch seconds (int or float, e.g. `1.5`) | Scalar: `parse(1.5)` / `Pydt.fromseconds(1.5)` / `Pydt.fromtimestamp(1.5)`; columns: `Pddt.fromseconds([1.5])` or `Pddt.fromseconds(1.5, size=1)` / `Pldt.fromseconds([1.5])` or `Pldt.fromseconds(1.5, size=1)` | `datetime.datetime`, `Pydt`, `Pddt`, or `Pldt` |

`parse_to_integer` and `parse_to_float` are independent Rust utilities for
plain numbers. They do not parse dates, use `Configs`, select a locale, or
change the inputs accepted by `Delta` or the datetime classes. Import them from
`rstimes.parser` or package root:

```python
from rstimes.parser import parse_to_integer, parse_to_float

print(parse_to_integer("9223372036854775808"))
# 9223372036854775808
print(parse_to_float("0.3"))
# 0.3
```

## Whole tokens and extraction

Both functions default to `strict=True`: the complete string must be a single
number, and surrounding whitespace or trailing text raises `ValueError`.
Pass `strict=False` to extract the first contiguous number from surrounding
text. Signs must be adjacent to the numeric part.

```python
from rstimes.parser import parse_to_integer, parse_to_float

print(parse_to_integer("quantity -123 items", strict=False))
# -123
print(parse_to_float("price -12,50 EUR", strict=False))
# -12.5
print(parse_to_float("prefix - abc 12 EUR", strict=False))
# 12.0
print(parse_to_float("12abc34", strict=False))
# 12.0
```

Integer extraction reads digits; it never converts a float and truncates it.
Without grouping, `parse_to_integer("12.5", strict=False)` extracts the text
`12`. Likewise, `.5` contains an extractable integer `5`, while float parsing
returns `0.5`.

Floats accept ASCII decimal and scientific syntax, including `12`, `.5`, `1.`,
`1,25`, and `1.25e-3`. Dot and comma are alternative decimal marks. Without
grouping, a second mark ends a loose fragment: `12.5.6` gives `12.5`. A
complete exponent is consumed; loose `1e+` gives `1.0`, whereas strict mode
rejects the incomplete exponent with `ValueError`. `NaN`, infinity,
hexadecimal, underscores, and non-ASCII digits are not numeric syntax.

## Explicit grouping and type priority

Set `allow_grouping=True` to recognize three-digit grouping. The first integer
group has one to three digits and subsequent groups have exactly three.
Separators must be consistent and occur only in the mantissa's integer part.

| Token | Float with grouping | Integer with grouping |
|---|---:|---:|
| `1.234` | 1.234 | 1234 |
| `1,234` | 1.234 | 1234 |
| `12,345` | 12.345 | 12345 |
| `1,234,567` | 1234567.0 | 1234567 |
| `1.234.567` | 1234567.0 | 1234567 |
| `1.234,56` | 1234.56 | ValueError |
| `1,234.56` | 1234.56 | ValueError |
| `12,34` | 12.34 | ValueError |
| `1,23,456` | ValueError | ValueError |

These are deterministic type rules, not a guess about the writer's locale. A
float with one mark prefers a decimal, even if grouping is also possible.
Repeated identical marks mean integer grouping. With both mark types, the last
is decimal and every preceding group is validated. An integer never accepts a
decimal part.

```python
from rstimes.parser import parse_to_integer, parse_to_float

print(parse_to_float("EUR 1.234,56", strict=False, allow_grouping=True))
# 1234.56
print(parse_to_integer("quantity 1.234 items", strict=False, allow_grouping=True))
# 1234
print(parse_to_float("1,234", allow_grouping=True))
# 1.234
```

Malformed grouped candidates raise `ValueError` in loose mode too: `12,34`
cannot silently become integer `1234`, and `1,23,456` cannot be chopped into a
smaller number. With grouping disabled, strict input containing extra marks is
rejected, while loose input ends at the next disallowed character (for example,
non-grouped loose float `"1.234,56"` extracts `1.234`).

## Types, limits, and error recovery

* **Input type**: `str` or a real `str` subclass. Stored Unicode is read
  directly; custom `__str__`, indexing, and numeric conversion methods are not
  used. Non-string inputs (including `None` and `bytes`) raise `TypeError`.
* **Options**: `strict` and `allow_grouping` are keyword-only, accepting Python
  `bool` and NumPy `bool_`. Numbers, `None`, and arbitrary truthy objects raise
  `TypeError`.
* **Whole-string vs. loose failure (`ValueError`)**: Empty or digit-free input
  raises `ValueError` (absence of a number is not zero). In default strict
  mode, surrounding spaces or trailing text also raise `ValueError`—strip
  whitespace first or pass `strict=False` when extracting from prose.
* **Integer range (`OverflowError`)**: Integer results are Python `int`,
  bounded to `-2**127 .. 2**127 - 1`. Values outside this interval raise
  `OverflowError` in both strict and loose modes; they are never wrapped or
  clipped. Use `parse_to_float` if a binary64 approximation is acceptable, or
  Python's `int()` for unbounded exact decimal strings.
* **Float range (`OverflowError`)**: Float results use correctly rounded
  binary64 conversion. Signed zero and ordinary underflow are preserved; text
  above finite binary64 capacity raises `OverflowError`. Large integer text is
  converted as float directly without a 64/128-bit integer accumulator that
  could wrap first. A validated decimal without an exponent and with at most 15
  mantissa digits can use an exact integer divided once by an exact power of
  ten; longer mantissas and exponents use Rust's standard conversion.
* **Diagnostics**: Failures name the public entry, argument, and a bounded safe
  preview. Reliable numeric positions are Unicode code-point indices, not UTF-8
  byte offsets.

```python
from rstimes.parser import parse_to_integer

# Strict mode rejects trailing text; pass strict=False to extract from prose
try:
    parse_to_integer("12 items")
except ValueError:
    print(parse_to_integer("12 items", strict=False))
# 12

# Integers outside -2**127 .. 2**127 - 1 raise OverflowError
try:
    parse_to_integer(str(2**127))
except OverflowError as exc:
    print(type(exc).__name__)
# OverflowError
```

These functions add no required or optional Python dependency beyond the
package's existing dependency contract. Currency symbols are only surrounding
text in loose mode; no exchange-rate, locale, or currency-rounding operations
are performed.

## Float epoch seconds

`parse`, `Pydt.fromseconds`, and floating-point `default` values use the same
conversion for epoch seconds. The shared `float_epoch_nanos` rule scales the
fractional seconds to nanoseconds, rounds down, and combines them with the
whole seconds; the result is then rounded down to the earlier microsecond. A
float `default` uses the date of that projected value to fill missing calendar
fields.

```python
from datetime import datetime
from rstimes import Pydt, parse, parse_str

print(parse(0.99999996) == datetime(1970, 1, 1, 0, 0, 0, 999999))
# True
print(Pydt.fromseconds(-1e-9) == datetime(1969, 12, 31, 23, 59, 59, 999999))
# True
print(parse_str("12:30", default=-9.9e-7) == datetime(1969, 12, 31, 12, 30))
# True
print(parse_str("12:30", default=86399.99999996) == datetime(1970, 1, 1, 12, 30))
# True
```

`NaN` raises `ValueError`. Infinity, arithmetic overflow, and epochs outside
the supported output calendar raise `OverflowError`.

`float_epoch_nanos` converts an already accepted floating-point value. Each
entry decides which inputs qualify. [`Pydt.fromtimestamp` and
`Pydt.utcfromtimestamp`](../src/rstimes/pydt.pyi) take POSIX seconds and round
once to the nearest microsecond, with ties to even. For example,
`Pydt.utcfromtimestamp(-1e-9)` returns midnight UTC on `1970-01-01`.

Both factories accept integers, valid `__index__` objects, Python `float`, and
supported binary floating-point scalars. They reject booleans, strings, binary
buffers, `Decimal`, `Fraction`, and objects offering only `__float__`. See the
[parameter standard](decisions/param-type-standard-20261226.md) for input roles
and the [exception standard](decisions/exception-standard-20261226.md) for
failure types and callback errors.
