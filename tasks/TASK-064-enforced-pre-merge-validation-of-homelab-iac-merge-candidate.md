---
id: TASK-064
title: Enforced pre-merge validation of homelab-iac merge candidates
summary: One lead integration command runs the complete Validate suite on the exact merge candidate and refuses to merge or push on any failure; a pre-push hook enforces it for main.
type: task
status: in-progress
priority: medium
milestone: M016
created: 2026-12-04
updated: '2026-12-05'
tags: []
depends_on: []
related:
- ADR-021
related_decisions: []
related_implementations: []
related_tests:
- tests/merge-gate.py
- tests/agent-worker.py
tests_justification: ''
verification_commands: []
evidence:
- '2026-12-04/05 live, approved by the operator: ansible-playbook configure-agent-worker.yml applied on mgmt-control-01. First apply stopped at its own network proof (systemd 259 rejects the symbolic names in IPAddressDeny of a transient unit); fixed with explicit prefixes and a real probe (worker commit 094f2ea). Probe as claude-gate: every IPv4 UDP target filtered, fd00::1 unroutable, TCP loopback filtered, DNS to 127.0.0.53 answered, AF_PACKET EAFNOSUPPORT, network-ok. Role then converged: ok=60 changed=0 failed=0'
- '2026-12-05 verified: claude-gate (uid 997) has no sudo and only its own group; as claude-gate /home/ubuntu, .local, /srv/agent-work, /srv/plane-relay/spool, /home/claude-worker and /root are unreadable and /srv/merge-gate is not writable; five pinned tools in /opt/merge-gate-tools/bin (root-owned); make agent-worker-probe: 0 failures'
- '2026-12-05 re-review of the final fixes (review-0644): put the gate in use now; items 2 to 8 fixed, item 1 stated as a limit; findings in .local/reviews/064-refix-verdict.md'
- '2026-12-05 network probe run by hand as claude-gate from the candidate: network-ok (loopback, LAN, link-local, multicast, NAT64 and the site address filtered; DNS through 1.1.1.1 and 9.9.9.9; resolved varlink socket inaccessible)'
- '2026-12-05 role applied from the candidate after a check run with no change: ok=61 changed=0 failed=0 (the network proof ran); stdin hand-off through sudo-rs byte-exact with and without a terminal; mkdir -m 0700 in the work area keeps the setgid bit and the group'
- '2026-12-05 bootstrap without bypass: the candidate driver run from the main checkout with --accept-gate-change; seven real runs found and fixed: a stray-file scan into root-only container storage, TMPDIR path length, the run home bound over the account home, a plain stat of a directory the lead cannot enter, tests that need loopback (they skip only the listener part and say so), RestrictSUIDSGID on the steps units (dropped there with refusals unless /dev/shm is nosuid and the gate group has no other member). Reviews 064c, 064d, 064e, 064f: merge now'
- '2026-12-05 run 7 on head 90b53434a2: trusted checks, main steps and candidate steps passed (51 steps run, 11 skipped by design, 5 loopback cases skipped); main fast-forwarded to 47dcd34009 and pushed through the pre-push hook (passed the merge gate 2026-12-05T10:54:27Z); CI on 47dcd34009: Validate, Documentation validation and Wiki publication green'
- '2026-12-05 first integrations with main''s own driver: a first attempt at the batch of reviewed candidates was refused for a renamed validate.yml step until --accept-removed-steps was given after reading the rename, then by the trusted secret scan (four false positives whose exceptions were only in the candidate; the scan reads main''s list by design): the exceptions went through the gate first as their own change, then the batch that carries this record'
program:
  repo: homelab-iac
  stage: operational-verification
  agent: task-064-merge-gate (claude-worker, claude-opus-5-5, medium); lead integrates
  workspace: /srv/agent-work/task-064-merge-gate
  branch: task/task-064-merge-gate
  pr: none
  ci: none
  artifacts: []
  blockers:
  - 'follow-ups for the gate worker, none blocking use: .local/reviews/064-followups.md (public-path resolution of the forge, uid outside the container range, SKIPPED lines in the stamp, lead-integrate.sh immune to its own fast-forward, a socket-free seam for tests/ci-runner.py)'
  authorization: none
  workstream: Engineering Platform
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

# Enforced pre-merge validation of homelab-iac merge candidates

## Goal

A homelab-iac merge candidate reaches `main` only after the complete validation suite has passed on that exact commit, run as the unprivileged worker account; any failure stops the chain before a merge or push.


## Context

Relevant documents, prior decisions and existing implementations to reuse:

-

## Acceptance criteria

- [ ] `scripts/merge-gate.sh` runs every applicable step of the workflows that run on a push to `main`, parsed from them, with a tested skip-list
- [ ] `scripts/lead-integrate.sh` is the one integration path: merge, indexes, gate as claude-worker, stamp, fast-forward and push only on success
- [ ] A pre-push hook refuses an unstamped push to `main`; the emergency bypass is logged
- [ ] `make` with no target no longer recreates the venv
- [ ] Tests offline in CI; the orchestration guide describes the path; the lead uses it for every integration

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
