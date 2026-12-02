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
related_implementations: [terraform/stacks/observability/main.tf, terraform/stacks/observability/variables.tf, ansible/roles/observability/tasks/main.yml, ansible/roles/observability/templates/compose.yml.j2, ansible/roles/observability/templates/loki.yml.j2, ansible/roles/observability/templates/grafana.ini.j2, ansible/playbooks/configure-observability.yml, services/observability/alerts.yml, services/observability/access.yaml, services/argocd/apps/monitoring.yaml, ansible/roles/alloy_agent/defaults/main.yml, ansible/vars/edge.yml, ansible/roles/edge_proxy/templates/sites.yml.j2, Makefile]
related_tests: [tests/observability.py, terraform/stacks/observability/tests/observability.tftest.hcl, tests/edge.py, tests/argocd.py, tests/authentik.py]
tests_justification: ""
verification_commands: [make observability-check, make edge-check, make dns-check, make argocd-check]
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

## What exists

| | |
| --- | --- |
| VM | `infra-observability-01`, VM 355, `192.168.0.55`, 2 cores, 6 GiB, 48 GiB disk, on `pve-management` (it receives a few hundred kbit/s: the inbound loss of that node's port does not matter at that rate) |
| Services | one Compose project in `/opt/observability`: VictoriaMetrics, vmalert, Alertmanager, Loki, Grafana, the releases the charts ran |
| Rules and dashboards | `services/observability/alerts.yml` (35 rules in 7 groups, taken unchanged from the chart values) and `services/observability/dashboards/`, copied by `make observability-configure` |
| Secrets | Grafana's three and the Discord webhook from the store paths `/`, `/monitoring`, `/postgresql`, `/authentik`, root-only or readable by Alertmanager's user only |
| Names | `grafana.doku-lab.net` (LAN), `metrics.doku-lab.net` and `logs.doku-lab.net` (one write path each, managed hosts only) on the edge pair |
| In k3s | collectors only (Alloy, kube-state-metrics, the TrueNAS exporters) and the Services `victoria-metrics` and `loki` without selector, leading to the VM |
| Agents | the 16 hosts push to `metrics.doku-lab.net` / `logs.doku-lab.net` through the edge, certificate verified (they used the sslip.io names on Traefik in k3s, unverified) |

## Plan and checkpoints

1. [x] OpenTofu root, role, Make targets, tests; VM created, the five services running.
2. [x] Alert rules in one plain file; dashboards and data sources provisioned from Git.
3. [x] History copied: VictoriaMetrics snapshot (95 MB, 13,286 series, 14 days) and Loki's store (169 MB).
4. [x] Writers switched: Services in k3s, agents on the 11 VMs and the 5 Proxmox hosts, Grafana's name, Homepage.
5. [x] The four charts, their routes, settings and secrets removed from k3s. Loki's old volume went with its
       StatefulSet (the chart deletes its volume with it), after the copy was verified. The old VictoriaMetrics
       volume and Vaultwarden's are kept: deleting them was refused in the session, it waits for the operator.
6. [x] A test alert reached Discord; Grafana sign-in through Authentik.

## Acceptance criteria

- [x] Every scrape target and every agent visible in the VM's VictoriaMetrics; no alert rule lost (35 of 35).
- [x] Grafana on the VM shows the nine dashboards with data, signed in through Authentik.
- [x] Nothing of the metrics, logs, alerting or dashboards path runs in k3s except collectors.
- [x] etcd WAL fsync on `k3s-server-01` measured after the move.
- [ ] Old volumes deleted on the operator's word.

## Verification

```
make observability-check && make edge-check && make dns-check && make argocd-check
```

## Tests

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| `terraform/stacks/observability/tests/observability.tftest.hcl` | VM 355 at `.55`, own image copy, refusals | `make observability-check` | PASS 2026-12-02, 3 runs |
| `tests/observability.py` | pinned images, the Compose project, retention, vmalert wiring, Discord webhook only in a file, 35 rules, Loki schema, Grafana settings without secrets, firewall, Services without selector in k3s, collectors only in the application, edge write paths, agents through the edge with verification, allow-lists against dashboards and rules | `make observability-check` | PASS 2026-12-02 |
| `tests/edge.py` | one-path sites and named callers (`path`, `sources`) | `make edge-check` | PASS 2026-12-02 |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| Plan and apply | `Plan: 2 to add`; NetBox: VMID 355 and `.55` free; `Apply complete! Resources: 2 added` | `make observability-plan`, `-apply`, `-hostkeys` | 2026-12-02 |
| Configuration | first run refused (the webhook is in the store path `/`, not `/monitoring`: the command now names it); second run `changed=26`, five services healthy, 1.1 of 5.9 GiB used | `make observability-configure` | 2026-12-02 |
| Provisioning | vmalert 35 rules in 7 groups, none unhealthy; Alertmanager ready with the Discord receiver; Grafana 2 data sources, 9 dashboards | APIs of the VM | 2026-12-02 |
| History | metrics: 13,286 series on both sides 10 minutes back, oldest sample 14.1 days; logs: 477,546 lines in a 24-hour window before the copy readable on the VM | snapshot, `tar` over SSH | 2026-12-02 |
| Edge | the workstation (not a managed host) gets 403 on the write path, `pg-01` 204; another path of the name 404; Grafana 200 from `.21` | `curl` | 2026-12-02 |
| Agents | 11 VMs and 5 Proxmox hosts reconfigured; all 16 write fresh samples to the VM | `make observability-agents`, `make observability-hosts` | 2026-12-02 |
| Cluster | 20 namespaced and 4 cluster-wide objects of the four charts, the two routes and four secrets removed; `monitoring` Synced and Healthy with server-side apply; Services `victoria-metrics` and `loki` lead to `192.168.0.55` | `kubectl` | 2026-12-02 |
| After the switch | 12 jobs with fresh samples, no target down, 14 probes, none failing; four alerts fired during the cutover gap (`HostSilent`, `TrueNASSilent`, `TrueNASMetricsMissing`, `SwitchSilent`) and resolved; none firing afterwards | VictoriaMetrics, vmalert | 2026-12-02 |
| Alerting end to end | a test alert posted to Alertmanager; 17 Discord notifications sent since the start, 0 failed | Alertmanager metrics | 2026-12-02 |
| Sign-in | Grafana and Homepage checks pass through Authentik on its VM | `scripts/sso-check.py grafana homepage` | 2026-12-02 |
| etcd after the move | mean WAL fsync 2.3 / 2.0 / 5.7 ms, 96.1 / 99.6 / 93.4 % under 8 ms; `k3s-server-01` still about 45 writes/s, as before: VictoriaMetrics and Loki were not what weighed on its journal | VictoriaMetrics, 30-minute rate | 2026-12-02 |

## Completion summary

Remaining: delete the two old volumes in k3s (`monitoring/server-volume-victoria-metrics-0`, and the
`vaultwarden` namespace with its volume) on the operator's word.
