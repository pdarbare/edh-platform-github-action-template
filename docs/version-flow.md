# Version Flow -- Feature to Production

For the rules behind this flow see
[versioning-and-tagging.md](versioning-and-tagging.md).

## Build Pipeline Steps per Branch

```
                    feature/*           bugfix/*            hotfix/*
                    SNAPSHOT ok         no SNAPSHOT         no SNAPSHOT
                        │                   │                   │
                        │ push              │ push              │ push
                        ▼                   ▼                   ▼
                   ┌─────────────────────────────────────────────────┐
                   │               CI Build                          │
                   │                                                 │
                   │  ✅ PR merge policy check                       │
                   │  ✅ Validate branch & version (Check 0-3)       │
                   │  ✅ Validate Databricks configurations          │
                   │  ✅ Sonar scan + Quality Gate                   │
                   │  ✅ DAB local deploy                            │
                   │  ✅ DAB local destroy                           │
                   │  ✅ Liquibase changelog creation                │
                   │  ❌ Build artifact                              │
                   │  ❌ No publish to S3                            │
                   │  ❌ No tag created                              │
                   └─────────────────────────────────────────────────┘
                        │                   │                   │
                        │ PR merge          │ PR merge          │ PR merge
                        ▼                   ▼                   ▼
                     develop           release/v1.x.x          main
```

`feature/*` fails once its `APP_VERSION` already has a final or `-rc.N` tag.
`hotfix/*` fails unless its `APP_VERSION` equals `main`'s (Check 3).

---

```
     develop                        release/v1.x.x               main
  SNAPSHOT ok                        no SNAPSHOT               no SNAPSHOT
      │                                   │                        │
      │ push                              │ push                   │ push
      ▼                                   ▼                        ▼
 ┌──────────────────┐          ┌──────────────────┐     ┌──────────────────┐
 │    CI Build      │          │    CI Build      │     │    CI Build      │
 │ ──────────────── │          │ ──────────────── │     │ ──────────────── │
 │ ✅ PR policy     │          │ ✅ PR policy     │     │ ✅ PR policy     │
 │ ✅ Version check │          │ ✅ Version check │     │ ✅ Version check │
 │ ✅ Job config    │          │ ✅ Job config    │     │ ✅ Job config    │
 │ ✅ Build artifact│          │ ✅ Build artifact│     │ ✅ Build artifact│
 │ ✅ Publish S3    │          │ ✅ Publish S3    │     │ ✅ Publish S3    │
 │ 🏷️  Tag          │          │ 🏷️  Tag          │     │ 🏷️  Tag          │
 │  v1.x.x-rc.1     │          │  v1.x.x-rc.N     │     │  v1.x.x          │
 │                  │          │                  │     │  (or v1.x.x-fix.N│
 │                  │          │                  │     │   after a hotfix)│
 └────────┬─────────┘          └────────┬─────────┘     └────────┬─────────┘
          │                             │                         │
          │ auto trigger                │ auto trigger            │ auto trigger
          ▼                             ▼                         ▼
   ┌─────────────┐              ┌─────────────┐           ┌─────────────┐
   │ Deploy DEV  │              │ Deploy TST  │           │ Deploy PRD  │
   │ ─────────── │              │ ─────────── │           │ ─────────── │
   │ ✅ Check 1  │              │ ✅ Check 1  │           │ ✅ Check 1  │
   │ ✅ Check 2  │              │ ✅ Check 2  │           │ ✅ Check 2  │
   │ ✅ Check 3  │              │ ✅ Check 3  │           │ ✅ Check 3  │
   │ 🔖 Checkout │              │ 🔖 Checkout │           │ 🔖 Checkout │
   │ latest rc   │              │ latest rc   │           │ latest fix, │
   │             │              │             │           │ else final  │
   │ 📥 S3 pull  │              │ 📥 S3 pull  │           │ 📥 S3 pull  │
   │ 🚀 Deploy   │              │ 🚀 Deploy   │           │ ⏳ Approval │
   └─────────────┘              └──────┬──────┘           │ 🚀 Deploy   │
                                       │                   └─────────────┘
                                       │ chain
                                       ▼
                                ┌─────────────┐
                                │ Deploy STG  │
                                │ ─────────── │
                                │ ✅ Check 1  │
                                │ ✅ Check 2  │
                                │ ✅ Check 3  │
                                │ 🔖 Checkout │
                                │ latest rc   │
                                │ 📥 S3 pull  │
                                │ 🚀 Deploy   │
                                └─────────────┘
```

> A PRD deploy can also be started manually from `main` (GitHub Actions ->
> Databricks Deploy Pipeline, `target_env=prd`). PRD always waits for the
> environment approval before it deploys.

### SNAPSHOT on develop

A `develop` push with a `-SNAPSHOT` version publishes nothing and creates no
tag, but it still triggers the DEV deploy. The deploy pipeline then skips the
tag-exists check, the tag checkout and the S3 bundle download, and deploys the
branch checkout instead. It also downloads the packages listed in
`requirements.json`. A SNAPSHOT can only be deployed to `dev` and cannot be
chained to another environment.

---

## Legend

| Symbol | Meaning |
|--------|---------|
| ✅ | Step runs on this branch |
| ❌ | Step skipped on this branch |
| 📦 | Artifact published to S3 |
| 🏷️ | Git tag created, e.g. `v1.2.0-rc.1` |
| 🔖 | `git checkout tags/<resolved tag>` |
| 📥 | Download artifact from S3 |
| 🚀 | Databricks bundle deployed |
| ⏳ | Environment approval required |

---

## Publish and Tag per Branch

| Branch | Publish S3 | Git tag |
|--------|:----------:|---------|
| `feature/*` | ❌ | ❌ |
| `develop` | ✅ | `vX.Y.Z-rc.1` (once per version) |
| `release/*` | ✅ | `vX.Y.Z-rc.N` |
| `bugfix/*` | ❌ | ❌ |
| `hotfix/*` | ❌ | ❌ (the tag is created by the `main` build after the merge) |
| `main` | ✅ | `vX.Y.Z`, then `vX.Y.Z-fix.N` for hotfixes |

> Publish and tag only run when the version is **not SNAPSHOT** and the tag
> does **not already point to this commit** (`tag_exists=false`).

---

## Tag Sequence for One Version (`1.4.13`)

```
develop         v1.4.13-rc.1     first build of 1.4.13
release/v1.4.13 (rc.1 is on this commit -> no new tag)
release/v1.4.13 v1.4.13-rc.2     after a bugfix is merged
release/v1.4.13 v1.4.13-rc.3     after another bugfix
main            v1.4.13          release merged into main
main            v1.4.13-fix.1    hotfix merged into main
main            v1.4.13-fix.2    second hotfix

release/v1.4.13 after v1.4.13 exists  -> BUILD FAILS (version already released)
develop with 1.4.13 after rc.1 exists -> BUILD FAILS (increase APP_VERSION)
```

---

## Deploy Trigger per Branch

| Branch | Auto deploy | Environment | Version deployed |
|--------|:-----------:|-------------|------------------|
| `develop` | ✅ Auto | DEV | latest `X.Y.Z-rc.N`, or the branch checkout for a SNAPSHOT |
| `release/*` | ✅ Auto | TST → STG (chain) | latest `X.Y.Z-rc.N` |
| `main` | ✅ Auto, ⏳ approval first | PRD | latest `X.Y.Z-fix.N`, else `X.Y.Z` |

`app_source` shortcuts for a manual deploy:

| `app_source` | Deploys |
|--------------|---------|
| `1.4.13` | latest `-fix.N` on `main` / `prd`, otherwise latest `-rc.N`; the final tag if there is none |
| `1.4.13-rc.N` | exactly that release candidate; **rejected** from `main` and for `prd` |
| `1.4.13-fix.N` | exactly that hotfix |
| `1.4.13-fix.0` | the original final release `1.4.13` |
| `1.4.13-SNAPSHOT` | the `develop` branch checkout, `dev` only |
