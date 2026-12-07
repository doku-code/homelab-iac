---
id: REF-forgejo-17-actions-workflows-of-fork-pull-requests-need-appr
title: "Forgejo 17 Actions: workflows of fork pull requests need approval"
summary: Which pull requests need approval before their workflows run in Forgejo 17, who approves, trust and its expiry, pull_request_target; the API that lists jobs waiting for a label.
type: api-reference
status: current
importance: 4
technology: forgejo
version: "17.0"
source: https://forgejo.org/docs/latest/user/actions/security-pull-request/
source_authority: official
verified: 2026-12-05
created: 2026-12-05
updated: 2026-12-07
tags: [reference, external, ci, forgejo, security]
related: [ADR-025, GUIDE-ci-runners-the-pool-the-publication-process-rebuild-and-capa]
related_tasks: [TASK-078]
related_milestones: [M024]
related_implementations: [ansible/playbooks/configure-ci-runner.yml, .forgejo/workflows/publish-ci-base.yml]
---

# Forgejo 17 Actions: workflows of fork pull requests need approval

## Purpose

The one gate between a fork pull request and the runners of the base repository (ADR-025). A fork pull request's
runs belong to the base repository, so every runner registered for that repository (or its organization) may take
them, and the pull request's own workflow files choose `runs-on`. What Forgejo 17 puts in front of that, from the
page "Forgejo Actions | Security of Pull Requests" (docs v17.0), read on 2026-12-05. Paraphrased.

## Endpoint or function

Repository web interface: the pull request's conversation page (approval and trust), the blocked run's page (links
to it). No API call is used by this project. [verified: source]

## Parameters

| Item | Behaviour |
|------|-----------|
| Which pull requests need approval | those from a fork of the repository, and those created with the AGit workflow, when their author has only read access; the page motivates it with public repositories on instances with open registration [verified: source] |
| Who needs no approval | collaborators with write access, members of a team with write permission on the Actions unit, the repository's owners, instance administrators [verified: source] |
| Who may approve | the same people [verified: source] |
| Approve once | the pending workflows run; the next ones (a new commit) need approval again [verified: source] |
| Approve always | trusts the pull request's author to run workflows in this repository from now on; revocable at any time on the pull request's conversation page [verified: source] |
| Expiry | trust given with Approve always is revoked automatically when that author has submitted no pull request for more than three months [verified: source] |
| Blocking a user | revokes their trust on every repository of the blocker and cancels their runs there [verified: source] |
| Which workflow files run | for a trusted author, the pull request's own, except for `pull_request_target`, which always runs the base branch's; for an untrusted pull request a trusted user triggers, the target branch's [verified: source] |
| Secrets | this page does not say; the Actions reference (v17.0) does: the `secrets` context "is empty if the event that triggered the workflow is `pull_request` and the head is from a fork"; `pull_request_target` gets the base repository's secrets; organization secrets reach every repository of the organization (basic concepts). Every non-fork job is handed all of them, named or not (Gitea/Forgejo source `GetSecretsOfTask`) [verified: docs 2026-12-07; source: not yet read at v17.0.1] |

### Jobs waiting for a runner (used before starting the publication process)

`GET /api/v1/repos/{owner}/{repo}/actions/runners/jobs?labels=<comma-separated labels>` — "Search for repository's
action jobs according filter conditions" (also `/orgs/{org}/…`, `/user/…`, `/admin/…`). It returns the repository's
jobs in status **waiting or running** whose `runs-on` matches the labels (`ItRunsOn`), as `ActionRunJob` objects:
`id`, `run_id`, `name`, `runs_on`, `status`, `attempt`, `task_id`, `html_url`. Without `labels` it returns every
waiting or running job. Read in the v17.0 branch: `templates/swagger/v1_json.tmpl` and
`routers/api/v1/shared/runners.go` `GetActionRunJobs` [verified: source]. `GET …/actions/tasks` is not a substitute:
it lists tasks, which exist only once a runner has picked a job up [verified: review round 2]. A `running` entry is a
job a runner holds: before a publication only `waiting` ones are cancelled (the guide's step 11).

`POST /api/v1/repos/{owner}/{repo}/actions/runs/{run_id}/cancel` — cancels a pending or running run; 204 on success
[verified: swagger v17.0].

## Request

```http
GET /api/v1/repos/Homelab/homelab-iac/actions/runners/jobs?labels=homelab-publish
Authorization: token <a token with read access to the repository's Actions>
```

## Response

```json
[{"id": 1234, "run_id": 567, "name": "publish", "runs_on": ["homelab-publish"], "status": "waiting"}]
```

(shape from the swagger definition; values illustrative)

## Usage example

The rule this project follows (docs/guides/ci-runners.md, "Before publication is enabled"): whoever approves a fork
pull request's runs in a repository served by this project's runners first reads the pull request's
`.forgejo/workflows/` and `.gitea/workflows/` changes, and refuses if they name `homelab-publish`,
`homelab-deploy`, `podman.sock`, `docker.sock`, `--mount`, `volume-opt` or `pull_request_target`; never "Approve
always" for an account the operator does not own.

## Known limitations

- An approval is the only gate: once given, the pull request's workflow files decide the label, so a repository
  registration that serves a trusted label serves it to an approved fork pull request too.
- The page states the default; whether an instance setting changes it, and the instance's registration policy, are
  not covered. The lead verifies live (the guide's checklist).
- The page names no Forgejo version that introduced the approval; it is in the v17.0 documentation.

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-05 | read the official documentation (v17.0) | as above; not yet verified against git.doku-lab.net (no fork pull request has been opened there) |
| 2026-12-05 | read the v17.0 branch's swagger and `GetActionRunJobs` (codeberg.org/forgejo/forgejo, branch v17.0/forgejo) | the job search and cancel endpoints as above; not yet called against git.doku-lab.net |
