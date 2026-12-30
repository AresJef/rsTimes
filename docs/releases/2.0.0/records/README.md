# rsTimes 2.0.0 release records

To check a downloaded wheel or source archive, compare its SHA-256 with the
matching filename in [SHA256SUMS](SHA256SUMS). For an installed wheel, find
its filename in [release-manifest.json](release-manifest.json) and compare
the installed native extension with `native_sha256`. The [release summary](release-summary.json)
lists the checks performed on each platform. For migration guidance, read the
[v2.0.0 release notes](../../v2.0.0.md).

## Frozen source and files

| Record | Value |
| --- | --- |
| Annotated tag | `v2.0.0` at `2026-12-30T08:49:40Z` |
| Tag object | `5bfb88850a2c0a7f9a243fb58e3cfc160fa738c8` |
| Source commit | `f9ce5da29dbaf235de0ef657b0266739ddf295c6` |
| Source tree | `56aec946efeb203f67e1393f94bd1d9f3653f17d` |
| Manifest SHA-256 | `e6662972bfcaeddd4431e9156546e10679f40b2fa660a647e84ee3191cbdd821` |
| SHA256SUMS SHA-256 | `3f8c027be0e3221915399c2f0f5c9730a8ac93bdb332d4f0ec62fce85eb80c8b` |
| Source archive SHA-256 | `ffddbe05d74070107c92fabc63e09385190d74ea4e68c0452b617480702dc3ed` |

The G2 certificate omits both `performance` and `performance_sha256`. It makes
no performance claim. The configured matrix covers five CPython ABIs on eight
platforms. The following results come from completed Actions jobs.

## Full installed-wheel regression

[Full CI run 52672542313, attempt 1](https://github.com/AresJef/rsTimes/actions/runs/52672542313/attempts/1)
(run number 146) passed all 32 jobs with no skips, inherited successes,
code failures or mixed rerun artifacts. Bundle `18217548416` contained 40 wheels
and one source archive. Its ZIP SHA-256 was
`46befbfc03193532f9b10ac1298b9fbe19cdd13c4dd3bac7dce043196cb7838e`,
with expiry set to `2027-01-06T06:39:01Z`.

The 155 JUnit XML reports count ordinary passes and additional passed subtests
separately. The official wheels used 111 product installations across 151 test
profiles because some profiles shared installations.

| CI evidence | XML | Ordinary passes | Passed subtests | Skipped | Failures | Errors |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Official wheels | 151 | 3,596,643 | 7,200 | 9,847 | 0 | 0 |
| Independent source rebuilds | 3 | 98,270 | 144 | 61 | 0 | 0 |
| Frozen upstream comparison | 1 | 38,857 | 48 | 37 | 0 | 0 |

## Publication and public installs

[Publish run 52715264774, attempt 1](https://github.com/AresJef/rsTimes/actions/runs/52715264774/attempts/1)
passed all three jobs using the sealed CI bundle.

- [GitHub Release 503663733](https://github.com/AresJef/rsTimes/releases/tag/v2.0.0)
  targeted the frozen commit. All 43 assets matched, including the manifest
  and checksum list. The release body matched the release notes byte for byte.
- [PyPI rsTimes 2.0.0](https://pypi.org/project/rsTimes/2.0.0/) matched all 41
  distributions with zero yanked files. The two sites served identical
  1,093,207-byte source archives. All 218 production inputs matched Git byte
  for byte. This readback did not independently verify PEP 740 attestations
  or the Sigstore signature chain.

[Read-only public verification](https://github.com/AresJef/rsTimes/actions/runs/52717636193/attempts/1)
passed 24 of 25 jobs on attempt 1. The macOS ARM64 3.15t job waited 3,606 seconds
for a hosted runner and was cancelled before any step ran.
[Attempt 2](https://github.com/AresJef/rsTimes/actions/runs/52717636193/attempts/2)
used `--failed` to run that one job and retained 24 successes, reaching 25/25
(`ALL_GREEN`) without rebuilding or uploading files.

All 40 public wheels passed the installation subset. Its 120 XML reports
recorded 1,331,352 ordinary passes, 3,840 passed subtests, 8,248 skips and
zero failures or errors. All 16 free-threaded wheels recorded
`[false, false, false]` for the GIL at startup, after import and after real
work. Local downloads covered the five macOS ARM64 wheels. Evidence for the
other 35 comes from public installation jobs and both sites' metadata.

## Elapsed time and job time

Wall time includes scheduling gaps. The parallel span runs from the first
successful job's start to the last successful job's finish. Job minutes sum
successful job durations, counting concurrent jobs separately and excluding
the cancelled job. These figures describe workflow execution, not library speed.

| Workflow | Wall seconds | Parallel span (s) | Job minutes |
| --- | ---: | ---: | ---: |
| Full CI | 10,871 | 10,867 | 1,566.35 |
| Publish | 924 | 653 | 4.52 |
| Public verification across both attempts | 4,715 | 4,712 | 404.52 |

Full CI uses the REST start-to-update interval. The dispatch record measured
10,892 seconds. Publication through final verification took **5,641 seconds**.
The two verification attempts took 4,095 and 492 seconds, with a gap between
them. The cancelled wait overlapped successful work.

| Major job | Seconds |
| --- | ---: |
| Select matrix / Rust quality / build source archive | 17 / 1,287 / 34 |
| Rebuild Linux musl ARM64 3.15 / macOS ARM64 3.13 / macOS ARM64 3.14t | 1,290 / 910 / 1,109 |
| Upstream comparison / verify bundle | 361 / 70 |
| Resolve bundle / publish to GitHub / publish to PyPI | 48 / 95 / 128 |
| Verify public identity | 18 |

### Full CI wheel steps in seconds

Each ABI column measures the Actions `Verify wheel` step. Free-threaded runtime
cache results appear beside the times (11 hits and 5 misses). No restore was
observed for the regular jobs. Platform spans cover the three wheel jobs per
platform, including gaps. The summary also gives inner verification and test
profile durations.

| Platform | cp313 | cp314 | cp314t | cp315 | cp315t | Platform span |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| linux-arm64 | 1587 | 1500 | 604 hit | 1470 | 873 miss | 4579 |
| linux-musl-arm64 | 1424 | 1346 | 888 hit | 1325 | 1337 hit | 5402 |
| linux-musl-x86_64 | 2558 | 2395 | 743 hit | 2336 | 1026 hit | 7312 |
| linux-x86_64 | 1229 | 1100 | 783 hit | 1093 | 911 hit | 3442 |
| macos-arm64 | 1614 | 1346 | 576 miss | 1268 | 898 hit | 7651 |
| macos-x86_64 | 3085 | 2855 | 1344 miss | 2556 | 2122 miss | 8678 |
| windows-arm64 | 1926 | 1693 | 1057 hit | 2121 | 1105 miss | 5931 |
| windows-x86_64 | 2380 | 2190 | 1078 hit | 2109 | 1066 hit | 6801 |

### Public installation receipts in seconds

Each ABI column measures the installation receipt from start to finish.
Platform spans cover successful installation jobs across attempts. REST
data did not establish cache hits. The summary includes individual command
durations.

| Platform | cp313 | cp314 | cp314t | cp315 | cp315t | Platform span |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| linux-arm64 | 324.27 | 353.65 | 546.33 | 353.46 | 577.73 | 1504 |
| linux-musl-arm64 | 346.77 | 378.18 | 546.37 | 373.94 | 529.48 | 1812 |
| linux-musl-x86_64 | 504.21 | 554.59 | 635.22 | 545.19 | 578.73 | 2108 |
| linux-x86_64 | 366.30 | 391.02 | 585.14 | 379.96 | 618.74 | 1811 |
| macos-arm64 | 380.27 | 355.70 | 399.43 | 342.35 | 414.11 | 2335 |
| macos-x86_64 | 948.17 | 853.61 | 951.55 | 824.68 | 959.06 | 3003 |
| windows-arm64 | 621.44 | 637.35 | 722.40 | 632.34 | 678.18 | 2082 |
| windows-x86_64 | 655.31 | 661.82 | 454.35 | 614.35 | 461.20 | 2050 |

## Documentation rollout

| Stage | PR and head | PR run / attempt | Merge | Deploy run / attempt | Artifact | Result |
| --- | --- | --- | --- | --- | --- | --- |
| R16 preview | #30 `ed25bda0` | 52703503250 / 4 | — | — | 18225440080 | Preview passed before tagging |
| Stage A | #30 `6b2c992a` | 52732261728 / 6 | `74673254` | 52748759218 / 3 | 18245641875 | 21/21 matched, default 1.2.0 |
| Stage B | #31 `3f56f327` | 52763797797 / 8 | `c24207b9` | 52789039595 / 11 | 18270804520 | 23/23 matched, default 2.0.0 |

[R16 attempt 2](https://github.com/AresJef/rsTimes/actions/runs/52703503250/attempts/2)
had 12 successes, 2 failures, 2 skips and no cancellations. On `ubuntu-24.04`,
[Examples / full](https://github.com/AresJef/rsTimes/actions/runs/52703503250/job/163115726629)
failed at step 9 when pip reported `ConnectionResetError(104, 'Connection reset by peer')`
while installing dependencies from `documentation/requirements/full.txt`.
[Documentation acceptance](https://github.com/AresJef/rsTimes/actions/runs/52703503250/job/163121213654)
then failed because it required every profile and the site check to pass.

The other 26 earlier attempts included 47 `macos-15` jobs cancelled in the queue
before a runner picked them up. Those jobs ran zero steps. These cancellations
occurred on R16 attempts 1 and 3, Stage A PR attempts 1–5 and deploy attempts
1–2, and Stage B PR attempts 1–7 and deploy attempts 1–10.

Each final PR check had 15 successes and skipped deployment.
Both deployments passed all 16 jobs. Live checks compared sampled pages and
version entry points with the deployed files. The [documentation site](https://aresjef.github.io/rsTimes/)
served 2.0.0, 1.2.0, 1.1.2, 1.1.1, 1.1.0 and 1.0.0. These checks establish
route availability and file identity only.

## Local macOS ARM64 checks and demos

Before tagging, five offline installs of the official wheels passed native
SHA-256, three-point GIL, date arithmetic and parsing checks. The full
installed-wheel regression counts above come from CI.

After public verification, seven local roles used the five public wheels
under `.local/dev/2.0.0-f9ce5da2`. The adoption checks passed 3,965 targeted
tests, including 50 separate constructor comparisons, with zero skips,
failures or errors. The adoption ledger at `.local/adopted/2.0.0-f9ce5da2`
has manifest SHA-256 `e40cc7c3ae3fe6cfd87ae4451a1011c018fade2b6b99ed5c7bb0c49a49893020`.

At local adoption, `.local/worktrees/pages` was at `76bdd454` and later
fast-forwarded to `c24207b9` after Stage B deployment verification.

The [demo configuration](../../../../demo/runtime.json) selects `public-oracle`
for Delta, Parser and Pydt and `public-main` for Pddt. All four scripts passed
from two working directories (8/8). See the [demo setup guide](../../../../demo/README.md)
to reproduce the environment in another checkout.
