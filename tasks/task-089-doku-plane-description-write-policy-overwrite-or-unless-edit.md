---
title: 'TASK-089 — doku-plane: description write policy (overwrite or unless-edited) and tables and task lists in the editor''s form'
description: SyncOptions.description = overwrite | unless-edited with the body and metadata digest rule, and Markdown tables and task lists rendered as the Plane editor stores them, so the homelab-iac adapter no longer drops the description from an operation its…
published: true
tags:
- task
- planned
- plane
- sdk
editor: markdown
date: '2026-12-05T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# TASK-089 — doku-plane: description write policy (overwrite or unless-edited) and tables and task lists in the editor's form

> **ID:** TASK-089 · **Type:** task · **Status:** planned · **Updated:** 2026-12-05 · **Source:** Homelab/homelab-iac · commit [8e56b9f3b11a](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/8e56b9f3b11a10d9a8642a52f038ee2761debaad/tasks/TASK-089-doku-plane-description-write-policy-overwrite-or-unless-edit.md) · `tasks/TASK-089-doku-plane-description-write-policy-overwrite-or-unless-edit.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-089-doku-plane-description-write-policy-overwrite-or-unless-edit.md)
>
> **Related:** [ADR-022 — Plane owns the work state of program tasks; Git keeps their definition (proposal)](/docs/decisions/adr-022-plane-owns-the-work-state-of-program-tasks-git-keeps-their-d) · [TASK-087 — Self-contained Plane work items and the documentation ownership model (Plane, Git and Forgejo, Wiki.js)](/tasks/task-087-self-contained-plane-work-items-and-the-documentation-owners) · [Plane Community Edition on k3s](/docs/guides/plane)

## Goal

The hold on a description edited in Plane, and the rendering of tables and task lists, move from the homelab-iac adapter into the doku-plane SDK, released as a minor version that homelab-iac then pins.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- ADR-022 revision 3 and the Plane guide ("held descriptions"): what counts as an edit and what is kept.
- Today the adapter drops `description` from an operation's `changes` itself (`scripts/plane_api.py`, `reconcile(hold_description=...)`) and raises when a held item's operation still mentions the description; `scripts/plane_description.py` holds the digest rule and the renderer.
- Digest: `content: sha256:<body>/<meta>` in the metadata list; `body` is the first 16 hex characters of the SHA-256 of the canonical HTML of the rendered Markdown, `meta` the same over the canonical metadata list without the `content` row.
- Edited, under `unless-edited`: the body or metadata digest differs, there is not exactly one well-formed `content` row, or anything follows the metadata list. Empty paragraphs are ignored before comparing.

## Acceptance criteria

- [ ] `SyncOptions.description` takes `overwrite` or `unless-edited`; the default keeps the behaviour of the released version.
- [ ] `unless-edited`: for an edited item the description is left out of the operation's changes, the other fields are still written, and the plan reports `description_edited`.
- [ ] `overwrite`: the replaced text is handed to a caller-supplied callback, keyed by its digest, before the write.
- [ ] An item without a digest falls back to a caller-supplied comparison; without one it counts as edited.
- [ ] Markdown tables and task lists are rendered in the form the Plane 1.5.1 editor stores, verified against a description saved by the editor; what could not be verified live is marked unverified in the SDK's reference.
- [ ] Released as a tagged minor version through the trusted publication path; homelab-iac pins it, removes its own hold, and its Plane suites pass in the merge gate.
- [ ] No change in what a worker may read or write: descriptions and comments stay untrusted data.

## Verification

Commands that prove the criteria (also listed in `verification_commands`):

```
```

## Tests

Tests added or updated for this change (paths also listed in `related_tests`):

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| | | | not run |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| | not verified | | |

## Completion summary

_Not completed._
