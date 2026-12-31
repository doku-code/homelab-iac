---
title: 'Infrastructure capacity, workload placement and agent-compute-01: assessment of 2026-12-13'
description: Read-only inventory, 120 hours of utilization, three placement scenarios, the agent VM's sizing and a migration sequence for the doku-lab cluster; nothing was changed
published: true
tags:
- investigation
- current
- capacity
- proxmox
- placement
editor: markdown
date: '2026-12-31T00:00:00.000Z'
dateCreated: '2026-12-13T00:00:00.000Z'
---

# Infrastructure capacity, workload placement and agent-compute-01: assessment of 2026-12-13

> **ID:** INV-infrastructure-capacity-workload-placement-and-agent-compute · **Type:** investigation · **Status:** current · **Updated:** 2026-12-31 · **Source:** Homelab/homelab-iac · commit [a6d847971a04](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/a6d847971a0425c3948225fa88e5ddddeb6fc52d/docs/investigations/infrastructure-capacity-workload-placement-and-agent-compute.md) · `docs/investigations/infrastructure-capacity-workload-placement-and-agent-compute.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/investigations/infrastructure-capacity-workload-placement-and-agent-compute.md)

> **What was done: [section 16](#16-as-executed-on-2026-12-14-and-15-and-what-the-operator-decided) (2026-12-14 and
> 15)** records the operator's decisions and the moves carried out; it supersedes section 15's sequence and placement
> where they differ.
>
> **Plan: [section 15](#15-second-revision-pve-infra-stays-five-nodes) (2026-12-14, #587).** `pve-infra`
> stays in the cluster (five nodes, no QDevice) and ends as the rack display's host. Section 15 replaces the
> recommendation of sections 1 and 7, section 9's advice on `pve-infra`, the sequences of sections 11 and 14 and the
> decision lists of sections 13 and 14. [Section 14](#14-revision-scenario-c-without-pve-infra) (the four-node plan of
> 2026-12-13, after #584) is superseded and kept as a record. The measurements (sections 2 to 6, 8 and 10) are
> unchanged.

Assessment and recommendation only (work package #583). Every figure comes from read-only queries; nothing was
migrated, resized, provisioned, renamed or retired. The machine-readable exports are kept outside Git
([Evidence](#evidence)).

## 1. Executive summary

- **Planned in section 15, executed differently (section 16):** five nodes. `pve-compute` runs only the agent VM, CI and the merge gate;
  `pve-management` takes `k3s-server-01`, `pg-02`, `storage-01`, Phase and Vaultwarden once the desktop VM is
  retired; the media containers go to `pve-core`; `pve-infra` ends with the kiosk VM and one edge proxy, and serves
  as swing space on the way; `pve-lab` stays the buffer with no single instance. The tightest stage is the
  coexistence of the desktop VM (16 GiB, not reduced) and the agent VM (8 GiB): above the 3 GiB host reserve,
  `pve-core` keeps 0.5 GiB, `pve-management` 1.0 and `pve-infra` 1.9. The bullets below are the original assessment of 2026-12-13.
- **CPU is not scarce anywhere; memory is.** Over the 120 hours no host spent a single 5-minute period above 80 % CPU
  (p95 between 3 % and 23 %), and guest steal time is at most 0.1 %. No VM balloons, so every VM holds its whole
  allocation on its host: `pve-compute` has 26.9 of 30.0 GiB allocated and `pve-management` 26.5 of 31.0, while the
  guests on each node actually use 9 to 11 GiB.
- **`agent-compute-01` does not fit on `pve-compute` today** at any of the proposed sizes without moving something
  off first. The host has 32 threads and 32 GiB: for a compute node the memory is the limit, not the processor. Two
  DIMM slots are free.
- **`pve-compute` stopped hard once in the window** (unreachable on 2026-12-13 from 20:37 to 23:01 UTC, no shutdown
  in its journal; an earlier version of this document counted two, see the correction in section 14). The cause is
  not known. The stop took down
  the single-instance services that live there: Phase, Vaultwarden, the k3s storage VM, CI and the merge gate. The
  redundant sets held (PostgreSQL failed over in about two minutes, k3s kept quorum).
- **The evidence supports your direction with two corrections.** Moving permanent services off `pve-compute` and
  keeping compute there is right, and matters more for reliability than for capacity. But (1) `pve-infra` has
  16 GiB, not 8, is the only place the small always-on services fit without crowding another node, and gives the
  cluster its fifth vote: retiring it costs more than it returns, because the kiosk already runs as a VM on `pve-lab`;
  (2) renaming or reinstalling `pve-management` buys nothing: a role is a convention, the name is in 171 tracked
  files, and Proxmox has no in-place rename.
- **Recommended (scenario C):** `pve-compute` keeps only runners, the merge gate and the agent VM; Phase and
  Vaultwarden go to `pve-infra`; once the desktop VM is retired, `pve-management` takes `k3s-server-01`, `pg-02`
  and `storage-01`. Final headroom after a 3 GiB host reserve: 6.6 GiB on `pve-compute` with the agent VM at
  12 GiB, 3.5 GiB on `pve-management`, with no redundant set sharing a host.
- **Agent VM: 8 vCPU, 12 GiB, 96 GiB thin disk.** 8 GiB holds the orchestrator and four workers only while at most
  two run tests at once; 64 GiB holds the workspace only with a retention rule from day one.
- **Before any move:** find why `pve-compute` froze, and have a backup of each guest that moves. The cluster has no
  backup job, no HA and no replication today.
- **Urgent and unrelated to placement:** the workstation's disk grew 26 GiB in five days and stood at 83 %; at that
  rate it fills in about four days. Worker clones are the cause (28 GiB, 83 clones).

## 2. Method

| Item | Value |
|---|---|
| Window | 2026-12-08T23:00Z to 2026-12-13T23:00Z (120 h) |
| Guest and host metrics | VictoriaMetrics, node_exporter on the 5 hosts and 16 guests, 5-minute step |
| Hypervisor view | Proxmox RRD (`rrddata --timeframe week`, AVERAGE and MAX), 30-minute step; MAX is the highest 1-minute sample of each half hour |
| Inventory | `pvesh get`, `qm config`, `pct config`, `pvecm status`, `pvesm status`, `lscpu`, `dmidecode`, `lsblk`, `ethtool`, collected 2026-12-13 about 23:15Z |
| k3s | read-only `kubectl get` and `describe` |
| Desired state | the OpenTofu roots (examples and defaults only: no state file or private tfvars was read), `services/netbox/inventory.yaml`, the inventories and guides |

Limits of the data, stated once and repeated where they matter:

- **The window is disturbed.** Every series has a hole on 2026-12-10 from 18:15 to 22:20Z, after which every node and
  guest restarted; `pve-core` is missing for 18 hours (2026-12-10 23:15Z to 2026-12-11 17:30Z); four nodes restarted
  around 01:30Z on 2026-12-12; `pve-compute` is missing from 20:40Z on 2026-12-13. Coverage per node is 81 % to 97 %.
  Work was real in the window (303 commits, CI running in about 10 % of samples, up to four workers), so peaks are
  usable; averages are slightly low.
- **13 guests have no agent** (the two Tailscale routers, Vaultwarden, the two DNS servers, the two edge proxies, the
  five media containers, Home Assistant): only the hypervisor's view exists for them.
- **The four Windows VMs on `pve-compute` were off the whole window:** their real use is unmeasured.
- **Unavailable:** swap-in and swap-out rates, thin-pool usage as a metric (pool growth comes from storage RRD),
  per-guest thin usage of stopped guests, per-process history on the workstation, the peak number of worker sessions
  executing at once, the etcd member list (reading it needs a key the assessment did not touch; membership is
  inferred from node roles and metrics).

## 3. Physical infrastructure and capacity matrix

Cluster `doku-lab`: 5 nodes, 5 votes, quorum 3, one corosync link on the LAN shared with guest traffic, no QDevice.
No HA resource, no replication job, no backup job, no PBS storage registered. All guest storage is node-local
LVM-thin: every move is a disk copy. Intel (`pve-management`, `pve-core`, `pve-infra`) and AMD (`pve-compute`,
`pve-lab`) are mixed: a guest with CPU type `host` cannot live-migrate across vendors, and `pve-infra` has no AVX2,
so guests typed `x86-64-v3` (the k3s servers, the PostgreSQL members, `storage-01`) cannot run there.

| Node | Hardware | Cores | Threads | RAM usable GiB | vCPU running | vCPU per thread | RAM allocated GiB | RAM allocated % | CPU mean % | CPU p95 % | CPU max % (5 min) | Host memory mean GiB | Host memory p95 GiB | Guest-side used p95 GiB | Storage (pool: size, used) | Unallocated RAM after a 3 GiB host reserve | Constrained by | Role today |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| pve-management | Lenovo M90q Tiny, i5-10500T | 6 | 12 | 31.0 | 17 | 1.42 | 26.5 | 85 | 6.9 | 23.4 | 75.1 | 25.1 | 25.6 | 10.4 | local-lvm lvmthin 141 GiB 78.1% data 3.7% meta; mgmt-vms lvmthin 218 GiB 44.7% data 2.4% meta | 1.5 | memory (all held by guests), 1 GbE, thin pool 78 % | workstation VM, observability, Home Assistant |
| pve-core | Lenovo P350 Tiny, i7-11700 | 8 | 16 | 31.0 | 12 | 0.75 | 22.0 | 71 | 1.9 | 2.9 | 6.0 | 15.3 | 18.0 | 9.2 | local-lvm 168 GiB 0% (empty); core-vms lvmthin 907 GiB 7.7% data 1.0% meta | 6.0 | operational: holds a member of every set | one member of every redundant set, Authentik |
| pve-infra | Beelink Mini S, Celeron N5095A | 4 | 4 | 15.4 | 13 | 3.25 | 8.2 | 54 | 4.0 | 4.4 | 45.4 | 3.1 | 3.4 | 1.2 | local-lvm lvmthin 170 GiB 9.5% data 1.2% meta | 4.2 | CPU class (no AVX2), 1 GbE | media containers, one edge proxy |
| pve-compute | tower, Ryzen 9 9950X3D | 16 | 32 | 30.0 | 35 | 1.09 | 26.9 | 90 | 2.3 | 9.5 | 19.2 | 23.5 | 24.3 | 11.2 | local-lvm 144 GiB 0% (empty); lab-vms lvmthin 1843 GiB 31.1% data 2.3% meta | 0.1 | memory (32 GiB for 32 threads); one hard stop in the window (2026-12-13) | CI, merge gate, Phase, Vaultwarden, k3s storage, one k3s and one PostgreSQL member; four stopped Windows VMs |
| pve-lab | mini PC, Ryzen 7 6800H | 8 | 16 | 28.1 | 9 | 0.56 | 15.0 | 53 | 2.5 | 3.2 | 10.0 | 18.6 | 21.5 | 9.7 | local-lvm lvmthin 403 GiB 23.3% data 1.1% meta | 10.1 | memory if it must absorb a failed node; 2.5 GbE | buffer: third k3s and PostgreSQL member, second DNS, kiosk |

Reading the matrix:

- **vCPU per thread is overcommit, not contention.** `pve-infra` has 3.25 vCPU per thread and a CPU p95 of 4 %.
  1-minute peaks above 80 % occurred only on `pve-management` (82 %, 92 %) and `pve-infra` (87 %).
- **"RAM allocated" is what the hypervisor must be able to hand out**: VM memory is held in full (no ballooning),
  container limits are used only as needed. "Guest-side used" is `MemTotal - MemAvailable` summed over time-aligned
  samples: page cache is not counted as used.
- **Safely allocatable** is taken as usable RAM minus allocations minus 3 GiB for the host. By that rule
  `pve-compute` has 0.1 GiB and `pve-management` 1.5 GiB today; `pve-lab` has 10.1 GiB, which is its job as the buffer.
- Network: 10 GbE on `pve-core` and `pve-compute`, 2.5 GbE on `pve-lab`, 1 GbE on `pve-management` and `pve-infra`.
  Measured use is 1 to 3 Mbit/s on average with 5-minute peaks up to 273 Mbit/s: no link constrains anything but the
  duration of a disk copy.
- Storage: host write p95 at most 12 MB/s, latency p95 at most 2.2 ms. `pve-management`'s `local-lvm` is 78 % full
  because it still holds an unreferenced 120 GiB volume of VM 100 beside the VM's current disk; the snapshot
  `pre-ah-20261213` of VM 100 sits on a pool that is provisioned 1.1 times its size.

## 4. Workload inventory and utilization

Every VM and container, stopped ones included. CPU and the hypervisor's memory figure come from Proxmox RRD;
"guest used" from the guest's own node_exporter where it runs one.

| VMID | Name | Type | Node | Status | Class | vCPU | CPU mean cores | CPU p95 cores | CPU max cores (1 min) | RAM GiB | Guest used mean GiB | Guest used p95 GiB | Guest used max GiB | Hypervisor p95 GiB | Thin used GiB (est.) | Migration constraints |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 100 | mgmt-control-01 | VM | pve-management | running | Management | 12 | 0.55 | 2.09 | 9.23 | 16.0 | 4.28 | 6.51 | 8.89 | 16.14 | 95.8 | passthrough: pinned to its host; CPU type host: same vendor only; local disk: a move is a copy |
| 307 | ts-router-02 | LXC | pve-management | running | Networking | 1 | 0.00 | 0.00 | 0.06 | 0.5 | no agent | no agent | no agent | 0.04 | 1.0 | local disk: a move is a copy |
| 355 | infra-observability-01 | VM | pve-management | running | Observability | 2 | 0.19 | 0.24 | 1.14 | 6.0 | 1.74 | 1.96 | 2.01 | 3.96 | 7.4 | local disk: a move is a copy |
| 390 | home-assistant-01 | VM | pve-management | running | Application | 2 | 0.02 | 0.02 | 1.00 | 4.0 | no agent | no agent | no agent | 2.41 | 7.7 | local disk: a move is a copy |
| 306 | ts-router-01 | LXC | pve-core | running | Networking | 1 | 0.00 | 0.00 | 0.02 | 0.5 | no agent | no agent | no agent | 0.04 | 1.0 | local disk: a move is a copy |
| 311 | k3s-server-02 | VM | pve-core | running | Kubernetes control plane + worker | 4 | 0.19 | 0.24 | 1.69 | 12.0 | 2.93 | 5.56 | 5.83 | 9.01 | 36.9 | CPU type x86-64-v3: not pve-infra; local disk: a move is a copy |
| 354 | infra-identity-01 | VM | pve-core | running | Critical infrastructure | 2 | 0.06 | 0.07 | 1.00 | 4.0 | 1.53 | 1.69 | 1.75 | 3.57 | 19.6 | local disk: a move is a copy |
| 361 | pg-01 | VM | pve-core | running | Database | 2 | 0.04 | 0.04 | 0.30 | 4.0 | 0.79 | 0.96 | 1.58 | 3.64 | 7.1 | CPU type x86-64-v3: not pve-infra; local disk: a move is a copy |
| 370 | dns-01 | VM | pve-core | running | Networking | 1 | 0.01 | 0.01 | 0.21 | 1.0 | no agent | no agent | no agent | 1.03 | 3.8 | local disk: a move is a copy |
| 373 | infra-edge-02 | LXC | pve-core | running | Networking | 2 | 0.02 | 0.02 | 0.07 | 0.5 | no agent | no agent | no agent | 0.08 | 1.5 | local disk: a move is a copy |
| 372 | infra-edge-01 | LXC | pve-infra | running | Networking | 2 | 0.09 | 0.10 | 0.30 | 0.5 | no agent | no agent | no agent | 0.09 | 1.7 | local disk: a move is a copy |
| 381 | jellyfin | LXC | pve-infra | running | Application | 4 | 0.01 | 0.02 | 3.30 | 3.0 | no agent | no agent | no agent | 0.23 | 6.4 | needs the NAS mounts and a render device; local disk: a move is a copy |
| 382 | seerr | LXC | pve-infra | running | Application | 2 | 0.00 | 0.00 | 0.20 | 2.0 | no agent | no agent | no agent | 0.25 | 3.9 | local disk: a move is a copy |
| 383 | radarr | LXC | pve-infra | running | Application | 2 | 0.00 | 0.00 | 0.25 | 1.0 | no agent | no agent | no agent | 0.19 | 1.5 | needs the NAS mounts; local disk: a move is a copy |
| 384 | sonarr | LXC | pve-infra | running | Application | 2 | 0.00 | 0.00 | 0.25 | 1.0 | no agent | no agent | no agent | 0.28 | 1.4 | needs the NAS mounts; local disk: a move is a copy |
| 385 | prowlarr | LXC | pve-infra | running | Application | 1 | 0.00 | 0.00 | 0.15 | 0.8 | no agent | no agent | no agent | 0.13 | 1.3 | local disk: a move is a copy |
| 302 | deploy-runner-01 | VM | pve-compute | running | CI/CD execution | 6 | 0.02 | 0.02 | 0.11 | 1.5 | 0.35 | 0.38 | 0.46 | 0.86 | 3.6 | local disk: a move is a copy |
| 303 | ci-runner-01 | VM | pve-compute | running | CI/CD execution | 4 | 0.11 | 0.60 | 1.86 | 4.0 | 0.50 | 0.67 | 0.86 | 3.92 | 26.6 | local disk: a move is a copy |
| 305 | validation-01 | VM | pve-compute | running | CI/CD execution | 12 | 0.23 | 1.48 | 8.12 | 2.9 | 0.44 | 0.46 | 1.29 | 2.97 | 3.4 | local disk: a move is a copy |
| 308 | mgmt-secrets-01 | VM | pve-compute | running | Critical infrastructure | 2 | 0.03 | 0.03 | 0.20 | 4.0 | 1.01 | 1.08 | 1.09 | 2.15 | 4.0 | local disk: a move is a copy |
| 309 | mgmt-vault-01 | LXC | pve-compute | running | Critical infrastructure | 1 | 0.00 | 0.00 | 0.00 | 0.5 | no agent | no agent | no agent | 0.07 | 1.9 | local disk: a move is a copy |
| 310 | k3s-server-01 | VM | pve-compute | running | Kubernetes control plane + worker | 6 | 0.26 | 0.30 | 1.18 | 8.0 | 4.62 | 5.64 | 5.98 | 8.05 | 38.1 | CPU type x86-64-v3: not pve-infra; local disk: a move is a copy |
| 350 | storage-01 | VM | pve-compute | running | Persistent storage | 2 | 0.02 | 0.02 | 0.20 | 2.0 | 0.35 | 0.38 | 0.43 | 1.67 | 9.1 | CPU type x86-64-v3: not pve-infra; local disk: a move is a copy |
| 362 | pg-02 | VM | pve-compute | running | Database | 2 | 0.05 | 0.09 | 0.24 | 4.0 | 0.94 | 1.47 | 1.69 | 4.03 | 54.4 | CPU type x86-64-v3: not pve-infra; local disk: a move is a copy |
| 501 | w11-game | VM | pve-compute | stopped | General development / operator workstation | 16 | stopped | stopped | stopped | 16.0 | no agent | no agent | no agent | stopped | unavailable | CPU type host: same vendor only; local disk: a move is a copy |
| 502 | w11-dev | VM | pve-compute | stopped | General development | 16 | stopped | stopped | stopped | 8.0 | no agent | no agent | no agent | stopped | unavailable | CPU type host: same vendor only; local disk: a move is a copy |
| 700 | w10-d2services | VM | pve-compute | stopped | Experimental / operator's own | 6 | stopped | stopped | stopped | 6.0 | no agent | no agent | no agent | stopped | unavailable | local disk: a move is a copy |
| 701 | w10-d2farmers | VM | pve-compute | stopped | Experimental / operator's own | 14 | stopped | stopped | stopped | 24.0 | no agent | no agent | no agent | stopped | unavailable | local disk: a move is a copy |
| 312 | k3s-server-03 | VM | pve-lab | running | Kubernetes control plane + worker | 4 | 0.27 | 0.29 | 1.76 | 8.0 | 5.70 | 6.96 | 7.04 | 8.05 | 29.3 | CPU type x86-64-v3: not pve-infra; local disk: a move is a copy |
| 356 | infra-kiosk-01 | VM | pve-lab | running | Observability | 2 | 0.06 | 0.07 | 0.54 | 2.0 | 0.87 | 0.95 | 0.97 | 2.06 | 3.5 | passthrough: pinned to its host; local disk: a move is a copy |
| 363 | pg-03 | VM | pve-lab | running | Database | 2 | 0.07 | 0.10 | 0.40 | 4.0 | 1.16 | 1.49 | 1.60 | 3.99 | 55.3 | CPU type x86-64-v3: not pve-infra; local disk: a move is a copy |
| 371 | dns-02 | VM | pve-lab | running | Networking | 1 | 0.01 | 0.01 | 0.18 | 1.0 | no agent | no agent | no agent | 1.03 | 2.3 | local disk: a move is a copy |
| 901 | lab-disp-01 | VM | pve-lab | stopped | Experimental | 2 | 0.02 | 0.02 | 0.15 | 2.0 | 0.38 | 0.40 | 0.40 | 2.03 | unavailable | local disk: a move is a copy |

Time-aligned group peaks (busy cores, 30-minute hypervisor samples; p95 / max), never a sum of individual p95s:

| Group | Cores p95 / max |
|---|---|
| Everything now on `pve-management` | 2.4 / 6.6 |
| Everything now on `pve-core` | 0.4 / 0.5 |
| Everything now on `pve-infra` | 0.1 / 0.6 |
| Everything now on `pve-compute` | 2.5 / 4.2 |
| Everything now on `pve-lab` | 0.4 / 0.5 |
| CI runners + `validation-01` + the workstation VM | 4.3 / 6.6 |
| The three k3s servers | 0.8 / 0.9 |
| `pve-compute` without k3s, PostgreSQL, storage, Phase and Vaultwarden | 2.1 / 3.8 |

With 5-minute guest-side samples, CI, the merge gate and the workstation together peaked at 8.5 busy cores and
10.2 GiB of used memory, while the hypervisor held 23.4 GiB for them. That one number is the case for the whole
assessment: the compute workloads would fit in a third of what they are allocated, and the allocation is what
blocks the new VM.

## 5. Right-sizing candidates

Nothing was resized. Proposals use p95, the 1-minute maximum and how the workload behaves, not averages.

| Guest | Now | Observed | Proposal | Saves | Confidence | Risk, and what to observe first |
|---|---|---|---|---|---|---|
| `mgmt-secrets-01` (Phase) | 2 vCPU, 4 GiB | guest used max 1.09 GiB | 2 GiB | 2 GiB | medium | A Phase upgrade or migration may need more for minutes: resize when it moves, watch one upgrade |
| `infra-observability-01` | 2 vCPU, 6 GiB | guest used max 2.01 GiB | 4 GiB | 2 GiB | low to medium | Retention and cardinality are still growing (Hubble, the Suricata pipeline to come): observe two more weeks |
| `deploy-runner-01` | 6 vCPU, 1.5 GiB | 0.02 cores p95, max 0.11 | 2 vCPU | no memory | medium | Idle all week: it only costs vCPU count, not capacity |
| `k3s-server-03` | 4 vCPU, 8 GiB | guest used p95 89.7 %, max 90.8 % | none: rebalance first | none | high that it is tight | Under-allocated only because pods pile up there; the node preferences of #544 (labels not applied yet) are the fix, not more memory |
| `k3s-server-02` | 4 vCPU, 12 GiB | guest used max 5.8 GiB | none yet | none | low | It is the declared home of the heaviest workloads once #544 is active: measure after |
| `validation-01` | 12 vCPU, 3 GiB | 1-minute peaks of 8.1 cores | keep | none | high | The gate is CPU-bound for minutes: do not reduce |
| `mgmt-control-01` | 12 vCPU, 16 GiB | guest used max 8.9 GiB, 4 GiB swap filled | keep until replaced | none | high | Replaced by `agent-compute-01` |
| `ci-runner-01` | 4 vCPU, 4 GiB | root filesystem peaked at 87 % | disk, not memory | none | medium | Its job cache needs a bound or more disk |
| PostgreSQL members | 2 vCPU, 4 GiB each | guest used max 1.6 to 1.7 GiB | keep | none | high | Shared buffers and failover headroom: do not reduce |
| Media containers | limits 7.9 GiB in total | about 1.1 GiB used; Jellyfin peaks at 3.3 cores | keep | none | medium | Limits cost nothing while unused; a transcode is the peak |

Ballooning is deliberately not proposed: it would make `pve-compute` and `pve-management` look roomier without adding
memory, on the two hosts that already run closest to their limit.

## 6. Dependencies and failure domains

- **No redundant set shares a host.** The three k3s servers (control plane and etcd), the three PostgreSQL members
  with their coordination store, the DNS pair, the edge pair and the Tailscale pair each sit on distinct hosts.
- **k3s and PostgreSQL share the same three hosts** (`pve-compute`, `pve-core`, `pve-lab`): losing any two of them
  loses both quorums at once.
- **`pve-core` holds one member of every set**, the only Authentik and the current PostgreSQL primary.
- **`pve-compute` holds the single instances:** Phase, Vaultwarden and `storage-01`, beside all of CI.
- **k3s holds almost no persistent data.** Only NetBox uses the NFS volumes on `storage-01` (two claims, about
  82 MB); application data lives in PostgreSQL and in Garage on TrueNAS. There is no PodDisruptionBudget and one
  replica per workload.
- **Pinned guests:** VM 100 to `pve-management` (its integrated GPU), VM 356 (the kiosk) to `pve-lab` (GPU and USB
  mappings). The media containers need the NAS mounts and, for Jellyfin, a render device.

What each host's loss means today:

| Host lost | Down until it returns | Degraded but serving |
|---|---|---|
| `pve-management` | the workstation and every lead operation, Grafana and alerting, Home Assistant | Tailscale (one router left) |
| `pve-core` | Authentik (every sign-in) | k3s (2 of 3), PostgreSQL (failover), DNS, edge, Tailscale |
| `pve-infra` | the media services | edge (one proxy left) |
| `pve-compute` | Phase (every credentialed operation and OpenProject access for agents), Vaultwarden, NetBox's volumes, CI, the merge gate | k3s (2 of 3), PostgreSQL (failover) |
| `pve-lab` | the kiosk | k3s (2 of 3), PostgreSQL, DNS |

Observed on 2026-12-13, not modeled: with `pve-compute` gone, the secret store, the password manager, CI and the gate
were unavailable for 2 h 24 min, and the lead could neither run a credentialed operation nor read OpenProject.

Drift found, reported and not corrected:

- Guests without a live root: 501, 502, 700, 701 (the Windows VMs), 306 and 307 (the routers' example still has
  `vm_id = 0`), 901.
- Roots without a guest: `deb13-monitoring`, `pve-core-garage`, `pve-core-tfstate`, `pve-compute-forgejo-runner`
  and its migration root, `pve-core-windmill`, rows 503, 601 and 602 of `pve-lab-workstations`, `pve-lab-k3s`,
  and `ci-runner-pool` (unapplied, on purpose).
- Sizes that differ from the examples: 302 (1536 MiB against 8192), 303 (4096 against 6144), 305 (3000 against
  3500), 100 (12 vCPU and 16 GiB against 8 and 10 GiB).
- Documents that are out of date: the [cluster inventory](/docs/investigations/new-proxmox-cluster-inventory) (4 nodes, PVE 9.2,
  `pve-infra` with 8 GB, "only VM 100"; reality: 5 nodes, 9.3.1, 16 GB, 33 guests) and the
  [handoff](/docs/handoff) (VM 100's size, the hosts of `pg-02`, `pg-03` and Authentik).
- `docs/guides/kiosk-vm.md` says the provider moves a stopped VM between nodes; the modules do not set the
  provider's `migrate` option, so changing a guest's node in a root plans a replacement (refused for VMs by
  `prevent_destroy`, carried out for containers).
- `pve-management` runs kernel 7.0.14-30, the other nodes -33.

## 7. Placement scenarios

Today, for reference (running guests only; the Windows VMs would add 54 GiB on `pve-compute` if started):

| Node | Guests | vCPU / threads | VM memory GiB (held in full) | LXC limits GiB (used only as needed) | Allocated / usable GiB | Unallocated after a 3 GiB host reserve |
|---|---|---|---|---|---|---|
| pve-management | mgmt-control-01, ts-router-02, infra-observability-01, home-assistant-01 | 17 / 12 | 26.0 | 0.5 | 26.5 / 31.0 | 1.5 |
| pve-core | ts-router-01, k3s-server-02, infra-identity-01, pg-01, dns-01, infra-edge-02 | 12 / 16 | 21.0 | 1.0 | 22.0 / 31.0 | 6.0 |
| pve-infra | infra-edge-01, jellyfin, seerr, radarr, sonarr, prowlarr | 13 / 4 | 0.0 | 8.2 | 8.2 / 15.4 | 4.2 |
| pve-compute | deploy-runner-01, ci-runner-01, validation-01, mgmt-secrets-01, mgmt-vault-01, k3s-server-01, storage-01, pg-02 | 35 / 32 | 26.4 | 0.5 | 26.9 / 30.0 | 0.1 |
| pve-lab | k3s-server-03, infra-kiosk-01, pg-03, dns-02 | 9 / 16 | 15.0 | 0.0 | 15.0 / 28.1 | 10.1 |

::block-diagram
```mermaid
flowchart LR
  subgraph mgmt["pve-management · 6C/12T · 31 GiB · 1 GbE"]
    a1["mgmt-control-01 (desktop, GPU)"]; a2[infra-observability-01]; a3[home-assistant-01]; a4[ts-router-02]
  end
  subgraph core["pve-core · 8C/16T · 31 GiB · 10 GbE"]
    b1[k3s-server-02]; b2[pg-01]; b3[infra-identity-01]; b4[dns-01]; b5[infra-edge-02]; b6[ts-router-01]
  end
  subgraph infra["pve-infra · 4C/4T · 15 GiB · 1 GbE"]
    c1[infra-edge-01]; c2[media x5]
  end
  subgraph comp["pve-compute · 16C/32T · 30 GiB · 10 GbE"]
    d1[k3s-server-01]; d2[pg-02]; d3[storage-01]; d4[mgmt-secrets-01]; d5[mgmt-vault-01]; d6[ci-runner-01]; d7[deploy-runner-01]; d8[validation-01]
  end
  subgraph lab["pve-lab · 8C/16T · 28 GiB · 2.5 GbE"]
    e1[k3s-server-03]; e2[pg-03]; e3[dns-02]; e4["infra-kiosk-01 (GPU)"]
  end
```
::

### Scenario A: minimal disruption

Roles unchanged. The fewest moves that let `agent-compute-01` start on `pve-compute`: `mgmt-secrets-01` and
`mgmt-vault-01` to `pve-infra`, `storage-01` to `pve-core`. This table is also the coexistence state of scenario C.

| Node | Guests | vCPU / threads | VM memory GiB (held in full) | LXC limits GiB (used only as needed) | Allocated / usable GiB | Unallocated after a 3 GiB host reserve |
|---|---|---|---|---|---|---|
| pve-management | mgmt-control-01, ts-router-02, infra-observability-01, home-assistant-01 | 17 / 12 | 26.0 | 0.5 | 26.5 / 31.0 | 1.5 |
| pve-core | ts-router-01, k3s-server-02, storage-01, infra-identity-01, pg-01, dns-01, infra-edge-02 | 14 / 16 | 23.0 | 1.0 | 24.0 / 31.0 | 4.0 |
| pve-infra | mgmt-secrets-01, mgmt-vault-01, infra-edge-01, jellyfin, seerr, radarr, sonarr, prowlarr | 16 / 4 | 4.0 | 8.8 | 12.8 / 15.4 | -0.3 |
| pve-compute | deploy-runner-01, ci-runner-01, validation-01, k3s-server-01, pg-02, agent-compute-01 (8 GiB) | 38 / 32 | 28.4 | 0.0 | 28.4 / 30.0 | -1.4 |
| pve-lab | k3s-server-03, infra-kiosk-01, pg-03, dns-02 | 9 / 16 | 15.0 | 0.0 | 15.0 / 28.1 | 10.1 |

- **Result:** the agent VM fits at 8 GiB only, and `pve-compute` is left 1.4 GiB short of the 3 GiB host reserve.
  12 GiB does not fit. `pve-infra` shows -0.3 GiB by container limits; its containers use about 1.2 GiB, and Phase
  at 2 GiB (section 5) makes it 1.7 GiB.
- **Migrations:** three, each a stop, a disk copy (4 GiB, 2 GiB and 9 GiB of thin data) and a start: minutes each.
  Phase and Vaultwarden are single instances: each is unavailable during its own move.
- **Availability:** better than today for Phase and Vaultwarden (off the host that froze); `storage-01`
  joins `pve-core`, which already holds a member of everything.
- **Scalability:** none. The compute node stays full, with `k3s-server-01` and `pg-02` still on it.
- **Verdict:** a way to start, not a place to stay. It becomes comfortable only with more memory in `pve-compute`.

### Scenario B: compute and infrastructure specialization, `pve-infra` retired

The direction as proposed: the desktop VM retired, `pve-infra` evacuated and removed, `pve-management` as the general
infrastructure node, the agent VM at 12 GiB.

| Node | Guests | vCPU / threads | VM memory GiB (held in full) | LXC limits GiB (used only as needed) | Allocated / usable GiB | Unallocated after a 3 GiB host reserve |
|---|---|---|---|---|---|---|
| pve-management | ts-router-02, k3s-server-01, infra-observability-01, pg-02, infra-edge-01, jellyfin, seerr, radarr, sonarr, prowlarr, home-assistant-01 | 26 / 12 | 22.0 | 8.8 | 30.8 / 31.0 | -2.7 |
| pve-core | ts-router-01, k3s-server-02, infra-identity-01, pg-01, dns-01, infra-edge-02 | 12 / 16 | 21.0 | 1.0 | 22.0 / 31.0 | 6.0 |
| pve-compute | deploy-runner-01, ci-runner-01, validation-01, mgmt-secrets-01, mgmt-vault-01, storage-01, agent-compute-01 (12 GiB) | 35 / 32 | 26.4 | 0.5 | 26.9 / 30.0 | 0.1 |
| pve-lab | k3s-server-03, infra-kiosk-01, pg-03, dns-02 | 9 / 16 | 15.0 | 0.0 | 15.0 / 28.1 | 10.1 |

- **`pve-management` cannot take everything.** With the media containers, the edge proxy, `k3s-server-01` and `pg-02`
  it reaches 30.8 of 31.0 GiB by allocation: 2.7 GiB short of the reserve, on a 6-core host with a 1 GbE link. It
  works only if the container limits are trusted to stay unused (they use about 1.2 GiB today) and the observability
  VM is reduced.
- **The single instances stay on `pve-compute`** (Phase, Vaultwarden, `storage-01`): there is no room for them on
  `pve-management`, and `pve-core` already holds a member of everything. `pve-compute` ends at 26.9 of 30.0 GiB again.
- **The cluster drops to 4 votes:** quorum stays 3, so it tolerates one failed node instead of two. A QDevice on a
  machine outside the cluster restores the margin; the retired Beelink could host it.
- **Jellyfin needs a render device** on its new host: `pve-management`'s integrated GPU is free once VM 100 is gone.
- **Migrations:** eleven guests, among them five containers that OpenTofu would destroy and recreate if their root's
  node were changed first (move by hand, then align the root).
- **What it buys:** a physical box for the rack display. The display is already driven by VM 356 on `pve-lab`.
- **Verdict:** feasible, but it spends the cluster's spare vote and 15 GiB of memory to free a machine whose
  intended job is already done elsewhere, and leaves the single instances on the least stable host.

### Scenario C: optimized alternative (recommended)

Keep five nodes. Sort workloads by what a host failure costs, not by a node's name: `pve-compute` runs what can be
restarted (CI, the gate, agents), the other four run what must stay up.

| Node | Guests | vCPU / threads | VM memory GiB (held in full) | LXC limits GiB (used only as needed) | Allocated / usable GiB | Unallocated after a 3 GiB host reserve |
|---|---|---|---|---|---|---|
| pve-management | ts-router-02, k3s-server-01, storage-01, infra-observability-01, pg-02, home-assistant-01 | 15 / 12 | 24.0 | 0.5 | 24.5 / 31.0 | 3.5 |
| pve-core | ts-router-01, k3s-server-02, infra-identity-01, pg-01, dns-01, infra-edge-02 | 12 / 16 | 21.0 | 1.0 | 22.0 / 31.0 | 6.0 |
| pve-infra | mgmt-secrets-01, mgmt-vault-01, infra-edge-01, jellyfin, seerr, radarr, sonarr, prowlarr | 16 / 4 | 4.0 | 8.8 | 12.8 / 15.4 | -0.3 |
| pve-compute | deploy-runner-01, ci-runner-01, validation-01, agent-compute-01 (12 GiB) | 30 / 32 | 20.4 | 0.0 | 20.4 / 30.0 | 6.6 |
| pve-lab | k3s-server-03, infra-kiosk-01, pg-03, dns-02 | 9 / 16 | 15.0 | 0.0 | 15.0 / 28.1 | 10.1 |

::block-diagram
```mermaid
flowchart LR
  subgraph mgmt["pve-management · permanent infrastructure"]
    a2[infra-observability-01]; a3[home-assistant-01]; a4[ts-router-02]; a5[k3s-server-01]; a6[pg-02]; a7[storage-01]
  end
  subgraph core["pve-core · unchanged"]
    b1[k3s-server-02]; b2[pg-01]; b3[infra-identity-01]; b4[dns-01]; b5[infra-edge-02]; b6[ts-router-01]
  end
  subgraph infra["pve-infra · small always-on services"]
    c1[infra-edge-01]; c2[media x5]; c3[mgmt-secrets-01]; c4[mgmt-vault-01]
  end
  subgraph comp["pve-compute · restartable compute"]
    d6[ci-runner-01]; d7[deploy-runner-01]; d8[validation-01]; d9["agent-compute-01 (12 GiB)"]
  end
  subgraph lab["pve-lab · buffer, unchanged"]
    e1[k3s-server-03]; e2[pg-03]; e3[dns-02]; e4["infra-kiosk-01 (GPU)"]
  end
```
::

- **Headroom after the 3 GiB reserve:** `pve-compute` 6.6 GiB with the agent VM at 12 GiB (2.6 GiB at 16 GiB),
  `pve-management` 3.5 GiB, `pve-core` 6.0, `pve-lab` 10.1. `pve-infra` shows -0.3 GiB by container limits and
  1.7 GiB with Phase at 2 GiB; its guests would use about 2.5 GiB of its 15.4.
- **CPU (estimate):** `pve-compute` carries 30 vCPU on 32 threads. Its restartable guests peaked together at
  3.8 cores, and the workstation, which the agent VM replaces, at 8.6:
  an upper bound of about 14 of 32 threads if both peaks coincided. `pve-management` receives guests whose aligned
  peak is under 1.5 cores.
- **Failure domains:** k3s and PostgreSQL sit on `pve-management`, `pve-core` and `pve-lab`: still three distinct
  hosts, none of them the one that froze. A stop of `pve-compute` then costs CI and the agents' sessions
  (resumable), nothing else.
- **Migrations:** five guests (`mgmt-secrets-01`, `mgmt-vault-01`, `storage-01`, `k3s-server-01`, `pg-02`), one at
  a time. `k3s-server-01` and `pg-02` go from AMD to Intel: stopped, copied, started; their CPU type `x86-64-v3`
  runs on the i5-10500T. Copying 38 GiB and 54 GiB over `pve-management`'s 1 GbE takes about 6 and 9 minutes at
  wire speed. `k3s-server-01` keeps its name and address (192.168.0.40, which the other servers use to join), so
  k3s is not rebuilt; `services/scheduling/placement.yaml` only changes that node's `host` field.
- **Temporary capacity:** the agent VM and the desktop VM must coexist, and `pve-management` has no room for
  `k3s-server-01` and `pg-02` until the desktop VM is gone. During that time the agent VM runs at 8 GiB on a host
  1.4 GiB short of the reserve (the scenario A table). This is the one step that is tight; more memory in
  `pve-compute` removes it.
- **Disadvantages:** `pve-management` ends at 24.5 of 31.0 GiB with a 1 GbE link and a 6-core processor (enough by
  every measurement, without room to grow); Phase and Vaultwarden land on the slowest machine (they use 0.03 cores);
  the orchestrator itself lives on the host whose stop is unexplained.
- **Scalability:** `pve-compute` has 1.3 TB of free thin storage and two free DIMM slots. With more memory it can
  also run the Windows VMs beside the agents, which no scenario allows today.

### Comparison

| | A: minimal | B: specialization, `pve-infra` retired | C: recommended |
|---|---|---|---|
| Guests moved | 3 | 11 | 5 |
| Agent VM memory that fits | 8 GiB, below the reserve | 12 GiB, at the limit | 12 GiB, 16 possible |
| `pve-compute` unallocated after reserve | -1.4 GiB | 0.1 GiB | 6.6 GiB |
| Single instances left on `pve-compute` | none (Phase, Vaultwarden moved) | Phase, Vaultwarden, `storage-01` | none |
| Cluster votes | 5 | 4 (QDevice advised) | 5 |
| Redundant sets sharing a host | none | none | none |
| Disruption | minutes for Phase and Vaultwarden | every media service, one edge proxy, a k3s and a PostgreSQL member, plus a cluster membership change | minutes for Phase and Vaultwarden; one k3s and one PostgreSQL member in turn |
| Node reinstall or rename | none | none needed (see section 9) | none |

## 8. Kubernetes placement

- All three nodes are servers (control plane and etcd). Moving `k3s-server-01` must keep one member per physical
  host: `pve-core` and `pve-lab` already hold one each, and `pve-infra` cannot run the VM (no AVX2, four cores). The
  only valid destination is `pve-management`, and only after VM 100 has freed its memory.
- Move the VM, do not rebuild the node: same disk, name, address and etcd identity. Stop it (the cluster serves on
  two members), copy, start, wait for Ready and for etcd to report three members before touching anything else.
- Nothing else in k3s depends on the host: no local data that matters (OpenProject's local-path volumes are scratch
  space recreated with the pod), NetBox's NFS volumes follow `storage-01` by address (192.168.0.50).
- The node preferences merged for #544 name slots by k3s node, not by host: the `compute` slot follows
  `k3s-server-01` to `pve-management`. Its labels are not applied yet and no descheduler runs, so today the
  applications sit on servers 02 and 03, where limits reach 142 % and 111 % of the node. Apply #544 before judging
  any k3s node's size.
- There are no PodDisruptionBudgets and one replica per workload: draining a node is an outage of what runs on it for
  its restart time. That is accepted policy today, and it bounds how gently a k3s VM can be moved.

## 9. Retiring `pve-infra`, renaming `pve-management`

**`pve-infra`.** Not recommended (section 7). If it is decided anyway, the order is: back up its six guests; move
`infra-edge-01` to any node except `pve-core` (its pair is there) and update the route and DNS answer together; move
the media containers to a node with the NAS mounts and a render device; remove the name from Git (104 files: the edge
route, the DNS answer, probes, the Homepage metrics, Make maps, tests); only then power it off, run
`pvecm delnode pve-infra` on a remaining node, and wipe the machine before it ever boots on the LAN again (a removed
node that returns with its old identity corrupts the cluster). Add a QDevice for the 4-node cluster. As a kiosk
driver the Beelink would be a plain Debian machine: the kiosk role's AMD-specific parts need an Intel variant, the VM
root and its device mappings on `pve-lab` go away, and two questions are open (which outputs the Beelink and the
display share; brightness control over DDC/CI).

**`pve-management`.** A reinstall is not needed to change what it hosts. Proxmox does not support renaming a
clustered node; the only path is evacuate, `delnode`, reinstall, rejoin, and the name is in 171 tracked files,
certificates, SSH trust, monitoring identities and NetBox. Recommendation: keep the name, record the new role in the
architecture documents and NetBox, and bring its kernel level with the other nodes at its next maintenance.

## 10. `agent-compute-01` sizing

Measured on the current workstation over the window (VM 100: 12 vCPU, 16 GiB, 120 GiB disk, desktop, GPU):

| | Mean | p95 | 1-minute p99 | Max |
|---|---|---|---|---|
| CPU, busy cores | 0.46 | 2.41 | 4.55 | 8.6 |
| Memory used, GiB | 4.3 | 6.5 | 7.8 | 8.9 (10.3 at 1 minute) |

- 103 worker sessions started in the window, in 32 clones. The 4 GiB swap filled; no OOM kill.
- **No per-process history exists.** The split below is one idle snapshot plus cgroup accounting, and is labeled as
  such: desktop session about 1.6 to 2.0 GiB (disappears on a server, with about 17 GiB of disk: snaps, flatpaks,
  desktop packages); a worker session about 0.5 to 0.8 GiB steady and 0.5 to 2 GiB more while a test runs (the
  workers' slice peaked at 3.3 GiB since 2026-12-12); a local gate step 1.0 to 1.9 GiB.
- Nothing in the orchestration needs the desktop, RDP or the GPU. Browser screenshots should work headless: to be
  confirmed on the new VM, not assumed.

Estimates built from those figures (8 vCPU in every column):

| Load (used GiB, estimate) | 8 GiB | 12 GiB | 16 GiB |
|---|---|---|---|
| Orchestrator, 4 workers steady, 1 interactive session: 5.7 | fits | fits | fits |
| Same with 2 workers running tests: 7.7 | tight, needs swap | fits | fits |
| All 4 workers running tests: 9.7 | does not fit | fits | fits |
| One heavy burst and a second interactive session: 10.7 | no | marginal | fits |

- **CPU: 8 vCPU.** The 1-minute p99 is 4.6 cores, the workers' slice is capped at 4, and the 8.6-core maximum was a
  gate run, which has its own quota and runs on `validation-01`.
- **Memory: 12 GiB** as the target; 8 GiB is acceptable only for the coexistence period, with 4 GiB of swap and the
  workers' `MemoryHigh` lowered to about 4 GiB; 16 GiB if a second interactive session or other projects' agents
  become routine.
- **Disk: 96 GiB thin** rather than 64. The workstation grew 5.3 GiB a day. What a server keeps is 35 to 40 GiB with
  a clone-retention rule and 52 to 60 GiB without one; 64 GiB fills in under two weeks without the rule. The pool it
  would sit on has 1.3 TB free, and a thin disk costs only what is written.
- **Beside the runners:** CI, the gate and the workstation peaked together at 8.5 cores and 10.2 GiB used. On 32
  threads that is no contention; memory is the only thing to watch.
- **State that exists only on the workstation** and must move or be recreated, by name only: the OpenTofu state,
  private tfvars and saved plans of `pve-management-control` and of the nine legacy roots; the checkout's `.local/`;
  `~/.claude`, `~/.codex`, `~/.ssh`, the Git credential store, the Phase CLI sign-in; the worker account's
  `.claude` (it holds the worker's OpenProject token); `/srv/agent-work`. The Claude, Phase and Forgejo sign-ins
  need the operator at the keyboard.

## 11. Proposed migration sequence (scenario C)

Every step that changes something needs its own approval; this is an order, not an authorization.

| # | Step | Prerequisite | Rollback | Disruption |
|---|---|---|---|---|
| 0 | Find why `pve-compute` stopped (kernel and firmware logs, memory test, power and thermals, BIOS memory profile) | physical access | n/a | a memory test needs the host down |
| 1 | Backups: finish the PBS key custody (#329, #337), register the storage, back up every guest that will move and restore one as a drill | the operator's age identity | n/a | none |
| 2 | Free the workstation's disk (worker clones, container images) and remove the snapshot of VM 100 | bundles of the clones exist | restore from the bundle | none |
| 3 | Apply #544 (node labels, the return job) and re-measure the k3s nodes for a week | Phase reachable | suspend the job | pods return to their node, two per half hour at most |
| 4 | Move `mgmt-vault-01`, then `mgmt-secrets-01` (resized to 2 GiB) to `pve-infra`; align their roots | step 1 | start the stopped original on `pve-compute` | minutes each; no credentialed operation while Phase moves |
| 5 | Move `storage-01` to `pve-core` for the coexistence period | step 1 | start the original | NetBox's volumes for minutes |
| 6 | Provision `agent-compute-01` on `pve-compute`: 8 vCPU, 8 GiB for now, 96 GiB thin, Ubuntu Server LTS, from a new OpenTofu root and the workstation playbook without its desktop parts; monitoring agent, backup job, NetBox, DNS | steps 4 and 5; a decision on the size | destroy the new VM | none |
| 7 | Remote development: SSH by key only, no password sign-in, reachable from the LAN and through Tailscale; Zed remote, Claude Code and Codex installed; the operator's sign-ins | step 6; the operator at the keyboard | n/a | none |
| 8 | Migrate the execution environment: repositories under `~/repos`, `.local/`, the OpenTofu states, session history, the worker and gate accounts, the user timers; idle workers, no gate running | a fresh encrypted backup of the workstation, as for the move of 2026-12-13 | keep working from VM 100, which is untouched | the orchestration pauses for the copy |
| 9 | Validate from the new VM: a merge through the gate, a worker dispatched, a credentialed plan, the scheduled cycle, a session resumed | step 8 | return to VM 100 | none |
| 10 | Run both for an agreed period, then stop VM 100, keep its disk until a backup of it has been restored once, then remove it | step 9 and the operator's word | start VM 100 | the desktop and RDP end |
| 11 | Move `pg-02` to `pve-management` (as a replica, never while another member is down), then `k3s-server-01`, then `storage-01` from `pve-core` | step 10; replication healthy; etcd with three members | start the stopped original | one PostgreSQL member, then one k3s server, minutes each |
| 12 | Raise `agent-compute-01` to 12 GiB | step 11 | lower it | a restart of the agent VM |
| 13 | Final validation: failure-domain table re-derived from the live cluster, a week of utilization, documents and NetBox corrected (the drift of section 6), roots aligned | all | n/a | none |

Steps impossible without more capacity or a window: step 6 at 12 GiB or more before step 11 (no room); step 11
before step 10 (no room on `pve-management`); any step that moves Phase while a credentialed operation runs.
`pve-infra`'s retirement is not in the sequence because it is not recommended.

## 12. Risks and blockers

- **`pve-compute`'s stop is unexplained.** Until it is, the plan removes what must stay up from that host but
  still puts the orchestrator on it. A second stop during a move leaves a guest half-copied (the original is intact).
- **No backup exists** of any guest. Step 1 is a real prerequisite, and it waits on the age identity (#337).
- **The coexistence period is tight** on `pve-compute` (8 GiB agent VM, 1.4 GiB under the reserve).
- **The workstation's disk** fills in days at the current rate; `pve-management`'s `local-lvm` is 78 % full and the
  VM's snapshot sits on an over-provisioned pool.
- **One corosync link** on the guest LAN, no QDevice: unchanged by scenario C, worse in B.
- **OpenTofu and node changes:** a root whose node is changed before the guest has moved plans a replacement.
- **The window is short and disturbed,** and the Windows VMs are unmeasured: sizes should be re-checked after a
  quiet week.
- **`k3s-server-03`** runs at 90 % of its memory until #544 is applied.

## 13. Decisions requiring operator approval

1. Scenario C as the target, or another.
2. `pve-infra`: keep it in the cluster (recommended) or retire it.
3. `pve-management`: keep the name and change only its role (recommended).
4. Memory for `pve-compute` (two free slots): a purchase, optional for C, required to run the Windows VMs beside
   the agents.
5. Whether the four Windows VMs must be able to run while agents and CI run, and which of them.
6. `agent-compute-01`: 8 vCPU, 12 GiB target (8 GiB during coexistence), 96 GiB thin disk.
7. The diagnosis of `pve-compute` (step 0): when the host can be taken down for a memory test.
8. Each move of steps 4, 5, 10 and 11, separately, when its prerequisites are met.
9. The right-sizing of `mgmt-secrets-01` to 2 GiB when it moves.

## 14. Revision: scenario C without `pve-infra`

> Superseded on 2026-12-14 by [section 15](#15-second-revision-pve-infra-stays-five-nodes) (`pve-infra` stays); kept
> as the record of the four-node plan.

The operator's decisions (2026-12-13, #584): `pve-infra` leaves the cluster and is wiped; `pve-management` keeps its
name and takes a k3s member, preferably `k3s-server-01`; `agent-compute-01` is 8 vCPU, 8 GiB at first, expandable to
12 or 16 GiB, with a 96 GiB thin disk; no memory is bought now; the Windows VMs are all kept, their concurrency
undecided; `pve-compute`'s stop is investigated from logs without disturbing the host.

**The four remaining hosts can carry everything**, at every stage, within the 3 GiB host reserve. It takes three
evidence-based reductions and one temporary one. Nothing below has been done.

### Final placement

| Host | Role | Guests |
|---|---|---|
| `pve-compute` | restartable compute | `agent-compute-01`, `ci-runner-01`, `deploy-runner-01`, `validation-01`; the Windows VMs when started |
| `pve-management` | permanent infrastructure | `k3s-server-01`, `pg-02`, `mgmt-secrets-01` (Phase), `mgmt-vault-01`, `infra-observability-01`, `home-assistant-01`, `ts-router-02` |
| `pve-core` | permanent infrastructure | `k3s-server-02`, `pg-01`, `infra-identity-01`, `dns-01`, `infra-edge-02`, `ts-router-01`, the five media containers |
| `pve-lab` | complementary infrastructure and laboratory | `k3s-server-03`, `pg-03`, `dns-02`, `infra-edge-01`, `storage-01`, `infra-kiosk-01` |

Why each guest goes where it does:

- **Media to `pve-core`:** Jellyfin transcodes on a render device today (`/dev/dri/renderD128` of the N95). `pve-core`
  has an Intel UHD 750 that nothing uses; `pve-lab`'s GPU belongs to the kiosk VM and `pve-management`'s to the
  desktop VM until it is retired. `pve-core` has the `media` NFS storage but not the three NAS mounts under
  `/mnt/media-nas` that the containers bind: those have to be added to the host first.
- **`infra-edge-01` to `pve-lab`:** its pair is on `pve-core`.
- **Phase and Vaultwarden to `pve-management`:** single instances that every credentialed operation needs, on a host
  that has not stopped unexpectedly, not on the laboratory node.
- **`storage-01` to `pve-lab`:** it serves 82 MB of NetBox volumes and nothing else; `pve-management` has no room to
  spare for it.
- **`k3s-server-01` and `pg-02` to `pve-management`:** the only host that keeps one member of each set per machine.

Reductions used (section 5 gives the evidence):

| Guest | From | To | Evidence | Confidence |
|---|---|---|---|---|
| `mgmt-secrets-01` | 4 GiB | 2 GiB | guest used max 1.09 GiB | medium |
| Jellyfin, Seerr, Prowlarr limits | 3, 2 and 0.75 GiB | 2, 1 and 0.5 GiB | the five containers use about 1.1 GiB together; limits are ceilings, not reservations | medium |
| `mgmt-control-01`, temporary | 16 GiB | 12 GiB until it is retired | guest used max 8.9 GiB at 5 minutes, 10.3 GiB at 1 minute; its 4 GiB swap stays | medium: a burst above 12 GiB would swap, not fail |

`infra-observability-01` (6 GiB, 2.0 GiB used) is left alone: reducing it to 4 GiB would add 2 GiB of margin on
`pve-management` if a later stage needs it.

### Memory at every stage

VM memory is held in full; container limits are counted in full although containers use only what they need.

**Stage 0: today**

| Node | Guests | VM memory GiB | LXC limits GiB | Allocated / usable GiB | Left after the 3 GiB host reserve |
|---|---|---|---|---|---|
| pve-management | mgmt-control-01, ts-router-02, infra-observability-01, home-assistant-01 | 26.0 | 0.5 | 26.5 / 31.0 | 1.5 |
| pve-core | ts-router-01, k3s-server-02, infra-identity-01, pg-01, dns-01, infra-edge-02 | 21.0 | 1.0 | 22.0 / 31.0 | 6.0 |
| pve-infra | infra-edge-01, media x5 | 0.0 | 8.2 | 8.2 / 15.4 | 4.2 |
| pve-compute | deploy-runner-01, ci-runner-01, validation-01, mgmt-secrets-01, mgmt-vault-01, k3s-server-01, storage-01, pg-02 | 26.4 | 0.5 | 26.9 / 30.0 | 0.1 |
| pve-lab | k3s-server-03, infra-kiosk-01, pg-03, dns-02 | 15.0 | 0.0 | 15.0 / 28.1 | 10.1 |

**Stage 1: `pve-infra` emptied; `storage-01` and Vaultwarden off `pve-compute`**

| Node | Guests | VM memory GiB | LXC limits GiB | Allocated / usable GiB | Left after the 3 GiB host reserve |
|---|---|---|---|---|---|
| pve-management | mgmt-control-01, ts-router-02, mgmt-vault-01, infra-observability-01, home-assistant-01 | 26.0 | 1.0 | 27.0 / 31.0 | 1.0 |
| pve-core | ts-router-01, k3s-server-02, infra-identity-01, pg-01, dns-01, infra-edge-02, media x5 | 21.0 | 6.5 | 27.5 / 31.0 | 0.5 |
| pve-infra | empty | 0.0 | 0.0 | 0.0 / 15.4 | 12.4 |
| pve-compute | deploy-runner-01, ci-runner-01, validation-01, mgmt-secrets-01, k3s-server-01, pg-02 | 24.4 | 0.0 | 24.4 / 30.0 | 2.6 |
| pve-lab | k3s-server-03, storage-01, infra-kiosk-01, pg-03, dns-02, infra-edge-01 | 17.0 | 0.5 | 17.5 / 28.1 | 7.6 |

**Stage 2: QDevice in place, `pve-infra` removed from the cluster**

| Node | Guests | VM memory GiB | LXC limits GiB | Allocated / usable GiB | Left after the 3 GiB host reserve |
|---|---|---|---|---|---|
| pve-management | mgmt-control-01, ts-router-02, mgmt-vault-01, infra-observability-01, home-assistant-01 | 26.0 | 1.0 | 27.0 / 31.0 | 1.0 |
| pve-core | ts-router-01, k3s-server-02, infra-identity-01, pg-01, dns-01, infra-edge-02, media x5 | 21.0 | 6.5 | 27.5 / 31.0 | 0.5 |
| pve-infra | removed from the cluster | | | | |
| pve-compute | deploy-runner-01, ci-runner-01, validation-01, mgmt-secrets-01, k3s-server-01, pg-02 | 24.4 | 0.0 | 24.4 / 30.0 | 2.6 |
| pve-lab | k3s-server-03, storage-01, infra-kiosk-01, pg-03, dns-02, infra-edge-01 | 17.0 | 0.5 | 17.5 / 28.1 | 7.6 |

**Stage 3: Phase at 2 GiB, the desktop VM at 12 GiB, `pg-02` on `pve-management`**

| Node | Guests | VM memory GiB | LXC limits GiB | Allocated / usable GiB | Left after the 3 GiB host reserve |
|---|---|---|---|---|---|
| pve-management | mgmt-control-01, ts-router-02, mgmt-vault-01, infra-observability-01, pg-02, home-assistant-01 | 26.0 | 1.0 | 27.0 / 31.0 | 1.0 |
| pve-core | ts-router-01, k3s-server-02, infra-identity-01, pg-01, dns-01, infra-edge-02, media x5 | 21.0 | 6.5 | 27.5 / 31.0 | 0.5 |
| pve-infra | removed from the cluster | | | | |
| pve-compute | deploy-runner-01, ci-runner-01, validation-01, mgmt-secrets-01, k3s-server-01 | 18.4 | 0.0 | 18.4 / 30.0 | 8.6 |
| pve-lab | k3s-server-03, storage-01, infra-kiosk-01, pg-03, dns-02, infra-edge-01 | 17.0 | 0.5 | 17.5 / 28.1 | 7.6 |

**Stage 4: `agent-compute-01` at 8 GiB beside the desktop VM (coexistence)**

| Node | Guests | VM memory GiB | LXC limits GiB | Allocated / usable GiB | Left after the 3 GiB host reserve |
|---|---|---|---|---|---|
| pve-management | mgmt-control-01, ts-router-02, mgmt-vault-01, infra-observability-01, pg-02, home-assistant-01 | 26.0 | 1.0 | 27.0 / 31.0 | 1.0 |
| pve-core | ts-router-01, k3s-server-02, infra-identity-01, pg-01, dns-01, infra-edge-02, media x5 | 21.0 | 6.5 | 27.5 / 31.0 | 0.5 |
| pve-infra | removed from the cluster | | | | |
| pve-compute | deploy-runner-01, ci-runner-01, validation-01, mgmt-secrets-01, k3s-server-01, agent-compute-01 (8 GiB) | 26.4 | 0.0 | 26.4 / 30.0 | 0.6 |
| pve-lab | k3s-server-03, storage-01, infra-kiosk-01, pg-03, dns-02, infra-edge-01 | 17.0 | 0.5 | 17.5 / 28.1 | 7.6 |

**Stage 5: desktop VM retired; `k3s-server-01` and Phase on `pve-management`**

| Node | Guests | VM memory GiB | LXC limits GiB | Allocated / usable GiB | Left after the 3 GiB host reserve |
|---|---|---|---|---|---|
| pve-management | ts-router-02, mgmt-secrets-01, mgmt-vault-01, k3s-server-01, infra-observability-01, pg-02, home-assistant-01 | 24.0 | 1.0 | 25.0 / 31.0 | 3.0 |
| pve-core | ts-router-01, k3s-server-02, infra-identity-01, pg-01, dns-01, infra-edge-02, media x5 | 21.0 | 6.5 | 27.5 / 31.0 | 0.5 |
| pve-infra | removed from the cluster | | | | |
| pve-compute | deploy-runner-01, ci-runner-01, validation-01, agent-compute-01 (8 GiB) | 16.4 | 0.0 | 16.4 / 30.0 | 10.6 |
| pve-lab | k3s-server-03, storage-01, infra-kiosk-01, pg-03, dns-02, infra-edge-01 | 17.0 | 0.5 | 17.5 / 28.1 | 7.6 |

**Stage 6 (final): `agent-compute-01` at 12 GiB**

| Node | Guests | VM memory GiB | LXC limits GiB | Allocated / usable GiB | Left after the 3 GiB host reserve |
|---|---|---|---|---|---|
| pve-management | ts-router-02, mgmt-secrets-01, mgmt-vault-01, k3s-server-01, infra-observability-01, pg-02, home-assistant-01 | 24.0 | 1.0 | 25.0 / 31.0 | 3.0 |
| pve-core | ts-router-01, k3s-server-02, infra-identity-01, pg-01, dns-01, infra-edge-02, media x5 | 21.0 | 6.5 | 27.5 / 31.0 | 0.5 |
| pve-infra | removed from the cluster | | | | |
| pve-compute | deploy-runner-01, ci-runner-01, validation-01, agent-compute-01 (12 GiB) | 20.4 | 0.0 | 20.4 / 30.0 | 6.6 |
| pve-lab | k3s-server-03, storage-01, infra-kiosk-01, pg-03, dns-02, infra-edge-01 | 17.0 | 0.5 | 17.5 / 28.1 | 7.6 |

Without the temporary reduction of the desktop VM and the early move of `pg-02`, stage 4 does not fit:
`pve-compute` would have 30.4 GiB allocated on 30.0 GiB. That is the exact deficit of the coexistence period,
3.4 GiB against the reserve, and stage 3 is what closes it.

With the agent VM at 16 GiB the final state leaves 2.6 GiB on `pve-compute` after the reserve:

| Node | Guests | VM memory GiB | LXC limits GiB | Allocated / usable GiB | Left after the 3 GiB host reserve |
|---|---|---|---|---|---|
| pve-management | ts-router-02, mgmt-secrets-01, mgmt-vault-01, k3s-server-01, infra-observability-01, pg-02, home-assistant-01 | 24.0 | 1.0 | 25.0 / 31.0 | 3.0 |
| pve-core | ts-router-01, k3s-server-02, infra-identity-01, pg-01, dns-01, infra-edge-02, media x5 | 21.0 | 6.5 | 27.5 / 31.0 | 0.5 |
| pve-infra | removed from the cluster | | | | |
| pve-compute | deploy-runner-01, ci-runner-01, validation-01, agent-compute-01 (16 GiB) | 24.4 | 0.0 | 24.4 / 30.0 | 2.6 |
| pve-lab | k3s-server-03, storage-01, infra-kiosk-01, pg-03, dns-02, infra-edge-01 | 17.0 | 0.5 | 17.5 / 28.1 | 7.6 |

Margins worth knowing: `pve-core` ends 0.5 GiB above the reserve counting container limits in full (its VMs hold
21.0 GiB and the media containers use about 1.1 GiB of their 5.5 GiB of limits); `pve-management` sits 1.0 GiB above
the reserve from stage 1 until the desktop VM is retired, then 3.0 GiB; `pve-compute` is 0.6 GiB above it during
coexistence; `pve-lab` keeps 7.6 GiB.

### Storage at every stage

| Pool | Size, used today | Arrives | Leaves | After |
|---|---|---|---|---|
| `pve-core` `core-vms` | 907 GiB, 8 % | media containers, about 15 GiB | | about 10 % |
| `pve-lab` `local-lvm` | 403 GiB, 23 % | `storage-01` 9 GiB, `infra-edge-01` 2 GiB | | about 26 % |
| `pve-management` `mgmt-vms` | 218 GiB, 45 % (the desktop VM's disk) | Vaultwarden 2 GiB, `pg-02` 54 GiB (stage 3) | | about 70 % during coexistence |
| | | `k3s-server-01` 38 GiB, Phase 4 GiB (stage 5) | the desktop VM's disk, about 96 GiB | about 45 % |
| `pve-management` `local-lvm` | 141 GiB, 78 % | | the unreferenced 120 GiB volume of VM 100, about 94 GiB used, once the operator agrees | about 12 % |
| `pve-compute` `lab-vms` | 1843 GiB, 31 % | `agent-compute-01`, 96 GiB thin (written as used) | `storage-01`, `pg-02`, `k3s-server-01`, Phase, Vaultwarden: about 108 GiB | about 30 % |

Thin sizes are estimates from `lvs`; the stopped Windows VMs account for about 430 GiB of `lab-vms` by difference.
No stage needs storage that does not exist. The tightest moment is `mgmt-vms` during coexistence.

### The Windows VMs on the final placement

All four are kept. They were off the whole window, so only their configured memory is known. With runners and the
merge gate (8.5 GiB) on `pve-compute` and a 3 GiB reserve, 27.0 GiB can be allocated:

| Also running | Left for Windows VMs | What fits |
|---|---|---|
| agent VM at 16 GiB | 2.5 GiB | none |
| agent VM at 12 GiB | 6.5 GiB | `w10-d2services` (6.0 GiB) alone |
| agent VM at 8 GiB | 10.5 GiB | `w11-dev` (8.0 GiB) or `w10-d2services` |
| agent VM stopped | 18.5 GiB | `w11-game` (16 GiB), or `w11-dev` with `w10-d2services` |
| agent VM and runners stopped | 27.0 GiB | `w10-d2farmers` (24 GiB), or `w11-game` with `w11-dev` |

All four together need 54 GiB: they do not fit on this host under any placement, before or after. If a Windows VM
must run while agents and CI run, the choices are the agent VM at 8 or 12 GiB with the smaller VMs, or more memory
(two DIMM slots are free). Nothing in this revision makes that worse than today, where none of them fits.

### Quorum with four nodes, and a QDevice

- Four nodes have four votes and a quorum of three: the cluster stays writable with one node down and stops
  accepting changes with two down. Guests keep running in that case; what stops is configuration, start, stop and
  migration. Today, with five votes, two nodes may be down.
- An even node count also allows a 2-2 split with neither side quorate.
- A QDevice adds one vote from a machine outside the cluster (`corosync-qnetd` there, `corosync-qdevice` on each
  node): five votes again, two nodes may be down while the QDevice answers, and a 2-2 split is decided.
- **Where it could run.** It must not be a guest of the cluster it arbitrates. Candidates here: the TrueNAS host
  (as a small VM or container; TrueNAS is already the one machine every recovery depends on), or the wiped Beelink
  itself as a plain Debian machine outside the cluster. The firewall is not a candidate. The daemon needs TCP 5403
  from the four nodes and root SSH from one node once, at setup.
- **Order:** Proxmox supports a QDevice on an even node count, so it is added in the same maintenance in which the
  fifth node is removed; the cluster is not left at four votes across a migration day.
- Given an unexplained freeze of one node (and an abrupt end of a boot on `pve-core`, below), running at four votes without a QDevice is the main
  availability cost of the target; with one, the target tolerates what today's cluster tolerates.

### Failure domains in the final placement

| Host lost | Down until it returns | Degraded but serving |
|---|---|---|
| `pve-compute` | CI, the merge gate, the agents' sessions (resumable) | nothing permanent |
| `pve-management` | Phase, Vaultwarden, Grafana and alerting, Home Assistant | k3s (2 of 3), PostgreSQL (failover), Tailscale |
| `pve-core` | Authentik, the media services | k3s (2 of 3), PostgreSQL (failover), DNS, edge, Tailscale |
| `pve-lab` | the kiosk, NetBox's volumes | k3s (2 of 3), PostgreSQL, DNS, edge |

No redundant set shares a host. k3s and PostgreSQL still share the same three hosts as each other, now
`pve-management`, `pve-core` and `pve-lab`. `pve-management` becomes the host whose loss blocks credentialed work,
as `pve-compute` is today; it has a 1 GbE link and the oldest processor, and by measurement needs neither more.

### Sequence

Each line that changes something is a separate approval. Backups come first for every guest that moves; the
cluster has no backup of any guest today.

| # | Step | Needs | Rollback | Disruption |
|---|---|---|---|---|
| 0 | Investigate `pve-compute`'s stop from logs (in progress, read-only); decide the disruptive checks separately | | | none |
| 1 | PBS: finish key custody (#329, #337), register the storages, back up every guest, restore one as a drill | the operator's age identity | | none |
| 2 | Apply #544 (node labels, the return job, a dry run) | | suspend the job | pods return two per half hour at most |
| 3 | `pve-core`: add the NAS mounts the media containers bind; check the render device | a host configuration change | remove the mounts | none |
| 4 | Move the media containers to `pve-core` with the reduced limits; `infra-edge-01` to `pve-lab` | steps 1 and 3; containers are moved by hand, then their roots aligned (changing the node in the root first would destroy and recreate them) | start the stopped original on `pve-infra` | each media service for minutes; edge on one proxy for minutes |
| 5 | Move `storage-01` to `pve-lab`, Vaultwarden to `pve-management` | step 1 | start the original | NetBox's volumes, then Vaultwarden, minutes each |
| 6 | QDevice on a machine outside the cluster; `pve-infra` powered off, `pvecm delnode pve-infra`, the QDevice added, the name removed from Git (104 files), the machine wiped before it ever boots on the LAN again | step 4; a decision on where the QDevice runs | none after `delnode`: rejoining means a reinstall | none for guests |
| 7 | Phase reduced to 2 GiB; the desktop VM reduced to 12 GiB; `pg-02` moved to `pve-management` as a replica | step 1; replication healthy; no member down | sizes back; start the original | a restart of Phase and of the workstation (the lead's session resumes); one PostgreSQL replica for about ten minutes |
| 8 | Provision `agent-compute-01` on `pve-compute`: 8 vCPU, 8 GiB, 96 GiB thin, Ubuntu Server LTS, from its own OpenTofu root and the workstation playbook without its desktop parts; monitoring agent, backup job, NetBox, DNS; SSH by key only | step 7 | destroy the new VM | none |
| 9 | Migrate the execution environment and validate it from the new VM (a merge through the gate, a worker dispatched, a credentialed plan, the scheduled cycle, a resumed session); the clone-retention step of #585 in place from the first day | step 8; the operator's sign-ins | keep working from the desktop VM | the orchestration pauses for the copy |
| 10 | Run both for an agreed period; stop the desktop VM; back it up and restore that backup once; remove it and the unreferenced volume | step 9 and the operator's word | start the desktop VM | the desktop and RDP end |
| 11 | Move `k3s-server-01` to `pve-management` (same disk, name, address and etcd identity), wait for three etcd members; then Phase | step 10 | start the original | one k3s server, then Phase, minutes each |
| 12 | Raise `agent-compute-01` to 12 GiB (or 16) | step 11 | lower it | a restart of the agent VM |
| 13 | Final validation: failure domains re-derived from the live cluster, a week of utilization, roots aligned, documents and NetBox corrected | | | none |

Steps 3 to 6 (emptying and removing `pve-infra`) do not depend on the agent VM and can run first, as written, or
after step 12. Temporary capacity: none beyond the reductions above; the desktop VM at 12 GiB is the one temporary
measure. Several projects on the agent VM later: each gets its own clones under the work area and its own worker
sessions; the size to revisit then is memory (12 to 16 GiB) and the retention of clones, not the design.

### `pve-compute`'s stop: what the logs show (correction)

Investigated read-only on 2026-12-13 (#586). **There was one hard stop, not two**: the `crash` line of `last -x`
belongs to the boot that ended on 12-13; the boot before it ended in a clean reboot into a new kernel. The restarts
of several nodes on 12-10 and 12-12 were ordinary shutdowns and reboots.

- The host hung with its power on: its switch port stayed up for the 2 h 24 min with no traffic, and the firmware's
  reset reason afterwards is "ACPI power state transition occurred" (no thermal trip, watchdog or power loss).
- Nothing was logged in the 41 hours before: no machine check, memory, NVMe, network or lockup message; the crash
  store is empty. Load was about 6 %, 61 °C.
- The memory runs at 6200 MT/s; the kit's standard speed is 5600 and its rated profiles are 6400 and 6000. It has no
  error correction. This is the leading hypothesis, not a finding. Others: idle-state instability of the processor
  family, the firmware version, the kernel (first boot on it).
- `pve-core` ended a boot abruptly on 12-11 22:09 local and its cluster link logs retransmissions continuously. Whether
  that was a fault or a deliberate power cycle is not established.

What to try is the operator's choice on #586 (memory at its standard speed, a memory test, or configuring the host
to reset itself and keep a trace). The placement above does not depend on the answer, but the agent VM, CI and the
gate should not be concentrated on this host while it can hang silently for hours.

### #544 and the revised placement

The node preferences name slots by k3s node, not by host: `core` is `k3s-server-02`, `compute` is `k3s-server-01`,
`buffer` is `k3s-server-03`. Moving `k3s-server-01` to `pve-management` changes only what
`services/scheduling/placement.yaml` records about that node's host; the label, the budgets and the return job are
unaffected. The slot's name `compute` will then describe a node that no longer lives on `pve-compute`: a rename to
do with that move, not before. The rollout of #544 is therefore compatible with this placement.

### Decisions still open

1. Where the QDevice runs (TrueNAS, or the wiped Beelink as a plain machine), or running without one.
2. The temporary reduction of the desktop VM to 12 GiB (a restart of the workstation).
3. Each move, when its prerequisites are met (steps 3 to 7, 10 and 11).
4. Which Windows VMs must be able to run beside agents and CI, when that is known.
5. Any disruptive diagnostic on `pve-compute`, after the log investigation reports.

## 15. Second revision: `pve-infra` stays, five nodes

> Its sequence is superseded by [section 16](#16-as-executed-on-2026-12-14-and-15-and-what-the-operator-decided)
> (what the operator decided and what was executed on 2026-12-14 and 15).

The operator's decision of 2026-12-14 (#587, his words): "we will keep pve-infra in the cluster, you can use it
finaly its fine, if you need it to move some workload around while we move k3s over pve-management its fine, just
keep in mind it will be used for the kiosk display at the end". The decisions of 2026-12-13 (#584) that section 14
recorded still stand: `pve-management` keeps its name and receives `k3s-server-01`; `agent-compute-01` runs on
`pve-compute` (Ubuntu Server LTS, 8 vCPU, 8 GiB at first, expandable to 12 or 16, 96 GiB thin disk, several
independent projects later); no memory is bought now; every Windows VM is kept; no critical service on `pve-lab`,
which is the buffer (experiments, parked guests, extra redundancy; `pg-03` and `k3s-server-03` there are accepted).

This section replaces section 14 as the current plan. Nothing in it has been done. The numbers come from the same
inventory (section 4) and exports as section 14, with the same arithmetic.

### What changed

- **No node leaves the cluster.** No `pvecm delnode`, no wipe, no removal of `pve-infra` from 104 files, no rejoin
  risk.
- **No QDevice.** Five nodes keep five votes and a quorum of three (floor(5/2) + 1):

  | Nodes down | Votes left | Quorate | Proxmox |
  |---|---|---|---|
  | 0 | 5 | yes | normal |
  | 1 | 4 | yes | normal |
  | 2 | 3 | yes, exactly at quorum | normal; one more loss stops configuration, start, stop and migration |
  | 3 | 2 | no | guests keep running, nothing can be changed |

  An odd count cannot split 2-2. Proxmox quorum is not service quorum: k3s (etcd) and PostgreSQL each have three
  members on `pve-management`, `pve-core` and `pve-lab`, and lose their quorum when two of those three hosts are
  down, whatever Proxmox says.
- **The desktop VM keeps its 16 GiB during coexistence.** Section 14 needed it at 12 GiB; with `pve-infra` as swing
  space the coexistence fits without it (stage 5 below).
- **`pve-infra` gets a final role: the rack display.** It ends the plan as the host of the kiosk VM.

### Final placement

| Host | Role | Guests |
|---|---|---|
| `pve-compute` | restartable compute | `agent-compute-01`, `ci-runner-01`, `deploy-runner-01`, `validation-01`; the Windows VMs when started |
| `pve-management` | permanent infrastructure | `k3s-server-01`, `pg-02`, `storage-01`, `mgmt-secrets-01` (Phase), `mgmt-vault-01`, `infra-observability-01`, `home-assistant-01`, `ts-router-02` |
| `pve-core` | permanent infrastructure | `k3s-server-02`, `pg-01`, `infra-identity-01`, `dns-01`, `infra-edge-02`, `ts-router-01`, the five media containers |
| `pve-infra` | rack display, one edge proxy | `infra-kiosk-01`, `infra-edge-01` |
| `pve-lab` | buffer | `k3s-server-03`, `pg-03`, `dns-02` |

Against section 14: `infra-edge-01` stays where it is (one of a pair, 0.1 cores at p95: no move, no change to its
route or DNS answer); `storage-01` goes to `pve-management` instead of `pve-lab`, because it is a single instance and
the buffer takes none; the kiosk leaves `pve-lab`, which ends with no single instance at all.

**Two assumptions of the lead, awaiting the operator's confirmation on #587:**

- **(a)** The kiosk VM `infra-kiosk-01` moves to `pve-infra` and the display is attached to the Beelink.
- **(b)** The five media containers still move to `pve-core` and Jellyfin transcodes there on the Intel UHD 750 that
  nothing uses, because the kiosk needs the Beelink's only graphics device. (The inventory reads the processor as a
  Celeron N5095A; the "N95" of #587 is the same machine.)

Why the two cannot share the adapter, from the repository:

- **The kiosk takes the whole adapter.** The root passes the adapter's function 0 and its audio function to the VM
  through the cluster mappings `kiosk-display` and `kiosk-display-audio`, with the video BIOS file
  `kiosk-680m-vbios.rom` ([`terraform/stacks/kiosk/main.tf`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/kiosk/main.tf), the `hostpci`
  block), plus the USB mappings `kiosk-touch` and `kiosk-hid`. Before each start a hook unbinds the functions from
  the host's drivers and Proxmox binds them to `vfio-pci`; the host loses its console
  ([`docs/architecture/kiosk-display.md`](/docs/architecture/kiosk-display), the hand-over hook;
  [`docs/guides/kiosk-vm.md`](/docs/guides/kiosk-vm), "Destination host requirements"). While the VM holds it, the
  host has no `/dev/dri` device of that adapter.
- **Jellyfin needs the host to keep it.** It uses the node's `/dev/dri/renderD128` through VA-API, bound to the
  host's `i915` driver and added to the container by `make media-mounts`
  ([`docs/guides/media-stack.md`](/docs/guides/media-stack), "Hardware transcoding";
  [`scripts/pve-media-mounts.sh`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/scripts/pve-media-mounts.sh), step 3, which even takes the device back from
  `vfio-pci` when the render node is missing; [`terraform/stacks/media/containers.tf`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/media/containers.tf)
  leaves the device to that script). On `pve-infra` the two would take the same PCI function (`0000:00:02.0`) from
  each other. A shared mode (the kiosk as a container on the host's DRM device, or a virtual GPU) is not designed or
  tested here and is not assumed.

What each assumption costs before it can be carried out:

- **(a)** The kiosk design is AMD-specific today: the ROM file name in the root, the hook's `amdgpu` unbind, the host
  play and `make kiosk-mappings` that name `pve-lab` only, the role's AMD parts (section 9). Each needs an Intel
  variant for the N5095A, the mappings need a `pve-infra` entry, and two physical questions are open: which output of
  the Beelink drives the display (the guide asks for a USB-C port with DisplayPort alternate mode, or the display's
  other input), and the adapter's IOMMU group and display audio on this chip (to be read on the host, read-only). The
  VM's CPU type `x86-64-v2-AES` runs on the N5095A (it has AES and SSE4.2). The N5095A's adapter was handed whole to a
  VM once before (the retired VM that `scripts/pve-media-mounts.sh` mentions), so passthrough on this host is not new.
- **(b)** `pve-core` needs what `pve-infra` has today: the NAS exports, which are granted to `pve-infra`'s address
  only (`docs/guides/media-stack.md`, "Storage"), a change on TrueNAS; the three NFS mounts under `/mnt/media-nas`,
  the test area `/srv/media-test`, the boot service `pve_media_boot`; and `make media-mounts` and the media root's
  `node` pointed at `pve-core` ([`terraform/stacks/media/variables.tf`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/media/variables.tf)
  says `pve-infra` "has the graphics adapter Jellyfin transcodes with"). The transcoding setup was verified on Jasper
  Lake: the codec list and the `enable_guc=2` setting must be checked again on the UHD 750, and if the setting is
  needed it takes effect only after a restart of `pve-core`, which holds a member of every redundant set.

**The alternative, if the operator prefers it:**

1. The media containers stay on `pve-infra` with their current limits; Jellyfin keeps the N5095A's adapter as today.
2. The kiosk stays on `pve-lab` with the Radeon 680M, as designed and built (#465, #466): no Intel variant.
3. `storage-01` goes to `pve-core` (4.0 GiB left there, and its 907 GiB pool holds the 300 GiB disk) instead of
   `pve-management`; `pve-infra` then is not the display host, against the operator's stated intent.

| Node | Guests | VM memory GiB | LXC limits GiB | Allocated / usable GiB | Left after the 3 GiB host reserve |
|---|---|---|---|---|---|
| pve-management | ts-router-02, mgmt-secrets-01, mgmt-vault-01, k3s-server-01, infra-observability-01, pg-02, home-assistant-01 | 24.0 | 1.0 | 25.0 / 31.0 | 3.0 |
| pve-core | ts-router-01, k3s-server-02, storage-01, infra-identity-01, pg-01, dns-01, infra-edge-02 | 23.0 | 1.0 | 24.0 / 31.0 | 4.0 |
| pve-infra | infra-edge-01, media x5 | 0.0 | 8.2 | 8.2 / 15.4 | 4.2 |
| pve-compute | deploy-runner-01, ci-runner-01, validation-01, agent-compute-01 (12 GiB) | 20.4 | 0.0 | 20.4 / 30.0 | 6.6 |
| pve-lab | k3s-server-03, infra-kiosk-01, pg-03, dns-02 | 15.0 | 0.0 | 15.0 / 28.1 | 10.1 |

The alternative's coexistence works with Home Assistant parked on `pve-infra` (0.2 GiB left there) and the
observability VM parked on `pve-lab`; every other host stays above the reserve:

| Node | Guests | VM memory GiB | LXC limits GiB | Allocated / usable GiB | Left after the 3 GiB host reserve |
|---|---|---|---|---|---|
| pve-management | mgmt-control-01, ts-router-02, mgmt-secrets-01, mgmt-vault-01, k3s-server-01 | 26.0 | 1.0 | 27.0 / 31.0 | 1.0 |
| pve-core | ts-router-01, k3s-server-02, storage-01, infra-identity-01, pg-01, dns-01, infra-edge-02 | 23.0 | 1.0 | 24.0 / 31.0 | 4.0 |
| pve-infra | infra-edge-01, home-assistant-01 (parked), media x5 | 4.0 | 8.2 | 12.2 / 15.4 | 0.2 |
| pve-compute | deploy-runner-01, ci-runner-01, validation-01, pg-02, agent-compute-01 (8 GiB) | 20.4 | 0.0 | 20.4 / 30.0 | 6.6 |
| pve-lab | k3s-server-03, infra-observability-01 (parked), infra-kiosk-01, pg-03, dns-02 | 21.0 | 0.0 | 21.0 / 28.1 | 4.1 |

### Memory at every stage

VM memory is held in full; container limits are counted in full although containers use only what they need; 3 GiB
per host are kept for Proxmox. `(parked)` marks a guest that is away from its final host and leaves again at a later
stage.

Right-sizings kept: `mgmt-secrets-01` (Phase) 4 to 2 GiB (guest used max 1.09 GiB; medium confidence); the limits of
Jellyfin, Seerr and Prowlarr 3, 2 and 0.75 to 2, 1 and 0.5 GiB (the five containers use about 1.1 GiB together;
medium). Dropped: the temporary reduction of the desktop VM to 12 GiB.

**Stage 0: today**

| Node | Guests | VM memory GiB | LXC limits GiB | Allocated / usable GiB | Left after the 3 GiB host reserve |
|---|---|---|---|---|---|
| pve-management | mgmt-control-01, ts-router-02, infra-observability-01, home-assistant-01 | 26.0 | 0.5 | 26.5 / 31.0 | 1.5 |
| pve-core | ts-router-01, k3s-server-02, infra-identity-01, pg-01, dns-01, infra-edge-02 | 21.0 | 1.0 | 22.0 / 31.0 | 6.0 |
| pve-infra | infra-edge-01, media x5 | 0.0 | 8.2 | 8.2 / 15.4 | 4.2 |
| pve-compute | deploy-runner-01, ci-runner-01, validation-01, mgmt-secrets-01, mgmt-vault-01, k3s-server-01, storage-01, pg-02 | 26.4 | 0.5 | 26.9 / 30.0 | 0.1 |
| pve-lab | k3s-server-03, infra-kiosk-01, pg-03, dns-02 | 15.0 | 0.0 | 15.0 / 28.1 | 10.1 |

**Stage 1: the media containers on `pve-core`, with the reduced limits**

| Node | Guests | VM memory GiB | LXC limits GiB | Allocated / usable GiB | Left after the 3 GiB host reserve |
|---|---|---|---|---|---|
| pve-management | mgmt-control-01, ts-router-02, infra-observability-01, home-assistant-01 | 26.0 | 0.5 | 26.5 / 31.0 | 1.5 |
| pve-core | ts-router-01, k3s-server-02, infra-identity-01, pg-01, dns-01, infra-edge-02, media x5 | 21.0 | 6.5 | 27.5 / 31.0 | 0.5 |
| pve-infra | infra-edge-01 | 0.0 | 0.5 | 0.5 / 15.4 | 11.9 |
| pve-compute | deploy-runner-01, ci-runner-01, validation-01, mgmt-secrets-01, mgmt-vault-01, k3s-server-01, storage-01, pg-02 | 26.4 | 0.5 | 26.9 / 30.0 | 0.1 |
| pve-lab | k3s-server-03, infra-kiosk-01, pg-03, dns-02 | 15.0 | 0.0 | 15.0 / 28.1 | 10.1 |

**Stage 2: `infra-observability-01` and `home-assistant-01` parked on `pve-infra`**

| Node | Guests | VM memory GiB | LXC limits GiB | Allocated / usable GiB | Left after the 3 GiB host reserve |
|---|---|---|---|---|---|
| pve-management | mgmt-control-01, ts-router-02 | 16.0 | 0.5 | 16.5 / 31.0 | 11.5 |
| pve-core | ts-router-01, k3s-server-02, infra-identity-01, pg-01, dns-01, infra-edge-02, media x5 | 21.0 | 6.5 | 27.5 / 31.0 | 0.5 |
| pve-infra | infra-observability-01 (parked), infra-edge-01, home-assistant-01 (parked) | 10.0 | 0.5 | 10.5 / 15.4 | 1.9 |
| pve-compute | deploy-runner-01, ci-runner-01, validation-01, mgmt-secrets-01, mgmt-vault-01, k3s-server-01, storage-01, pg-02 | 26.4 | 0.5 | 26.9 / 30.0 | 0.1 |
| pve-lab | k3s-server-03, infra-kiosk-01, pg-03, dns-02 | 15.0 | 0.0 | 15.0 / 28.1 | 10.1 |

**Stage 3: Phase (at 2 GiB) and Vaultwarden on `pve-management`**

| Node | Guests | VM memory GiB | LXC limits GiB | Allocated / usable GiB | Left after the 3 GiB host reserve |
|---|---|---|---|---|---|
| pve-management | mgmt-control-01, ts-router-02, mgmt-secrets-01, mgmt-vault-01 | 18.0 | 1.0 | 19.0 / 31.0 | 9.0 |
| pve-core | ts-router-01, k3s-server-02, infra-identity-01, pg-01, dns-01, infra-edge-02, media x5 | 21.0 | 6.5 | 27.5 / 31.0 | 0.5 |
| pve-infra | infra-observability-01 (parked), infra-edge-01, home-assistant-01 (parked) | 10.0 | 0.5 | 10.5 / 15.4 | 1.9 |
| pve-compute | deploy-runner-01, ci-runner-01, validation-01, k3s-server-01, storage-01, pg-02 | 22.4 | 0.0 | 22.4 / 30.0 | 4.6 |
| pve-lab | k3s-server-03, infra-kiosk-01, pg-03, dns-02 | 15.0 | 0.0 | 15.0 / 28.1 | 10.1 |

**Stage 4: `k3s-server-01` on `pve-management`**

| Node | Guests | VM memory GiB | LXC limits GiB | Allocated / usable GiB | Left after the 3 GiB host reserve |
|---|---|---|---|---|---|
| pve-management | mgmt-control-01, ts-router-02, mgmt-secrets-01, mgmt-vault-01, k3s-server-01 | 26.0 | 1.0 | 27.0 / 31.0 | 1.0 |
| pve-core | ts-router-01, k3s-server-02, infra-identity-01, pg-01, dns-01, infra-edge-02, media x5 | 21.0 | 6.5 | 27.5 / 31.0 | 0.5 |
| pve-infra | infra-observability-01 (parked), infra-edge-01, home-assistant-01 (parked) | 10.0 | 0.5 | 10.5 / 15.4 | 1.9 |
| pve-compute | deploy-runner-01, ci-runner-01, validation-01, storage-01, pg-02 | 14.4 | 0.0 | 14.4 / 30.0 | 12.6 |
| pve-lab | k3s-server-03, infra-kiosk-01, pg-03, dns-02 | 15.0 | 0.0 | 15.0 / 28.1 | 10.1 |

**Stage 5: `agent-compute-01` at 8 GiB beside the desktop VM (coexistence)**

| Node | Guests | VM memory GiB | LXC limits GiB | Allocated / usable GiB | Left after the 3 GiB host reserve |
|---|---|---|---|---|---|
| pve-management | mgmt-control-01, ts-router-02, mgmt-secrets-01, mgmt-vault-01, k3s-server-01 | 26.0 | 1.0 | 27.0 / 31.0 | 1.0 |
| pve-core | ts-router-01, k3s-server-02, infra-identity-01, pg-01, dns-01, infra-edge-02, media x5 | 21.0 | 6.5 | 27.5 / 31.0 | 0.5 |
| pve-infra | infra-observability-01 (parked), infra-edge-01, home-assistant-01 (parked) | 10.0 | 0.5 | 10.5 / 15.4 | 1.9 |
| pve-compute | deploy-runner-01, ci-runner-01, validation-01, storage-01, pg-02, agent-compute-01 (8 GiB) | 22.4 | 0.0 | 22.4 / 30.0 | 4.6 |
| pve-lab | k3s-server-03, infra-kiosk-01, pg-03, dns-02 | 15.0 | 0.0 | 15.0 / 28.1 | 10.1 |

**Stage 6: the desktop VM retired**

| Node | Guests | VM memory GiB | LXC limits GiB | Allocated / usable GiB | Left after the 3 GiB host reserve |
|---|---|---|---|---|---|
| pve-management | ts-router-02, mgmt-secrets-01, mgmt-vault-01, k3s-server-01 | 10.0 | 1.0 | 11.0 / 31.0 | 17.0 |
| pve-core | ts-router-01, k3s-server-02, infra-identity-01, pg-01, dns-01, infra-edge-02, media x5 | 21.0 | 6.5 | 27.5 / 31.0 | 0.5 |
| pve-infra | infra-observability-01 (parked), infra-edge-01, home-assistant-01 (parked) | 10.0 | 0.5 | 10.5 / 15.4 | 1.9 |
| pve-compute | deploy-runner-01, ci-runner-01, validation-01, storage-01, pg-02, agent-compute-01 (8 GiB) | 22.4 | 0.0 | 22.4 / 30.0 | 4.6 |
| pve-lab | k3s-server-03, infra-kiosk-01, pg-03, dns-02 | 15.0 | 0.0 | 15.0 / 28.1 | 10.1 |

**Stage 7: the parked guests back on `pve-management`; `pg-02` and `storage-01` there too**

| Node | Guests | VM memory GiB | LXC limits GiB | Allocated / usable GiB | Left after the 3 GiB host reserve |
|---|---|---|---|---|---|
| pve-management | ts-router-02, mgmt-secrets-01, mgmt-vault-01, k3s-server-01, storage-01, infra-observability-01, pg-02, home-assistant-01 | 26.0 | 1.0 | 27.0 / 31.0 | 1.0 |
| pve-core | ts-router-01, k3s-server-02, infra-identity-01, pg-01, dns-01, infra-edge-02, media x5 | 21.0 | 6.5 | 27.5 / 31.0 | 0.5 |
| pve-infra | infra-edge-01 | 0.0 | 0.5 | 0.5 / 15.4 | 11.9 |
| pve-compute | deploy-runner-01, ci-runner-01, validation-01, agent-compute-01 (8 GiB) | 16.4 | 0.0 | 16.4 / 30.0 | 10.6 |
| pve-lab | k3s-server-03, infra-kiosk-01, pg-03, dns-02 | 15.0 | 0.0 | 15.0 / 28.1 | 10.1 |

**Stage 8: `agent-compute-01` at 12 GiB**

| Node | Guests | VM memory GiB | LXC limits GiB | Allocated / usable GiB | Left after the 3 GiB host reserve |
|---|---|---|---|---|---|
| pve-management | ts-router-02, mgmt-secrets-01, mgmt-vault-01, k3s-server-01, storage-01, infra-observability-01, pg-02, home-assistant-01 | 26.0 | 1.0 | 27.0 / 31.0 | 1.0 |
| pve-core | ts-router-01, k3s-server-02, infra-identity-01, pg-01, dns-01, infra-edge-02, media x5 | 21.0 | 6.5 | 27.5 / 31.0 | 0.5 |
| pve-infra | infra-edge-01 | 0.0 | 0.5 | 0.5 / 15.4 | 11.9 |
| pve-compute | deploy-runner-01, ci-runner-01, validation-01, agent-compute-01 (12 GiB) | 20.4 | 0.0 | 20.4 / 30.0 | 6.6 |
| pve-lab | k3s-server-03, infra-kiosk-01, pg-03, dns-02 | 15.0 | 0.0 | 15.0 / 28.1 | 10.1 |

**Stage 9 (final): the kiosk VM on `pve-infra`**

| Node | Guests | VM memory GiB | LXC limits GiB | Allocated / usable GiB | Left after the 3 GiB host reserve |
|---|---|---|---|---|---|
| pve-management | ts-router-02, mgmt-secrets-01, mgmt-vault-01, k3s-server-01, storage-01, infra-observability-01, pg-02, home-assistant-01 | 26.0 | 1.0 | 27.0 / 31.0 | 1.0 |
| pve-core | ts-router-01, k3s-server-02, infra-identity-01, pg-01, dns-01, infra-edge-02, media x5 | 21.0 | 6.5 | 27.5 / 31.0 | 0.5 |
| pve-infra | infra-kiosk-01, infra-edge-01 | 2.0 | 0.5 | 2.5 / 15.4 | 9.9 |
| pve-compute | deploy-runner-01, ci-runner-01, validation-01, agent-compute-01 (12 GiB) | 20.4 | 0.0 | 20.4 / 30.0 | 6.6 |
| pve-lab | k3s-server-03, pg-03, dns-02 | 13.0 | 0.0 | 13.0 / 28.1 | 12.1 |

Parked guests, stage by stage:

| Guest | Final host | Parked on | From | Until | Why |
|---|---|---|---|---|---|
| `infra-observability-01` (6 GiB) | `pve-management` | `pve-infra` | stage 2 | stage 7 | frees room on `pve-management` for Phase, Vaultwarden and `k3s-server-01` while the desktop VM still holds 16 GiB |
| `home-assistant-01` (4 GiB) | `pve-management` | `pve-infra` | stage 2 | stage 7 | the same |
| `pg-02`, `storage-01` | `pve-management` | stay on `pve-compute` | today | stage 7 | not parked anywhere: they wait on their current host, so each moves once |

With the agent VM at 16 GiB the final state leaves 2.6 GiB on `pve-compute`:

| Node | Guests | VM memory GiB | LXC limits GiB | Allocated / usable GiB | Left after the 3 GiB host reserve |
|---|---|---|---|---|---|
| pve-management | ts-router-02, mgmt-secrets-01, mgmt-vault-01, k3s-server-01, storage-01, infra-observability-01, pg-02, home-assistant-01 | 26.0 | 1.0 | 27.0 / 31.0 | 1.0 |
| pve-core | ts-router-01, k3s-server-02, infra-identity-01, pg-01, dns-01, infra-edge-02, media x5 | 21.0 | 6.5 | 27.5 / 31.0 | 0.5 |
| pve-infra | infra-kiosk-01, infra-edge-01 | 2.0 | 0.5 | 2.5 / 15.4 | 9.9 |
| pve-compute | deploy-runner-01, ci-runner-01, validation-01, agent-compute-01 (16 GiB) | 24.4 | 0.0 | 24.4 / 30.0 | 2.6 |
| pve-lab | k3s-server-03, pg-03, dns-02 | 13.0 | 0.0 | 13.0 / 28.1 | 12.1 |

Margins: the tightest stage is **stage 5 (coexistence)**: `pve-management` 1.0 GiB above the reserve with the
desktop VM at 16 GiB, `pve-core` 0.5 (container limits in full; the media containers use about 1.1 of their 5.5 GiB),
`pve-infra` 1.9 with the two parked VMs, `pve-compute` 4.6. In the final state `pve-management` keeps 1.0 GiB (3.0
in section 14, which put `storage-01` on `pve-lab`). Two levers, neither assumed: Home Assistant stays on `pve-infra`
(`pve-management` 5.0, `pve-infra` 5.9), or the observability VM goes to 4 GiB (section 5, low to medium confidence;
`pve-management` 3.0).

The kiosk moves last (stage 9) because `pve-infra` has 1.9 GiB, not the 2 GiB it needs, while the two VMs are
parked there. If the kiosk is moved before the parking, only one of them can be parked.

**What must not be parked on `pve-infra`.** The N5095A has four cores without AVX2 or AVX, a single SATA SSD,
one DIMM, no ECC support, and a 1 GbE link.

- PostgreSQL members, k3s servers and `storage-01`: their CPU type is `x86-64-v3` and they do not start there at all
  (section 3). Changing the CPU type to make them start would be the wrong fix: a database or etcd member on four slow
  cores without error-correcting memory can write a silently corrupted page that replication then copies, and a k3s
  server under load would compete for four cores with everything else on the host.
- Anything critical or single: Phase, Vaultwarden, Authentik, a DNS server whose pair is already away. Their loss
  blocks every credentialed operation or sign-in; the host's one disk and its future role (it gives up its console
  to the kiosk) make it the wrong place for them.
- What fits: guests with CPU type `x86-64-v2-AES` or containers, with low CPU, whose loss is tolerable for the
  duration: the observability VM (0.24 cores at p95, 1.1 at the 1-minute max) and Home Assistant (0.02 at p95, no
  passthrough) are the two the plan uses.

### Storage, failure domains and the Windows VMs: what differs from section 14

Storage (thin data written, estimated from `lvs` as in section 14):

| Pool | Size, used today | Section 14 | This plan |
|---|---|---|---|
| `pve-infra` `local-lvm` | 170 GiB, 9.5 % (about 16 GiB) | emptied, node removed | media leaves (about 14.5 GiB), the two parked VMs arrive (7.4 and 7.7 GiB) and leave, the kiosk arrives (3.5 GiB): about 3 % at the end |
| `pve-lab` `local-lvm` | 403 GiB, 23 % | about 26 % (`storage-01`, `infra-edge-01` arrive) | about 22 % (the kiosk leaves, nothing arrives) |
| `pve-management` `mgmt-vms` | 218 GiB, 45 % (the desktop VM's disk) | about 70 % during coexistence (Vaultwarden, `pg-02`), about 45 % at the end | about 65 % during coexistence (Phase 4, Vaultwarden 1.9, `k3s-server-01` 38 GiB); about 50 % at the end (the desktop VM's 96 GiB out, `pg-02` 54 and `storage-01` 9 GiB in) |
| `pve-core` `core-vms`, `pve-compute` `lab-vms`, `pve-management` `local-lvm` | | | unchanged from section 14 (the parked VMs leave `local-lvm` and come back to it) |

One new concern: `storage-01` brings a 300 GiB thin disk (9 GiB written) to a 218 GiB pool. With `pg-02`,
`k3s-server-01`, Phase and Vaultwarden the pool is provisioned about 2.1 times its size at the end (462 GiB of
virtual disks). Thin provisioning makes that legal; it means `mgmt-vms` needs an alert on its data usage before NFS
data on `storage-01` grows. The alternative puts `storage-01` on `core-vms` (907 GiB) and avoids it.

Failure domains in the final placement (changes from section 14 in the rows of `pve-management`, `pve-lab` and the
new row of `pve-infra`):

| Host lost | Down until it returns | Degraded but serving |
|---|---|---|
| `pve-compute` | CI, the merge gate, the agents' sessions (resumable) | nothing permanent |
| `pve-management` | Phase, Vaultwarden, Grafana and alerting, Home Assistant, NetBox's volumes | k3s (2 of 3), PostgreSQL (failover), Tailscale |
| `pve-core` | Authentik, the media services | k3s (2 of 3), PostgreSQL (failover), DNS, edge, Tailscale |
| `pve-infra` | the rack display | edge (one proxy left) |
| `pve-lab` | nothing | k3s (2 of 3), PostgreSQL, DNS |

No redundant set shares a host; k3s and PostgreSQL still share `pve-management`, `pve-core` and `pve-lab`. During
stages 2 to 6, the loss of `pve-infra` also takes Grafana, alerting and Home Assistant (parked there); until stage 7
`pve-compute` still holds `pg-02` and `storage-01`, as today.

The Windows VMs: the final `pve-compute` holds the same guests as in section 14, so section 14's table stands
unchanged. During coexistence `pve-compute` has 4.6 GiB left (0.6 in section 14): no Windows VM fits then either
(the smallest needs 6.0 GiB). Between stages 4 and 5, before the agent VM exists, 12.6 GiB are left: `w11-dev`
(8.0 GiB) or `w10-d2services` (6.0) could run.

### Sequence

Every step that changes something needs its own approval, on its own decision work package; this is an order, not an
authorization. Backups come first for every guest that moves.

| # | Step | Stage | Prerequisite | Rollback | Disruption |
|---|---|---|---|---|---|
| 0 | `pve-compute`'s freeze: the operator's choice on #586 (memory at its standard speed, a memory test, a reset with a trace) | | the log investigation (done, read-only) | undo the setting | a host restart for any of them |
| 1 | PBS: key custody (#329, #337), storages registered, every guest that moves backed up, one restore as a drill | | the operator's age identity | | none |
| 2 | Re-measure the k3s nodes for a week with #544 on (the return job, merged on 2026-12-14) | | | suspend the return job | none |
| 3 | Prepare `pve-core` for the media containers: NAS exports for its address, the three mounts, the test area, the boot service; the render device and its driver setting checked on the UHD 750 | | a TrueNAS export change; a host configuration change; if `enable_guc=2` is needed, a restart of `pve-core` in a window | remove the mounts and the exports | none, or a restart of `pve-core` (one member of every set) |
| 4 | Move the five media containers to `pve-core` with the reduced limits, by hand, then align the media root's `node` (changing the root first destroys and recreates containers) | 1 | steps 1 and 3; assumption (b) confirmed | start the stopped originals on `pve-infra`, kept until validated | each media service for minutes |
| 5 | Park `infra-observability-01` and `home-assistant-01` on `pve-infra`; their roots keep `pve-management` and are not applied while the guests are parked | 2 | step 1 | move them back | Grafana and alerting, then Home Assistant, minutes each |
| 6 | Phase resized to 2 GiB and moved, then Vaultwarden, to `pve-management`; roots aligned | 3 | steps 1 and 5; no credentialed operation running | start the originals on `pve-compute`, size back | minutes each; no credentialed operation while Phase moves |
| 7 | Move `k3s-server-01` to `pve-management` (same disk, name, address 192.168.0.40 and etcd identity); wait for Ready and three etcd members; change `placement.yaml` and the k3s root with it (below) | 4 | steps 1, 2, 5 and 6; etcd with three healthy members; no other k3s server down | start the original on `pve-compute`, kept until validated | one k3s server for minutes; its applications run on `k3s-server-02` meanwhile |
| 8 | Provision `agent-compute-01` on `pve-compute`: 8 vCPU, 8 GiB, 96 GiB thin, Ubuntu Server LTS, own root, the workstation playbook without its desktop parts; monitoring, backup job, NetBox, DNS; SSH by key only | 5 | steps 6 and 7 | destroy the new VM | none |
| 9 | Migrate the execution environment and validate it from the new VM (a merge through the gate, a worker, a credentialed plan, the scheduled cycle, a resumed session); clone retention of #585 from the first day | 5 | step 8; the operator's sign-ins | keep working from the desktop VM, untouched at 16 GiB | the orchestration pauses for the copy |
| 10 | After the agreed coexistence period: stop the desktop VM, back it up, restore that backup once, remove it and the unreferenced volume | 6 | step 9; the operator's word | start the desktop VM | the desktop and RDP end |
| 11 | The parked VMs back to `pve-management`; then `pg-02` (as a replica, never while another member is down) and `storage-01` from `pve-compute`; roots aligned | 7 | step 10; replication healthy | start the originals | Grafana, Home Assistant, one PostgreSQL replica, NetBox's volumes, minutes each |
| 12 | Raise `agent-compute-01` to 12 GiB (or 16) | 8 | step 11 | lower it | a restart of the agent VM |
| 13 | The kiosk to `pve-infra`: Intel variants of the root, hook, host play and role; `pve-infra`'s mapping entries; the cable; then the guide's cold migration | 9 | steps 4 and 11; assumption (a) confirmed; the output and IOMMU questions answered | the VM back to `pve-lab` with `pve-lab`'s mapping entries, kept until validated | the rack display, for the move |
| 14 | Final validation: failure domains from the live cluster, a week of utilization, roots aligned, documents and NetBox corrected | | all | | none |

Steps 3 and 4 do not depend on the agent VM and can run as soon as step 1 is done. Step 13 depends only on steps 4
and 11 and on the Intel variant being built and reviewed.

**#544 when `k3s-server-01` moves.** The slots are named by k3s node, not by host, and the label
`doku-lab.net/slot=compute` stays on `k3s-server-01`: the node remains a main home (preferred by Windmill, NetBox,
monitoring and Renovate), never the buffer, with the same 3584 MiB budget, because its memory (8 GiB) and cores (6)
do not change. What must change in `services/scheduling/placement.yaml` in the same change as the move: that node's
`host`, from `pve-compute` to `pve-management`. `tests/node-placement.py` compares it with the k3s root's example, so
`terraform/stacks/k3s/terraform.tfvars.example` changes with it (`node`, and `disk_datastore` from `lab-vms` to
`mgmt-vms`), as do the private tfvars. The comments that describe `compute` as "the 6-core node" stay true. The slot's
name then describes a node that no longer lives on `pve-compute`; renaming it touches the label, every application's
affinity, the budgets and the descheduler policy, so it is a separate change, optional, never part of the move. Nothing
in the return job needs to change: while the node is stopped its pods run on `k3s-server-02` (score 10), and the job
brings them back when it is Ready.

### Decisions still open

1. Assumption (a): the kiosk on `pve-infra`, the display attached to the Beelink, and through which output.
2. Assumption (b): the media containers on `pve-core`, or the alternative (media stays, kiosk stays on `pve-lab`).
3. `storage-01`'s final host: `pve-management` (1.0 GiB left, a 300 GiB thin disk on a 218 GiB pool), `pve-lab`
   (section 14's choice, a single instance on the buffer), or `pve-core` under the alternative.
4. Margin on `pve-management`: Home Assistant stays on `pve-infra`, or the observability VM at 4 GiB, or neither.
5. Each move, when its prerequisites are met (steps 3 to 7, 10, 11 and 13).
6. Which Windows VMs must be able to run beside agents and CI, when that is known.
7. The check to try on `pve-compute` (#586).

## 16. As executed on 2026-12-14 and 15, and what the operator decided

The operator decided at the terminal, and the lead carried out, a placement that differs from section 15. The table
below is read live after the moves. The memory figures count VM memory in full and container limits in full. "Left"
is what remains after the 3 GiB host reserve.

**Decisions (operator):**
- The media containers stay on `pve-infra`.
- `infra-observability-01`, `home-assistant-01` and `ts-router-02` are placed on `pve-infra`. They are not parked.
- No k3s node goes on `pve-infra`.
- The runners, `storage-01` and `pg-02` stay on `pve-compute`. `pve-core`'s 1 TB NVMe is the candidate for
  `storage-01` later.
- The kiosk goes to `pve-infra` at the end (#587).
- Phase keeps 4 GiB: no reduction was made.
- Guests moved to `pve-management` land on its PM981a NVMe (`mgmt-vms`).
- `agent-compute-01`: on `pve-compute`, Ubuntu Server, 16 vCPU (overcommit accepted), 8 GiB to start and resized
  later if needed, 96 GiB thin disk.

**Moves (Proxmox migration):**
| Guest | From | To | How |
|---|---|---|---|
| CT 307 `ts-router-02` | `pve-management` | `pve-infra` | container migration |
| VM 355 `infra-observability-01`, VM 390 `home-assistant-01` | `pve-management` | `pve-infra` (`local-lvm`) | live |
| CT 309 `mgmt-vault-01` | `pve-compute` | `pve-management` (`mgmt-vms`) | container migration |
| VM 308 `mgmt-secrets-01` | `pve-compute` | `pve-management` (`mgmt-vms`) | switched off, two hops through `pve-infra`; off about 10 minutes |
| VM 310 `k3s-server-01` | `pve-compute` | `pve-management` (`mgmt-vms`) | switched off, two hops through `pve-infra`; off 36 minutes |

**Resulting placement:**

| Host | Guests | Assigned GiB / usable | Left after the reserve |
|---|---|---|---|
| `pve-management` | `mgmt-control-01`, `mgmt-secrets-01`, `mgmt-vault-01`, `k3s-server-01` | 28.5 / 31.0 | -0.5 |
| `pve-core` | `ts-router-01`, `k3s-server-02`, `infra-identity-01`, `pg-01`, `dns-01`, `infra-edge-02` | 22.0 / 31.0 | 6.0 |
| `pve-infra` | `infra-edge-01`, media x5, `ts-router-02`, `infra-observability-01`, `home-assistant-01` | 18.8 / 15.4 (11.1 really used) | -6.4 by assignment; 1.3 against real use |
| `pve-lab` | `k3s-server-03`, `infra-kiosk-01`, `pg-03`, `dns-02` | 15.0 / 28.1 | 10.1 |
| `pve-compute` | `deploy-runner-01`, `ci-runner-01`, `validation-01`, `storage-01`, `pg-02` | 14.4 / 30.0 (22.4 with `agent-compute-01` at 8 GiB) | 12.6 (4.6 with the agent VM) |

How to read the two negative rows:
- **`pve-infra` is over-assigned only on paper.** Its 8.75 GiB of container limits are ceilings, not reservations.
  Its two VMs hold 10 GiB in full, and the host's real use is 11.1 GiB.
- **`pve-management` is 0.5 GiB inside its reserve** while the desktop VM keeps 16 GiB. The deficit ends when the
  desktop VM is retired.

**Findings:**
- **`pve-management`'s I219 port is still faulty.** Copies into the host ran at about 4 MB/s from the 10 Gbit/s
  hosts and at about 44 MB/s from `pve-infra`. A sender-side rate cap of 12, 25 or 50 MB/s changed nothing. That is
  why 308 and 310 went switched off, in two hops through `pve-infra`. The operator intends a "real NIC like the
  others" for this host. Until then, application pods should not prefer `k3s-server-01` (#594). This changes what
  section 15 said about the `compute` slot under #544.
- **Live migration to lvmthin arrives fully allocated; offline migration keeps sparseness.** After the live moves of
  355 and 390, `pve-infra`'s pool stood at 73 %. A reboot and a trim of both brought it to 19 %: closed.
- **Trimming before a move pays.** Removing unused container images and a trim took `k3s-server-01` from 38 to
  20 GiB of real data before its move.
- **`k3s-server-01` was moved, not rebuilt.** A rebuild with `K3S_CLUSTER_REPLACE` would write `cluster-init` on an
  empty init node, which creates a second cluster instead of rejoining the existing one.

**Still open:**
1. A new network card for `pve-management`, then the return of application preference to `k3s-server-01` (#594).
2. `storage-01`'s later move (candidate: `pve-core`'s 1 TB NVMe), and `pg-02`'s place.
3. The kiosk's move to `pve-infra` (#587). The design is AMD-specific, and the open questions of section 15 apply.
   On `pve-infra` the kiosk and Jellyfin would contend for the N5095A's only graphics device, which section 15
   shows they cannot share. That conflict now has to be resolved before the move, because the media containers stay.
4. The desktop VM's retirement, after `agent-compute-01` has been provisioned and validated. It also ends
   `pve-management`'s deficit.
5. Windows VMs: with the agent VM at 8 GiB, `pve-compute` has 4.6 GiB left and none of them fits (the smallest needs
   6.0). Starting one means checking the table above first.

**Since then (pointers added 2026-12-24, #831; the record above is not rewritten).** This section was carried onto
main nine days after it was written. Where facts have moved, the current documents say so:
- `k3s-server-01` is still on `pve-management`, and the `compute` slot is still vacant while the port is faulty:
  [k3s node preferences](/docs/guides/k3s-node-preferences-and-the-return-to-the-preferred-node). The port's fault
  is tracked as an [issue](/docs/issues/bursts-of-full-size-frames-are-lost-on-the-way-into-the-inte).
- `agent-compute-01` has been the operator workstation since 2026-12-20 ([handoff](/docs/handoff),
  [guide](/docs/guides/agent-compute)). The desktop VM `mgmt-control-01` was stopped and kept, not retired
  ([platform](/docs/architecture/platform)).
- `storage-01` and `pg-02`: their current hosts are in the [handoff](/docs/handoff).
- The kiosk: [kiosk VM](/docs/guides/kiosk-vm).

## Evidence

- Exports, read on 2026-12-13 for the window 2026-12-08 23:00 to 2026-12-13 23:00 UTC (120 hours). They were in Git
  until #1220 and are now kept outside it, with the working reports below; the figures of this page are taken from them:
  - `nodes.json`: the cluster (five nodes, five votes, quorum three, one corosync link, no QDevice, no HA resource,
    replication or backup job) and each node's hardware, storage, network ports and Proxmox VE version: 9.3.1 on all
    five (`pveversion`).
  - `guests.json`: the 33 guests with their configuration (resources, disks, network, CPU type, start order).
  - `utilization-nodes.csv`, `utilization-guests.csv`: processor, memory, pressure, disk and network statistics per
    node and per guest (mean, median, 95th percentile, maximum), from the Proxmox RRD and node_exporter.
  - `utilization-aligned-sums.json`: the guests' load summed over time-aligned points, per node.
  - `dependencies.json`: each guest's dependencies and the external ones.
  - `agent-environment.json`: the agent workstation's measured use and process history, and the sizing estimates of
    section 10.
- The same series are in Grafana (the host and guest dashboards read the node_exporter metrics used here); no
  dashboard was created or changed for this assessment.
- The four working reports (inventory, utilization with its script, dependencies, agent environment) are kept
  outside Git with the review files of work package #583.
