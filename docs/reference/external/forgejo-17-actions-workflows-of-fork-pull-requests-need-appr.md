---
id: REF-forgejo-17-actions-workflows-of-fork-pull-requests-need-appr
title: "Forgejo 17 Actions: workflows of fork pull requests need approval"
summary: Which pull requests need approval before their workflows run in Forgejo 17, who approves, Approve once and Approve always, the three-month expiry, pull_request_target.
type: api-reference
status: current
importance: 4
technology: forgejo
version: "17.0"
source: https://forgejo.org/docs/latest/user/actions/security-pull-request/
source_authority: official
verified: 2026-12-05
created: 2026-12-05
updated: 2026-12-05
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
| Secrets | the page does not say what a fork pull request's run receives [unverified] |

## Request

Not applicable (web interface).

## Response

Not applicable.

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
