const assert = require("node:assert/strict");
const archivedRoutes = require("./archived_routes.cjs");
for (const version of ["1.0.0", "1.1.0", "1.1.1", "1.1.2", "1.2.0"]) {
  const route = archivedRoutes(process.argv[2], version);
  const entries = ["polars.Expr.pldt.as_unit", "polars.Series.pldt.as_unit", "rstimes.Pldt.__sub__",
    "rstimes.Pldt.diff", "rstimes.Pldt.name", "rstimes.Pldt.scatter", "rstimes.Pydt.ctime"];
  if (version !== "1.0.0") entries.push("rstimes.errors.DependencyWarning");
  for (const entry of entries) assert.equal(route(entry).row.path, entry);
  assert.throws(() => route("no.such.entry"));
  console.log(version, entries.length);
}
