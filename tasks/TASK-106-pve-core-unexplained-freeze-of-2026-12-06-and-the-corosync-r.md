---
id: TASK-106
title: "pve-core: unexplained freeze of 2026-12-06 and the corosync retransmissions since 2026-12-01"
summary: Find why pve-core froze with power on, decide on a watchdog, and explain about 27,000 corosync retransmit lines per day on that node only
type: task
status: in-progress
priority: high
milestone: M023
created: 2026-12-07
updated: 2026-12-08
tags: [proxmox, pve-core, reliability, corosync]
depends_on: [TASK-105]
related: [M023, GUIDE-proxmox-hosts]
related_decisions: []
related_implementations: []
related_tests: []
tests_justification: ""
verification_commands: []
evidence:
- '2026-12-07 the node froze again at 11:12:45Z (last journal line, corosync retransmission lists; no shutdown, panic or watchdog line) and stayed down until 13:38Z: the software watchdog and the panic settings did not reset it. Read after it came back: /sys/fs/pstore empty, no machine-check, EDAC or NVMe error line in either boot, both NVMe disks SMART PASSED with 0 media errors (the guests'' disk counts 9,607 error-log entries and 221 unsafe shutdowns, the system disk 626 and 60; not interpreted), kernel 7.0.14-30-pve, kernel.panic=10, hardlockup_panic=1, softlockup_panic=0. Who or what started it at 13:38Z is not known to the lead. Second unexplained stall in two days: the reset from outside the host (criterion 2) is what would have shortened it. What the platform did meanwhile is in the outage assessment (docs/investigations/pve-core-outage-of-2026-12-07-resilience-assessment.md); the alerts it lacked are TASK-116.'
- '2026-12-08 04:02:46Z (lead, read-only): pve-core left the cluster again, the fourth time (2026-12-06, 2026-12-07 11:12Z and 15:18Z, now). Verified: pve-management, pve-infra and pve-lab each logged ''host: 2 has no active links'' within one second of each other (04:02:46Z to 04:02:47Z) and a new membership without member 2 at 04:02:52Z; no ping, ''No route to host'' on ports 22 and 8006 at 04:11Z; quorum 4 of 5. Guests away: k3s-server-02, pg-01, dns-01, infra-edge-02, ts-router-01. Effects read at 04:12Z: k3s on servers 01 and 03 (2.3 and 1.4 GiB available, no memory pressure), every pod of server-02 rescheduled within about 5 minutes except Plane''s RabbitMQ (local volume), 8 pods Terminating on the lost node (left alone), PostgreSQL leader pg-03 with pg-02 streaming, every service name answered through infra-edge-01, ProxmoxHostSilent, KubernetesNodeNotReady and EtcdMembersMissing fired within 5 minutes (the alert path works this time). Nothing was touched on pve-core. A second, separate observation: between pve-core''s return (2026-12-07 20:58Z) and now, pve-management lost its corosync link for about 2 seconds 31 times, to every other host in turn (host 2: 12, host 4: 9, host 5: 6, host 3: 4), while pve-infra and pve-lab lost only their link to pve-management (4 and 7 times) and never to each other: the short link losses are on pve-management''s side, not pve-core''s. They are spread inside and outside the merge gate''s runs (5 in the 56 minutes without a gate from 00:52Z to 01:48Z), pve-management showed no memory, I/O or CPU pressure at 04:13Z, 293 MiB of swap in use, no interface errors. Not established: the cause of either; whether the two are related.'
- '2026-12-08 (read-only analysis by a debugging agent, report kept by the lead outside Git): five freezes in 14 days that no recorded maintenance explains (2026-11-27 15:38Z about 5 min; 12-06 20:12Z 2 h 51; 12-07 11:13Z 2 h 25; 12-07 15:17Z 5 h 40; 12-08 04:02Z 8 h 52). Verified in each: the journal and Loki end mid-stream with routine lines, the guests log until 2 to 4 s before the other four nodes report the link lost, the switch port stays up with no traffic for the whole freeze (it goes down in every planned power-off), filesystem recovery at the next boot, pstore empty, and since 2026-12-07 01:00Z neither the NMI watchdog, hardlockup_panic nor softdog fired in three freezes; load 0.1 to 1.7, memory, pressure, temperatures and disk flat until the stop; port 15 has zero errors in 14 days. So: a hang with power on, below what the kernel watchdogs see; not a power loss, not a clean shutdown, not a detected panic. NOT established: the cause. Suspected only (ranked): a platform freeze while idle (CPU idle states, PCIe ASPM L1 or NVMe power states; 1 freeze in about 9 days of uptime before the second NVMe was fitted on 2026-12-06, 4 in about 21.5 h of uptime since; against: the first freeze had one NVMe); the second NVMe or its slot; a power dip that hangs the CPU. The corosync retransmissions (7,000 to 33,000 lines a day since at least 2026-11-16, on both adapters, no rise before a freeze) are a separate matter. Proposed, each needing the operator: one kernel parameter at a time held 48 h (pcie_aspm=off, then intel_idle.max_cstate=1, then nvme_core.default_ps_max_latency_us=0), a BIOS check, a metered switched outlet; at the next freeze, before power-cycling: power LED, fan noise, NumLock on a USB keyboard, the console. Current boot up since 12:54:27Z.'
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
  workstream: Infrastructure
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

# pve-core: unexplained freeze of 2026-12-06 and the corosync retransmissions since 2026-12-01

## Goal

`pve-core` stays reachable, or restarts by itself when it does not, and the cluster network of that node is as
quiet as the other four.

## Context

- 2026-12-06 20:12:38Z: `pve-core` froze with its power on (the operator's observation); its journal ends
  mid-stream with no error, temperatures and load were normal a minute before, the network card's error counters
  are zero, both disks pass SMART. It was power-cycled at 23:03Z and booted unattended. It carried k3s-server-02,
  pg-01, dns-01, ts-router-01 and infra-edge-02; the platform kept serving on the other members for three hours and
  nobody was told: no alert reached the operator.
- The freeze happened hours after the node's boot disk was replaced and its guests moved to a second NVMe
  (TASK-105), and while the NAS was off (its NFS storage `media` timing out on every node).
- Since 2026-12-01 `pve-core` logs about 27,000 corosync `Retransmit List` lines per day; `pve-compute` logged
  eleven on 2026-12-06. The node is the one on the SFP28 card. Not shown to be related to the freeze.
- [Proxmox hosts](../docs/guides/proxmox-hosts.md).

## Acceptance criteria

- [x] Partly (2026-12-07, operator: "yes add the watchdog on pve-core"): a panic or a hard lockup the NMI watchdog sees
      reboots `pve-core` after 10 s and leaves a crash record; a userspace stall is reset by `softdog`. Both tested.
- [ ] A stall below the kernel (what 2026-12-06 looked like) is not covered: the chipset watchdog cannot reset this
      model (tested, see the guide). Decide on a reset from outside (Intel AMT provisioning or a switched outlet), and
      whether the other four hosts get the same two sysctl settings.
- [ ] A Proxmox node that leaves the cluster raises an alert that reaches the operator (find why this one did not).
- [ ] The retransmissions are explained (link, switch port, MTU, the card's firmware) and gone, or shown harmless.
- [ ] If it freezes again: kernel, firmware and both NVMe disks examined with what the evidence shows.

## Verification

```
```

## Tests

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| | | | not run |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| Hardware watchdog (iTCO) | cannot reset the machine: timer reloaded by the firmware; with the SMI option the driver does not load | [Proxmox hosts](../docs/guides/proxmox-hosts.md#hang-recovery-on-pve-core) | 2026-12-07 |
| `softdog` through `watchdog-mux` | reset 11 s after the service was frozen; answering after 45 s | lead, live test, guests stopped | 2026-12-07 |
| Panic reboot and crash record | answering 43 s after a sysrq crash; kernel log archived by `systemd-pstore` | lead, live test, guests stopped | 2026-12-07 |
| NetBox auto-sync failing unnoticed (found while reconciling) | 120 failed runs since 2026-12-05 19:01Z; fixed with the `unapplied` mark and a staleness metric | commits 707d331221, c4edd510f2 | 2026-12-07 |

## Completion summary

_Not completed._
