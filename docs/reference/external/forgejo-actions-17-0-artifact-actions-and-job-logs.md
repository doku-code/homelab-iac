---
id: REF-forgejo-actions-17-0-artifact-actions-and-job-logs
title: "Forgejo Actions 17.0: artifact actions and job logs"
summary: On Forgejo 17.0.1 upstream upload/download-artifact v4 stop with GHESNotSupportedError; pin the Forgejo fork's GHES-check-disabled commits; job logs come from the jobs API by job id
type: api-reference
status: current
importance: 3
technology: Forgejo Actions (forgejo-runner), actions/upload-artifact and download-artifact forks
version: Forgejo 17.0.1+gitea-1.22.0; fork commits 16871d9 and d8d0a99
source: observed on the program Forgejo and runner (release runs of doku-ansible-collection, 2026-12-04); fork history on data.forgejo.org
source_authority: official
verified: 2026-12-04
created: 2026-12-04
updated: 2026-12-04
tags: [reference, external, forgejo, ci]
related_tasks: []
related_milestones: []
related_implementations: []
---
# Forgejo Actions 17.0: artifact actions and job logs

Observed on the program's Forgejo (`/api/v1/version`: 17.0.1+gitea-1.22.0) with forgejo-runner, 2026-12-04, while
releasing `doku.infra` 0.1.0 (TASK-060).

## Artifact hand-off between jobs

- Upstream `actions/upload-artifact` and `actions/download-artifact` v4 (`@actions/artifact` v2+) stop with
  `GHESNotSupportedError`: they treat any non-github.com server as GHES.
- The fork on `data.forgejo.org` (`forgejo/upload-artifact`, `forgejo/download-artifact`) carries the fix only on
  commits tagged by the floating `v4` tags. Its release tags `v4.3.1` and `v4.1.4` are plain upstream mirrors and fail
  the same way.
- Pin the patch commits (checked with `git log` on the fork, 2024-03-21, message "disable GHES check"):
  - `forgejo/upload-artifact@16871d9e8cfcf27ff31822cac382bbb5450f1e1e` (v4.3.1 with the GHES check disabled)
  - `forgejo/download-artifact@d8d0a99033603453ad2255e58720b460a0555e1e` (v4.1.4 with the GHES check disabled)
- Short `owner/action` names resolve against `https://data.forgejo.org` on this runner.

## Reading a job's log through the API

- The web route `…/actions/runs/<n>/jobs/<i>/logs` needs a browser session; a token gets 404.
- `GET /api/v1/repos/{owner}/{repo}/actions/runs?limit=N` lists runs: use the run's `id` (not its number shown in
  the UI).
- `GET /api/v1/repos/{owner}/{repo}/actions/runs/{run_id}/jobs` returns a JSON list of jobs (`id`, `name`, `status`).
- `GET /api/v1/repos/{owner}/{repo}/actions/jobs/{job_id}/logs` returns the plain-text log. Logs of skipped jobs
  return 404.
- The combined commit status (`/repos/{owner}/{repo}/commits/{sha}/status`) gives one context per job; a waiting
  script must treat anything but `success` as a failure.
