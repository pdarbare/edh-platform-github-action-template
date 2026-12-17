# Versioning and Tagging Strategy

## Table of Contents

- [Overview](#overview)
- [Version Format](#version-format)
- [Tag Format](#tag-format)
  - [Base version vs artifact version](#base-version-vs-artifact-version)
- [Branch Strategy](#branch-strategy)
- [Build Pipeline -- Version Checks](#build-pipeline----version-checks)
  - [Check 0 -- SNAPSHOT Policy](#check-0----snapshot-policy)
  - [Check 1 -- Tag Policy](#check-1----tag-policy)
  - [Check 2 -- Release Branch Format and Version Match](#check-2----release-branch-format-and-version-match)
  - [Check 3 -- Hotfix Version Must Match main](#check-3----hotfix-version-must-match-main)
  - [Publish and Tag](#build-pipeline----publish-and-tag)
- [Deploy Pipeline -- Version Checks](#deploy-pipeline----version-checks)
  - [app_source Resolution](#app_source-resolution)
  - [Deploy Version Resolution](#deploy-version-resolution)
  - [Check 1 -- Trigger Branch](#deploy-check-1----trigger-branch-must-match-target-environment)
  - [Check 2 -- Tag Must Exist](#deploy-check-2----tag-must-exist-on-remote)
  - [Check 3 -- Version Ceiling](#deploy-check-3----version-must-not-exceed-applicationproperties)
- [Release Lifecycle Example](#release-lifecycle-example)
- [Where This Is Implemented](#where-this-is-implemented)
- [Quick Reference](#quick-reference)
- [Changes From the Previous Scheme](#changes-from-the-previous-scheme)

---

## Overview

This document describes the versioning and tagging strategy used across the
build and deploy pipelines (`databricks-`, `app-`, `dashboard-` and
`genie-` pipelines all follow the same rules). The strategy ensures:

- Every published artifact is traceable to exactly one Git tag
- The tag name says what the build is: a **release candidate** (`-rc.N`), the
  **final release** (no suffix) or a **hotfix** (`-fix.N`)
- A version that has been tagged is never reused on `develop` / `feature/*`
- A version that has been released cannot be rebuilt from its release branch
- A hotfix never changes the released version
- SNAPSHOT versions never reach a tagged build or a production environment

---

## Version Format

Versions follow **Semantic Versioning (SemVer)**:

```
MAJOR.MINOR.PATCH[-SNAPSHOT]

Examples:
  1.2.0           -> release version
  1.2.0-SNAPSHOT  -> development / work in progress
  1.2.1           -> patch release
```

| Part | Description | Example |
|------|-------------|---------|
| `MAJOR` | Breaking changes | `1` |
| `MINOR` | New features, backward compatible | `2` |
| `PATCH` | Bug fixes, backward compatible | `0` |
| `-SNAPSHOT` | Work in progress -- never tagged or published | `1.2.0-SNAPSHOT` |

The version is defined in one place:

```properties
# application.properties
APP_VERSION=1.2.0
```

`APP_VERSION` is **not** changed to produce `-rc.N` or `-fix.N`. Those
suffixes are added by the build pipeline to the Git tag and the artifact only.

---

## Tag Format

```
vX.Y.Z-rc.N      release candidate   built from develop and release/*
vX.Y.Z           final release       built from main (after merging release/*)
vX.Y.Z-fix.N     hotfix              built from main (after merging hotfix/*)

Examples:
  v1.4.13-rc.1   v1.4.13-rc.2   v1.4.13   v1.4.13-fix.1   v1.4.13-fix.2
```

| Tag | Created by | When | Artifact |
|-----|-----------|------|----------|
| `vX.Y.Z-rc.N` | `develop`, `release/*` | Non-SNAPSHOT push; `N` is the next free number, starting at `1` | `{workflow}-dab-X.Y.Z-rc.N.zip` |
| `vX.Y.Z` | `main` | First build of that version on `main` | `{workflow}-dab-X.Y.Z.zip` |
| `vX.Y.Z-fix.N` | `main` | `vX.Y.Z` already exists on a different commit (a hotfix merge); `N` starts at `1` | `{workflow}-dab-X.Y.Z-fix.N.zip` |

Rules:

- `N` is compared **numerically** (`rc.10` is newer than `rc.9`).
- `-rc.0` and `-fix.0` are never created. In the deploy pipeline,
  `X.Y.Z-fix.0` is accepted as an **alias for the final release `X.Y.Z`**.
- A final tag is created once. Nothing overwrites or moves an existing tag.

### Base version vs artifact version

The build separates the **base** version (what `application.properties` says)
from the **artifact** version (what is tagged and published):

| Output | Meaning | Example |
|--------|---------|---------|
| `app_version` | `APP_VERSION` without `-SNAPSHOT` | `1.4.13` |
| `app_tag` | `v` + `app_version`; the base tag | `v1.4.13` |
| `artifact_version` | Version used for the artifact | `1.4.13-rc.2` |
| `artifact_tag` | Tag created by the "Version Code" step | `v1.4.13-rc.2` |

| Item | Uses |
|------|------|
| `application.properties` `APP_VERSION` | base version |
| `app_version` / `app_tag` outputs | base version |
| Framework wheel, SonarQube project version | base version |
| `app_source` passed from the build pipeline to the deploy pipeline | base version |
| Liquibase release folder, `databricks.yml` `VERSION_TAG` (deploy) | base version |
| Git tag created by "Version Code" | **artifact tag** |
| S3 artifact name | **artifact version** |

`artifact_tag` starts out equal to `app_tag` and is overwritten by Check 1 when
the branch rules call for `-rc.N` or `-fix.N`.

---

## Branch Strategy

```
main
 |
 +-- develop
 |     +-- feature/my-feature
 |     +-- feature/another-feature
 |
 +-- hotfix/fix-123
 |
 +-- release/v1.2.0
       +-- bugfix/fix-456
```

| Branch | Purpose | Version allowed | Tag created |
|--------|---------|-----------------|-------------|
| `feature/*` | New features | SNAPSHOT or release | none |
| `develop` | Integration branch | SNAPSHOT or release | `vX.Y.Z-rc.1` (non-SNAPSHOT only) |
| `release/vX.Y.Z` | Release candidate | Release only, must equal the branch version | `vX.Y.Z-rc.N` |
| `bugfix/*` | Bug fixes on a release branch | Release only | none |
| `hotfix/*` | Emergency fixes on `main` | Release only, must equal `main`'s version | none (the tag is created on `main`) |
| `main` | Production | Release only | `vX.Y.Z`, then `vX.Y.Z-fix.N` |

Pull request policy (checked on PR runs): into `main` only from `release/*` or
`hotfix/*`; into `release/*` only from `bugfix/*`; into `develop` from
`feature/*`, `release/*`, `hotfix/*` or `main`.

---

## Build Pipeline -- Version Checks

The build pipeline runs **four checks** (Check 0 to Check 3) through the
`validate-version` composite action on every `push` / `workflow_dispatch` of
`feature/*`, `bugfix/*`, `release/*`, `hotfix/*`, `develop` and `main`.

The action exposes these outputs:

| Output | Description | Example |
|--------|-------------|---------|
| `app_version` | `APP_VERSION` without `-SNAPSHOT` | `1.4.13` |
| `app_tag` | Base tag | `v1.4.13` |
| `artifact_version` | Version used for the artifact | `1.4.13-rc.1` |
| `artifact_tag` | Tag created by "Version Code" | `v1.4.13-rc.1` |
| `tag_exists` | `true` = publish and tag are skipped (the tag already points to this commit) | `true` / `false` |
| `is_snapshot` | Whether the version is a SNAPSHOT | `true` / `false` |
| `has_release_branches` | Deprecated, always `false` | `false` |

### Check 0 -- SNAPSHOT Policy

> SNAPSHOT versions are only allowed on `develop` and `feature/*`.

| Branch | SNAPSHOT allowed |
|--------|-----------------|
| `develop` | Yes |
| `feature/*` | Yes |
| `release/*`, `bugfix/*`, `hotfix/*`, `main` | No -- build fails |

```
OK       develop       APP_VERSION=1.3.0-SNAPSHOT
OK       feature/xyz   APP_VERSION=1.3.0-SNAPSHOT
BLOCKED  release/v1.2.0  APP_VERSION=1.2.0-SNAPSHOT  -> BUILD FAILS
BLOCKED  hotfix/fix-123  APP_VERSION=1.2.1-SNAPSHOT  -> BUILD FAILS
```

---

### Check 1 -- Tag Policy

> Decides whether the build may proceed and which tag it will create. It looks
> at the final tag `vX.Y.Z` and the `vX.Y.Z-rc.N` / `vX.Y.Z-fix.N` tags on the
> remote.

| Branch | Tags that exist for this version | Result | Tag created |
|--------|----------------------------------|--------|-------------|
| `develop` / `feature/*` | final tag **or any** `-rc.N` (on any commit, including this one) | **BUILD FAILS** -- increase `APP_VERSION` | -- |
| `develop` | none, release version | proceeds | `vX.Y.Z-rc.1` |
| `develop` / `feature/*` | none, SNAPSHOT version | proceeds | none |
| `feature/*` | none, release version | proceeds | none |
| `release/*` | final tag `vX.Y.Z` | **BUILD FAILS** -- version is already released | -- |
| `release/*` | `-rc.N` points to **this** commit | publish and tag skipped (`tag_exists=true`) | -- |
| `release/*` | `-rc.N` only on other commits, or none | proceeds | next `vX.Y.Z-rc.N` |
| `main` | no final tag | proceeds | `vX.Y.Z` |
| `main` | final tag on **this** commit | publish and tag skipped | -- |
| `main` | final tag on a **different** commit (hotfix) | proceeds | next `vX.Y.Z-fix.N` |
| `bugfix/*` / `hotfix/*` | any | never publish or tag; warns if the final tag exists | -- |

Why `develop` and `feature/*` fail:

- A version that already has a release-candidate or final tag is *used up*.
  Every later build on `develop` / `feature/*` must use a new version, so
  versions cannot be reused or silently rebuilt.
- This also applies to a **re-run** of the same commit after `rc.1` was created:
  the re-run fails. Bump `APP_VERSION` to continue.

Why `release/*` fails once the final tag exists:

- After `vX.Y.Z` is on `main`, the release is closed. Further work for that
  version goes through `hotfix/*` (which creates `vX.Y.Z-fix.N`). A new
  release needs a new branch, e.g. `release/v1.4.14` with `APP_VERSION=1.4.14`.

Examples (`APP_VERSION=1.4.13`):

```
develop,  no tags                               -> v1.4.13-rc.1 created
develop,  v1.4.13-rc.1 exists (any commit)      -> BUILD FAILS (increase APP_VERSION)
feature/x, v1.4.13-rc.1 exists                  -> BUILD FAILS (increase APP_VERSION)

release/v1.4.13, rc.1 on this commit (release cut)    -> skip publish, deploy rc.1
release/v1.4.13, rc.1 on other commit (bugfix merged) -> v1.4.13-rc.2 created
release/v1.4.13, v1.4.13 exists                       -> BUILD FAILS

main, no v1.4.13                                -> v1.4.13 created
main, v1.4.13 on another commit (hotfix merged) -> v1.4.13-fix.1 created
main, v1.4.13-fix.1 on another commit           -> v1.4.13-fix.2 created
```

Only the exact version matters: `v1.4.130-rc.1` has no effect on `1.4.13`.

---

### Check 2 -- Release Branch Format and Version Match

> A release branch must be named `release/vMAJOR.MINOR.PATCH` and
> `APP_VERSION` must equal that `MAJOR.MINOR.PATCH` exactly.

```
Branch : release/v1.2.0
APP_VERSION : 1.2.0            -> OK
APP_VERSION : 1.2.5            -> BUILD FAILS (patch mismatch)
APP_VERSION : 1.3.0            -> BUILD FAILS (minor mismatch)
APP_VERSION : 1.2.0-SNAPSHOT   -> BUILD FAILS (SNAPSHOT not allowed)

Branch : release/1.2.0         -> BUILD FAILS (missing 'v')
Branch : release/v1.2          -> BUILD FAILS (two parts)
Branch : release/v1.2.0-rc     -> BUILD FAILS (suffix)
Branch : release/v1.2.0/extra  -> BUILD FAILS (extra segment)
```

Only branches starting with `release/` are checked (`releases/...` is not a
release branch).

---

### Check 3 -- Hotfix Version Must Match main

> On `hotfix/*`, `APP_VERSION` in the branch's `application.properties` must be
> identical to `APP_VERSION` in `origin/main`'s `application.properties`.

A hotfix patches the version that is released on `main`; it never changes it.
The hotfix build itself does not tag. When the hotfix is merged into `main`,
the `main` build sees `vX.Y.Z` on a different commit and creates
`vX.Y.Z-fix.N`.

```
main  APP_VERSION=1.4.13
hotfix/h  APP_VERSION=1.4.13   -> OK
hotfix/h  APP_VERSION=1.4.14   -> BUILD FAILS (set APP_VERSION=1.4.13)
hotfix/h  APP_VERSION=1.4.130  -> BUILD FAILS (exact comparison)
```

The check **fails closed**: if `main` cannot be read (missing branch, missing
`application.properties`, or no `APP_VERSION`), the build fails instead of
skipping the check.

---

### Build Pipeline -- Publish and Tag

After the checks pass, three steps run, only for pushes / manual runs of
`develop`, `release/*` and `main`, and only when the version is **not** a
SNAPSHOT and `tag_exists` is `false`:

1. **Build Artifacts** -- zips the Databricks Asset Bundle as
   `{workflow}-dab-{artifact_version}.zip`
2. **Publish Artifacts** -- uploads the zip to S3
   (`s3://bucket/{domain}/{workflow}/`)
3. **Version Code** -- creates and pushes the annotated tag `{artifact_tag}`
   on the commit. If that tag is already on the remote, tag creation is skipped.

| Branch | Publish to S3 | Git tag |
|--------|:-------------:|---------|
| `feature/*` | no | none |
| `bugfix/*` | no | none |
| `hotfix/*` | no | none |
| `develop` | yes (non-SNAPSHOT) | `vX.Y.Z-rc.1` |
| `release/*` | yes | `vX.Y.Z-rc.N` |
| `main` | yes | `vX.Y.Z` or `vX.Y.Z-fix.N` |

#### Pull requests

A pull request on its own never creates a tag or an artifact. The publish and
tag steps run on the `push` that happens when the PR is merged into the target
branch.

A normal (non-fast-forward) merge creates a **new commit**. So merging
`release/v1.4.13` into `main` always produces the final tag `v1.4.13` on the
new merge commit, and the artifact built on `main` is `1.4.13` (a new build),
not the `1.4.13-rc.N` that was tested on TST/STG.

#### Build Summary

The last step of the build job, **Build Summary**, always runs (even on
failure). It prints a table to the log and to the GitHub job summary page:
status, target env, branch, event, commit, app/artifact version and tag, the
SNAPSHOT and tag-exists flags, the result of Build / Publish / Version Tag
(`done`, `FAILED` or `skipped`), the bundle name, and a note explaining why
nothing was published when that is the case.

#### Destroy-only runs

When a build is started with `destroy_dab=true`, only checkout, branch
metadata, Databricks authentication, Configure AWS, bundle validate and
**DAB local destroy** run. Every version check, publish, tag and deploy step
is skipped, and the deploy jobs are not triggered.

---

## Deploy Pipeline -- Version Checks

The deploy pipeline runs the steps below in the `prepare` job before anything
is deployed. `app_source` is the version (or tag) to deploy.

### app_source Resolution

If the `app_source` input is empty, it is read from `application.properties`
on the branch that matches the target environment:

| Environment | Reads from |
|-------------|-----------|
| `dev` | `origin/develop` |
| `tst`, `stg` | `origin/<trigger branch>` (`release/*`) |
| `prd` | `origin/main` |
| `sbx` | `origin/<trigger branch>` |

A leading `v` and a trailing `-SNAPSHOT` are removed from the value.

---

### Deploy Version Resolution

The **Resolve deploy artifact version** step (in both the `prepare` and
`deploy` jobs, with identical logic) turns `app_source` into the exact tag to
check out and the artifact to download.

| `app_source` | Trigger branch / env | Tag checked out | Artifact |
|--------------|----------------------|-----------------|----------|
| `1.4.13` | `main` or `prd` | latest `v1.4.13-fix.N`, else `v1.4.13` | matching `{workflow}-dab-<version>.zip` |
| `1.4.13` | anything else (`develop`, `release/*`, `sbx`) | latest `v1.4.13-rc.N`, else `v1.4.13` | matching |
| `1.4.13-rc.N` | `develop`, `release/*`, ... | exactly `v1.4.13-rc.N` | `...-dab-1.4.13-rc.N.zip` |
| `1.4.13-rc.N` | `main` **or** target `prd` | **fails** -- release candidates never go to production | -- |
| `1.4.13-fix.N` (N > 0) | any | exactly `v1.4.13-fix.N` | `...-dab-1.4.13-fix.N.zip` |
| `1.4.13-fix.0` | any | exactly `v1.4.13` (alias for the final release) | `...-dab-1.4.13.zip` |
| anything else (e.g. `1.4.13.1`, `abc`) | any | **fails** -- `Invalid app_source` | -- |

```
Remote tags: v1.4.13-rc.1, v1.4.13-rc.2, v1.4.13, v1.4.13-fix.1, v1.4.13-fix.2

app_source = 1.4.13, trigger main / prd   -> deploys 1.4.13-fix.2   (latest hotfix)
app_source = 1.4.13, trigger release/*    -> deploys 1.4.13-rc.2    (latest rc)
app_source = 1.4.13-fix.0                 -> deploys 1.4.13         (the original final release)
app_source = 1.4.13-fix.1                 -> deploys 1.4.13-fix.1   (pinned)
app_source = 1.4.13-rc.1  on release/*    -> deploys 1.4.13-rc.1    (pinned)
app_source = 1.4.13-rc.1  on main / prd   -> FAILS

Remote tags: v1.4.13 only
app_source = 1.4.13, trigger main / prd   -> deploys 1.4.13
```

Details:

- Numbers are compared **numerically**, so `rc.11` is newer than `rc.2`.
- After resolving, `APP_SOURCE` is reset to the **base version** (`1.4.13`).
  Check 1 (branch), Check 3 (version ceiling), the Liquibase release folder and
  the `databricks.yml` `VERSION_TAG` all use the base version. Only the tag
  checkout and the artifact download use the resolved deploy version.
- A chained deploy (`chain_env`) is dispatched with the **resolved** version
  (e.g. `1.4.13-rc.2`), so the next environment deploys exactly the same build
    even if a newer tag is published in between.
- When the build pipeline triggers a deploy it passes the **base** version, so
  DEV/TST/STG deploy the latest `-rc.N`. A PRD deploy (triggered from `main`)
  resolves to the latest `-fix.N`, or the final tag if there is no hotfix yet.

---

### Deploy Check 1 -- Trigger Branch Must Match Target Environment

> The workflow must be triggered from the correct branch for the target
> environment.

| Environment | Required trigger branch | Extra validation |
|-------------|------------------------|-----------------|
| `dev` | `develop` | -- |
| `tst` | `release/*` | branch `major.minor` must equal `app_source` `major.minor` |
| `stg` | `release/*` | branch `major.minor` must equal `app_source` `major.minor` |
| `prd` | `main` | -- |
| `sbx` | any | no restriction |

```
OK       dev  triggered from develop
OK       tst  triggered from release/v1.2.0   (app_source 1.2.x)
OK       prd  triggered from main

BLOCKED  dev  triggered from feature/xyz
BLOCKED  tst  triggered from develop
BLOCKED  tst  triggered from release/v1.1.0   (app_source is 1.2.x)
BLOCKED  prd  triggered from release/v1.2.0
```

> The deploy pipeline compares only `major.minor` of the release branch. The
> build pipeline's Check 2 is stricter and compares `major.minor.patch`.

---

### Deploy Check 2 -- Tag Must Exist on Remote

> The tag of the **resolved deploy version** (`v<deploy_version>`) must exist on
> the remote before anything is deployed.

```
app_source = 1.2.0, tags v1.2.0-rc.1, v1.2.0-rc.2 exist, trigger release/*
  -> resolves to v1.2.0-rc.2 -> OK

app_source = 1.2.0-rc.5, tag v1.2.0-rc.5 missing
  -> BUILD FAILS, recent available tags are printed
```

---

### Deploy Check 3 -- Version Must Not Exceed application.properties

> The **base** `app_source` must be equal to or lower than `APP_VERSION` in
> `application.properties` on the branch that matches the environment (`dev` ->
> `develop`, `tst`/`stg` -> trigger branch, `prd` -> `main`). The `-rc.N` /
> `-fix.N` suffix is ignored (it is checked as `X.Y.Z`).

```
Branch APP_VERSION = 1.2.3

app_source = 1.2.0        -> OK  (1.2.0 <= 1.2.3)
app_source = 1.2.3        -> OK
app_source = 1.2.3-rc.2   -> OK  (checked as 1.2.3)
app_source = 1.2.4        -> BUILD FAILS (1.2.4 > 1.2.3)
```

#### Deployment Summary

The last step of the `deploy` job, **Deployment summary**, always runs. It
prints a table to the log and to the GitHub job summary page: status, mode
(`LIVE` / `DRY RUN`), target env, host, trigger branch, who triggered and (for
`prd`) who approved, the input `app_source`, the resolved base version, the
**deployed version, tag, commit and artifact file name**, the Liquibase action
and release type, the DAB force-deploy flag and the chain env.

> If the `prepare` job fails, the `deploy` job does not start, so no summary is
> printed. The failure is visible in the `prepare` logs.

---

## Release Lifecycle Example

Version `1.4.13`, from first build to a hotfix:

| # | Action | Branch | `APP_VERSION` | Result |
|---|--------|--------|---------------|--------|
| 1 | Feature work | `feature/x` -> `develop` | `1.4.13-SNAPSHOT` | No tag, nothing published |
| 2 | Version is ready, push | `develop` | `1.4.13` | Tag `v1.4.13-rc.1`, artifact `1.4.13-rc.1`, DEV deploys `rc.1` |
| 3 | Any further build on `develop` with this version | `develop` | `1.4.13` | **Fails** -- bump to `1.4.14-SNAPSHOT` first |
| 4 | Cut the release from the tagged commit | `release/v1.4.13` | `1.4.13` | `rc.1` is on this commit: publish skipped, TST/STG deploy `rc.1` |
| 5 | Fix found in testing, merge `bugfix/*` into the release branch | `release/v1.4.13` | `1.4.13` | Tag `v1.4.13-rc.2`, TST/STG deploy `rc.2` |
| 7 | Any later build on `release/v1.4.13` | `release/v1.4.13` | `1.4.13` | **Fails** -- version already released |
| 8 | Production bug: cut `hotfix/h` from `main` | `hotfix/h` | `1.4.13` (must equal `main`) | Quality checks only, no tag |

| 9 | PR `hotfix/h` -> `main` | `main` | `1.4.13` | `v1.4.13` is on another commit: tag `v1.4.13-fix.1`. A PRD deploy with `app_source=1.4.13` now picks up `fix.1` |
Merging `main` back into `develop` brings `APP_VERSION=1.4.13` with it. Because
`v1.4.13-rc.1` exists, the next `develop` build fails until `APP_VERSION` is
raised.

---

## Where This Is Implemented

| What | File | Place |
|------|------|-------|
| Base tag (`app_tag`), SNAPSHOT flag | `.github/actions/validate-version/action.yml` | top of the `run` script |
| Which tag a branch gets (`rc`, final, `fix`), failure rules | same file | Check 1, `resolve_suffixed` helper |
| Release branch format | same file | Check 2 |
| Hotfix equals main | same file | Check 3 |
| Creating and pushing the tag | `*-build-pipeline.yml` | step **Version Code** |
| Bundle / artifact name | `*-build-pipeline.yml` | steps **Generate bundle name**, **Build Artifacts**, **Publish Artifacts** |
| `fix.0` alias, rc-from-main rejection, latest rc / fix lookup | `*-deploy-pipeline.yml` | step **Resolve deploy artifact version** (`prepare` and `deploy` jobs) |
| Trigger-branch / tag-exists / ceiling checks | `*-deploy-pipeline.yml` | Checks 1 to 3 in the `prepare` job |

`*` stands for `databricks`, `app`, `dashboard` and `genie`.

---

## Quick Reference

### Build checks

| Check | Description | Branches |
|-------|-------------|----------|
| Check 0 | SNAPSHOT only on `develop` / `feature/*` | all |
| Check 1 | Tag policy: `rc` / final / `fix` tags, fail on reused versions | all |
| Check 2 | Release branch format + exact `major.minor.patch` match | `release/*` |
| Check 3 | Hotfix `APP_VERSION` equals `main`'s | `hotfix/*` |

### Tags by branch

| Branch | Tag |
|--------|-----|
| `develop` | `vX.Y.Z-rc.1` (once per version) |
| `release/*` | `vX.Y.Z-rc.N` |
| `main` | `vX.Y.Z`, then `vX.Y.Z-fix.N` |
| `feature/*`, `bugfix/*`, `hotfix/*` | none |

### Deploy checks

| Check | Description | Environments |
|-------|-------------|-------------|
| Check 1 | Trigger branch must match env | all |
| Check 2 | Resolved deploy tag must exist on remote | all |
| Check 3 | Base `app_source` <= `application.properties` version | all |

### `app_source` cheat sheet

| Input | Result |
|-------|--------|
| `1.4.13` | `main` / `prd`: latest `-fix.N`, else `1.4.13`. Otherwise: latest `-rc.N`, else `1.4.13` |
| `1.4.13-rc.2` | exactly `rc.2`; rejected from `main` and for `prd` |
| `1.4.13-fix.2` | exactly `fix.2` |
| `1.4.13-fix.0` | exactly `1.4.13` (the final release) |
| *(empty)* | version from `application.properties`, then as `1.4.13` |

### Common error messages and fixes

| Error | Cause | Fix |
|-------|-------|-----|
| `SNAPSHOT versions are not allowed on this branch` | SNAPSHOT outside `develop` / `feature/*` | Remove `-SNAPSHOT` from `APP_VERSION` |
| `version X.Y.Z is already tagged` | `develop` / `feature/*` and the version has a final or `-rc.N` tag | Increase `APP_VERSION` in `application.properties` |
| `Tag 'vX.Y.Z' already exists on remote` | Build on `release/*` after the final tag was created | Create a new release branch for the next version |
| `Release branch version mismatch` | Branch version differs from `APP_VERSION` | Set `APP_VERSION` to exactly the branch's `X.Y.Z` |
| `Invalid release branch name format` | Not `release/vX.Y.Z` | Rename, e.g. `release/v1.2.0` |
| `hotfix APP_VERSION does not match main` | Hotfix changed the version | Set `APP_VERSION` to `main`'s value |
| `Cannot read the 'main' branch` | Check 3 could not read `main` | Make sure `main` exists on the remote and can be fetched |
| `release candidate ... cannot be deployed from main / to prd` | `app_source` is an `-rc.N` for `main` / `prd` | Use `X.Y.Z`, `X.Y.Z-fix.N` or `X.Y.Z-fix.0` |
| `Invalid app_source` | Not `X.Y.Z`, `X.Y.Z-rc.N` or `X.Y.Z-fix.N` | Fix the format (the old `X.Y.Z.N` is no longer valid) |
| `Tag ... does not exist on remote` | Build not run yet, or a pinned tag does not exist | Run the build, or use a tag from the printed list |
| `Deploy version is HIGHER than application.properties` | Deploying an unreleased version | Deploy a version <= the branch `APP_VERSION` |
| `Wrong trigger branch for ... deployment` | Wrong branch for the environment | Trigger from the branch listed in Deploy Check 1 |

### Version increment guide

```
# release/v1.2.0 exists and v1.2.0-rc.1 was tagged on develop
develop APP_VERSION = 1.2.0-SNAPSHOT  <- wrong, the next develop build fails after rc.1
develop APP_VERSION = 1.3.0-SNAPSHOT  <- correct

# next release
create branch release/v1.3.0, APP_VERSION = 1.3.0   <- no SNAPSHOT

# after the release is merged to main and tagged
develop APP_VERSION = 1.4.0-SNAPSHOT  <- raise it again
```

---

## Changes From the Previous Scheme

| Topic | Before | Now |
|-------|--------|-----|
| Re-build tag | `vX.Y.Z.N` suffix when `vX.Y.Z` was on another commit | Removed. Use `-rc.N` / `-fix.N` |
| `develop` / `release/*` tag | `vX.Y.Z` | `vX.Y.Z-rc.N` |
| `main` tag | `vX.Y.Z` or `vX.Y.Z.N` | `vX.Y.Z`, then `vX.Y.Z-fix.N` |
| `develop` re-use of a tagged version | Failed only if the tag existed | Fails on any final or `-rc.N` tag, including the same commit |
| `release/*` after the final tag | Created `vX.Y.Z.N` | Fails |
| Deploy `app_source` | `X.Y.Z`, `X.Y.Z.N`, `X.Y.Z.0` | `X.Y.Z`, `X.Y.Z-rc.N`, `X.Y.Z-fix.N`, `X.Y.Z-fix.0` |
| `-rc.N` to `main` / `prd` | allowed | Rejected |
| Hotfix version | not checked | Must equal `main`'s `APP_VERSION` (Check 3) |
| Old Checks 3-6 (release floor, branch scan, exact match, minor increment) | Removed earlier | Check 3 is now the hotfix check; the old ones stay removed |
