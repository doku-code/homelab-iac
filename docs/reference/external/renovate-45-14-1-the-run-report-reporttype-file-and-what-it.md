---
title: 'Renovate 45.14.1: the run report (reportType file) and what it holds'
description: 'Renovate 45.14.1 reportType file: per repository packageFiles (updates, release dates, vulnerability flag) and branches (PR, result); read by versions.py'
published: true
tags:
- api-reference
- current
- reference
- external
- renovate
editor: markdown
date: '2026-12-08T00:00:00.000Z'
dateCreated: '2026-12-08T00:00:00.000Z'
---

# Renovate 45.14.1: the run report (reportType file) and what it holds

> **ID:** REF-renovate-45-14-1-the-run-report-reporttype-file-and-what-it · **Type:** api-reference · **Status:** current · **Updated:** 2026-12-08 · **Source:** Homelab/homelab-iac · commit [88344b5290a7](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/88344b5290a7f5e79b1d9dd0bf63dba4b2945d86/docs/reference/external/renovate-45-14-1-the-run-report-reporttype-file-and-what-it.md) · `docs/reference/external/renovate-45-14-1-the-run-report-reporttype-file-and-what-it.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/renovate-45-14-1-the-run-report-reporttype-file-and-what-it.md)
>
> **Related:** [TASK-131 — Software lifecycle visibility: live, desired and upstream versions on one Grafana dashboard, with proportionate alerts](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-131-software-lifecycle-visibility-live-desired-and-upstream-vers.md) · [TASK-130 — Renovate in operation: audit of runs and limits, dependency coverage inventory, custom managers and the risk-based policy](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-130-renovate-in-operation-audit-of-runs-and-limits-dependency-co.md)

## Purpose

The version metrics (TASK-131, [services/renovate/README.md](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/renovate/README.md#version-metrics)):
the Renovate CronJob writes its run report, and its last container (`services/renovate/versions.py`) turns it into
gauges. The coverage refresh (TASK-130, `scripts/renovate-coverage.py --dry-run`) reads the same report from a local
lookup-only run (`--report-type=file --report-path=…`).

## Endpoint or function

Global (self-hosted) options, in `config.js` or as `--report-type` / `--report-path` / `RENOVATE_REPORT_TYPE`:

- `reportType: 'file'` with `reportPath`: one JSON file written at the end of the run \[verified: source,
  `lib/instrumentation/reporting.ts`\]. Other types are `logging` and `s3`; not used here.

## Parameters

| Name | Type | Required | Description |
|------|------|----------|-------------|
| `reportType` | `logging` \| `file` \| `s3` | no | unset: no report; `addBranchStats` and the other collectors do nothing \[verified: source\] |
| `reportPath` | string | with `file` | where the file goes; here `/tmp/report/report.json`, an `emptyDir` of the pod |

## Request

No request: Renovate writes the file itself at the end of its run (`config.js`):

```js
reportType: 'file',
reportPath: '/tmp/report/report.json',
```

## Response

The file's shape (`lib/instrumentation/types.ts`, `Report`, `RepoReport`) \[verified: source\]:

```json
{"problems": [{"level": 40, "msg": "…"}],
 "repositories": {"Owner/repo": {
   "problems": [{"level": 50, "msg": "…"}],
   "branches": [{"branchName": "…", "prNo": 42, "prTitle": "…", "result": "pr-created", "prBlockedBy": "NeedsApproval",
                 "upgrades": [{"depName": "…", "packageFile": "…", "currentValue": "…", "newValue": "…", "updateType": "minor"}]}],
   "packageFiles": {"<manager>": [{"packageFile": "…", "deps": [
     {"depName": "…", "currentValue": "…", "skipReason": "…",
      "updates": [{"newValue": "…", "updateType": "minor", "newDigest": "…", "releaseTimestamp": "…", "isVulnerabilityAlert": true}]}]}]}}}}
```

- `branches`: written by `runBranchSummary` (`lib/workers/repository/finalize/repository-statistics.ts`) through
  `filterDependencyDashboardData`: per branch `baseBranch, branchName, prNo, prTitle, result, prBlockedBy` and the
  upgrades' `datasource, depName, displayPending, fixedVersion, currentVersion, currentValue, currentDigest, newValue,
  newVersion, newDigest, packageFile, updateType, packageName`; the list replaces, never appends \[verified: source\].
  `isVulnerabilityAlert` is not among the upgrade fields: it is read from `packageFiles` updates.
- `result` is a `BranchResult` (`lib/workers/types.ts`): already-existed, automerged, done, error, needs-approval,
  needs-pr-approval, not-scheduled, no-work, pending, pr-created, pr-edited, pr-limit-reached,
  commit-per-run-limit-reached, commit-hourly-limit-reached, branch-limit-reached, rebase, update-not-scheduled,
  minimum-group-size-not-met \[verified: source\]. `prBlockedBy`: BranchAutomerge, NeedsApproval, AwaitingTests,
  RateLimited, Error.
- `packageFiles` deps' `updates` are `LookupUpdate`s (`lib/modules/manager/types.ts`): `releaseTimestamp`,
  `isVulnerabilityAlert`, `newValue`, `updateType` among them \[verified: source\]. Updates switched off by a package
  rule still appear (the rules apply after the lookups are recorded) \[observed: project, TASK-130 dry runs\].
- `problems`: bunyan records (`level` 40 warn, 50 error, 60 fatal) with a free-text `msg`: counted, never copied.

## Usage example

`services/renovate/versions.py --report REPORT --url off --print` on `tests/fixtures/renovate/report.json` (synthetic, in
this shape).

## Known limitations

- No date of a pull request or of an approval request: the age the dashboard shows is the release's.
- `releaseTimestamp` is absent where the datasource gives none (ghcr.io without a github.com token, TASK-130).
- That a real platform run (forgejo, not `--platform=local`) fills `branches` as read in the source: \[unverified\]
  until the first run of the CronJob after TASK-131.

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-08 | read the source at tag 45.14.1 (`lib/instrumentation/reporting.ts`, `types.ts`, `lib/util/cache/repository/types.ts`, `lib/workers/types.ts`, `lib/workers/repository/finalize/repository-statistics.ts`, `lib/modules/manager/types.ts`) | shape as above |
| 2026-12-08 | live run | not yet verified |
