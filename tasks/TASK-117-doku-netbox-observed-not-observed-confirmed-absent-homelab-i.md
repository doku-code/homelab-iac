---
id: TASK-117
title: "doku-netbox: observed, not observed, confirmed absent; homelab-iac consumes the release"
summary: The reconciliation never overwrites or retires what an unavailable provider could not describe; fix in doku-netbox-sdk with regression tests, release, then remove the interim filter in homelab-iac.
type: task
status: in-progress
priority: high
milestone: M027
created: 2026-12-07
updated: 2026-12-08
tags:
- program
depends_on: []
related:
- INV-pve-core-outage-of-2026-12-07-resilience-assessment
related_decisions:
- ADR-016
- ADR-021
related_implementations: []
related_tests: []
tests_justification: ""
verification_commands: []
evidence:
- '2026-12-07 the scheduled synchronisation resumed by itself once pve-core answered again: netbox-autosync applied ''1 created, 1 updated, nothing deleted'' at 13:47:41Z and ''0 created, 0 updated'' at 14:03:00Z (user journal on the workstation), and AutomationJobStale no longer fires. The package change is delivered on the worker''s branch task/observation-states (0.3.0, unreleased; 212 tests pass on Forgejo''s main plus the branch in a clean environment; the live fixture fails on 0.2.1 as it must); independent review in progress, not yet released or consumed'
- '2026-12-07 independent review of the package change (in-process reviewer, opus high; findings kept by the lead): release after fixes: 1 major (a listing that comes back empty or filtered by the token''s permissions still counted as a complete discovery, so every recorded guest could be flagged gone: older than this change, but the README claimed it handled), 6 minor (disk size not in the ''not observed'' rule, unbounded cost of a node that hangs, two decisions for one VMID, lease slots listed as undecided, three tests that pass without the code they name, consumer guards for tunnel ends and the overlay file), 3 nits; verified correct: no write from a guest that is not observed, migration is not absence, redaction of the new lines, unchanged signatures. Sent back to the worker for the fix round'
- '2026-12-07 doku-netbox 0.3.0: four rounds of independent review (opus, high). Round 1: one major (an empty or permission-filtered listing counted as a complete discovery); round 2: one major (the guard against a listing sharing no guest with NetBox was undone by the plan''s own creates on the next run); round 3: one major (a record tagged gone revived from such a listing through a reused VMID, satisfying the guard one run later); each fixed with tests that apply and plan again; round 4: release, with one guard required in the consumer (its tunnels step must skip a guest without a record). 228 tests, lint and format pass on the lead''s side at ae5ed59; pull request doku-automation/doku-netbox-sdk#7 opened 15:31Z. Reviews and diffs in the lead''s .local/reviews (netbox-sdk-0.3.0-review*.md). Not yet: merge, tag, artifact, upload, release page, consumer pin'
- '2026-12-07 15:33-15:37Z: pull request 7 passed CI (test, readme-install) and was merged (ec13fb3); CI on main passed; tag v0.3.0 on ec13fb3; release workflow run 19 succeeded; on the workstation both files equal the tagged source (wheel sha256 541557fb…84c6, sdist a54b747d…c4dc; full values in the lead''s upload-plan log). NOT PUBLISHED: the secret store has nothing at /forgejo-packages (the write:package token of TASK-113''s first setup is the operator''s step); the run''s artifact is kept about a day. 15:40Z, with pve-core down again since 15:18Z, the interim filter on main bf7a1ecf was exercised live: fresh discovery, plan: 0 to create, 0 to update, one review line naming the five guests of pve-core that were not observed; the scheduled sync, paused by the lead 15:20-15:41Z while main lacked the filter, runs again. Consumer branch for 0.3.0 delivered by the worker (4 commits: filter removed, tunnels guards, golden file, pin with placeholder hashes), waiting for the published files'
- '2026-12-07 consumer branch (task/task-117-netbox-030-consumer, 10 commits, head a57ae06c): independent review in two rounds, verdict merge once the two hashes are filled; round 1 five findings, no blocker or major, all fixed (no tunnel end onto a record tagged gone that the plan leaves retired; HTTP 595 to 599 count toward the node cut-off; a snapshot in 0.3.0''s own format through the reconciliation; an unreadable tailscale.json; the absence conditions in the reference). The reviewer confirmed by reading that every behaviour of the interim filter is in the package at v0.3.0 and that nothing else pins 0.2.1. Not merged: waits for the published files (operator''s write:package token)'
program:
  repo: doku-automation/doku-netbox-sdk
  stage: implementation
  agent: 'task-061b-netbox (claude-worker, claude-opus-5-5, medium)'
  workspace: /srv/agent-work/task-061b-netbox
  branch: ''
  pr: ''
  ci: none
  artifacts: []
  blockers:
  - 'operator: the write:package token in Phase /forgejo-packages'
  authorization: "granted 2026-12-07: the operator's directive 'Post-Outage Resilience, Integration and Engineering Assurance' and ADR-021 (routine engineering; destructive, security and recovery boundaries unchanged)"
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

# doku-netbox: observed, not observed, confirmed absent; homelab-iac consumes the release

## Goal



## Context

Relevant documents, prior decisions and existing implementations to reuse:

- The [outage assessment](../docs/investigations/pve-core-outage-of-2026-12-07-resilience-assessment.md): with a Proxmox node offline the plan proposed to overwrite its five guests in NetBox with empty values; NetBox refused the first write, the scheduled synchronisation failed for the whole outage, nothing was overwritten.
- An interim correction in `scripts/netbox-sync.py` (it filters what it hands to the package; verified by a read-only plan against the live state during the outage) keeps the scheduled synchronisation safe until the package is corrected.
- Operator, 2026-12-07: the automation distinguishes a resource observed, one not observed because its provider was unavailable, and one confirmed absent by a successful authoritative discovery; unreachability is never deletion, empty inventory or invalid configuration; last-known values are preserved; sufficient discovery completeness is required before destructive reconciliation; generic logic belongs in doku-netbox-sdk and homelab-iac consumes the release; no divergent implementation stays in the infrastructure repository.

## Acceptance criteria

- [ ] doku-netbox distinguishes the three states in its snapshot and its plan; nothing is created, updated or retired for what was not observed, and one review line per unavailable provider names it.
- [ ] Regression tests in the package cover an unavailable Proxmox node, partial discovery, API timeouts, missing observations, confirmed removal and the recovery after the provider returns; the snapshot seen on 2026-12-07 is a fixture that fails on 0.2.1.
- [ ] The correction is reviewed and released (version, changelog with a real description), and homelab-iac pins the release by hash.
- [ ] The interim filter in `scripts/netbox-sync.py` is removed, `tests/netbox.py` keeps the cases, and `tests/netbox-equivalence.py`'s reference is brought up to date.
- [ ] The scheduled synchronisation is observed succeeding again, and a read-only plan with a node reported offline (a recorded snapshot) shows no write for its guests.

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
