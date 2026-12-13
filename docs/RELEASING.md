# rsTimes release procedure

The current publication baseline is rsTimes v1.1.1. Its [manifest](releases/1.1.1/records/release-manifest.json) and [performance receipt](releases/1.1.1/records/performance-receipt.json) identify the verified release. The [development guide](development.md) identifies the approved local build.

## Authority and immutable inputs

Begin with the current `AGENTS.md`, the approved release plan and its single
ledger. Establish the version, support matrix, scope, optional performance baseline,
budget and authorization for commit, push, merge, tag and publication. A
previous release's authorization, exceptions or remaining budget do not carry
forward. The current release is an example, not a permanent version policy.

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

`ci.yml` separates verification from publication:

- PRs to main run the approved eight-position `pilot` and Rust quality checks.
- Main product/build changes run `full`.
- Manual `pilot` or `full` verification never publishes.
- A tag push is the only publication trigger; there is no `release published`
  trigger and no manual publication bypass.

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

Record the merge source commit and tree. The complete matrix is defined by
`.github/native-matrix.json` and `release_matrix()`, not by a hand-copied table.
The current approved matrix is eight 64-bit platforms × six ordinary/t ABI
roles: 32 ordinary plus 16 t wheels, and one canonical sdist.

Full CI installs the actual produced wheel in isolated environments. It checks
the selected NumPy/pandas/Polars profiles, core-only and Polars-only roles,
typing, stubs, examples, runtime behavior, three independent representative
sdist rebuilds and two isolated frozen-oracle environments. Source-tree test
success is not an installation test. The exact final run/attempt must satisfy
`release_candidate.validate_ci`; pilot or branch-only CI cannot qualify.

Record bootstrap and target interpreters separately. Desktop jobs use their
explicit setup-python patch version; Linux wheel building/testing uses the
interpreter inside the frozen container digest. For example, this run's first
Linux ARM64 pilot used host bootstrap 3.13.17 and actual container target
3.13.18. The ABI role is cp313 in both cases. Use `verification.json` for the
actual tested target; do not copy the host patch into the target evidence or
claim tests on every patch release.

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

Save run/job metadata, failure logs, installation receipts and XML while
artifacts are available. A new source/native requires its own applicable
evidence. Re-run a failed job only when its fixed source and retained artifacts
are still valid; never assemble an apparently complete bundle from unrelated
commits or CI attempts.

## 5. Seal the actual CI bundle

Download the full run's `release-distributions-<run>-<attempt>` bundle. Keep
the original archive, manifest, SHA256SUMS and all 49 distribution files in a
sealed directory. Independently verify every file and native hash, source
identity, supported tag, package resource, stub, `py.typed` and license.
Install the six actual macOS ARM64 wheels in fresh local views and read back
their native paths and loaded identities from outside the source checkout.

An explicitly approved execution-order adjustment may overlap local work on
individually qualified, immutable CI files with the tail of the same full run.
Keep that partial qualification separate. Final certification still requires
all full-CI jobs and the original complete bundle, then byte equality of every
early-used file, native and Python payload. A partial six-wheel manifest must
remain incapable of passing the full release gate. If any relevant input or
artifact changes, invalidate its local qualification and measurements. Do not
run heavy archive capture/extraction alongside timed batches. This run's DE03
used that bounded overlap; it is not authorization for an unrelated future run.

Count actual installation roles from receipts rather than multiplying platform
counts by an assumed fixed number of profiles. Full CI has three to five
profiles depending on ABI/platform, whereas the pilot is deliberately smaller.
This run has 181 native-job install receipts plus three sdist receipts, 184 in
total, and 13 separate local installation roles. Preserve any previous counting
error and its correction rather than rewriting original evidence.

If local validation reuses relocated official macOS Python frameworks, first
check the real framework, OpenSSL library and trusted-CA paths. This run's
controlled t verifier needed the unmodified installer's OpenSSL libraries via
a task-local `DYLD_LIBRARY_PATH`, plus the working host's existing trusted
`SSL_CERT_FILE`; merely locating PythonT.framework did not make SSL available.
Do not guess a pip module exists in a pip-less analysis environment. Retain the
diagnostic and environment receipt. Do not patch interpreter binaries, disable
TLS verification or force GIL state; normal hosted setup-python installations
are a separate environment. These are developer-validation settings, not new
rsTimes runtime requirements.

### Optional performance qualification

Starting with v1.1.2, release qualification does not require a benchmark run.
Follow this subsection only when attaching performance evidence. Use the
contract frozen for the measured version. The retained 1.1.1 contract cannot
certify 1.1.2 measurements.

The versioned `.github/release-performance-contract.json` fixes the necessary
case/ABI set and baseline identities. The signed 1.0.0 release used 105
comparisons across six macOS ARM64 ABIs. Each comparison used 216 pairs and
36 workers, with limits of 3% measurement uncertainty, 5% stability spread
and 5% worst-case cost increase. Future release planning starts with the
actual 1.0.0 artifacts and freezes its own scope and baseline identities.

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
run. Save the check output with the preview receipt.

```sh
python3 -I -B "$pages_checkout/documentation/_tools/check_site.py" --preview \
  --site "$preview_site" --producers "$preview_workers" \
  --release-manifest "$sealed_bundle/release-manifest.json" --output "$preview_receipt"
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
Use the exact successful `ci.yml` full run on `AresJef/rsTimes` main (56/56
jobs) and the SHA-256 of its original manifest.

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

`publish.yml` resolves the tag and the original qualified CI bundle without
compilation. It validates source, full CI, matrix, artifacts and any declared
performance receipt, then uploads the unchanged bundle to workflow storage. The next job
creates/verifies GitHub Release with `docs/releases/<tag>.md` as its body and
uploads 48 wheels, one sdist, `release-manifest.json` and `SHA256SUMS` (51 assets).
A tag with a certified receipt also requires `performance-receipt.json` (52 assets).
The public installation jobs always consume only the two required metadata files.
After GitHub succeeds, the `pypi` environment job obtains GitHub OIDC identity
and publishes the same 49 distributions to PyPI. No long-lived PyPI token is used.

The PyPI identity is configured for this repository/workflow/environment.
Account login and environment configuration do not prove OIDC upload success;
save the actual publishing job and platform readbacks. In an already authorized
release there is no second artificial approval inserted after the tag.

## 8. Public installation is a distinct completion gate

All 48 approved matrix positions download the exact public PyPI version and
verify its filename/SHA/native against the original manifest. Ordinary and t
roles have distinct job labels, artifacts, interpreter ABI paths and flags.
Linux runs in its matching libc container, with metadata dependencies installed
inside that container's actual target interpreter. A host installation does
not install tooling into a container.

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
- If upload succeeds but installation verification fails, repair only the
  validation wiring when that is the demonstrated cause. Use read-only
  `verify-published.yml` with the original tag; it downloads original release
  metadata/files and does not upload or rebuild rsTimes. It checks the tag
  and source, validates the manifest digest, complete matrix and checksums,
  then downloads and validates the performance receipt only if declared.
  A missing declared asset blocks all 48 public installation jobs.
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

Finalize this document only after replacing pending facts with actual records.
Summarize the verified public release in AGENTS. Keep the tagged README fixed.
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

## Verified publication record for 1.1.1

The annotated `v1.1.1` tag points to `5039f6cdba69baae96f284c0d55538517e86de16` (tree `d34fe1617d5f301b88d3f486758caf1dba2bf00f`).
[The full product CI](https://github.com/AresJef/rsTimes/actions/runs/45274210873) passed all 56 required jobs on attempt 1.
[GitHub Release](https://github.com/AresJef/rsTimes/releases/tag/v1.1.1) and
[PyPI](https://pypi.org/project/rsTimes/1.1.1/) carry the same 48 wheels and one
canonical sdist. All 48 native installation positions passed, including 16
free-threaded positions. The 143 necessary performance comparisons with the
matching 1.1.0 wheels passed on six macOS ARM64 ABIs.
[Release manifest](releases/1.1.1/records/release-manifest.json) ·
[SHA-256 checksums](releases/1.1.1/records/SHA256SUMS) ·
[Performance receipt](releases/1.1.1/records/performance-receipt.json).

[Pages stage A](https://github.com/AresJef/rsTimes/actions/runs/45310770710) published the 1.1.1
exact-version pages while 1.1.0 was the default. [Pages stage B](https://github.com/AresJef/rsTimes/actions/runs/45314240252)
made 1.1.1 the default. The exact 1.0.0 and 1.1.0 sites and the stage A archive
remain available for verification and recovery.

The [pre-tag Pages preview](https://github.com/AresJef/rsTimes/actions/runs/45292399642)
records the documentation approval separately. The local post-release correction
replays the final metadata checks, distinguishes pytest cases from subtests,
and records the closed state of the handoff. [Local evidence and recovery](releases/1.1.1/records/README.md).

## Verified publication record for 1.1.0

The annotated `v1.1.0` tag points to `f356fa83f1afcb1ea518cd4d655b7c3e67f3ce1c`
(tree `9596d4ce8e32e3123434884a85b69493099a9003`). [The full product CI](https://github.com/AresJef/rsTimes/actions/runs/44906617934)
passed all 56 required jobs on its first attempt. The [GitHub Release](https://github.com/AresJef/rsTimes/releases/tag/v1.1.0)
and [PyPI](https://pypi.org/project/rsTimes/1.1.0/) carry the same 48 wheels and
one canonical sdist. All 48 public installation positions passed. The six
macOS ARM64 ABI comparisons cover 105 required cases against the corresponding
1.0.0 wheels. All 105 met the precision, stability, and protection limits.
[Release manifest](releases/1.1.0/records/release-manifest.json) · [SHA-256 checksums](releases/1.1.0/records/SHA256SUMS) · [Performance receipt](releases/1.1.0/records/performance-receipt.json).

The [first Pages deployment](https://github.com/AresJef/rsTimes/actions/runs/44928578308) made both exact versions
public while keeping 1.0.0 as the default. The [second deployment](https://github.com/AresJef/rsTimes/actions/runs/44931121605)
made 1.1.0 the default. Verify the two exact versions before changing the
default in a later release. Keep the exact prior site and the prior product
artifacts available for recovery. [Default documentation](https://aresjef.github.io/rsTimes/) · [1.0.0 documentation](https://aresjef.github.io/rsTimes/1.0.0/).

## Verified publication record for 1.0.0

The first stable release is available by its Git tag, on PyPI, and at its exact documentation URL. The local development baseline is 1.1.1. The Pages worktree keeps the source archives needed to serve historical URLs. [Release](https://github.com/AresJef/rsTimes/releases/tag/v1.0.0) · [Publication record](https://pypi.org/project/rsTimes/1.0.0/) · [Exact documentation](https://aresjef.github.io/rsTimes/1.0.0/).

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
python tools/distribution_manifest.py --print-matrix full
```

The PyPI project/Trusted Publisher and any required owner login are separate
from GitHub CLI authentication. The exact version must also be absent from
PyPI and the proposed tag absent remotely before any new tag is created.
Do not save output containing credential material.

Useful existing local gates, with the task's qualified Python/Node environment:

```bash
python -I -B -m pytest tests/test_release_candidate.py tests/test_release_b3_gate.py
python -I -B tools/check_typing.py --full --python-version 3.12 \
  --evidence-dir "$typing_evidence"
python -I -B tools/check_public_docs.py --evidence-dir "$docs_evidence"
```

The b3-specific test remains a historical regression. A future contract needs
its own current positive/negative inputs rather than editing it to accept an
old receipt. The existing CI also checks the approved 3.14 and 3.15 language
views. Use the pinned Actionlint binary for all changed workflow files.

After applicable PR checks and review, use normal merge with an exact expected
head. For example, `gh pr ready` and `gh pr merge --merge --match-head-commit`
provide the CLI equivalents of the connector actions. Do not use `--admin`.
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
different attempts and partial captures separate. The task's existing capture
helper uses the artifact API to retain original ZIP bytes and original logs.

Use `distribution_manifest.py` to recheck the actual downloaded bundle against
the frozen source. Pass the approved matrix count from `release_matrix()` to
`--wheels`, plus `--sdists 1 --complete`. Do not place checksum/receipt files in
the `dist/` directory: that directory must contain distributions only. Keep the
CI's original manifest and checksums; write the independent recheck elsewhere.

`verify_wheel.py` accepts `--directory`, `--platform-id`, `--python-minor`,
`--mode` and `--evidence`. Its t role additionally needs `--free-threaded` and
the qualified `--internal-polars` directory. `wheel_smoke.py` can independently
check a real installed environment with `--expect-version`, `--with-pandas`,
`--with-polars`, and one of `--with-dateutil`/`--without-dateutil`, according to
the actual profile. Run with `-I -B` outside the checkout. Neither tool makes
an ABI-incompatible wheel compatible; use the actual target interpreter.

Create a certificate from the final CI metadata. Run `validate_ci`,
`verify_bundle` and `validate_optional_performance` from `release_candidate`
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

Follow the tag-triggered `publish.yml`. Its jobs perform GitHub publication,
OIDC PyPI upload and actual public installation in that order. The only manual
workflow used for public recovery is the read-only `verify-published.yml` with
its explicit `tag` input. It has no upload or compilation permission for
rsTimes. Before any recovery, verify what already exists and compare bytes.

Starting prompt for a future release:

> Read AGENTS.md, docs/RELEASING.md and the current adoption report. Propose a
> bounded plan for the requested next version, using the current repository and
> actual support matrix. Verify GitHub/PyPI authorization first. Preserve my
> dirty root checkout and immutable past releases. Reuse existing CI, package
> verifier and benchmark tools; validate the actual release artifacts and do
> not transfer older binary timings. State the version, baseline, full required
> scope, budget, account handoffs, and whether commit/push/merge/tag/publication
> are authorized. Keep 30-minute self-questioning corrections and reports.
> Do not begin publishing until the agreed authorization and current gates hold.
