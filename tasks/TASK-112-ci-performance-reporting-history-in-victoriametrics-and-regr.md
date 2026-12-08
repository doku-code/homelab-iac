---
id: TASK-112
title: CI performance reporting, history in VictoriaMetrics and regression detection across the repositories
summary: "Workflows and the merge gate write a summary and a structured report with stage durations, a collector feeds the existing monitoring, regressions against a rolling baseline raise a warning"
type: task
status: in-progress
priority: high
milestone: M027
created: 2026-12-07
updated: 2026-12-08
tags:
- ci
- performance
- observability
depends_on:
- TASK-107
related: []
related_decisions: []
related_implementations: []
related_tests: []
tests_justification: ""
verification_commands: []
evidence:
- '2026-12-07 delivered by a worker (claude-opus-5-5, medium), reviewed twice (opus, high): main''s parser marks the steps that may run concurrently (56 of the Validate steps), the gate runs them with MERGE_GATE_JOBS (default 4, MemoryHigh 6G under the 8G limit), stops and reports cleanly on a failure or a signal, and writes a run report (JSON and Markdown, memory peak, throttling counters, skipped cases) with one metric push through scripts/job_metrics.py. Round 1: one major (memory) and nine smaller items; round 2: merge as is, two minors and three nits done as well. On the candidate after 4c7c79a6; the first concurrent run is the integration after its own.'
- '2026-12-07 first runs of the concurrent gate (MERGE_GATE_JOBS 4, 63 concurrent steps, 9 GB workstation): candidate pass of 735dcb6b: steps 1082 s of wall time for 3279 s summed; 5157a574 (single pass, main''s own copy): steps 1077 s for 3356 s summed, gate 1270 s, integration 1456 s, memory peak of the steps unit 1.80 GiB, memory.events high 0 and max 0, 70 ok, 11 skipped; the serial gate took 2024 to 2343 s per pass. Run reports in .local/merge-gate/<sha>.report.md, metrics pushed. Slowest steps under concurrency: the PostgreSQL backup tests 866 s, the merge gate''s own test 528 s, the resolver tests 267 s (candidates for the next round). Defect found by CI on 735dcb6b: Validate failed on the runner (bash 5.2.15): two children that end together (a step killed by the watchdog, and the watchdog) are reaped at once and wait -n hands out only one; the next call returns 127 with the name unset and the gate died with an unbound variable (tests check_gate_stop, check_gate_concurrency). Reproduced in a bookworm container; fixed in reap (the remaining recorded pid is collected with wait <pid>): the three concurrency checks 6 of 6 each and the whole self-test pass there.'
- '2026-12-07 CI (Validate) was red on main from 735dcb6b: the gate''s self-test under the runner''s conditions. Three causes, each reproduced in a container (python:3.13-bookworm, root, bash 5.2.15, a first process that reaps nothing) and corrected: bash 5.2 does not hand out through wait -n a child that ended while the shell ran a foreground command (the worker''s rewrite: steps are found ended in /proc and their status taken with wait <pid>); a killed orphan stays a zombie where nothing reaps it and kill -0 on its group still succeeds, so the gate waited out the whole grace period (a group of zombies is not alive; the test sets PR_SET_CHILD_SUBREAPER so the condition exists on any host); bash 5.2 ends the whole shell when $(<file) cannot open its file, also inside a condition (read is used, with a static check). Independent review (opus, high effort; .local/reviews/g52-gate-review-full.md): no path to a wrong PASS; one major confirmed by its own check on bash 5.3 (bash''s notice for a killed child, written where wait''s complaints go, was taken for a lost status) and three minors, corrected: only wait''s 127 with a complaint is a lost status, the gate stops every step before it gives up, /proc entries are read whole and an unreadable one is not an ended step, a step is the gate''s own child with its start time, the collection test waits on a start barrier instead of the clock. The whole tests/merge-gate.py: 2 of 2 in the container, pass on the workstation (bash 5.3.9). Left open from the review, both older than this change: the watchdog''s sleep can outlive it in one narrow window, and with one job a TERM to the gate reaches only the step''s leader. Gate passes measured today (four jobs): 1180 s and 1149 s of steps for 3660 s and 3397 s summed; the bound is the PostgreSQL backup test step (923 s): the worker''s next round.'
- '2026-12-07 gate housekeeping branch (old wiki trigger pin dropped, the gate review''s five open points, SKIPS_NEXT, Renovate pull requests 3 to 6 without the vendored harness): the lead verified every pinned image digest against its registry''s manifest digest (13 references, all equal; log in the lead''s review folder) and the checkout action''s commit against tag v6.0.0 at code.forgejo.org (equal). Independent review: merge after one blocker (two new probes of tests/merge-gate.py read /proc/sys and assume the owner of pid 1, so they would fail inside the gate''s own unit) and seven smaller points; a candidate cannot authorize its own skip (main''s parser plans both units); the branch lands in two integrations (gate first, workflow lines second). Fixes in work. tests/homepage-k3s.py is not among the gate''s steps: its stale config digest (two card changes since 2026-12-05) was found by the worker and corrected in b18'
- '2026-12-07 (gate housekeeping, first part): the branch''s gate changes (the old wiki trigger pin leaves, the gate review''s open points, SKIPS_NEXT, the node tag beside its digest) with the four fixes of review round 1 (the two probes no longer read /proc/sys or assume who owns pid 1; the parser refuses a mis-keyed SKIPS_NEXT entry; wait''s output read in bounded pieces; only bash''s two message formats count as a lost status) and three tries for the pid probe (round 2, nit 1). Independent review in two rounds: round 1 found one blocker (the probes would fail inside the gate''s unit) and two minors; round 2 ''merge, A then B'', three nits left (NUL bytes in read, the English-only match in local mode: not taken). tests/merge-gate.py passes on the candidate as the lead''s account (188 s); the gated run of this candidate is the first time the reworked probes run under ProcSubset=pid and PrivatePIDs=yes. The gated workflows are unchanged in this part (diff against main empty)'
- '2026-12-07 17:06-17:36Z, CI collector (branch 2): delivered, then checked by the lead against the live Forgejo API (anonymous reads): runs carry created/started/stopped and a status word; jobs carry NO times, the tasks endpoint does (joined by task_id); a run cancelled before it started has started null; 844 runs readable. Independent review round 1: seven majors (job times never written on the live shape, the token would follow a redirect, no progress under the unit''s timeout on the first backfill, blocked counted as waiting, others), fixed; job queue time REMOVED (the API does not expose when a job began to wait); round 2: ''merge'', one minor in work. Not merged yet, not deployed; tests/ci-collector.py joins the gate with the second housekeeping part'
- '2026-12-07 18:13Z: gate housekeeping, first part, on main (bd8a9056) through the two-pass integration of a gate change: main''s trusted gate PASS and the candidate''s own gate PASS (ran=69 skipped=11 each); the second pass is the first run of the reworked probes inside the gate''s unit (ProcSubset=pid, PrivatePIDs=yes, claude-gate), which the author could not run. Second part (the workflow pins, the Renovate requests 4 to 6) and the CI collector with its test as a gate step: next gate change'
- '2026-12-07 18:25Z, integration candidate for the second part and the collector: from Renovate request 4 only the pins outside Kubernetes (the workflows'' checkout action by commit, the monitoring Compose file''s images by digest) and request 5 (Windmill''s postgres digest); HELD until three K3s servers are Ready: the pins of three Recreate Deployments (Homepage, NetBox''s access proxy cache, the TrueNAS graphite exporter, with tests/netbox.py) and request 6 (kube-state-metrics chart 9.1.1), so requests 4 and 6 stay open on Forgejo. CI collector merged (reviewed twice, head 84298a7d) with doku-platform/doku-engineering (anonymous read verified, 3 runs) and the runner labels doku-ci and doku-platform-ci added, 35 runs a pass so that eight repositories keep the pessimistic 300 s inside half the unit''s timeout; its test is a Validate step (in-process stand-in, no listener) and in the offline-tests list. Run on the candidate: tests/merge-gate.py (282 s), ci-collector (12 checks), observability, homepage, renovate, service-integration, windmill: pass; both Compose files validate'
- '2026-12-07 18:36Z: the gated integration of the previous candidate FAILED at step 19 (tests/ci-runner.py: a refusal run of ansible-playbook ended without any task output, IndexError at line 578) while the workstation was overloaded by the lead''s own parallel test runs beside the gate and three workers (load average 24, swap full, a kernel RCU stall warning at 18:32:52Z); the step passed in both passes of the integration before it and in CI on the same code. Not verified as the cause; the candidate goes through the gate again inside the next one, with no other heavy run by the lead beside it. Discovered work: tests/ci-runner.py should print a refusal run''s output when it has no task line'
- '2026-12-07 19:27Z (collector live; tests'' temporary files): with main at 7cb4deb1 (both gate passes PASS, ran=70 skipped=11) the CI collector ran once by hand (1481 samples, 0 dropped, 14 gate reports, 8 repositories ok; homelab-iac 35 runs counted, 815 left for the next passes), make ci-collector-install enabled the user timer (every 5 minutes, linger on), the ten homelab_ci_* metric names are in VictoriaMetrics and the rules CiCollectorNotRunning and CiRepositoryUnreadable are loaded in vmalert (105 rules, no error; observability-configure in its role-only form, 3 changed). The tests'' temporary directories: tests/fixtures/scratch.py with its guard in check-quality and the Validate step ''Test that the tests leave no temporary files'' (56758e00, reviewed: merge after one major, a signal handler inherited by forked pool workers, shown by a run and fixed); two stale 304 MB provider caches of earlier test runs were removed from /tmp after inspection. Lesson recorded: the b21 candidate''s gate failed at step 19 (tests/ci-runner.py, a refusal run without a task line) while the lead ran heavy tests beside the gate on a workstation with its swap full; cause not proven, the step passed in the passes before and after; the lead runs no heavy test beside a gate. Discovered: tests/ci-runner.py should print a refusal run''s output when it has no task line.'
- '2026-12-07 20:01Z (regression warnings, reviewed; not yet deployed): three warning-only vmalert rules (CiGateStepSlower, CiWorkflowSlower, CiQueueSlower: the last day''s median against the 14 days before, a relative and an absolute threshold, run minimums, for 6h, keep_firing_for 60h, a daily repeat) and the dashboard row Regressions (0e10c418). Independent review (medium): rule semantics, label matching, the tests and the ci-runner change sound; merge after two majors, both fixed: the rules file is checked by the pinned vmalert''s dry run before it replaces the deployed one (a file that does not load would stop vmalert and every alert), and a firing warning survives a quiet weekend. Run by the lead with the pinned image vmalert v1.157.0 (-dryRun, no network): the new rules file exits 0; a copy with a broken template exits 255 naming the rule and the parse error; a copy with an unknown field exits 255 (so keep_firing_for is a field this version knows). Read live in VictoriaMetrics at 19:46Z: 70 gate steps have at least 5 successful runs in the last day, none has a baseline sample (collection started today: nothing can fire before about 2026-12-09), counts are equal with and without the rollup cache, one step''s 14 samples have 14 distinct timestamps. Decision (lead): the work package for a persistent regression stays the lead''s manual act until the backlog is in OpenProject; that part of the third criterion is not met. Not verified: the annotation''s query template with data (first pending warning), the hold across a real quiet day, VictoriaMetrics'' median for an even count. tests/ci-runner.py''s refusal assertions now print the run''s bounded output instead of an IndexError (the failure of the b21 gate at 18:36Z was not reproduced).'
- '2026-12-08 gate wall time, branch A (worker commits c62ef0fb and 2de4a622, merged into cand/op20): the two longest tests run in parts as concurrent steps (tests/merge-gate.py in 4 parts, tests/postgresql-backup.py in 3 parts plus the playbook syntax step), the gate report warns on a step 1.5 times its median over the last ten passing runs and prints throughput apart from CPU containment. Worker measurements (alone, TEST_JOBS=1): merge-gate test 540 s, of which check_integration 208 s; PostgreSQL test 582 s, of which test_restart_pending 335 s in 21 ansible-playbook starts; in the gate both run 2.1 to 2.6 times slower; a run uses 5628 CPU-seconds over 1968 s, so 5 CPUs cannot finish under about 1126 s by scheduling alone. Predicted 1968 s to about 1556 s (simulation, not a gate run). Independent review (opus high, .local/reviews/112-gate-wall-a-review.md): no coverage loss (37 checks and 7 groups each in exactly one part, the partition check runs in every invocation, an unknown part fails, no part set runs everything), 2 step names removed and 8 added, needs --accept-gate-change and --accept-removed-steps; its findings 2 and 3 (a zero median, a malformed earlier report, throughput counted over both gates) and 6 (guide) fixed by the lead in d6ffaea1 with test rows. The measured before and after comes from this candidate own gate run and is recorded when it ends.'
- '2026-12-08 16:44Z measured, comparable candidates on the same gate budget (5 CPUs, 4 jobs, TEST_JOBS 1): op19 (main e26cfafc, before the split) main steps unit 2118 s wall, 5802 s summed over 84 steps, gate 2147 s; op20 (main dedc551e, the two long tests in parts) 1690 s wall, 5716 s summed over 91 steps, gate 1719 s: 20 percent less wall time for the same work (the 82 steps both runs have: 2912 s then 2861 s summed), with three worker sessions running tests beside the second run (Rebuild controller environment 231 s against 148 s). Critical path now: the PostgreSQL rolling-restart part 769 s and the merge-gate integration part 632 s. Second measurement, CI against the gate on e26cfafc: Forgejo CI (runner homelab-iac, a 6 vCPU guest on pve-compute, one step at a time) ran the whole validate.yml in 691 s; the same micro-benchmark gives 0.89 s on that guest against 3.2 to 3.8 s on the workstation (python loop of 20 million), 0.18 s against 1.07 s (300 git starts): the workstation host is an Intel i5-10500T with turbo off (2.3 GHz) whose 12 threads all belong to the workstation guest, the runner host an AMD Ryzen 9 9950X3D. tests/openproject-migrate.py takes 270 s at TEST_JOBS 1 and 251 s at TEST_JOBS 5 on the workstation, about 72 s in CI: per core the workstation is 3.6 to 6 times slower for this workload, so scheduling on it cannot reach the 10 minute target; the note is .local/reviews/112-ci-vs-gate-finding-20261208.md. Open, for the operator: turbo on pve-management; offline steps on a guest without credentials on pve-compute with evidence bound to the commit, the trusted gate code and the tool versions (design first).'
- '2026-12-08 18:48Z CHECKPOINT at the cutover freeze (runbook step 2; session task-112-gate-speed idle). Done and on main: branch A (the two long tests split into parts; main steps unit 2118 s to 1690 s measured on comparable candidates), the report median warning and throughput line. Done, not merged: branch B (reuse of validation evidence; worker/task-112-gate-wall-b 3db4824e, needs a high review and a rebase) and the affected-test selection (task/task-112-affected-tests bf909eb9 on base dde4d3cb: scripts/affected-tests.py recorded under strace, tests, make targets, the terraform environment helper). Its independent review (opus, high): usable as an advisory tool after one data fix, not to be wired into the gate yet: the data file holds 20 probes with the recording account''s absolute scratch paths (must not merge as is); a record is valid only at the commit it was recorded from (stale records under-select); skipped cases during recording are not detected reliably; added or deleted paths and excluded trees never reach the complete-run fallback; the run mode validates the tool''s own tree. Measured by the lead: per core the workstation is 3.6 to 6 times slower than the CI guest''s host (CI validates in 691 s), so the remaining gap is the CPU, not the workload. Next (brief written, sent after the cutover on the work package): A the review''s fixes, B recording in the gate''s environment, C the controller-environment and collections caches, D design only for the gate''s offline steps on a credential-free guest on the fast host with bound evidence. Operator decisions open: turbo on the workstation''s host; the offline steps on the fast host.'
program:
  repo: homelab-iac
  stage: planned
  agent: task-112-gate-speed
  workspace: /srv/agent-work/task-112-gate-speed
  branch: task/task-112-affected-tests
  pr: ''
  ci: none
  artifacts: []
  blockers: []
  authorization: "granted 2026-12-07: the operator's directive 'Post-Migration Engineering Assurance, Shared Engineering Standards and Performance Optimization' and ADR-021 (routine engineering; read-only audit first; no destructive cleanup, no change to the operator's own agent harness upstream, approval boundaries unchanged)"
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

# CI performance reporting, history in VictoriaMetrics and regression detection across the repositories

## Goal

CI and merge-gate time is measured, reported with every run and watched over time, so that a slowdown is noticed when it starts.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- extends M024 (runner pool, runtime images, caching): no other CI platform, no other monitoring stack
- queue time, job time, workflow time, merge-gate time, publication time and automation run time are different measurements and stay separate
- check `FORGEJO_STEP_SUMMARY` and artifact support on the deployed Forgejo and runner versions before relying on them

## Acceptance criteria

- [ ] Shared, versioned reporting used by the repositories: a Markdown summary and a structured report per substantial workflow and per merge-gate run (stage durations, tests, cache, comparison with a compatible baseline), which never changes the validation's exit status and adds little time.
- [ ] A trusted read-only collector puts queue, job, workflow and gate durations, failure rates and runner saturation into VictoriaMetrics with bounded labels (no commit, run or branch labels), with a Grafana view.
- [ ] Regression detection against a rolling baseline of comparable successful runs, relative and absolute thresholds, warnings first; a persistent regression becomes one deduplicated work package.
- [ ] Representative benchmarks for the reusable automation where meaningful (offline on pull requests, integration on a schedule, live only when authorized).
- [ ] Demonstrated workflow inefficiencies removed (repeated installs, duplicate validation of the same immutable candidate, serial independent checks) without removing a required check; before and after measured on real runs.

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
