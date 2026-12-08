---
title: Windmill 1.864 schedule failure handling and the VictoriaMetrics import API
description: Windmill CE has no schedule error handler (Enterprise only); wmill script state; VictoriaMetrics /api/v1/import/prometheus for pushed job status.
published: true
tags:
- api-reference
- current
- reference
- external
editor: markdown
date: '2026-12-05T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# Windmill 1.864 schedule failure handling and the VictoriaMetrics import API

> **ID:** REF-windmill-1-864-schedule-failure-handling-and-the-victoriamet · **Type:** api-reference · **Status:** current · **Updated:** 2026-12-05 · **Source:** Homelab/homelab-iac · commit [46a466201415](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/46a4662014150d26f1e2f3ee706f3072ca3de0cd/docs/reference/external/windmill-1-864-schedule-failure-handling-and-the-victoriamet.md) · `docs/reference/external/windmill-1-864-schedule-failure-handling-and-the-victoriamet.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/windmill-1-864-schedule-failure-handling-and-the-victoriamet.md)
>
> **Related:** [TASK-056 — Plane as the program's task interface: API integration for tasks, dependencies, boards and agent assignments](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-056-plane-as-the-program-s-task-interface-api-integration-for-ta.md)

## Purpose

How the Plane reconciliation (`windmill/f/plane/reconcile.py`) and the worker broker (`scripts/plane_broker.py`)
report failures to the platform's alert route (TASK-056, docs/guides/plane.md "Failure visibility and alerting").

## Endpoint or function

- Windmill: `wmill.get_state()`, `wmill.set_state(value)` (Python client); the schedule's `on_failure` is not
  available here (below).
- VictoriaMetrics: `POST /api/v1/import/prometheus`.

## Parameters

| Name | Type | Required | Description |
|------|------|----------|-------------|
| body | text | yes | Prometheus exposition format, one sample per line |
| `timestamp` (query) | integer, ms | no | time for lines without one; not used here (server time) |

## Request

```http
POST /api/v1/import/prometheus HTTP/1.1
Content-Type: text/plain

homelab_job_consecutive_failures{job="plane-broker",instance="mgmt-control-01"} 0
```

## Response

A 2xx status with no body on success (the documentation names no code); parse errors are not always returned.

## Usage example

`scripts/plane_broker.py` `metrics_text` and `push_metrics`; `windmill/f/plane/reconcile.py` `report`.

## Windmill: schedule error handler

- A schedule's error handler ("add a special script or flow to execute in case of an error") is an **Enterprise
  Edition** feature: "Schedule error handler is an Enterprise Edition feature."
  \[verified: https://www.windmill.dev/docs/core_concepts/scheduling, 2026-12-04\]
- The deployed image is `ghcr.io/windmill-labs/windmill:1.864.1` (`services/windmill/compose.yml`), the Community
  Edition: no `on_failure` on the schedule. \[observed: project\]
- The workspace error handler is documented with a `schedule_path` argument; the page does not say it is available
  in the Community Edition. \[unverified\]
- Hence the script reports itself: `wmill.get_state()` / `wmill.set_state(value)` keep a value across runs of the
  same script (a resource of type `state`) \[verified: PyPI `wmill` README and the Windmill docs\]; whether the state
  is separate per schedule is not documented \[unverified\]. `WM_SCHEDULE_PATH` is set in a job a schedule started
  \[inferred: Windmill's job environment variables\]; a manual run has none and pushes nothing.

## Windmill: queued and running jobs of a script

`GET /api/w/{workspace}/jobs/queue/list?script_path_exact=f/plane/reconcile` (bearer token; OpenAPI of 1.864.1,
operation `listQueue`) answers a JSON array of `QueuedJob` objects: the jobs of that script that are queued or
running (`running: true` once a worker took it); an empty array when none. `scripts/plane-sync.py migrate --apply`
refuses unless this array is empty and `schedules/get` for `f/plane/reconcile_every_15min` answers disabled or 404
(`migrate_refusal`, asked once at the start of the apply, no override; `tests/plane-sync.py` and
`tests/plane-orchestration.py` against a fake). Not yet exercised against the live instance: before the first live
migration the lead starts `f/plane/reconcile` by hand and checks that this call lists it with the lead's token.

## VictoriaMetrics: import API

`POST /api/v1/import/prometheus` with a body in Prometheus exposition format (`name{labels} value [timestamp]`, one
per line); a line without a timestamp gets "the current timestamp ... during data ingestion". The documentation does
not name the success status (the code accepts any 2xx; urllib raises for 4xx and 5xx), and warns that import APIs
"may not return parsing errors to the client" (`vm_rows_invalid_total` counts them).
\[verified: https://docs.victoriametrics.com/victoriametrics/single-server-victoriametrics/, "How to import data in
Prometheus exposition format", 2026-12-04\] No credential in this deployment (port 8428 on `infra-observability-01`,
admitted by its firewall for the workstation, the edge pair and the k3s servers). \[observed: project\]

## Known limitations

- Anything that reaches the import API can write the same series (no authentication).
- A series is current for 5 minutes (`-search.maxStalenessInterval=5m`): the rules read `last_over_time(...)`.

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-04 | read official documentation; offline tests with a local HTTP server (tests/plane-broker.py test_metrics, tests/plane-orchestration.py test_windmill) | not yet verified against a live call |
