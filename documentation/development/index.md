# Development and documentation maintenance

The `rsTimes` product repository and the GitHub Pages documentation branch have separate build and release responsibilities: product releases build and test the Python/Rust wheels, while the documentation branch documents and verifies the exact installed public wheel.

## Repository layout in 2.0.0

- **Python public package (`src/rstimes/`)**: **6 public `.pyi` stubs** (`__init__.pyi`, `delta.pyi`, `parser.pyi`, `pydt.pyi`, `pddt.pyi`, `pldt.pyi`) carry the public signatures and full API documentation, while runtime `.py` modules expose synchronized one-line docstrings and internal helpers under `_core/`, `_pddt/`, and `_pldt/`. `errors.py` stays inline-typed without an `errors.pyi` stub. Together with internal `_native.pyi` and `_backend_types.pyi`, each wheel ships **8 `.pyi` stub files** plus the `py.typed` marker.
- **Layered Rust workspace (`crates/` & `rust/lib.rs`)**:
  - `crates/rstimes-core`: shared calendar, parsing, and unit kernel (`#![forbid(unsafe_code)]`, zero PyO3 or Polars dependency).
  - `crates/rstimes-polars`: Polars computation kernel (`#![forbid(unsafe_code)]`, zero PyO3 or NumPy dependency).
  - `rust/lib.rs`: PyO3 host extension crate binding Python and native Polars plugin entry points.
- **Single-source Polars stub generator (`tools/stubs/`)**: edit `tools/stubs/pldt.pyi.in`, `tools/stubs/pldt_sources.toml`, and `tools/stubs/pldt_docs.toml`, then regenerate `src/rstimes/pldt.pyi` and verify byte-for-byte parity plus runtime signature projections (`Pldt`, `Series.pldt`, `Expr.pldt`) with `python -I -B tools/generate_pldt_stubs.py --check`.

## Product build, test, and wheel verification

Build in an isolated directory using the pinned Rust/Python toolchain and `--locked`, install the resulting wheel into an isolated virtual environment, and verify out-of-source with `python -I -B` (confirming package path, version, and native extension SHA-256) before running:

- **Rust quality**: `cargo fmt --all -- --check`, `cargo clippy --workspace --all-targets --locked --offline -- -D warnings`, and both `debug` and `release` runs of `tools/verify_rust_tests.py` (`python -I -B tools/verify_rust_tests.py --locked --offline` and `python -I -B tools/verify_rust_tests.py --release --locked --offline`) to verify non-empty passes across all three crates.
- **Functional regression & wheel harness**: run `python -I -B "$C/tools/run_release_tests.py" --lane product --junitxml "$OUT/product.xml"` (where `$C` is the product source tree and `$OUT` is a writable receipt directory; select the matching `--lane` and verify the receipt with `tools/_test_receipt.py`) and `tools/verify_wheel.py`, which runs isolated `core`, `core-polars`, `pd3`, `pd2`, `latest`, and `arrow` lanes and wires `tools/check_public_docs.py --strict-standalone-examples` plus three-version `tools/check_typing.py --full` checks on the `macos-arm64` Python 3.13 full lane.
- **Public documentation & static typing**: `python -I -B tools/check_public_docs.py --strict-standalone-examples` (verifying source/installed module parity, root/lazy exports, synchronized summaries, exception sections, and isolated standalone doctests) and `tools/check_typing.py` run separately for each target language version (`python -I -B tools/check_typing.py --python-version <3.13|3.14|3.15> --evidence-dir "$OUT/typing-<ver>"`, adding `--full --oracle-package /path/to/oracle/cytimes` for the full source, tools, and demos gate with pinned Pyright `1.1.414`, `verifytypes --ignoreexternal`, typing fixtures, and bidirectional `_native.pyi` FFI parity).
- **Free-threaded verification**: confirm `sys._is_gil_enabled() is False` at startup, after import, and after real work on `3.14t` and `3.15t` without forcing `PYTHON_GIL` or `-X gil`.

See the [development guide](https://github.com/AresJef/rsTimes/blob/v2.0.0/docs/development.md), [release procedure](https://github.com/AresJef/rsTimes/blob/v2.0.0/docs/RELEASING.md), [type-checking guide](../compatibility/type-checking.md), and [demo guide](https://github.com/AresJef/rsTimes/blob/v2.0.0/demo/README.md).

## Maintain and build the 37-page documentation site

The `2.0.0` site organizes all user and reference content into **37 logical pages** (35 hand-written Markdown pages plus 2 build-time generated host member index pages `api/host-pandas-index.rst` and `api/host-polars-index.rst`, alongside generated `polars-series.rst`, `polars-expressions.rst`, and 7 AutoAPI module references extracted from the installed wheel).

### Authoring rules

1. Add runnable Python snippets with full imports, `(example-id)=` anchors, and exact `**Output**` text blocks.
2. Register every visible Python snippet and `_checks/` contract group in `documentation/_data/examples.json`, and attach fixture files in `documentation/_data/fixture-groups.json`.
3. For every `Expr.pldt.*` Python example, construct and run the expression visibly and verify `collect_schema()`, eager `select()`, and lazy `collect()` on that same visible expression in background `checks`.
4. Keep every in-wheel deep link aligned with the versioned contract `documentation/_data/deeplink-2.0.0-contract.json` (**109 occurrences across 56 in-wheel target anchors, plus 2 `page_only` targets**) and every reader-target anchor in default-visible body content (never inside a hidden tab).

### Local `candidate` isolated rehearsal

Before remote CI runs, verify edits locally against a candidate wheel in isolated directories (never passing `--allow-candidate` or `--defer-profile` to production release jobs):

```shell
python -m venv .local/doc-examples
python -m venv .local/doc-build
.local/doc-examples/bin/python -m pip install -r documentation/requirements/full.txt
.local/doc-build/bin/python -m pip install -r requirements-docs.txt
.local/doc-examples/bin/python -I documentation/_tools/bind_release.py --wheel /path/to/candidate.whl --check-wheel-only
.local/doc-examples/bin/python -m pip install --no-deps /path/to/candidate.whl
.local/doc-examples/bin/python -I documentation/_tools/bind_release.py --wheel /path/to/candidate.whl --output .local/doc-proof/identity.json
.local/doc-examples/bin/python -I documentation/_tools/extract_stubs.py --output documentation/_stubs
.local/doc-examples/bin/python -I documentation/_tools/verify_examples.py --profile full --evidence-dir .local/doc-proof/full
.local/doc-build/bin/sphinx-build -d .local/doc-doctrees -b html -E -W --keep-going documentation .local/doc-html
```

To verify a single page during iteration, pass its path (for example `guides/parsing.md`) to `verify_examples.py`. In local rehearsals on non-Windows hosts where `windows-full` cannot run natively, `check_coverage.py` supports `--allow-candidate --defer-profile windows-full` for local preview builds only (`publication_authorized_by_this_result: false`).

### Remote 12-lane CI matrix

The full CI profile harness (`.github/workflows/documentation.yml` calling `documentation/_tools/ci_profile.py`) runs all **12 lanes** (10 execution profiles plus `inventory314` and `inventory315`) with **zero deferred profiles** (`pending_entries == 0`, `pending_case_profiles == []`). `ci_profile.py` requires `--profile`, fresh `--work` and `--output` directories, and GitHub Actions context (`GITHUB_REPOSITORY`, `GITHUB_SHA`, `GITHUB_RUN_ID`, `GITHUB_RUN_ATTEMPT`). Profiles `full` and `nogil*` also require `--release-source <independent-source-checkout>` (macOS `nogil314`/`nogil315` lanes set `MACOSX_DEPLOYMENT_TARGET="11.0"`). Pass `--candidate-distributions <dist-dir>` only while `documentation/target.json` has `"status": "candidate"`, and omit it for `"released"` targets. Before opening a `candidate` PR that triggers `.github/workflows/documentation.yml`, restore `"source_tag": "v2.0.0"` and `"verified_ci"` in `documentation/target.json` (the workflow unconditionally checks `target["source_tag"] == "v2.0.0"` on `candidate` PRs as well as released runs) and populate `source_tag`, `source_archive`, and `source_archive_sha256` in `documentation/_data/source-checkout.json`. See [verification evidence](verification.md) for the complete 12-lane gate.

### Two-stage public release (`Stage A` → public read-back → `Stage B`)

When `2.0.0` distributions are published to GitHub Releases and PyPI, promote the documentation site in two stages while keeping historical archives (`1.0.0`–`1.2.0`) untouched:

1. **Stage A (publish `/2.0.0/` from public PyPI while keeping `1.2.0` as default)**:
   - Update `documentation/target.json`: set `"status": "released"`, `"publication_allowed": true`, and fill in the published `"github_release_url"` and `"pypi_url"`; **remove `"verified_ci"`** (released runs do not pass `--release-manifest`, and leaving `verified_ci` fails `check_site.py`); **keep `"publication_stage": "redirect"`** (keeping legacy redirects active and retained versions intact); and keep `"default_version": "1.2.0"` for Stage A.
   - Populate `documentation/_data/release.json` with the public PyPI `"url"`, `"size"`, and `"sha256"` for all **41** published distributions (**40 wheels** plus the **`sdist` `rstimes-2.0.0.tar.gz`** `"url"` required by released `ci_profile.py` runs).
   - Run the released 12-lane workflow (omitting `--candidate-distributions`), deploy Stage A to GitHub Pages, and archive a public read-back check of the live `/2.0.0/` site.
2. **Stage B (switch the site default to `2.0.0`)**:
   - Only after Stage A is deployed and passes public read-back, update `"default_version"` in `documentation/target.json` from `"1.2.0"` to `"2.0.0"` and redeploy.
3. **Default rollback vs exact-version recovery**:
   - Reverting `"default_version"` back to `"1.2.0"` updates the root entry pages, redirects, version switcher, and site build metadata while keeping historical snapshot directories listed in `retained_versions` byte-for-byte unchanged; note that the current exact version's metadata file (such as `2.0.0/_meta/build.json`) is refreshed with the updated default version, documentation commit, and build timestamp. To roll back or repair the active exact version path (such as `/2.0.0/`), restore its previously verified archived site artifact or fix the source, re-run full 12-lane verification, and redeploy.

```{toctree}
:maxdepth: 1

verification
```
