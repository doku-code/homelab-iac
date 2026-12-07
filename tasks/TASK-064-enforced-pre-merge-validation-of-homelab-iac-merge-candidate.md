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
- '2026-12-05 security review of the follow-ups (review-064g, opus, high effort), four rounds, final verdict merge: candidate content read from blobs only (an export-ignore attribute could hide an added workflow from the archive-based check; a -diff or binary attribute could blind the inline-allow and no-loopback tripwires: both were in main since the first gate and are closed here), every .gitattributes change a gate change, driver attributes and .lfsconfig refused, configured filter, diff and merge drivers and hooks neutralized for the lead git calls (the workstation configures git-lfs system-wide), GIT_* environment refused outside a short allow-list, deciding diffs pinned against colour, rename detection and prefixes, single-file reads through a regular-blob check, env_override stamp lines, the public IPv4 masked on error paths, PrivatePIDs for the units from the manager version'
- '2026-12-05 interim control used until this merge: the lead refused by hand any candidate touching a .gitattributes or adding a .lfsconfig (none did)'
- '2026-12-05 live checks by the lead: systemd manager and client 259.9; git 2.53.0 reads a quoted pattern directly followed by an attribute as that attribute; the four GIT_CONFIG_COUNT overrides stop git-lfs from running on a filter=lfs path in a scratch repository; no colour or copy-detection setting in any git config scope; nothing GIT_* under sudo; gitleaks 8.30.1 with --redact=100 writes Match and Secret as REDACTED'
- '2026-12-05: the first gate run on the candidate with the follow-ups failed at step 19 (make ci-runner-check): since the socket-free seam the executed plays run in the steps unit, which hides the memory and processor facts the role reads; the test''s fixture play now supplies fixed facts (80d2e078) and the second run started. The lead''s scratch probe had never passed its options into the unit (the harness was always installed, Ansible never): corrected. Follow-up for the gate''s owner: a supported make gate-probe TESTS=… so the lead keeps no scratch copy.'
- '2'
- '0'
- '2'
- '6'
- '-'
- '1'
- '2'
- '-'
- '0'
- '5'
- ' '
- '2'
- '0'
- ':'
- '1'
- '2'
- Z
- ':'
- ' '
- t
- h
- e
- ' '
- f
- o
- l
- l
- o
- w
- '-'
- u
- p
- s
- ' '
- a
- f
- t
- e
- r
- ' '
- t
- h
- e
- ' '
- s
- e
- c
- u
- r
- i
- t
- y
- ' '
- r
- e
- v
- i
- e
- w
- ' '
- m
- e
- r
- g
- e
- d
- ' '
- t
- o
- ' '
- m
- a
- i
- n
- ' '
- i
- n
- ' '
- '7'
- c
- '1'
- '6'
- '3'
- '1'
- '9'
- d
- '0'
- ' '
- w
- i
- t
- h
- ' '
- t
- h
- e
- ' '
- r
- e
- v
- i
- e
- w
- e
- d
- ' '
- g
- a
- t
- e
- '-'
- c
- h
- a
- n
- g
- e
- ' '
- a
- c
- c
- e
- p
- t
- a
- n
- c
- e
- ' '
- t
- h
- e
- ' '
- o
- p
- e
- r
- a
- t
- o
- r
- ' '
- a
- u
- t
- h
- o
- r
- i
- z
- e
- d
- ' '
- (
- t
- r
- u
- s
- t
- e
- d
- ' '
- c
- h
- e
- c
- k
- s
- ','
- ' '
- t
- h
- e
- ' '
- s
- t
- e
- p
- s
- ' '
- o
- f
- ' '
- m
- a
- i
- n
- ','
- ' '
- t
- h
- e
- ' '
- s
- t
- e
- p
- s
- ' '
- o
- f
- ' '
- t
- h
- e
- ' '
- c
- a
- n
- d
- i
- d
- a
- t
- e
- ':'
- ' '
- P
- A
- S
- S
- ','
- ' '
- '5'
- '8'
- ' '
- r
- a
- n
- ','
- ' '
- '1'
- '1'
- ' '
- s
- k
- i
- p
- p
- e
- d
- ' '
- b
- y
- ' '
- d
- e
- s
- i
- g
- n
- )
- ;
- ' '
- t
- h
- e
- ' '
- w
- i
- k
- i
- ' '
- t
- e
- s
- t
- ' '
- r
- a
- c
- e
- ' '
- f
- o
- u
- n
- d
- ' '
- b
- y
- ' '
- g
- a
- t
- e
- ' '
- r
- u
- n
- ' '
- '2'
- ' '
- f
- i
- x
- e
- d
- ' '
- i
- n
- ' '
- t
- h
- e
- ' '
- s
- a
- m
- e
- ' '
- b
- a
- t
- c
- h
- '2026-12-05 the gate passed 7c16319d0 and Forgejo''s Validate failed on it (run 798): tests/merge-gate.py''s stat stub assumed the workstation''s coreutils (uutils 0.10.0: install and chmod 000 clear the setgid bit under a setgid directory, mode 0) while CI''s image has GNU coreutils (the bit stays, mode 2000). Reproduced on the workstation with the GNU binaries; the stub now maps both (cand/b6). Root cause of the class: the gate and CI run the same steps with different tool implementations and versions; follow-up in TASK-090 (one pinned toolchain for both).'
program:
  repo: homelab-iac
  stage: operational-verification
  agent: task-064-merge-gate (claude-worker, claude-opus-5-5, medium), stopped; reviewer review-064g (opus, high), retired; lead integrates
  workspace: /srv/agent-work/task-064-merge-gate
  branch: task/task-064-merge-gate
  pr: none
  ci: none
  artifacts: []
  blockers:
  - 'live, lead: apply the role for the proof unit with PrivatePIDs (check mode first), confirm a real steps run under PrivatePIDs and the gitleaks report written as claude-gate'
  - 'follow-ups, none blocking use: a failed step says its work directory is kept but lead-integrate cleans it (keep it or stop saying so; copy the failed step log beside the integrate log); optional stamp of git --version and the git path; the earlier list (public-path resolution of the forge, uid outside the container range, SKIPPED lines in the stamp)'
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
