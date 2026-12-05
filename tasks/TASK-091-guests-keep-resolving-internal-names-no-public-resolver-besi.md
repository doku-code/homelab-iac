---
id: TASK-091
title: 'Guests keep resolving internal names: no public resolver beside the internal pair, and an alert when a guest cannot resolve one'
summary: systemd-resolved on a guest moved to the public fallback resolver in its list and stayed there, so internal names failed and eight services were reported down for two hours; remove the trap from the roots and make the condition visible.
type: task
status: in-progress
priority: high
milestone: M015
created: 2026-12-05
updated: 2026-12-05
tags:
- dns
- observability
- reliability
depends_on: []
related:
- ADR-020
- TASK-088
related_decisions:
- ADR-026
related_implementations: []
related_tests:
- tests/resolver.py
- tests/observability.py
- tests/disposable-vm.py
tests_justification: ''
verification_commands: []
evidence:
- '2026-12-05 live (lead, read-only unless said): the resolver of infra-observability-01 was on the public entry again by about 15:21Z, an hour after the 14:15Z restart of systemd-resolved (ServiceNotAnswering firing again from 15:27Z). AdGuard Home''s query log on dns-01 shows no error and no slow answer for that client around either moment; resolved''s journal at its default level has no line about a server change since 11:30Z; no UDP receive, checksum or reassembly error and no drop on the link. What makes resolved leave the internal pair is not established. The guests'' links carry the three servers and the search domain doku-lab.net (netplan from cloud-init), so the first design (global route-only domains) could not work as built. The five Proxmox hosts use 192.168.0.20 only, without systemd-resolved.'
- '2026-12-05 16:02Z temporary measure by the lead, infra-observability-01 only, runtime only (lost at a reboot or a networkd reload): the link''s list set to the internal pair with resolvectl and the cache flushed; internal and public names resolve afterwards and the alerts cleared. The role replaces it at the guide''s step 5.'
- '2026-12-05 delivered by the worker in three rounds (branch task/task-091-resolver, head 7d4272abd): role internal_resolvers (checks first: refuses the DNS guests by group or address, a public server kept on purpose, two default routes, a DHCP link; skips without networkd; a networkd drop-in for the netplan-generated unit with the internal pair only; networkctl reload; then waits for the configured state and verifies the link''s list, every link and the global setting, the addresses and the default route), the Alertmanager container with its own dns list (public entry last, timeout 10 s), ADR-026 as option (a), the guide docs/guides/name-resolution-on-guests.md with the live checklist, the Alloy probe and the alert InternalNamesNotResolving, tests/resolver.py and additions to tests/observability.py, two Validate steps, make resolver-configure.'
- '2026-12-05 review (review-091, opus, medium): round 1 merge after one major (containers take their upstreams from the uplink file: led to the redesign), round 2 merge after two minors (post-check racing the reload, no refusal for a DHCP link) and two nits, all done; round 3 confirmation requested. Findings and the lead''s decisions: .local/reviews/091-resolver-findings.md and 091-resolver-r2-findings.md (not in Git). On the candidate: tests/resolver.py, tests/disposable-vm.py, tests/observability.py exit 0; 41 of 41 playbooks pass the syntax check.'
- 'Not done yet (live, lead): the guide''s checklist in the order disposable VM, infra-identity-01, infra-observability-01, mgmt-secrets-01 (check mode first), the k3s and PostgreSQL hosts'' resolvers read before the probe''s rollout, and the probe on one host before the others.'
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
- '1'
- '6'
- ':'
- '5'
- '4'
- Z
- ' '
- (
- r
- e
- a
- d
- '-'
- o
- n
- l
- y
- )
- ':'
- ' '
- t
- h
- e
- ' '
- t
- h
- r
- e
- e
- ' '
- P
- o
- s
- t
- g
- r
- e
- S
- Q
- L
- ' '
- m
- e
- m
- b
- e
- r
- s
- ' '
- a
- n
- d
- ' '
- t
- h
- e
- ' '
- t
- h
- r
- e
- e
- ' '
- k
- '3'
- s
- ' '
- s
- e
- r
- v
- e
- r
- s
- ' '
- u
- s
- e
- ' '
- o
- n
- l
- y
- ' '
- t
- h
- e
- ' '
- i
- n
- t
- e
- r
- n
- a
- l
- ' '
- r
- e
- s
- o
- l
- v
- e
- r
- ' '
- a
- d
- d
- r
- e
- s
- s
- ','
- ' '
- n
- o
- ' '
- p
- u
- b
- l
- i
- c
- ' '
- e
- n
- t
- r
- y
- ;
- ' '
- g
- i
- t
- .
- d
- o
- k
- u
- '-'
- l
- a
- b
- .
- n
- e
- t
- ' '
- r
- e
- s
- o
- l
- v
- e
- s
- ' '
- o
- n
- ' '
- a
- l
- l
- ' '
- s
- i
- x
- ','
- ' '
- s
- o
- ' '
- t
- h
- e
- ' '
- r
- o
- l
- e
- ' '
- i
- s
- ' '
- n
- o
- t
- ' '
- n
- e
- e
- d
- e
- d
- ' '
- t
- h
- e
- r
- e
- .
- ' '
- S
- e
- a
- r
- c
- h
- ' '
- d
- o
- m
- a
- i
- n
- ' '
- d
- i
- f
- f
- e
- r
- s
- ' '
- o
- n
- ' '
- t
- w
- o
- ' '
- h
- o
- s
- t
- s
- ' '
- (
- h
- a
- r
- m
- l
- e
- s
- s
- ' '
- f
- o
- r
- ' '
- f
- u
- l
- l
- ' '
- n
- a
- m
- e
- s
- ','
- ' '
- n
- o
- t
- ' '
- c
- h
- a
- n
- g
- e
- d
- )
- .
- ' '
- R
- e
- v
- i
- e
- w
- ' '
- r
- o
- u
- n
- d
- ' '
- '3'
- ':'
- ' '
- m
- e
- r
- g
- e
- .
- ' '
- M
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
- t
- h
- r
- o
- u
- g
- h
- ' '
- t
- h
- e
- ' '
- g
- a
- t
- e
- ' '
- (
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
- )
- ;
- ' '
- t
- h
- e
- ' '
- l
- i
- v
- e
- ' '
- c
- h
- e
- c
- k
- l
- i
- s
- t
- ' '
- f
- o
- l
- l
- o
- w
- s
program:
  repo: homelab-iac
  stage: review
  agent: task-091-resolver (claude-worker, claude-opus-5-5, medium), three sessions, idle after its report; reviewer review-091 (in-process, opus, medium)
  workspace: /srv/agent-work/task-091-resolver
  branch: task/task-091-resolver
  pr: ''
  ci: none
  artifacts: []
  blockers:
  - 'ADR-026 is proposed: option (a) (no public resolver on these guests; with both DNS guests down they resolve nothing, alert delivery keeps its own list) is the lead''s choice and the operator can overrule it.'
  authorization: 'granted 2026-12-04: ADR-021 standing authorization; no change of DNS records, of the DNS guests or of pfSense under this task without the operator''s go'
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

# Guests keep resolving internal names: no public resolver beside the internal pair, and an alert when a guest cannot resolve one

## Goal

A guest outside k3s keeps resolving the homelab's internal names after a transient failure of one internal DNS server, and a guest that cannot resolve them is reported as that, not as eight services down.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- Found on 2026-12-05: from 12:21 UTC to 14:15 UTC `ServiceNotAnswering` fired for authentik, forgejo, grafana, netbox, nextcloud, phase, vaultwarden and wiki. All were up. Every one of these probes runs on `infra-observability-01`, whose systemd-resolved had moved its current server to the third entry of its list, a public resolver, and stays there while that resolver answers: an internal name then does not resolve, or resolves to its public address. Repaired by restarting systemd-resolved on that guest. What made the first internal server miss a query was not established.
- The same list (the internal pair, then a public resolver) is the default of the observability, edge, phase, authentik and vaultwarden roots and of the disposable-VM root; the media and home-assistant roots name another server and the same public resolver. The public entry was meant to keep a guest's outbound access when both DNS guests are down.
- The DNS pair is two guests behind a shared address (ADR-020); `tests/edge.py` checks names and routes together.
- Changing an initialization block of an existing guest can force its replacement: plan every root and prefer a change that Ansible applies (a resolved drop-in) over one that recreates a guest.

## Acceptance criteria

- [ ] A decision recorded (ADR or the platform architecture): what a guest's resolver list is, and what it does when the internal pair is unreachable.
- [ ] No guest's resolver can settle on a public server while an internal one answers: the roots' defaults and the running guests are changed without recreating a guest (plans show no replacement).
- [ ] An alert that names the guest when it cannot resolve an internal name, distinct from `ServiceNotAnswering`, with a test in `tests/observability.py`.
- [ ] The probes on the observability guest do not depend on a single resolver choice in a way that reports every edge-routed service down at once; if they must, the runbook says how to tell the cases apart.
- [ ] Verified live on one guest by making the first internal server unreachable for that guest only (no change on the DNS guests, pfSense or the shared address): the guest keeps resolving internal names and returns to normal afterwards.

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
