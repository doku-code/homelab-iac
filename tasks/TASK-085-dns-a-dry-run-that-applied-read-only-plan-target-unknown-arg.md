---
id: TASK-085
title: 'DNS: a dry run that applied; read-only plan target, unknown *_ARGS refused, one resolver at a time'
summary: make dns-configure DNS_ANSIBLE_ARGS=--check applied for real on 2026-12-04 because the target read no such variable; reconstruct and verify the change, add a genuine read-only plan and a guard against ignored pass-through variables.
type: task
status: completed
priority: high
milestone: M016
created: 2026-12-05
updated: 2026-12-07
tags: []
depends_on: []
related: []
related_decisions: []
related_implementations: []
related_tests:
- tests/dns.py
tests_justification: ''
verification_commands:
- .venv/bin/python tests/dns.py
- scripts/secrets.py run /dns -- make dns-configure-plan
evidence:
- '2026-12-05 journals of dns-01 and dns-02 for 23:54 UTC: modules run by Ansible, AdGuard Home stopped 23:54:47 and started 23:54:48 on both; only AdGuardHome.yaml and desired.yaml carry that time'
- '2026-12-05 git diff 423f88633..HEAD on ansible/vars/dns.yml, the role and the playbook: one rewrite added (s3.doku-lab.net), the baseline role now from the collection'
- '2026-12-05 36 rewrites checked with dig on both servers: 0 mismatches; upstream resolution works on both'
- '2026-12-05 make dns-configure-plan live: two plays (one per server), changed=1 each (the metadata refresh as check mode reports it), failed=0; AdGuard Home start time and desired.yaml time unchanged afterwards'
- 'tests/dns.py: serial 1 and any_errors_fatal, the plan target adds --check, an unknown *_ARGS variable from the command line or the environment is refused'
- '2026-12-07: records pass (TASK-114): the empty placeholder replaced by the four points of the title, each with the evidence above; the commits e319bc3a and dd668126 are on main'
program:
  repo: homelab-iac
  stage: done
  agent: lead
  workspace: ''
  branch: ''
  pr: ''
  ci: passed
  artifacts: []
  blockers: []
  authorization: 'granted 2026-12-05: the operator asked for this correction'
  workstream: Infrastructure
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

# DNS: a dry run that applied; read-only plan target, unknown *_ARGS refused, one resolver at a time

## Goal



## Context

Relevant documents, prior decisions and existing implementations to reuse:

-

## Acceptance criteria

- [x] The change that applied is reconstructed and verified (journals, git diff, 36 rewrites with 0 mismatches; 2026-12-05 lines).
- [x] A read-only plan target (`make dns-configure-plan` live changed nothing; 2026-12-05 line).
- [x] An unknown `*_ARGS` variable is refused (Makefile guard; tests/dns.py).
- [x] One resolver at a time: `serial: 1` and `any_errors_fatal` (tests/dns.py).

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

On 2026-12-04 at 23:54 UTC the lead ran `make dns-configure DNS_CONFIGURE_APPROVED=yes DNS_ANSIBLE_ARGS=--check`
as a dry run. The target read no such variable, Make ignored it, and the playbook applied on both DNS servers.

What changed, reconstructed from the servers' journals, file times and Git: per server five tasks reported a change:
the package metadata refresh (reports a change on every run), the rendered `/etc/adguardhome/desired.yaml`, and the
three handlers that stop AdGuard Home, put the configuration in place and start it. No other managed file has a
modification time after 2026-11-27. The only content difference in Git since the previous apply is the rewrite
`s3.doku-lab.net -> 192.168.0.21` (commit 4d1b77b0f), which was the next step of the Garage checklist. Both servers
restarted AdGuard Home in the same second (23:54:47 to 23:54:48): the LAN had no resolver for about one second.

Verified afterwards: all 36 local answers of `ansible/vars/dns.yml` are correct on 192.168.0.70 and 192.168.0.71,
and both resolve an outside name.

Corrections: `make dns-configure-plan` is a read-only plan (check mode with diffs; it wrote nothing and restarted
nothing when run); `dns-configure` reads `DNS_ANSIBLE_ARGS`; the Makefile refuses a `*_ARGS` variable that no target
reads, instead of ignoring it; the play changes one server at a time and stops if the first fails. Of 66 playbook
invocations in the Makefile, 9 have a pass-through; for the others the guard now makes a mistaken dry run fail.

Also seen, not corrected here: `serial-getty@ttyS0` restarts every 10 seconds on both DNS VMs (journal noise).
