---
id: REF-forgejo-actions-17-runs-jobs-and-runner-queues-for-ci-metric
title: "Forgejo Actions 17: runs, jobs and runner queues for CI metrics"
summary: The read-only Actions endpoints the CI collector reads (runs, one run, a run's jobs), pagination, statuses and time fields; written offline, every field to verify live
type: api-reference
status: needs-revalidation
importance: 3
technology: Forgejo Actions REST API (api/v1)
version: Forgejo 17.0.1+gitea-1.22.0
source: the two Forgejo Actions references beside this one (observed calls); scripts/sdk-release-upload.py (fields it reads); the rest from memory of the Forgejo API, not checked
source_authority: official
verified: 2026-12-07
created: 2026-12-07
updated: 2026-12-07
tags: [reference, external, forgejo, ci, observability]
related: [REF-forgejo-actions-17-0-artifact-actions-and-job-logs, REF-forgejo-17-actions-workflows-of-fork-pull-requests-need-appr]
related_tasks: [TASK-112]
related_milestones: [M024]
related_implementations: [scripts/ci-collector.py]
---

# Forgejo Actions 17: runs, jobs and runner queues for CI metrics

## Purpose

What `scripts/ci-collector.py` (TASK-112) reads to compute queue time, duration and conclusion per workflow and job,
and the running and waiting jobs per runner label. **Written offline, without a call to Forgejo**: a statement marked
"to verify live" is the collector's assumption, and the collector is written to survive it being wrong (a missing time
field skips that measurement and counts it in the report; it never invents a value). The live check is below; once it
is done, replace each mark with what was observed and set `status: current`.

## Endpoint or function

| Call | What the collector takes from it | Confidence |
|------|----------------------------------|------------|
| `GET /api/v1/repos/{owner}/{repo}/actions/runs?limit=&page=` | the runs, newest first | path and `limit` [observed: project, the job-logs reference]; `page` and the order newest first: to verify live |
| `GET /api/v1/repos/{owner}/{repo}/actions/runs/{run_id}` | one run again (a run that was in progress, or re-run) | to verify live |
| `GET /api/v1/repos/{owner}/{repo}/actions/runs/{run_id}/jobs` | a run's jobs | path and that it is a JSON list of `{id, name, status, …}` [observed: project]; the rest to verify live |

`GET …/actions/runners/jobs` (waiting and running jobs by label, the fork-pull-request reference) is **not** used: it
may need more than anonymous read access, and the jobs of the runs in progress give the same count per label.

## Parameters

| Name | Type | Required | Description |
|------|------|----------|-------------|
| `limit` | int | no | page size; Forgejo caps it at its `MAX_RESPONSE_ITEMS` (50 by default) — the cap: to verify live |
| `page` | int | no | 1-based page number — to verify live |

Authentication: none for a public repository (anonymous read of a public repository's Actions — to verify live);
otherwise `Authorization: token <read-only token>` (scope `read:repository`).

## Request

```http
GET /api/v1/repos/Homelab/homelab-iac/actions/runs?limit=50&page=1
GET /api/v1/repos/Homelab/homelab-iac/actions/runs/1234/jobs
```

## Response

Run (`workflow_runs[]` of the list, and the single run). Fields the collector reads, each in the order it tries them:

| Meaning | Field(s) | Confidence |
|---------|----------|------------|
| id | `id` | [observed: project] |
| workflow file | `workflow_id` (the file name, such as `validate.yml`) | [observed: project, sdk-release-upload.py] |
| status | `status` | [observed: project]; values below: to verify live |
| queued at | `created` | to verify live |
| started at | `started` | to verify live |
| ended at | `stopped` | to verify live |
| never used as a label | `commit_sha`, `prettyref`, `run_number` / `index_in_repo`, `title` | [observed: project] for the first two |

Job (the list of `…/jobs`):

| Meaning | Field(s) | Confidence |
|---------|----------|------------|
| id, name, status | `id`, `name`, `status` | [observed: project] |
| runner labels | `runs_on` (a list) | [verified: source] in the fork-pull-request reference |
| attempt | `attempt` | [verified: source] same |
| queued, started, ended | `created`, `started`, `stopped`; else `created_at`, `started_at`, `completed_at` | to verify live: the job object may carry no time at all, then the collector reports jobs without times and measures the run only |

Statuses (Forgejo's `actions.Status`): `success`, `failure`, `cancelled`, `skipped` end a run or job; `waiting`,
`running`, `blocked`, `unknown` do not — to verify live that the API returns these words (not numbers). Times:
RFC 3339 strings; a zero time (`0001-01-01T00:00:00Z`) or an absent field means "not yet" — to verify live.

Re-run: Forgejo re-runs a run **in place** (same run id, the job's `attempt` grows, the run goes back to `waiting`) —
to verify live. The collector notices it by the run's `stopped` time changing and counts the new attempt.

Deleted or renamed repository: 404 on the runs list — to verify live.

## Usage example

```sh
API=https://git.doku-lab.net/api/v1
curl -s "$API/repos/Homelab/homelab-iac/actions/runs?limit=2&page=1" | python3 -m json.tool | head -60
curl -s "$API/repos/Homelab/homelab-iac/actions/runs?limit=2&page=2" | python3 -c 'import json,sys; print([r["id"] for r in json.load(sys.stdin)["workflow_runs"]])'
curl -s "$API/repos/Homelab/homelab-iac/actions/runs/<id>/jobs" | python3 -m json.tool | head -40
curl -s -o /dev/null -w '%{http_code}\n' "$API/repos/Homelab/no-such-repository/actions/runs"
```

Read-only and anonymous; what to compare is in the two tables above.

## Known limitations

- The jobs list may not carry times (to verify live); a job's queue time then is unknown and the dashboard's job
  panels stay empty while the run panels fill.
- A run older than the first collection is never read beyond the collector's first-run page limit.

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-07 | written offline from the two references beside this one and the fields `scripts/sdk-release-upload.py` reads | not verified against a live call: every "to verify live" stands |
