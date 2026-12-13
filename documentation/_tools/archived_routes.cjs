const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

function archivedRoutes(root, version) {
  const read = file => JSON.parse(fs.readFileSync(path.join(root, version, file), "utf8"));
  const coverage = read("verification/coverage.json");
  assert.equal(coverage.version, version);
  const cases = version === "1.0.0" ? null : read("verification/receivers.json").cases;
  const rows = new Map(coverage.records.map(row => [row.path, row]));
  return entry => {
    const row = rows.get(entry);
    assert.ok(row, version + " missing " + entry);
    const link = row.rendered_example_links.find(item => !cases || row.reader_witnesses.includes(item.id));
    assert.ok(link, version + " missing visible example for " + entry);
    const evidence = row.evidence.find(item => item.example === link.id && item.verified);
    assert.ok(evidence);
    const receipt = read(cases ? cases[link.id].report : evidence.report);
    const group = receipt.groups.find(item => item.id === link.id);
    assert.equal(receipt.page, link.page);
    assert.equal(group.status, "pass");
    assert.equal(typeof group.expected_output, "string");
    if (cases) assert.equal(cases[link.id].example_link, link.href);
    return { row, id: link.id, example: link, output: group.expected_output };
  };
}

module.exports = archivedRoutes;
