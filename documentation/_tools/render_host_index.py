"""Generate searchable host entries in the Sphinx build copy."""
from collections import Counter
import json
from pathlib import Path


def render(doc):
    data = json.loads((doc / "_data/host-index.json").read_text())
    rows = data["entries"]
    paths = {row["path"] for row in rows}
    if len(paths) != 506 or len(rows) != len(paths) or Counter(r["owner"] for r in rows) != data["owner_counts"]:
        raise ValueError("Host index paths or owners changed")
    coverage = json.loads((doc / "_data/coverage.json").read_text())["entries"]
    expected = {row["path"] for row in coverage if row["page"].endswith(("-reference", "-index")) and row["page"].startswith(("api/inherited-", "api/host-"))
                or row["path"] == "rstimes.Pldt.__rmatmul__"}
    if expected != paths:
        raise ValueError("Host index differs from the covered paths")
    for host, prefix in (("pandas", "rstimes.Pddt"), ("polars", "rstimes.Pldt")):
        title = f"{host} member index"
        lines = [title, "=" * len(title), ""]
        for row in rows:
            if not set(data["required_fields"]) <= row.keys():
                raise ValueError(row["path"])
            if not row["path"].startswith(prefix):
                continue
            lines.extend([f".. py:{row['role']}:: {row['path']}{row['signature']}", "",
                          "   " + row["description"], ""])
            if row["host_doc_url"]:
                lines.extend([f"   `Provider documentation <{row['host_doc_url']}>`__.", ""])
        (doc / "api" / f"host-{host}-index.rst").write_text("\n".join(lines))


if __name__ == "__main__":
    import sys
    render(Path(sys.argv[1]))
