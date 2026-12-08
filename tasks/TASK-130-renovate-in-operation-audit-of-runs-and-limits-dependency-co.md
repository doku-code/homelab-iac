---
id: TASK-130
title: "Renovate in operation: audit of runs and limits, dependency coverage inventory, custom managers and the risk-based policy"
summary: "The dashboard issue shows 18 updates awaiting schedule, 16 pending status checks, 4 open PRs and one failed lookup: read why, resume normal processing, inventory every deployed component against what Renovate extracts, close the gaps with native or narrow custom managers"
type: task
status: in-progress
priority: high
milestone: M017
created: 2026-12-08
updated: 2026-12-08
tags: []
depends_on: []
related:
- TASK-062
related_decisions: []
related_implementations: []
related_tests: []
tests_justification: ""
verification_commands: []
evidence:
- '2026-12-08 01:38Z (lead): the four open Renovate pull requests (3 node tag, 4 digest pins, 5 postgres:18 digest for the Windmill Compose file, 6 kube-state-metrics chart 9.1.1), rebased by Renovate on 8cb54eb4 at its 01:17Z run, are merged as their own branches into cand/op8. Read before merging: the six digests of pull request 4 are the ones the running pods report (homepage, python, valkey, netbox, graphite-exporter; busybox is an init image). Two declaration gaps found by the tests and for this task: (1) NetBox''s init container line gets a digest, the chart''s own image line cannot (tests/netbox.py now compares the tag and says so); (2) the kube-state-metrics chart version is declared twice, in the Argo CD application (which Renovate moved) and in the Makefile (which it does not see): moved by hand here. Read-only findings of 01:05Z: Renovate 45.14.1, CronJob every 4 h, not suspended; no job at 2026-12-07 21:17Z (the cluster outage), the 01:17Z job ran; dashboard issue 2: 18 awaiting schedule, 16 pending status checks; preset v1.1.0: Monday 00-06 Toronto, 3 days release age, 2 per hour, 5 concurrent; no github.com token; one galaxy lookup broken by a YAML comment.'
- '2026-12-08 02:57Z (lead): Renovate''s branches of pull requests 3, 4, 5 and 6 landed through the gate in da20cf15 with the test changes they needed; Argo CD synced and healthy afterwards: kube-state-metrics chart 9.1.1 running (image v2.20.0), NetBox, its worker and Valkey restarted and Running, the Homepage restarted, every application Synced and Healthy, no pod outside Running or Completed. Forgejo still shows pull requests 4 and 6 open (their commits are in main): left for Renovate''s next run to close, not closed by hand. Worker delivery worker/task-130-renovate-coverage 255e9881 (coverage inventory of 88 components, Makefile chart pins and Ansible pins tracked, galaxy defect, preset proposal v1.2.0) is under review.'
- '2026-12-08 05:21Z: preset doku-platform/renovate-config v1.2.0 published (pull request 4 merged, annotated tag on the merge commit, release page with notes read back equal); this repository''s renovate.json, config.js and tests/renovate.py move to #v1.2.0 with the reviewed consumer rule (cert-manager, csi-driver-nfs and traefik stay out of the patch group). Validated by the worker with renovate-config-validator --strict 45.14.1 on identical content; five review rounds. Not yet observed: a live Renovate run with v1.2.0 (the next scheduled run after this lands is the check)'
- '2026-12-08 lead: preset v1.2.0 observed live on Homelab/homelab-iac: the run of 07:18Z updated the Dependency Dashboard (issue 2) at 07:19:09Z with Pending Approval 7, Awaiting Schedule 12, Open 3 (pull request 8 ''patch updates'' grouped, 9 Alertmanager v0.35.1, 10 Vaultwarden 1.37.5; commit status success on all three). The run was killed by the node''s OOM before the other repositories. Pull requests 9 and 10 are integrated with this candidate (release notes read: .local/reviews/hw-maintenance/STATE.md 07:30Z); 8 is held (Argo CD would roll Windmill).'
- '2026-12-08 lead: Renovate pull requests 9 (Alertmanager v0.35.1) and 10 (Vaultwarden 1.37.5) merged with main 04a01ffa (gate pass, 160 steps) and deployed: observability-configure (restricted start) check then apply rc=0, Alertmanager reports 0.35.1 (up since 09:14:26Z), 122 rules loaded and healthy; vaultwarden-configure check (only the Image line) then apply rc=0, /api/version 1.37.5, /alive 200, unit active without restart or error line; the vault database was dumped on the PostgreSQL leader first and its migrations went from 46 to 48 (upstream''s notes stated none). Not verified: a person''s sign-in. Forgejo shows both pull requests open until Renovate''s next run (its schedule is held since the node-wide OOM of 07:21Z; never closed by hand). Pull request 8 (Windmill chart, a Python digest) is held: Argo CD would roll Windmill on a cluster short of memory.'
- '2026-12-08 15:08Z scheduled run read live (lead, kubectl, read-only): the CronJob is not suspended; job renovate-29945597 started 13:17:00Z on k3s-server-02 and completed 13:18:01Z, 1 succeeded, 0 failed, under the 1536Mi request and limit (the 05:17Z run on k3s-server-03 also succeeded, 50 s). Its log: five repositories each finished with result done and enabled true (Homelab/homelab-iac 40 s, dependency extraction with ansible-galaxy 8, argocd 32, docker-compose 8, dockerfile 13 dependencies and more managers; the three SDK repositories 9, 9 and 11 dependencies; doku-platform/renovate-config 2); 7 warnings, all about the absent github.com token (release notes skipped, some dependencies need it: the read-only token is the operator item already listed). The versions container then pushed 688 series for 92 components (report 189562 bytes, peak 26 MiB). Not verified here: that every deployed application has a detected dependency (the coverage inventory of this task), and the dashboard in a browser. There is no in-cluster health guard on the scheduled run: the preflight (scripts/run-preflight.py, review round 2 mergeable, round 3 in work) guards make renovate-run only; a guard for the CronJob is a design note in the worker report, not implemented.'
- '2026-12-08 run preflight (scripts/run-preflight.py, make renovate-run, make openproject-deploy; worker commits to 59d159a3, merged into cand/op20): before a manual Renovate run or the OpenProject deployment it reads Alertmanager and the cluster and refuses (exit 1) on a capacity alert in scope whatever its state, another critical alert unless silenced, a node not Ready, or no schedulable node with the request plus margin that the required anti-affinity allows; exit 2 when anything cannot be read (alerts, pods, the declaration of the k3s servers, a Ready node not declared). Requests come from the API (init containers and sidecars counted), the host scope from the k3s root example tfvars. Review round 1 (opus): 3 majors (requests from kube-state-metrics, anti-affinity not applied, silenced alerts refused), not mergeable; round 2: all 8 closed, mergeable (.local/reviews/130-run-preflight-review-r2.md); round 3 (4 small points: a dropped declaration entry, make -i on openproject-deploy, two test gaps) read by the lead in the diff. Live read-only run of the round-2 script 14:58Z: PBSDown (critical, silenced) noted and not refusing; k3s-server-03 excluded by anti-affinity (OpenProject web runs there); k3s-server-02 fits; last line refused: MemoryAvailableCritical pve-management firing (critical), which is the standing alert the operator has to decide (reduce an allocation or a host-specific threshold). So make renovate-run refuses today by design; the scheduled runs are not guarded. Not verified: an accepted run through make renovate-run (needs that alert resolved or silenced by the operator).'
- '2026-12-08 16:57Z the merged target run live from main dedc551e (lead): make renovate-run printed the alerts and the three nodes (k3s-server-02 fits; k3s-server-03 excluded by anti-affinity; k3s-server-01 too little), ended preflight: refused: MemoryAvailableCritical pve-management firing (critical), make exit 2, and the Job count in the namespace stayed 2 before and after: nothing created. Operationally verified: the refusal path. Not verified: an accepted run (the alert stands until the operator decides on pve-management memory). CI on dedc551e: Validate, Documentation validation and Wiki publication succeeded 16:57Z.'
program:
  repo: homelab-iac
  stage: implementation
  agent: none
  workspace: ''
  branch: ''
  pr: ''
  ci: none
  artifacts: []
  blockers: []
  authorization: 'granted 2026-12-08: the directive N of the operator (engineering integration, platform polish and software lifecycle), saved under .local/reviews/directives; approval boundaries unchanged except the decommissioning of Plane within its stated prerequisites'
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

# Renovate in operation: audit of runs and limits, dependency coverage inventory, custom managers and the risk-based policy

## Goal



## Context

Relevant documents, prior decisions and existing implementations to reuse:

-

## Acceptance criteria

- [ ]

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
