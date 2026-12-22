---
title: TrueNAS 25.10.7 virtual machine API
description: 'The vm.* methods scripts/truenas-vms.py calls on TrueNAS 25.10.7, and what the live system showed: a disk''s serial is read-only after creation, a display needs a password, libvirt starts on first use'
published: true
tags:
- api-reference
- current
- reference
- external
- truenas
- api
- vm
editor: markdown
date: '2026-12-22T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# TrueNAS 25.10.7 virtual machine API

> **ID:** REF-truenas-25-10-7-virtual-machine-api · **Type:** api-reference · **Status:** current · **Updated:** 2026-12-22 · **Source:** Homelab/homelab-iac · commit [6c4c4911bdd5](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/6c4c4911bdd564189842a7b5f2a31d35aedee17e/docs/reference/external/truenas-25-10-7-virtual-machine-api.md) · `docs/reference/external/truenas-25-10-7-virtual-machine-api.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/truenas-25-10-7-virtual-machine-api.md)
>
> **Related:** [TASK-066 — Proxmox Backup Server on TrueNAS through IaC: datastore, retention, verification, Proxmox registration, restore test](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-066-proxmox-backup-server-on-truenas-through-iac-datastore-reten.md) · [M023 — P0 storage: backup-pool, Proxmox Backup Server, shared installation media, Garage and centralized data services](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M023-p0-storage-backup-pool-proxmox-backup-server-shared-installa.md)

## Purpose

`scripts/truenas-vms.py` keeps the NAS's virtual machines as files (`services/truenas/vms/`, TASK-066). This is the
part of the TrueNAS middleware API it relies on, and what the live system showed where the schema says nothing.
Labels: \[verified: schema\] read in `core.get_methods` of the installed system; \[observed: live\] seen by the lead
on the NAS; \[verified: source\] read in the cited source; \[unverified\] not seen yet.

## Endpoint or function

The tool calls only `vm.query`, `vm.create`, `vm.update`, `vm.device.create`, `vm.device.disk_choices`,
`vm.device.nic_attach_choices`, `filesystem.stat` and `vm.start`, all in the installed API's method list. Their
`accepts` and `returns` are kept in the tests' fixture, which `tests/truenas-vms.py` checks the files and the calls
against. \[verified: schema\]

## Parameters

| Name | Type | Required | Description |
|------|------|----------|-------------|
| `attributes.serial` (DISK, RAW) | string or null | no | serial of the virtual disk at `vm.device.create`; `null` generates one. Read-only afterwards |
| `attributes.password` (DISPLAY) | string or null | yes in practice | the display's password: TrueNAS refuses a display without one |
| `vm_device_update` | `{attributes, vm, order}` | yes | `vm.device.update`'s second argument; `attributes` an open object in the schema |

## Request

`vm.device.create({"vm": <id>, "order": 1000, "attributes": {"dtype": "DISK", "path": "/dev/zvol/<pool>/<zvol>",
"type": "VIRTIO", "serial": "<serial>"}})` over the API's WebSocket (JSON-RPC 2.0). \[verified: schema\]

## Response

The created device, `{"id", "vm", "order", "attributes"}`; the serial TrueNAS stored is in `attributes.serial` of the
device as `vm.query` returns it, which the tool reads back after every disk it creates. \[verified: schema\]

## Usage example

`scripts/truenas-vms.py` (`make truenas-vms-plan|apply|start`): the guide
[Proxmox Backup Server on TrueNAS](/docs/guides/proxmox-backup-server-on-truenas-install-configure-register).

## Known limitations

### A disk's serial is fixed at creation

- `vm.device.create` takes `attributes.serial` for DISK and RAW devices ("Serial number to assign to the virtual
  disk. `null` for auto-generated"). \[verified: schema\]
- `vm.device.update(id, {attributes, vm, order})` declares `attributes` as an open object, but the server refuses a
  serial: `vm.device.update: [EINVAL] attributes.serial: This field is read-only.` \[observed: live, 2026-12-05\]. A
  disk's serial cannot be changed after the device exists; the tool never calls `vm.device.update`.
- A disk created without a serial gets a generated one of 8 characters (`LvZQ5aZp` for the first live run's system
  disk). \[observed: live, 2026-12-05\]
- Whether `vm.device.create` keeps a serial that is sent: \[unverified\]. The tool reads every created disk back and
  stops with the remedy when TrueNAS stored another one.
- In the guest a virtio disk's serial is cut to `VIRTIO_BLK_ID_BYTES` (20) bytes \[verified: source, virtio_blk.h\];
  udev sets `ID_SERIAL` from it and links `/dev/disk/by-id/virtio-<ID_SERIAL>` \[verified: source,
  60-persistent-storage.rules\]. A serial of 1 to 20 characters of `A-Z a-z 0-9 . _ -` reaches both unchanged; the
  tool refuses any other.

### Display devices

- TrueNAS refuses a DISPLAY device created without a password (`[EINVAL]`, "… is required for display devices").
  \[observed: live, 2026-12-05\]
- The schema gives `attributes.password` as `string|null` and sets no length; SPICE refuses a ticket over 60
  characters (spice-server). Whether `vm.query` returns the password itself to an API key: \[unverified\]; if it
  does not, every plan prints `password: not comparable (TrueNAS does not return it)` for the display.
- TrueNAS 25.10 gives every DISPLAY device, SPICE and VNC alike, the QXL video model (middleware
  `plugins/vm/devices/display.py`, `model type='qxl'`); without a DISPLAY device, `ensure_display_device: true` gives the
  VM libvirt's default video (Cirrus in the guest) and the interface has no display to open. The guest's QXL driver
  stalled and blocked the PBS guest's shutdown, so its file declares no display since 2026-12-22 and its console is
  the serial one (*Serial Shell*). \[reported on #745 from the middleware's source; not read here\]

### libvirt on first use

On a NAS that never ran a VM, `vm.create` answered `[EFAULT] Failed to connect to libvirt` and the next call took
longer than 30 s while creating the VM all the same; the new VM read state `ERROR` for a while. \[observed: live,
2026-12-05\]

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-05 | `core.get_methods` on the installed TrueNAS-25.10.7 (lead) | schema of the vm.* methods, kept as the tests' fixture |
| 2026-12-05 | `make truenas-vms-apply TRUENAS_VMS=pbs` (lead) | `vm.device.update: [EINVAL] attributes.serial: This field is read-only.`; nothing changed |
| 2026-12-05 | Linux virtio_blk.h, systemd 60-persistent-storage.rules.in (main) | 20-byte serial; `ID_SERIAL` and the by-id link from it |
