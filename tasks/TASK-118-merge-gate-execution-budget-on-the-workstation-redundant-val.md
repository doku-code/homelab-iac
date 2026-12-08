---
id: TASK-118
title: Merge-gate execution budget on the workstation, redundant validation and remote validation capacity
summary: The gate and the workers' local runs get an enforced CPU and memory budget, the gate's stacked parallelism and repeated work are audited and removed without weakening a check, heavy validation moves to runner capacity with evidence bound to the candidate, and the gate report gains CPU time, process peak and repeated work
type: task
status: in-progress
priority: high
milestone: M024
created: 2026-12-07
updated: 2026-12-08
tags:
- ci
- performance
- merge-gate
- workstation
depends_on:
- TASK-112
related: []
related_decisions: []
related_implementations: []
related_tests: []
tests_justification: ""
verification_commands: []
evidence:
- '2026-12-07 21:04Z, interim budget installed live by the lead after the reboot of the workstation (operator''s directive, 12 CPUs saturated, load above 20, swap full while the gate validated b46dcbc9 beside three workers'' tests): a systemd drop-in for every merge-gate-* unit (CPUQuota 500%, CPUWeight 30, IOWeight 30, Nice 10), verified on a probe unit, and a slice dokulab-workers.slice (CPUQuota 400%, CPUWeight 50, IOWeight 50, MemoryHigh 6G) in which every worker command now runs (the worker daemon and its sessions read back in that slice). Not yet owned by the agent_worker role: the files are hand-installed, copies under .local/reviews/gate-budget/. Initial hypotheses, to be measured and adjusted.'
- '2026-12-07 21:30Z: (1) read-only audit of the gate''s execution (opus, high; .local/reviews/112-gate-execution-audit.md): the candidate steps unit repeats the main unit on identical inputs unless merge-gate.sh or merge-gate-steps.py changed (both of the last two-unit integrations were duplicates, about 1000 s and 1.5 h of CPU each); a retry reruns a unit that passed on the same tree and base; nothing bounds nested pools (4 concurrent steps, each pooled test 6 workers, one nesting 6 in 6); a steps unit averages 5 cores, printed by systemd-run and not recorded; the root-wide search for stray files runs six times per integration; Ansible syntax checks run twice; code copies of an interrupted run are never removed; the Plane-only steps cost about 414 s per unit and stay until the cutover. Corrections ordered: the second unit only when the executor changed, a CPU bound, one budget for nested pools, reuse of a passed unit under a lead-computed key, fewer full scans. (2) First measurement under the interim budget (same candidate, gate beside three working sessions): CPU idle 40 to 44 %, steal 3 %, no swap, CPU pressure of the user''s slice 2.5 % and of the gate unit 79 % (before: 12 CPUs saturated, steal 11 to 12 %, swap full). (3) The evaluation of remote validation (docs/investigations/remote-validation-capacity-for-merge-candidates-and-its-trus.md) recommends a dedicated guest without credentials driven by the lead with today''s unit model, not the runner pool (2 CPUs and 2 GiB per job, fork pull requests, a candidate ref''s own workflow files decide what its push runs): it needs the operator''s approval for a new guest, its egress rule and a new SSH identity; not decided.'
- '2026-12-07 22:11Z: (1) before and after on equivalent work (the two steps units of one integration; candidate 74a3349f under the interim budget against 7cb4deb1 without it): main steps 1481 s, 1 h 31 min 55 s of CPU, 2.3 GiB peak (before: 1085 s); candidate steps 1503 s, 1 h 32 min 57 s of CPU, 1.9 GiB peak (before: 1024 s); integration 3197 s. The quota of five CPUs costs about 40 % of wall time per unit; beside the gate and two to four working sessions the machine kept 40 to 44 % of its CPU idle, steal 2 to 3 %, no swap, CPU pressure of the user''s slice about 2.5 % (before: twelve CPUs saturated, steal 11 to 12 %, swap full). The candidate unit repeated the main unit on identical inputs: 25 min and 1.5 h of CPU of repetition, the audit''s first correction, not yet made. The gate''s result was correct (exit 0, CI on main green at 22:09Z). (2) Part 1 delivered by the worker (the role owns the two systemd files with two proofs; one bound for nested parallelism: with the quota, 4 steps and 1 worker per pooled test; CPU time, throttling, peak tasks and memory per unit in the report, the collector and a dashboard row; leftovers of an interrupted integration) and reviewed for security (opus, high): no blocker, two majors (after copy_gate the lead''s side runs the candidate''s parser, older code that the new budget read widens; the sampler outlives an interrupted integration), five minors, three nits; fixes with the author; nothing of it integrated or installed. Not verified: the role''s live apply, the acceptance run with four agents, memory limits from measured peaks.'
- '2026-12-07 23:08Z-23:28Z, part 2 (worker/task-118-part2, merged into this candidate): correction 1: both steps units run the same candidate commit with the same plan (main''s parser on the lead''s side), main''s harness and ignore list, the same network and properties; only merge-gate.sh and merge-gate-steps.py come from the copied commit, so the candidate''s unit now runs only when one of them differs in mode or blob, else candidate_gate=skipped (executor identical) in the stamp and the report (check_integration_candidate_skip, with mutants). Correction 5: the full search before the first unit and after the last, the write set (/tmp, /var/tmp, /dev/shm) after each unit, pgrep before a later one, durations in the report (check_integration_scans). Independent security review (same reviewer as part 1): no blocker, no major; the claim of correction 1 verified against the code; its minor (search roots validated, any find error but a vanished file below a root stops the run) and nits 1, 2, 4 fixed in 65e90e5e, 12c2d79e, 9cdb5283. tests/merge-gate.py alone: pass, 316 s. Read live by the lead at 23:28Z: the same find on the workstation''s default roots: exit 0, no error line (the stricter error rule does not trip on this desktop''s FUSE mounts, which -xdev does not enter). Registered from the review: TASK-124 (the gate account''s keyrings). Remaining: correction 4 (the reviewer''s critique of the proposed key is in .local/reviews/118-part2-review.md), memory limits from measured peaks, the acceptance demonstration with four agents, the role''s live apply.'
- '2026-12-07 23:34Z-23:38Z, live after main 815cf6bb (part 1 landed; gate 3254 s in 3 units, both steps units, 1.9 GiB peak): make agent-worker-configure in check mode: 2 changes (the two budget files'' comments; values unchanged), then applied: the files are the role''s, the service manager reloaded, the gate units'' proof passed, and the slice''s proof FAILED on its own command: systemd-run expanded the shell''s ${cg%/*} to nothing (stderr ''Invalid environment variable name evaluates to an empty string''), so the proof read /sys/fs/cgroup/cpu.max. The budget itself applies: the same command by hand with --expand-environment=no printed the scope''s cgroup under dokulab-workers.slice, cpu.max 400000 100000 and memory.high 6442450944; systemctl show: CPUQuotaPerSecUSec=4s, MemoryHigh=6G. Fixed here: --expand-environment=no on both proofs and in agent-worker.sh''s in_slice (the same expansion would have changed any worker command holding a $ word), with assertions in tests/agent-worker.py (pass). claude-worker has no linger and no user manager. NOT yet done: the role''s apply rerun with the fix, probe with sessions running, the interrupted integration.'
- '2026-12-08: memory limits from the measured peaks (worker/task-124-keyrings ceadcd1d, 4ce2fc24): steps unit MemoryHigh 4G, both units MemoryMax 5G with OOMPolicy=stop, the workers'' slice MemoryHigh 6G and MemoryMax=infinity read back by the role''s proof; the reviewer read 18 gate reports: checks unit 0.34-0.92 GiB, steps units 1.1-2.3 GiB. Not applied live (the role''s rerun and a gate under the limits are pending). Step statistics over 19 reports: PostgreSQL backups step median 596 s, the merge gate''s own test 532 s, ci-runner roots 304 s; every other step under 220 s (lead''s summary, .local).'
- '2026-12-08 01:36Z, the slowest step profiled (worker/task-118-pg-backups-step 10cfae69, task-070-backups, Opus 5.5 medium; report .local/reviews/report-118-slowest-step.md): ''Validate PostgreSQL backups'' is CPU-bound real work, 745 s of child CPU for 749 s wall when serial: 21 restart scenarios 436 s, 48 member scenarios 195 s, 14 Jinja evaluations 67 s, 19 template renders 44 s; no tofu in it. Repeated work was about 3 %: renders and evaluations now share starts (33 starts become 9), evaluations 67 s → 39 s, renders 44 s → 40 s; user CPU 12 m 28 s → 11 m 56 s. Proof of equal assurance: 431 = 431 assertions by ast in the 15 test functions, 19 renders and 14 evaluations byte-identical old against new, four mutations caught by both. Decision (lead): the remaining time is the scenarios themselves; turning the stand-in modules into action plugins would change what an unreachable member proves and is not done.'
program:
  repo: homelab-iac
  stage: implementation
  agent: "in-process audit agent audit-gate-execution (opus, high, read-only) for the execution pattern; implementation to the worker session task-112-gate-speed (claude-opus-5-5, medium) after its current assignment"
  workspace: /srv/agent-work/task-112-gate-speed
  branch: ''
  pr: ''
  ci: none
  artifacts: []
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

# Merge-gate execution budget on the workstation, redundant validation and remote validation capacity

## Goal

On 2026-12-07 the workstation (12 logical CPUs) saturated while the merge gate validated one candidate beside three
workers' test runs: load above 20, CPU steal 11 to 12 %, all swap used; it was rebooted. The gate must stay as strict
as it is and stop being able to take the whole machine:

1. An enforced local budget: gate units and the workers' local runs are bounded in CPU, memory and scheduling
   priority by systemd (slices, drop-ins), with one bound for the gate's nested parallelism. Initial values are
   hypotheses; they are measured and adjusted. The four-agent limit of the orchestration stays independent of it.
2. The audit of this execution pattern (concurrent steps, nested pools, the gate's self-test running gates, steps
   run for both the trusted gate and the candidate's, repeated checks, evidence that could be reused, Plane-only
   steps, leftovers of an interrupted run) separates redundant work from what security and integration need;
   demonstrated redundancy is removed, no required check is skipped.
3. Heavy validation is evaluated for the existing runner pool, with the evidence authenticated and bound to the
   exact candidate, the trusted validation configuration and the tool versions; merge authorization, publication
   credentials and privileged operations stay where they are.
4. The gate report (TASK-112) also records CPU time, peak memory, peak process count, queue time, cache use and
   repeated work, machine-readable and as a summary, with history in VictoriaMetrics and Grafana.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- The gate: `scripts/merge-gate.sh`, `scripts/merge-gate-steps.py`, `scripts/lead-integrate.sh`,
  `scripts/merge-gate-report.py`, `tests/merge-gate.py`; its role: `ansible/roles/agent_worker/tasks/merge_gate.yml`.
- TASK-112 (reports, collector, regression warnings; the concurrent steps and the slow-steps work with `TEST_JOBS`).
- TASK-107 and the runner pool (M024); the publication trust of TASK-113 as the pattern for authenticated evidence.
- The operator's directive of 2026-12-07 (post-reboot recovery and merge-gate performance remediation).

## Acceptance criteria

- [ ] The budget is installed by the `agent_worker` role (no hand-made file left), with a test of the rendered units
- [ ] One bound for nested parallelism inside a gate unit, exported by the trusted gate to its steps
- [ ] Before and after figures on equivalent validation workloads: duration, CPU time, peak processes, load, pressure
- [ ] The audit's redundant work is removed or reused under stated conditions; every required check still runs
- [ ] Interrupted validation (reboot, failed step) is recovered without leftovers and without a full blind rerun
- [ ] The evaluation of remote validation on the runner pool is written, with its trust model, and decided
- [ ] The gate report carries CPU time, peak memory, peak process count and repeated work; history is in Grafana
- [ ] Operational acceptance: a gate run beside four working agents without sustained saturation of the workstation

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
