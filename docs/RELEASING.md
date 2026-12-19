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

`ci.yml` separates verification from publication:

- PRs to main run the approved `pilot` and Rust quality checks.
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
Derive ordinary and free-threaded wheel counts from the approved platform
and ABI combinations. For 1.2.0, expect 40 wheels and one canonical sdist.
Check the `Verify complete native wheel and sdist bundle` job.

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

Save run/job metadata, failure logs, installation receipts and XML while
artifacts are available. A new source/native requires its own applicable
evidence. Re-run a failed job only when its fixed source and retained artifacts
are still valid; never assemble an apparently complete bundle from unrelated
commits or CI attempts.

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
run. Save the site check output separately from the R16 preview qualification
receipt. Only the latter records the R16 `PASS` decision.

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

`publish.yml` resolves the tag and the original qualified CI bundle without
compilation. It validates source, full CI, matrix, artifacts and any declared
performance receipt, then uploads the unchanged bundle to workflow storage. The next job
creates/verifies GitHub Release with `docs/releases/<tag>.md` as its body and
uploads all matrix wheels, the canonical sdist, `release-manifest.json` and `SHA256SUMS`.
A tag with a certified receipt also requires `performance-receipt.json`.
The public installation jobs always consume only the two required metadata files.
After GitHub succeeds, the `pypi` environment job obtains GitHub OIDC identity
and publishes the same distributions to PyPI. No long-lived PyPI token is used.

The PyPI identity is configured for this repository/workflow/environment.
Account login and environment configuration do not prove OIDC upload success;
save the actual publishing job and platform readbacks. In an already authorized
release there is no second artificial approval inserted after the tag.

## 8. Public installation is a distinct completion gate

All approved matrix positions download the exact public PyPI version and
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
  A missing declared asset blocks all public installation jobs.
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
Published [v1.2.0 notes](releases/v1.2.0.md) summarize user-facing changes,
and [1.2.0 release records](releases/1.2.0/records/README.md) document the
frozen tag, CI bundle, publication runs, Pages rollout and local adoption.
Check the tag, public files, installation results and Pages independently
before reporting remote status.

Verified releases have artifact manifests for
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
python tools/distribution_manifest.py --print-matrix full
```

The PyPI project/Trusted Publisher and any required owner login are separate
from GitHub CLI authentication. The exact version must also be absent from
PyPI and the proposed tag absent remotely before any new tag is created.
Do not save output containing credential material.

Set `project` to the absolute checkout root and run the gates from a
separate evidence directory. Use the installed wheel's test interpreter
(`test_python`) and the qualified Pyright interpreter (`typing_python`)
with pinned Node. Set `ORACLE_PACKAGE` to the verified frozen `cytimes`
package directory in the oracle environment, as in the [development guide](development.md).
Use fresh absolute paths for `typing_evidence` and `docs_evidence`.

```bash
oracle_package="${ORACLE_PACKAGE:?Set ORACLE_PACKAGE to the verified frozen cytimes package directory}"
"$test_python" -I -B -m pytest "$project/tests/test_release_candidate.py" "$project/tests/test_release_b3_gate.py"
for version in 3.13 3.14 3.15; do
  "$typing_python" -I -B "$project/tools/check_typing.py" --full --python-version "$version" \
    --oracle-package "$oracle_package" --evidence-dir "$typing_evidence/$version" || exit 1
done
"$test_python" -I -B "$project/tools/check_public_docs.py" --evidence-dir "$docs_evidence"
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
> are authorized.
> Do not begin publishing until the agreed authorization and current gates hold.
