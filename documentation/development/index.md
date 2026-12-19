# Development and documentation maintenance

The rsTimes product repository and the GitHub Pages documentation branch have separate build and release responsibilities: product releases build and test the Python/Rust wheels, while the documentation branch documents and verifies the exact installed public wheel.

## Repository layout in 1.2.0

- **Python public package (`src/rstimes/`)**: public wrappers and type annotations (`delta.pyi`, `parser.pyi`, `pydt.py`, `pddt.py`, `pldt.pyi`, `errors.py`, `_native.pyi`), with internal helpers organized under `_core/`, `_pddt/`, and `_pldt/`.
- **Layered Rust workspace (`crates/` & `rust/lib.rs`)**:
  - `crates/rstimes-core`: shared calendar, parsing, and unit kernel (`#![forbid(unsafe_code)]`, no PyO3 or Polars dependency).
  - `crates/rstimes-polars`: Polars computation kernel (`#![forbid(unsafe_code)]`, no PyO3 or NumPy dependency).
  - `rust/lib.rs`: PyO3 host extension crate binding Python and native Polars plugin entry points.
- **Single-source Polars stub generator (`tools/stubs/`)**: edit `tools/stubs/pldt.pyi.in` and `tools/stubs/pldt_docs.toml`, then regenerate `src/rstimes/pldt.pyi` and verify byte-for-byte parity plus runtime signature projections (`Pldt`, `Series.pldt`, `Expr.pldt`) with `python tools/generate_pldt_stubs.py --check`.

## Build, test, and release checks (G2)

Build in an isolated directory using the pinned Rust/Python toolchain and `--locked`, install the resulting wheel into an isolated virtual environment, and verify out-of-source with `python -I -B` (confirming package path, version, and `_native` SHA-256) before running:

- **Rust quality**: `cargo fmt --all -- --check`, `cargo clippy --workspace --all-targets --locked -- -D warnings`, and `cargo test --workspace --locked --lib` (debug and `--release`).
- **Functional regression**: `python -I tools/run_release_tests.py` (add `--with-oracle` in the comparison environment).
- **Static typing**: `python -I tools/check_typing.py` (pinned Pyright 1.1.414, `verifytypes --ignoreexternal`, 18 fixtures, bidirectional `_native.pyi` signature check).
- **Free-threaded verification**: confirm `sys._is_gil_enabled() is False` at startup, after import, and after real work on `3.14t` and `3.15t`.

See the [development guide](https://github.com/AresJef/rsTimes/blob/v1.2.0/docs/development.md), [release procedure](https://github.com/AresJef/rsTimes/blob/v1.2.0/docs/RELEASING.md), [type-checking guide](../compatibility/type-checking.md), and [demo guide](https://github.com/AresJef/rsTimes/blob/v1.2.0/demo/README.md).

## Maintain and build the 37-page documentation site

The `1.2.0` site organizes all user and reference content into **37 logical pages** (35 hand-written Markdown pages plus 2 build-time generated host member index pages `api/host-pandas-index.rst` and `api/host-polars-index.rst`, alongside generated `polars-series.rst`, `polars-expressions.rst`, and 7 AutoAPI module references).

### Authoring rules

1. Add runnable Python snippets with full imports, `(example-id)=` anchors, and exact `**Output**` text blocks.
2. Register every visible Python snippet and `_checks/` contract group in `documentation/_data/examples.json`, and attach fixture files in `documentation/_data/fixture-groups.json`.
3. For every `Expr.pldt.*` Python example, construct and run the expression visibly and verify `collect_schema()`, eager `select()`, and lazy `collect()` on that same visible expression in background `checks`.
4. Keep every in-wheel deep link aligned with the versioned contract `documentation/_data/deeplink-{version}-contract.json` (`documentation/_data/deeplink-1.2.0-contract.json` for `1.2.0`) and every reader-target anchor in default-visible body content (never inside a hidden tab).

### Run a local page verification and strict Sphinx build

From the documentation checkout root (using CPython 3.13 on POSIX):

```shell
python -m venv .local/doc-examples
python -m venv .local/doc-build
.local/doc-examples/bin/python -m pip install -r documentation/requirements/full.txt
.local/doc-build/bin/python -m pip install -r requirements-docs.txt
.local/doc-examples/bin/python -m pip download --only-binary=:all: --no-deps --dest .local/doc-wheels rsTimes==1.2.0
.local/doc-examples/bin/python -I documentation/_tools/bind_release.py --wheel-dir .local/doc-wheels --check-wheel-only
.local/doc-examples/bin/python -m pip install --no-deps .local/doc-wheels/*.whl
.local/doc-examples/bin/python -I documentation/_tools/bind_release.py --wheel-dir .local/doc-wheels --output .local/doc-proof/identity.json
.local/doc-examples/bin/python -I documentation/_tools/extract_stubs.py --output documentation/_stubs
.local/doc-examples/bin/python -I documentation/_tools/verify_examples.py guides/parsing.md --profile full --evidence-dir .local/doc-proof/full
.local/doc-build/bin/sphinx-build -d .local/doc-doctrees -b html -E -W --keep-going documentation .local/doc-html
```

To verify all applicable pages for a single profile in your local `.local/doc-examples` environment, omit the page argument on `verify_examples.py`:

```shell
.local/doc-examples/bin/python -I documentation/_tools/verify_examples.py --profile full --evidence-dir .local/doc-proof/full
```

For the full CI profile harness (used by `.github/workflows/documentation.yml`), the entry point is `documentation/_tools/ci_profile.py`, which requires `--profile`, a fresh `--work` directory, a fresh `--output` directory, and CI context variables (`GITHUB_REPOSITORY`, `GITHUB_SHA`, `GITHUB_RUN_ID`, `GITHUB_RUN_ATTEMPT`). Profiles `full` and `nogil*` also require `--release-source <independent-source-checkout>` (the macOS `nogil314`/`nogil315` lanes set `MACOSX_DEPLOYMENT_TARGET="11.0"`), and when `documentation/target.json` has `"status": "candidate"`, you must also pass `--candidate-distributions <dist-dir>` (omit it for `"released"` targets). Inspect `python -I documentation/_tools/ci_profile.py --help` and [verification evidence](verification.md) for the complete 12-lane pipeline.

### Promote from candidate preview to Stage A and Stage B

When switching a candidate preview PR to public release sources, apply changes in two stages so `1.2.0` is verified live before changing the site default:

1. **Stage A (publish `1.2.0` from public PyPI while keeping `1.1.2` as default)**:
   - Update `documentation/target.json`: set `"status": "released"`, `"publication_allowed": true`, and fill in the published `"github_release_url"` and `"pypi_url"`; **remove `"verified_ci"`** (released workflow runs do not pass `--release-manifest`, and leaving `verified_ci` fails `check_site.py`); **keep `"publication_stage": "redirect"`** (so `0.2.0b3 → 1.0.0` redirects stay active instead of restoring archived beta pages); and keep `"default_version": "1.1.2"` for Stage A.
   - Update `documentation/_data/release.json` with the public PyPI `"url"`, `"size"`, and `"sha256"` for every published distribution, including the `sdist` (`rstimes-1.2.0.tar.gz`) `"url"` required by released `ci_profile.py` runs.
   - Run the released workflow (omitting `--candidate-distributions`), deploy Stage A to GitHub Pages, and archive a public read-back check of the live `/1.2.0/` site.
2. **Stage B (switch the site default to `1.2.0`)**:
   - After Stage A is deployed and archived, update `"default_version"` in `documentation/target.json` from `"1.1.2"` to `"1.2.0"` and redeploy.
3. **Default rollback vs exact-version recovery**:
   - Reverting `"default_version"` back to `"1.1.2"` updates the default entry pages/redirects, version switcher, and site build metadata, but does not restore the contents of an already-published exact version directory (such as `/1.2.0/`). To roll back or repair an exact version path, restore its previously verified archived site artifact or fix the source, re-run full verification, and redeploy.

```{toctree}
:maxdepth: 1

verification
```
