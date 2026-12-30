# Type-check rsTimes with Pyright

`rsTimes 2.0.0` ships PEP 561 type information inside the wheel—no separate stubs package is required—and uses **Pyright 1.1.414** as its sole Python type checker. Always point Pyright at the same Python interpreter where your `rsTimes` wheel is installed.

## Shipped `.pyi` stubs and inline annotations

Public signatures and full API documentation live directly in the installed wheel's typing files:

- **Six public `.pyi` stubs**: `__init__.pyi`, `delta.pyi`, `parser.pyi`, `pydt.pyi`, `pddt.pyi`, and `pldt.pyi` are the single source of truth for public signatures and docstrings, while their runtime modules expose synchronized one-line summaries.
- **Inline-typed `errors.py`**: `rstimes.errors` is a pure-Python module with inline annotations and documentation (no `errors.pyi` stub).
- **PEP 561 marker and internal boundary stubs**: `py.typed` advertises package typing to Pyright, while `_native.pyi` (describing the Rust extension boundary) and `_backend_types.pyi` (internal pandas storage typing) stay internal to the package.

## Conceptual types vs runtime input roles

Where guides write conceptual scalar types (`int`, `float`, `bool`, `str`), the shipped `.pyi` stubs declare the exact static unions checked by Pyright, and `rsTimes 2.0.0` enforces ten runtime parameter roles that static typing alone cannot always distinguish:

- **Discrete integer roles** (calendar fields, counts, offsets, precision, microseconds, `from_unix_ms`): statically `SupportsIndex`; at runtime accept Python `int`, objects implementing `__index__` (read once), and scalar 0D integer arrays while rejecting `bool` (even though `bool` subclasses `int` in Python), floats (including `1.0`), `Decimal`, `Fraction`, and binary buffers with `TypeError`.
- **Mixed numeric roles** (`Delta` fixed-ratio units `weeks` through `nanoseconds`, `fromseconds`, `fromtimestamp`, `utcfromtimestamp`, and numeric `parse`/`parse_to_epoch` seconds): accept integers (`__index__`), Python `float`, and supported binary floating-point scalars; reject `bool`, standalone extended-precision floats (such as a `numpy.longdouble` distinct from `float64`), `Decimal`, `Fraction`, complex numbers, binary buffers (`bytes`, `bytearray`, `memoryview`), and `__float__`-only objects with `TypeError`.
- **Bare-tick collections vs `date_range` endpoints**: `Pddt([...], unit=...)`, `Pldt([...], unit=...)`, `Pddt.parse(...)`, and `Pldt.parse(...)` accept integers (`__index__`) and preserve `float("nan")` as missing (`NaT`/`null`), while rejecting non-`NaN` floats (`1.0`, infinities) with `TypeError`. Single `date_range` endpoints (`start` / `end`) treat `None` as omitted, reject non-`NaN` floats with `TypeError`, and reject missing values (`float("nan")`, `NaT`, `pd.NA`) with `ValueError`.
- **Boolean switches and host protocol hooks**: boolean switches accept Python `bool` and NumPy boolean scalars (`Pydt` `fold` also accepts integer `0` or `1`), while string options accept real `str` and `str` subclasses (reading native stored text directly). External host protocol hooks preserve their exact host signature—for example, `Pldt.__array__(copy=...)` accepts only Python `bool | None`.

## Type-check dynamically registered `.pldt` namespaces

Importing `rstimes.pldt` registers `.pldt` on `polars.Series` and `polars.Expr` at runtime. An eager `Pldt` already exposes its declared `.pldt` type, while a static checker sees a plain `polars.Expr` without the dynamically registered attribute. Define a lightweight `Protocol` for the `.pldt` methods your query calls and cast the expression cleanly:

(type-check-registered-expr)=
```python
from typing import Protocol, cast

import polars as pl
import rstimes.pldt

class DateMethods(Protocol):
    def floor(self, freq: str) -> pl.Expr: ...

class DateExpression(Protocol):
    @property
    def pldt(self) -> DateMethods: ...

frame = pl.DataFrame({
    "event": pl.Series([4, None], dtype=pl.Datetime("ns")),
})
source = cast(DateExpression, pl.col("event"))
expr = source.pldt.floor("3ns")
print(frame.lazy().select(expr).collect()["event"].to_physical().to_list())
```

**Output**

```text
[3, None]
```

## Check fixed frequencies without installing pandas at runtime

Temporal `floor`, `round`, and `ceil` live on the registered date namespaces—`Pldt.pldt` (called as `x.pldt.floor(...)` on a `Pldt` instance), `Series.pldt`, and `Expr.pldt`. Calling `x.floor(...)`, `x.round(...)`, or `x.ceil(...)` directly on a `Pldt` instance invokes inherited `polars.Series` numeric methods (passing a frequency string or `timedelta` raises `TypeError`, and `x.round(1)` raises `polars.exceptions.InvalidOperationError` on `Datetime` storage).

On those three date namespaces (`Pldt.pldt`, `Series.pldt`, and `Expr.pldt`), `floor`, `round`, and `ceil` accept frequency strings (such as `"3ns"`) and `datetime.timedelta` in a Polars-only environment, plus pandas `Timedelta` and fixed offsets (`Day`, `Hour`, `Minute`, `Second`, `Milli`, `Micro`, `Nano`) when pandas is present. Passing an `int` or `numpy.timedelta64` to those date-namespace methods raises `TypeError` at runtime.

Without pandas or its stubs, Pyright 1.1.414 can miss invalid `int` or `numpy.timedelta64` arguments on those methods. To check the complete union without adding pandas to your runtime environment, install `pandas-stubs==3.0.5.260914` into a separate static-only directory (`pip install --no-deps --target /path/to/static-stubs pandas-stubs==3.0.5.260914`) and add it to `extraPaths` in `pyrightconfig.json`. Keep that directory out of `sys.path` at runtime.

## Units, `DatetimeLike`, and single-source `.pyi` verification

- `Pddt.as_unit()` accepts `"s"`, `"ms"`, `"us"`, or `"ns"` (unknown strings raise `ValueError`); `Pldt`, `Series.pldt`, and `Expr.pldt` use the three Polars unit literals (`"ms"`, `"us"`, `"ns"`).
- `Delta.__array_priority__` is a float class attribute (`1000.0`) used by NumPy dispatch negotiation.
- Use `rstimes.pydt.DatetimeLike` (under `if TYPE_CHECKING:`) when annotating scalar date inputs.
- In `rsTimes 2.0.0`, `src/rstimes/pldt.pyi` is generated from single-source templates in `tools/stubs/` and verified byte-for-byte against runtime projections (`Pldt`, `Series.pldt`, `Expr.pldt`) via `tools/generate_pldt_stubs.py --check`. `tools/check_public_docs.py --strict-standalone-examples` audits public module pairs, exports, summaries, and standalone doctests against the installed wheel, while `tools/check_typing.py` verifies `verifytypes --ignoreexternal`, typing fixtures across Python `3.13`, `3.14`, and `3.15` configurations, and bidirectional `_native.pyi` FFI parity.

See the [repository type-checking guide](https://github.com/AresJef/rsTimes/blob/v2.0.0/docs/type-checking.md) for the pinned Pyright setup and full verification gate.
