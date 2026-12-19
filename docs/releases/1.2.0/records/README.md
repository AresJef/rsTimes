# rsTimes 1.2.0 Release Records

Use this page to verify the frozen `v1.2.0` source, distribution checksums, test counts, public publication runs, documentation rollout, and local demo configuration. All facts below are drawn directly from the committed [release-summary.json](release-summary.json), [release-manifest.json](release-manifest.json), and [SHA256SUMS](SHA256SUMS). For user-facing upgrade changes, see the [v1.2.0 release notes](../../v1.2.0.md).

## Frozen release identity and certification path

| Field | Value |
| --- | --- |
| Release version | `1.2.0` (`is_prerelease: false`; Rust workspace crates `rstimes-core 1.2.0`, `rstimes-polars 1.2.0`) |
| Frozen source commit (`M`) | `79ad55e680557b97314852ecde2a2641ed706e80` |
| Source tree SHA | `efb48efdb5a379da23b78aecb9c625c5971db9e2` |
| Annotated tag | `v1.2.0` (immutable tag object `1c646ea86bf21b22dd38878fe03b0e17d4d20236`, tagger date `2026-12-19T01:14:54Z`) |
| Rust toolchain | `1.99.0` (`minimal` profile with `rustfmt` and `clippy`) |
| Performance certification | **G2 default path (omitted)** — both `performance` and `performance_sha256` are omitted from the tag certificate, and no performance receipt is attached |

Key record files in this directory:

- [release-manifest.json](release-manifest.json) — SHA-256 `40b189710dd4fd57dc5679d2ed476f7391ed366dc19a468c0635d2383cf081cf` (213 checked production inputs, 40 wheels, 1 sdist)
- [SHA256SUMS](SHA256SUMS) — SHA-256 `50242ab215d8a4a2722b013592560f34d72a1885679bd00a825c285a9a4ea016` (41 distribution files)
- [release-summary.json](release-summary.json) — structured index of CI, publication, Pages, and local adoption evidence

## Full CI matrix and distribution bundle

The official distribution bundle was built once from frozen commit `79ad55e680557b97314852ecde2a2641ed706e80` by the `ci.yml` `full` workflow:

- **Qualifying run**: [`ci.yml` full run `50295739811`, attempt 4](https://github.com/AresJef/rsTimes/actions/runs/50295739811/attempts/4) — **47/47** jobs succeeded (`0` code failures, `mixed_failed_job_rerun_artifacts: false`).
- **Earlier attempts**: Attempts 1–3 of run `50295739811` were cancelled due to hosted macOS ARM64 runner capacity; no failed-job rerun artifacts were combined across attempts.
- **Sealed bundle**: Artifact ID `17279598405` (expires `2026-12-26T00:13:46Z`), archive ZIP SHA-256 `ccfbe0f6ccb96d9c5b299b68622af6d76808aa321c70ed4f56a91aaff5a942e7`.
- **Distribution set**: **40 wheels** (64-bit CPython `cp313`, `cp314`, `cp314t`, `cp315`, `cp315t` across macOS ARM64/x86_64, Linux glibc/musl aarch64/x86_64, and Windows ARM64/AMD64) and **1 canonical sdist** (`rstimes-1.2.0.tar.gz`, `1,063,639` bytes).
- **Public sdist SHA-256**: `f5b9526c210581680a828e92290856b7ceb7a750e1dee382e5245326b672cd15` (verified identical across the sealed CI bundle and PyPI).

## Local official macOS ARM64 wheel regressions

All five official `macosx_11_0_arm64` CI wheels were installed in isolated environments and tested locally before tagging. Counts follow `pytest_release_counts()`, which reports ordinary testcase passes separately from additional passed subtests (so total passed = ordinary passed cases + passed subtests, and total reported = testcase nodes + passed subtests). Every ABI finished with **0 failures** and **0 errors**. On free-threaded `cp314t` and `cp315t`, the three-point GIL check (`sys._is_gil_enabled()` at startup, after import, and after real work) stayed `False` at all three points.

| ABI | Ordinary passed cases | Passed subtests | Skipped | Total passed / reported | Failures / Errors | GIL (start / import / work) | Wheel SHA-256 | Native SHA-256 | JUnit XML SHA-256 |
| --- | ---: | ---: | ---: | ---: | :---: | :---: | --- | --- | --- |
| `cp313` | 30,953 | 48 | 5 | 31,001 / 31,006 | 0 / 0 | `True / True / True` | `0f018f2286551ff779a3b25db41a88f4a54055278dc679522483134ac9f0bef7` | `64e09951e0cfb8bf107ad8f7a5d3fef5e8b60c93f9f24e07ad1d83bf6b50368f` | `be30cd0be7d1518d23e8933550b79700fd89b43e7d0fd050fa337f949cb95265` |
| `cp314` | 30,733 | 48 | 19 | 30,781 / 30,800 | 0 / 0 | `True / True / True` | `5f664b84a4b77dfd97b18f87de84bf2587198738ee7bf65d334454d09df06809` | `eb1cc7c8dd0348e68cd39465b410395ebd0cf6a8c3a293b5a9d3f9b78c894ede` | `5437a85f825b5ed30aa0ed107e3ea02c64e5bb5b422ac31a6656b18dc5ce0235` |
| `cp314t` | 30,738 | 48 | 14 | 30,786 / 30,800 | 0 / 0 | `False / False / False` | `d31bb84fb7a2f64d6337b69d7b0e9bbbeffc9b93e29444b88bda035b0beaad4b` | `17849c7a30fe336db8d529b0bb440bcc0d2435cb4c30aa4e153fa96a53533a9b` | `7853d2a26c235555a828c6ffb642161e17cf83bfe2f120d876aafab6b8214c97` |
| `cp315` | 30,733 | 48 | 19 | 30,781 / 30,800 | 0 / 0 | `True / True / True` | `809af0b0822033fce241dbde8c5d14fa16330db6aaab9c5354726f9600662a52` | `5ba87efac0ca75c1a231506af8967667832fafd7b4df3dda4a896adc3bd24770` | `222c96370b04f7517add8ab531941a415d8b7532051ef1b2089669e8df00bbe8` |
| `cp315t` | 30,738 | 48 | 14 | 30,786 / 30,800 | 0 / 0 | `False / False / False` | `de6c8c8550b35f33d3a0028cec21f2e37dbb15b68bcb7d74b2b9b773d910efd5` | `78b5c78a953d8cd0cb2257802b555fdf06af92efdf6a52c1536cee1f8e27bf6d` | `d853ac112c8720eba63653d101e7add34cb4f8e2a3562a66d371c070e93e3fc2` |

## Publication and public installation verification

Per [section 9 of the release procedure](../../../RELEASING.md#9-recovery-after-partial-publication), the primary publication run and the read-only public re-verification run are recorded separately below. Publication did not complete in a single all-green workflow run.

### 1. Primary publication run (`publish.yml`)

- **Run**: [`publish.yml` run `50423903797`, attempt 1](https://github.com/AresJef/rsTimes/actions/runs/50423903797/attempts/1) — **42/43** jobs succeeded, **1** job failed (`conclusion: failure`). Publication bundle artifact ID `17282487689` (expires `2026-12-26T01:15:31Z`).
- **What succeeded**:
  - Tag/bundle verification (`verify`).
  - [GitHub Release `v1.2.0`](https://github.com/AresJef/rsTimes/releases/tag/v1.2.0) (release ID `488665669`, `draft: false`, **43 assets**: 40 wheels, 1 sdist, `release-manifest.json`, and `SHA256SUMS`; release body matches [docs/releases/v1.2.0.md](../../v1.2.0.md)).
  - [PyPI `rsTimes 1.2.0`](https://pypi.org/project/rsTimes/1.2.0/) (**41 files**: 40 wheels and 1 sdist; **41/41** PEP 740 attestations checked for Trusted Publisher identity and file digest; public sdist SHA-256 verified).
  - **39/40** public PyPI wheel installation jobs.
- **Sole failure**: `PyPI install / windows-arm64 / 3.13` (job ID `155582132318`). Wheel download, installation, dependency checks, and smoke checks passed. In `core-tests`, the watchdog self-test `tests/test_thread_case_watchdog.py::test_diagnostics_survive_a_delayed_native_timer` hit a timing race that truncated watchdog diagnostics. No product defect was identified.

### 2. Read-only recovery verification (`verify-published.yml`)

- **Run**: [`verify-published.yml` run `50425631195`, attempt 1](https://github.com/AresJef/rsTimes/actions/runs/50425631195/attempts/1) — **41/41** jobs succeeded (`select` PASS plus **40/40** public PyPI wheel installation lanes, including `windows-arm64 / 3.13` PASS).
- **Free-threaded public checks**: **16/16** free-threaded lanes passed across the `core`, `core-polars`, and `pd3` smoke profiles, recording **144/144** `GIL=False` checks across startup, import, and real work (`[False, False, False]`).
- **Verification boundaries**:
  - `verify-published.yml` is read-only (no rebuild or upload) and runs the **public PyPI installation functional subset**, not a second full product regression suite; full installed-wheel regression on the same exact binaries is established by `ci.yml` full run `50295739811` attempt 4 above.
  - PyPI PEP 740 attestations were checked for Trusted Publisher identity and file digests across all 41 files, but the **Sigstore cryptographic signature chain was not independently verified** (`sigstore_chain_independently_verified: false`).

## Documentation site (GitHub Pages) rollout

| Stage | PR / Commit | Workflow runs | Details |
| --- | --- | --- | --- |
| R16 pre-tag preview | PR #24 (head `c4eef6dade3a54c295e285a187f1b160cd9cb229`; workflow commit `1b41d716634391dd6386ed28d44daa64b120f3ee`) | Preview run `50420193733` attempt 1 | Recorded at `2026-12-19T01:14:16.762198+00:00` (before tagger date `2026-12-19T01:14:54Z`). Preview artifact `17282711669` (SHA-256 `95da795f987a31c25cc23c26db77e1a0bf98f5a352d7d397e929ace7a7caefef`); `MACOSX_DEPLOYMENT_TARGET=11.0` confirmed for `nogil314` and `nogil315`; site check SHA-256 `334e1231a28d9b441db895fa77e5e1bf387af271ed640065f58ca0ca60b2ac9e`; approval SHA-256 `8ddf52b9ca9712de524684bd3bcd67f222e899b472b8f1f27bff246f91c9860b`. |
| Stage A (publish `1.2.0`, default stays `1.1.2`) | PR #24 (head `a9fdb9308c5844c7145ebc9a3aacf12fa68167bb`), merge `c59efdfba7cc0c4ee75dc02252962a955c3181a5` | PR CI [`50428527742` attempt 1](https://github.com/AresJef/rsTimes/actions/runs/50428527742/attempts/1) (15 succeeded, 1 skipped) · Deploy [`50429598386` attempt 1](https://github.com/AresJef/rsTimes/actions/runs/50429598386/attempts/1) (16 succeeded) | Published `1.2.0` documentation while keeping `1.1.2` as the default site version. |
| Stage B (switch default to `1.2.0`) | PR #25 (head `d0de0e4bccc2db78767801ee255eb54dc463a59f`), merge `76bdd4542e9c8f5f60ce6035449e77ad1a725a83` | PR CI [`50430878853` attempt 1](https://github.com/AresJef/rsTimes/actions/runs/50430878853/attempts/1) (15 succeeded, 1 skipped) · Deploy [`50432046673` attempt 1](https://github.com/AresJef/rsTimes/actions/runs/50432046673/attempts/1) (16 succeeded) | Switched default version to [`1.2.0`](https://aresjef.github.io/rsTimes/1.2.0/index.html). Deployed artifact `17287495446` (SHA-256 `747e0fddf4c8aaa2444efbdcee14d0714057f68e958374292e52fda547374351`). Verified live reachability for all 5 versions: `1.2.0`, `1.1.2`, `1.1.1`, `1.1.0`, and `1.0.0`. |

## Local formal adoption and demo runtime selection

Local adoption paths below are relative to the maintainer repository root and are excluded from version control (`.local/`). External checkouts follow [demo/README.md](../../../../demo/README.md) to create their own isolated environments.

- **Adopted wheel set**: `.local/adopted/1.2.0-79ad55e6` (5 public macOS ARM64 wheels; adoption manifest SHA-256 `b2620698689e536711a0b04c2ce026f91c5f2d8c540bd7b74c5833cd4fc7def9`).
- **Local Pages worktree**: `.local/worktrees/pages` at commit `76bdd4542e9c8f5f60ce6035449e77ad1a725a83`.
- **Committed demo runtime** ([demo/runtime.json](../../../../demo/runtime.json)):
  - Default `environment` (`demo/delta.py`, `demo/parser.py`, `demo/pydt.py`): `.local/dev/1.2.0-79ad55e6/public-oracle`
  - `environments.pddt` (`demo/pddt.py`): `.local/dev/1.2.0-79ad55e6/public-main`
  - `version`: `1.2.0`
  - `release_manifest`: `docs/releases/1.2.0/records/release-manifest.json`
- **Local development environments** (`.local/dev/1.2.0-79ad55e6`, 7 roles):

| Role | ABI | Polars `Expr.pldt` | GIL (start / import / work) |
| --- | --- | :---: | :---: |
| `core` | `cp313` | `N/A` (core-only, without Polars) | `True / True / True` |
| `public-main` | `cp313` | `PASS` | `True / True / True` |
| `public-oracle` | `cp313` | `PASS` | `True / True / True` |
| `cp314` | `cp314` | `PASS` | `True / True / True` |
| `cp314t` | `cp314t` | `PASS` | `False / False / False` |
| `cp315` | `cp315` | `PASS` | `True / True / True` |
| `cp315t` | `cp315t` | `PASS` | `False / False / False` |
