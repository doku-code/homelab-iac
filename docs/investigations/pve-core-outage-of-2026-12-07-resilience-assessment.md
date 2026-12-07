---
title: 'pve-core outage of 2026-12-07: resilience assessment'
description: 'What the platform did while one Proxmox node was down for 2 h 25 min: PostgreSQL failover, k3s memory exhaustion and control-plane restarts, missing alerts, NetBox sync, restore drill; verified observations apart from suspected causes.'
published: true
tags:
- investigation
- current
- resilience
- incident
editor: markdown
date: '2026-12-07T00:00:00.000Z'
dateCreated: '2026-12-07T00:00:00.000Z'
---

# pve-core outage of 2026-12-07: resilience assessment

> **ID:** INV-pve-core-outage-of-2026-12-07-resilience-assessment · **Type:** investigation · **Status:** current · **Updated:** 2026-12-07 · **Source:** Homelab/homelab-iac · commit [a4e02ab4fc18](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/a4e02ab4fc18596f5284d437b0378d97e560912d/docs/investigations/pve-core-outage-of-2026-12-07-resilience-assessment.md) · `docs/investigations/pve-core-outage-of-2026-12-07-resilience-assessment.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/investigations/pve-core-outage-of-2026-12-07-resilience-assessment.md)
>
> **Related:** [TASK-070 — Backup and recovery integration: PostgreSQL, Plane, Forgejo, Phase, Authentik, Vaultwarden, NetBox, state](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-070-backup-and-recovery-integration-postgresql-plane-forgejo-pha.md) · [TASK-106 — pve-core: unexplained freeze of 2026-12-06 and the corosync retransmissions since 2026-12-01](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-106-pve-core-unexplained-freeze-of-2026-12-06-and-the-corosync-r.md) · [TASK-115 — k3s capacity for the loss of one node (N-1): assessment, VM memory, requests and reserved memory](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-115-k3s-capacity-for-the-loss-of-one-node-n-1-assessment-vm-memo.md) · [TASK-116 — Alerts for what the pve-core outage showed: OOM, etcd leader, control plane, stuck pods, N-1 capacity](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-116-alerts-for-what-the-pve-core-outage-showed-oom-etcd-leader-c.md) · [TASK-117 — doku-netbox: observed, not observed, confirmed absent; homelab-iac consumes the release](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-117-doku-netbox-observed-not-observed-confirmed-absent-homelab-i.md)

Times are UTC. "Verified" means read by the lead session from the named source on the day; raw outputs are under
`.local/reviews/hw-maintenance/` and `.local/reviews/rollout-070/` on the workstation (not in Git).

## Question

What did the platform do while the Proxmox node `pve-core` was down from 11:13 to 13:38 (2 h 25 min), which
protections worked, which did not, and what does that say about the architecture?

`pve-core` carries five guests: `k3s-server-02`, `pg-01` (the PostgreSQL primary at that moment), `dns-01`,
`infra-edge-02` and `ts-router-01`.

## Method

Read-only: the journals of the hosts and guests, `pvecm status` and `pvesh get /cluster/resources` on another node,
`make postgresql-status` and `make postgresql-backup-info`, `kubectl get`, VictoriaMetrics and Alertmanager queries,
the NetBox synchronisation's own journal and a read-only `make netbox-plan`. Nothing was done to Proxmox, no pod was
force-deleted, no service was restarted by the lead during the outage.

## Findings

Verified facts, each with how it was verified.

### The node

| Time | Observation | Source |
|---|---|---|
| 11:12:45 | Last line of `pve-core`'s journal (corosync retransmission lists); no shutdown line, no panic, no watchdog line | `journalctl -b -1` on the node after it came back |
| ~11:13:10 | The four other nodes report the link to it down; the cluster stays quorate with 4 of 5 votes | their journals, `pvecm status` |
| 13:38 | The node boots; by 13:42 its five guests run | `uptime`, `pvesh get /cluster/resources` |
| after | No crash record (`/sys/fs/pstore` empty), no machine-check or NVMe error line in either boot, both NVMe disks report SMART health PASSED and 0 media errors | read on the node |

The software watchdog and the panic settings added on 2026-12-07 (TASK-106) did not reset the node: it stayed down
until 13:38. Who or what started it then is not known to the lead session.

### PostgreSQL (Patroni, three members, pgBackRest to Garage)

| Time | Observation | Source |
|---|---|---|
| 11:13:23 | `pg-03`: last "following a leader (pg-01)" | Patroni journal on `pg-03` |
| 11:13:35 | `pg-03`: "promoted self to leader by acquiring session lock"; timeline 13 → 14 | same; `patroni_postgres_timeline` |
| ~11:50, 13:01 | Virtual address on `pg-03`; `pg-02` quorum standby, streaming, lag 0 | `make postgresql-status` |
| 11:19 → 13:50 | WAL archiving from `pg-03`: 0 failed archive pushes, stanza status 0 on every member that reported, the longest interval without a newly archived segment 1,523 s | `pgbackrest_archive_failed_count`, `pgbackrest_stanza_status_code`, `pgbackrest_archive_last_archived_timestamp_seconds` |
| 13:26:39 → 13:31 | The consensus store Patroni uses (etcd on the PostgreSQL guests, two members left) loses its leader repeatedly; 366 slow-request lines on `pg-02` between 13:00 and 13:45 | etcd journals on `pg-02`, `pg-03` |
| 13:26:44 → 13:30:58 | `pg-03` stays primary 16 times "because failsafe mode is enabled and all members are accessible" | Patroni journal |
| 13:31:39 → 13:31:48 | `pg-03` demotes itself ("failed to update leader lock in DCS"), then promotes itself again 9 s later; timeline 14 → 15 | Patroni journal; `patroni_postgres_timeline` |
| 13:43 | `pg-01` back as quorum standby, streaming, timeline 15, lag 0; three members | `make postgresql-status` |

The alert `PostgresMemberMissing` fired during the outage and `PostgreSQLWALArchiveFailing`-class alerts did not
(nothing failed). The failover alert had been verified to reach the Discord receiver earlier that morning (fired
11:08:33, 0 failed notifications); the Discord message itself was not read.

### Name resolution, edge, applications

- `dns-02` answered on the service address throughout; `LanDnsNotRedundant` fired (Alertmanager).
- `infra-edge-01` served alone; `EdgeNotRedundant` fired.
- OpenProject and Plane web pods were rescheduled and their names answered (HTTP 200 or the sign-in redirect) at
  the checks of ~11:50 and 13:01. Pods of the dead node stayed `Terminating` until it returned (Kubernetes does not
  finalise them while the kubelet is unreachable); they cleared by themselves after 13:38.

### k3s (three servers, each control plane, etcd member and worker)

| Time | Observation | Source |
|---|---|---|
| 11:14 | `k3s-server-02` gone; two servers Ready | `up{job="etcd"}`, `kubectl get nodes` |
| 11:07 → 11:27 | `k3s-server-03` (6,144 MB, no swap): available memory 26 % → 15 %, then 12 to 14 % until 13:17 | `node_memory_MemAvailable_bytes` |
| ~13:17 → 13:35 | `k3s-server-03`: load average near 190, memory pressure (PSI some, 5 min) 56 %, I/O pressure 65 %; six kernel OOM lines within three hours, a global OOM kill of the log collector at 13:34:57 | `/proc/pressure`, `uptime`, kernel journal on the guest |
| 13:18:11 | k3s exits on `k3s-server-01`: "no leader at term 27", "leaderelection lost" | k3s journal |
| 13:33:17 | its restart fails once on the start timeout; started 13:35:39 | systemd lines |
| 13:35:07 | k3s exits on `k3s-server-03`: "leaderelection lost for k3s-etcd"; restarted by systemd | k3s journal |
| ~13:35 | The API address did not answer from the workstation ("no route to host"), then answered; NetBox answered HTTP 500 at times (its cache's Service name did not resolve) | `kubectl`, a read-only API probe |
| 13:36 | `pve-lab` (host of `k3s-server-03` and `pg-02`): I/O pressure full, 5 min, 14 % | `/proc/pressure/io` on the host |
| 13:42 | Three servers Ready | `kubectl get nodes` |

### Monitoring

- Fired as designed: `ProxmoxHostSilent`, `HostSilent`, `PostgresMemberMissing`, `EdgeNotRedundant`,
  `LanDnsNotRedundant`, `CiliumNodeUnreachable`, `CiliumAgentDown`, `PodNotReady`, `AutomationJobStale`.
- **Nothing fired for the k3s memory exhaustion, the OOM kills, the two k3s restarts, the etcd leader loss or the
  API address not answering.** `MemoryPressure` needs under 8 % available for 15 minutes; no rule exists for the
  others.
- The metrics themselves did not show the leader loss: `etcd_server_has_leader` and `up{job="apiserver"}` read 1 at
  every 30 s sample of the window. A rule on those series alone would not have fired.
- kube-state-metrics runs in the cluster and was rescheduled; the alerts built on it went quiet while it was away.

### NetBox synchronisation

- With the node offline, discovery listed its five guests without name, state or size, and the plan proposed to
  overwrite their NetBox records with those empty values. NetBox refused the first write (HTTP 400), so the
  15-minute synchronisation failed from the outage on and applied nothing else. A plan at 12:55 still showed NetBox
  holding the previous values: nothing was overwritten.
- A correction was written and its read-only plan run against the live state: one review line for the node, no
  write for its guests (TASK-117).

### Restore drill

- The restore drill started on a fresh disposable VM during the outage failed before restoring anything: its
  playbook asked the first inventory member (`pg-01`) who the primary is. Corrected the same day: every member that
  answers is asked (TASK-070). The drill has not yet succeeded on a fresh environment.

## Inferences

Conclusions that are plausible but not proven.

- The node stopped as on 2026-12-06: a stall below the kernel that leaves no trace and that the software watchdog
  cannot reset. No evidence names the component.
- `k3s-server-03` ran out of memory because it took over pods of `k3s-server-02` with no memory requests, no
  reserved memory for the system and no swap, so the kernel's OOM killer acted before the kubelet's eviction. The
  capacity assessment (TASK-115) is to confirm this with the requests and the kubelet configuration.
- The control plane lost its etcd leader because `k3s-server-03` stalled; with two members left, one stalled member
  is enough.
- The second PostgreSQL event (13:26 to 13:31) was caused by the same stall: `pg-02` shares `pve-lab`'s single NVMe
  disk with `k3s-server-03`, and its etcd logged slow requests while that guest was thrashing. The times coincide;
  the causal link is not demonstrated.
- What started the collapse at about 13:17, after two hours at 12 to 14 % available memory, is not known.

## What was and was not demonstrated

| Capability | Status |
|---|---|
| PostgreSQL failover on the loss of the primary's host | Demonstrated once, unplanned: promotion about 12 s after the last normal cycle of the standby; no client-side measurement of the interruption |
| Virtual address following the primary; standby keeps streaming | Demonstrated |
| WAL archiving continues from the new primary | Demonstrated (no failed push) |
| Patroni failsafe mode during a consensus-store outage | Held for 4 minutes, then a 9 s self-demotion: partly demonstrated |
| Restore of a backup into a fresh environment | **Not demonstrated** |
| Name resolution and edge on one member | Demonstrated |
| k3s keeps its workloads and control plane on two servers | Morning: worked for two hours, then failed. After the memory correction: held through the second outage (largest server lost), without reservation or eviction, no heavy job in the window |
| Alerting on control-plane and node memory failure | **Absent** during the first outage and at the start of the second; rules deployed at 15:57Z, delivery through the existing route tested with a synthetic series (TASK-116), not yet exercised by a real failure |
| Inventory safe against an unavailable provider | **Not safe** before the correction (saved by a validation error) |
| Automatic recovery of the frozen host | **Absent** (watchdog did not act) |

## Second outage the same day (from 15:18Z)

The host stopped answering again at 15:17:58Z (corosync on `pve-management`: host 2 left), six hours after the first
recovery and one hour after the memory correction. It was still down when this section was written (16:00Z). Nothing
was done to the host or its guests by the automation: storage work on it is the operator's.

**Observed** (lead's reads from the workstation, every 30 s from 15:20Z; hosts' logs; the tools' own output):

| Area | What happened |
|---|---|
| Proxmox cluster | quorate with 4 of 5; the five guests of the host unreachable (`ts-router-01`, `k3s-server-02`, `pg-01`, `dns-01`, `infra-edge-02`) |
| k3s | `k3s-server-02` (the largest server, 12 GiB) NotReady; its pods rescheduled at 15:24Z onto the other two; the API answered at every read; available memory went from 2.9 and 4.7 GiB to about 2.0 and 2.4 GiB and stayed there (1.7 GiB on `k3s-server-03` at 16:00Z); no pod Pending; 25 pods of the lost node stay Terminating (left alone) |
| Workloads with node-local volumes | Plane's RabbitMQ and MinIO were on the lost node: Plane's API answered HTTP 500 and a synchronisation to it ended with 132 failed operations |
| PostgreSQL | no failover needed: `pg-03` was already the leader (timeline 15), `pg-02` kept streaming |
| Applications | OpenProject, Forgejo, Authentik, the wiki, NetBox answered; an OpenProject administration run (85 changes) completed during the outage |
| NetBox synchronisation | with the interim filter on `main`: discovery marked the node offline, the plan was `0 to create, 0 to update, nothing deleted` with one review line naming the five guests not observed. The scheduled run had been paused by the lead from 15:20Z to 15:41Z, the time `main` took to get the filter |
| Alerting | the rules deployed before the outage fired: `ProxmoxHostSilent` at 15:25Z (7 minutes after the loss), `HostSilent` for three guests at 15:28Z, the edge and DNS redundancy warnings at 15:29Z, `CiliumAgentDown` at 15:31Z, `PostgresMemberMissing` at 15:33Z (vmalert's `ALERTS` series). The rules and inhibit rules of TASK-116 were deployed at 15:57Z, during the outage: the criticals stayed active and the five redundancy warnings were held by `ProxmoxHostSilent`, as designed. Alertmanager is not scraped, so its notification counter before its 15:57Z restart is not available: that the 15:25Z alerts reached the channel is not verified here |

**What this demonstrates, and what it does not.** k3s kept its control plane and its workloads on two servers for at
least 40 minutes after losing the largest one: the N-1 case the morning's outage failed, now passed once, with about
2 GiB available per surviving server and no scheduled heavy job in that window (Renovate's schedule was not
exercised). It does not demonstrate the kubelet reservation and eviction (not deployed), nor a second failure.
The control-plane and memory alerts of TASK-116 were not exercised by a failure: they arrived 39 minutes into the
outage and the cluster did not degrade further.

**Not established:** the cause (a third freeze of the kind of [TASK-106](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-106-pve-core-unexplained-freeze-of-2026-12-06-and-the-corosync-r.md),
or the storage work in progress on the host); whether the host's watchdog acted; the state of the five guests.

**Found at the alert deployment:** `K3sServiceRestarted` fired once for `k3s-server-01` without a restart: its
counter was 2 since boot and newly collected, and VictoriaMetrics' `increase()` counts the first sample of a series
as an increase from zero. The two host-counter rules now use `increase_prometheus` (samples inside the window only).

**Found two hours in (17:25Z): a merge stopped Homepage.** A change merged to `main` altered Homepage's pod template
(its configuration digest). Homepage is a Recreate Deployment: the controller stopped the running pod, then waited
for every old pod to be gone, and the old pod on the lost node stays Terminating until that node answers. Homepage
had no pod from about 17:25Z to 17:32Z. The Terminating pod was not force-deleted; automated sync was removed from
that one Argo CD application and the digest set back by hand, which let the previous replica set start a pod on
`k3s-server-03` (to undo when the node is back: apply `services/argocd/apps/homepage.yaml` again). Verified: the
sequence in the Deployment's events and status (`terminatingReplicas: 1`, replica set scaled to 0). It shows a
dependency the morning did not: with a node lost, any pod-template change of a Recreate Deployment or a StatefulSet
that had a pod on it stops that service until the node returns, and Argo CD applies such a change by itself. Until
three servers are Ready no change of that kind is merged ([TASK-115](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-115-k3s-capacity-for-the-loss-of-one-node-n-1-assessment-vm-memo.md)).

**Three hours in (18:25Z): Renovate paused, three pod-template pins held.** Read at 18:25Z: `k3s-server-03` at 81 %
of its memory (6,497 MiB used; `openproject-web` alone 2,298 MiB), `k3s-server-01` at 74 %, no memory pressure
condition, kubelet still without a memory eviction threshold (the reservation work waits for three servers). The
Renovate run of 17:17Z completed in 55 s on that server; the next one is due at 21:17Z. Because a Renovate run on
a tight server preceded the first stall, the CronJob is suspended in Git (`services/renovate/cronjob.yaml`, Argo CD
self-heals a manual patch) until the three servers are Ready. For the same reason the digest pins of three
Recreate Deployments (Homepage, NetBox's access proxy cache, the TrueNAS graphite exporter) and the
kube-state-metrics chart update are held back from the dependency housekeeping: Argo CD would roll them by
itself. Not verified: that a Renovate run would stall the server again; the pause is a precaution.

## Corrections since the outage

Remediation is kept apart from the findings above; each line names its task, where the evidence is.

| Finding | Correction | State on 2026-12-07 |
|---|---|---|
| Two servers could not carry the workload of three | `k3s-server-02` 8 → 12 GiB, `k3s-server-03` 6 → 8 GiB, one member at a time through the OpenTofu root; any two servers now hold at least 16 GiB against a need of about 15.3 GiB ([TASK-115](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-115-k3s-capacity-for-the-loss-of-one-node-n-1-assessment-vm-memo.md)) | applied and verified 14:12–14:19Z |
| The kubelet reserved nothing and could not evict for memory; no priorities; requests below use | priority classes merged; requests, the manifests step, kubelet arguments and the rolling run reviewed, held until the classes are deployed (TASK-115) | not deployed: waits for three healthy servers |
| No alert for the control-plane failure | rules, inhibit rules and a delivery test ([TASK-116](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-116-alerts-for-what-the-pve-core-outage-showed-oom-etcd-leader-c.md)) | deployed 15:57Z during the second outage; delivery test passed on Alertmanager's side; agents on the lost host's guests still to update |
| The NetBox synchronisation read an unreachable node as empty guests | interim filter in `scripts/netbox-sync.py`; the correction itself in `doku-netbox` 0.3.0, tagged and built, not published ([TASK-117](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-117-doku-netbox-observed-not-observed-confirmed-absent-homelab-i.md)) | the filter is on `main` and held through the second outage (plan: no write, one review line); the consumer change that removes it is reviewed and waits for the published package |
| The restore drill asked one member for the primary | every member that answers is asked; a review of the other tooling found one major and five minor member assumptions, corrected and reviewed in three rounds ([TASK-070](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-070-backup-and-recovery-integration-postgresql-plane-forgejo-pha.md)) | the drill passed from `main` at 15:08Z with `pg-03` as primary; the member-independence change is merged, its configuration run and first backup through the new target not done yet |
| The node froze without a trace, for the second time | none: a reset from outside the host is the operator's decision ([TASK-106](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-106-pve-core-unexplained-freeze-of-2026-12-06-and-the-corosync-r.md)) | open |

## Open questions

- The cause of the freeze and a reset from outside the host: TASK-106.
- The N-1 memory target and the changes that reach it: TASK-115.
- The alerts, including what still detects a failure when in-cluster sources are away: TASK-116.
- Observation states in the reconciliation, in the SDK: TASK-117.
- Whether `pg-02` and a k3s server should share one disk on the holding node, or their I/O be bounded: to be
  answered with TASK-115.
- The fresh-environment restore: TASK-070.
