---
title: 'Forgejo Actions 17.0: artifact actions and job logs'
description: On Forgejo 17.0.1 upstream upload/download-artifact v4 stop with GHESNotSupportedError; pin the Forgejo fork's GHES-check-disabled commits; job logs come from the jobs API by job id
published: true
tags:
- api-reference
- current
- reference
- external
- forgejo
- ci
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# Forgejo Actions 17.0: artifact actions and job logs

> **ID:** REF-forgejo-actions-17-0-artifact-actions-and-job-logs · **Type:** api-reference · **Status:** current · **Updated:** 2026-12-04 · **Source:** Homelab/homelab-iac · commit [09605bcf7005](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/09605bcf700525a03c239bea709f260845b4916a/docs/reference/external/forgejo-actions-17-0-artifact-actions-and-job-logs.md) · `docs/reference/external/forgejo-actions-17-0-artifact-actions-and-job-logs.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/forgejo-actions-17-0-artifact-actions-and-job-logs.md)

## Purpose

What the program's Forgejo (17.0.1+gitea-1.22.0, forgejo-runner) accepts for handing files between jobs, and how to
read a job's log without a browser session. Found while releasing `doku.infra` 0.1.0 (TASK-060).

## Endpoint or function

- Actions `forgejo/upload-artifact` and `forgejo/download-artifact` (fork on `data.forgejo.org`; short names resolve
  there on this runner).
- `GET /api/v1/repos/{owner}/{repo}/actions/runs`, `…/actions/runs/{run_id}/jobs`, `…/actions/jobs/{job_id}/logs`.
- `GET /api/v1/repos/{owner}/{repo}/commits/{sha}/status` (combined status, one context per job).

## Parameters

- Artifact actions: pin the fork's patch commits, which only the floating `v4` tags carry:
  `forgejo/upload-artifact@16871d9e8cfcf27ff31822cac382bbb5450f1e1e` (v4.3.1, "disable GHES check") and
  `forgejo/download-artifact@d8d0a99033603453ad2255e58720b460a0555e1e` (v4.1.4, "disable GHES check"). Inputs as
  upstream v4 (`name`, `path`, `if-no-files-found`, `retention-days`).
- Runs API: `limit`; jobs and logs take the run's `id` and the job's `id`, not the number shown in the web interface.

## Request

```sh
curl -s -H "Authorization: token $TOKEN" "$API/repos/$OWNER/$REPO/actions/runs?limit=5"
curl -s -H "Authorization: token $TOKEN" "$API/repos/$OWNER/$REPO/actions/runs/$RUN_ID/jobs"
curl -sL -H "Authorization: token $TOKEN" "$API/repos/$OWNER/$REPO/actions/jobs/$JOB_ID/logs"
```

## Response

- Runs: `{"workflow_runs": [{"id", "run_number", "title", "event", "status", …}]}`.
- Jobs: a JSON list of `{"id", "name", "status", …}`.
- Logs: plain text with timestamps; 404 for a skipped job.

## Usage example

`doku-ansible-collection/.forgejo/workflows/release.yml`: a read-only `verify` job builds the tarball and uploads it
with the pinned fork; the `release` job downloads it, checks the SHA-256 that `verify` printed and creates the release.

## Known limitations

- Upstream `actions/upload-artifact` and `actions/download-artifact` v4 (`@actions/artifact` v2+) stop with
  `GHESNotSupportedError` on Forgejo. The fork's release tags `v4.3.1` and `v4.1.4` are plain upstream mirrors and fail
  the same way.
- The web log route `…/actions/runs/<n>/jobs/<i>/logs` needs a browser session: a token gets 404.
- The combined commit status is `failure` as soon as one job fails: a waiting script must accept only `success`.

## Verification

2026-12-04: the third `v0.1.0` release run of `doku-ansible-collection` (pins above) succeeded in both jobs; the
downloaded asset's SHA-256 equals the one the `verify` job printed. The first two runs (upstream action, then the
mirror tags) failed with `GHESNotSupportedError`, read through the jobs log API.
