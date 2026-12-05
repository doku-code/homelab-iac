---
id: REF-forgejo-17-0-1-which-workflow-files-actions-reads
title: "Forgejo 17.0.1: which workflow files Actions reads"
summary: Forgejo runs every *.yml/*.yaml found recursively in the first existing of .forgejo/workflows, .gitea/workflows, .github/workflows; IsWorkflow matches by plain path prefix
type: api-reference
status: current
importance: 3
technology: Forgejo Actions (workflow discovery)
version: Forgejo 17.0.1+gitea-1.22.0
source: https://codeberg.org/forgejo/forgejo/src/tag/v17.0.1/modules/actions/workflows.go
source_authority: official
verified: 2026-12-04
created: 2026-12-04
updated: 2026-12-04
tags: [reference, external, forgejo, ci]
related_tasks: [TASK-064]
related_milestones: []
related_implementations: []
---

# Forgejo 17.0.1: which workflow files Actions reads

## Purpose

The merge gate ([TASK-064](../../../tasks/TASK-064-enforced-pre-merge-validation-of-homelab-iac-merge-candidate.md))
must see every workflow Forgejo could run for a commit. `scripts/merge-gate-steps.py` (`WORKFLOW_PREFIXES`,
`check_workflow_entries`) and `scripts/lead-integrate.sh` (a check of the commit's `git ls-tree -r`) rely on the
behaviour below. Forgejo version from the
[Forgejo Actions 17.0 reference](forgejo-actions-17-0-artifact-actions-and-job-logs.md).

## Endpoint or function

`actions.ListWorkflows(commit)` and `actions.IsWorkflow(path)` in `modules/actions/workflows.go` — [verified: source]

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
