# Type-check rsTimes with Pyright

rsTimes `1.2.0` ships PEP 561 type information (inline annotations on `Pydt`, `Pddt`, and `errors`, plus explicit `.pyi` stubs for `Delta`, `Parser`/`Configs`, and `Pldt`) and uses **Pyright 1.1.414** as its only Python type checker. Always point Pyright at the same Python interpreter where your `rsTimes` wheel is installed.

## Scalar compatibility and conceptual types

Where docstrings and user guides write conceptual scalar types (`int`, `int | float`, `bool`, `str`), rsTimes-owned scalar parameters in the runtime and shipped `.pyi` stubs generally also accept compatible NumPy scalars (`numpy.integer`, `numpy.floating`, `numpy.bool_`), Python index-protocol integers (`SupportsIndex`), and real `str` subclasses (reading native stored string content directly). Numeric parameters always reject `bool` and `numpy.bool_`. Exact acceptance is governed per parameter by the shipped `.pyi` stubs and inline annotations (for example, `Pldt.__array__(copy=...)` accepts only `bool | None`, not `numpy.bool_`).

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

Without pandas or its stubs, Pyright 1.1.414 can miss invalid `int` / `numpy.timedelta64` arguments on those methods. To check the complete union without adding pandas to your runtime environment, install `pandas-stubs==3.0.5.260914` into a separate static-only directory (`pip install --no-deps --target /path/to/static-stubs pandas-stubs==3.0.5.260914`) and add it to `extraPaths` in `pyrightconfig.json`. Keep that directory out of `sys.path` at runtime.

## Units, `DatetimeLike`, and single-source `.pyi` generation

- `Pddt.as_unit()` accepts `"s"`, `"ms"`, `"us"`, or `"ns"` (unknown strings raise `ValueError`); `Pldt`, `Series.pldt`, and `Expr.pldt` use the three Polars unit literals (`"ms"`, `"us"`, `"ns"`).
- `Delta.__array_priority__` is a float class attribute (`1000.0`) used by NumPy dispatch negotiation.
- Use `rstimes.pydt.DatetimeLike` (under `if TYPE_CHECKING:`) when annotating scalar date inputs.
- In rsTimes `1.2.0`, `src/rstimes/pldt.pyi` is generated from single-source templates in `tools/stubs/` and checked against runtime signature projections of `Pldt`, `Series.pldt`, and `Expr.pldt` via `tools/generate_pldt_stubs.py --check`, while `tools/check_typing.py` verifies `verifytypes --ignoreexternal`, 18 Pyright fixtures, and bidirectional `_native.pyi` FFI parity.

See the [repository type-checking guide](https://github.com/AresJef/rsTimes/blob/v1.2.0/docs/type-checking.md) for the pinned Pyright setup and full verification gate.
