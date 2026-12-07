---
id: TASK-106
title: "pve-core: unexplained freeze of 2026-12-06 and the corosync retransmissions since 2026-12-01"
summary: Find why pve-core froze with power on, decide on a watchdog, and explain about 27,000 corosync retransmit lines per day on that node only
type: task
status: in-progress
priority: high
milestone: M023
created: 2026-12-07
updated: 2026-12-07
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
