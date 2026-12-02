---
id: TASK-046
title: "Observability on its own VM: infra-observability-01 with VictoriaMetrics, vmalert, Alertmanager, Loki and Grafana"
summary: Metrics, logs, alerts and dashboards leave k3s for a VM behind the edge pair; the cluster keeps only its collectors (ADR-020).
type: task
status: in-progress
priority: high
milestone: M015
created: 2026-12-02
updated: 2026-12-02
tags: [observability, victoriametrics, loki, grafana, docker-compose, edge, recovery]
depends_on: [TASK-042, TASK-045]
related: []
related_decisions: [ADR-020, ADR-015, ADR-017]
related_implementations: []
related_tests: []
tests_justification: ""
verification_commands: []
evidence: []
---

# Observability on its own VM: infra-observability-01

## Goal

Metrics, logs, alerts and dashboards answer while the k3s cluster is down, and their writes leave the disk
`k3s-server-01` shares with etcd ([ADR-020](../docs/decisions/ADR-020-recovery-critical-services-run-on-their-own-guests-outside-k.md),
[M015](../milestones/M015-recovery-critical-services-outside-k3s.md)).

## Context

- Operator's word, 2026-12-02: "move grafana, authentik and vaultwarden outside"; the history may move without a
  second copy (it is a single copy today: `local-path` volumes on `k3s-server-01`, 106 MB of metrics).
- Target: `infra-observability-01`, VM 355, `192.168.0.55` (the PostgreSQL servers already admit it for
  Grafana's database), Docker Compose with the releases k3s runs: VictoriaMetrics v1.157.0 (90 days), vmalert
  v1.157.0, Alertmanager v0.35.0 (Discord), Loki 3.6.11 (7 days), Grafana 13.3.1 (state in PostgreSQL, sign-in
  through Authentik).
- What stays in k3s: the collectors (Alloy with its scrapes and probes, kube-state-metrics, the TrueNAS
  exporters) and Services without selector named `victoria-metrics` and `loki` that lead to the VM, so the
  collector's configuration and the Homepage's queries keep their addresses.
- Agents on the VMs and the Proxmox hosts push through the edge pair: `metrics.doku-lab.net` and
  `logs.doku-lab.net`, write paths only, allow-list of managed hosts (they pushed through Traefik in k3s).

## Plan and checkpoints

1. [ ] OpenTofu root `terraform/stacks/observability`, role `observability`, Make targets, tests; VM created and
       the five services running beside the k3s stack (nothing points at them).
2. [ ] Alert rules in one plain file read by the VM's vmalert; dashboards and data sources provisioned from Git.
3. [ ] History copied (VictoriaMetrics snapshot; Loki directory if practical).
4. [ ] Writers switched: the cluster's Services to the VM; agents re-pointed to the edge names; Grafana's name
       on the edge; Homepage reads the VM.
5. [ ] The four charts (VictoriaMetrics, vmalert with Alertmanager, Loki, Grafana) and their routes removed from
       the `monitoring` application; volumes deleted on the operator's word.
6. [ ] Alerts verified end to end (a test alert reaches Discord), sign-in to Grafana through Authentik.

## Acceptance criteria

- [ ] Every scrape target and every agent visible in the VM's VictoriaMetrics; no alert rule lost (same count).
- [ ] Grafana on the VM shows the nine dashboards with data, signed in through Authentik.
- [ ] Nothing of the metrics, logs, alerting or dashboards path runs in k3s except collectors.
- [ ] etcd WAL fsync on `k3s-server-01` measured after the move.

## Verification

```
make observability-check && make edge-check && make dns-check
```

## Tests

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| | | | not written yet |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| | not verified | | |

## Completion summary

Remaining: everything; see the checkpoints above.
