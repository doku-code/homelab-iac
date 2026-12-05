---
title: 'TASK-046 — Observability on its own VM: infra-observability-01'
description: Metrics, logs, alerts and dashboards leave k3s for a VM behind the edge pair; the cluster keeps only its collectors (ADR-020).
published: true
tags:
- task
- completed
- observability
- victoriametrics
- loki
- grafana
- docker-compose
- edge
- recovery
editor: markdown
date: '2026-12-02T00:00:00.000Z'
dateCreated: '2026-12-02T00:00:00.000Z'
---

# TASK-046 — Observability on its own VM: infra-observability-01

> **ID:** TASK-046 · **Type:** task · **Status:** completed · **Updated:** 2026-12-02 · **Source:** Homelab/homelab-iac · commit [c94b4b3a172d](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/c94b4b3a172da0a030432401839dbf54efcac987/tasks/TASK-046-observability-on-its-own-vm-infra-observability-01-with-vict.md) · `tasks/TASK-046-observability-on-its-own-vm-infra-observability-01-with-vict.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-046-observability-on-its-own-vm-infra-observability-01-with-vict.md)
>
> **Related:** [ADR-020: recovery-critical services on their own guests outside k3s, behind an edge proxy pair](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k) · [ADR-015: PostgreSQL runs on three Patroni VMs outside k3s](/docs/decisions/adr-015-postgresql-runs-on-three-patroni-vms-outside-k3s) · [ADR-017: Authentik is the single sign-on of the platform, declared in Git, never a bootstrap dependency](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in) · [TASK-042 — Edge proxy pair outside k3s: infra-edge-01 and infra-edge-02 with a shared address](/tasks/task-042-edge-proxy-pair-outside-k3s-infra-edge-01-and-infra-edge-02) · [TASK-045 — Authentik on its own VM: infra-identity-01 under Docker Compose behind the edge pair](/tasks/task-045-authentik-on-its-own-vm-infra-identity-01-under-docker-compo)

## Goal

Metrics, logs, alerts and dashboards answer while the k3s cluster is down, and their writes leave the disk
`k3s-server-01` shares with etcd ([ADR-020](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k),
[M015](/milestones/m015-recovery-critical-services-outside-k3s)).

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
       volume and Vaultwarden's were deleted on the operator's word on 2026-12-02.
6. [x] A test alert reached Discord; Grafana sign-in through Authentik.
7. [x] Outage proof (M015): the collector jobs that need no Kubernetes moved to the VM's agent
       (`services/observability/infrastructure.alloy`), proven by a second stop.

## Acceptance criteria

- [x] Every scrape target and every agent visible in the VM's VictoriaMetrics; no alert rule lost (35 of 35).
- [x] Grafana on the VM shows the nine dashboards with data, signed in through Authentik.
- [x] Nothing of the metrics, logs, alerting or dashboards path runs in k3s except collectors.
- [x] etcd WAL fsync on `k3s-server-01` measured after the move.
- [x] Old volumes deleted on the operator's word.
- [x] With the k3s cluster stopped, the switch, pfSense, the edge pair and the network and service probes keep
      reporting and alerting (2026-12-02).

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
| Old volumes | operator's word 2026-12-02: `monitoring/server-volume-victoria-metrics-0` (local-path, deleted with its claim) and Vaultwarden's (see TASK-044) deleted; only NetBox's two claims remain in the cluster | `kubectl get pv,pvc -A` | 2026-12-02 |
| Outage proof, first stop | with the three k3s servers down, 13 hosts outside k3s kept writing metrics and logs, `HostSilent` for the servers reached Discord (0 failed); but pfSense, the switch and TrueNAS went silent too: their scrapes ran in the cluster's collector | `qm shutdown` of the three k3s servers 22:37-22:49 (M015) | 2026-12-02 |
| Infrastructure collector | `infrastructure.alloy` on the VM's agent (writes to `127.0.0.1`), the switch's sign-in in `/etc/alloy-snmp/auth.yml` (0640 root:alloy); 20 components healthy; the switch answers SNMPv3 from `.55`. Radarr, Sonarr and Prowlarr answered the VM `000` (their firewall admits only the cluster's nodes): their probes stay in `cluster.alloy`. After Argo CD synced `e118cd1`: one sample per source (switch 4 per minute, pfSense 1, each edge container 1), 22 web and 9 network probes, none failing; Secret `switch-snmp` deleted | `make observability-agents` (limit), Alloy `/api/v0/web/components`, VictoriaMetrics queries | 2026-12-02 |
| Outage proof, second stop | scoped silences for what must break (pod and Cilium alerts, the servers' `HostSilent`, probes of k3s-fronted apps, TrueNAS). After 11 min down: switch 20 samples in 5 min, pfSense 5, each edge container 5, no network probe failing, only NetBox and Wiki not answering; no unsilenced alert. After the start: 0 probes failing, nothing pending or firing, Discord 25 sent and 0 failed | second stop 23:22-23:35 (M015) | 2026-12-02 |

## Completion summary

Completed 2026-12-02. Metrics, logs, alerts and dashboards run on `infra-observability-01`; the cluster keeps
its own collectors. Follow-up in M015, outside this task: TrueNAS's two exporters still run in k3s, so TrueNAS
goes silent with the cluster; Radarr, Sonarr and Prowlarr are probed from the cluster because their containers
admit only its nodes.
