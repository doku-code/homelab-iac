---
id: GUIDE-alerts
title: "Alerts: what fires, what to read first"
summary: What the alerts added after the 2026-12-07 outage mean and what to read first, the inhibitions, Kubernetes rules without kube-state-metrics, the safe delivery test.
type: guide
status: current
importance: 3
created: 2026-12-07
updated: 2026-12-07
tags: [guide, observability, alerting, kubernetes, etcd]
topics: [alerts, vmalert, alertmanager, inhibition, kube-state-metrics, etcd, memory]
related: [ADR-020, GUIDE-name-resolution-on-guests]
source_paths: [services/observability/alerts.yml, ansible/roles/observability/templates/alertmanager.yml.j2, services/observability/kube-state-metrics.yaml, services/observability/infrastructure.alloy, ansible/roles/alloy_agent]
---

# Alerts: what fires, what to read first

The rules are `services/observability/alerts.yml`, evaluated every minute by vmalert on `infra-observability-01`
(outside k3s, [ADR-020](../decisions/ADR-020-recovery-critical-services-run-on-their-own-guests-outside-k.md));
Alertmanager (`ansible/roles/observability/templates/alertmanager.yml.j2`) sends everything to one Discord channel,
one message per alert name and severity (`group_by`), a critical one again every hour. `tests/observability.py`
checks each rule's shape, that every series a rule reads is collected, and the inhibitions. This page covers the
rules added after the outage of 2026-12-07; the others are described with their service
([PostgreSQL backups](postgresql-backups.md), [Plane](plane.md), [wiki](wiki.md),
[TrueNAS](truenas-metrics-alerts-and-apps-as-files.md), [name resolution](name-resolution-on-guests.md)).

## The outage of 2026-12-07 and what was missing

pve-core was down 11:13-13:38 UTC (k3s-server-02, pg-01, dns-01, infra-edge-02, ts-router-01). The redundancy
alerts fired as designed. Nothing fired for what nearly took the cluster down: k3s-server-03 (6 GiB, no swap) at
13-15 % available memory from 11:27, thrashing from about 13:17 (load 190, PSI some 56 %) with kernel OOM kills;
etcd losing its leader, k3s exiting on k3s-server-01 at 13:18:11 and on k3s-server-03 at 13:35:07; the API address
not answering for a while. `MemoryPressure` wanted under 8 % for 15 minutes; kube-state-metrics was rescheduled and
the rules built on it were silent while it was away; `ProxmoxHostSilent` and `HostSilent` stopped an hour into the
outage (their one-hour look-back window emptied).

## The new alerts

| Alert | Severity | Means | Read first |
|---|---|---|---|
| `MemoryAvailableLow` | warning | under 15 % of memory available, averaged over 10 minutes, for 10 more | `top -o %MEM` on the host; on a k3s node `kubectl top pods -A --sort-by=memory` |
| `MemoryAvailableCritical` | critical | under 10 % for 5 minutes: without swap the page cache is all that is left | the same, then move or stop the largest workload |
| `MemoryStalling` | warning | tasks waited for memory over 10 % of the time (PSI some, 5 minutes) | `cat /proc/pressure/memory`; the memory alerts above |
| `MemoryThrashing` | critical | over 30 % (56 % on 2026-12-07): load climbs, services time out | as above; expect `HostOomKill` |
| `HostOomKill` | warning | the kernel's global OOM killer ran (any host, agent counter `node_vmstat_oom_kill`) | `journalctl -k -g 'Out of memory'` on the host: what was killed |
| `KubernetesApiDown` | critical | `https://192.168.0.45:6443` (kube-vip) gives no answer for 2 minutes, probed from the observability VM | `KubernetesApiServerNotAnswering`, `EtcdNoLeader`; `journalctl -u k3s` on the servers |
| `KubernetesApiServerNotAnswering` | warning | one server's port 6443 gives no answer for 3 minutes | `systemctl status k3s` and `journalctl -u k3s` on it |
| `K3sServiceRestarted` | warning | systemd restarted `k3s.service` (its `NRestarts` rose) in 15 minutes | `journalctl -u k3s -b`: the lines before "Main process exited" (no leader, OOM) |
| `K3sServiceNotActive` | warning | `k3s.service` not active for 3 minutes (starting, failed, stopped) | `systemctl status k3s`; a start that hits its timeout shows here |
| `KubernetesNodeNotReady` | warning | a node not Ready (False or Unknown) for 3 minutes | `kubectl describe node`; the host's own alerts |
| `KubernetesControlPlaneDegraded` | warning | fewer than 3 k3s servers Ready for 5 minutes: no further loss survives | which server, and why (`KubernetesNodeNotReady`) |
| `EtcdNoLeader` | critical | an etcd member has had no leader for 1 minute: no write succeeds, k3s exits when it lasts | `journalctl -u k3s -g leader` on the servers; the memory and fsync alerts |
| `EtcdLeaderChangesFrequent` | warning | 4 or more leader changes in 15 minutes | fsync latency, memory pressure, the network between servers |
| `EtcdMembersMissing` | warning | fewer than 3 members report metrics for 5 minutes | the server that is missing |
| `EtcdQuorumAtRisk` | critical | fewer than 2 report for 3 minutes | as above, at once |
| `EtcdWalFsyncSlow` | warning | WAL fsync p99 over 0.5 s for 10 minutes (etcd wants under 10 ms) | the host's disk and I/O pressure; a thrashing host |
| `EtcdWalFsyncVerySlow` | critical | over 1 s: leader elections follow | as above |
| `EtcdBackendCommitSlow` | warning | backend commit p99 over 0.25 s for 10 minutes | as above |
| `PodContainerRestarted` | warning | a container restarted in the last 15 minutes, with its last termination reason | `kubectl describe pod`; `kubectl logs --previous` |
| `PodTerminatingStuck` | warning | a pod deleted over 10 minutes ago is still there (5 minutes) | its node (down?) and its finalizers |
| `WorkloadReplicasUnavailable` | warning | a Deployment or StatefulSet short of replicas for 15 minutes | `kubectl get pods` of the workload; Pending pods and why |
| `KubernetesMemoryNotN1` | warning | the pods' memory would not fit on the nodes left after losing the largest one (30 minutes) | `kubectl describe nodes` (Allocated resources); lower requests or add memory |
| `KubernetesMetricsSourceMissing` | warning | an in-cluster source (`kube-state-metrics`, `etcd`, `cilium`, `kubelet`, `cadvisor`) gave nothing for 5 minutes | `kubectl -n monitoring get pods`; the table below says which alerts are blind meanwhile |
| `PostgreSQLTimelineChanged` | warning | doku-pg moved to a new timeline in the last 30 minutes (failover or switchover) | `make postgresql-status`; after an unplanned failover take a backup (below) |
| `AutomationJobUnobserved` | warning | `netbox-autosync` or `wiki-publication` reported no success in seven days, or never | `systemctl --user status netbox-autosync.timer` on the workstation; the Windmill schedule |

Changed: `MemoryPressure` (under 8 % for 15 minutes) is replaced by the two available-memory levels. `HostSilent`
and `ProxmoxHostSilent` look back seven days instead of one hour, so they fire for as long as the host is silent (up
to a week; a host retired on purpose alerts until silenced). `PodRestarting` is unchanged: more than 3 restarts in
30 minutes, a crash loop; a single restart is `PodContainerRestarted`. Pending pods stay with `PodNotReady` (15
minutes).

**Thresholds.** Memory: on 2026-12-07 k3s-server-03 sat at 13-15 % for almost two hours before thrashing; 15 %
averaged warns early enough to move a workload, 10 % is where, without swap, reclaiming the page cache becomes the
thrashing. PSI says the thrashing itself whatever the figure. etcd: the etcd project's mixin
(`etcd-io/etcd` `contrib/mixin/alerts/alerts.libsonnet`, read 2026-12-07): `etcdNoLeader` 1 minute critical,
`etcdHighNumberOfLeaderChanges` 4 in 15 minutes, `etcdHighFsyncDurations` 0.5 s warning and 1 s critical for 10
minutes, `etcdHighCommitDurations` 0.25 s, `etcdInsufficientMembers` under a quorum for 3 minutes critical.

**N-1 memory.** Demand is the memory requested by every Pending or Running pod
(`kube_pod_container_resource_requests` times `kube_pod_status_phase`), plus the working set
(`container_memory_working_set_bytes`) of each container that requests nothing; capacity is
`sum(kube_node_status_allocatable) - max(kube_node_status_allocatable)` (memory). It cannot see memory used outside
pods (k3s, etcd and the OS: k3s reserves none, so allocatable counts it as free), placement (the sum may fit while no
single node does), limits above requests, or pods that cannot move (local volumes, node affinity).

## One cause, one alert

Alerts of one name already go out as one Discord message. Alertmanager's `inhibit_rules` hold the consequences of a
cause that is already alerting; held alerts stay visible in Alertmanager and are sent if they outlast the cause:

- `ProxmoxHostSilent` holds, everywhere while it fires: `HostSilent`, `KubernetesNodeNotReady`,
  `KubernetesControlPlaneDegraded`, `KubernetesApiServerNotAnswering`, `EtcdMembersMissing`, `CiliumAgentDown`,
  `CiliumNodeUnreachable`, `PodNotReady`, `PodTerminatingStuck`, `WorkloadReplicasUnavailable`,
  `PostgresMemberMissing`, `LanDnsNotRedundant`, `EdgeNotRedundant`. No label says which guest runs on which host,
  so the hold is not limited to the silent host's guests: a second, unrelated guest failure meanwhile shows in
  Alertmanager but not in Discord until the host is back. Never held: `KubernetesApiDown`, `EtcdNoLeader`,
  `EtcdQuorumAtRisk`, `EdgeDown`, `LanDnsDown`, `PostgresNoPrimary`, `ServiceNotAnswering`, the memory, OOM and
  `k3s.service` alerts.
- The critical level holds the warning of the same thing: `MemoryAvailableCritical` holds `MemoryAvailableLow` and
  `MemoryThrashing` holds `MemoryStalling` (same `instance`), `EtcdWalFsyncVerySlow` holds `EtcdWalFsyncSlow` (same
  `node`), `EtcdQuorumAtRisk` holds `EtcdMembersMissing`, `EtcdNoLeader` holds `EtcdLeaderChangesFrequent`.
- `KubernetesApiDown` holds `KubernetesApiServerNotAnswering`; `KubernetesNodeNotReady` holds `CiliumAgentDown` of
  the same `node`; `PodRestarting` holds `PodContainerRestarted` of the same pod; `OpenProjectWorkerUnavailable`
  holds `WorkloadReplicasUnavailable` of the same Deployment.

## Kubernetes alerts with kube-state-metrics down

A rule on a series that is gone is silent, not firing. `KubernetesMetricsSourceMissing` names the source; meanwhile:

| Alert | Works without kube-state-metrics? |
|---|---|
| `KubernetesApiDown` | yes (probe from the observability VM) |
| `KubernetesApiServerNotAnswering` | yes (probe) |
| `K3sServiceRestarted` | yes (each server's agent) |
| `K3sServiceNotActive` | yes (agent) |
| `KubernetesNodeNotReady` | no |
| `KubernetesControlPlaneDegraded` | no |
| `EtcdNoLeader` | yes (etcd, scraped by the cluster's collector) |
| `EtcdLeaderChangesFrequent` | yes (etcd) |
| `EtcdMembersMissing` | yes (etcd) |
| `EtcdQuorumAtRisk` | yes (etcd) |
| `EtcdWalFsyncSlow` | yes (etcd) |
| `EtcdWalFsyncVerySlow` | yes (etcd) |
| `EtcdBackendCommitSlow` | yes (etcd) |
| `PodRestarting` | no |
| `PodContainerRestarted` | no |
| `PodNotReady` | no |
| `PodTerminatingStuck` | no |
| `WorkloadReplicasUnavailable` | no |
| `KubernetesMemoryNotN1` | no |
| `KubernetesMetricsSourceMissing` | yes: it is the alert for it |
| `PlaneObjectsMirrorFailed` | no |
| `PlaneObjectsMirrorStale` | no |
| `PlaneObjectsMirrorNeverSucceeded` | no |
| `PlaneObjectsMirrorUnobserved` | fires after an hour (its series is absent) |
| `PlaneObjectsVerifyFailed` | no |
| `PlaneObjectsVerifyStale` | no |
| `PlaneObjectsVerifyNeverSucceeded` | no |
| `PlaneObjectsVerifyUnobserved` | fires after an hour |
| `OpenProjectWorkerUnavailable` | no |
| `OpenProjectSeederFailed` | no |
| `VolumeAlmostFull` | yes (kubelet) |
| `CiliumAgentDown` | yes (Cilium) |
| `CiliumNodeUnreachable` | yes (Cilium) |
| `CiliumMapAlmostFull` | yes (Cilium) |
| `CiliumPolicyDrops` | yes (Cilium) |

The etcd, kubelet, cadvisor and Cilium series come through the cluster's own collector (Alloy in k3s): with it down,
every rule here except the probes and the agents' `k3s.service` rules is silent, and `KubernetesMetricsSourceMissing`
fires for each source.

## Other gaps read during the review

- **AutomationJobStale** (`time() - last success > 30 minutes`, last success over seven days) covers the jobs that
  push: `plane-broker`, `plane-reconcile`, `wiki-publication` (status and success) and `netbox-autosync` (success
  only, from the unit's `ExecStartPost`: a failed run pushes nothing and shows as stale after 30 minutes, two missed
  runs of the 15-minute timer). A job that never ran has no series, and one silent for seven days leaves the window:
  `AutomationJobUnobserved` names the jobs expected to report (the NetBox sync and the wiki publication) and fires in
  both cases. The Plane jobs are not in it while Plane is being replaced.
- **PostgreSQL backups and a failover.** The `PostgreSQLBackup*` and `PostgreSQLWAL*` rules take the newest value
  over the members, and only the primary reports archiving (a standby writes no archiver series), so a new archiving
  member or timeline makes none of them fire falsely; after a failover the new primary has no archiver series until
  its next metrics run (up to 10 minutes), during which the archive rules are silent. What none sees is the hole an
  unplanned failover leaves ([PostgreSQL backups](postgresql-backups.md), "An unplanned failover leaves a gap"):
  `PostgreSQLTimelineChanged` now says the timeline moved, so the backup that closes the hole is not forgotten
  (`make postgresql-backup-now POSTGRESQL_BACKUP_NOW_APPROVED=yes POSTGRESQL_BACKUP_TYPE=diff`). Not verified:
  whether `increase(pgbackrest_archive_failed_count[6h])` (`PostgreSQLWALArchiveRetrying`) counts the whole counter
  of a member that becomes primary again with an old non-zero `failed_count`; read it after the next switchover.

## Collection and deployment

- kube-state-metrics' allow-list (`services/observability/kube-state-metrics.yaml`) adds
  `kube_pod_container_resource_requests`, `kube_node_status_allocatable`,
  `kube_pod_container_status_last_terminated_reason` and `kube_pod_deletion_timestamp`. Argo CD syncs it from `main`
  (application `monitoring`): kube-state-metrics' pod is replaced once.
- The agent (`ansible/roles/alloy_agent`) adds the `vmstat` collector limited to `oom_kill` on every host, and on the
  k3s servers only (`k3s_cluster`) the `systemd` collector limited to `k3s.service` with its restart counter:
  `make observability-agents OBSERVABILITY_AGENTS_APPROVED=yes` (VMs; restarts Alloy on each) and
  `make observability-hosts` (Proxmox hosts). k3s itself is not touched: no server flag changes, no rolling restart.
- The observability VM's collector (`services/observability/infrastructure.alloy`, deployed with the agents on
  `infra-observability-01`) probes `https://192.168.0.45:6443/readyz` and each server's `:6443/readyz` every 15 s
  (module `k3s_api`, 200 or 401 is an answer).
- Rules and inhibitions: `make observability-configure OBSERVABILITY_CONFIGURE_APPROVED=yes` (restarts vmalert and
  Alertmanager; pending `for` timers start again).

## Safe delivery test

Proves that a new rule reaches Discord through the existing route, touching no workload: a synthetic
`node_vmstat_oom_kill` for an instance that does not exist, pushed to VictoriaMetrics' import API, fires
`HostOomKill`; deleting the series resolves it. Run on mgmt-control-01 (the VM's firewall admits it), after
`make observability-configure`; needs `curl` and `jq`.

```bash
VM=http://192.168.0.55
# 1. The rule is loaded.                                                       expected: 1
curl -sS "$VM:8880/api/v1/rules" | jq '[.data.groups[].rules[] | select(.name == "HostOomKill")] | length'
# 2. A counter at 0, then at 1 a minute later.                                 expected: 204, then 204
curl -sS -o /dev/null -w '%{http_code}\n' --data-binary 'node_vmstat_oom_kill{instance="alert-delivery-test",job="delivery-test"} 0' "$VM:8428/api/v1/import/prometheus"
sleep 60
curl -sS -o /dev/null -w '%{http_code}\n' --data-binary 'node_vmstat_oom_kill{instance="alert-delivery-test",job="delivery-test"} 1' "$VM:8428/api/v1/import/prometheus"
# 3. VictoriaMetrics sees the increase.                                        expected: 1
curl -sS "$VM:8428/api/v1/query" --data-urlencode 'query=increase(node_vmstat_oom_kill{instance="alert-delivery-test"}[10m])' | jq -r '.data.result[0].value[1]'
# 4. Within a minute vmalert fires it and Alertmanager holds it.               expected: firing, then: HostOomKill active
sleep 60
curl -sS "$VM:8880/api/v1/alerts" | jq -r '.data.alerts[] | select(.labels.instance == "alert-delivery-test") | .state'
curl -sS -G "$VM:9093/api/v2/alerts" --data-urlencode 'filter=instance="alert-delivery-test"' | jq -r '.[] | .labels.alertname + " " + .status.state'
# 5. Discord, within 30 s (group_wait): "[FIRING:1] HostOomKill warning" with "The kernel of alert-delivery-test killed 1 process(es) ..."
# 6. Removal: the synthetic series and the ALERTS series vmalert wrote for it.  expected: 204
curl -sS -o /dev/null -w '%{http_code}\n' "$VM:8428/api/v1/admin/tsdb/delete_series" --data-urlencode 'match[]={instance="alert-delivery-test"}'
# 7. Within about 6 minutes (next evaluation, then group_interval): "[RESOLVED] HostOomKill" in Discord, and  expected: 0
curl -sS -G "$VM:9093/api/v2/alerts" --data-urlencode 'filter=instance="alert-delivery-test"' --data-urlencode 'active=true' | jq length
```

If step 4 shows the alert but Discord stays silent, the route is broken (`docker compose logs alertmanager` on the
VM); if step 1 prints 0, the rules are not deployed.

## Not verified until read live

- `etcd_server_leader_changes_seen_total` is in the etcd allow-list but was reported absent:
  `count(etcd_server_leader_changes_seen_total)` should be 3; until it is, `EtcdLeaderChangesFrequent` cannot fire.
- Whether the API answers an anonymous `/readyz` with 401 or 200 (both count), and that the observability VM reaches
  port 6443 of each server.
- That the systemd collector reads D-Bus as the agent's user (`node_systemd_unit_state{name="k3s.service"}` on the
  three servers).
- Which hosts sit under 15 % available today
  (`avg_over_time(node_memory_MemAvailable_bytes[1h]) / node_memory_MemTotal_bytes < 0.15`): each would raise
  `MemoryAvailableLow` at deployment.
- `HostOomKill`, `K3sServiceRestarted` and `PodContainerRestarted` use `increase` on counters that may already stand
  above zero when their series first appears; VictoriaMetrics' `increase` ignores a first value it judges too large,
  which should keep them from firing once at deployment. Read it after deploying.
