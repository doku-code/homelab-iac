---
title: 'Forgejo 17.0.1: which workflow files Actions reads'
description: Forgejo runs every *.yml/*.yaml found recursively in the first existing of .forgejo/workflows, .gitea/workflows, .github/workflows; IsWorkflow matches by plain path prefix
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

# Forgejo 17.0.1: which workflow files Actions reads

> **ID:** REF-forgejo-17-0-1-which-workflow-files-actions-reads · **Type:** api-reference · **Status:** current · **Updated:** 2026-12-04 · **Source:** Homelab/homelab-iac · commit [f9e3272b8828](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/f9e3272b88285263f4be31b351594c818d4d4d20/docs/reference/external/forgejo-17-0-1-which-workflow-files-actions-reads.md) · `docs/reference/external/forgejo-17-0-1-which-workflow-files-actions-reads.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/forgejo-17-0-1-which-workflow-files-actions-reads.md)
>
> **Related:** [TASK-064 — Enforced pre-merge validation of homelab-iac merge candidates](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-064-enforced-pre-merge-validation-of-homelab-iac-merge-candidate.md)

## Purpose

The merge gate ([TASK-064](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-064-enforced-pre-merge-validation-of-homelab-iac-merge-candidate.md))
must see every workflow Forgejo could run for a commit. `scripts/merge-gate-steps.py` (`WORKFLOW_PREFIXES`,
`check_workflow_entries`) and `scripts/lead-integrate.sh` (a check of the commit's `git ls-tree -r`) rely on the
behaviour below. Forgejo version from the
[Forgejo Actions 17.0 reference](/docs/reference/external/forgejo-actions-17-0-artifact-actions-and-job-logs).

## Endpoint or function

`actions.ListWorkflows(commit)` and `actions.IsWorkflow(path)` in `modules/actions/workflows.go` — \[verified: source\]

- `ListWorkflows` tries `.forgejo/workflows`, `.gitea/workflows`, `.github/workflows` in that order and uses the
  **first one that exists**, even if it holds no workflow. A repository without `.forgejo/workflows` falls back to the
  next directory.
- In that directory it lists entries **recursively** (`ListEntriesRecursiveFast`) and keeps every entry whose name
  ends in `.yml` or `.yaml`: a workflow in a subdirectory runs.
- `IsWorkflow(path)` (used to see whether a push changed a workflow) checks a `.yml`/`.yaml` suffix and a plain
  **string prefix** `.forgejo/workflows`, `.gitea/workflows` or `.github/workflows`, without a trailing slash: a path
  such as `.forgejo/workflows2/x.yml` matches.

## Parameters

| Name | Type | Required | Description |
|------|------|----------|-------------|
| commit | git commit | yes | the commit whose tree is searched |

## Request

Not an HTTP API: workflow discovery inside the Forgejo server when an event fires.

## Response

`(source directory, entries)`: the directory used and its `*.yml`/`*.yaml` entries at any depth.

## Usage example

The gate's rule derived from it: under the three prefixes, only top-level regular (100644) files of
`.forgejo/workflows` may exist; anything else (subdirectories, links, other modes, `.gitea/workflows`,
`.github/workflows`, `.forgejo/workflows*` siblings, a `.forgejo`/`.gitea`/`.github` that is not a directory) is
refused before any gate runs.

## Known limitations

- Read from the v17.0.1 source, not observed on the program's Forgejo: re-check when Forgejo is upgraded.
- The recursive listing does not filter by mode, so a link named `*.yml` is listed too (the gate refuses links).

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-04 | read `modules/actions/workflows.go` at tag v17.0.1 on codeberg.org | recursive listing, first existing directory, prefix match as above |
