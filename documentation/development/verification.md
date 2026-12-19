# Documentation verification evidence

These machine-readable receipts bind the rsTimes `1.2.0` documentation site to the exact installed wheel, native extension SHA-256, extracted stubs, and live example executions.

- <a href="../verification/coverage.csv">Full entry, scenario, page, example, environment, and evidence table (CSV)</a>
- <a href="../verification/coverage.json">Full coverage table (JSON)</a>
- <a href="../verification/receivers.json">Observed receivers, actions, and receipts by example ID</a>
- <a href="../verification/execution-counts.json">Successful worker records and registered case/profile combinations</a>
- <a href="../_meta/build.json">Documented product version, commit, wheel identities, and build context</a>
- <a href="../../_meta/files.json">Checksums of published site files</a>

## 12-lane verification pipeline (`documentation.yml`)

The English documentation workflow verifies the `1.2.0` wheel across 12 distinct lanes:

- **Execution profiles**: `full`, `core`, `polars-only`, `pandas2`, `current`, `nogil314`, `nogil315` (with `MACOSX_DEPLOYMENT_TARGET="11.0"` on macOS), `optional-exports`, `public-install`, and `windows-full` run every applicable visible Python block and `_checks/` contract group in isolated `-I -B` subprocesses outside the source tree.
- **Inventory-only profiles**: two additional lanes (`inventory314` and `inventory315`; `inventory312` was removed when Python 3.12 support ended) verify public API projections across platform/ABI targets without duplicating example runs.
- **Hybrid wheel extraction (`_wheel_ast.py` & `extract_stubs.py`)**: builds the AutoAPI and namespace `.pyi` stubs directly from the verified installed wheel (combining inline `.py` annotations and `.pyi` stubs without importing a source checkout).

## Dual-sided H5 expression evidence and deep-link closure

- **Receiver observation & H5 Expr gate**: `observe_receivers.py` instruments every registered example to verify the real receiver (`Pydt`, `Pddt`, `Pldt`, `Series.pldt`, `Expr.pldt`) and actual execution effects. Every registered Python `Expr.pldt.*` example must construct its expression visibly and pass `collect_schema()`, eager `select()`, and lazy `collect()` on that same visible expression (`receiver_evidence.require_registered_expressions` and `check_coverage.expression_problems`).
- **56 in-wheel deep-link targets (174 occurrences) + 2 `page_only` targets**: `deeplinks.py` scans the installed wheel's `.py`/`.pyi` docstrings against the dynamically loaded `deeplink-{version}-contract.json` (`deeplink-1.2.0-contract.json` for `1.2.0`, binding all 174 occurrences across the 56 in-wheel targets) and validates both the 56 in-wheel targets and the 2 `page_only` targets for unique default-visible HTML anchors and matching observed receivers.
- **506 host member index entries & regional ISO checks**: `render_host_index.py` generates `api/host-pandas-index.rst` (180 entries) and `api/host-polars-index.rst` (326 entries) from `_data/host-index.json`, while `check_regional_raises.py` and `check_reader_copy.py` verify `isocalendar()` `Int64`/`UInt32` schemas, regional timezone `OverflowError`/`ComputeError` documentation, and rendered API copy hygiene.

## Version retention and report checksums

Publishing `1.2.0` retains the historical documentation trees and machine receipts for **`1.0.0`**, **`1.1.0`**, **`1.1.1`**, and **`1.1.2`** untouched alongside the new version (four historical archives plus current `1.2.0`, five versions total).

Use the hash matching the exact file you downloaded:

- `report_sha256`: checksum of the sanitized report published on this site (generic package path, compact transcript).
- `ci_report_sha256`: checksum of the sanitized report member inside the GitHub Actions producer ZIP.
- `original_report_sha256`: checksum of the raw worker report before export.

Local preview builds mark local receipts with `report_origin` and `local_report_sha256`, and retain historical producer hashes when reusing matching Actions receipts. Verified release distributions and checksums are published with the [1.2.0 release](https://github.com/AresJef/rsTimes/releases/tag/v1.2.0); performance receipts are attached only when a release carries certified performance claims for that version. For local build commands, see [development and documentation maintenance](index.md).
