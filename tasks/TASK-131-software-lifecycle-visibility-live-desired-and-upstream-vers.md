---
id: TASK-131
title: "Software lifecycle visibility: live, desired and upstream versions on one Grafana dashboard, with proportionate alerts"
summary: "No place shows deployed version against Git against upstream: bounded-cardinality metrics from the service inventory and Renovate's own report, a Grafana dashboard that keeps the six states apart, alerts for failed or suspended Renovate and persistent drift"
type: task
status: in-progress
priority: medium
milestone: M017
created: 2026-12-08
updated: 2026-12-08
tags: []
depends_on: []
related:
- REF-renovate-45-14-1-the-run-report-reporttype-file-and-what-it
- TASK-130
- TASK-054
- TASK-020
related_decisions: []
related_implementations:
- services/renovate/versions.py
- services/renovate/components.json
- services/renovate/cronjob.yaml
- services/renovate/config.js
- services/renovate/kustomization.yaml
- services/renovate/coverage.yaml
- scripts/renovate-coverage.py
- scripts/docs-maps.py
- scripts/grafana-dashboards.py
- services/observability/dashboards/versions.json
- services/observability/alerts.yml
- services/observability/kube-state-metrics.yaml
- ansible/roles/observability/templates/alertmanager.yml.j2
- services/homepage/config/services.yaml
related_tests:
- tests/versions.py
- tests/renovate.py
- tests/renovate-coverage.py
- tests/observability.py
- tests/homepage-k3s.py
tests_justification: ""
verification_commands:
- .venv/bin/python tests/versions.py
- .venv/bin/python tests/renovate.py
- .venv/bin/python tests/renovate-coverage.py
- .venv/bin/python tests/observability.py
- .venv/bin/python scripts/docs-maps.py --check
evidence:
- '2026-12-08 offline, worker clone: tests/versions.py, tests/renovate.py, tests/renovate-coverage.py, tests/observability.py (charts rendered), tests/homepage-k3s.py, tests/homepage.py, tests/service-integration.py PASS; docs-maps --check and grafana-dashboards.py --check clean. Not deployed, nothing read live.'
- '2026-12-08 round 2 (review of 67f786f4), offline: versions exits 0 on malformed reports, a refused, cut or garbled push (tests/versions.py failures()); the bump and risk-change cases fail against round 1''s queries and pass now; tests/merge-gate.py reported PASS with components.json in docs-maps PAGES, but from a run that ended before the loopback cases were committed (corrected in round 3). Converter memory measured offline: 20 MiB (6.5 kB report), 41 MiB (5 MB report). Not deployed.'
- '2026-12-08 round 3 (lead pre-gate run of cand/op14: check_real_workflows refused tests/versions.py, which listens on loopback): the malformed-report and whole-push cases record versions.push and run in the gate; the import-API and closed-port cases print SKIPPED under the no-loopback variable of the gate set to 1 (CI runs them); tests/versions.py allowed to name the variable. Offline on cand/op12 + this branch: tests/versions.py PASS plainly and with the variable (2 SKIPPED lines, also with loopback bind and connect denied), tests/merge-gate.py whole PASS (6 min), tests/renovate.py, tests/tempdirs.py, check-quality, harness check PASS.'
- '2026-12-08 lead: round 1 reviewed (two majors: the versions container could fail the Job; false drift for 12 h after a bump), round 2 reviewed: mergeable yes, safe to sync yes (.local/reviews/131-version-visibility-review.md, -review-r2.md). The lead''s pre-gate run on the candidate found tests/versions.py listening on loopback without the gate''s skip convention (tests/merge-gate.py check_real_workflows failed); round 3 fixes it and the lead read the diff. Not deployed: a manual Renovate run on 2026-12-08 07:18Z (preset v1.2.0, before this change) exhausted k3s-server-03 (node-wide OOM, API away 07:19:27Z to 07:22:08Z); Renovate''s schedule is held by hand (Argo CD automated sync off, CronJob suspended, annotation homelab.doku-lab.net/hold) and the live verification of this task waits for memory headroom on the k3s servers. The CronJob now carries a required anti-affinity against OpenProject''s web pod and a 1536Mi request (tests/renovate.py).'
program:
  repo: homelab-iac
  stage: operational-verification
  agent: none
  workspace: ''
  branch: ''
  pr: ''
  ci: none
  artifacts: []
  blockers: []
  authorization: 'granted 2026-12-08: the directive N of the operator (engineering integration, platform polish and software lifecycle), saved under .local/reviews/directives; approval boundaries unchanged except the decommissioning of Plane within its stated prerequisites'
  workstream: Observability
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

# Software lifecycle visibility: live, desired and upstream versions on one Grafana dashboard, with proportionate alerts

## Goal

One place that shows, per deployed component, the version Git deploys, the newest upstream version Renovate found, what
is pending (pull request open, awaiting approval, blocked), security-flagged updates, the age of the oldest pending
update, the coverage class and, where something reports it, the running version and its drift from Git; plus
Renovate's own run (last success, failures, suspension, problems). Six states kept apart (detected upstream, pull
request open, merged in Git, synced by Argo CD, running, verified); a state nothing reports reads "not reported".
Alerts few and slow, none per upstream release. No new service, no new credential, no registry polled by us.


## Context

Relevant documents, prior decisions and existing implementations to reuse:

- [TASK-130](TASK-130-renovate-in-operation-audit-of-runs-and-limits-dependency-co.md): the coverage inventory
  (`services/renovate/coverage.yaml`, `scripts/renovate-coverage.py`), whose classes and pins this reuses.
- [TASK-054](TASK-054-renovate-on-k3s-scheduled-cronjob-shared-presets-explicit-on.md): the Renovate CronJob.
- [TASK-020](TASK-020-lean-observability-prometheus-loki-grafana-and-alloy.md): collectors, allow-lists, vmalert.
- Renovate 45.14.1's report (`lib/instrumentation/reporting.ts`, `types.ts`; branch summary in
  `workers/repository/finalize/repository-statistics.ts`): per repository `packageFiles` (deps with `updates`, each
  with `releaseTimestamp`, `isVulnerabilityAlert`) and `branches` (`prNo`, `result` of `BranchResult`, `upgrades`).

Design: [services/renovate/README.md, Version metrics](../services/renovate/README.md#version-metrics).

## Acceptance criteria

- [x] Upstream and pending come from Renovate's own report, converted by the CronJob's last container
  (`services/renovate/versions.py`) and pushed to VictoriaMetrics without a credential; no new long-running service.
- [x] Desired from the pins of `coverage.yaml` (`components.json`, written and checked by `make docs-maps`).
- [x] Running from kube-state-metrics' `kube_pod_container_info` (added to the allow-list) for components whose pin is
  an image tag in a k3s manifest; every other component reads "not reported", never the Git value.
- [x] Bounded cardinality (one series per component and state; versions only on info series; no free-text label),
  tested on a sample report.
- [x] Dashboard `versions` (generated, existing style): per-component table, run state, counts per class and state,
  oldest pending update per risk class; linked from the Renovate Homepage card.
- [x] Alerts `software-lifecycle`: stale run, suspended, unobserved, metrics stale, drift (a day), approval pending
  per risk class (14 days); none per release; slow ones repeat daily.
- [ ] Deployed and read live by the lead (Argo CD sync of renovate and monitoring, `make observability-configure`,
  one Renovate run, the dashboard and series observed).

## Verification

Commands that prove the criteria (also listed in `verification_commands`):

```
.venv/bin/python tests/versions.py
.venv/bin/python tests/renovate.py
.venv/bin/python tests/renovate-coverage.py
.venv/bin/python tests/observability.py
.venv/bin/python scripts/docs-maps.py --check
```

## Tests

Tests added or updated for this change (paths also listed in `related_tests`):

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| tests/versions.py | conversion of a sample report, class consistency with renovate-coverage.py, cardinality and labels, CronJob wiring, dashboard and alert queries on produced series, alert behaviour on synthetic series | `.venv/bin/python tests/versions.py` | PASS 2026-12-08 |
| tests/renovate.py | CronJob shape: Renovate as init container, versions container read-only, no token, ConfigMap files | `.venv/bin/python tests/renovate.py` | PASS 2026-12-08 |
| tests/observability.py | allow-lists cover every dashboard and alert query (versions.json among the generated boards); offline PromQL gains last_over_time, absent_over_time | `.venv/bin/python tests/observability.py` | PASS 2026-12-08 |
| tests/renovate-coverage.py | the new inventory row (the converter's Python image) | `.venv/bin/python tests/renovate-coverage.py` | PASS 2026-12-08 |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| Offline tests (versions, renovate, renovate-coverage, observability, homepage-k3s, homepage, service-integration) | PASS | worker clone, branch of TASK-131 | 2026-12-08 |
| vmalert dry run of alerts.yml | not verified (no Docker access as claude-worker; the role's copy task runs it before replacing the rules) | ansible/roles/observability/tasks/main.yml | 2026-12-08 |
| Renovate writes the report in a real platform run, versions pushes, series in VictoriaMetrics | not verified (no live access) | | |
| Dashboard renders in Grafana (joined table, "not reported" cells) | not verified | | |

Open items:

- Synced by Argo CD: Argo CD's metrics are not scraped; enabling `controller.metrics` is an Argo CD installation change
  (`make argocd-deploy`, operator approval), then a scrape in `cluster.alloy` and `argocd_app_info` on the dashboard.
- Verified: nothing records a verification as a metric; until something does, the state is "not reported".
- Running outside k3s (VMs, LXCs, TrueNAS, binaries) and for chart-deployed images: not reported. Candidates already
  collected: `garage_build_info`, `cilium_version`; a per-component mapping is not written.
- Security: Renovate's flag covers PyPI (OSV) only; images and charts have none.
- Age: from the release date; Renovate's report has no date for a pull request or an approval request.
- Renovate's own running version: it runs as an init container, and `kube_pod_init_container_info` is not collected;
  "not reported" (README). Images of CronJobs and of Helm values files are not compared either (components.json's
  image kind).
- Drift compares tags: a new digest under the same tag is not seen.
- What still fails the Job after Renovate succeeded (outside versions' script): the Python image never pulled, an OOM
  kill of versions, the node lost; shown as RenovateRunStale, not VersionMetricsStale (cronjob.yaml, README).
- First run: read `kubectl -n renovate logs job/<name> -c versions` (report_bytes, peak_mib against the 128Mi limit).

Review round 2 (2026-12-08): the catch-all in versions.main() and its failure tests; only the newest image series and
info series of a component count (push time as value), so a bump shows no lingering drift and a risk change keeps one
risk per component; the report in its own emptyDir, the only volume versions shares; image kinds; RenovateUnobserved
held by KubernetesMetricsSourceMissing; label values escaped; components.json in docs-maps' PAGES so the gate's
generated-docs patch repairs it; the report format in
[REF-renovate-45-14-1](../docs/reference/external/renovate-45-14-1-the-run-report-reporttype-file-and-what-it.md).

Review round 3 (2026-12-08): the merge gate's steps unit has no loopback; tests/versions.py skips its two socket
cases there and says so, as tests/homepage-k3s.py does.

## Completion summary

_Not completed._
