# Documentation verification evidence

These machine-readable receipts bind the `rsTimes 2.0.0` documentation site to the exact installed wheel, native extension SHA-256, extracted stubs, and live example executions.

- <a href="../verification/coverage.csv">Full entry, scenario, page, example, environment, and evidence table (CSV)</a>
- <a href="../verification/coverage.json">Full coverage table (JSON)</a>
- <a href="../verification/receivers.json">Observed receivers, actions, and receipts by example ID</a>
- <a href="../verification/execution-counts.json">Successful worker records and registered case/profile combinations</a>
- <a href="../_meta/build.json">Documented product version, commit, wheel identities, and build context</a>
- <a href="../../_meta/files.json">Checksums of published site files</a>

## Local candidate rehearsal vs 12-lane CI matrix

Documentation verification separates local pre-release rehearsal from the full remote CI gate:

- **Local `candidate` rehearsal**: binds a local candidate wheel in isolated directories and may pass `--allow-candidate --defer-profile windows-full` to `check_coverage.py` when running on a non-Windows host. Local rehearsals produce `acceptance: "preview"` and `publication_authorized_by_this_result: false` and cannot authorize public deployment.
- **Remote 12-lane CI gate (`documentation.yml`)**: verifies all **10 execution profiles** (`full`, `core`, `polars-only`, `pandas2`, `current`, `nogil314`, `nogil315` with `MACOSX_DEPLOYMENT_TARGET="11.0"` on macOS, `optional-exports`, `public-install`, and `windows-full`) plus **2 inventory-only profiles** (`inventory314` and `inventory315`) in isolated `-I -B` subprocesses outside the source tree. Production publication requires zero deferred profiles (`pending_entries == 0`, `pending_case_profiles == []`) and `publication_authorized_by_this_result: true`.

## Wheel stub extraction and public docs audit

- **8 in-wheel `.pyi` stub files + inline `errors.py`**: `bind_release.py` hashes all 8 `.pyi` files inside the installed wheel (`__init__.pyi`, `delta.pyi`, `parser.pyi`, `pydt.pyi`, `pddt.pyi`, `pldt.pyi`, `_native.pyi`, and `_backend_types.pyi`, alongside `py.typed` and inline-typed `errors.py`) against `_data/public-api.json` and `_data/source-checkout.json`.
- **7 extracted public modules**: `extract_stubs.py` extracts the 7 public modules (`__init__`, `delta`, `parser`, `pydt`, `pddt`, `pldt`, `errors`) directly from the installed wheel for Sphinx AutoAPI and namespace references (`polars-series.rst`, `polars-expressions.rst`) without importing a source checkout.
- **Standalone wheel docs gate**: the `full` documentation lane—and `tools/verify_wheel.py` on the product `macos-arm64` Python 3.13 full lane—runs `tools/check_public_docs.py --strict-standalone-examples` against the installed wheel to verify module pairing, root/lazy exports, synchronized one-line runtime summaries, exception coverage, and isolated standalone doctests.

## Expression receiver evidence and deep-link closure

- **Receiver observation & Polars expression gate**: `observe_receivers.py` instruments every registered example to verify the real receiver (`Pydt`, `Pddt`, `Pldt`, `Series.pldt`, `Expr.pldt`) and actual execution effects. Every registered Python `Expr.pldt.*` example must construct its expression visibly and pass `collect_schema()`, eager `select()`, and lazy `collect()` on that same visible expression (`receiver_evidence.require_registered_expressions` and `check_coverage.expression_problems`).
- **109 in-wheel deep-link occurrences across 56 target anchors + 2 `page_only` targets**: `deeplinks.py` scans the installed wheel's `.py`/`.pyi` docstrings against `documentation/_data/deeplink-2.0.0-contract.json` (binding all **109 occurrences** across the **56 in-wheel target anchors**) and validates both those 56 targets and the **2 `page_only` targets** for unique default-visible HTML anchors and matching observed receivers.
- **506 host member index entries & regional ISO checks**: `render_host_index.py` generates `api/host-pandas-index.rst` (180 entries) and `api/host-polars-index.rst` (326 entries) from `_data/host-index.json`, while `check_regional_raises.py` and `check_reader_copy.py` verify `isocalendar()` `Int64`/`UInt32` schemas, regional timezone `OverflowError`/`ComputeError` documentation, and rendered API copy hygiene.

## Version retention, two-stage release, and report checksums

Publishing `2.0.0` retains the verified static documentation archives and machine receipts for **`1.0.0`**, **`1.1.0`**, **`1.1.1`**, **`1.1.2`**, and **`1.2.0`** untouched alongside `2.0.0` (five historical archives plus `2.0.0`, six versions total). Release promotion uses two stages—Stage A removes `"verified_ci"`, binds all **41** published distributions (**40 wheels** + **1 `sdist`**) in `release.json`, keeps `"publication_stage": "redirect"` and `"default_version": "1.2.0"`, and completes a public read-back check before Stage B switches `"default_version"` to `"2.0.0"`.

Use the hash matching the exact file you downloaded:

- `report_sha256`: checksum of the sanitized report published on this site (generic package path, compact transcript).
- `ci_report_sha256`: checksum of the sanitized report member inside the GitHub Actions producer ZIP.
- `original_report_sha256`: checksum of the raw worker report before export.

Local preview builds mark local receipts with `report_origin` and `local_report_sha256`, and retain historical producer hashes when reusing matching Actions receipts. Once `2.0.0` is published, verified release distributions and checksums are recorded with the `2.0.0` release; performance receipts are attached only when a release carries certified performance claims for that version. For local rehearsal and release promotion commands, see [development and documentation maintenance](index.md).
