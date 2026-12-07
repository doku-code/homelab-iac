---
id: TASK-089
title: 'doku-plane: description write policy (overwrite or unless-edited) and tables and task lists in the editor''s form'
summary: SyncOptions.description = overwrite | unless-edited with the body and metadata digest rule, and Markdown tables and task lists rendered as the Plane editor stores them, so the homelab-iac adapter no longer drops the description from an operation itself.
type: task
status: cancelled
superseded_by: [TASK-097]
priority: medium
milestone: M018
created: 2026-12-05
updated: 2026-12-07
tags:
- plane
- sdk
depends_on: []
related:
- ADR-022
- TASK-087
- GUIDE-plane
related_decisions: []
related_implementations: []
related_tests: []
tests_justification: ''
verification_commands: []
evidence:
- '2026-12-05: not to be implemented for Plane: the operator replaces Plane with OpenProject (M025). The question it asks (who may overwrite a description) is answered for OpenProject in TASK-096 and TASK-097; supersession is recorded by TASK-098.'
- '2026-12-07: superseded by TASK-097 (records pass, TASK-114). Nothing was delivered: the record was never started for Plane (2026-12-05 line above). Who owns and may overwrite a description after cutover is decided in TASK-096 and TASK-097; migration-time differences go through TASK-095''s committed decisions file (each Plane-originated difference blocks until decided, the losing value kept as a note).'
program:
  repo: doku-automation/doku-plane-sdk + Homelab/homelab-iac
  stage: planned
  agent: none
  workspace: ''
  branch: ''
  pr: ''
  ci: none
  artifacts: []
  blockers:
  - 'On hold: superseded by M025 unless TASK-098 finds a part that is provider-independent.'
  authorization: 'granted 2026-12-04: ADR-021 standing authorization'
  workstream: Automation SDK
---

<!--
Task: the operational unit that guides an agent through one implementation step.
Create when: work spans a session boundary or needs explicit verification evidence.
Status vocabulary: planned | in-progress | blocked | completed | cancelled.
Rules:
- Never mark completed without evidence (command output, test result, commit).
- If a command failed, record the failure. If nothing was verified, write "not verified".
- Keep summaries proportional: a small task needs two factual sentences, not a log.
- A feature or fix ships with its tests in the project's test framework, written in this task and listed in
  `related_tests`. If no test is possible, say why in `tests_justification`; `harness check` refuses a completed
  task that has implementation paths but neither.
-->

# doku-plane: description write policy (overwrite or unless-edited) and tables and task lists in the editor's form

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
