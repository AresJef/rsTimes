# API reference

Find exact signatures, parameters, return types, and raised exceptions for every public `rsTimes` class, function, namespace, and host protocol extracted from the installed `2.0.0` wheel. Follow an example link on any entry to jump straight to a runnable snippet.

<div class="rstimes-filter-bar">
  <input type="search" data-filter-input placeholder="Filter API reference by module, class, namespace, or task (e.g. Pldt, Expr, pandas, errors)..." aria-label="Filter API reference entries">
</div>

## Browse by surface

<table class="table">
  <thead>
    <tr>
      <th>Surface</th>
      <th>What it covers</th>
      <th>Reference</th>
    </tr>
  </thead>
  <tbody>
    <tr data-filter-row>
      <td><code>rstimes</code></td>
      <td>Top-level exports: <code>Delta</code>, <code>Configs</code>, <code>parse</code>, <code>parse_str</code>, <code>parse_to_epoch</code>, <code>parse_to_integer</code>, <code>parse_to_float</code>, <code>to_unix_ms</code>, <code>from_unix_ms</code>, <code>Pydt</code>, <code>Pddt</code>, <code>Pldt</code>.</td>
      <td><a href="reference/rstimes/index.html">Package root</a></td>
    </tr>
    <tr data-filter-row>
      <td><code>rstimes.delta</code> · <code>Delta</code></td>
      <td>Immutable calendar and clock shifts, fixed-duration conversions, and date arithmetic.</td>
      <td><a href="reference/rstimes/delta/index.html">Delta reference</a></td>
    </tr>
    <tr data-filter-row>
      <td><code>rstimes.parser</code> · <code>Configs</code>, <code>parse*</code></td>
      <td>Date and numeric text parsing (<code>parse</code>, <code>parse_str</code>, <code>parse_to_epoch</code>, <code>parse_to_integer</code>, <code>parse_to_float</code>), custom vocabularies, timezone aliases, and <code>dateutil</code> adapters.</td>
      <td><a href="reference/rstimes/parser/index.html">Parser &amp; Configs reference</a></td>
    </tr>
    <tr data-filter-row>
      <td><code>rstimes.pydt</code> · <code>Pydt</code></td>
      <td>Scalar <code>datetime.datetime</code> subclass with calendar moves, period boundaries, and timezone helpers.</td>
      <td><a href="reference/rstimes/pydt/index.html">Pydt reference</a></td>
    </tr>
    <tr data-filter-row>
      <td><code>rstimes.pddt</code> · <code>Pddt</code></td>
      <td><code>pandas.DatetimeIndex</code> subclass with fixed <code>s</code>/<code>ms</code>/<code>us</code>/<code>ns</code> units, ranges, and calendar operations.</td>
      <td><a href="reference/rstimes/pddt/index.html">Pddt reference</a></td>
    </tr>
    <tr data-filter-row>
      <td><code>rstimes.pldt</code> · <code>Pldt</code></td>
      <td><code>polars.Series</code> subclass with <code>ms</code>/<code>us</code>/<code>ns</code> units, independent <code>null</code> validity, and checked exports.</td>
      <td><a href="reference/rstimes/pldt/index.html">Pldt reference</a></td>
    </tr>
    <tr data-filter-row>
      <td><code>Pddt.pddt</code> &amp; <code>Pldt.pldt</code></td>
      <td>Date-field replacement on <code>Pddt</code> and the registered Polars <code>Series.pldt</code> / <code>Expr.pldt</code> date namespaces.</td>
      <td><a href="namespaces.html">Date namespaces</a></td>
    </tr>
    <tr data-filter-row>
      <td><code>Series.pldt</code></td>
      <td>Registered Polars <code>Series</code> date namespace (returns eager <code>Pldt</code>, Polars columns, arrays, or metadata).</td>
      <td><a href="polars-series.html">Series.pldt reference</a></td>
    </tr>
    <tr data-filter-row>
      <td><code>Expr.pldt</code></td>
      <td>Registered Polars <code>Expr</code> date namespace for lazy DataFrame and LazyFrame queries.</td>
      <td><a href="polars-expressions.html">Expr.pldt reference</a></td>
    </tr>
    <tr data-filter-row>
      <td><code>rstimes.errors</code></td>
      <td><code>RstimesError</code>, <code>ParseError</code>, <code>ConfigError</code>, <code>DependencyWarning</code>, standard Python exceptions, and Polars <code>ComputeError</code> rules.</td>
      <td><a href="errors.html">Errors &amp; protocols</a></td>
    </tr>
    <tr data-filter-row>
      <td>Python host protocols</td>
      <td>Library overrides and inherited Python <code>datetime</code>/<code>object</code>/array-dispatch protocols on <code>Pydt</code>, <code>Delta</code>, <code>Configs</code>, and <code>Pddt</code>.</td>
      <td><a href="host-python.html">Python host protocols</a></td>
    </tr>
    <tr data-filter-row>
      <td>pandas host differences</td>
      <td>Where <code>Pddt</code> preserves its subclass and unit vs where pandas delegation returns a plain <code>DatetimeIndex</code>.</td>
      <td><a href="host-pandas.html">pandas host differences</a> · <a href="host-pandas-index.html">pandas member index</a></td>
    </tr>
    <tr data-filter-row>
      <td>Polars host differences</td>
      <td>How <code>Pldt</code> interacts with inherited <code>polars.Series</code> methods, native <code>.dt</code>, <code>.ext</code>, SQL, Arrow, and optional exports.</td>
      <td><a href="host-polars.html">Polars host differences</a> · <a href="host-polars-index.html">Polars member index</a></td>
    </tr>
  </tbody>
</table>

```{toctree}
:maxdepth: 1
:caption: Modules and namespaces

reference/rstimes/index
namespaces
polars-series
polars-expressions
errors
```

```{toctree}
:maxdepth: 1
:caption: Host containers and member indexes

host-python
host-pandas
host-pandas-index
host-polars
host-polars-index
```
