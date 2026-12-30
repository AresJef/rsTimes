# rsTimes release procedure

Use the approved source and [development guide](development.md) to identify the local build. Check the release records below before citing historical results.

## Authority and immutable inputs

Begin with the current `AGENTS.md`, the approved release plan and its single
ledger. Establish the version, support matrix, scope, optional performance baseline,
budget and authorization for commit, push, merge, tag and publication. A
previous release's authorization, exceptions or remaining budget do not carry
forward.

Keep the root checkout's existing branch, index and dirty work intact. Integrate
in an isolated checkout starting from the actual remote PR branch. Use explicit
file lists and source hashes; do not stage an entire historical working tree.
Preserve old environments, failed measurements and previous published files.

## 1. Verify accounts and version availability first

Use the authenticated GitHub connector or existing `gh` installation. Read back
the current account, repository permission, PR head/base, main, tag rules and
the `pypi` environment. Check the real PyPI project and its Trusted Publisher:
repository `AresJef/rsTimes`, workflow `publish.yml`, environment `pypi`.

Use the owner's local Google Chrome for the PyPI account handoff. The owner performs
login, password confirmation and 2FA; never request or record credentials.
Verify the requested version is absent on PyPI and the tag is absent on GitHub.
An existing version with any conflicting file is a stop for that write, not a
reason to overwrite files or try a different version without authorization.

## 2. Integrate the adopted source and prepare release metadata

Read the adoption manifests and compare every production input, relevant test,
type/tool file, resource and license. A matching version string is insufficient.
Separate a mechanical adopted-source commit from release-specific changes when
this makes the actual diff easier to review.

Update the Python and Cargo versions to equivalent ecosystem spellings, and
commit `docs/releases/<tag>.md`. Keep `Cargo.lock`; do not update transitive
dependencies merely to change the local crate version. Release notes describe
actual upgrade behavior, dependency conditions and explicitly deferred issues.
Run examples against an installed wheel. The release's README is package
metadata, so complete it before freezing the release source.

Freeze the README and its public links before tagging. The README is package
metadata. Make maintenance-only follow-ups to this guide, which is excluded
from the wheel and source distribution.

## 3. PR validation and normal merge

[CI](../.github/workflows/ci.yml) calls the read-only
[build workflow](../.github/workflows/build.yml). PRs to main run `pilot`.
Only superseded PR runs are cancelled automatically. Main pushes outside
the ignored paths run `full`, including changes to the root README.
Manual dispatch accepts either profile. Each push or manual run has its own
concurrency group. Only a `v*` tag push starts publication.

The `matrix` job runs test hygiene before installing matrix dependencies or
emitting the schedule. Rust quality depends on this job. The 10 active jobs
in `pilot` cover selection, Rust, four ordinary platforms at 3.13 and four
free-threaded positions, including the dedicated macOS arm64 3.14t job.
They run eight wheel checks and upload no `stage-*` inputs or release bundle.

Run focused release-gate positive/negative tests, the pinned sole Pyright
checker, Actionlint, installed-package functional checks and a review of the
actual incremental changes. Preserve previous case IDs, outcomes and complete
skip reasons. An explicit source-root prefix normalization may remove only
checkout-location differences; it must not discard meaningful skip messages.

Update the PR's title/body to the final implementation and evidence, rather
than retaining provisional history. A same-repository PR must not set
`maintainer_can_modify=true`: GitHub reserves that option for cross-repository
fork collaboration. Wait for the actual pilot result, mark Ready, and normally
merge the expected exact head. Do not force-push main or use an admin bypass.

## 4. Freeze main and run the full matrix once

Record the merge commit and tree. Compare `release_matrix("full")` with
`schedule_matrix("full")` from [the manifest tool](../tools/distribution_manifest.py)
and [the approved matrix](../.github/native-matrix.json). The 32 jobs cover
40 wheels and one canonical sdist.

- Three jobs select the matrix, check Rust and produce the canonical sdist.
- Eight ordinary jobs each run 3.13, 3.14 and 3.15 sequentially on one host.
  Linux x86_64 has a dedicated job. The other seven use `native-gil`.
  Each ABI has separate wheel, interpreter and evidence paths.
- Sixteen free-threaded jobs run independently. One covers macOS arm64
  3.14t and `native-t` covers the other 15 positions.
- One job runs frozen comparisons. Three rebuild the sdist independently
  on macOS arm64 (3.13 and 3.14t) and Linux musl arm64 (3.15).
- The terminal `ci.yml` job `bundle` (Verify complete native wheel and sdist
  bundle) checks 24 separate wheel groups and the single source archive
  before merging. Require 40 successful top-level `Verify wheel / <label>`
  steps (3 + 21 + 16) and match all 40 records in
  `bundle/verification-proofs.json` to the manifest and tested files.
  This proof file stays outside `dist/` and off the public release.

Full CI installs the actual produced wheel in isolated environments. It checks
the selected NumPy/pandas/Polars profiles, core-only and Polars-only roles,
typing, stubs, examples, runtime behavior, independent representative
sdist rebuilds and an isolated frozen-oracle environment on CPython 3.13 only. Source-tree test
success is not an installation test. The exact final run/attempt must satisfy
`release_candidate.validate_ci`; pilot or branch-only CI cannot qualify.

Record bootstrap and target interpreters separately. Desktop jobs use their
explicit setup-python patch version; Linux wheel building/testing uses the
interpreter inside the frozen container digest. Read the tested target from
`verification.json`. A matching ABI does not establish the target patch
version or prove coverage of other patches.

On t interpreters, verify the real ABI and GIL state before and after real work.
Do not force the GIL off to conceal a dependency import that re-enables it.
The fixed unmodified official Polars runtime is an internal test dependency,
not a distributable rsTimes asset or a promise that upstream publishes a t
wheel for every platform. Its cache key binds actual upstream build inputs.
The shared internal-runtime action may build that dependency on a cold cache;
publication and public revalidation never rebuild rsTimes distribution files.

Do not assume a PR's cold runtime cache will accelerate the first main build:
GitHub scopes PR-created caches to the PR merge ref. Main's subsequently created
cache can be available to tag verification under GitHub's normal branch access
rules. Record actual hits/misses rather than inferring them from identical keys.
See [GitHub's cache access restrictions](https://docs.github.com/en/actions/reference/workflows-and-actions/dependency-caching#restrictions-for-accessing-a-cache).

### Retention and retry decisions

In artifact names, `<R>` is the producer's `<run_id>-<run_attempt>`. Retain
reports and final candidates for seven days, including
`release-distributions-<R>` and `release-metadata-<R>`. Transfers
(`stage-source-*`, `stage-dist-*`, `stage-polars-*`, `publication-<R>` and
`public-verification-metadata-<R>`) expire after two days. Only `bundle`
has `actions: write`. Its last step lists the current run once after successful
uploads and deletes only `stage-*` artifacts. Cleanup failures warn and leave
remaining files to expire. Save logs, XML, receipts and run metadata promptly.

Use `gh run rerun "$run_id" --failed` for a retryable `pilot` or
`verify-published.yml` failure while required inputs remain available. This
also works for `full` if `matrix` was cancelled before any job succeeded.
For a partially successful `full` candidate, rerun **all** jobs with
`gh run rerun "$run_id"` or dispatch a fresh `full` run on main at the
approved commit. Never mix attempts or reuse evidence after a source change.

[The release gate](../tools/release_candidate.py) audits attempts 1 through N
with all job pages. It rejects earlier green runs and inherited successes
even in intermediate failed attempts, using execution times and prior job
signatures. The final attempt must match the current successful main run and
the latest job listing exactly, with all 32 jobs successful and no skips.
Only a failed or cancelled attempt whose entire nonempty set of unsuccessful,
non-skipped jobs shows zero-step hosted-runner acquisition cancellations is
exempt. Require matching GitHub Actions checks and complete, count-matched
annotation pages with a hosting failure and no user cancellation for each.
API errors or incomplete history stop certification. Count timeouts, mixed
failures and unproven cancellations against the two-failure limit. The third
non-exempt execution must succeed. A fourth green after three real failures
cannot qualify.

## 5. Seal the actual CI bundle

Download the full run's `release-distributions-<run>-<attempt>` bundle. Keep
the original archive, manifest, SHA256SUMS and all distribution files in a
sealed directory. Independently verify every file and native hash, source
identity, supported tag, package resource, stub, `py.typed` and license.
Install each approved macOS ARM64 wheel in fresh local views and read back
its native path and loaded identity from outside the source checkout.

An explicitly approved execution-order adjustment may overlap local work on
individually qualified, immutable CI files with the tail of the same full run.
Keep that partial qualification separate. Final certification still requires
all full-CI jobs and the original complete bundle, then byte equality of every
early-used file, native and Python payload. A partial manifest must
remain incapable of passing the full release gate. If any relevant input or
artifact changes, invalidate its local qualification and measurements. Do not
run heavy archive capture/extraction alongside timed batches.

Reconcile receipts by job, platform, target ABI and profile against the
frozen workflow and verifier branches. Count actual wheel installations,
typing environments, sdist rebuilds and local roles separately. Flag missing
or duplicate receipts. Preserve original counts alongside any corrections.

For relocated macOS Python frameworks, verify the loaded framework,
OpenSSL libraries and trusted CA paths for the target interpreter. Check
that pip is available before using it. If needed, scope `DYLD_LIBRARY_PATH`
to the matching unmodified installer libraries and `SSL_CERT_FILE` to a
verified trust store for the local process. Retain diagnostics and environment
receipts. Keep hosted setup-python evidence separate. Never patch interpreter
binaries, disable TLS verification or force GIL state.

### Optional performance qualification

Starting with v1.1.2, release qualification does not require a benchmark run.
Follow this subsection only when attaching performance evidence. Use the
contract frozen for the measured version. Record the exact baseline artifacts,
case/ABI set, sampling plan and acceptance limits in the versioned
`.github/release-performance-contract.json`. By default, omit this file. When attaching evidence,
freeze the current contract there and archive it permanently under
`docs/releases/<ver>/records/`. Historical contracts apply only to their own measurements.

Reuse existing collectors and the same complete public expressions. Prepare
controls and a fixed readiness pilot on the new actual artifacts, forecast
remaining cost, and freeze settings before formal samples. Keep every negative
result and use whole-item replacement, not favorable sample selection. Bound
quality-adjustment attempts and record any currently authorized tradeoff; do
not inherit an earlier artifact's exception or write INC/FAIL as strict PASS.

Recompute selected raw controls, group/order statistics, clock/quality checks,
worker identities, provenance and quotas independently. A receipt's digest
does not itself prove its contents. Retain a raw-file hash list and the actual
raw-audit output, then generate the complete v2 performance receipt.

## 6. Certify and push the annotated tag once

Before tagging a release with Pages, run the reviewed Pages checkout's packaged-site
check on the downloaded PR preview. Use the original worker artifacts for that
documentation run and the distribution manifest from the successful product CI
run. Save the site check output (which records lowercase `pass`) separately from
the standalone R16 preview qualification receipt (which records uppercase `PASS`;
by release-process requirement, record `recorded_at` strictly earlier than
tagging, while `tools/release_records.py` rejects `recorded_at > tagger.date`).

Before opening a `candidate` Pages PR against `documentation.yml`, restore
`"source_tag"` (for example `"v2.0.0"`, because `documentation.yml`
unconditionally verifies `target["source_tag"] == "v" + version` even on
`candidate` PRs) and `"verified_ci"` in `documentation/target.json`, and
populate `source_tag`, `source_archive`, and `source_archive_sha256` in
`documentation/_data/source-checkout.json`.

After publication and public readback, roll out Pages in two stages:

- **Stage A (versioned redirect)**: remove any `verified_ci` key from `target.json`,
  populate the published Release/PyPI URLs and all 41 distribution entries (40
  wheels plus the `sdist` verified independently by `ci_profile.py`), keep
  `publication_stage="redirect"` and the previous `default_version`, deploy, and
  archive public readback.
- **Stage B (default switch)**: change `default_version` to the new release in a
  single-line follow-up after Stage A public readback succeeds.

```sh
python3 -I -B "$pages_checkout/documentation/_tools/check_site.py" --preview \
  --site "$preview_site" --producers "$preview_workers" \
  --release-manifest "$sealed_bundle/release-manifest.json" --output "$site_check_result"
```

The check verifies the top-level package and each example environment in both
`_meta/build.json` and the exact version's `_meta/build.json`. The original
worker identifies each environment's wheel. The manifest identifies its
filename, wheel SHA-256, native member and SHA-256, version and source commit.
Keep the Pages source, run/attempt, artifact and checksum in the release identity
index under `r16_pages_preview`.

Only after all current necessary gates pass, create the annotated tag at the
frozen main source. Set `schema` to `rstimes-verified-release-v1` and include
`source_commit`, `version`, `ci_run_id`, `ci_attempt` and `manifest_sha256`.
Use the exact successful `ci.yml` full run on `AresJef/rsTimes` main,
verify every required job and record the SHA-256 of its original manifest.

For v1.1.2 onward, omit both `performance` and `performance_sha256` by default.
To certify performance, include the complete `rstimes-performance-completion-v2`
object and its canonical digest together. A single field, null, empty receipt
or digest mismatch fails verification. Historical releases retain their
original certificates and source-specific validation rules.

Validate locally using the same source-frozen gate functions
before pushing the tag. Save the actual annotated tag object and read it back
remotely. Use an authenticated maintainer channel that really emits the tag
push event; the workflow's ordinary GITHUB_TOKEN does not generally recurse
into a second push-triggered workflow.

Do not move a published tag, recreate binaries or overwrite an existing
release. Preserve its published assets and the evidence bound to them.

## 7. GitHub Release, then the same files to PyPI

[Publication](../.github/workflows/publish.yml) runs exactly three jobs in order.

1. `verify` resolves the annotated tag, audits full CI and downloads the
   certified bundle. It rechecks proofs, recomputes the manifest from source
   and validates any performance receipt. Keep `evidence/ci-attempt-audit.json`
   and `evidence/release-authorization.json` in `release-gate-<R>`. Downstream
   jobs use the producer's `publication-<R>` output, including on retries.
2. `github-release` creates or checks the Release against
   `docs/releases/<tag>.md`, fills missing assets and verifies the result.
   Expect all wheels, the canonical sdist, `release-manifest.json`,
   `SHA256SUMS` and, only when certified, `performance-receipt.json`.
   Save `github-release-receipt-<R>`.
3. `pypi` uses OIDC in the `pypi` environment without checking out code.
   Inline standard-library checks treat the bundle as data, verify local
   checksums and allow an absent version or a matching, non-yanked subset.
   Skip the upload if complete. Read back all 40 wheels and one sdist by
   filename, SHA-256 and size, then stream the public sdist from
   `files.pythonhosted.org` and check its bytes and length. Allow up to ten
   readback attempts 15 seconds apart for transient conditions.
   Save `pypi-readback-receipt-<R>`.

Before each publishing job writes, it rechecks the annotated tag object and
commit and the authorized CI run, attempt, main source and successful result.
Stop on drift. No distribution is rebuilt.

The PyPI identity is configured for this repository/workflow/environment.
Account login and environment configuration do not prove OIDC upload success;
save the actual publishing job and platform readbacks. In an already authorized
release there is no second artificial approval inserted after the tag.

## 8. Public installation is a distinct completion gate

[Public verification](../.github/workflows/verify-published.yml) runs separately
with read-only permissions. It consumes no artifacts from another run. A
completed `Publish verified native distributions` run triggers `workflow_run`.
For the automatic path, `select` checks the payload against GitHub's current
run for the publisher path, push event, completed success, same repository,
absence of pull requests, matching run ID and attempt, and matching commit
and tag. Require a 404 for `refs/heads/<tag>` and exactly three successful
REST job names in that attempt.

- `Resolve the already tested CI bundle`
- `Publish verified files to GitHub`
- `Publish the same verified files with OIDC`

Manual `workflow_dispatch` takes the existing `tag`. Both paths use
[the default-branch resolver](../tools/resolve_public_tag.py) to verify the
annotated tag and certificate, public Release manifest and checksums, PyPI
file set and public sdist bytes. Require both performance fields together or
neither. If declared, download the public receipt and verify its digest and
contents. Only then check out the certified commit into `target-source/`.
Run its matrix and applicable performance validation without `GH_TOKEN`.
Keep `public-select-receipt-<R>` and pass the producer's
`public-verification-metadata-<R>` to the install jobs.

The original matrix determines the job count. `v0.2.0b2` has 32 ordinary
positions in eight `public-install-gil` jobs plus `select` (9 total).
From `v0.2.0b3` through `v1.1.2` there are 48 positions, and `v1.2.0`
has 40. Both use 25 jobs including 16 independent `public-install-t` jobs.
The earlier uncertified `v0.2.0b1` cannot qualify.

Each position checks the downloaded PyPI wheel against the original manifest.
On desktops and in Linux libc containers, ordinary ABIs run sequentially.
Reject pre-existing paths, record each ABI failure and move whole `evidence/`
and `pypi-wheel/` directories aside before continuing. Fail the job if any ABI
failed. Upload only the collected evidence as `public-verification-*`.

The existing verifier installs the downloaded wheel in isolated environments,
reads actual package/native locations and runs the approved public functional
subset, dependency-role and NoGIL checks. Public checks are not described as a
second full functional suite; full installed-wheel CI is the earlier evidence
for those same exact files. Independently download/check the public sdist too.

## 9. Recovery after partial publication

Classify what actually completed: CI, GitHub assets, PyPI files, or public
installation. First read remote state and hashes; a failed local readback does
not prove a failed remote write. Save the original error before recovery.

- If a CI/build/required test fails, do not tag. Fix the actual issue and obtain
  the evidence required for the resulting source/artifacts.
- If GitHub succeeds but PyPI fails, retain the tag and original bundle. The
  existing publisher checks every present file's exact SHA before `skip-existing`
  may fill missing files. Do not republish changed files under the same version.
- If upload succeeds but public installation fails, preserve the readback.
  Repair the verifier only when the evidence identifies a validation defect.
  Retry failed checks while metadata is available, or dispatch
  `gh workflow run verify-published.yml --ref main -f tag="$release_tag"`
  for a fresh read-only verification of the original release. A missing
  declared performance asset blocks installation.

- If a real published product defect is found, withhold a completion claim and
  report its affected scope. Yank/delete/new-version actions require their
  appropriate explicit decision; a validation repair cannot mask a product bug.

Record the main run and any retries/recovery independently. Do not claim one
clean full workflow if completion required a recovery run. An alternative
recovery route that has not actually been executed remains unverified.

## 10. Final local synchronization, procedure and timing report

Use the public verified install identity for the four demo runtime selections.
Keep the oracle-only environment separate; Babel/cytimes are not product
dependencies. Run all four demos from the repository and another directory.
Synchronize approved source/docs locally without overwriting unrelated dirty
work, changing the root branch or staging its existing index.

Store verified facts under `docs/releases/<version>/records/`.
Keep the tagged README fixed.
Post-publication procedure, runtime selection and adoption records use a
separately identified normal follow-up PR and merge. A necessary test-control
repair is identified as verification maintenance and receives its own checks;
it is not called docs-only. Neither kind changes the immutable release tag or
public wheels. Do not push directly to the default branch as a shortcut.
If a change affects product/package payload, do not call it docs-only.

Report actual clean successful timings by platform and ABI, cache state and
major step, plus platform parallel wall times, summed job minutes, full CI wall
time, publishing/public-verification wall time and total effective release
time. These are different measures. Separate failed/debug/recovery runs, and
do not repeat an entire valid matrix just to manufacture an attractive timing.

Completion is reported separately as configuration, actual Actions success,
GitHub publication, PyPI publication and public-package installation success.
Save the final report, completion audit, raw identities and budget settlement.

Use `python3 -I -B tools/release_records.py status "$ledger"` to read the
effective handoff. A completed ledger has no actionable next step or resume
point. Its earlier pause and execution owner are available in the history.
Generate the report sections from the tag, the Pages approval, pytest XML and
the settled clock using
`python3 -I -B tools/release_records.py report "$phase_dir" "$ledger" "$new_report"`.
Choose a new output file. List ordinary passes and passed subtests separately.
A step rechecked during another step's time interval keeps its new receipt.

For the default G2 path, omit both performance fields from the tag
certificate and omit `performance_sha256` from the release index's `r17_tag`.
With performance evidence, verify the certificate's receipt and digest
together and match the digest against `r17_tag`. Reject partial pairs and
mismatches. `tools/release_records.py` supports the default G2 path without
a performance receipt. Never fabricate a receipt.

## Release records

[Release archive](releases/) separates release notes from artifact evidence.
Published [v2.0.0 notes](releases/v2.0.0.md) explain migration and contract
changes. The [2.0.0 release records](releases/2.0.0/records/README.md) cover
the frozen source, publication, public installs, Pages rollout and local adoption.
Published [v1.2.0 notes](releases/v1.2.0.md) summarize 1.2.0 user-facing changes,
and [1.2.0 release records](releases/1.2.0/records/README.md) document the
frozen tag, CI bundle, publication runs, Pages rollout and local adoption.
Check the tag, public files, installation results and Pages independently
before reporting remote status.

Verified releases have artifact manifests for
[2.0.0](releases/2.0.0/records/release-manifest.json),
[1.2.0](releases/1.2.0/records/release-manifest.json),
[1.1.1](releases/1.1.1/records/release-manifest.json),
[1.1.0](releases/1.1.0/records/release-manifest.json) and
[1.0.0](releases/1.0.0/records/release-manifest.json).
Use each version's own records for checksums, scope and recovery.

## Command reference for the next approved release

Run these from the isolated integration checkout. Use the authenticated `gh`
executable already verified for the task; a non-PATH installation should use
its recorded absolute path. Fill the task variables below with the newly approved version and source.

Read-only account and source checks:

```bash
git status --short
git remote -v
git rev-parse HEAD
git rev-parse 'HEAD^{tree}'
gh auth status
gh api repos/AresJef/rsTimes
gh pr view "$release_pr" --repo AresJef/rsTimes \
  --json number,state,isDraft,headRefOid,baseRefOid,mergeable,statusCheckRollup
gh api repos/AresJef/rsTimes/environments/pypi
python -I -B tools/distribution_manifest.py --print-matrix full
python -I -B tools/distribution_manifest.py --print-schedule full
```

The PyPI project/Trusted Publisher and any required owner login are separate
from GitHub CLI authentication. The exact version must also be absent from
PyPI and the proposed tag absent remotely before any new tag is created.
Do not save output containing credential material.

From a separate evidence directory, run the [testing gates](testing.md)
against the installed wheel, including full Pyright checks for 3.13, 3.14
and 3.15 and the public documentation check. Keep fresh evidence for each.
Set `project` to the absolute checkout root and use the installed wheel's
test interpreter (`test_python`) for these additional release checks.

```bash
"$test_python" -I -B -m pytest -p no:cacheprovider \
  "$project"/tests/test_release_*.py "$project/tests/test_public_distribution_gate.py" \
  "$project/tests/test_verify_wheel_arrow.py" "$project/tests/guards"
```

The b3-specific test remains a historical regression. A future contract needs
its own current positive/negative inputs rather than editing it to accept an
old receipt. Use the pinned Actionlint binary for all changed workflow files.

Return to the integration checkout. After review and the required checks,
mark the approved PR ready with `gh pr ready "$release_pr"`. For an authorized
normal merge use `gh pr merge "$release_pr" --merge --match-head-commit "$expected_head"`
with the reviewed full commit SHA. Do not use `--admin`.
Read back main and follow its automatically triggered CI instead of dispatching
a duplicate full build:

```bash
gh run list --repo AresJef/rsTimes --workflow ci.yml \
  --commit "$release_source" --json databaseId,event,headSha,headBranch,status,conclusion
gh run view "$release_ci" --repo AresJef/rsTimes \
  --json jobs,createdAt,startedTime,updatedAt,conclusion,headSha
gh run download "$release_ci" --repo AresJef/rsTimes \
  --name "release-distributions-${release_ci}-${release_attempt}" \
  --dir "$sealed_directory"
```

Retain the original artifact ZIPs and complete paginated run/job metadata too;
the extracted files alone omit their original container provenance. Keep
different attempts and partial captures separate. Save original ZIP bytes
and logs through the artifact and logs APIs.

Recheck the downloaded bundle against the frozen source. Set `wheel_count`
to the length of `release_matrix("full")["include"]`. Put only
distributions in `dist_dir` and write the independent results to a new
`recheck_dir`. Keep the CI manifest and checksums intact.

```bash
python -I -B tools/distribution_manifest.py --directory "$dist_dir" \
  --wheels "$wheel_count" --sdists 1 --complete --output "$recheck_dir/release-manifest.json"
```

`verify_wheel.py` accepts `--directory`, `--platform-id`, `--python-minor`,
`--mode` and `--evidence`. Its t role additionally needs `--free-threaded` and
the qualified `--internal-polars` directory. `wheel_smoke.py` can independently
check a real installed environment with `--expect-version`, `--with-pandas`,
`--with-polars`, and one of `--with-dateutil`/`--without-dateutil`, according to
the actual profile. Run with `-I -B` outside the checkout. Neither tool makes
an ABI-incompatible wheel compatible; use the actual target interpreter.

Create a certificate from the final CI metadata. Run `validate_ci`,
`verify_bundle`, `verify_verification_proofs` and `validate_optional_performance` from `release_candidate`
as the local preflight. When attaching a receipt, complete the current raw
audit first and compute `performance_sha256` with `digest_json`. Save the
JSON file with real newlines.

After the packaged Pages preflight in section 6, the final authorized write is a single immutable annotated tag:

```bash
git tag --annotate --cleanup=verbatim "$release_tag" "$release_source" --file "$certificate_file"
git cat-file -p "$release_tag"
git push origin "refs/tags/${release_tag}"
gh api "repos/AresJef/rsTimes/git/ref/tags/${release_tag}"
```

Follow the tag-triggered `publish.yml` through GitHub publication, PyPI
OIDC upload and readback. Then follow the separate `verify-published.yml`
run through public installation. Before recovery, compare the remote bytes
and use the retry rules in sections 4 and 9.

Starting prompt for a future release:

> Read AGENTS.md, docs/RELEASING.md and the current adoption report. Propose a
> bounded plan for the requested next version, using the current repository and
> actual support matrix. Verify GitHub/PyPI authorization first. Preserve my
> dirty root checkout and immutable past releases. Reuse existing CI, package
> verifier and benchmark tools; validate the actual release artifacts and do
> not transfer older binary timings. State the version, baseline, full required
> scope, budget, account handoffs, and whether commit/push/merge/tag/publication
> are authorized.
> Do not begin publishing until the agreed authorization and current gates hold.
