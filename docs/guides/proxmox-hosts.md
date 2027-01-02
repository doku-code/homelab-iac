---
title: Proxmox hosts
description: Which storage a new guest uses on each node of doku-lab, the disks behind them, and the headless boot setting of pve-core
published: true
tags:
- guide
- current
- proxmox
- storage
- opentofu
editor: markdown
date: '2026-12-31T00:00:00.000Z'
dateCreated: '2026-12-06T00:00:00.000Z'
---

# Proxmox hosts

> **ID:** GUIDE-proxmox-hosts · **Type:** guide · **Status:** current · **Updated:** 2026-12-31 · **Source:** Homelab/homelab-iac · commit [f8fac9863db1](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/f8fac9863db1d85688ca9bee58454b9605b96961/docs/guides/proxmox-hosts.md) · `docs/guides/proxmox-hosts.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/proxmox-hosts.md)
>
> **Related:** [New Proxmox cluster inventory](/docs/investigations/new-proxmox-cluster-inventory) · [Current handoff and next steps](/docs/handoff) · [bpg/proxmox 0.112.0: NFS storage, download_file and datastores](/docs/reference/external/bpg-proxmox-0-112-shared-nfs-storage-and-download-file) · [ADR-012: External NVMe-backed Kubernetes storage, TrueNAS for backups, Ceph later](/docs/decisions/adr-012-external-nvme-storage-truenas-backups) · [Adding a service](/docs/guides/adding-a-service)

What an operator needs when placing a guest on a node of `doku-lab`. The hardware and its audit are in the
[cluster inventory](/docs/investigations/new-proxmox-cluster-inventory) (a snapshot of 2026-11-16 with four nodes;
four nodes again since 2026-12-30: `pve-compute` joined, `pve-infra` left); NetBox owns the physical devices.

## Which storage a new guest uses on each node

Guest disks and cloud-init drives (and a container's root filesystem) go on the node's guest storage. Since the
boot disk change of 2026-12-06, `pve-core` and `pve-compute` each have a small boot disk that carries Proxmox
only, and a second NVMe for the guests; `pve-management` got a second NVMe on 2026-12-09:

| Node | Guest storage | Behind it | `local-lvm` |
|------|---------------|-----------|-------------|
| `pve-core` | **`core-vms`** (lvmthin, `nodes pve-core`) | Samsung 970 EVO 1 TB, VG `vg_core_vms`, thin pool 907 GiB; since 2026-12-30 also `home-assistant-01` and the six parked media containers (#1101) | 168 GiB on the 256 GB boot disk: no guest |
| `pve-compute` | **`lab-vms`** (lvmthin, `nodes pve-compute`) | Samsung 990 PRO 2 TB, VG `vg_lab_vms`; since 2026-12-30 also `infra-edge-01` and `ts-router-02` (#1101) | 144 GiB on the 256 GB boot disk: no guest |
| `pve-management` | **`mgmt-vms`** (lvmthin, `nodes pve-management`) | Samsung PM981a 256 GB (added 2026-12-09), VG `vg_mgmt_vms`, thin pool 218 GiB: since 2026-12-14/15 `mgmt-vault-01`, `mgmt-secrets-01`, `k3s-server-01` (WP #594); since 2026-12-30 `infra-observability-01` too, for a while (#1101) | on the 256 GB boot disk: no guest (its three former guests moved to `pve-infra` on 2026-12-14) |
| `pve-infra` | — | — | left the cluster on 2026-12-30 21:34Z (#1100, #1115), powered off: its ten guests moved to the nodes above first (#1101); the same machine and NetBox device is reinstalled as `pve-rack` (#1189): standalone permanently, 16 GiB, a lightweight, independent physical infrastructure utility host (rack kiosk, dashboards, rack and environmental monitoring, diagnostics); powering it off interrupts no essential service, and it holds no DNS, proxy, k3s, PostgreSQL, authentication, primary monitoring or quorum role |
| `pve-lab` | `local-lvm` | its only disk (512 GB) | |

`local` (directory) stays where cloud images and templates are downloaded on every node. Installation media are
on the shared storage `media` ([guide](/docs/guides/proxmox-installation-media)).

In an OpenTofu root: a root with several guests takes `disk_datastore` per guest (`k3s`, `postgresql`, `dns`,
`edge`); a root with one guest takes the root variable `disk_datastore` (`deploy-runner` in its `profile`). The
default stays `local-lvm`, right for the three other nodes. Every root refuses `lab-vms` outside `pve-compute` and
`core-vms` outside `pve-core`; it cannot see whether the value matches the live disk, so set it in the private
`terraform.tfvars` and read the plan:

- **A VM** whose `datastore_id` differs from the live one is planned as an *update in place*: the provider moves
  the disk (`move_disk`, original deleted) and recreates the cloud-init drive on the new storage, both only with
  the VM stopped. The roots set `reboot_after_update = false`, so such an apply stops with an error instead of
  powering the VM off. Either way it is a change nobody wants: the plan must show none.
- **A container** whose root filesystem `datastore_id` differs is planned as a **replacement** (`ForceNew`):
  destroy and recreate, data lost. `mgmt-vault-01` (CT 309) and `infra-edge-02` (CT 373) are such containers.
  Since #820, `make edge-plan`, `vaultwarden-plan` and `media-plan` (and their `-apply`) refuse a plan that deletes
  or replaces a container (`scripts/tofu-plan-policy.py --forbid-delete proxmox_virtual_environment_container`); the
  refused plan file is removed and no SHA256 is printed. **`vaultwarden-plan` is refused today, as intended**: CT 309
  is outside its prepared state, the known condition of #597, whose step is the operator's. The lead's baseline plan
  before #820 replaced it for its SSH keys (`user_account`) and its node; v1.6.0 ignores `user_account`, so after the
  bump the node is expected to remain the cause, to be read from the lead's plan. Do not read that refusal as a fault of the guard, and never bypass it.

Details and sources: [bpg/proxmox 0.112.0 reference](/docs/reference/external/bpg-proxmox-0-112-shared-nfs-storage-and-download-file#changing-the-datastore-of-an-existing-guest).

Moving a guest by hand between nodes names the target storage: `qm migrate <vmid> pve-compute --online
--with-local-disks --targetstorage lab-vms`, `--targetstorage core-vms` towards `pve-core`; then change the
guest's node and `disk_datastore` in the root's private `terraform.tfvars` and plan. A container's state needs more:
[a container moved by hand](#a-container-moved-by-hand).

The OpenTofu token needs a role on the storage it writes to (`/storage/local-lvm`, `/storage/lab-vms`; on
`/storage/core-vms` once a root applies a change to a guest on `pve-core`).

## A container moved by hand

A VM moved with `qm migrate` stays in its root's state: the provider follows it to its new node, and the plan after the
node change in the private `terraform.tfvars` shows no change of the guest (#594). **A container does not.** After
`pct migrate` the provider asks the node its state names, finds nothing there and reports
`module.edge["infra-edge-01"].proxmox_virtual_environment_container.this has been deleted`; the plan then shows **1 to
add**: a second container with the same VMID and address (read live by the lead on 2026-12-30, #1101). The edge and
media plans refuse such a create as they refuse a delete (`scripts/tofu-plan-policy.py --forbid-create`); a refused
plan file is removed, so nothing can be applied. Only a root that starts from an empty state (`<ROOT>_NEW_STATE=yes`
without a state file) or a container named on purpose (`<ROOT>_CREATE="<name>"`) may plan a create.

Once the old node has **left the cluster** (pve-infra, 2026-12-30 21:34Z), the plan does not get that far: the
provider cannot ask that node at all and the plan fails with `error retrieving container … HTTP 595 No route to host`
for each such entry (read live by the lead, #1101); a refresh-only plan reads the same entries and cannot pass either. Nothing can be planned
or applied in that root until the entries that name the gone node are out of its state.

The repair is the root's state, never the container: one drop, then one plan read by the lead and applied by its
SHA256. It is a state operation: it runs only on the operator's decision for it (#1118 for edge and media), and
`make <root>-state-drop` refuses a node that is still in the cluster (`PVE_NODE_ADDRESSES`).

1. **List what names the gone node** (a dry run, nothing changes):
   `make edge-state-drop EDGE_DROP_NODE=pve-infra`. It reads the state (`tofu show -json`,
   `scripts/tofu-state-node.py`) and lists every managed entry whose `node_name` is that node, on stderr with its type
   and VMID. Expected: `module.edge["infra-edge-01"].proxmox_virtual_environment_container.this` (VMID 372) and, if the
   state still holds it, the node-local template copy `proxmox_download_file.template["pve-infra"]`; nothing on
   another node. It ends with the count to confirm.
2. **Drop exactly those**: `make edge-state-drop EDGE_DROP_NODE=pve-infra EDGE_STATE_DROP_APPROVED=yes
   EDGE_STATE_DROP_COUNT=<the count>`. It refuses another count, copies `terraform.tfstate` to
   `.local/state-backups/edge-<UTC time>.tfstate`, then runs `tofu state rm` on the listed addresses. No guest, no
   file on a node is touched (a dropped template copy stays on the old disk, like the forgotten ones).
3. **Adopt the running container at its node**:
   `make edge-plan EDGE_ALLOCATION_REVIEWED=yes EDGE_ADOPT=infra-edge-01 MGMT_INPUT_SOURCE=…` imports it with the id
   `pve-compute/372` (node and VMID from `terraform.tfvars`; the root's `import` block, empty otherwise). Expected:
   `module.edge["infra-edge-01"].proxmox_virtual_environment_container.this will be imported`, the template copy
   still in the state (`["pve-core"]`) "will no longer be managed", and `Plan: 1 to import, 0 to add, 0 to destroy`.
   An attribute updated in place is read before applying (the module ignores the template, `started` and the initial
   user); a create, a replacement or a delete is refused by the policy. Then `make edge-apply EDGE_APPLY_APPROVED=yes
   EDGE_PLAN_SHA256=<printed> MGMT_INPUT_SOURCE=…`.
4. **Prove it**: `make edge-plan EDGE_ALLOCATION_REVIEWED=yes MGMT_INPUT_SOURCE=…` shows `No changes.`

The media stack (#1101) is the same with its six containers on `pve-core`: steps 1 and 2 with `MEDIA_DROP_NODE=pve-infra`
(expected: the six containers, VMIDs 381 to 386, and the root's template copy `proxmox_download_file.template`, so 7),
step 3 with `MEDIA_ADOPT="jellyfin seerr radarr sonarr prowlarr flaresolverr"` (ids `pve-core/381` to `pve-core/386`;
expected `Plan: 6 to import, 0 to add, 0 to destroy`, `start_on_boot` false as live; the mounts and the device are
ignored by the module), step 4 `No changes.` Between step 2 and step 3 a plain plan of the root shows the creates and is
refused, as before the drop. Why drop first: an `import` block is active only while OpenTofu does not track the address
([OpenTofu: import](https://opentofu.org/docs/language/import/)), and the stale entry cannot be refreshed away once its
node is gone. `tofu test` cannot run an import (OpenTofu refuses it in the testing context), and the drop is tested
against a fake `tofu` (`tests/pve-media.py`): the plans above are the evidence still to be read.

## Monitoring of the disks

The agent on each host (`ansible/inventories/proxmox-hosts.yml`) reports the root filesystem of the boot disk
(alert `DiskAlmostFull`) and the temperature of every NVMe disk by its driver's name (alert `ProxmoxNvmeHot`,
dashboard "Proxmox hosts"), so a disk swap needs no change there. Thin-pool usage (`local-lvm`, `lab-vms`,
`core-vms`) and SMART health are not collected: check them with `lvs` and `smartctl -a` on the node.

## Headless boot on pve-core

The ThinkStation P350 Tiny's firmware never starts GRUB's countdown in the default menu style when no keyboard
is attached: the node waits in the boot loader until someone presses a key. `pve-core` therefore has
`/etc/default/grub.d/headless.cfg`:

```sh
GRUB_TIMEOUT_STYLE=countdown
GRUB_TIMEOUT=5
```

followed by `update-grub`. With it, the node boots unattended (four boots observed on 2026-12-06). The file was
placed by hand: no Ansible role configures the Proxmox hosts' boot loader (the hosts' inventory configures the
monitoring agent only). Put it back after a reinstall of `pve-core`, and on any node of the same model.

## Hang recovery on pve-core

Set by hand on `pve-core` on 2026-12-07, after the freeze below (TASK-106); put it back after a reinstall:

```sh
# /etc/sysctl.d/90-hang-recovery.conf
kernel.panic = 10             # a kernel panic reboots after 10 s (0, the default, stands still with the power on)
kernel.hardlockup_panic = 1   # a hard lockup the NMI watchdog sees becomes a panic
```

What recovers what, as tested on that day with the node's guests stopped:

| Fault | Recovery | Test |
|-------|----------|------|
| Kernel panic, or a hard lockup the NMI watchdog detects | reboot after 10 s; `systemd-pstore` keeps the crash's kernel log under `/var/lib/systemd/pstore/` | `echo c > /proc/sysrq-trigger`: answering again after 43 s, record archived |
| Userspace stalls while the kernel runs | Proxmox's `watchdog-mux` with the default `softdog` resets the node after 10 s | `kill -STOP` of `watchdog-mux`: reset after 11 s, answering after 45 s |
| The kernel's own timers stop (firmware or hardware stall) | **nothing**: `softdog` is a kernel timer | this is what the freeze of 2026-12-06 looked like: `softdog` was active and did not fire |

The chipset's hardware watchdog cannot close that gap on this model (ThinkStation P350 Tiny, BIOS M3JKT3AA): with
`WATCHDOG_MODULE=iTCO_wdt` in `/etc/default/pve-ha-manager` the driver arms, but the firmware's SMI handler reloads
the timer (no reset after 8 minutes without feeding), and with `turn_SMI_watchdog_clear_off=6` the driver does not
load at all ("SMI I/O resource is missing"). The file is back at its default. A reset from outside (Intel AMT, which
is not provisioned, or a switched power outlet) is the only remedy for that last row.

`pve-guests.service` refuses a manual start: after masking it for a test, start the guests with
`pvesh create /nodes/pve-core/startall`.

## Open observations on pve-core (2026-12-06)

Not conclusions; the follow-up is TASK-106. pve-core froze on 2026-12-06 at 20:12Z: power on, unreachable, its
journal ends mid-stream with no error logged, no crash record in pstore, temperatures normal. It was power-cycled
three hours later and booted unattended (above). The cause is unknown. Separately, pve-core logs about 27,000
corosync "Retransmit List" lines per day since 2026-12-01, against about ten on the other nodes; not explained yet.
