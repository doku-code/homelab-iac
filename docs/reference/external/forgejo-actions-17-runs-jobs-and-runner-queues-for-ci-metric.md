---
title: 'Forgejo Actions 17: runs, jobs and tasks for CI metrics'
description: The Actions endpoints the CI collector reads (runs, a run, its jobs, tasks), read live 2026-12-07; jobs carry no times, their tasks do
published: true
tags:
- api-reference
- current
- reference
- external
- forgejo
- ci
- observability
editor: markdown
date: '2026-12-07T00:00:00.000Z'
dateCreated: '2026-12-07T00:00:00.000Z'
---

# Forgejo Actions 17: runs, jobs and tasks for CI metrics

> **ID:** REF-forgejo-actions-17-runs-jobs-and-runner-queues-for-ci-metric · **Type:** api-reference · **Status:** current · **Updated:** 2026-12-07 · **Source:** Homelab/homelab-iac · commit [d93000fb6cda](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/d93000fb6cda59389012c16a610af2134ea1bd35/docs/reference/external/forgejo-actions-17-runs-jobs-and-runner-queues-for-ci-metric.md) · `docs/reference/external/forgejo-actions-17-runs-jobs-and-runner-queues-for-ci-metric.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/forgejo-actions-17-runs-jobs-and-runner-queues-for-ci-metric.md)
>
> **Related:** [Forgejo Actions 17.0: artifact actions and job logs](/docs/reference/external/forgejo-actions-17-0-artifact-actions-and-job-logs) · [Forgejo 17 Actions: workflows of fork pull requests need approval](/docs/reference/external/forgejo-17-actions-workflows-of-fork-pull-requests-need-appr) · [TASK-112 — CI performance reporting, history in VictoriaMetrics and regression detection across the repositories](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-112-ci-performance-reporting-history-in-victoriametrics-and-regr.md) · [M024 — CI/CD performance: runner pool, runtime images, caching, workflow architecture and observability](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M024-ci-cd-performance-runner-pool-runtime-images-caching-workflo.md)

## Purpose

What `scripts/ci-collector.py` (TASK-112) reads to compute queue time, duration and conclusion per workflow, duration
and conclusion per job, and the running and waiting jobs per runner label. Read live and anonymously by the lead on
2026-12-07 (\[observed: live\]); what those reads could not show is marked "to verify live".

## Endpoint or function

| Call | What the collector takes from it | Confidence |
|------|----------------------------------|------------|
| `GET /api/v1/repos/{owner}/{repo}/actions/runs?limit=&page=` | the runs, newest first | \[observed: live\] `limit=50` returns 50, `page` honoured, ids descending; 844 runs over 17 pages |
| `GET /api/v1/repos/{owner}/{repo}/actions/runs/{run_id}` | one run again (a run that was in progress) | \[observed: live\] 200, the same keys as a list item |
| `GET /api/v1/repos/{owner}/{repo}/actions/runs/{run_id}/jobs` | a run's jobs | \[observed: live\] a bare JSON list |
| `GET /api/v1/repos/{owner}/{repo}/actions/tasks?limit=&page=` | the jobs' times | \[observed: live\] 200 anonymously; `page` honoured, ids descending with gaps |

`GET …/actions/runners/jobs` (waiting and running jobs by label, the fork-pull-request reference) is not used: the
jobs of the runs in progress give the count per label for the listed repositories.

## Parameters

| Name | Type | Required | Description |
|------|------|----------|-------------|
| `limit` | int | no | page size; 50 returns 50 \[observed: live\] |
| `page` | int | no | 1-based page number \[observed: live, runs and tasks\] |

Authentication: none for a public repository (runs, jobs and tasks read anonymously \[observed: live\]); otherwise
`Authorization: token <read-only token>` (scope `read:repository`).

## Request

```http
GET /api/v1/repos/Homelab/homelab-iac/actions/runs?limit=50&page=1
GET /api/v1/repos/Homelab/homelab-iac/actions/runs/1729/jobs
GET /api/v1/repos/Homelab/homelab-iac/actions/tasks?limit=50&page=1
```

## Response

Runs list: `{"total_count": 844, "workflow_runs": [...]}`. A run's keys \[observed: live\]: `id` (1729), `index_in_repo`
(844, the number the web interface shows), `workflow_id` (the file, `validate.yml`), `status`, `event` and
`trigger_event` (`push`; the empty string on 9 of 844), `created`, `started`, `stopped`, `updated` (RFC 3339),
`duration` (nanoseconds), `commit_sha`, `prettyref`, `title`, `html_url`, `is_fork_pull_request`, `need_approval`,
`approved_by`, `ScheduleID`, `event_payload`, `repository`, `trigger_user`. No `run_number`, `conclusion`, `name`,
`head_branch` or `run_attempt`.

A run cancelled or skipped before it started (43 of 844): `started` is present and **null**, `duration` absent,
`created` and `stopped` real times (run 1612). No run has `started` before `created`. A cancelled run that had started
carries all three times. The collector treats null, absent, empty, any time at or before the epoch and any time before
the run's `created` as unset.

Job (a list item of `…/jobs`) \[observed: live\]: `id`, `run_id`, `name`, `status`, `runs_on` (a list), `attempt`,
`task_id`, `handle`, `html_url`, `needs`, `owner_id`, `repo_id`. **No time of any kind.** `task_id` is 0 for a job no
runner took (run 1612's cancelled job).

Task (`workflow_runs[]` of `…/tasks`, the same key name as the runs list) \[observed: live\]: `id` (equal to a job's
`task_id`), `name`, `workflow_id`, `run_number` (the run's `index_in_repo`), `head_branch`, `head_sha`, `event`,
`status`, `display_title`, `url`, `created_at`, `run_started_at`, `updated_at`. For a finished task `created_at` and
`run_started_at` equal the run's `started` and `updated_at` equals its `stopped` (one-job run 1729). The collector's
job duration is `updated_at - run_started_at` of a finished task in the job's status, kept only inside the run's
`[started, stopped]`: a running task's `updated_at` is a heartbeat, and a later update of an old task is not an end.
A job's wait for a runner is not exposed: the task is created when a runner takes the job.

Statuses: `success`, `failure`, `cancelled`, `skipped` on all 844 runs \[observed: live\]. The words of a run or job in
progress (`waiting`, `running`, `blocked`, `unknown` in Forgejo's source) — to verify live: no run was in progress
during the reads. The collector keeps a run with any other word pending and counts it in its report.

Re-run: Forgejo re-runs a run under the same id with a new attempt (`attempt` 2, a new task) — to verify live: every
job of the 40 newest runs has `attempt` 1, no re-run existed to read.

Deleted or renamed repository: 404 on the runs list \[observed: live\].

## Usage example

```sh
API=https://git.doku-lab.net/api/v1 R=repos/Homelab/homelab-iac/actions
curl -s "$API/$R/runs?limit=2&page=1" | python3 -m json.tool | head -60
curl -s "$API/$R/runs/<id>/jobs" | python3 -m json.tool
curl -s "$API/$R/tasks?limit=5&page=1" | python3 -c 'import json,sys; print([(t["id"], t["status"], t["run_started_at"], t["updated_at"]) for t in json.load(sys.stdin)["workflow_runs"]])'
```

Read-only and anonymous. While a run is in progress, the first two show the status words this page still marks.

## Known limitations

- Job queue time cannot be measured from this API (above).
- Tasks are read newest first: a job of an old run needs as many task pages as the tasks since; the collector reads at
  most 20 pages (1000 tasks) and counts a job whose task it did not find.

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-07 | written offline from the two references beside this one | superseded by the live reads below |
| 2026-12-07 | two anonymous live reads by the lead (runs pages 1–17, a run, its jobs, tasks pages 1–2, a 404, run 1612 raw) | the shapes above; in-progress status words and re-runs not seen |
